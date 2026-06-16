"""Metrics routes over ASGITransport; container overridden with fakes + test factory."""
from __future__ import annotations

import uuid

import pytest

from app.api import create_app
from app.features.metrics.routes import router
from tests.fakes import FakeClock, FakeMarketData
from tests.features.conftest import make_client
from tests.features.metrics.conftest import NOW, make_service, months_from, seed_benchmark
from tests.features.universe.seeding import (
    seed_dataset,
    seed_universe_fund,
    seed_universe_returns,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.metrics.routes"


def overrides(session_factory):
    return {"session_factory": session_factory, "market_data": FakeMarketData(),
            "clock": FakeClock(now=NOW)}


def _ramp(months, base, step):
    return {m: base + step * ((i % 5) - 2) for i, m in enumerate(months)}


async def _seed_computed(session_factory, seed):
    months = months_from("2022-01", 24)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    await seed_benchmark(seed, "DGS3MO", {m: 0.003 for m in months})
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Alpha")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.01))
    await make_service(session_factory).compute(ds.id)
    return ds, f


async def test_get_metrics_table(seed, session_factory):
    ds, _f = await _seed_computed(session_factory, seed)
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.get(f"/api/universe/{ds.id}/metrics")
        assert r.status_code == 200
        body = r.json()
        assert body["rf_source"] == "DGS3MO"
        assert body["benchmark"]["series"] == "SP500TR"
        assert body["rows"][0]["name"] == "Alpha"
        assert body["rows"][0]["flags"]["short_track"] is True


async def test_get_metrics_404_when_no_run(seed, session_factory):
    ds = await seed_dataset(seed, status="validated")
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.get(f"/api/universe/{ds.id}/metrics")
        assert r.status_code == 404 and r.json()["code"] == "not_found"


async def test_get_fund_series(seed, session_factory):
    ds, f = await _seed_computed(session_factory, seed)
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.get(f"/api/universe/{ds.id}/funds/{f.id}/series")
        assert r.status_code == 200
        body = r.json()
        assert len(body["months"]) == 24
        assert len(body["wealth"]) == 24
        assert len(body["benchmark_wealth"]) == 24


async def test_fund_series_404(seed, session_factory):
    ds = await seed_dataset(seed, status="validated")
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.get(f"/api/universe/{ds.id}/funds/{uuid.uuid4()}/series")
        assert r.status_code == 404


async def test_recompute_defers_when_ready(seed, session_factory, monkeypatch):
    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.metrics.tasks as metrics_tasks

    monkeypatch.setattr(metrics_tasks.compute_metrics_task, "defer_async", fake_defer)
    ds = await seed_dataset(seed, status="ready")
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.post(f"/api/universe/{ds.id}/recompute")
        assert r.status_code == 202
        assert r.json() == {"dataset_id": str(ds.id), "status": "recomputing"}
        assert deferred == [{"dataset_id": str(ds.id)}]


async def test_recompute_409_when_not_ready(seed, session_factory):
    ds = await seed_dataset(seed, status="needs_review")
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.post(f"/api/universe/{ds.id}/recompute")
        assert r.status_code == 409 and r.json()["code"] == "invalid_state"


async def test_recompute_404_when_missing(seed, session_factory):
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.post(f"/api/universe/{uuid.uuid4()}/recompute")
        assert r.status_code == 404


async def test_openapi_exposes_metrics_schemas():
    schema = create_app().openapi()
    for path in ("/api/universe/{dataset_id}/metrics",
                 "/api/universe/{dataset_id}/funds/{fund_id}/series",
                 "/api/universe/{dataset_id}/recompute"):
        assert path in schema["paths"]
    for model in ("MetricsTable", "FundSeries"):
        assert model in schema["components"]["schemas"]
