"""Benchmarks routes over ASGITransport; container overridden with fakes + test factory."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.orm import Benchmark, BenchmarkReturn
from app.api import create_app
from app.features.benchmarks.routes import router
from tests.fakes import FakeClock, FakeMarketData
from tests.features.conftest import make_client

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.benchmarks.routes"
NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def overrides(session_factory, md: FakeMarketData | None = None):
    return {"session_factory": session_factory, "market_data": md or FakeMarketData(),
            "clock": FakeClock(now=NOW)}


async def test_get_benchmarks_lists_latest(seed, session_factory):
    from datetime import date

    bench = Benchmark(series="SP500TR", source="snapshot", fetched_at=NOW - timedelta(hours=2))
    seed.add(bench)
    await seed.flush()
    seed.add(BenchmarkReturn(benchmark_id=bench.id, month=date(2024, 1, 1), return_decimal=0.0168))
    await seed.flush()
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.get("/api/benchmarks")
        assert r.status_code == 200
        items = r.json()["items"]
        item = next(i for i in items if i["series"] == "SP500TR")
        assert item["source"] == "snapshot" and item["n_months"] == 1
        assert item["window"] == ["2024-01", "2024-01"]


async def test_refresh_defers_task_returns_202(seed, session_factory, monkeypatch):
    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.benchmarks.tasks as bench_tasks

    monkeypatch.setattr(bench_tasks.refresh_benchmarks_task, "defer_async", fake_defer)
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.post("/api/benchmarks/refresh")
        assert r.status_code == 202
        assert r.json() == {"status": "refreshing"}
        assert deferred == [{}]


async def test_openapi_exposes_benchmark_schemas():
    schema = create_app().openapi()
    for path in ("/api/benchmarks", "/api/benchmarks/refresh"):
        assert path in schema["paths"]
    assert "BenchmarkStatusList" in schema["components"]["schemas"]
