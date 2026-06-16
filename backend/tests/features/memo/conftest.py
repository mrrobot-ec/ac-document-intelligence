"""Memo-test scaffolding: seed a ready dataset → mandate → screenings, then expose the real
metric_facts so tests can build MemoSection claims that quote the actual seeded numbers (the
only way to exercise the ``verified`` path honestly).

Builds on the metrics + mandates seeding (a real compute run + a real screening), so the ledger
the MemoService assembles is end-to-end real, not hand-stubbed.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import MetricFact
from app.features.mandates.read_models import CreateMandateBody, MandateParamsIn
from app.features.mandates.service import MandatesService
from app.features.memo.service import MemoService
from tests.fakes import FakeLLM
from tests.features.metrics.conftest import make_service as make_metrics
from tests.features.metrics.conftest import months_from, seed_benchmark
from tests.features.universe.seeding import (
    seed_dataset,
    seed_universe_fund,
    seed_universe_returns,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _ramp(months: list[str], base: float, step: float) -> dict[str, float]:
    return {m: base + step * ((i % 5) - 2) for i, m in enumerate(months)}


@dataclass
class MemoFixture:
    mandate_id: uuid.UUID
    dataset_id: uuid.UUID
    funds: dict[str, uuid.UUID]              # name -> fund id
    facts: dict[uuid.UUID, dict[str, MetricFact]]  # fund id -> metric -> fact row
    run_id: uuid.UUID

    def fact(self, fund_name: str, metric: str) -> MetricFact:
        return self.facts[self.funds[fund_name]][metric]


async def build_memo_fixture(
    session_factory: async_sessionmaker[AsyncSession], seed: AsyncSession,
    *, params: MandateParamsIn | None = None,
) -> MemoFixture:
    months = months_from("2020-01", 40)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    await seed_benchmark(seed, "DGS3MO", {m: 0.002 for m in months})
    ds = await seed_dataset(seed, status="validated")
    specs = [
        ("Alpha Macro", "Global Macro", 0.018, {"redemption_frequency": "monthly", "notice_days": 30},
         {"aum_musd": 1000, "mgmt_fee": 0.015}, "PM ex-bank, launched 2018, ops review clean."),
        ("Beta Credit", "Credit", 0.012, {"redemption_frequency": "monthly", "notice_days": 30},
         {"aum_musd": 1200, "mgmt_fee": 0.0175}, "Capacity-constrained, soft-closed 2023."),
    ]
    fund_ids: dict[str, uuid.UUID] = {}
    for i, (name, strat, base, liq, fee, notes) in enumerate(specs, start=1):
        f = await seed_universe_fund(seed, ds.id, name=name, strategy=strat, source_row=i,
                                     liquidity_terms=liq, fee_terms=fee, qualitative_notes=notes)
        fund_ids[name] = f.id
        await seed_universe_returns(seed, f.id, _ramp(months, base, 0.01), source_row=i)
    await make_metrics(session_factory).compute(ds.id)
    await seed.refresh(ds)

    mandate = await MandatesService(session_factory=session_factory).create(
        CreateMandateBody(dataset_id=ds.id, params=params or MandateParamsIn()))

    facts = (await seed.execute(
        select(MetricFact).where(MetricFact.run_id == ds.current_metrics_run_id)
    )).scalars().all()
    by_fund: dict[uuid.UUID, dict[str, MetricFact]] = {}
    for fact in facts:
        by_fund.setdefault(fact.universe_fund_id, {})[fact.metric] = fact

    assert ds.current_metrics_run_id is not None
    return MemoFixture(
        mandate_id=mandate.mandate_id, dataset_id=ds.id, funds=fund_ids, facts=by_fund,
        run_id=ds.current_metrics_run_id,
    )


def make_memo_service(
    session_factory: async_sessionmaker[AsyncSession], llm: FakeLLM, *, model: str = "gpt-5.4"
) -> MemoService:
    return MemoService(session_factory=session_factory, llm=llm, settings_model=model)
