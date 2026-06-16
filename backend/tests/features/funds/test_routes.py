"""Funds HTTP routes over ASGITransport, DI overridden to the test session factory."""
from __future__ import annotations

import uuid

import pytest

from app.api import create_app
from app.features.funds.routes import router
from tests.features.conftest import make_client
from tests.features.funds.seeding import (
    seed_document,
    seed_fund,
    seed_return,
    seed_share_class,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.funds.routes"


async def test_returns_and_funds_list_routes(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed, name="Atlas Macro Fund", strategy="Global Macro")
    sc = await seed_share_class(seed, fund.id)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.0123)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        r = await client.get("/api/returns")
        assert r.status_code == 200
        body = r.json()
        assert body["year"] == 2025
        assert body["rows"][0]["cells"]["2025-01"]["value"] == 0.0123

        r2 = await client.get("/api/funds", params={"q": "atlas"})
        assert r2.status_code == 200
        assert r2.json()["items"][0]["name"] == "Atlas Macro Fund"


async def test_profile_and_series_routes(seed, session_factory):
    doc = await seed_document(seed)
    fund = await seed_fund(seed)
    sc = await seed_share_class(seed, fund.id)
    await seed_return(seed, sc.id, doc.id, 2025, 1, 0.01)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        ok = await client.get(f"/api/funds/{fund.id}")
        assert ok.status_code == 200
        assert ok.json()["identity"]["id"] == str(fund.id)

        series = await client.get(f"/api/funds/{fund.id}/returns")
        assert series.status_code == 200
        assert series.json()["share_class_id"] == str(sc.id)

        missing = await client.get(f"/api/funds/{uuid.uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["code"] == "not_found"

        missing_series = await client.get(f"/api/funds/{uuid.uuid4()}/returns")
        assert missing_series.status_code == 404


async def test_query_param_validation(seed, session_factory):
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        too_big = await client.get("/api/returns", params={"limit": 999})
        assert too_big.status_code == 422
        bad_offset = await client.get("/api/funds", params={"offset": -1})
        assert bad_offset.status_code == 422


async def test_openapi_exposes_typed_funds_schemas():
    """create_app() mounts the funds routes with typed component schemas (typed TS client)."""
    schema = create_app().openapi()
    for path in ("/api/returns", "/api/funds", "/api/funds/{fund_id}",
                 "/api/funds/{fund_id}/returns"):
        assert path in schema["paths"], f"missing OpenAPI path {path}"
    components = schema["components"]["schemas"]
    for model in ("ReturnsResponse", "FundListResponse", "FundProfile", "FundReturnsSeries"):
        assert model in components, f"missing typed schema {model}"
