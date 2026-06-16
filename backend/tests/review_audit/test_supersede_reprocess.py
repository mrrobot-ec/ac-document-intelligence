"""ADVERSARIAL AUDIT — supersede invariants under reprocess / re-extraction.

Runs the real PipelineService against real Postgres (partial unique index
uq_live_return enforced). Checks the stated invariant: at most ONE live row
(superseded_by IS NULL) per (share_class, year, month), and that reprocessing the
SAME document does not silently fork history into duplicates.

These are written to PASS if the code is correct (they are verification, not
expected-fail) — they probe an area the existing suite exercises only with two
DISTINCT documents.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.adapters.orm import Document, MonthlyReturn
from app.features.pipeline.service import PipelineService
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
from tests.features.pipeline.fixture import ATLAS_PDF

pytestmark = pytest.mark.asyncio(loop_scope="session")
_PDF = "application/pdf"


def _classify() -> ClassifyResult:
    return ClassifyResult(doc_type="factsheet", confidence="high", reason="r")


def _identity() -> FundIdentity:
    blank = ProvStr()
    return FundIdentity(
        fund_name=ProvStr(value="Atlas Global Opportunities Fund Ltd",
                          source_quote="Atlas Global Opportunities Fund Ltd", page=1),
        manager_firm=blank,
        share_class=ProvStr(value="A", source_quote="Class A", page=1),
        currency=ProvStr(value="USD", source_quote="USD", page=1),
        strategy=blank, inception=blank, as_of=blank,
        management_fee_pct=ProvNum(), incentive_fee_pct=ProvNum(),
        hurdle=blank, high_water_mark=blank, redemption_frequency=blank,
        notice_days=ProvNum(), lockup_months=ProvNum(), gate_pct=ProvNum(),
        administrator=blank, auditor=blank, prime_brokers=blank, fund_aum=blank, firm_aum=blank,
    )


def _grid() -> ReturnsGrid:
    return ReturnsGrid(
        table_present=True, structure_note="2026 Jan",
        markdown_transcription="| |Jan|\n|2026|1.24%|",
        cells=[ReturnCell(year=2026, month=1, value=0.0124, source_quote="1.24%", page=1)],
        ytd=[YtdCell(year=2026, value=0.0124, source_quote="YTD 1.24%", page=1)],
    )


def _stats() -> ReportedStats:
    return ReportedStats(
        annualized_return=ProvNum(), annualized_volatility=ProvNum(), sharpe_ratio=ProvNum(),
        max_drawdown=ProvNum(), positive_months_pct=ProvNum(), best_month=ProvNum(),
        worst_month=ProvNum(),
    )


def _queue(llm: FakeLLM) -> None:
    llm.queue(_classify())
    llm.queue(_identity())
    llm.queue(_stats())
    llm.queue(_grid(), _grid(), _grid())


async def _seed_doc(seed, blobs: MemBlobStore, name: str) -> Document:
    ref = blobs.save(ATLAS_PDF)
    doc = Document(name=name, mime_type=_PDF, source="upload", status="downloaded",
                   blob_ref=ref, md5="abc123")
    seed.add(doc)
    await seed.flush()
    return doc


def _svc(session_factory, llm, blobs, settings) -> PipelineService:
    return PipelineService(session_factory, llm, blobs, settings, FakeClock())


async def test_reprocess_same_document_keeps_single_live_row(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
) -> None:
    """Running the pipeline TWICE on the same document must not yield two live rows."""
    doc = await _seed_doc(seed, mem_blobs, "atlas.pdf")
    _queue(fake_llm)  # run 1
    _queue(fake_llm)  # run 2 (reprocess)
    svc = _svc(session_factory, fake_llm, mem_blobs, settings)

    await svc.process_document(doc.id)
    # Reset status as reprocess() would, then run again.
    await seed.refresh(doc)
    doc.status = "downloaded"
    await seed.flush()
    await svc.process_document(doc.id)

    # Find the share class (only one fund/class created).
    rows = list(await seed.scalars(select(MonthlyReturn)))
    live = [r for r in rows if r.superseded_by is None]
    by_key: dict[tuple[uuid.UUID, int, int], int] = {}
    for r in live:
        k = (r.share_class_id, r.year, r.month)
        by_key[k] = by_key.get(k, 0) + 1
    assert all(n == 1 for n in by_key.values()), f"duplicate live rows: {by_key}"
    # And the live Jan row should carry the latest value.
    jan_live = [r for r in live if (r.year, r.month) == (2026, 1)]
    assert len(jan_live) == 1
    assert float(jan_live[0].return_decimal) == pytest.approx(0.0124)


async def test_partial_unique_index_never_sees_two_live(
    seed, session_factory, fake_llm: FakeLLM, mem_blobs, settings
) -> None:
    """The DB-level partial unique index must hold after a supersede (no IntegrityError)."""
    doc1 = await _seed_doc(seed, mem_blobs, "d1.pdf")
    _queue(fake_llm)
    svc = _svc(session_factory, fake_llm, mem_blobs, settings)
    await svc.process_document(doc1.id)

    doc2 = await _seed_doc(seed, mem_blobs, "d2.pdf")
    _queue(fake_llm)
    await svc.process_document(doc2.id)  # supersedes doc1's Jan row

    n_live = await seed.scalar(
        select(func.count()).select_from(MonthlyReturn).where(MonthlyReturn.superseded_by.is_(None))
    )
    assert n_live == 1  # exactly one live Jan row across both docs
