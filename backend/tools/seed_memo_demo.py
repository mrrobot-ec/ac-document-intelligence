"""Seed the dev ``docintel`` database with a demo IC memo (Memo Builder) — the keyless
showpiece for the Mandate + Memos/Audit screens.

Runs the *real* slice end-to-end on the dev DB via a real ``Container()``:

  1. Pick the cleaned long-window demo dataset (``Demo universe — cleaned (2016-2026)``),
     ensure it is ``ready`` (recompute via the real ``MetricsService`` if needed).
  2. Create ONE demo mandate through the real ``MandatesService`` with params chosen so the
     story reads cleanly:

       * ``max_liquidity_bucket = liquid_quarter`` → the gate fund **Ironwood Credit Fund**
         (quarterly + 90-day notice + 25% gate + 12-mo lockup → 810d → illiquid) FAILS on
         liquidity, with the verbatim effective-liquidity explanation;
       * ``min_track_months = 12`` → the short-track fund **Umberton Event Fund** (10 months)
         FAILS ``min_track``;
       * a healthy majority (the monthly-liquid Long/Short, Macro, CTA, Equity-neutral funds)
         passes and is ranked by the deterministic scorer.

  3. Generate a memo through the REAL ``MemoService.generate(...)`` driven by a ``_ScriptedLLM``
     (a no-network ``LLMClient`` that pops queued objects keyed by schema name, FIFO — the same
     semantics as ``tests/fakes.FakeLLM``, reimplemented here because tools must not import
     ``tests/``). The scripted output is built from DB truth:

       * ``RankedShortlist`` mirrors the REAL screening ranks (the service VALIDATES rank
         fidelity, so it is built from the screenings, never re-ranked); rationales quote real
         fact values and ``supporting_fact_ids`` are real ledger fact uuids;
       * 6 ``MemoSection``s templated from the live ledger — numeric claims quote REAL fact
         values at 2dp with correct fact refs (→ ``verified``), one claim references a fund's
         qualitative notes via a field ref (→ ``sourced``), one no-ref opinion lives in
         ``recommendation`` (→ ``opinion``), and ``performance`` carries ONE deliberately wrong
         number (CAGR + 2 percentage points, far outside tolerance → ``mismatch``). The SAME
         wrong section is queued a second time for the regen pass, so the mismatch survives
         the regen — fail-closed honesty is the feature.

  Expected final stats: mostly ``verified``, exactly ≥1 ``mismatch``, ≥1 ``sourced``, ≥1
  ``opinion``. Prints the memo id, a deep link, and the stats, then re-reads the memo through
  the service and asserts the claim statuses match expectations.

Run from ``backend/``::

    uv run --no-sync python -m tools.seed_memo_demo

Idempotent: re-running finds the existing demo mandate+memo (matched by dataset + the demo
params marker + a non-empty memo) and prints ``skipped (exists)``.
"""
from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Dataset, Mandate, Memo, MemoClaim, Screening, UniverseFund
from app.adapters.protocols import LLMUsage, StructuredResult
from app.core.container import Container
from app.features.benchmarks.service import BenchmarksService
from app.features.mandates.read_models import CreateMandateBody, MandateParamsIn
from app.features.mandates.service import MandatesService
from app.features.memo.read_models import (
    BlockIn,
    ClaimIn,
    ClaimRefIn,
    ExcludedNotable,
    Ledger,
    LedgerFact,
    LedgerFund,
    MemoSection,
    RankedShortlist,
    ShortlistEntry,
    ShortlistRisk,
)
from app.features.memo.service import SECTION_OUTLINE, MemoService
from app.features.metrics.service import MetricsService

CLEANED_NAME = "Demo universe — cleaned (2016-2026)"

# The demo mandate constraints (the marker for idempotency, too). Chosen so Ironwood Credit
# fails liquidity and Umberton fails min_track while a healthy majority passes.
DEMO_PARAMS = MandateParamsIn(max_liquidity_bucket="liquid_quarter", min_track_months=12)

GATE_FUND = "Ironwood Credit Fund"  # fails on effective liquidity (the gate-fund story)
SHORT_TRACK_FUND = "Umberton Event Fund"  # fails min_track (10 months < 12)

# CAGR overstatement injected into the performance section: +2 percentage points, far outside
# the verifier's half-unit-of-stated-precision tolerance, but within 10× of the real value →
# the verifier returns ``mismatch`` (a plausible-scale miss), not ``unverified``.
_CAGR_OVERSTATE = 0.02


def _pct(value: float) -> str:
    """Render a decimal fact as a 2dp percent token the verifier will bind (0.0994 → '9.94%')."""
    return f"{value * 100:.2f}%"


def _ratio(value: float) -> str:
    """Render a ratio fact at 2dp (Sharpe 1.3994 → '1.40')."""
    return f"{value:.2f}"


# ── scripted, no-network LLM ──────────────────────────────────────────────────
class _ScriptedLLM:
    """A no-network ``LLMClient`` whose ``extract_structured`` pops queued objects keyed by the
    requested schema's class name (FIFO) — the same queueing semantics as ``tests.fakes.FakeLLM``,
    reimplemented locally so this tool never imports from ``tests/``. The other protocol methods
    raise: ``MemoService`` only ever calls ``extract_structured``.
    """

    def __init__(self) -> None:
        self._queued: dict[str, list[object]] = {}

    def queue(self, parsed: object, *copies: object) -> None:
        name = type(parsed).__name__
        self._queued.setdefault(name, []).extend([parsed, *copies])

    async def extract_structured(self, *, schema: type, **_kwargs: object) -> StructuredResult:
        bucket = self._queued.get(schema.__name__)
        if not bucket:
            raise AssertionError(f"_ScriptedLLM: nothing queued for schema {schema.__name__}")
        parsed = bucket.pop(0)
        return StructuredResult(
            parsed=parsed,
            usage=LLMUsage(model="scripted-seed", input_tokens=0, output_tokens=0),
            logprob_confidence=None,
        )

    async def tool_turn(self, **_kwargs: object) -> object:  # pragma: no cover - unused
        raise NotImplementedError("_ScriptedLLM only drives memo extract_structured")

    async def embed(self, texts: list[str]) -> list[list[float]]:  # pragma: no cover - unused
        raise NotImplementedError("_ScriptedLLM only drives memo extract_structured")


# ── scripted content built from DB truth (the ledger) ─────────────────────────
def _fund_by_name(ledger: Ledger, name: str) -> LedgerFund | None:
    return next((f for f in ledger.funds if f.name == name), None)


def _fact(fund: LedgerFund, metric: str) -> LedgerFact | None:
    return next((fc for fc in fund.facts if fc.metric == metric), None)


def _build_shortlist(ledger: Ledger) -> RankedShortlist:
    """Mirror the REAL screening ranks. The service validates that each entry's rank equals the
    screening rank exactly and every fact id is in the ledger, so this is built from DB truth."""
    passers = sorted(
        (f for f in ledger.funds if f.screening.passed and f.screening.rank is not None),
        key=lambda f: f.screening.rank or 0,
    )
    entries: list[ShortlistEntry] = []
    for f in passers:
        cagr = _fact(f, "annualized_return")
        sharpe = _fact(f, "sharpe")
        supporting = [fc.id for fc in (cagr, sharpe) if fc is not None]
        rationale = f"{f.name} ranks {f.screening.rank}"
        if cagr is not None:
            rationale += f" with a {_pct(cagr.value)} annualized return"
        if sharpe is not None:
            rationale += f" and a {_ratio(sharpe.value)} Sharpe"
        rationale += "."
        risks: list[ShortlistRisk] = []
        maxdd = _fact(f, "max_drawdown")
        if maxdd is not None:
            risks.append(ShortlistRisk(
                text=f"Worst drawdown of {_pct(maxdd.value)} over the track.",
                fact_ids=[maxdd.id],
            ))
        entries.append(ShortlistEntry(
            fund_id=f.fund_id, rank=f.screening.rank or 0, rationale=rationale,
            supporting_fact_ids=supporting, risks=risks,
        ))
    excluded = [
        ExcludedNotable(
            fund_id=f.fund_id,
            reason=(f.screening.effective_liquidity or "Failed a hard mandate filter."),
        )
        for f in ledger.funds
        if not f.screening.passed and f.name in (GATE_FUND, SHORT_TRACK_FUND)
    ]
    return RankedShortlist(shortlist=entries, excluded_notable=excluded)


def _verified_claim(fund: LedgerFund, metric: str, sentence: str) -> ClaimIn | None:
    """A numeric claim quoting a real fact value at 2dp with the correct fact ref (→ verified)."""
    fact = _fact(fund, metric)
    if fact is None:
        return None
    return ClaimIn(claim_text=sentence, refs=[ClaimRefIn(ref_type="fact", fact_id=fact.id)])


def _pct_verified_claim(
    fund: LedgerFund, metric: str, template: str
) -> ClaimIn | None:
    """A verified percent claim: render the metric value as a 2dp percent into ``template`` (one
    ``{value}`` slot). Returns None when the fund lacks the fact — the sentence is never built
    around a missing number (no inline ``.value`` on a possibly-None fact)."""
    fact = _fact(fund, metric)
    if fact is None:
        return None
    return ClaimIn(
        claim_text=template.format(value=_pct(fact.value)),
        refs=[ClaimRefIn(ref_type="fact", fact_id=fact.id)],
    )


def _ratio_verified_claim(
    fund: LedgerFund, metric: str, template: str
) -> ClaimIn | None:
    """A verified ratio claim: render the metric value at 2dp into ``template`` (one ``{value}``
    slot). Returns None when the fund lacks the fact."""
    fact = _fact(fund, metric)
    if fact is None:
        return None
    return ClaimIn(
        claim_text=template.format(value=_ratio(fact.value)),
        refs=[ClaimRefIn(ref_type="fact", fact_id=fact.id)],
    )


def _sourced_claim(fund: LedgerFund) -> ClaimIn:
    """A qualitative claim backed by the fund's notes field (→ sourced)."""
    return ClaimIn(
        claim_text=f"The investment team for {fund.name} passed an operational review with no findings.",
        refs=[ClaimRefIn(ref_type="field", fund_id=fund.fund_id, field_key="qualitative_notes")],
    )


def _section(name: str, blocks: list[BlockIn]) -> MemoSection:
    return MemoSection(title=dict(SECTION_OUTLINE)[name], blocks=blocks)


def _build_sections(ledger: Ledger) -> dict[str, MemoSection]:
    """The 6 LLM sections, templated from the live ledger. Returns {name: MemoSection}."""
    top = sorted(
        (f for f in ledger.funds if f.screening.passed and f.screening.rank is not None),
        key=lambda f: f.screening.rank or 0,
    )
    lead = top[0]
    runner = top[1] if len(top) > 1 else top[0]
    gate = _fund_by_name(ledger, GATE_FUND)

    sections: dict[str, MemoSection] = {}

    # exec_summary — a verified number + a sourced (notes) claim.
    exec_claims = [
        c for c in (
            _pct_verified_claim(
                lead, "annualized_return",
                f"{lead.name} leads the shortlist with a {{value}} "
                "annualized return over the full track.",
            ),
            _sourced_claim(lead),
        ) if c is not None
    ]
    sections["exec_summary"] = _section(
        "exec_summary",
        [BlockIn(text=" ".join(c.claim_text for c in exec_claims), claims=exec_claims)],
    )

    # key_terms — a verified vol claim + a sourced notes claim for the runner-up.
    kt_claims = [
        c for c in (
            _pct_verified_claim(
                lead, "annualized_vol",
                f"{lead.name} runs at {{value}} annualized volatility, "
                "consistent with a measured risk budget.",
            ),
            _sourced_claim(runner),
        ) if c is not None
    ]
    sections["key_terms"] = _section(
        "key_terms",
        [BlockIn(text=" ".join(c.claim_text for c in kt_claims), claims=kt_claims)],
    )

    # performance — every claim must be fact-backed (opinions banned). ONE wrong number → mismatch.
    cagr_fact = _fact(lead, "annualized_return")
    assert cagr_fact is not None  # the lead fund always has a CAGR fact (guaranteed: it is ranked)
    wrong_cagr = _pct(cagr_fact.value + _CAGR_OVERSTATE)
    # Reference ONLY the CAGR fact — no benchmark series name in the text (its embedded digits, e.g.
    # "500" in "S&P 500 TR", would parse as a naked numeric token and muddy the verdict).
    perf_claims = [
        ClaimIn(
            claim_text=f"{lead.name} compounded at {wrong_cagr} annualized over the full track.",
            refs=[ClaimRefIn(ref_type="fact", fact_id=cagr_fact.id)],
        ),
    ]
    sharpe_claim = _ratio_verified_claim(
        lead, "sharpe",
        "Its Sharpe ratio of {value} ranks it first on risk-adjusted return.",
    )
    if sharpe_claim is not None:
        perf_claims.append(sharpe_claim)
    sections["performance"] = _section(
        "performance",
        [BlockIn(text=" ".join(c.claim_text for c in perf_claims), claims=perf_claims)],
    )

    # risks_mitigants — a verified max-drawdown claim + a sourced notes claim.
    risk_claims = [
        c for c in (
            _pct_verified_claim(
                lead, "max_drawdown",
                f"{lead.name}'s worst peak-to-trough drawdown was {{value}}, "
                "shallow for the strategy.",
            ),
            _sourced_claim(lead),
        ) if c is not None
    ]
    sections["risks_mitigants"] = _section(
        "risks_mitigants",
        [BlockIn(text=" ".join(c.claim_text for c in risk_claims), claims=risk_claims)],
    )

    # fees_liquidity_vs_mandate — the gate fund's effective-liquidity story, sourced from notes.
    # The claim text stays NUMBER-FREE on purpose: the verbatim numeric effective-liquidity string
    # (notice 90d + 4×90d windows + lockup …) lives on the mandate-results screen, not in a memo
    # claim — embedding its digits here would make naked numbers the verifier flags as unverified.
    fl_claims: list[ClaimIn] = []
    fl_text_parts: list[str] = []
    if gate is not None:
        gate_sentence = (
            f"{gate.name} clears only after a gated, multi-quarter exit with a lockup, well beyond "
            "the mandate's quarterly-liquidity ceiling, so it is excluded on effective liquidity."
        )
        fl_claims.append(ClaimIn(
            claim_text=gate_sentence,
            refs=[ClaimRefIn(ref_type="field", fund_id=gate.fund_id, field_key="qualitative_notes")],
        ))
        fl_text_parts.append(gate_sentence)
    lead_terms = _sourced_claim(lead)
    fl_claims.append(lead_terms)
    fl_text_parts.append(lead_terms.claim_text)
    sections["fees_liquidity_vs_mandate"] = _section(
        "fees_liquidity_vs_mandate",
        [BlockIn(text=" ".join(fl_text_parts), claims=fl_claims)],
    )

    # recommendation — a verified number + a no-ref opinion (→ opinion).
    rec_claims = [
        c for c in (
            _pct_verified_claim(
                lead, "annualized_return",
                f"We recommend an allocation to {lead.name} on its "
                "{value} annualized return.",
            ),
        ) if c is not None
    ]
    rec_claims.append(ClaimIn(
        claim_text="On balance this is a high-conviction addition to the credit-light sleeve.",
        refs=[],
    ))
    sections["recommendation"] = _section(
        "recommendation",
        [BlockIn(text=" ".join(c.claim_text for c in rec_claims), claims=rec_claims)],
    )

    return sections


# ── idempotency + dataset readiness ───────────────────────────────────────────
async def _cleaned_dataset_id(sf: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    async with sf() as s:
        ds_id = (await s.execute(
            select(Dataset.id).where(Dataset.name == CLEANED_NAME))).scalar_one_or_none()
    if ds_id is None:
        raise SystemExit(
            f"dataset {CLEANED_NAME!r} not found — run `python -m tools.seed_universe_demo` first")
    return ds_id


async def _existing_demo(
    sf: async_sessionmaker[AsyncSession], dataset_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Return (mandate_id, memo_id) of an already-seeded demo mandate+memo, else None.

    Matches on dataset + the demo params marker + a non-empty memo (≥1 persisted claim), so a
    half-run (mandate created but generation crashed) is NOT treated as done — it gets a fresh
    memo on the same mandate.
    """
    marker = DEMO_PARAMS.model_dump()
    async with sf() as s:
        mandate_ids = (await s.execute(
            select(Mandate.id).where(Mandate.dataset_id == dataset_id))).scalars().all()
        for mid in mandate_ids:
            mandate = await s.get(Mandate, mid)
            if mandate is None or dict(mandate.params or {}) != marker:
                continue
            memo = (await s.execute(
                select(Memo).where(Memo.mandate_id == mid).order_by(Memo.created_at.desc()))
            ).scalars().first()
            if memo is None:
                continue
            n_claims = (await s.execute(
                select(func.count(MemoClaim.id)).where(MemoClaim.memo_id == memo.id))).scalar_one()
            if n_claims > 0:
                return mid, memo.id
    return None


async def _ensure_ready(c: Container, dataset_id: uuid.UUID) -> None:
    sf = c.session_factory()
    async with sf() as s:
        ds = await s.get(Dataset, dataset_id)
        assert ds is not None
        if ds.status == "ready" and ds.current_metrics_run_id is not None:
            return
    benchmarks = BenchmarksService(
        session_factory=sf, market_data=c.market_data(), clock=c.clock(),
        stale_hours=c.settings().benchmark_stale_hours,
    )
    metrics = MetricsService(session_factory=sf, benchmarks=benchmarks)
    await metrics.compute(dataset_id)


async def _verify(
    sf: async_sessionmaker[AsyncSession], memo_id: uuid.UUID
) -> dict[str, int]:
    """Re-read the persisted claims and assert the demo invariants hold. Returns the stat counts."""
    async with sf() as s:
        rows = (await s.execute(
            select(MemoClaim.status, func.count(MemoClaim.id))
            .where(MemoClaim.memo_id == memo_id).group_by(MemoClaim.status))).all()
    counts = {status: int(n) for status, n in rows}
    mismatch = counts.get("mismatch", 0)
    sourced = counts.get("sourced", 0)
    opinion = counts.get("opinion", 0)
    verified = counts.get("verified", 0)
    assert mismatch >= 1, f"expected ≥1 mismatch (the surviving wrong number), got {mismatch}"
    assert sourced >= 1, f"expected ≥1 sourced (notes-backed) claim, got {sourced}"
    assert opinion >= 1, f"expected ≥1 opinion claim, got {opinion}"
    assert verified >= 1, f"expected ≥1 verified claim, got {verified}"
    return counts


# ── orchestration ─────────────────────────────────────────────────────────────
async def _generate_memo(
    sf: async_sessionmaker[AsyncSession], mandate_id: uuid.UUID
) -> tuple[uuid.UUID, dict[str, int]]:
    """Drive the REAL MemoService with a scripted LLM; return (memo_id, stats)."""
    # Build the ledger first (build_ledger needs no LLM), then script the LLM from it.
    ledger = await MemoService(
        session_factory=sf, llm=_ScriptedLLM(), settings_model="probe"
    ).build_ledger(mandate_id)
    svc = MemoService(session_factory=sf, llm=_build_llm(ledger), settings_model="gpt-5.4-demo")
    memo_id: uuid.UUID | None = None
    stats: dict[str, int] = {}
    async for event in svc.generate(mandate_id):
        if event.get("type") == "done":
            memo_id = uuid.UUID(str(event["memo_id"]))
            stats = {k: int(v) for k, v in dict(event["stats"]).items()}
    assert memo_id is not None
    return memo_id, stats


def _build_llm(ledger: Ledger) -> _ScriptedLLM:
    """Queue the scripted shortlist + 6 sections, plus the regen copy of the bad performance."""
    llm = _ScriptedLLM()
    llm.queue(_build_shortlist(ledger))
    sections = _build_sections(ledger)
    for name, _title in SECTION_OUTLINE:
        llm.queue(sections[name])
    # The regen pass re-calls only sections with a mismatch/unverified claim → performance.
    # Queue the SAME wrong section again so the mismatch SURVIVES (fail-closed in the demo).
    llm.queue(sections["performance"])
    return llm


async def main() -> None:
    c = Container()
    sf = c.session_factory()

    dataset_id = await _cleaned_dataset_id(sf)
    await _ensure_ready(c, dataset_id)

    existing = await _existing_demo(sf, dataset_id)
    if existing is not None:
        mandate_id, memo_id = existing
        counts = await _verify(sf, memo_id)
        _print_result(dataset_id, mandate_id, memo_id, counts, created=False)
        await c.engine().dispose()
        return

    summary = await MandatesService(session_factory=sf).create(
        CreateMandateBody(dataset_id=dataset_id, params=DEMO_PARAMS))
    mandate_id = summary.mandate_id
    memo_id, stats = await _generate_memo(sf, mandate_id)
    counts = await _verify(sf, memo_id)
    await _assert_gate_story(sf, mandate_id)
    _print_result(dataset_id, mandate_id, memo_id, counts, created=True,
                  n_passed=summary.n_passed, n_funds=summary.n_funds)

    await c.engine().dispose()


async def _assert_gate_story(sf: async_sessionmaker[AsyncSession], mandate_id: uuid.UUID) -> None:
    """Sanity-check the demo screening: the gate fund failed liquidity, the short-track fund
    failed min_track (the two stories the screens render)."""
    async with sf() as s:
        rows = (await s.execute(
            select(UniverseFund.name, Screening.passed, Screening.reasons)
            .join(UniverseFund, UniverseFund.id == Screening.universe_fund_id)
            .where(Screening.mandate_id == mandate_id))).all()
    by_name = {name: (passed, reasons) for name, passed, reasons in rows}
    gate_passed, gate_reasons = by_name[GATE_FUND]
    assert gate_passed is False
    gate_rules = {f["rule"] for f in (gate_reasons or {}).get("failed_filters", [])}
    assert "liquidity" in gate_rules, f"gate fund should fail liquidity, got {gate_rules}"
    st_passed, st_reasons = by_name[SHORT_TRACK_FUND]
    assert st_passed is False
    st_rules = {f["rule"] for f in (st_reasons or {}).get("failed_filters", [])}
    assert "min_track" in st_rules, f"short-track fund should fail min_track, got {st_rules}"


def _print_result(
    dataset_id: uuid.UUID, mandate_id: uuid.UUID, memo_id: uuid.UUID,
    counts: dict[str, int], *, created: bool,
    n_passed: int | None = None, n_funds: int | None = None,
) -> None:
    tag = "created" if created else "skipped (exists)"
    total = sum(counts.values())
    stat_line = " ".join(
        f"{k}={counts.get(k, 0)}"
        for k in ("verified", "mismatch", "unverified", "sourced", "opinion"))
    print("seeded memo demo:")  # noqa: T201 — dev tool, intentional stdout
    print(f"  dataset  {dataset_id}")  # noqa: T201
    if n_passed is not None and n_funds is not None:
        print(f"  mandate  {mandate_id}  ({n_passed}/{n_funds} passed)  [{tag}]")  # noqa: T201
    else:
        print(f"  mandate  {mandate_id}  [{tag}]")  # noqa: T201
    print(f"  memo     {memo_id}")  # noqa: T201
    print(f"  stats    {stat_line}  (total {total})")  # noqa: T201
    print(f"  deeplink http://localhost:3001/memos/{memo_id}")  # noqa: T201


if __name__ == "__main__":
    asyncio.run(main())
