"""Reusable async seed builders for funds-feature tests (real Postgres, rolled back)."""
from __future__ import annotations

from datetime import date

from app.adapters.orm import (
    Document,
    Fund,
    FundAlias,
    FundFact,
    FundShareClass,
    MonthlyReturn,
)


async def seed_document(seed, *, name="Atlas Factsheet.pdf", doc_type="factsheet", status="ready"):
    doc = Document(
        name=name, mime_type="application/pdf", source="upload", status=status, doc_type=doc_type
    )
    seed.add(doc)
    await seed.flush()
    return doc


async def seed_fund(
    seed, *, name="Atlas Macro Fund", manager="Atlas Capital",
    strategy="Global Macro", inception=date(2019, 3, 1),
):
    fund = Fund(canonical_name=name, manager=manager, strategy=strategy, inception_date=inception)
    seed.add(fund)
    await seed.flush()
    return fund


async def seed_share_class(seed, fund_id, *, share_class="I", currency="USD"):
    sc = FundShareClass(fund_id=fund_id, share_class=share_class, currency=currency)
    seed.add(sc)
    await seed.flush()
    return sc


async def seed_return(
    seed, share_class_id, doc_id, year, month, value, *,
    is_estimate=False, status="verified", source_page=3,
    source_quote="January +1.20%", confidence="high", logprob=0.98, vote_agreement=None,
):
    mr = MonthlyReturn(
        share_class_id=share_class_id, year=year, month=month, return_decimal=value,
        is_estimate=is_estimate, status=status, source_document_id=doc_id,
        source_page=source_page, source_quote=source_quote, confidence=confidence,
        logprob_confidence=logprob, vote_agreement=vote_agreement,
    )
    seed.add(mr)
    await seed.flush()
    return mr


async def seed_fact(
    seed, fund_id, doc_id, key, *, value_text=None, value_numeric=None,
    as_of=date(2026, 3, 31), status="verified",
):
    fact = FundFact(
        fund_id=fund_id, key=key, value_text=value_text, value_numeric=value_numeric,
        as_of_date=as_of, source_document_id=doc_id, status=status, source_page=1,
        source_quote=f"{key} source", confidence="high", logprob_confidence=0.95,
    )
    seed.add(fact)
    await seed.flush()
    return fact


async def seed_alias(seed, fund_id, alias, *, decided_by="exact", doc_id=None):
    obj = FundAlias(fund_id=fund_id, alias=alias, decided_by=decided_by, source_document_id=doc_id)
    seed.add(obj)
    await seed.flush()
    return obj
