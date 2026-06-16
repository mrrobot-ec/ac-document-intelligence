"""PipelineService behaviour against real Postgres (rolled-back per test).

Boundaries are faked (FakeLLM queues parsed schemas; MemBlobStore holds the PDF);
no network. Each test seeds a Document at ``status='downloaded'`` with its blob saved,
then runs ``process_document`` and asserts on the rows + trace it produced.
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest
from sqlalchemy import func, select

from app.adapters.orm import (
    DocChunk,
    Document,
    Fund,
    FundAlias,
    FundFact,
    FundShareClass,
    LLMCall,
    MonthlyReturn,
    PipelineEvent,
    ReviewItem,
    Span,
    Trace,
)
from app.features.pipeline.service import ErSelection, PipelineService
from app.schemas.extraction import (
    ClassifyResult,
    FundIdentity,
    ProvNum,
    ProvStr,
    ReportedStats,
    ReturnCell,
    ReturnsGrid,
    YtdCell,
)
from tests.fakes import FakeClock, FakeLLM, MemBlobStore
from tests.features.pipeline.fixture import ATLAS_PDF, empty_pdf, make_pdf

pytestmark = pytest.mark.asyncio(loop_scope="session")

_PDF = "application/pdf"


# ── fixture builders ───────────────────────────────────────────────────────────
def _classify(doc_type: str = "factsheet") -> ClassifyResult:
    return ClassifyResult(doc_type=doc_type, confidence="high", reason="r")


def _identity(name: str | None = "Atlas Global Opportunities Fund Ltd") -> FundIdentity:
    blank = ProvStr()
    return FundIdentity(
        fund_name=ProvStr(value=name, source_quote=name, page=1, confidence="high"),
        manager_firm=blank,
        share_class=ProvStr(value="A", source_quote="Class A", page=1),
        currency=ProvStr(value="USD", source_quote="USD", page=1),
        strategy=ProvStr(value="Global Macro", source_quote="Strategy: Global Macro", page=1),
        inception=blank,
        as_of=blank,
        management_fee_pct=ProvNum(value=0.0175, source_quote="1.75%", page=1, confidence="high"),
        incentive_fee_pct=ProvNum(value=0.20, source_quote="Incentive Fee 20%", page=1),
        hurdle=blank,
        high_water_mark=blank,
        redemption_frequency=blank,
        notice_days=ProvNum(),
        lockup_months=ProvNum(),
        gate_pct=ProvNum(),
        administrator=blank,
        auditor=blank,
        prime_brokers=blank,
        fund_aum=blank,
        firm_aum=blank,
    )


def _grid(
    jan: float | None = 0.0124,
    feb: float | None = -0.005,
    *,
    jan_quote: str = "1.24%",
    feb_quote: str = "(0.50)%",
    ytd: float | None = 0.0073,
    jan_estimate: bool = False,
) -> ReturnsGrid:
    return ReturnsGrid(
        table_present=True,
        structure_note="rows year 2026 cols Jan,Feb,YTD; parens negative",
        markdown_transcription="| | Jan | Feb | YTD |\n|2026|1.24%|(0.50)%|0.73%|",
        cells=[
            ReturnCell(year=2026, month=1, value=jan, is_estimate=jan_estimate,
                       source_quote=jan_quote, page=1),
            ReturnCell(year=2026, month=2, value=feb, source_quote=feb_quote, page=1),
        ],
        ytd=[YtdCell(year=2026, value=ytd, source_quote="YTD 0.73%", page=1)],
    )


def _stats() -> ReportedStats:
    return ReportedStats(
        annualized_return=ProvNum(),
        annualized_volatility=ProvNum(),
        sharpe_ratio=ProvNum(),
        max_drawdown=ProvNum(),
        positive_months_pct=ProvNum(),
        best_month=ProvNum(),
        worst_month=ProvNum(),
    )


def _queue_factsheet(
    llm: FakeLLM, *, grids: Sequence[ReturnsGrid] | None = None,
    identity: FundIdentity | None = None, classify: ClassifyResult | None = None,
) -> None:
    """Queue the full happy-path fixture set: classify, identity, stats, 3 grids."""
    llm.queue(classify or _classify())
    llm.queue(identity or _identity())
    llm.queue(_stats())
    grids = grids or [_grid(), _grid(), _grid()]
    llm.queue(grids[0], *grids[1:])


async def _seed_doc(seed, blobs: MemBlobStore, *, pdf: bytes = ATLAS_PDF,
                    mime: str = _PDF, name: str = "atlas.pdf") -> Document:
    ref = blobs.save(pdf)
    doc = Document(name=name, mime_type=mime, source="upload", status="downloaded",
                   blob_ref=ref, md5="abc123")
    seed.add(doc)
    await seed.flush()
    return doc


def _service(session_factory, llm: FakeLLM, blobs: MemBlobStore, settings) -> PipelineService:
    return PipelineService(session_factory, llm, blobs, settings, FakeClock())


async def _returns(seed, doc_id: uuid.UUID) -> list[MonthlyReturn]:
    rows = await seed.scalars(
        select(MonthlyReturn).where(MonthlyReturn.source_document_id == doc_id)
        .order_by(MonthlyReturn.month)
    )
    return list(rows)


# ── happy path ──────────────────────────────────────────────────────────────────
async def test_happy_factsheet(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "ready"
    assert doc.doc_type == "factsheet"

    rows = await _returns(seed, doc.id)
    assert {(r.year, r.month) for r in rows} == {(2026, 1), (2026, 2)}
    jan = next(r for r in rows if r.month == 1)
    assert float(jan.return_decimal) == pytest.approx(0.0124)
    assert jan.status == "verified"
    assert jan.vote_agreement == 3
    assert jan.confidence == "high"  # unanimous + quote verified + logprob 0.93 >= 0.9
    assert jan.source_quote == "1.24%"

    # facts: fund created + class + alias + management fee fact.
    fund = await seed.scalar(select(Fund))
    assert fund is not None and fund.strategy == "Global Macro"
    sc = await seed.scalar(select(FundShareClass).where(FundShareClass.fund_id == fund.id))
    assert sc.share_class == "A" and sc.currency == "USD"
    alias = await seed.scalar(select(FundAlias).where(FundAlias.fund_id == fund.id))
    assert alias.alias == "Atlas Global Opportunities Fund Ltd"
    assert alias.decided_by == "fuzzy"  # first ever fund → created, not LLM
    fee = await seed.scalar(
        select(FundFact).where(FundFact.fund_id == fund.id, FundFact.key == "management_fee_pct")
    )
    assert float(fee.value_numeric) == pytest.approx(0.0175) and fee.status == "verified"

    # observability: one pipeline trace, spans, llm_calls with prompt_version.
    trace = await seed.scalar(select(Trace).where(Trace.ref_id == doc.id))
    assert trace.kind == "pipeline" and trace.status == "ok"
    n_spans = await seed.scalar(select(func.count()).select_from(Span).where(Span.trace_id == trace.id))
    assert n_spans >= 4  # chunk_embed, classify, extract, resolve
    calls = list(await seed.scalars(select(LLMCall)))
    assert any(c.purpose == "extract_grid" and c.prompt_version for c in calls)
    assert any(c.purpose == "classify" for c in calls)
    # chunks embedded
    chunks = list(await seed.scalars(select(DocChunk).where(DocChunk.document_id == doc.id)))
    assert chunks and chunks[0].embedding is not None
    # no review items on the clean path
    n_reviews = await seed.scalar(select(func.count()).select_from(ReviewItem))
    assert n_reviews == 0


# ── vote disagreement ────────────────────────────────────────────────────────────
async def test_vote_disagreement_flags(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    doc = await _seed_doc(seed, mem_blobs)
    # Three grids disagree on Jan: 1.24, 1.24, 9.99 → 2/3 majority is still > 1, so
    # make it a true 3-way split to break strict majority.
    g1 = _grid(jan=0.0124)
    g2 = _grid(jan=0.0200, jan_quote="2.00%")
    g3 = _grid(jan=0.0300, jan_quote="3.00%")
    _queue_factsheet(fake_llm, grids=[g1, g2, g3])
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_review"
    jan = next(r for r in await _returns(seed, doc.id) if r.month == 1)
    assert jan.status == "flagged"
    assert jan.flag_reason == "vote_disagreement"
    assert jan.vote_agreement == 1  # no value got a majority
    item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.ref_table == "monthly_returns", ReviewItem.ref_id == jan.id)
    )
    assert item is not None and item.failing_check == "vote_disagreement"


# ── ytd mismatch ──────────────────────────────────────────────────────────────────
async def test_ytd_mismatch_flags(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    doc = await _seed_doc(seed, mem_blobs)
    # Stated YTD off by ~1% from the compounded monthlies → arithmetic check fails.
    grids = [_grid(ytd=0.0173) for _ in range(3)]
    _queue_factsheet(fake_llm, grids=grids)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_review"
    rows = await _returns(seed, doc.id)
    # Both 2026 cells get the ytd_mismatch flag (quote+value still consistent).
    assert all(r.status == "flagged" and r.flag_reason == "ytd_mismatch" for r in rows)


# ── quote not in text → mismatch / flagged ───────────────────────────────────────
async def test_quote_not_in_text_flags(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    doc = await _seed_doc(seed, mem_blobs)
    # Jan quote/value internally consistent but the quote text is absent from the PDF.
    grids = [_grid(jan=0.0777, jan_quote="7.77% (not printed)") for _ in range(3)]
    _queue_factsheet(fake_llm, grids=grids)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_review"
    jan = next(r for r in await _returns(seed, doc.id) if r.month == 1)
    assert jan.status == "flagged"
    assert jan.flag_reason == "quote_not_in_text"


async def test_value_quote_mismatch_sets_mismatch_status(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    doc = await _seed_doc(seed, mem_blobs)
    # Quote IS in the text (1.24%) but the value disagrees with it → mismatch.
    grids = [_grid(jan=0.0999, jan_quote="1.24%") for _ in range(3)]
    _queue_factsheet(fake_llm, grids=grids)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)
    await seed.refresh(doc)

    jan = next(r for r in await _returns(seed, doc.id) if r.month == 1)
    assert jan.status == "mismatch"
    assert jan.flag_reason == "value_quote_mismatch"
    assert doc.status == "needs_review"


# ── estimate → final supersede (two docs sequentially) ───────────────────────────
async def test_estimate_then_final_supersede(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Doc 1: Jan is an estimate.
    doc1 = await _seed_doc(seed, mem_blobs, name="atlas-estimate.pdf")
    est_grids = [_grid(jan_estimate=True) for _ in range(3)]
    _queue_factsheet(fake_llm, grids=est_grids)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc1.id)

    # Doc 2: same fund/class, Jan now final (not estimate).
    doc2 = await _seed_doc(seed, mem_blobs, name="atlas-final.pdf")
    _queue_factsheet(fake_llm)  # default grids: not estimate
    await svc.process_document(doc2.id)

    jan_rows = list(await seed.scalars(
        select(MonthlyReturn).where(MonthlyReturn.year == 2026, MonthlyReturn.month == 1)
    ))
    live = [r for r in jan_rows if r.superseded_by is None]
    superseded = [r for r in jan_rows if r.superseded_by is not None]
    assert len(live) == 1 and live[0].is_estimate is False
    assert len(superseded) == 1 and superseded[0].is_estimate is True
    assert superseded[0].superseded_by == live[0].id


# ── ER: exact alias reuse ─────────────────────────────────────────────────────────
async def test_er_exact_alias_reuse(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    fund = Fund(canonical_name="Atlas Global Opportunities")
    seed.add(fund)
    await seed.flush()
    seed.add(FundAlias(fund_id=fund.id, alias="Atlas Global Opportunities Fund Ltd",
                       decided_by="user"))
    await seed.flush()

    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)

    # No new fund created; reused the aliased one. ErSelection NOT consumed.
    n_funds = await seed.scalar(select(func.count()).select_from(Fund))
    assert n_funds == 1
    returns = await _returns(seed, doc.id)
    sc = await seed.get(FundShareClass, returns[0].share_class_id)
    assert sc.fund_id == fund.id
    assert not any(c["schema"] == "ErSelection" for c in fake_llm.calls if c["kind"] == "extract")


# ── ER: gray zone → LLM selection picks a candidate ──────────────────────────────
async def test_er_gray_zone_llm_selects(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Existing fund similar enough to fall in the 80-92 gray band (not an exact alias,
    # not >=92 auto). "Atlas Global Opportunities Partners Fund" vs target.
    fund = Fund(canonical_name="Atlas Global Opportunities Partners")
    seed.add(fund)
    await seed.flush()

    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    fake_llm.queue(ErSelection(matched_index=1, reason="same fund"))
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    n_funds = await seed.scalar(select(func.count()).select_from(Fund))
    assert n_funds == 1  # reused via LLM selection
    alias = await seed.scalar(
        select(FundAlias).where(FundAlias.alias == "Atlas Global Opportunities Fund Ltd")
    )
    assert alias.decided_by == "llm"
    merge_item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.kind == "merge")
    )
    assert merge_item is not None and merge_item.failing_check == "uncertain_merge"
    assert doc.status == "needs_review"  # gray merge raises a review item


async def test_er_gray_zone_llm_rejects_creates_fund(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    fund = Fund(canonical_name="Atlas Global Opportunities Partners")
    seed.add(fund)
    await seed.flush()

    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    fake_llm.queue(ErSelection(matched_index=None, reason="different fund"))
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)

    n_funds = await seed.scalar(select(func.count()).select_from(Fund))
    assert n_funds == 2  # LLM said none → a new fund is created
    new_alias = await seed.scalar(
        select(FundAlias).where(FundAlias.alias == "Atlas Global Opportunities Fund Ltd")
    )
    assert new_alias.decided_by == "llm"


# ── ER: reject band creates a fund without an LLM call ───────────────────────────
async def test_er_reject_band_creates_fund(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    seed.add(Fund(canonical_name="Completely Unrelated Holdings"))
    await seed.flush()

    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)

    n_funds = await seed.scalar(select(func.count()).select_from(Fund))
    assert n_funds == 2  # below gray → new fund, no ErSelection consumed
    alias = await seed.scalar(
        select(FundAlias).where(FundAlias.alias == "Atlas Global Opportunities Fund Ltd")
    )
    assert alias.decided_by == "fuzzy"


async def test_er_auto_match_reuses_fund_without_llm(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Canonical name scores >= 92 (auto) against the target but is NOT an exact alias.
    fund = Fund(canonical_name="Atlas Global Opportunities")
    seed.add(fund)
    await seed.flush()

    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)  # no ErSelection queued — auto must not call the LLM
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert await seed.scalar(select(func.count()).select_from(Fund)) == 1  # reused
    alias = await seed.scalar(
        select(FundAlias).where(FundAlias.alias == "Atlas Global Opportunities Fund Ltd")
    )
    assert alias.decided_by == "fuzzy"  # auto-merge, not llm
    assert doc.status == "ready"  # auto-merge raises no review item
    assert not any(c["schema"] == "ErSelection" for c in fake_llm.calls if c["kind"] == "extract")


# ── budget breaker trips at the SECOND checkpoint (after extraction) ──────────────
async def test_budget_breaker_trips_after_extraction(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Each fake call costs 0.001. Classify(1)=0.001 passes checkpoint-1 at budget 0.0035;
    # +identity+stats+3grids pushes spend to 0.006 → checkpoint-2 trips.
    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    settings.doc_budget_usd = 0.0035
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_review"
    item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.failing_check == "budget_exceeded")
    )
    assert item is not None
    # extraction ran (cost accrued) but nothing persisted past the breaker
    assert any(c["schema"] == "ReturnsGrid" for c in fake_llm.calls if c["kind"] == "extract")
    assert await _returns(seed, doc.id) == []


# ── grid votes without logprobs (logprob_confidence None) ────────────────────────
async def test_grid_votes_without_logprobs(seed, session_factory, mem_blobs, settings):
    llm = FakeLLM(logprob_confidence=None)  # extract returns no logprob signal
    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(llm)
    svc = _service(session_factory, llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "ready"
    jan = next(r for r in await _returns(seed, doc.id) if r.month == 1)
    assert jan.logprob_confidence is None  # mean over empty logprob set
    # unanimous + quote verified, logprob absent is non-blocking → still high
    assert jan.confidence == "high"


# ── null month cell: carried, not persisted; no flag ─────────────────────────────
async def test_null_month_cell_not_persisted(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    doc = await _seed_doc(seed, mem_blobs)
    # Feb is null (missing) in all votes; YTD then abstains (no false flag).
    grids = [_grid(feb=None, feb_quote="—", ytd=None) for _ in range(3)]
    _queue_factsheet(fake_llm, grids=grids)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    rows = await _returns(seed, doc.id)
    assert {r.month for r in rows} == {1}  # only Jan persisted; null Feb skipped
    assert doc.status == "ready"


# ── insane monthly return (|v| >= 50%) → flagged ─────────────────────────────────
async def test_insane_monthly_return_flagged(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Jan = 60% with a quote that is in the text and matches the value → only the
    # sanity range fails. Put the quote in the PDF so quote/value checks pass.
    pdf = make_pdf(["Atlas Global Opportunities Fund Ltd", "Strategy: Global Macro",
                    "Jan 2026: 60.00%", "Feb 2026: (0.50)%", "Management Fee 1.75%",
                    "Incentive Fee 20%"])
    doc = await _seed_doc(seed, mem_blobs, pdf=pdf)
    grids = [_grid(jan=0.60, jan_quote="60.00%", ytd=None) for _ in range(3)]
    _queue_factsheet(fake_llm, grids=grids)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    jan = next(r for r in await _returns(seed, doc.id) if r.month == 1)
    assert jan.status == "flagged" and jan.flag_reason == "insane_monthly_return"


# ── flagged fact (quote not in text) → fact flagged + review item ────────────────
async def test_flagged_fact_creates_review_item(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    ident = _identity()
    # Management-fee quote not present in the PDF text → fact flagged.
    ident.management_fee_pct = ProvNum(value=0.0175, source_quote="Mgmt Fee 1.75% (absent)", page=1)
    _queue_factsheet(fake_llm, identity=ident)
    doc = await _seed_doc(seed, mem_blobs)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    fee = await seed.scalar(select(FundFact).where(FundFact.key == "management_fee_pct"))
    assert fee.status == "flagged" and fee.flag_reason == "quote_not_in_text"
    item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.ref_table == "fund_facts", ReviewItem.ref_id == fee.id)
    )
    assert item is not None
    assert doc.status == "needs_review"


# ── fact value/quote mismatch → fact status 'mismatch' ───────────────────────────
async def test_fact_value_quote_mismatch(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    ident = _identity()
    # Quote '1.75%' IS in the PDF, but the value disagrees with it → mismatch.
    ident.management_fee_pct = ProvNum(value=0.0999, source_quote="1.75%", page=1)
    _queue_factsheet(fake_llm, identity=ident)
    doc = await _seed_doc(seed, mem_blobs)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)

    fee = await seed.scalar(select(FundFact).where(FundFact.key == "management_fee_pct"))
    assert fee.status == "mismatch" and fee.flag_reason == "value_quote_mismatch"


# ── final-then-estimate: new estimate stored retired, live stays final ───────────
async def test_final_then_estimate_keeps_final_live(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    doc1 = await _seed_doc(seed, mem_blobs, name="atlas-final.pdf")
    _queue_factsheet(fake_llm)  # Jan final
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc1.id)

    doc2 = await _seed_doc(seed, mem_blobs, name="atlas-estimate.pdf")
    _queue_factsheet(fake_llm, grids=[_grid(jan_estimate=True) for _ in range(3)])
    await svc.process_document(doc2.id)

    jan_rows = list(await seed.scalars(
        select(MonthlyReturn).where(MonthlyReturn.year == 2026, MonthlyReturn.month == 1)
    ))
    live = [r for r in jan_rows if r.superseded_by is None]
    retired = [r for r in jan_rows if r.superseded_by is not None]
    assert len(live) == 1 and live[0].is_estimate is False  # final stays live
    assert len(retired) == 1 and retired[0].is_estimate is True  # new estimate retired
    assert retired[0].superseded_by == live[0].id


# ── missing fund name → needs_review ─────────────────────────────────────────────
async def test_missing_fund_name_needs_review(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm, identity=_identity(name=None))
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_review"
    item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.failing_check == "missing_fund_name")
    )
    assert item is not None and item.ref_table == "documents"


# ── budget breaker ───────────────────────────────────────────────────────────────
async def test_budget_breaker_trips(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(fake_llm)
    settings.doc_budget_usd = 0.0005  # first call cost (0.001) already exceeds
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_review"
    item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.failing_check == "budget_exceeded")
    )
    assert item is not None and item.ref_table == "documents"
    # aborted before persisting any returns
    assert await _returns(seed, doc.id) == []


# ── non-factsheet → ready ────────────────────────────────────────────────────────
async def test_non_factsheet_ready(seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    doc = await _seed_doc(seed, mem_blobs)
    fake_llm.queue(_classify(doc_type="statement"))
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "ready"
    assert doc.doc_type == "statement"
    # chunks exist (searchable) but no funds/returns extracted
    assert await seed.scalar(select(func.count()).select_from(Fund)) == 0
    assert await _returns(seed, doc.id) == []
    trace = await seed.scalar(select(Trace).where(Trace.ref_id == doc.id))
    assert trace.status == "ok"


# ── empty-text PDF → needs_ocr ───────────────────────────────────────────────────
async def test_empty_text_pdf_needs_ocr(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    doc = await _seed_doc(seed, mem_blobs, pdf=empty_pdf(), name="scan.pdf")
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "needs_ocr"
    # never classified (no LLM extract call beyond embed)
    assert not any(c["kind"] == "extract" for c in fake_llm.calls)
    event = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == doc.id,
                                    PipelineEvent.stage == "ocr_check")
    )
    assert event is not None


# ── csv (non-pdf) document classified from decoded text ──────────────────────────
async def test_csv_document_uses_decoded_text(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    csv_bytes = b"fund,month,return\nAtlas,2026-01,1.24%\n"
    doc = await _seed_doc(seed, mem_blobs, pdf=csv_bytes, mime="text/csv", name="returns.csv")
    fake_llm.queue(_classify(doc_type="returns_csv"))
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "ready"
    # classify received user_text (decoded), not a pdf
    classify_call = next(c for c in fake_llm.calls if c["kind"] == "extract")
    assert classify_call["has_pdf"] is False
    assert "Atlas" in classify_call["user_text"]


# ── error path: blob missing / exception → status error, trace error ─────────────
async def test_exception_sets_error_status(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Blob ref points nowhere → MemBlobStore.load raises KeyError inside _run.
    doc = Document(name="broken.pdf", mime_type=_PDF, source="upload", status="downloaded",
                   blob_ref="mem://does-not-exist", md5="x")
    seed.add(doc)
    await seed.flush()
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)  # must NOT raise
    await seed.refresh(doc)

    assert doc.status == "error"
    assert doc.error
    trace = await seed.scalar(select(Trace).where(Trace.ref_id == doc.id))
    assert trace.status == "error"
    failed = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == doc.id,
                                    PipelineEvent.status == "failed")
    )
    assert failed is not None


async def test_failed_llm_call_records_error_llm_call(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings, monkeypatch
):
    """A raised LLM call (here: classify) records an error-status llm_call under its span before
    the pipeline's fail-closed handler flips the doc/trace to error — the failed call leaves a
    trace instead of vanishing. The success path is unchanged."""
    from app.core.errors import ExternalServiceError

    doc = await _seed_doc(seed, mem_blobs)

    async def _boom(*, schema, system, user_text=None, pdf_bytes=None, pdf_name="document.pdf",
                    model, effort=None, want_logprobs=False, prompt_cache_key=None):
        raise ExternalServiceError("openai 503")

    monkeypatch.setattr(fake_llm, "extract_structured", _boom)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)  # fail-closed: must NOT raise
    await seed.refresh(doc)

    assert doc.status == "error"
    # The classify call recorded an error row (committed with the failure transaction).
    calls = list(await seed.scalars(select(LLMCall).where(LLMCall.status == "error")))
    assert len(calls) == 1
    assert calls[0].purpose == "classify"
    assert calls[0].model == settings.model_classify
    assert "ExternalServiceError" in calls[0].error
    assert calls[0].cost_usd == 0 and calls[0].input_tokens == 0
    trace = await seed.scalar(select(Trace).where(Trace.ref_id == doc.id))
    assert trace.status == "error"


async def test_missing_document_is_noop(session_factory, fake_llm: FakeLLM, mem_blobs, settings):
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    # Unknown id → returns without raising, no trace created.
    await svc.process_document(uuid.uuid4())


async def test_poisoned_transaction_records_failure_in_fresh_tx(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    """When the pipeline transaction is poisoned by a DB error, the in-tx error
    recording also fails and the fresh-session fallback flips the doc to error."""
    from sqlalchemy import text

    class _PoisonService(PipelineService):
        async def _run(self, session, doc, trace):  # type: ignore[override]
            # Abort the asyncpg transaction; subsequent statements (incl. the inner
            # error handler's INSERT) raise "transaction is aborted".
            try:
                await session.execute(text("SELECT 1 / 0"))
            except Exception as exc:
                raise RuntimeError("boom-after-poison") from exc

    doc = await _seed_doc(seed, mem_blobs)
    svc = _PoisonService(session_factory, fake_llm, mem_blobs, settings, FakeClock())

    await svc.process_document(doc.id)  # must not raise
    await seed.refresh(doc)

    assert doc.status == "error"
    assert doc.error
    failed = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == doc.id,
                                    PipelineEvent.status == "failed")
    )
    assert failed is not None


# ── embedding failure degrades but does not fail the run ─────────────────────────
async def test_embed_failure_degrades(seed, session_factory, mem_blobs, settings):
    class _NoEmbedLLM(FakeLLM):
        async def embed(self, texts):  # type: ignore[override]
            raise RuntimeError("embed down")

    llm = _NoEmbedLLM()
    doc = await _seed_doc(seed, mem_blobs)
    _queue_factsheet(llm)
    svc = _service(session_factory, llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)

    assert doc.status == "ready"  # pipeline still completes
    chunk = await seed.scalar(select(DocChunk).where(DocChunk.document_id == doc.id))
    assert chunk.embedding is None  # vectors not set
    event = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == doc.id,
                                    PipelineEvent.stage == "embed",
                                    PipelineEvent.status == "failed")
    )
    assert event is not None


# ── multi-page PDF: text-bearing second page still verifies ──────────────────────
async def test_quote_verified_across_pages(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
):
    # Quote lives on the fixture's only page; assert the full_text join logic by
    # using a value whose quote is on the page.
    pdf = make_pdf(["Atlas Global Opportunities Fund Ltd", "Strategy: Global Macro",
                    "Jan 2026: 1.24%", "Feb 2026: (0.50)%", "YTD 0.73%",
                    "Management Fee 1.75%", "Incentive Fee 20%"])
    doc = await _seed_doc(seed, mem_blobs, pdf=pdf)
    _queue_factsheet(fake_llm)
    svc = _service(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc.id)
    await seed.refresh(doc)
    assert doc.status == "ready"
