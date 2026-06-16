"""MemoService — build a deterministic fact ledger, drive the LLM to explain the ranking and
write an IC-style memo section-by-section, verify every claim fail-closed, and persist the memo
+ claims for the audit drawer.

The thesis: the LLM never computes or re-ranks — ranks/scores come
from B3's screening. The LLM narrates the ledger; ``app.domain.memo_verify`` checks every number
on the way out (PCN, fail-closed). Generation is outline-first, section-by-section, the same
ledger injected into every call (prevents cross-section numeric drift). Whatever fails after one
regeneration pass ships *visibly flagged* — honest fail-closed is the feature.

Tracing mirrors ``app/features/ask/service.py``: a ``memo_generate`` trace, one span + llm_call
per LLM call, finished ok/error.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import (
    Benchmark,
    Dataset,
    Mandate,
    Memo,
    MemoClaim,
    MemoClaimRef,
    MetricFact,
    Screening,
    Trace,
    UniverseFund,
)
from app.adapters.protocols import LLMClient
from app.core.errors import AppError, NotFoundError
from app.core.tracing import finish_trace, record_llm_call, record_llm_error, span, start_trace
from app.domain.memo_verify import ResolvedRef, Verdict, verify_claim
from app.features.memo.read_models import (
    BenchmarkEvidence,
    BlockDetail,
    BlockStatuses,
    ClaimDetail,
    ClaimRefIn,
    ClaimRefOut,
    ClaimStatus,
    FactEvidence,
    FieldEvidence,
    Ledger,
    LedgerBenchmark,
    LedgerFact,
    LedgerFund,
    LedgerScreening,
    MemoDetail,
    MemoList,
    MemoListItem,
    MemoSection,
    MemoStats,
    RankedShortlist,
    SectionDetail,
)

# The fixed memo outline. Names are binding — they key the
# persisted sections, the verifier's section_kind, and the markdown headers. ``data_appendix``
# is appended deterministically (no LLM call).
SECTION_OUTLINE: list[tuple[str, str]] = [
    ("exec_summary", "Executive Summary"),
    ("key_terms", "Key Terms"),
    ("performance", "Performance vs Benchmark"),
    ("risks_mitigants", "Risks and Mitigating Factors"),
    ("fees_liquidity_vs_mandate", "Fees & Effective Liquidity vs Mandate"),
    ("recommendation", "Recommendation"),
]
_APPENDIX = ("data_appendix", "Data Appendix")
_STATUSES = ("verified", "mismatch", "unverified", "sourced", "opinion")

_TSchema = TypeVar("_TSchema", bound=BaseModel)

_RANK_SYSTEM = (
    "You explain a deterministic ranking produced by code; you NEVER re-rank, re-score, or "
    "invent funds. Every fund_id and fact_id you cite MUST appear in the provided ledger, and "
    "each fund's rank MUST equal the screening rank in the ledger exactly. Note on ordering: the "
    "ledger order reflects the code's ranking, not your judgement — do not reorder on position "
    "bias. Output only the structured shortlist."
)
_SECTION_SYSTEM = (
    "You are writing one section of an institutional IC memo, in the measured voice of an "
    "allocator's staff memo (SFERS/NEPC calibrated). You narrate the provided fact ledger; you "
    "NEVER compute or alter a number. Every numeric claim MUST carry a ref to the exact ledger "
    "fact_id (ref_type='fact'), a fund field (ref_type='field', field_key), or the benchmark "
    "(ref_type='benchmark', benchmark_id). Qualitative claims may carry a 'field' ref to the "
    "fund's notes or no ref. Opinions are NOT allowed in the performance section — every "
    "performance sentence must be fact-backed."
)


class _MemoConflict(AppError):
    status_code = 409
    code = "invalid_state"


class _MemoGenerationError(AppError):
    status_code = 502
    code = "memo_generation_failed"


@dataclass
class _ResolvedClaim:
    """A verified claim ready to persist: text, section, block, verdict, and resolved refs."""

    section: str
    block_idx: int
    claim_text: str
    verdict: Verdict
    ref_rows: list[MemoClaimRef] = field(default_factory=list)


class MemoService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        llm: LLMClient,
        settings_model: str,
    ) -> None:
        self._sf = session_factory
        self._llm = llm
        self._model = settings_model

    # ── ledger ────────────────────────────────────────────────────────────────
    async def build_ledger(self, mandate_id: uuid.UUID) -> Ledger:
        async with self._sf() as s:
            mandate = await s.get(Mandate, mandate_id)
            if mandate is None:
                raise NotFoundError("mandate not found", mandate_id=str(mandate_id))
            ds = await s.get(Dataset, mandate.dataset_id)
            if ds is None:  # pragma: no cover - FK guarantees the dataset exists
                raise NotFoundError("dataset not found", dataset_id=str(mandate.dataset_id))
            if ds.status != "ready" or ds.current_metrics_run_id is None:
                raise _MemoConflict(f"dataset is {ds.status}; memo needs a ready dataset")

            screenings = (await s.execute(
                select(Screening, UniverseFund)
                .join(UniverseFund, UniverseFund.id == Screening.universe_fund_id)
                .where(Screening.mandate_id == mandate_id)
            )).all()
            if not screenings:
                raise _MemoConflict("mandate has no screenings; run screening first")

            facts = (await s.execute(
                select(MetricFact).where(MetricFact.run_id == ds.current_metrics_run_id)
            )).scalars().all()
            benchmark = await self._ledger_benchmark(s, facts)

        facts_by_fund: dict[uuid.UUID, list[MetricFact]] = {}
        for fact in facts:
            facts_by_fund.setdefault(fact.universe_fund_id, []).append(fact)

        funds = [
            _ledger_fund(sc, fund, facts_by_fund.get(fund.id, []))
            for sc, fund in screenings
        ]
        # screening-ordered: passers first (by rank), then non-passers (by name).
        funds.sort(key=lambda f: (not f.screening.passed,
                                  f.screening.rank if f.screening.rank is not None else 10**9,
                                  f.name))
        return Ledger(
            mandate_id=str(mandate_id), dataset_id=str(mandate.dataset_id),
            mandate_params=dict(mandate.params or {}), benchmark=benchmark,
            rf_source=_rf_source(facts), funds=funds,
        )

    async def _ledger_benchmark(
        self, s: AsyncSession, facts: Sequence[MetricFact]
    ) -> LedgerBenchmark:
        bid = next((f.benchmark_id for f in facts if f.benchmark_id is not None), None)
        if bid is None:
            return LedgerBenchmark(id=None, series=None, source=None, window=[None, None])
        bench = await s.get(Benchmark, bid)
        window = _benchmark_window(facts)
        return LedgerBenchmark(
            id=str(bid), series=bench.series if bench else None,
            source=bench.source if bench else None, window=window,
        )

    # ── generation (SSE source + persistence) ─────────────────────────────────
    async def generate(self, mandate_id: uuid.UUID) -> AsyncIterator[dict[str, object]]:
        ledger = await self.build_ledger(mandate_id)
        async with self._sf() as s:
            trace = await start_trace(s, kind="memo_generate", ref_id=mandate_id)
            memo = Memo(mandate_id=mandate_id, model=self._model, trace_id=trace.id, sections={})
            s.add(memo)
            await s.flush()
            await s.commit()
            memo_id, trace_id = memo.id, trace.id

        ok = True
        try:
            shortlist = await self._ranked_shortlist(ledger, trace_id)
            sections_payload: dict[str, object] = {"shortlist": shortlist.model_dump()}
            section_records: list[tuple[str, MemoSection, list[_ResolvedClaim]]] = []

            for index, (name, _title) in enumerate(SECTION_OUTLINE):
                section, claims = await self._build_section(ledger, shortlist, name, trace_id)
                await self._persist_section(memo_id, name, section, claims, replace=False)
                section_records.append((name, section, claims))
                sections_payload[name] = section.model_dump()
                yield _section_event(index, name, section, claims)

            # the deterministic appendix (no LLM call) — a per-fund metric table.
            appendix = _appendix_section(ledger)
            await self._persist_section(memo_id, _APPENDIX[0], appendix, [], replace=False)
            sections_payload[_APPENDIX[0]] = appendix.model_dump()
            yield _section_event(len(SECTION_OUTLINE), _APPENDIX[0], appendix, [])

            # regen pass: any section with mismatch|unverified claims → one re-call + re-verify.
            regenerated = await self._regen_pass(
                ledger, shortlist, section_records, memo_id, sections_payload, trace_id
            )
            for index, name, section, claims in regenerated:
                yield _section_event(index, name, section, claims, regenerated=True)

            stats = await self._memo_stats(memo_id)
            await self._finalize(memo_id, sections_payload)
        except Exception:
            ok = False
            raise
        finally:
            async with self._sf() as s:
                trace_row = await s.get(Trace, trace_id)
                if trace_row is not None:  # pragma: no branch - the trace row always exists
                    await finish_trace(s, trace_row, ok=ok)
                    await s.commit()

        yield {"type": "done", "memo_id": str(memo_id), "stats": stats.model_dump()}

    async def _ranked_shortlist(
        self, ledger: Ledger, trace_id: uuid.UUID
    ) -> RankedShortlist:
        """Call 1: explain the ranking. Validate fund/fact ids + rank fidelity; ONE retry with the
        error appended; still bad → 502."""
        fund_ids = {f.fund_id for f in ledger.funds}
        fact_ids = {fact.id for f in ledger.funds for fact in f.facts}
        ranks = {f.fund_id: f.screening.rank for f in ledger.funds}
        user = ledger.model_dump_json()
        last_error = ""
        for attempt in range(2):
            system = _RANK_SYSTEM if attempt == 0 else f"{_RANK_SYSTEM}\n\nPREVIOUS ERROR: {last_error}"
            parsed = await self._call(
                RankedShortlist, system=system, user=user,
                trace_id=trace_id, purpose="memo_rank",
            )
            error = _validate_shortlist(parsed, fund_ids, fact_ids, ranks)
            if error is None:
                return parsed
            last_error = error
        raise _MemoGenerationError("ranked shortlist failed validation after retry", detail=last_error)

    async def _build_section(
        self, ledger: Ledger, shortlist: RankedShortlist, name: str, trace_id: uuid.UUID,
        *, extra_error: str | None = None,
    ) -> tuple[MemoSection, list[_ResolvedClaim]]:
        title = dict(SECTION_OUTLINE)[name]
        system = _SECTION_SYSTEM
        if extra_error is not None:
            system = f"{_SECTION_SYSTEM}\n\nVERIFIER ERRORS TO FIX: {extra_error}"
        user = (
            f"SECTION: {name} — {title}\n\nLEDGER:\n{ledger.model_dump_json()}\n\n"
            f"RANKED SHORTLIST:\n{shortlist.model_dump_json()}"
        )
        section = await self._call(
            MemoSection, system=system, user=user, trace_id=trace_id, purpose=f"memo_section:{name}",
        )
        claims = await self._verify_section(ledger, name, section)
        return section, claims

    async def _verify_section(
        self, ledger: Ledger, name: str, section: MemoSection
    ) -> list[_ResolvedClaim]:
        resolver = _RefResolver(ledger)
        out: list[_ResolvedClaim] = []
        for block_idx, block in enumerate(section.blocks):
            for claim in block.claims:
                resolved, rows = resolver.resolve(claim.refs)
                verdict = verify_claim(claim.claim_text, resolved, section_kind=name)
                out.append(_ResolvedClaim(
                    section=name, block_idx=block_idx, claim_text=claim.claim_text,
                    verdict=verdict, ref_rows=rows,
                ))
        return out

    async def _regen_pass(
        self, ledger: Ledger, shortlist: RankedShortlist,
        records: list[tuple[str, MemoSection, list[_ResolvedClaim]]],
        memo_id: uuid.UUID, sections_payload: dict[str, object], trace_id: uuid.UUID,
    ) -> list[tuple[int, str, MemoSection, list[_ResolvedClaim]]]:
        regenerated: list[tuple[int, str, MemoSection, list[_ResolvedClaim]]] = []
        index_of = {name: i for i, (name, _t) in enumerate(SECTION_OUTLINE)}
        for name, _section, claims in records:
            errors = [
                f"{c.claim_text!r}: {c.verdict.status} ({c.verdict.detail.get('reason')})"
                for c in claims if c.verdict.status in ("mismatch", "unverified")
            ]
            if not errors:
                continue
            new_section, new_claims = await self._build_section(
                ledger, shortlist, name, trace_id, extra_error="; ".join(errors),
            )
            await self._persist_section(memo_id, name, new_section, new_claims, replace=True)
            sections_payload[name] = new_section.model_dump()
            regenerated.append((index_of[name], name, new_section, new_claims))
        return regenerated

    # ── persistence ───────────────────────────────────────────────────────────
    async def _persist_section(
        self, memo_id: uuid.UUID, name: str, section: MemoSection,
        claims: list[_ResolvedClaim], *, replace: bool,
    ) -> None:
        async with self._sf() as s:
            if replace:
                # claims are memo-scoped working rows; replace deletes the old section's rows.
                old_ids = (await s.execute(
                    select(MemoClaim.id).where(MemoClaim.memo_id == memo_id,
                                               MemoClaim.section == name)
                )).scalars().all()
                if old_ids:
                    await s.execute(delete(MemoClaimRef).where(MemoClaimRef.claim_id.in_(old_ids)))
                    await s.execute(delete(MemoClaim).where(MemoClaim.id.in_(old_ids)))
            for c in claims:
                claim_row = MemoClaim(
                    memo_id=memo_id, section=c.section, block_idx=c.block_idx,
                    claim_text=c.claim_text, status=c.verdict.status,
                    verifier_detail=c.verdict.detail,
                )
                s.add(claim_row)
                await s.flush()
                for ref in c.ref_rows:
                    ref.claim_id = claim_row.id
                    s.add(ref)
            memo = await s.get(Memo, memo_id)
            if memo is not None:  # pragma: no branch - memo always exists here
                sections = dict(memo.sections or {})
                sections[name] = section.model_dump()
                memo.sections = sections
            await s.commit()

    async def _finalize(self, memo_id: uuid.UUID, sections_payload: dict[str, object]) -> None:
        async with self._sf() as s:
            memo = await s.get(Memo, memo_id)
            if memo is not None:  # pragma: no branch
                memo.sections = sections_payload
            await s.commit()

    async def _memo_stats(self, memo_id: uuid.UUID) -> MemoStats:
        async with self._sf() as s:
            rows = (await s.execute(
                select(MemoClaim.status, func.count(MemoClaim.id))
                .where(MemoClaim.memo_id == memo_id).group_by(MemoClaim.status)
            )).all()
        counts = {status: int(n) for status, n in rows}
        return MemoStats(**{st: counts.get(st, 0) for st in _STATUSES},
                         total=sum(counts.values()))

    # ── LLM helper ────────────────────────────────────────────────────────────
    async def _call(
        self, schema: type[_TSchema], *, system: str, user: str,
        trace_id: uuid.UUID, purpose: str,
    ) -> _TSchema:
        async with self._sf() as s:
            async with span(s, trace_id, purpose) as sp:
                try:
                    result = await self._llm.extract_structured(
                        schema=schema, system=system, user_text=user, model=self._model,
                    )
                except Exception as exc:
                    # A raised model call would otherwise roll back this session and leave NO trace.
                    # Record the error llm_call and commit it so the failed call shows in the trace;
                    # then propagate (generate() marks the trace error + the route surfaces a 502).
                    await record_llm_error(
                        s, span_id=sp.id, purpose=purpose, model=self._model, error=exc
                    )
                    await s.commit()
                    raise
                await record_llm_call(s, span_id=sp.id, purpose=purpose, usage=result.usage)
            await s.commit()
        return result.parsed

    # ── reads ─────────────────────────────────────────────────────────────────
    async def get_memo(self, memo_id: uuid.UUID) -> MemoDetail:
        async with self._sf() as s:
            memo = await s.get(Memo, memo_id)
            if memo is None:
                raise NotFoundError("memo not found", memo_id=str(memo_id))
            claims = (await s.execute(
                select(MemoClaim).where(MemoClaim.memo_id == memo_id)
                .order_by(MemoClaim.section, MemoClaim.block_idx)
            )).scalars().all()
            claim_ids = [c.id for c in claims]
            refs = (await s.execute(
                select(MemoClaimRef).where(MemoClaimRef.claim_id.in_(claim_ids))
            )).scalars().all() if claim_ids else []
            evidence = await _EvidenceLoader(s).load(refs)

        refs_by_claim: dict[uuid.UUID, list[MemoClaimRef]] = {}
        for r in refs:
            refs_by_claim.setdefault(r.claim_id, []).append(r)
        sections = _detail_sections(memo.sections or {}, claims, refs_by_claim, evidence)
        stats = _stats_from_claims(claims)
        return MemoDetail(
            memo_id=memo.id, mandate_id=memo.mandate_id, model=memo.model,
            trace_id=memo.trace_id, created_at=memo.created_at.isoformat(),
            sections=sections, stats=stats,
        )

    async def list_memos(
        self, *, mandate_id: uuid.UUID | None = None, dataset_id: uuid.UUID | None = None,
    ) -> MemoList:
        async with self._sf() as s:
            stmt = select(Memo, Mandate.dataset_id).join(Mandate, Mandate.id == Memo.mandate_id)
            if mandate_id is not None:
                stmt = stmt.where(Memo.mandate_id == mandate_id)
            if dataset_id is not None:
                stmt = stmt.where(Mandate.dataset_id == dataset_id)
            rows = (await s.execute(stmt.order_by(Memo.created_at.desc()))).all()
            memo_ids = [m.id for m, _ds in rows]
            stat_rows = (await s.execute(
                select(MemoClaim.memo_id, MemoClaim.status, func.count(MemoClaim.id))
                .where(MemoClaim.memo_id.in_(memo_ids)).group_by(MemoClaim.memo_id, MemoClaim.status)
            )).all() if memo_ids else []
        per_memo: dict[uuid.UUID, dict[str, int]] = {}
        for mid, status, n in stat_rows:
            per_memo.setdefault(mid, {})[status] = int(n)
        items = [
            MemoListItem(
                memo_id=m.id, mandate_id=m.mandate_id, dataset_id=ds_id, model=m.model,
                created_at=m.created_at.isoformat(), stats=_stats_from_counts(per_memo.get(m.id, {})),
            )
            for m, ds_id in rows
        ]
        return MemoList(items=items)

    async def markdown(self, memo_id: uuid.UUID) -> str:
        detail = await self.get_memo(memo_id)
        return _render_markdown(detail)


# ── ref resolution (domain ResolvedRef + the persistable MemoClaimRef row) ────
class _RefResolver:
    """Resolve LLM-supplied refs against the ledger → (domain ResolvedRef, MemoClaimRef row)."""

    def __init__(self, ledger: Ledger) -> None:
        self._fact_value: dict[str, float] = {}
        self._fund_by_id: dict[str, LedgerFund] = {}
        for fund in ledger.funds:
            self._fund_by_id[fund.fund_id] = fund
            for fact in fund.facts:
                self._fact_value[fact.id] = fact.value
        self._benchmark_id = ledger.benchmark.id

    def resolve(
        self, refs: list[ClaimRefIn]
    ) -> tuple[list[ResolvedRef], list[MemoClaimRef]]:
        resolved: list[ResolvedRef] = []
        rows: list[MemoClaimRef] = []
        for ref in refs:
            r, row = self._resolve_one(ref)
            if r is not None:
                resolved.append(r)
            if row is not None:
                rows.append(row)
        return resolved, rows

    def _resolve_one(
        self, ref: ClaimRefIn
    ) -> tuple[ResolvedRef | None, MemoClaimRef | None]:
        if ref.ref_type == "fact" and ref.fact_id in self._fact_value:
            value = self._fact_value[ref.fact_id]
            return (
                ResolvedRef(ref_type="fact", numeric_value=value, text_value=None),
                MemoClaimRef(ref_type="fact", metric_fact_id=_as_uuid(ref.fact_id)),
            )
        if ref.ref_type == "field":
            return self._resolve_field(ref)
        if ref.ref_type == "benchmark":
            bid = ref.benchmark_id or self._benchmark_id
            return (
                ResolvedRef(ref_type="benchmark", numeric_value=None, text_value=None),
                MemoClaimRef(ref_type="benchmark", benchmark_id=_as_uuid(bid)),
            )
        # a fact ref to a nonexistent id resolves to nothing (the verifier sees no ref → naked).
        return None, None

    def _resolve_field(
        self, ref: ClaimRefIn
    ) -> tuple[ResolvedRef, MemoClaimRef]:
        fund = self._fund_by_id.get(ref.fund_id or "")
        numeric, text = _field_value(fund, ref.field_key)
        return (
            ResolvedRef(ref_type="field", numeric_value=numeric, text_value=text),
            MemoClaimRef(
                ref_type="field", universe_fund_id=_as_uuid(ref.fund_id),
                field_key=ref.field_key,
            ),
        )


def _field_value(
    fund: LedgerFund | None, field_key: str | None
) -> tuple[float | None, str | None]:
    """Resolve a fund field to (numeric, text). Notes → text; fee/liquidity terms → numeric/text."""
    if fund is None or field_key is None:
        return None, None
    if field_key in ("qualitative_notes", "notes"):
        return None, fund.qualitative_notes
    for terms in (fund.fee_terms, fund.liquidity_terms):
        if field_key in terms:
            value = terms[field_key]
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value), None
            return None, str(value)
    if field_key == "strategy":
        return None, fund.strategy
    if field_key == "name":
        return None, fund.name
    return None, None


# ── ledger assembly helpers ───────────────────────────────────────────────────
def _ledger_fund(sc: Screening, fund: UniverseFund, facts: list[MetricFact]) -> LedgerFund:
    reasons = sc.reasons or {}
    liq = reasons.get("effective_liquidity") or {}
    screening = LedgerScreening(
        passed=sc.passed, rank=reasons.get("rank"), score=float(reasons.get("score", 0.0)),
        red_flags=[f.get("detail", "") for f in reasons.get("red_flags", [])],
        effective_liquidity=str(liq.get("explanation", "")),
    )
    ledger_facts = [
        LedgerFact(
            id=str(f.id), metric=f.metric, value=float(f.value),
            window_start=_d(f.window_start), window_end=_d(f.window_end),
            n_months=f.n_months, convention_note=f.convention_note,
        )
        for f in sorted(facts, key=lambda x: x.metric)
    ]
    return LedgerFund(
        fund_id=str(fund.id), name=fund.name, strategy=fund.strategy,
        fee_terms=dict(fund.fee_terms or {}), liquidity_terms=dict(fund.liquidity_terms or {}),
        qualitative_notes=fund.qualitative_notes, screening=screening, facts=ledger_facts,
    )


def _rf_source(facts: Sequence[MetricFact]) -> str:
    for f in facts:
        src = (f.inputs_json or {}).get("rf_source")
        if src:
            return str(src)
    return "zero"


def _benchmark_window(facts: Sequence[MetricFact]) -> list[str | None]:
    for f in facts:
        if f.benchmark_id is not None:
            window = (f.inputs_json or {}).get("window")
            if isinstance(window, list) and len(window) == 2:
                return [window[0], window[1]]
    return [None, None]


# ── shortlist validation ──────────────────────────────────────────────────────
def _validate_shortlist(
    parsed: RankedShortlist, fund_ids: set[str], fact_ids: set[str],
    ranks: dict[str, int | None],
) -> str | None:
    """None when valid; else a human error to feed the retry prompt."""
    for entry in parsed.shortlist:
        if entry.fund_id not in fund_ids:
            return f"fund_id {entry.fund_id!r} is not in the ledger"
        if ranks.get(entry.fund_id) != entry.rank:
            return (f"fund {entry.fund_id!r} has rank {entry.rank} but the screening rank is "
                    f"{ranks.get(entry.fund_id)}; you must not re-rank")
        for fid in entry.supporting_fact_ids:
            if fid not in fact_ids:
                return f"fact_id {fid!r} is not in the ledger"
        for risk in entry.risks:
            for fid in risk.fact_ids:
                if fid not in fact_ids:
                    return f"risk fact_id {fid!r} is not in the ledger"
    for excluded in parsed.excluded_notable:
        if excluded.fund_id not in fund_ids:
            return f"excluded fund_id {excluded.fund_id!r} is not in the ledger"
    return None


# ── deterministic appendix ────────────────────────────────────────────────────
def _appendix_section(ledger: Ledger) -> MemoSection:
    """A per-fund metric table built straight from the ledger — all claims implicit (none)."""
    from app.features.memo.read_models import BlockIn

    blocks: list[BlockIn] = []
    for fund in ledger.funds:
        lines = [f"{fund.name} ({fund.strategy or 'n/a'})"]
        for fact in fund.facts:
            lines.append(f"  {fact.metric}: {fact.value:.6g} [{fact.n_months}m] — {fact.convention_note}")
        blocks.append(BlockIn(text="\n".join(lines), claims=[]))
    return MemoSection(title=_APPENDIX[1], blocks=blocks)


# ── SSE event shaping ─────────────────────────────────────────────────────────
def _section_event(
    index: int, name: str, section: MemoSection, claims: list[_ResolvedClaim],
    *, regenerated: bool = False,
) -> dict[str, object]:
    by_block: dict[int, list[ClaimStatus]] = {}
    for c in claims:
        by_block.setdefault(c.block_idx, []).append(
            ClaimStatus(claim_text=c.claim_text, status=c.verdict.status))
    blocks = [
        BlockStatuses(text=block.text, claims=by_block.get(i, []))
        for i, block in enumerate(section.blocks)
    ]
    return {
        "type": "section", "index": index, "name": name, "title": section.title,
        "regenerated": regenerated,
        "blocks": [b.model_dump() for b in blocks],
    }


# ── audit-drawer detail assembly ──────────────────────────────────────────────
class _EvidenceLoader:
    def __init__(self, s: AsyncSession) -> None:
        self._s = s

    async def load(self, refs: Sequence[MemoClaimRef]) -> dict[uuid.UUID, ClaimRefOut]:
        out: dict[uuid.UUID, ClaimRefOut] = {}
        for ref in refs:
            out[ref.id] = await self._evidence(ref)
        return out

    async def _evidence(self, ref: MemoClaimRef) -> ClaimRefOut:
        if ref.ref_type == "fact" and ref.metric_fact_id is not None:
            return await self._fact_evidence(ref.metric_fact_id)
        if ref.ref_type == "field":
            return await self._field_evidence(ref)
        if ref.ref_type == "benchmark" and ref.benchmark_id is not None:
            return await self._benchmark_evidence(ref.benchmark_id)
        return ClaimRefOut(ref_type=ref.ref_type)

    async def _fact_evidence(self, fact_id: uuid.UUID) -> ClaimRefOut:
        fact = await self._s.get(MetricFact, fact_id)
        if fact is None:  # pragma: no cover - append-only facts never vanish
            return ClaimRefOut(ref_type="fact")
        fund = await self._s.get(UniverseFund, fact.universe_fund_id)
        return ClaimRefOut(ref_type="fact", fact=FactEvidence(
            metric=fact.metric, value=float(fact.value),
            window=[_d(fact.window_start), _d(fact.window_end)], n_months=fact.n_months,
            note=fact.convention_note, fund_name=fund.name if fund else None,
        ))

    async def _field_evidence(self, ref: MemoClaimRef) -> ClaimRefOut:
        fund = await self._s.get(UniverseFund, ref.universe_fund_id) if ref.universe_fund_id else None
        numeric, text = _field_value(_fund_to_ledger(fund), ref.field_key) if fund else (None, None)
        value = text if text is not None else (str(numeric) if numeric is not None else None)
        return ClaimRefOut(ref_type="field", field=FieldEvidence(
            fund_name=fund.name if fund else None, field_key=ref.field_key,
            value=value, source_row=fund.source_row if fund else None,
        ))

    async def _benchmark_evidence(self, benchmark_id: uuid.UUID) -> ClaimRefOut:
        bench = await self._s.get(Benchmark, benchmark_id)
        return ClaimRefOut(ref_type="benchmark", benchmark=BenchmarkEvidence(
            series=bench.series if bench else None, source=bench.source if bench else None,
            fetched_at=bench.fetched_at.isoformat() if bench and bench.fetched_at else None,
        ))


def _fund_to_ledger(fund: UniverseFund) -> LedgerFund:
    return LedgerFund(
        fund_id=str(fund.id), name=fund.name, strategy=fund.strategy,
        fee_terms=dict(fund.fee_terms or {}), liquidity_terms=dict(fund.liquidity_terms or {}),
        qualitative_notes=fund.qualitative_notes,
        screening=LedgerScreening(passed=False, rank=None, score=0.0, effective_liquidity=""),
        facts=[],
    )


def _detail_sections(
    sections_json: dict[str, Any],
    claims: Sequence[MemoClaim],
    refs_by_claim: dict[uuid.UUID, list[MemoClaimRef]],
    evidence: dict[uuid.UUID, ClaimRefOut],
) -> list[SectionDetail]:
    claims_by_section: dict[str, list[MemoClaim]] = {}
    for c in claims:
        claims_by_section.setdefault(c.section, []).append(c)

    out: list[SectionDetail] = []
    order = [name for name, _t in SECTION_OUTLINE] + [_APPENDIX[0]]
    titles = dict(SECTION_OUTLINE) | {_APPENDIX[0]: _APPENDIX[1]}
    for name in order:
        raw = sections_json.get(name)
        if not isinstance(raw, dict):
            continue
        section = MemoSection.model_validate(raw)
        section_claims = claims_by_section.get(name, [])
        claims_by_block: dict[int, list[MemoClaim]] = {}
        for c in section_claims:
            claims_by_block.setdefault(c.block_idx, []).append(c)
        blocks = [
            BlockDetail(text=block.text, claims=[
                _claim_detail(c, refs_by_claim.get(c.id, []), evidence)
                for c in claims_by_block.get(i, [])
            ])
            for i, block in enumerate(section.blocks)
        ]
        out.append(SectionDetail(name=name, title=titles.get(name, name), blocks=blocks))
    return out


def _claim_detail(
    claim: MemoClaim, ref_rows: list[MemoClaimRef], evidence: dict[uuid.UUID, ClaimRefOut]
) -> ClaimDetail:
    return ClaimDetail(
        claim_text=claim.claim_text, status=claim.status,
        verifier_detail=claim.verifier_detail,
        refs=[evidence[r.id] for r in ref_rows if r.id in evidence],
    )


def _stats_from_claims(claims: Sequence[MemoClaim]) -> MemoStats:
    counts: dict[str, int] = {}
    for c in claims:
        counts[c.status] = counts.get(c.status, 0) + 1
    return _stats_from_counts(counts)


def _stats_from_counts(counts: dict[str, int]) -> MemoStats:
    return MemoStats(**{st: counts.get(st, 0) for st in _STATUSES}, total=sum(counts.values()))


# ── markdown ──────────────────────────────────────────────────────────────────
def _render_markdown(detail: MemoDetail) -> str:
    s = detail.stats
    lines = [
        f"<!-- memo {detail.memo_id} | model {detail.model} | "
        f"verified {s.verified} mismatch {s.mismatch} unverified {s.unverified} "
        f"sourced {s.sourced} opinion {s.opinion} of {s.total} -->",
        "",
    ]
    footnotes: list[str] = []
    for section in detail.sections:
        lines.append(f"## {section.title}")
        lines.append("")
        for block in section.blocks:
            text = block.text
            for claim in block.claims:
                n = len(footnotes) + 1
                footnotes.append(f"[^{n}]: ({claim.status}) {_ref_desc(claim)}")
                if claim.claim_text in text:
                    text = text.replace(claim.claim_text, f"{claim.claim_text}[^{n}]", 1)
                else:
                    text = f"{text} [^{n}]"
            lines.append(text)
            lines.append("")
    if footnotes:
        lines.append("---")
        lines.extend(footnotes)
    return "\n".join(lines).rstrip() + "\n"


def _ref_desc(claim: ClaimDetail) -> str:
    if not claim.refs:
        return "no reference"
    parts: list[str] = []
    for ref in claim.refs:
        if ref.fact is not None:
            parts.append(f"fact {ref.fact.metric}={ref.fact.value:.6g} ({ref.fact.fund_name})")
        elif ref.field is not None:
            parts.append(f"field {ref.field.field_key}={ref.field.value} ({ref.field.fund_name})")
        elif ref.benchmark is not None:
            parts.append(f"benchmark {ref.benchmark.series} ({ref.benchmark.source})")
        else:  # pragma: no cover - every ref carries one evidence kind
            parts.append(ref.ref_type)
    return "; ".join(parts)


# ── small helpers ─────────────────────────────────────────────────────────────
def _d(value: object) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10] if value is not None else None  # pragma: no cover - dates are date rows


def _as_uuid(value: str | None) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError):
        return None
