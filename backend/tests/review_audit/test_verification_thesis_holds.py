"""VERIFICATION-THESIS PROOF (positive) — for the path the checks DO cover, the
pipeline is fail-closed: a corrupted return cell cannot pass as 'verified'.

Two independent corruptions of a single Jan cell, run through the REAL pipeline:
  (a) value/quote mismatch  -> status 'mismatch'  (arithmetic value<->quote check)
  (b) quote not in document  -> status 'flagged'   (grounding check)
Both route a review item (D8). These PASS today = the core fraud check is sound for
monthly returns.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.adapters.orm import Document, MonthlyReturn, ReviewItem
from app.features.pipeline.service import PipelineService
from app.schemas.extraction import (
    ClassifyResult,
    FundIdentity,
    ProvNum,
    ProvStr,
    ReportedStats,
    ReturnCell,
    ReturnsGrid,
)
from tests.fakes import FakeClock, FakeLLM, MemBlobStore
from tests.features.pipeline.fixture import ATLAS_PDF

pytestmark = pytest.mark.asyncio(loop_scope="session")
_PDF = "application/pdf"


def _identity() -> FundIdentity:
    blank = ProvStr()
    return FundIdentity(
        fund_name=ProvStr(value="Atlas Global Opportunities Fund Ltd", page=1),
        manager_firm=blank, share_class=ProvStr(value="A", page=1),
        currency=ProvStr(value="USD", page=1), strategy=blank, inception=blank, as_of=blank,
        management_fee_pct=ProvNum(), incentive_fee_pct=ProvNum(),
        hurdle=blank, high_water_mark=blank, redemption_frequency=blank,
        notice_days=ProvNum(), lockup_months=ProvNum(), gate_pct=ProvNum(),
        administrator=blank, auditor=blank, prime_brokers=blank, fund_aum=blank, firm_aum=blank,
    )


def _stats() -> ReportedStats:
    return ReportedStats(
        annualized_return=ProvNum(), annualized_volatility=ProvNum(), sharpe_ratio=ProvNum(),
        max_drawdown=ProvNum(), positive_months_pct=ProvNum(), best_month=ProvNum(),
        worst_month=ProvNum(),
    )


def _grid(value: float, quote: str) -> ReturnsGrid:
    return ReturnsGrid(
        table_present=True, structure_note="2026 Jan",
        markdown_transcription="grid",
        cells=[ReturnCell(year=2026, month=1, value=value, source_quote=quote, page=1)],
        ytd=[],
    )


def _queue(llm: FakeLLM, *, value: float, quote: str) -> None:
    llm.queue(ClassifyResult(doc_type="factsheet", confidence="high", reason="r"))
    llm.queue(_identity())
    llm.queue(_stats())
    g = _grid(value, quote)
    llm.queue(g, _grid(value, quote), _grid(value, quote))


async def _seed_doc(seed, blobs: MemBlobStore, name: str) -> Document:
    ref = blobs.save(ATLAS_PDF)
    doc = Document(name=name, mime_type=_PDF, source="upload", status="downloaded",
                   blob_ref=ref, md5="abc123")
    seed.add(doc)
    await seed.flush()
    return doc


def _svc(session_factory, llm, blobs, settings) -> PipelineService:
    return PipelineService(session_factory, llm, blobs, settings, FakeClock())


async def test_value_quote_mismatch_is_caught(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
) -> None:
    """value says 5.00% but quote says 1.24% -> 'mismatch' + review item."""
    doc = await _seed_doc(seed, mem_blobs, "corrupt-value.pdf")
    # ATLAS_PDF text layer contains "1.24%"; we ground the quote but lie about the value.
    _queue(fake_llm, value=0.05, quote="1.24%")
    await _svc(session_factory, fake_llm, mem_blobs, settings).process_document(doc.id)

    jan = await seed.scalar(
        select(MonthlyReturn).where(MonthlyReturn.source_document_id == doc.id)
    )
    assert jan is not None
    assert jan.status == "mismatch", f"corrupted value passed as {jan.status!r}"
    assert jan.confidence == "low"
    item = await seed.scalar(
        select(ReviewItem).where(ReviewItem.ref_table == "monthly_returns")
    )
    assert item is not None


async def test_ungrounded_quote_is_flagged(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
) -> None:
    """quote text absent from the PDF -> 'flagged' (quote_not_in_text)."""
    doc = await _seed_doc(seed, mem_blobs, "corrupt-quote.pdf")
    _queue(fake_llm, value=0.0313, quote="3.13% (this exact string is not in the doc text 9z)")
    await _svc(session_factory, fake_llm, mem_blobs, settings).process_document(doc.id)

    jan = await seed.scalar(
        select(MonthlyReturn).where(MonthlyReturn.source_document_id == doc.id)
    )
    assert jan is not None
    assert jan.status == "flagged"
    assert jan.flag_reason == "quote_not_in_text"
