"""MandatesService: screening + scoring against real Postgres (rolled-back tx).

Seeds a dataset of funds (with liquidity/fee terms), computes real metric facts via
MetricsService, then drives screening — including the showpiece gate-fund case."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.adapters.orm import Mandate, Screening
from app.core.errors import AppError, NotFoundError
from app.features.mandates.read_models import CreateMandateBody, MandateParamsIn
from app.features.mandates.service import MandatesService
from tests.features.metrics.conftest import make_service as make_metrics
from tests.features.metrics.conftest import months_from, seed_benchmark
from tests.features.universe.seeding import (
    seed_dataset,
    seed_universe_fund,
    seed_universe_returns,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _ramp(months, base, step):
    return {m: base + step * ((i % 5) - 2) for i, m in enumerate(months)}


async def _ready_dataset(session_factory, seed, *, funds: list[dict]):
    """Seed a dataset + funds (each dict carries terms + return params), compute metrics → ready."""
    months = months_from("2020-01", 40)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    await seed_benchmark(seed, "DGS3MO", {m: 0.002 for m in months})
    ds = await seed_dataset(seed, status="validated")
    fund_ids: dict[str, uuid.UUID] = {}
    for i, spec in enumerate(funds, start=1):
        f = await seed_universe_fund(
            seed, ds.id, name=spec["name"], strategy=spec.get("strategy", "Credit"),
            source_row=i, liquidity_terms=spec.get("liquidity", {}),
            fee_terms=spec.get("fee", {}),
        )
        fund_ids[spec["name"]] = f.id
        await seed_universe_returns(seed, f.id, spec.get("returns", _ramp(months, 0.012, 0.01)),
                                    source_row=i)
    await make_metrics(session_factory).compute(ds.id)
    await seed.refresh(ds)
    return ds, fund_ids


# ── the showpiece ───────────────────────────────────────────────────────────────
async def test_gate_fund_fails_quarterly_mandate(session_factory, seed):
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "Liquid Macro", "strategy": "Global Macro",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30, "gate_pct": 0,
                       "lockup_months": 0}, "fee": {"aum_musd": 1000}},
        {"name": "Gate Credit", "strategy": "Credit",
         "liquidity": {"redemption_frequency": "quarterly", "notice_days": 90, "gate_pct": 25,
                       "lockup_months": 12}, "fee": {"aum_musd": 1200}},
        {"name": "Steady Event", "strategy": "Event Driven",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30, "gate_pct": 0,
                       "lockup_months": 0}, "fee": {"aum_musd": 900}},
    ])
    svc = MandatesService(session_factory=session_factory)
    summary = await svc.create(CreateMandateBody(
        dataset_id=ds.id, params=MandateParamsIn(max_liquidity_bucket="liquid_quarter")))
    assert summary.n_funds == 3
    detail = await svc.get(summary.mandate_id)
    by_name = {r.name: r for r in detail.results}
    assert by_name["Gate Credit"].passed is False
    assert any(f.rule == "liquidity" for f in by_name["Gate Credit"].failed_filters)
    assert by_name["Gate Credit"].effective_liquidity.bucket == "illiquid"
    # the two monthly funds pass and get ranks
    assert by_name["Liquid Macro"].passed is True and by_name["Liquid Macro"].rank is not None
    assert by_name["Steady Event"].passed is True


async def test_params_round_trip_all_fields(session_factory, seed):
    """Regression: the full MandateParamsIn (all 7 fields) must survive create→GET intact —
    not be dropped to null. Guards the JSONB persistence + read-back round-trip."""
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "A", "strategy": "Global Macro",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
        {"name": "B", "strategy": "Credit",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
    ])
    svc = MandatesService(session_factory=session_factory)
    params = MandateParamsIn(
        max_liquidity_bucket="semi_liquid", target_vol_min=0.01, target_vol_max=0.40,
        max_drawdown=-0.25, strategies_include=["Global Macro", "Credit"],
        strategies_exclude=["Event Driven"], min_track_months=24,
    )
    summary = await svc.create(CreateMandateBody(dataset_id=ds.id, params=params))
    detail = await svc.get(summary.mandate_id)
    # the echoed mandate equals what was submitted, field-for-field (no silent drop to null)
    assert detail.mandate.model_dump() == params.model_dump()
    # and it is genuinely persisted as JSONB on the row, not just echoed in memory
    row = await seed.get(Mandate, summary.mandate_id)
    assert row is not None and row.params == params.model_dump()


async def test_screening_responds_to_vol_max(session_factory, seed):
    """Tightening target_vol_max drops higher-vol funds (n_passed falls, the dropped fund
    carries a vol_max failed-filter) — proving the cap is applied, not inert."""
    months = months_from("2020-01", 40)
    # "Calm" has tiny dispersion (low vol); "Wild" swings hard (high vol).
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "Calm", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "returns": {m: 0.010 for m in months}},
        {"name": "Wild", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "returns": {m: 0.05 if i % 2 else -0.03 for i, m in enumerate(months)}},
    ])
    svc = MandatesService(session_factory=session_factory)
    loose = await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    assert loose.n_passed == 2  # both clear with no vol cap
    # a cap between the two funds' vols keeps Calm, drops Wild
    tight = await svc.create(CreateMandateBody(
        dataset_id=ds.id, params=MandateParamsIn(target_vol_max=0.05)))
    assert tight.n_passed < loose.n_passed
    detail = await svc.get(tight.mandate_id)
    by_name = {r.name: r for r in detail.results}
    assert by_name["Calm"].passed is True
    assert by_name["Wild"].passed is False
    assert any(f.rule == "vol_max" for f in by_name["Wild"].failed_filters)


async def test_screening_responds_to_min_track_months(session_factory, seed):
    """Raising min_track_months above a fund's track length drops it (min_track failed-filter)."""
    short_months = months_from("2024-01", 24)
    long_months = months_from("2020-01", 40)
    await seed_benchmark(seed, "SP500TR", _ramp(long_months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    short = await seed_universe_fund(seed, ds.id, name="Short", source_row=1,
                                     liquidity_terms={"redemption_frequency": "monthly",
                                                      "notice_days": 30}, fee_terms={"aum_musd": 1000})
    longf = await seed_universe_fund(seed, ds.id, name="Long", source_row=2,
                                     liquidity_terms={"redemption_frequency": "monthly",
                                                      "notice_days": 30}, fee_terms={"aum_musd": 1000})
    await seed_universe_returns(seed, short.id, _ramp(short_months, 0.012, 0.01), source_row=1)
    await seed_universe_returns(seed, longf.id, _ramp(long_months, 0.012, 0.01), source_row=2)
    await make_metrics(session_factory).compute(ds.id)
    await seed.refresh(ds)

    svc = MandatesService(session_factory=session_factory)
    # 30m minimum: the 24m Short fails, the 40m Long passes
    summary = await svc.create(CreateMandateBody(
        dataset_id=ds.id, params=MandateParamsIn(min_track_months=30)))
    assert summary.n_passed == 1
    detail = await svc.get(summary.mandate_id)
    by_name = {r.name: r for r in detail.results}
    assert by_name["Short"].passed is False
    assert any(f.rule == "min_track" for f in by_name["Short"].failed_filters)
    assert by_name["Long"].passed is True


async def test_screening_responds_to_strategy_exclude(session_factory, seed):
    """Excluding a strategy removes those funds (incl. an otherwise top pick) — n_passed falls."""
    months = months_from("2020-01", 40)
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        # the macro fund has the best returns → would rank #1 absent the exclusion
        {"name": "Macro Top", "strategy": "Global Macro",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "returns": _ramp(months, 0.030, 0.01)},
        {"name": "Credit One", "strategy": "Credit",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "returns": _ramp(months, 0.012, 0.01)},
        {"name": "Credit Two", "strategy": "Credit",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "returns": _ramp(months, 0.013, 0.01)},
    ])
    svc = MandatesService(session_factory=session_factory)
    base = await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    assert base.n_passed == 3
    base_detail = await svc.get(base.mandate_id)
    assert base_detail.results[0].name == "Macro Top"  # the macro fund is the #1 pick

    excl = await svc.create(CreateMandateBody(
        dataset_id=ds.id, params=MandateParamsIn(strategies_exclude=["Global Macro"])))
    assert excl.n_passed == base.n_passed - 1  # the macro fund is gone
    detail = await svc.get(excl.mandate_id)
    by_name = {r.name: r for r in detail.results}
    assert by_name["Macro Top"].passed is False
    assert any(f.rule == "strategy_exclude" for f in by_name["Macro Top"].failed_filters)
    # the #1 pick is no longer macro
    assert all(r.strategy != "Global Macro" for r in detail.results if r.passed)


async def test_include_exclude_filters(session_factory, seed):
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "Macro One", "strategy": "Global Macro",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
        {"name": "Credit One", "strategy": "Credit",
         "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
    ])
    svc = MandatesService(session_factory=session_factory)
    inc = await svc.create(CreateMandateBody(
        dataset_id=ds.id, params=MandateParamsIn(strategies_include=["Global Macro"])))
    detail = await svc.get(inc.mandate_id)
    by_name = {r.name: r for r in detail.results}
    assert by_name["Macro One"].passed is True
    assert by_name["Credit One"].passed is False
    assert any(f.rule == "strategy_include" for f in by_name["Credit One"].failed_filters)


async def test_ranking_is_deterministic_by_score(session_factory, seed):
    months = months_from("2020-01", 40)
    # three funds with clearly-ordered returns → deterministic CAGR ranking
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "Best", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "fee": {"aum_musd": 1000}, "returns": _ramp(months, 0.020, 0.01)},
        {"name": "Mid", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "fee": {"aum_musd": 1000}, "returns": _ramp(months, 0.012, 0.01)},
        {"name": "Worst", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30},
         "fee": {"aum_musd": 1000}, "returns": _ramp(months, 0.004, 0.01)},
    ])
    svc = MandatesService(session_factory=session_factory)
    summary = await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    detail = await svc.get(summary.mandate_id)
    ranked = [r.name for r in detail.results if r.passed]
    assert ranked == ["Best", "Mid", "Worst"]   # ordered rank-then-name; rank by score desc


async def test_passing_fund_carries_red_flags(session_factory, seed):
    # a short-track fund (24m < 36m) passes a no-min-track mandate but earns a short_track flag,
    # which must surface in the persisted/read result (exercises the red-flag serialization).
    short_months = months_from("2024-01", 24)
    long_months = months_from("2020-01", 40)
    await seed_benchmark(seed, "SP500TR", _ramp(long_months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    a = await seed_universe_fund(seed, ds.id, name="Short", source_row=1,
                                 liquidity_terms={"redemption_frequency": "monthly",
                                                  "notice_days": 30}, fee_terms={"aum_musd": 1000})
    b = await seed_universe_fund(seed, ds.id, name="LongA", source_row=2,
                                 liquidity_terms={"redemption_frequency": "monthly",
                                                  "notice_days": 30}, fee_terms={"aum_musd": 1000})
    c = await seed_universe_fund(seed, ds.id, name="LongB", source_row=3,
                                 liquidity_terms={"redemption_frequency": "monthly",
                                                  "notice_days": 30}, fee_terms={"aum_musd": 1000})
    await seed_universe_returns(seed, a.id, _ramp(short_months, 0.012, 0.01), source_row=1)
    await seed_universe_returns(seed, b.id, _ramp(long_months, 0.012, 0.01), source_row=2)
    await seed_universe_returns(seed, c.id, _ramp(long_months, 0.013, 0.01), source_row=3)
    await make_metrics(session_factory).compute(ds.id)
    await seed.refresh(ds)

    svc = MandatesService(session_factory=session_factory)
    summary = await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    detail = await svc.get(summary.mandate_id)
    short = next(r for r in detail.results if r.name == "Short")
    assert short.passed is True
    assert any(f.kind == "short_track" for f in short.red_flags)


async def test_non_ready_dataset_409(session_factory, seed):
    ds = await seed_dataset(seed, status="validated")  # no metrics run → not ready
    svc = MandatesService(session_factory=session_factory)
    with pytest.raises(AppError) as ei:
        await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    assert ei.value.status_code == 409


async def test_missing_dataset_404(session_factory):
    svc = MandatesService(session_factory=session_factory)
    with pytest.raises(NotFoundError):
        await svc.create(CreateMandateBody(dataset_id=uuid.uuid4(), params=MandateParamsIn()))


async def test_mandate_immutable_and_persisted(session_factory, seed):
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "A", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
        {"name": "B", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
        {"name": "C", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
    ])
    svc = MandatesService(session_factory=session_factory)
    s1 = await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    s2 = await svc.create(CreateMandateBody(  # a second mandate is a NEW row (no edit in place)
        dataset_id=ds.id, params=MandateParamsIn(min_track_months=99)))
    assert s1.mandate_id != s2.mandate_id
    n_mandates = (await seed.execute(select(func.count(Mandate.id))
                                     .where(Mandate.dataset_id == ds.id))).scalar_one()
    assert n_mandates == 2
    # screenings persisted for both
    n_screen = (await seed.execute(select(func.count(Screening.id))
                                   .where(Screening.mandate_id == s1.mandate_id))).scalar_one()
    assert n_screen == 3


async def test_get_404(session_factory):
    svc = MandatesService(session_factory=session_factory)
    with pytest.raises(NotFoundError):
        await svc.get(uuid.uuid4())


async def test_list_for_dataset(session_factory, seed):
    ds, ids = await _ready_dataset(session_factory, seed, funds=[
        {"name": "A", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
        {"name": "B", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
        {"name": "C", "liquidity": {"redemption_frequency": "monthly", "notice_days": 30}},
    ])
    svc = MandatesService(session_factory=session_factory)
    await svc.create(CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))
    listing = await svc.list_for_dataset(ds.id)
    assert len(listing.items) == 1
    assert listing.items[0].dataset_id == ds.id
    assert listing.items[0].n_passed == 3


async def test_list_empty_for_unknown_dataset(session_factory):
    svc = MandatesService(session_factory=session_factory)
    out = await svc.list_for_dataset(uuid.uuid4())
    assert out.items == []
