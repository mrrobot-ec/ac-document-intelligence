"""FundsService against real Postgres (rolled back). Returns-pivot cases."""
from __future__ import annotations

import uuid as _uuid

import pytest

from app.core.errors import NotFoundError
from app.features.funds.service import FundsService
from tests.features.funds.seeding import (
    seed_alias,
    seed_document,
    seed_fact,
    seed_fund,
    seed_return,
    seed_share_class,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_returns_empty_db_resolves_no_year(seed, session_factory):
    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=None, status=None, limit=50, offset=0
    )
    assert out.year is None
    assert out.years == []
    assert out.rows == []
    assert out.total == 0


async def test_returns_default_year_builds_cells_and_ytd(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed, name="Atlas Macro Fund", strategy="Global Macro")
    sc = await seed_share_class(seed, fund.id, share_class="I")
    await seed_return(seed, sc.id, doc.id, 2024, 1, 0.05)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)
    await seed_return(seed, sc.id, doc.id, 2025, 2, 0.02, is_estimate=True)

    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=None, status=None, limit=50, offset=0
    )
    assert out.year == 2025
    assert out.years == [2025, 2024]
    assert out.total == 1
    row = out.rows[0]
    assert row.name == "Atlas Macro Fund"
    assert set(row.cells) == {"2025-01", "2025-02"}
    assert row.cells["2025-02"].is_estimate is True
    assert abs(row.ytd - 0.0302) < 1e-9


async def test_returns_explicit_year_overrides_default(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id)
    await seed_return(seed, sc.id, doc.id, 2024, 1, 0.05)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)

    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=2024, status=None, limit=50, offset=0
    )
    assert out.year == 2024
    assert set(out.rows[0].cells) == {"2024-01"}


async def test_returns_strategy_filter_excludes_other_strategies(seed, session_factory):
    doc = await seed_document(seed)
    macro = await seed_fund(seed, name="Atlas Macro", strategy="Global Macro")
    credit = await seed_fund(seed, name="Beta Credit", strategy="Credit")
    for fund in (macro, credit):
        sc = await seed_share_class(seed, fund.id)
        await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)

    out = await FundsService(session_factory).returns_pivot(
        strategy="Credit", year=None, status=None, limit=50, offset=0
    )
    assert out.years == [2025]
    assert [r.name for r in out.rows] == ["Beta Credit"]


async def test_returns_status_filter_keeps_only_matching_rows(seed, session_factory):
    doc = await seed_document(seed)
    good = await seed_fund(seed, name="Good Fund", strategy="Global Macro")
    bad = await seed_fund(seed, name="Bad Fund", strategy="Global Macro")
    sc_good = await seed_share_class(seed, good.id)
    sc_bad = await seed_share_class(seed, bad.id)
    await seed_return(seed, sc_good.id, doc.id, 2025, 1, 0.01, status="verified")
    await seed_return(seed, sc_bad.id, doc.id, 2025, 1, 0.01, status="flagged")

    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=2025, status="flagged", limit=50, offset=0
    )
    assert [r.name for r in out.rows] == ["Bad Fund"]


async def test_returns_pagination_offset_past_end_is_empty(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)

    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=2025, status=None, limit=50, offset=10
    )
    assert out.total == 1
    assert out.rows == []


async def test_returns_multiple_share_classes_are_separate_rows(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed, name="Atlas Macro Fund")
    sc_i = await seed_share_class(seed, fund.id, share_class="I")
    sc_a = await seed_share_class(seed, fund.id, share_class="A")
    await seed_return(seed, sc_i.id, doc.id, 2025, 1, 0.01)
    await seed_return(seed, sc_a.id, doc.id, 2025, 1, 0.02)

    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=2025, status=None, limit=1, offset=0
    )
    assert out.total == 2
    assert len(out.rows) == 1
    assert out.rows[0].share_class == "A"


async def test_list_empty_db(seed, session_factory):
    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=0)
    assert out.items == []
    assert out.total == 0
    assert out.strategies == []


async def test_list_basic_item_fields(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed, name="Atlas Macro Fund", manager="Atlas Capital",
                           strategy="Global Macro")
    sc = await seed_share_class(seed, fund.id, share_class="I")
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)
    await seed_return(seed, sc.id, doc.id, 2025, 2, 0.02)
    await seed_fact(seed, fund.id, doc.id, "fund_aum", value_text="$490M")

    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=0)
    assert out.strategies == ["Global Macro"]
    item = out.items[0]
    assert item.name == "Atlas Macro Fund"
    assert item.manager == "Atlas Capital"
    assert item.inception_date == "2019-03-01"
    assert item.aum == "$490M"
    assert item.latest_year == 2025
    assert abs(item.latest_ytd - 0.0302) < 1e-9
    assert item.share_class_count == 1
    assert item.months_count == 2
    assert item.status == "ready"


async def test_list_no_returns_no_aum_nulls(seed, session_factory):
    await seed_fund(seed, name="Empty Fund", strategy=None)
    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=0)
    item = out.items[0]
    assert item.latest_year is None
    assert item.latest_ytd is None
    assert item.aum is None
    assert item.months_count == 0
    assert item.share_class_count == 0
    assert item.status == "ready"
    assert out.strategies == []


async def test_list_q_matches_alias(seed, session_factory):
    fund = await seed_fund(seed, name="Atlas Macro Fund")
    await seed_alias(seed, fund.id, "AMF Offshore", decided_by="llm")
    await seed_fund(seed, name="Beta Credit Fund")

    out = await FundsService(session_factory).list_funds(
        q="offshore", strategy=None, limit=50, offset=0
    )
    assert [i.name for i in out.items] == ["Atlas Macro Fund"]


async def test_list_q_matches_name(seed, session_factory):
    await seed_fund(seed, name="Atlas Macro Fund")
    await seed_fund(seed, name="Beta Credit Fund")
    out = await FundsService(session_factory).list_funds(
        q="beta", strategy=None, limit=50, offset=0
    )
    assert [i.name for i in out.items] == ["Beta Credit Fund"]


async def test_list_strategy_filter(seed, session_factory):
    await seed_fund(seed, name="Atlas Macro Fund", strategy="Global Macro")
    await seed_fund(seed, name="Beta Credit Fund", strategy="Credit")
    out = await FundsService(session_factory).list_funds(
        q=None, strategy="Credit", limit=50, offset=0
    )
    assert [i.name for i in out.items] == ["Beta Credit Fund"]
    assert out.strategies == ["Credit", "Global Macro"]


async def test_list_needs_review_when_flagged(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01, status="flagged")
    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=0)
    assert out.items[0].status == "needs_review"


async def test_list_aum_picks_latest_as_of(seed, session_factory):
    from datetime import date
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    await seed_fact(seed, fund.id, doc.id, "fund_aum", value_text="$300M", as_of=date(2025, 12, 31))
    await seed_fact(seed, fund.id, doc.id, "fund_aum", value_text="$490M", as_of=date(2026, 3, 31))
    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=0)
    assert out.items[0].aum == "$490M"


async def test_list_primary_share_class_drives_latest_ytd(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc_main = await seed_share_class(seed, fund.id, share_class="I")
    sc_other = await seed_share_class(seed, fund.id, share_class="A")
    await seed_return(seed, sc_main.id, doc.id, 2025, 1, 0.01)
    await seed_return(seed, sc_main.id, doc.id, 2025, 2, 0.02)
    await seed_return(seed, sc_other.id, doc.id, 2025, 1, 0.50)
    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=0)
    assert abs(out.items[0].latest_ytd - 0.0302) < 1e-9


async def test_list_pagination_offset_past_end(seed, session_factory):
    await seed_fund(seed, name="Only Fund")
    out = await FundsService(session_factory).list_funds(q=None, strategy=None, limit=50, offset=5)
    assert out.total == 1
    assert out.items == []


async def test_newer_covers_all_paths():
    from datetime import date

    from app.features.funds.service import _newer

    assert _newer(None, date(2026, 1, 1)) is False
    assert _newer(date(2026, 1, 1), None) is True
    assert _newer(date(2026, 3, 31), date(2025, 12, 31)) is True
    assert _newer(date(2025, 12, 31), date(2026, 3, 31)) is False


async def test_latest_aum_selects_newest_regardless_of_row_order():
    import uuid
    from datetime import date

    from app.features.funds.service import _latest_aum

    fund_id = uuid.uuid4()
    older = (fund_id, "$300M", date(2025, 12, 31))
    newer = (fund_id, "$490M", date(2026, 3, 31))
    undated = (fund_id, "$100M", None)
    # Replace branch (older first) + skip branch (newer first) — deterministic, not DB-order.
    assert _latest_aum([older, newer]) == {fund_id: "$490M"}
    assert _latest_aum([newer, older]) == {fund_id: "$490M"}
    # A dated value beats an undated one, whichever arrives first.
    assert _latest_aum([undated, newer]) == {fund_id: "$490M"}
    assert _latest_aum([newer, undated]) == {fund_id: "$490M"}
    assert _latest_aum([]) == {}


async def test_get_fund_404(seed, session_factory):
    with pytest.raises(NotFoundError):
        await FundsService(session_factory).get_fund(_uuid.uuid4())


async def test_get_fund_full_profile(seed, session_factory):
    doc = await seed_document(seed, name="Atlas Q1.pdf", doc_type="factsheet")
    fund = await seed_fund(seed, name="Atlas Macro Fund", manager="Atlas Capital",
                           strategy="Global Macro")
    sc = await seed_share_class(seed, fund.id, share_class="I")
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01, vote_agreement=2)
    await seed_return(seed, sc.id, doc.id, 2025, 2, -0.03, status="flagged")
    await seed_fact(seed, fund.id, doc.id, "management_fee_pct", value_numeric=0.02)
    await seed_fact(seed, fund.id, doc.id, "fund_aum", value_text="$490M")
    await seed_alias(seed, fund.id, "AMF Offshore", decided_by="llm", doc_id=doc.id)

    out = await FundsService(session_factory).get_fund(fund.id)
    assert out.identity.name == "Atlas Macro Fund"
    assert out.identity.inception_date == "2019-03-01"
    assert [sc_.share_class for sc_ in out.share_classes] == ["I"]
    assert out.share_classes[0].months_count == 2
    assert [t.key for t in out.terms] == ["fund_aum", "management_fee_pct"]
    fee = next(t for t in out.terms if t.key == "management_fee_pct")
    assert fee.value_numeric == 0.02
    assert fee.provenance.status == "verified"
    assert len(out.returns_by_month) == 2
    assert out.returns_by_month[0].vote_agreement == 2
    assert out.returns_by_month[1].provenance.status == "flagged"
    assert out.stats.latest_year == 2025
    assert abs(out.stats.cumulative_return - (-0.0203)) < 1e-9
    assert abs(out.stats.best_month - 0.01) < 1e-9
    assert abs(out.stats.worst_month - (-0.03)) < 1e-9
    assert out.stats.months_count == 2
    assert out.aliases[0].alias == "AMF Offshore"
    assert out.aliases[0].source_document_id == str(doc.id)
    assert [d.name for d in out.source_documents] == ["Atlas Q1.pdf"]


async def test_get_fund_no_returns_nulls_stats(seed, session_factory):
    fund = await seed_fund(seed, name="Empty Fund", strategy=None, inception=None)
    await seed_share_class(seed, fund.id)
    out = await FundsService(session_factory).get_fund(fund.id)
    assert out.identity.inception_date is None
    assert out.share_classes[0].months_count == 0
    assert out.terms == []
    assert out.returns_by_month == []
    assert out.aliases == []
    assert out.source_documents == []
    assert out.stats == out.stats.__class__(
        latest_year=None, ytd=None, cumulative_return=None,
        best_month=None, worst_month=None, months_count=0,
    )


async def test_get_fund_alias_without_document(seed, session_factory):
    fund = await seed_fund(seed)
    await seed_alias(seed, fund.id, "No-Doc Alias", decided_by="user", doc_id=None)
    out = await FundsService(session_factory).get_fund(fund.id)
    assert out.aliases[0].source_document_id is None


async def test_fund_returns_404_unknown_fund(seed, session_factory):
    with pytest.raises(NotFoundError):
        await FundsService(session_factory).fund_returns(_uuid.uuid4(), share_class_id=None)


async def test_fund_returns_default_primary_share_class(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id, share_class="I")
    await seed_return(seed, sc.id, doc.id, 2024, 12, 0.04)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)
    await seed_return(seed, sc.id, doc.id, 2025, 2, 0.02)

    out = await FundsService(session_factory).fund_returns(fund.id, share_class_id=None)
    assert out.share_class_id == str(sc.id)
    assert [(p.year, p.month) for p in out.points] == [(2024, 12), (2025, 1), (2025, 2)]
    assert set(out.ytd_by_year) == {"2024", "2025"}
    assert abs(out.ytd_by_year["2025"] - 0.0302) < 1e-9


async def test_fund_returns_explicit_share_class(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc_i = await seed_share_class(seed, fund.id, share_class="I")
    sc_a = await seed_share_class(seed, fund.id, share_class="A")
    await seed_return(seed, sc_i.id, doc.id, 2025, 1, 0.01)
    await seed_return(seed, sc_i.id, doc.id, 2025, 2, 0.01)
    await seed_return(seed, sc_a.id, doc.id, 2025, 1, 0.09)

    out = await FundsService(session_factory).fund_returns(fund.id, share_class_id=sc_a.id)
    assert out.share_class_id == str(sc_a.id)
    assert [p.value for p in out.points] == [0.09]


async def test_fund_returns_share_class_not_in_fund_404(seed, session_factory):
    fund = await seed_fund(seed)
    await seed_share_class(seed, fund.id, share_class="I")
    with pytest.raises(NotFoundError):
        await FundsService(session_factory).fund_returns(fund.id, share_class_id=_uuid.uuid4())


async def test_fund_returns_empty_when_no_returns(seed, session_factory):
    fund = await seed_fund(seed)
    out = await FundsService(session_factory).fund_returns(fund.id, share_class_id=None)
    assert out.share_class_id is None
    assert out.points == []
    assert out.ytd_by_year == {}


async def test_fund_returns_explicit_share_class_with_no_returns(seed, session_factory):
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id, share_class="I")
    out = await FundsService(session_factory).fund_returns(fund.id, share_class_id=sc.id)
    assert out.share_class_id == str(sc.id)
    assert out.points == []
    assert out.ytd_by_year == {}


async def test_returns_cell_carries_provenance_and_votes(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.0123, source_quote="January: +1.23%",
                      source_page=4, vote_agreement=3)
    out = await FundsService(session_factory).returns_pivot(
        strategy=None, year=2025, status=None, limit=50, offset=0
    )
    cell = out.rows[0].cells["2025-01"]
    assert cell.vote_agreement == 3
    assert cell.provenance.source_quote == "January: +1.23%"
    assert cell.provenance.source_page == 4
    assert cell.provenance.source_document_id == str(doc.id)


async def test_get_fund_terms_dedupe_latest_per_key(seed, session_factory):
    from datetime import date

    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    await seed_fact(seed, fund.id, doc.id, "management_fee_pct", value_numeric=0.02,
                    as_of=date(2025, 3, 31))
    await seed_fact(seed, fund.id, doc.id, "management_fee_pct", value_numeric=0.0175,
                    as_of=date(2026, 3, 31))
    out = await FundsService(session_factory).get_fund(fund.id)
    fee_terms = [t for t in out.terms if t.key == "management_fee_pct"]
    assert len(fee_terms) == 1
    assert fee_terms[0].value_numeric == 0.0175
    assert fee_terms[0].as_of_date == "2026-03-31"


async def test_latest_facts_by_key_is_order_independent():
    from datetime import date

    from app.adapters.orm import FundFact
    from app.features.funds.service import _latest_facts_by_key

    older = FundFact(key="management_fee_pct", as_of_date=date(2025, 1, 1))
    newer = FundFact(key="management_fee_pct", as_of_date=date(2026, 1, 1))
    undated = FundFact(key="management_fee_pct", as_of_date=None)
    other = FundFact(key="fund_aum", as_of_date=date(2026, 1, 1))
    assert _latest_facts_by_key([older, newer]) == [newer]
    assert _latest_facts_by_key([newer, older]) == [newer]
    assert _latest_facts_by_key([undated, newer]) == [newer]
    assert _latest_facts_by_key([newer, undated]) == [newer]
    assert [f.key for f in _latest_facts_by_key([newer, other])] == ["fund_aum", "management_fee_pct"]
    assert _latest_facts_by_key([]) == []
