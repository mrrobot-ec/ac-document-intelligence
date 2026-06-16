"""Unit tests for the memo service's pure internals (no DB): field resolution, shortlist
validation, the rf/benchmark-window readers, the deterministic appendix, markdown rendering, and
the ref-description helper — the branches the DB-backed tests don't naturally reach.
"""
from __future__ import annotations

import uuid

from app.adapters.orm import MemoClaimRef, MetricFact
from app.features.memo.read_models import (
    BenchmarkEvidence,
    BlockDetail,
    ClaimDetail,
    ClaimRefIn,
    ClaimRefOut,
    ExcludedNotable,
    FactEvidence,
    FieldEvidence,
    Ledger,
    LedgerBenchmark,
    LedgerFact,
    LedgerFund,
    LedgerScreening,
    MemoDetail,
    MemoSection,
    MemoStats,
    RankedShortlist,
    SectionDetail,
    ShortlistEntry,
    ShortlistRisk,
)
from app.features.memo.service import (
    _appendix_section,
    _as_uuid,
    _benchmark_window,
    _detail_sections,
    _EvidenceLoader,
    _field_value,
    _ledger_fund,
    _ref_desc,
    _RefResolver,
    _render_markdown,
    _rf_source,
    _validate_shortlist,
)


def _fund(**kw) -> LedgerFund:  # type: ignore[no-untyped-def]
    base = dict(
        fund_id="f1", name="Fund One", strategy="Credit", fee_terms={}, liquidity_terms={},
        qualitative_notes="clean ops review",
        screening=LedgerScreening(passed=True, rank=1, score=1.0, effective_liquidity="monthly"),
        facts=[],
    )
    base.update(kw)
    return LedgerFund(**base)  # type: ignore[arg-type]


# ── _field_value branches ──────────────────────────────────────────────────────
def test_field_value_none_fund_or_key():
    assert _field_value(None, "notes") == (None, None)
    assert _field_value(_fund(), None) == (None, None)


def test_field_value_notes():
    assert _field_value(_fund(), "qualitative_notes") == (None, "clean ops review")
    assert _field_value(_fund(), "notes") == (None, "clean ops review")


def test_field_value_numeric_fee_term():
    fund = _fund(fee_terms={"mgmt_fee": 0.0175})
    assert _field_value(fund, "mgmt_fee") == (0.0175, None)


def test_field_value_text_liquidity_term():
    fund = _fund(liquidity_terms={"redemption_frequency": "quarterly"})
    assert _field_value(fund, "redemption_frequency") == (None, "quarterly")


def test_field_value_bool_term_is_text_not_numeric():
    # a bool must NOT be read as a number (isinstance(True, int) is True in Python)
    fund = _fund(fee_terms={"has_hwm": True})
    assert _field_value(fund, "has_hwm") == (None, "True")


def test_field_value_strategy_and_name_and_unknown():
    assert _field_value(_fund(), "strategy") == (None, "Credit")
    assert _field_value(_fund(), "name") == (None, "Fund One")
    assert _field_value(_fund(), "no_such_key") == (None, None)


# ── _RefResolver: nonexistent fact id → naked (no ref), benchmark fallback ──────
def _ledger_with(funds: list[LedgerFund], *, benchmark_id: str | None = None) -> Ledger:
    return Ledger(
        mandate_id="m", dataset_id="d",
        benchmark=LedgerBenchmark(id=benchmark_id, series="SP500TR", source="snapshot"),
        rf_source="zero", funds=funds,
    )


def test_resolver_nonexistent_fact_id_resolves_to_nothing():
    fund = _fund(facts=[LedgerFact(id="real", metric="m", value=1.0, window_start=None,
                                   window_end=None, n_months=12, convention_note="n")])
    resolver = _RefResolver(_ledger_with([fund]))
    resolved, rows = resolver.resolve([ClaimRefIn(ref_type="fact", fact_id="bogus")])
    assert resolved == [] and rows == []  # the verifier then sees a naked number


def test_resolver_benchmark_uses_ledger_default_when_unspecified():
    bid = str(uuid.uuid4())
    resolver = _RefResolver(_ledger_with([_fund()], benchmark_id=bid))
    resolved, rows = resolver.resolve([ClaimRefIn(ref_type="benchmark")])
    assert resolved[0].ref_type == "benchmark"
    assert rows[0].benchmark_id == uuid.UUID(bid)


def test_resolver_unknown_ref_type_resolves_to_nothing():
    resolver = _RefResolver(_ledger_with([_fund()]))
    resolved, rows = resolver.resolve([ClaimRefIn(ref_type="mystery")])
    assert resolved == [] and rows == []


# ── _validate_shortlist branches ───────────────────────────────────────────────
def test_validate_shortlist_risk_fact_id_unknown():
    sl = RankedShortlist(shortlist=[ShortlistEntry(
        fund_id="f1", rank=1, rationale="ok", supporting_fact_ids=[],
        risks=[ShortlistRisk(text="r", fact_ids=["bogus"])])])
    err = _validate_shortlist(sl, {"f1"}, set(), {"f1": 1})
    assert err is not None and "risk fact_id" in err


def test_validate_shortlist_excluded_fund_unknown():
    sl = RankedShortlist(shortlist=[], excluded_notable=[ExcludedNotable(fund_id="x", reason="r")])
    err = _validate_shortlist(sl, {"f1"}, set(), {"f1": 1})
    assert err is not None and "excluded fund_id" in err


def test_validate_shortlist_supporting_fact_unknown():
    sl = RankedShortlist(shortlist=[ShortlistEntry(
        fund_id="f1", rank=1, rationale="ok", supporting_fact_ids=["bogus"])])
    err = _validate_shortlist(sl, {"f1"}, {"real"}, {"f1": 1})
    assert err is not None and "fact_id 'bogus'" in err


def test_validate_shortlist_valid_returns_none():
    sl = RankedShortlist(shortlist=[ShortlistEntry(
        fund_id="f1", rank=1, rationale="ok", supporting_fact_ids=["real"],
        risks=[ShortlistRisk(text="r", fact_ids=["real"])])],
        excluded_notable=[ExcludedNotable(fund_id="f1", reason="r")])
    assert _validate_shortlist(sl, {"f1"}, {"real"}, {"f1": 1}) is None


# ── _rf_source / _benchmark_window ──────────────────────────────────────────────
def _fact_row(**kw) -> MetricFact:  # type: ignore[no-untyped-def]
    base = dict(metric="m", value=1.0, n_months=12, inputs_json={}, benchmark_id=None)
    base.update(kw)
    return MetricFact(**base)  # type: ignore[arg-type]


def test_rf_source_defaults_to_zero_when_absent():
    assert _rf_source([_fact_row(inputs_json={})]) == "zero"


def test_rf_source_reads_from_inputs():
    assert _rf_source([_fact_row(inputs_json={"rf_source": "DGS3MO"})]) == "DGS3MO"


def test_benchmark_window_none_when_no_benchmark_fact():
    assert _benchmark_window([_fact_row()]) == [None, None]


def test_benchmark_window_reads_from_benchmark_fact():
    f = _fact_row(benchmark_id=uuid.uuid4(), inputs_json={"window": ["2020-01", "2023-04"]})
    assert _benchmark_window([f]) == ["2020-01", "2023-04"]


def test_benchmark_window_ignores_malformed_window():
    f = _fact_row(benchmark_id=uuid.uuid4(), inputs_json={"window": ["only-one"]})
    assert _benchmark_window([f]) == [None, None]


# ── _ledger_fund + LedgerBenchmark default window factory ──────────────────────
def test_ledger_benchmark_default_window():
    # exercises the _empty_window default_factory (read_models line)
    bm = LedgerBenchmark(id=None, series=None, source=None)
    assert bm.window == [None, None]


def test_ledger_fund_from_screening_reasons():
    from app.adapters.orm import Screening, UniverseFund
    sc = Screening(passed=True, reasons={
        "rank": 2, "score": 0.5,
        "red_flags": [{"kind": "short_track", "detail": "24m < 36m", "deduction": 1}],
        "effective_liquidity": {"explanation": "monthly + 30d = 30d → liquid_quarter"},
    })
    fund = UniverseFund(name="F", strategy="Credit", source_row=1,
                        fee_terms={"aum_musd": 1000}, liquidity_terms={}, qualitative_notes="n")
    fund.id = uuid.uuid4()
    lf = _ledger_fund(sc, fund, [])
    assert lf.screening.rank == 2 and lf.screening.score == 0.5
    assert lf.screening.red_flags == ["24m < 36m"]
    assert "liquid_quarter" in lf.screening.effective_liquidity


# ── _appendix_section ───────────────────────────────────────────────────────────
def test_appendix_section_lists_each_fund_and_no_claims():
    fund = _fund(facts=[LedgerFact(id="x", metric="annualized_return", value=0.12,
                                   window_start="2020-01", window_end="2023-04", n_months=40,
                                   convention_note="CAGR")])
    ledger = _ledger_with([fund])
    section = _appendix_section(ledger)
    assert section.title == "Data Appendix"
    assert "Fund One" in section.blocks[0].text
    assert "annualized_return" in section.blocks[0].text
    assert section.blocks[0].claims == []


# ── markdown edge cases ─────────────────────────────────────────────────────────
def _detail_with(blocks: list[BlockDetail]) -> MemoDetail:
    return MemoDetail(
        memo_id=uuid.uuid4(), mandate_id=uuid.uuid4(), model="gpt-5.4", trace_id=None,
        created_at="2026-06-12T00:00:00", stats=MemoStats(verified=1, total=1),
        sections=[SectionDetail(name="exec_summary", title="Executive Summary", blocks=blocks)],
    )


def test_markdown_appends_marker_when_claim_text_absent_from_block():
    # the claim_text is NOT a substring of the block text → the footnote marker is appended
    claim = ClaimDetail(claim_text="a claim not in the block", status="opinion",
                        verifier_detail=None, refs=[])
    md = _render_markdown(_detail_with([BlockDetail(text="block prose", claims=[claim])]))
    assert "block prose [^1]" in md
    assert "[^1]: (opinion) no reference" in md


def test_markdown_inlines_marker_after_matched_claim_text():
    claim = ClaimDetail(claim_text="the exact sentence", status="verified",
                        verifier_detail=None, refs=[])
    md = _render_markdown(_detail_with([BlockDetail(text="the exact sentence here", claims=[claim])]))
    assert "the exact sentence[^1] here" in md


def test_markdown_no_footnotes_section_when_no_claims():
    md = _render_markdown(_detail_with([BlockDetail(text="prose only", claims=[])]))
    assert "---" not in md
    assert "[^" not in md


# ── _ref_desc branches ──────────────────────────────────────────────────────────
def test_ref_desc_no_refs():
    assert _ref_desc(ClaimDetail(claim_text="c", status="opinion", verifier_detail=None, refs=[])) \
        == "no reference"


def test_ref_desc_each_ref_kind():
    claim = ClaimDetail(claim_text="c", status="verified", verifier_detail=None, refs=[
        ClaimRefOut(ref_type="fact", fact=FactEvidence(
            metric="sharpe", value=1.2, window=["2020-01", "2023-04"], n_months=40,
            note="n", fund_name="Fund One")),
        ClaimRefOut(ref_type="field", field=FieldEvidence(
            fund_name="Fund One", field_key="mgmt_fee", value="0.0175", source_row=1)),
        ClaimRefOut(ref_type="benchmark", benchmark=BenchmarkEvidence(
            series="SP500TR", source="snapshot", fetched_at=None)),
    ])
    desc = _ref_desc(claim)
    assert "fact sharpe=1.2" in desc
    assert "field mgmt_fee=0.0175" in desc
    assert "benchmark SP500TR" in desc


# ── _detail_sections skips sections absent from the persisted json ─────────────
def test_detail_sections_skips_missing_section_json():
    sections = _detail_sections({"exec_summary": MemoSection(
        title="Executive Summary", blocks=[]).model_dump()}, [], {}, {})
    names = [s.name for s in sections]
    assert names == ["exec_summary"]  # the other outline names had no json → skipped


# ── _as_uuid ────────────────────────────────────────────────────────────────────
def test_as_uuid_none_and_invalid_return_none():
    assert _as_uuid(None) is None
    assert _as_uuid("not-a-uuid") is None


def test_as_uuid_valid_parses():
    u = uuid.uuid4()
    assert _as_uuid(str(u)) == u


# ── _EvidenceLoader fallback (a ref carrying no resolvable evidence kind) ───────
async def test_evidence_loader_fallback_for_ref_without_target():
    # a "fact" ref with metric_fact_id=None hits the fallback branch → bare ClaimRefOut
    ref = MemoClaimRef(ref_type="fact", metric_fact_id=None)
    ref.id = uuid.uuid4()

    class _NullSession:
        async def get(self, *a, **k):  # pragma: no cover - never reached on the fallback path
            return None

    loaded = await _EvidenceLoader(_NullSession()).load([ref])  # type: ignore[arg-type]
    assert loaded[ref.id].ref_type == "fact"
    assert loaded[ref.id].fact is None
