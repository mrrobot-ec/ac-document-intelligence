"""EvalRunner against real Postgres + FakeLLM with a tiny on-disk manifest/PDF."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.adapters.orm import EvalResult, EvalRun
from app.core.errors import InvalidInputError
from app.features.evals.runner import EvalRunner
from app.schemas.extraction import ReturnCell, ReturnsGrid, YtdCell

pytestmark = pytest.mark.asyncio(loop_scope="session")


# ── tiny fixtures: a 2-cell + 1-YTD factsheet, plus a fake PDF on disk ─────────
def _write_manifest(tmp_path: Path) -> tuple[Path, Path]:
    docs_dir = tmp_path / "pdfs"
    docs_dir.mkdir()
    (docs_dir / "fund_a_2026-05.pdf").write_bytes(b"%PDF-1.4 fake")
    manifest = {
        "managers": [],
        "documents": [
            {
                "file": "fund_a_2026-05.pdf",
                "type": "factsheet",
                "fund": "Fund A",
                "displayed_cells": {"2026-04": 0.01, "2026-05": -0.02},
                "ytd_by_year": {"2026": -0.0102},
            },
            {"file": "stmt.pdf", "type": "statement", "fund": "Fund A", "period": "2026-05"},
        ],
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    return docs_dir, manifest_path


def _perfect_grid() -> ReturnsGrid:
    return ReturnsGrid(
        table_present=True,
        structure_note="years down, months across",
        markdown_transcription="| ... |",
        cells=[
            ReturnCell(year=2026, month=4, value=0.01),
            ReturnCell(year=2026, month=5, value=-0.02),
        ],
        ytd=[YtdCell(year=2026, value=-0.0102)],
    )


def _imperfect_grid() -> ReturnsGrid:
    # wrong April, omitted May (cell dropped), hallucinated extra March, YTD wrong.
    return ReturnsGrid(
        table_present=True,
        structure_note="...",
        markdown_transcription="...",
        cells=[
            ReturnCell(year=2026, month=4, value=0.09),   # wrong (expected 0.01)
            ReturnCell(year=2026, month=3, value=0.05),   # hallucinated (manifest has no Mar)
            # month=5 omitted entirely
        ],
        ytd=[YtdCell(year=2026, value=0.5)],              # wrong (expected -0.0102)
    )


# ── happy path: everything matches → pass_rate 1.0 ────────────────────────────
async def test_run_perfect_extraction_pass_rate_one(seed, session_factory, fake_llm, settings,
                                                     tmp_path):
    docs_dir, manifest_path = _write_manifest(tmp_path)
    fake_llm.queue(_perfect_grid())
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    run_id = await runner.run(suite="grid", limit=None, model="gpt-test")

    run = await seed.get(EvalRun, run_id)
    assert run is not None
    assert run.model == "gpt-test"
    assert run.finished_at is not None
    scores = run.scores
    assert scores["n_docs"] == 1
    assert scores["n_fields"] == 3                       # 2 cells + 1 ytd
    assert scores["pass_rate"] == pytest.approx(1.0)
    assert scores["by_outcome"] == {"correct": 3, "wrong": 0, "omitted": 0, "hallucinated": 0}
    assert scores["cost_usd"] == pytest.approx(0.001)    # FakeLLM _USAGE
    assert scores["mean_logprob"] == pytest.approx(0.93)
    # results persisted
    rows = (await seed.scalars(select(EvalResult).where(EvalResult.run_id == run_id))).all()
    assert len(rows) == 3


async def test_run_records_prompt_version_and_trace(seed, session_factory, fake_llm, settings,
                                                    tmp_path):
    from app.adapters.orm import LLMCall, Trace

    docs_dir, manifest_path = _write_manifest(tmp_path)
    fake_llm.queue(_perfect_grid())
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    run_id = await runner.run()

    run = await seed.get(EvalRun, run_id)
    assert "grid" in run.prompt_versions and run.prompt_versions["grid"]
    trace = (await seed.scalars(select(Trace).where(Trace.ref_id == run_id))).first()
    assert trace is not None
    assert trace.kind == "eval"
    assert trace.status == "ok"
    calls = (await seed.scalars(select(LLMCall).where(LLMCall.purpose == "eval_grid"))).all()
    assert any(c.purpose == "eval_grid" for c in calls)
    # the eval-grid call carries the same prompt version recorded on the run
    eval_call = next(c for c in calls if c.purpose == "eval_grid")
    assert eval_call.prompt_version == run.prompt_versions["grid"]


# ── imperfect path: outcome buckets ───────────────────────────────────────────
async def test_run_imperfect_extraction_outcome_counts(seed, session_factory, fake_llm,
                                                        settings, tmp_path):
    docs_dir, manifest_path = _write_manifest(tmp_path)
    fake_llm.queue(_imperfect_grid())
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    run_id = await runner.run()

    run = await seed.get(EvalRun, run_id)
    by = run.scores["by_outcome"]
    # manifest fields: cell 2026-04 (wrong), cell 2026-05 (omitted), ytd 2026 (wrong).
    # The hallucinated March 2026 is NOT a manifest field, so it is invisible to the
    # cell/ytd scoring — outcome counts are over manifest truth only.
    assert by["wrong"] == 2          # April cell + YTD
    assert by["omitted"] == 1        # May cell dropped
    assert by["correct"] == 0
    assert run.scores["pass_rate"] == pytest.approx(0.0)

    rows = (await seed.scalars(select(EvalResult).where(EvalResult.run_id == run_id))).all()
    outcomes = {r.field: r.detail["outcome"] for r in rows}
    assert outcomes["cell:2026-04"] == "wrong"
    assert outcomes["cell:2026-05"] == "omitted"
    assert outcomes["ytd:2026"] == "wrong"


async def test_run_hallucinated_cell_detected_when_manifest_blank(seed, session_factory,
                                                                  fake_llm, settings, tmp_path):
    """A null manifest cell that the model fills counts as hallucinated."""
    docs_dir = tmp_path / "pdfs"
    docs_dir.mkdir()
    (docs_dir / "f.pdf").write_bytes(b"%PDF-1.4 fake")
    manifest = {
        "documents": [{
            "file": "f.pdf", "type": "factsheet", "fund": "F",
            "displayed_cells": {"2026-05": None},   # printed blank
            "ytd_by_year": {},
        }],
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    fake_llm.queue(ReturnsGrid(
        table_present=True, structure_note="x", markdown_transcription="x",
        cells=[ReturnCell(year=2026, month=5, value=0.03)],   # invented a value
        ytd=[],
    ))
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    run_id = await runner.run()

    run = await seed.get(EvalRun, run_id)
    assert run.scores["by_outcome"]["hallucinated"] == 1


# ── limit + multi-doc ─────────────────────────────────────────────────────────
async def test_run_limit_truncates_documents(seed, session_factory, fake_llm, settings, tmp_path):
    docs_dir = tmp_path / "pdfs"
    docs_dir.mkdir()
    for i in (1, 2):
        (docs_dir / f"f{i}.pdf").write_bytes(b"%PDF-1.4 fake")
    manifest = {"documents": [
        {"file": "f1.pdf", "type": "factsheet", "fund": "F1",
         "displayed_cells": {"2026-05": 0.01}, "ytd_by_year": {}},
        {"file": "f2.pdf", "type": "factsheet", "fund": "F2",
         "displayed_cells": {"2026-05": 0.02}, "ytd_by_year": {}},
    ]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    fake_llm.queue(ReturnsGrid(table_present=True, structure_note="x",
                               markdown_transcription="x",
                               cells=[ReturnCell(year=2026, month=5, value=0.01)], ytd=[]))
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    run_id = await runner.run(limit=1)

    run = await seed.get(EvalRun, run_id)
    assert run.scores["n_docs"] == 1   # only the first factsheet processed


# ── validation + fallbacks ────────────────────────────────────────────────────
async def test_run_unknown_suite_raises(session_factory, fake_llm, settings, tmp_path):
    docs_dir, manifest_path = _write_manifest(tmp_path)
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)
    with pytest.raises(InvalidInputError):
        await runner.run(suite="identity")


async def test_failed_extraction_records_error_llm_call(seed, session_factory, fake_llm, settings,
                                                        tmp_path, monkeypatch):
    """A raised extraction records an error-status llm_call (committed) + finishes the trace as
    error, then re-raises — so a failed eval model call leaves a trace instead of vanishing."""
    from app.adapters.orm import LLMCall, Trace
    from app.core.errors import ExternalServiceError

    docs_dir, manifest_path = _write_manifest(tmp_path)

    async def _boom(*, schema, system, user_text=None, pdf_bytes=None, pdf_name="document.pdf",
                    model, effort=None, want_logprobs=False, prompt_cache_key=None):
        raise ExternalServiceError("openai 429")

    monkeypatch.setattr(fake_llm, "extract_structured", _boom)
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    with pytest.raises(ExternalServiceError):
        await runner.run(model="gpt-test")

    calls = (await seed.scalars(select(LLMCall).where(LLMCall.status == "error"))).all()
    assert len(calls) == 1
    assert calls[0].purpose == "eval_grid"
    assert calls[0].model == "gpt-test"
    assert "ExternalServiceError" in calls[0].error
    assert calls[0].cost_usd == 0 and calls[0].input_tokens == 0
    assert calls[0].prompt_version  # the grid prompt version is still recorded on the failure
    # the trace was finished error and committed (visible on the seed connection).
    traces = (await seed.scalars(select(Trace).where(Trace.kind == "eval"))).all()
    assert len(traces) == 1 and traces[0].status == "error"


async def test_mean_logprob_none_when_no_logprobs(seed, session_factory, fake_llm, settings,
                                                  tmp_path):
    docs_dir, manifest_path = _write_manifest(tmp_path)
    fake_llm.queue(_perfect_grid())
    fake_llm.logprob_confidence = None     # FakeLLM returns no logprob even when asked
    runner = EvalRunner(session_factory, fake_llm, settings,
                        docs_dir=docs_dir, manifest_path=manifest_path)

    run_id = await runner.run()

    run = await seed.get(EvalRun, run_id)
    assert run.scores["mean_logprob"] is None


