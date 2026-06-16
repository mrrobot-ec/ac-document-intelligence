"""The extraction pipeline: classify → parallel extract → vote-merge →
verify (deterministic, fail-closed) → entity-resolve → persist facts.

One :class:`PipelineService` per process; ``process_document`` is a pure function of
stored inputs so Procrastinate can retry it. Every stage emits
``pipeline_events`` + a ``span`` under one ``trace`` (kind=``pipeline``); every LLM
call is recorded with its ``prompt_version``.

Numbers are decimal fractions throughout (1.24% -> 0.0124). The pipeline never does
arithmetic on the model's behalf beyond the deterministic verification checks.
"""
from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

import structlog
from pydantic import BaseModel, Field
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import (
    DocChunk,
    Document,
    Fund,
    FundAlias,
    FundFact,
    FundShareClass,
    MonthlyReturn,
    ReviewItem,
    Trace,
)
from app.adapters.protocols import BlobStore, Clock, LLMClient, LLMUsage, StructuredResult
from app.core import tracing
from app.core.settings import Settings
from app.domain import confidence, matching, normalization, verification
from app.features.pipeline.prompts import PROMPTS, prompt_version
from app.schemas.extraction import (
    ClassifyResult,
    FundIdentity,
    ProvNum,
    ProvStr,
    ReportedStats,
    ReturnsGrid,
)

log = structlog.get_logger(__name__)

_PDF_MIME = "application/pdf"
_VALUE_EPS = 1e-6  # cells within this are "the same value" for voting/dedup


class ErSelection(BaseModel):
    """Tiny schema for the gray-zone entity-resolution selection call."""

    matched_index: int | None = Field(
        None, description="1-indexed candidate number that is the same fund, or null"
    )
    reason: str = ""


# ── merge-stage value objects ─────────────────────────────────────────────────
@dataclass
class MergedCell:
    """One returns-grid cell after vote-merge, before verification."""

    year: int
    month: int
    value: float | None
    is_estimate: bool
    source_quote: str | None
    page: int | None
    vote_agreement: int
    vote_disagreement: bool
    logprob_conf: float | None


@dataclass
class VerifiedCell:
    """A merged cell carried through verification, ready to persist."""

    merged: MergedCell
    status: str
    flag_reason: str | None
    confidence: str


@dataclass
class _FactSpec:
    """A single fund_fact to upsert, with its provenance + verification outcome."""

    key: str
    value_text: str | None
    value_numeric: float | None
    source_quote: str | None
    page: int | None
    confidence: str
    status: str
    flag_reason: str | None


class PipelineService:
    """Owns the per-document extraction pipeline."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        llm: LLMClient,
        blobs: BlobStore,
        settings: Settings,
        clock: Clock,
    ) -> None:
        self._session_factory = session_factory
        self._llm = llm
        self._blobs = blobs
        self._settings = settings
        self._clock = clock

    # ── entrypoint ────────────────────────────────────────────────────────────
    async def process_document(self, document_id: uuid.UUID) -> None:
        """Run the full pipeline for one document. Swallows nothing silently:
        failures land in ``pipeline_events`` + set the document ``status=error`` and
        the trace to error, but do NOT re-raise (the worker logs).

        Recording the error inside the same transaction commits the trace/spans built
        before the failure (the common, Python-level error case). If that transaction
        is itself poisoned (a DB error), a fresh transaction records the error so the
        document never gets stuck mid-pipeline.
        """
        try:
            async with self._session_factory() as session, session.begin():
                doc = await session.get(Document, document_id)
                if doc is None:
                    log.warning("pipeline.document_missing", document_id=str(document_id))
                    return
                trace = await tracing.start_trace(session, "pipeline", document_id)
                try:
                    await self._run(session, doc, trace)
                except Exception as exc:  # fail-closed: record within this tx, commit it
                    log.exception("pipeline.failed", document_id=str(document_id))
                    doc.status = "error"
                    doc.error = f"{type(exc).__name__}: {exc}"
                    await self._event(session, doc, "pipeline", "failed", error=str(exc))
                    await tracing.finish_trace(session, trace, ok=False)
        except Exception as exc:  # the recording tx itself failed (poisoned) → fresh tx
            log.exception("pipeline.failed_hard", document_id=str(document_id))
            await self._record_failure(document_id, exc)

    async def _record_failure(self, document_id: uuid.UUID, exc: Exception) -> None:
        """Last-resort error recording in a clean transaction (poisoned-session path)."""
        async with self._session_factory() as session, session.begin():
            doc = await session.get(Document, document_id)
            if doc is None:  # pragma: no cover - document vanished mid-run
                return
            doc.status = "error"
            doc.error = f"{type(exc).__name__}: {exc}"
            await self._event(session, doc, "pipeline", "failed", error=str(exc))

    # ── orchestration ─────────────────────────────────────────────────────────
    async def _run(self, session: AsyncSession, doc: Document, trace: Trace) -> None:
        cost = _CostMeter(self._settings.doc_budget_usd)
        is_pdf = doc.mime_type == _PDF_MIME
        blob = self._blobs.load(doc.blob_ref) if doc.blob_ref else b""

        # 1. chunk + embed -----------------------------------------------------
        chunks = await self._chunk_and_embed(session, doc, trace, blob, is_pdf)
        full_text = "\n".join(c.text for c in chunks)

        if is_pdf and not full_text.strip():
            # No text layer at all → OCR territory. Stop before spending tokens.
            doc.status = "needs_ocr"
            await self._event(session, doc, "ocr_check", "finished", reason="empty_text_layer")
            await tracing.finish_trace(session, trace, ok=True)
            return

        # 2. classify ----------------------------------------------------------
        classify = await self._classify(session, doc, trace, blob, is_pdf, full_text, cost)
        doc.doc_type = classify.doc_type
        if classify.doc_type != "factsheet":
            # Non-factsheets are still searchable via their chunks (fallback path).
            doc.status = "ready"
            await self._event(session, doc, "classify", "finished", doc_type=classify.doc_type,
                              note="non_factsheet_ready")
            await tracing.finish_trace(session, trace, ok=True)
            return

        # 3. parallel extraction (budget-gated) --------------------------------
        if await self._tripped(session, doc, trace, cost):
            return
        identity, stats, grid_votes = await self._extract_all(session, doc, trace, blob, is_pdf, cost)
        if await self._tripped(session, doc, trace, cost):
            return

        # 4. vote-merge grid ---------------------------------------------------
        merged, ytd_by_year = self._merge_grid(grid_votes)

        # 5. verify (pure) -----------------------------------------------------
        verified = self._verify_cells(merged, ytd_by_year, full_text, len(grid_votes))
        fact_specs = self._verify_facts(identity, stats, full_text)

        # 6. resolve entities --------------------------------------------------
        resolved = await self._resolve_entity(session, doc, trace, identity, cost)
        if resolved is None:
            doc.status = "needs_review"
            await self._review(session, kind="field", ref_table="documents", ref_id=doc.id,
                               failing_check="missing_fund_name")
            await self._event(session, doc, "resolve", "finished", note="missing_fund_name")
            await tracing.finish_trace(session, trace, ok=True)
            return
        fund, share_class, merge_review = resolved

        # 7. persist facts -----------------------------------------------------
        flagged = await self._persist(session, doc, fund, share_class, verified, fact_specs)

        # 8. final status — flagged fields OR an uncertain merge route to review.
        needs_review = flagged > 0 or merge_review
        doc.status = "needs_review" if needs_review else "ready"
        await self._event(session, doc, "persist", "finished", flagged=flagged,
                          merge_review=merge_review, final_status=doc.status)
        await tracing.finish_trace(session, trace, ok=True)

    # ── stage 1: chunk + embed ────────────────────────────────────────────────
    async def _chunk_and_embed(
        self, session: AsyncSession, doc: Document, trace: Trace, blob: bytes, is_pdf: bool
    ) -> list[DocChunk]:
        async with tracing.span(session, trace.id, "chunk_embed"):
            await self._event(session, doc, "chunk", "started")
            chunks: list[DocChunk] = []
            if is_pdf:
                reader = PdfReader(io.BytesIO(blob))
                for page_no, page in enumerate(reader.pages, start=1):
                    text = page.extract_text() or ""
                    chunks.append(DocChunk(document_id=doc.id, page=page_no, text=text))
            else:
                text = blob.decode("utf-8", errors="replace")
                chunks.append(DocChunk(document_id=doc.id, page=1, text=text))
            for chunk in chunks:
                session.add(chunk)
            await session.flush()

            # Embed in ONE batch; embedding failure is non-fatal (search degrades).
            try:
                vectors = await self._llm.embed([c.text for c in chunks])
                for chunk, vector in zip(chunks, vectors, strict=True):
                    chunk.embedding = vector
                await session.flush()
            except Exception as exc:  # noqa: BLE001 — degrade, don't fail the pipeline
                log.warning("pipeline.embed_failed", document_id=str(doc.id), error=str(exc))
                await self._event(session, doc, "embed", "failed", error=str(exc))
            await self._event(session, doc, "chunk", "finished", pages=len(chunks))
            return chunks

    # ── stage 2: classify ─────────────────────────────────────────────────────
    async def _classify(
        self, session: AsyncSession, doc: Document, trace: Trace, blob: bytes, is_pdf: bool,
        full_text: str, cost: _CostMeter,
    ) -> ClassifyResult:
        async with tracing.span(session, trace.id, "classify") as sp:
            await self._event(session, doc, "classify", "started")
            async with self._record_on_error(session, sp.id, "classify", self._settings.model_classify):
                result = await self._extract(
                    ClassifyResult, "classify", blob if is_pdf else None,
                    None if is_pdf else full_text, self._settings.model_classify, doc.name,
                )
            await self._record(session, sp.id, "classify", result, cost)
            return result.parsed

    # ── stage 3: parallel extract ──────────────────────────────────────────────
    async def _extract_all(
        self, session: AsyncSession, doc: Document, trace: Trace, blob: bytes, is_pdf: bool,
        cost: _CostMeter,
    ) -> tuple[FundIdentity, ReportedStats, list[StructuredResult[ReturnsGrid]]]:
        pdf_arg = blob if is_pdf else None
        text_arg = None if is_pdf else blob.decode("utf-8", errors="replace")
        model = self._settings.model_extract

        async def grid_vote() -> StructuredResult[ReturnsGrid]:
            return await self._extract(ReturnsGrid, "grid", pdf_arg, text_arg, model, doc.name,
                                       want_logprobs=True)

        async with tracing.span(session, trace.id, "extract") as sp:
            await self._event(session, doc, "extract", "started", votes=self._settings.grid_votes)
            # Futures (not bare gather) so each result keeps its concrete StructuredResult[T]
            # type — identity ∥ stats ∥ N grid votes all run concurrently.
            identity_task = asyncio.ensure_future(
                self._extract(FundIdentity, "identity", pdf_arg, text_arg, model, doc.name)
            )
            stats_task = asyncio.ensure_future(
                self._extract(ReportedStats, "stats", pdf_arg, text_arg, model, doc.name)
            )
            grid_tasks = [asyncio.ensure_future(grid_vote()) for _ in range(self._settings.grid_votes)]
            async with self._record_on_error(session, sp.id, "extract", model):
                await asyncio.gather(identity_task, stats_task, *grid_tasks)
            identity_r = identity_task.result()
            stats_r = stats_task.result()
            grid_rs = [t.result() for t in grid_tasks]
            await self._record(session, sp.id, "extract_identity", identity_r, cost)
            await self._record(session, sp.id, "extract_stats", stats_r, cost)
            for grid_r in grid_rs:
                await self._record(session, sp.id, "extract_grid", grid_r, cost,
                                   prompt_key="grid")
            await self._event(session, doc, "extract", "finished")
            return identity_r.parsed, stats_r.parsed, grid_rs

    # ── stage 4: vote-merge ────────────────────────────────────────────────────
    def _merge_grid(
        self, votes: Sequence[StructuredResult[ReturnsGrid]]
    ) -> tuple[list[MergedCell], dict[int, float | None]]:
        total = len(votes)
        majority_floor = total // 2  # strict majority requires > this

        # Gather every (year,month) cell across votes, plus per-vote logprob.
        cell_buckets: dict[tuple[int, int], list[tuple[float | None, bool, str | None, int | None]]] = {}
        logprobs: list[float] = []
        for vote in votes:
            if vote.logprob_confidence is not None:
                logprobs.append(vote.logprob_confidence)
            for cell in vote.parsed.cells:
                key = (cell.year, cell.month)
                cell_buckets.setdefault(key, []).append(
                    (cell.value, cell.is_estimate, cell.source_quote, cell.page)
                )

        mean_logprob = sum(logprobs) / len(logprobs) if logprobs else None

        merged: list[MergedCell] = []
        for (year, month), entries in sorted(cell_buckets.items()):
            winner, agreement = self._vote_value([e[0] for e in entries])
            # First entry whose value matches the winning value supplies quote/page/estimate.
            chosen = next(
                (e for e in entries if self._same_value(e[0], winner)), entries[0]
            )
            merged.append(
                MergedCell(
                    year=year,
                    month=month,
                    value=winner,
                    is_estimate=chosen[1],
                    source_quote=chosen[2],
                    page=chosen[3],
                    vote_agreement=agreement,
                    vote_disagreement=agreement <= majority_floor,
                    logprob_conf=mean_logprob,
                )
            )

        ytd_by_year = self._merge_ytd(votes)
        return merged, ytd_by_year

    def _merge_ytd(self, votes: Sequence[StructuredResult[ReturnsGrid]]) -> dict[int, float | None]:
        buckets: dict[int, list[float | None]] = {}
        for vote in votes:
            for cell in vote.parsed.ytd:
                buckets.setdefault(cell.year, []).append(cell.value)
        return {year: self._vote_value(values)[0] for year, values in buckets.items()}

    def _vote_value(self, values: Sequence[float | None]) -> tuple[float | None, int]:
        """Majority vote over near-equal floats. Returns (winning_value, count)."""
        groups: list[tuple[float | None, int]] = []
        for value in values:
            for idx, (rep, count) in enumerate(groups):
                if self._same_value(value, rep):
                    groups[idx] = (rep, count + 1)
                    break
            else:
                groups.append((value, 1))
        # Highest count wins; ties keep first-seen order (stable max).
        best = max(range(len(groups)), key=lambda i: groups[i][1])
        return groups[best]

    @staticmethod
    def _same_value(a: float | None, b: float | None) -> bool:
        if a is None or b is None:
            return a is None and b is None
        return abs(a - b) <= _VALUE_EPS

    # ── stage 5: verify ────────────────────────────────────────────────────────
    def _verify_cells(
        self, merged: list[MergedCell], ytd_by_year: dict[int, float | None],
        full_text: str, total_votes: int,
    ) -> list[VerifiedCell]:
        # Per-year YTD arithmetic check → only marks cells when equal is explicitly False.
        ytd_failed: set[int] = set()
        years = {cell.year for cell in merged}
        for year in years:
            months = {c.month: c.value for c in merged if c.year == year}
            check = verification.ytd_check(months, ytd_by_year.get(year))
            if check.equal is False:
                ytd_failed.add(year)

        verified: list[VerifiedCell] = []
        for cell in merged:
            if cell.value is None:
                # Null cells are not persisted, but carry them so callers can see structure.
                verified.append(VerifiedCell(cell, "verified", None, "low"))
                continue
            quote_verified = (
                verification.quote_in_text(cell.source_quote, full_text)
                if cell.source_quote else False
            )
            value_consistent = (
                verification.value_matches_quote(cell.value, cell.source_quote)
                if cell.source_quote else None
            )
            sane = verification.sane_monthly_return(cell.value)

            reason = self._first_cell_reason(
                cell, quote_verified, value_consistent, sane, cell.year in ytd_failed
            )
            if value_consistent is False:
                status = "mismatch"
            elif reason is not None:
                status = "flagged"
            else:
                status = "verified"
            conf = confidence.combine_confidence(
                quote_verified=quote_verified,
                value_consistent=value_consistent,
                vote_agreement=cell.vote_agreement,
                total_votes=total_votes,
                logprob_conf=cell.logprob_conf,
                model_label=None,
            )
            verified.append(VerifiedCell(cell, status, reason, conf))
        return verified

    @staticmethod
    def _first_cell_reason(
        cell: MergedCell, quote_verified: bool, value_consistent: bool | None,
        sane: bool, ytd_failed: bool,
    ) -> str | None:
        """First failing check, in priority order, or None if all pass."""
        if value_consistent is False:
            return "value_quote_mismatch"
        if not quote_verified:
            return "quote_not_in_text"
        if not sane:
            return "insane_monthly_return"
        if cell.vote_disagreement:
            return "vote_disagreement"
        if ytd_failed:
            return "ytd_mismatch"
        return None

    def _verify_facts(
        self, identity: FundIdentity, stats: ReportedStats, full_text: str
    ) -> list[_FactSpec]:
        specs: list[_FactSpec] = []
        # (fact_key, prov-field) for the identity-derived facts.
        num_fields: list[tuple[str, ProvNum]] = [
            ("management_fee_pct", identity.management_fee_pct),
            ("incentive_fee_pct", identity.incentive_fee_pct),
            ("notice_days", identity.notice_days),
            ("lockup_months", identity.lockup_months),
            ("gate_pct", identity.gate_pct),
        ]
        str_fields: list[tuple[str, ProvStr]] = [
            ("hurdle", identity.hurdle),
            ("high_water_mark", identity.high_water_mark),
            ("redemption_frequency", identity.redemption_frequency),
            ("administrator", identity.administrator),
            ("auditor", identity.auditor),
            ("prime_brokers", identity.prime_brokers),
            ("fund_aum", identity.fund_aum),
            ("firm_aum", identity.firm_aum),
            ("strategy", identity.strategy),
        ]
        for key, prov in num_fields:
            spec = self._fact_from_num(key, prov, full_text)
            if spec is not None:
                specs.append(spec)
        for key, prov_s in str_fields:
            spec = self._fact_from_str(key, prov_s, full_text)
            if spec is not None:
                specs.append(spec)
        return specs

    def _fact_from_num(self, key: str, prov: ProvNum, full_text: str) -> _FactSpec | None:
        if prov.value is None:
            return None
        quote_verified = verification.quote_in_text(prov.source_quote, full_text) \
            if prov.source_quote else False
        value_consistent = verification.value_matches_quote(prov.value, prov.source_quote) \
            if prov.source_quote else None
        status, reason = self._fact_status(quote_verified, value_consistent)
        conf = confidence.combine_confidence(
            quote_verified=quote_verified, value_consistent=value_consistent,
            vote_agreement=None, total_votes=0, logprob_conf=None, model_label=prov.confidence,
        )
        return _FactSpec(key, None, prov.value, prov.source_quote, prov.page, conf, status, reason)

    def _fact_from_str(self, key: str, prov: ProvStr, full_text: str) -> _FactSpec | None:
        if prov.value is None:
            return None
        quote_verified = verification.quote_in_text(prov.source_quote, full_text) \
            if prov.source_quote else False
        status, reason = self._fact_status(quote_verified, None)
        conf = confidence.combine_confidence(
            quote_verified=quote_verified, value_consistent=None,
            vote_agreement=None, total_votes=0, logprob_conf=None, model_label=prov.confidence,
        )
        return _FactSpec(key, prov.value, None, prov.source_quote, prov.page, conf, status, reason)

    @staticmethod
    def _fact_status(quote_verified: bool, value_consistent: bool | None) -> tuple[str, str | None]:
        if value_consistent is False:
            return "mismatch", "value_quote_mismatch"
        if not quote_verified:
            return "flagged", "quote_not_in_text"
        return "verified", None

    # ── stage 6: entity resolution ─────────────────────────────────────────────
    async def _resolve_entity(
        self, session: AsyncSession, doc: Document, trace: Trace, identity: FundIdentity,
        cost: _CostMeter,
    ) -> tuple[Fund, FundShareClass, bool] | None:
        """Returns (fund, share_class, raised_merge_review) or None on missing name."""
        raw_name = identity.fund_name.value
        if raw_name is None:
            return None
        async with tracing.span(session, trace.id, "resolve") as sp:
            await self._event(session, doc, "resolve", "started")
            norm = normalization.normalize_name(raw_name)

            # Exact alias hit (case-insensitive) short-circuits matching.
            alias_fund = await self._alias_lookup(session, raw_name)
            if alias_fund is not None:
                fund, decided_by, review = alias_fund, "exact", False
            else:
                fund, decided_by, review = await self._match_or_create(
                    session, sp.id, doc, raw_name, norm, cost
                )

            share_class = await self._ensure_share_class(session, fund, identity, norm)
            alias = await self._ensure_alias(session, fund, doc, raw_name, decided_by)
            raised_review = False
            if review and alias is not None:
                await self._review(
                    session, kind="merge", ref_table="fund_aliases", ref_id=alias.id,
                    failing_check="uncertain_merge",
                    suggested_value={"target": raw_name, "fund_id": str(fund.id),
                                     "fingerprint": norm.fingerprint},
                )
                raised_review = True
            await self._event(session, doc, "resolve", "finished", decided_by=decided_by,
                              fund_id=str(fund.id))
            return fund, share_class, raised_review

    async def _alias_lookup(self, session: AsyncSession, raw_name: str) -> Fund | None:
        stmt = (
            select(Fund)
            .join(FundAlias, FundAlias.fund_id == Fund.id)
            .where(func.lower(FundAlias.alias) == raw_name.lower())
            .limit(1)
        )
        result: Fund | None = await session.scalar(stmt)
        return result

    async def _match_or_create(
        self, session: AsyncSession, span_id: int | None, doc: Document, raw_name: str,
        norm: normalization.NormalizedName, cost: _CostMeter,
    ) -> tuple[Fund, str, bool]:
        funds = list(await session.scalars(select(Fund)))
        if funds:
            # funds non-empty ⇒ candidates non-empty ⇒ best_candidates yields ≥1 row.
            candidates = [matching.Candidate(ref_id=str(f.id), name=f.canonical_name) for f in funds]
            # Compare base-to-base: candidates store the suffix-stripped base (canonical_name
            # = norm.base at creation), so the target must also be its base, else legal
            # suffixes ("Fund Ltd") count as distinguishing tokens under the order-sensitive
            # metric and tank a legitimate same-fund match.
            ranked = matching.best_candidates(norm.base or raw_name, candidates)
            top_candidate, top_score = ranked[0]
            decision = matching.decide(top_score)
            by_id = {str(f.id): f for f in funds}
            if decision is matching.MatchDecision.AUTO:
                return by_id[top_candidate.ref_id], "fuzzy", False
            if decision is matching.MatchDecision.GRAY:
                picked = await self._gray_select(session, span_id, doc, raw_name, ranked, cost)
                if picked is not None:
                    return by_id[picked.ref_id], "llm", True
                return self._new_fund(session, norm, raw_name), "llm", True
        return self._new_fund(session, norm, raw_name), "fuzzy", False

    async def _gray_select(
        self, session: AsyncSession, span_id: int | None, doc: Document, raw_name: str,
        ranked: list[tuple[matching.Candidate, float]], cost: _CostMeter,
    ) -> matching.Candidate | None:
        listing = "\n".join(f"{i}. {c.name}" for i, (c, _score) in enumerate(ranked, start=1))
        user_text = f"TARGET: {raw_name}\n\nCANDIDATES:\n{listing}"
        async with self._record_on_error(session, span_id, "er_selection", self._settings.model_agent):
            result = await self._extract(
                ErSelection, "er_selection", None, user_text, self._settings.model_agent, doc.name,
            )
        await self._record(session, span_id, "er_selection", result, cost)
        idx = result.parsed.matched_index
        if idx is not None and 1 <= idx <= len(ranked):
            return ranked[idx - 1][0]
        return None

    def _new_fund(
        self, session: AsyncSession, norm: normalization.NormalizedName, raw_name: str
    ) -> Fund:
        fund = Fund(canonical_name=norm.base or raw_name)
        session.add(fund)
        return fund

    async def _ensure_share_class(
        self, session: AsyncSession, fund: Fund, identity: FundIdentity,
        norm: normalization.NormalizedName,
    ) -> FundShareClass:
        await session.flush()  # ensure fund.id is populated
        share_class = (identity.share_class.value or norm.share_class or "").strip()
        currency = (identity.currency.value or norm.currency or "USD").strip() or "USD"
        existing = await session.scalar(
            select(FundShareClass).where(
                FundShareClass.fund_id == fund.id,
                FundShareClass.share_class == share_class,
                FundShareClass.currency == currency,
            )
        )
        if existing is not None:
            return existing
        row = FundShareClass(fund_id=fund.id, share_class=share_class, currency=currency)
        session.add(row)
        await session.flush()
        return row

    async def _ensure_alias(
        self, session: AsyncSession, fund: Fund, doc: Document, raw_name: str, decided_by: str
    ) -> FundAlias | None:

        existing = await session.scalar(
            select(FundAlias).where(func.lower(FundAlias.alias) == raw_name.lower()).limit(1)
        )
        if existing is not None:
            return existing
        alias = FundAlias(fund_id=fund.id, alias=raw_name, source_document_id=doc.id,
                          decided_by=decided_by)
        session.add(alias)
        await session.flush()
        return alias

    # ── stage 7: persist ───────────────────────────────────────────────────────
    async def _persist(
        self, session: AsyncSession, doc: Document, fund: Fund, share_class: FundShareClass,
        verified: list[VerifiedCell], fact_specs: list[_FactSpec],
    ) -> int:
        flagged = 0
        # Strategy is also stored on the Fund row.
        for spec in fact_specs:
            if spec.key == "strategy" and spec.value_text and fund.strategy is None:
                fund.strategy = spec.value_text

        for vcell in verified:
            cell = vcell.merged
            if cell.value is None:
                continue
            if vcell.status in {"flagged", "mismatch"}:
                flagged += 1
            await self._persist_return(session, doc, share_class, vcell)

        for spec in fact_specs:
            if spec.status in {"flagged", "mismatch"}:
                flagged += 1
            await self._persist_fact(session, doc, fund, spec)
        return flagged

    async def _persist_return(
        self, session: AsyncSession, doc: Document, share_class: FundShareClass, vcell: VerifiedCell
    ) -> None:
        cell = vcell.merged
        assert cell.value is not None  # callers filter Nones
        existing = await session.scalar(
            select(MonthlyReturn).where(
                MonthlyReturn.share_class_id == share_class.id,
                MonthlyReturn.year == cell.year,
                MonthlyReturn.month == cell.month,
                MonthlyReturn.superseded_by.is_(None),
            )
        )
        # New estimate of an already-final month → store retired immediately (keep
        # history, the final figure stays live). Everything else makes the new row live.
        keep_existing_live = existing is not None and not existing.is_estimate and cell.is_estimate
        new_row = MonthlyReturn(
            share_class_id=share_class.id, year=cell.year, month=cell.month,
            return_decimal=cell.value, is_estimate=cell.is_estimate,
            vote_agreement=cell.vote_agreement, source_document_id=doc.id,
            source_page=cell.page, source_quote=cell.source_quote,
            confidence=vcell.confidence, logprob_confidence=cell.logprob_conf,
            status=vcell.status, flag_reason=vcell.flag_reason,
            superseded_by=existing.id if (keep_existing_live and existing is not None) else None,
        )
        if existing is not None and not keep_existing_live:
            # The new row supersedes the old live row. Insert it RETIRED first (FK needs
            # it to exist), retire the old row pointing at it, then promote the new row —
            # three flushes so the partial unique index never sees two live rows.
            new_row.superseded_by = existing.id  # temporarily retired
            session.add(new_row)
            await session.flush()
            existing.superseded_by = new_row.id
            await session.flush()
            new_row.superseded_by = None
            await session.flush()
        else:
            session.add(new_row)
            await session.flush()

        if not keep_existing_live:
            await self._review_for_flag(session, "monthly_returns", new_row.id, vcell.status,
                                        vcell.flag_reason)

    async def _persist_fact(
        self, session: AsyncSession, doc: Document, fund: Fund, spec: _FactSpec
    ) -> None:
        existing = await session.scalar(
            select(FundFact).where(
                FundFact.fund_id == fund.id, FundFact.key == spec.key,
                FundFact.as_of_date.is_(None),
            )
        )
        if existing is None:
            fact = FundFact(fund_id=fund.id, key=spec.key)
            session.add(fact)
        else:
            fact = existing
        fact.value_text = spec.value_text
        fact.value_numeric = spec.value_numeric
        fact.source_quote = spec.source_quote
        fact.source_page = spec.page
        fact.confidence = spec.confidence
        fact.status = spec.status
        fact.flag_reason = spec.flag_reason
        fact.source_document_id = doc.id
        await session.flush()
        await self._review_for_flag(session, "fund_facts", fact.id, spec.status, spec.flag_reason)

    # ── budget breaker ─────────────────────────────────────────────────────────
    async def _tripped(
        self, session: AsyncSession, doc: Document, trace: Trace, cost: _CostMeter
    ) -> bool:
        if not cost.exceeded:
            return False
        doc.status = "needs_review"
        await self._review(session, kind="field", ref_table="documents", ref_id=doc.id,
                           failing_check="budget_exceeded",
                           suggested_value={"spent_usd": round(cost.spent, 6),
                                            "budget_usd": cost.budget})
        await self._event(session, doc, "budget", "finished", note="budget_exceeded",
                          spent_usd=round(cost.spent, 6))
        await tracing.finish_trace(session, trace, ok=True)
        return True

    # ── shared helpers ─────────────────────────────────────────────────────────
    async def _extract[T: BaseModel](
        self, schema: type[T], prompt_key: str, pdf_bytes: bytes | None,
        user_text: str | None, model: str, pdf_name: str, *, want_logprobs: bool = False,
    ) -> StructuredResult[T]:
        return await self._llm.extract_structured(
            schema=schema, system=PROMPTS[prompt_key], user_text=user_text,
            pdf_bytes=pdf_bytes, pdf_name=pdf_name, model=model,
            want_logprobs=want_logprobs, prompt_cache_key=prompt_key,
        )

    async def _record(
        self, session: AsyncSession, span_id: int | None, purpose: str,
        result: StructuredResult[BaseModel], cost: _CostMeter, *, prompt_key: str | None = None,
    ) -> None:
        cost.add(result.usage)
        key = prompt_key or purpose.replace("extract_", "")
        version = prompt_version(key) if key in PROMPTS else None
        await tracing.record_llm_call(
            session, span_id=span_id, purpose=purpose, usage=result.usage, prompt_version=version
        )

    @asynccontextmanager
    async def _record_on_error(
        self, session: AsyncSession, span_id: int | None, purpose: str, model: str
    ) -> AsyncIterator[None]:
        """Record an error-status llm_call if the wrapped LLM call raises, then re-raise.

        The success path is untouched (the caller still records the real usage afterward); only a
        raised/failed call writes an error row here so a failed model call leaves a trace.
        """
        try:
            yield
        except Exception as exc:
            await tracing.record_llm_error(
                session, span_id=span_id, purpose=purpose, model=model, error=exc
            )
            raise

    async def _event(
        self, session: AsyncSession, doc: Document, stage: str, status: str, **detail: object
    ) -> None:
        from app.adapters.orm import PipelineEvent

        session.add(PipelineEvent(document_id=doc.id, stage=stage, status=status, detail=detail))
        await session.flush()

    async def _review(
        self, session: AsyncSession, *, kind: str, ref_table: str, ref_id: uuid.UUID,
        failing_check: str, suggested_value: dict[str, object] | None = None,
    ) -> None:
        session.add(ReviewItem(kind=kind, ref_table=ref_table, ref_id=ref_id,
                               failing_check=failing_check, suggested_value=suggested_value or {}))
        await session.flush()

    async def _review_for_flag(
        self, session: AsyncSession, ref_table: str, ref_id: uuid.UUID, status: str,
        flag_reason: str | None,
    ) -> None:
        """Raise a field review item when a persisted row is flagged/mismatched."""
        if status in {"flagged", "mismatch"}:
            await self._review(session, kind="field", ref_table=ref_table, ref_id=ref_id,
                               failing_check=flag_reason or "unverified")


class _CostMeter:
    """Accumulates LLM cost across a run; ``exceeded`` once it passes the budget."""

    def __init__(self, budget: float) -> None:
        self.budget = budget
        self.spent = 0.0

    def add(self, usage: LLMUsage) -> None:
        self.spent += float(usage.cost_usd)

    @property
    def exceeded(self) -> bool:
        return self.spent > self.budget
