"""Mandates routes over ASGITransport; container overridden with the test factory."""
from __future__ import annotations

import uuid

import pytest

from app.api import create_app
from app.features.mandates.routes import router
from tests.features.conftest import make_client
from tests.features.metrics.conftest import make_service as make_metrics
from tests.features.metrics.conftest import months_from, seed_benchmark
from tests.features.universe.seeding import (
    seed_dataset,
    seed_universe_fund,
    seed_universe_returns,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.mandates.routes"


def _ramp(months, base, step):
    return {m: base + step * ((i % 5) - 2) for i, m in enumerate(months)}


async def _ready_dataset(session_factory, seed):
    months = months_from("2020-01", 40)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    gate = await seed_universe_fund(
        seed, ds.id, name="Gate Credit", strategy="Credit", source_row=1,
        liquidity_terms={"redemption_frequency": "quarterly", "notice_days": 90, "gate_pct": 25,
                         "lockup_months": 12}, fee_terms={"aum_musd": 1200})
    liquid = await seed_universe_fund(
        seed, ds.id, name="Liquid Macro", strategy="Global Macro", source_row=2,
        liquidity_terms={"redemption_frequency": "monthly", "notice_days": 30},
        fee_terms={"aum_musd": 1000})
    await seed_universe_returns(seed, gate.id, _ramp(months, 0.012, 0.01), source_row=1)
    await seed_universe_returns(seed, liquid.id, _ramp(months, 0.015, 0.01), source_row=2)
    await make_metrics(session_factory).compute(ds.id)
    return ds


async def test_create_screens_and_get(seed, session_factory):
    ds = await _ready_dataset(session_factory, seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        created = await client.post("/api/mandates", json={
            "dataset_id": str(ds.id), "params": {"max_liquidity_bucket": "liquid_quarter"}})
        assert created.status_code == 201
        body = created.json()
        assert body["n_funds"] == 2
        mandate_id = body["mandate_id"]

        detail = await client.get(f"/api/mandates/{mandate_id}")
        assert detail.status_code == 200
        by_name = {r["name"]: r for r in detail.json()["results"]}
        assert by_name["Gate Credit"]["passed"] is False
        assert by_name["Liquid Macro"]["passed"] is True


async def test_get_echoes_submitted_params(seed, session_factory):
    """Regression: POST the full param body → GET returns the same params under `mandate`
    (not null), and the shortlist responds to a strategy exclusion over HTTP."""
    ds = await _ready_dataset(session_factory, seed)
    params = {
        "max_liquidity_bucket": "semi_liquid", "target_vol_min": 0.0, "target_vol_max": 0.5,
        "max_drawdown": -0.3, "strategies_include": [], "strategies_exclude": ["Global Macro"],
        "min_track_months": 12,
    }
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        created = await client.post("/api/mandates", json={
            "dataset_id": str(ds.id), "params": params})
        assert created.status_code == 201
        mandate_id = created.json()["mandate_id"]

        detail = await client.get(f"/api/mandates/{mandate_id}")
        assert detail.status_code == 200
        body = detail.json()
        # the params survive the round-trip exactly under the `mandate` key (not dropped to null)
        assert body["mandate"] == params
        # and the exclusion actually screened out the Global Macro fund
        by_name = {r["name"]: r for r in body["results"]}
        assert by_name["Liquid Macro"]["passed"] is False
        assert any(f["rule"] == "strategy_exclude"
                   for f in by_name["Liquid Macro"]["failed_filters"])


async def test_list_mandates(seed, session_factory):
    ds = await _ready_dataset(session_factory, seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        await client.post("/api/mandates", json={"dataset_id": str(ds.id), "params": {}})
        listing = await client.get("/api/mandates", params={"dataset_id": str(ds.id)})
        assert listing.status_code == 200
        assert len(listing.json()["items"]) == 1


async def test_create_422_on_invalid_liquidity_bucket(seed, session_factory):
    """Regression (R2-F3): a bad max_liquidity_bucket must be a 422 at the boundary, not an
    uncaught ValueError from `_BUCKET_ORDER.index()` → raw 500 that aborts the create+screen."""
    ds = await _ready_dataset(session_factory, seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        r = await client.post("/api/mandates", json={
            "dataset_id": str(ds.id), "params": {"max_liquidity_bucket": "monthly"}})
        assert r.status_code == 422


async def test_create_409_on_non_ready(seed, session_factory):
    ds = await seed_dataset(seed, status="validated")
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        r = await client.post("/api/mandates", json={"dataset_id": str(ds.id), "params": {}})
        assert r.status_code == 409 and r.json()["code"] == "invalid_state"


async def test_get_404(seed, session_factory):
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        r = await client.get(f"/api/mandates/{uuid.uuid4()}")
        assert r.status_code == 404


async def test_no_put_endpoint_immutability(seed, session_factory):
    # mandates are immutable: there is no PUT/PATCH on /api/mandates/{id}
    ds = await _ready_dataset(session_factory, seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        created = await client.post("/api/mandates", json={"dataset_id": str(ds.id), "params": {}})
        mandate_id = created.json()["mandate_id"]
        put = await client.put(f"/api/mandates/{mandate_id}", json={"params": {}})
        assert put.status_code == 405  # method not allowed → no edit-in-place


async def test_openapi_exposes_mandate_schemas():
    schema = create_app().openapi()
    for path in ("/api/mandates", "/api/mandates/{mandate_id}"):
        assert path in schema["paths"]
    # no PUT/PATCH on the item path (immutability)
    item = schema["paths"]["/api/mandates/{mandate_id}"]
    assert "put" not in item and "patch" not in item
    for model in ("MandateSummary", "MandateDetail", "MandateList", "CreateMandateBody"):
        assert model in schema["components"]["schemas"]
