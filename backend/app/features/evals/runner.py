"""Eval runner: extract the returns grid from each golden factsheet and score it.

For every factsheet in the manifest we run one ``ReturnsGrid`` extraction through
the injected :class:`LLMClient`, then compare the extracted cells against the
manifest's ``displayed_cells`` (what the PDF actually prints) and ``ytd_by_year``.
Each (year, month) cell and each YTD year becomes one :class:`EvalResult` with a
``numeric_tol`` pass/fail and a confusion-bucket ``outcome``.

Everything is persisted under a ``kind='eval'`` trace (spans + ``llm_calls`` via
``app.core.tracing``) so the Evals tab can show field-level scores, cost, and
prompt-version trend. The runner is model-agnostic — the CLI calls it once per
model to build the accuracy-vs-cost table.

Cross-feature import (allowed HERE — the eval harness deliberately reuses
the *exact* production grid prompt so eval scores track what ships): the pipeline's
``PROMPTS`` registry. It may not be present in every checkout yet, so we fall back
to a local copy of the grid prompt and a content-hash version; both paths are
covered by tests.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import EvalResult, EvalRun
from app.adapters.protocols import LLMClient, LLMUsage, StructuredResult
from app.core import tracing
from app.core.errors import InvalidInputError
from app.core.settings import Settings
from app.features.evals.comparators import classify_outcome, numeric_close
from app.schemas.extraction import ReturnsGrid

# Fallback grid prompt — used only when the pipeline registry is unavailable in this
# checkout. The pipeline owns the canonical text; this mirrors its intent so evals
# still run standalone.
_FALLBACK_GRID_PROMPT = (
    "Transcribe the monthly-returns table to markdown first, then extract every cell. "
    "Numbers are decimal fractions (1.24% -> 0.0124); parenthesised or minus values are "
    "negative; a blank cell is null (never 0); YTD is its own field, never December."
)
_FALLBACK_VERSION = "grid-fallback-" + hashlib.sha256(_FALLBACK_GRID_PROMPT.encode()).hexdigest()[:12]

_NUMERIC_TOL = 5e-5


@dataclass(frozen=True)
class FactsheetDoc:
    """The slice of a manifest ``documents[]`` factsheet entry the runner scores.

    ``displayed_cells`` is the truth set of printed cells ('YYYY-MM' -> value|null);
    ``ytd_by_year`` is the printed YTD per year ('YYYY' -> value). ``document_id`` is
    the ingested DB row if one exists — eval golden docs usually have none, so it
    stays ``None`` and ``eval_results.document_id`` (a nullable FK) is left blank.
    """

    file: str
    fund: str
    displayed_cells: dict[str, float | None]
    ytd_by_year: dict[str, float | None]
    document_id: uuid.UUID | None = None


def load_factsheets(manifest_path: Path, *, limit: int | None = None) -> list[FactsheetDoc]:
    """Read the manifest and return its factsheet documents (optionally truncated)."""
    raw = json.loads(manifest_path.read_text())
    docs = [d for d in raw.get("documents", []) if d.get("type") == "factsheet"]
    if limit is not None:
        docs = docs[:limit]
    return [
        FactsheetDoc(
            file=d["file"],
            fund=d.get("fund", ""),
            displayed_cells=d.get("displayed_cells", {}),
            ytd_by_year=d.get("ytd_by_year", {}),
        )
        for d in docs
    ]


def _grid_prompt_and_version() -> tuple[str, str]:
    """Return ``(prompt_text, version)`` for the grid extraction.

    Prefers the pipeline registry (``PROMPTS['grid']`` text + ``prompt_version('grid')``)
    so eval scores track the *shipped* prompt and its content-hash version line up with
    what ``llm_calls`` records elsewhere. Falls back to a local copy + hash when the
    pipeline module isn't present in this checkout (early in the build, or in isolation).
    """
    try:
        from app.features.pipeline.prompts import PROMPTS, prompt_version  # deliberate reuse
    except ImportError:
        return _FALLBACK_GRID_PROMPT, _FALLBACK_VERSION
    return PROMPTS["grid"], prompt_version("grid")


class EvalRunner:
    """Run + persist one eval pass for a single model."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        llm: LLMClient,
        settings: Settings,
        *,
        docs_dir: Path,
        manifest_path: Path,
    ) -> None:
        self._session_factory = session_factory
        self._llm = llm
        self._settings = settings
        self._docs_dir = docs_dir
        self._manifest_path = manifest_path

    async def run(
        self, *, suite: str = "grid", limit: int | None = None, model: str | None = None
    ) -> uuid.UUID:
        if suite != "grid":
            raise InvalidInputError("only the 'grid' suite is implemented", suite=suite)

        factsheets = load_factsheets(self._manifest_path, limit=limit)
        chosen_model = model or self._settings.model_extract
        prompt_text, prompt_ver = _grid_prompt_and_version()

        async with self._session_factory() as session:
            run = EvalRun(
                suite=suite,
                model=chosen_model,
                prompt_versions={"grid": prompt_ver},
                scores={},
            )
            session.add(run)
            await session.flush()
            trace = await tracing.start_trace(session, "eval", run.id)

            results: list[EvalResult] = []
            usages: list[LLMUsage] = []
            logprobs: list[float] = []
            ok = True
            try:
                async with tracing.span(session, trace.id, "eval.grid", suite=suite,
                                        model=chosen_model) as sp:
                    for fs in factsheets:
                        extracted = await self._extract_one(
                            session, sp.id, fs, prompt_text, prompt_ver,
                            chosen_model, usages, logprobs,
                        )
                        results.extend(self._score_document(run.id, fs, extracted))
                session.add_all(results)
                await session.flush()
            except Exception:
                # A failed extraction (error llm_call already recorded in _extract_one) marks the
                # run/trace error; the finally finishes + commits so the partial run + the error
                # trace persist, then we re-raise to the caller.
                ok = False
                raise
            finally:
                run.scores = self._aggregate(results, usages, logprobs)
                run.finished_at = datetime.now(UTC)
                await tracing.finish_trace(session, trace, ok=ok)
                # Commit here (not after the try) so the error path persists the trace + error row
                # before the exception propagates; the success path commits the same way.
                await session.commit()
            return run.id

    async def _extract_one(
        self,
        session: AsyncSession,
        span_id: int,
        fs: FactsheetDoc,
        prompt_text: str,
        prompt_ver: str,
        model: str,
        usages: list[LLMUsage],
        logprobs: list[float],
    ) -> dict[tuple[int, int], float | None]:
        """Run one extraction, record the llm_call, and return a (year,month)->value map.

        Reading the bytes is real I/O but their *content* is irrelevant under the
        FakeLLM (it returns queued objects); the real adapter sends them to the API.
        """
        pdf_bytes = (self._docs_dir / fs.file).read_bytes()
        try:
            result: StructuredResult[ReturnsGrid] = await self._llm.extract_structured(
                schema=ReturnsGrid,
                system=prompt_text,
                pdf_bytes=pdf_bytes,
                pdf_name=fs.file,
                model=model,
                want_logprobs=True,
            )
        except Exception as exc:
            # A raised model call would otherwise leave NO trace of the failed call. Record the
            # error llm_call (run() finishes the trace as error and commits it in its finally), then
            # propagate so the CLI/route surfaces the failure.
            await tracing.record_llm_error(
                session, span_id=span_id, purpose="eval_grid", model=model,
                error=exc, prompt_version=prompt_ver,
            )
            raise
        usages.append(result.usage)
        if result.logprob_confidence is not None:
            logprobs.append(result.logprob_confidence)
        await tracing.record_llm_call(
            session, span_id=span_id, purpose="eval_grid", usage=result.usage,
            prompt_version=prompt_ver,
        )
        cells: dict[tuple[int, int], float | None] = {}
        for cell in result.parsed.cells:
            cells[(cell.year, cell.month)] = cell.value
        ytd: dict[int, float | None] = {row.year: row.value for row in result.parsed.ytd}
        # Stash YTD on the same map under a sentinel month 0 so the scorer can read it.
        for year, value in ytd.items():
            cells[(year, 0)] = value
        return cells

    def _score_document(
        self,
        run_id: uuid.UUID,
        fs: FactsheetDoc,
        extracted: dict[tuple[int, int], float | None],
    ) -> list[EvalResult]:
        out: list[EvalResult] = []
        for ym, expected in fs.displayed_cells.items():
            year, month = _parse_ym(ym)
            got = extracted.get((year, month))
            out.append(self._result(run_id, fs.document_id, f"cell:{ym}", expected, got))
        for year_str, expected in fs.ytd_by_year.items():
            year = int(year_str)
            got = extracted.get((year, 0))
            out.append(self._result(run_id, fs.document_id, f"ytd:{year_str}", expected, got))
        return out

    @staticmethod
    def _result(
        run_id: uuid.UUID,
        document_id: uuid.UUID | None,
        field: str,
        expected: float | None,
        got: float | None,
    ) -> EvalResult:
        passed = numeric_close(expected, got, _NUMERIC_TOL)
        return EvalResult(
            run_id=run_id,
            document_id=document_id,
            field=field,
            comparator="numeric_tol",
            passed=passed,
            expected={"value": expected},
            got={"value": got},
            detail={"outcome": classify_outcome(expected, got, _NUMERIC_TOL)},
        )

    @staticmethod
    def _aggregate(
        results: list[EvalResult], usages: list[LLMUsage], logprobs: list[float]
    ) -> dict[str, Any]:
        n_fields = len(results)
        n_pass = sum(1 for r in results if r.passed)
        by_outcome: dict[str, int] = {"correct": 0, "wrong": 0, "omitted": 0, "hallucinated": 0}
        for r in results:
            by_outcome[r.detail["outcome"]] += 1
        cost = float(sum(u.cost_usd for u in usages))
        mean_logprob = sum(logprobs) / len(logprobs) if logprobs else None
        return {
            "n_docs": len(usages),
            "n_fields": n_fields,
            "pass_rate": (n_pass / n_fields) if n_fields else 0.0,
            "by_outcome": by_outcome,
            "cost_usd": cost,
            "mean_logprob": mean_logprob,
        }


def _parse_ym(ym: str) -> tuple[int, int]:
    year_str, month_str = ym.split("-")
    return int(year_str), int(month_str)
