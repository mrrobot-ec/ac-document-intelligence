"""BenchmarksService against real Postgres (rolled-back tx) + FakeMarketData + FakeClock."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.adapters.orm import Benchmark, BenchmarkReturn
from app.features.benchmarks.service import BenchmarksService, _yield_to_monthly
from tests.fakes import FakeClock, FakeMarketData

pytestmark = pytest.mark.asyncio(loop_scope="session")

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def make_service(session_factory, md: FakeMarketData, *, clock: FakeClock | None = None,
                 stale_hours: int = 24) -> BenchmarksService:
    return BenchmarksService(session_factory=session_factory, market_data=md,
                             clock=clock or FakeClock(now=NOW), stale_hours=stale_hours)


async def test_yahoo_live_success_persists_with_source(session_factory):
    md = FakeMarketData(yahoo={"^SP500TR": {"2024-01": 0.0168, "2024-02": 0.0534}})
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])
    assert set(out) == {"SP500TR"}
    s = out["SP500TR"]
    assert s.source == "yahoo"
    assert s.returns == {"2024-01": 0.0168, "2024-02": 0.0534}
    assert ("yahoo", "^SP500TR") in md.calls


async def test_dgs3mo_yield_conversion_exact(session_factory):
    md = FakeMarketData(fred={"DGS3MO": {"2024-01": 5.25, "2024-02": 5.30}})
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["DGS3MO"])
    s = out["DGS3MO"]
    assert s.source == "fred"
    assert s.returns["2024-01"] == pytest.approx(_yield_to_monthly(5.25))
    assert s.returns["2024-01"] == pytest.approx((1 + 5.25 / 100) ** (1 / 12) - 1)


async def test_fred_levels_to_returns(session_factory):
    # SP500 is a price LEVEL series; the service converts L_t/L_{t-1}-1 (first month dropped).
    md = FakeMarketData(fred={"SP500": {"2024-01": 100.0, "2024-02": 102.0, "2024-03": 101.0}})
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500"])
    s = out["SP500"]
    assert "2024-01" not in s.returns          # first level dropped
    assert s.returns["2024-02"] == pytest.approx(0.02)
    assert s.returns["2024-03"] == pytest.approx(101.0 / 102.0 - 1)


async def test_fred_levels_skips_zero_denominator(session_factory):
    # a 0 index level would divide-by-zero; the return for the following month is skipped.
    md = FakeMarketData(fred={"SP500": {"2024-01": 0.0, "2024-02": 100.0, "2024-03": 101.0}})
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500"])
    s = out["SP500"]
    assert "2024-02" not in s.returns           # prev level was 0 → skipped
    assert s.returns["2024-03"] == pytest.approx(0.01)


async def test_failure_falls_back_to_snapshot(session_factory):
    md = FakeMarketData(fail=True)             # forces the fallback path
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])  # SP500TR is in the committed snapshot
    s = out["SP500TR"]
    assert s.source == "snapshot"
    assert len(s.returns) >= 12                # the snapshot window


async def test_series_absent_from_live_and_snapshot_is_omitted(session_factory):
    md = FakeMarketData(fail=True)             # AGG is NOT in the snapshot → omitted entirely
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["AGG"])
    assert out == {}


async def test_missing_snapshot_file_degrades_to_omitted_not_crash(
    session_factory, monkeypatch, tmp_path
):
    """Contract: a benchmark fetch must NEVER crash the compute chain. If the live fetch fails AND
    the snapshot file is missing entirely, the series is omitted (None), not a FileNotFoundError."""
    import app.features.benchmarks.service as mod

    monkeypatch.setattr(mod, "_SNAPSHOT", tmp_path / "no_such_snapshot.json")
    md = FakeMarketData(fail=True)
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])  # would normally hit the snapshot, but it's gone
    assert out == {}                            # omitted cleanly, no crash


async def test_malformed_snapshot_file_degrades_to_omitted(
    session_factory, monkeypatch, tmp_path
):
    """A malformed/unparseable snapshot JSON also degrades to omitted rather than crashing."""
    import app.features.benchmarks.service as mod

    bad = tmp_path / "bad_snapshot.json"
    bad.write_text("{ this is not valid json")
    monkeypatch.setattr(mod, "_SNAPSHOT", bad)
    md = FakeMarketData(fail=True)
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])
    assert out == {}


async def test_snapshot_with_non_numeric_values_degrades_to_omitted(
    session_factory, monkeypatch, tmp_path
):
    """A snapshot whose return values aren't coercible to float degrades to omitted, not crash."""
    import app.features.benchmarks.service as mod

    bad = tmp_path / "badval_snapshot.json"
    bad.write_text('{"series": {"SP500TR": {"2020-01": "not-a-number"}}}')
    monkeypatch.setattr(mod, "_SNAPSHOT", bad)
    md = FakeMarketData(fail=True)
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])
    assert out == {}


async def test_snapshot_valid_json_but_not_an_object_degrades_to_omitted(
    session_factory, monkeypatch, tmp_path
):
    """Valid JSON that parses to a non-object (e.g. a list) degrades to omitted, not crash."""
    import app.features.benchmarks.service as mod

    bad = tmp_path / "list_snapshot.json"
    bad.write_text("[1, 2, 3]")
    monkeypatch.setattr(mod, "_SNAPSHOT", bad)
    md = FakeMarketData(fail=True)
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])
    assert out == {}


async def test_fresh_row_short_circuits(session_factory, seed):
    # Pre-seed a fresh Benchmark row; ensure_fresh must load it WITHOUT calling the market data.
    bench = Benchmark(series="SP500TR", source="yahoo", fetched_at=NOW - timedelta(hours=1))
    seed.add(bench)
    await seed.flush()
    seed.add(BenchmarkReturn(benchmark_id=bench.id, month=date(2024, 1, 1), return_decimal=0.0168))
    await seed.flush()
    md = FakeMarketData(yahoo={"^SP500TR": {"2099-01": 9.9}})  # would differ if fetched
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])
    assert md.calls == []                       # short-circuit: no live fetch
    assert out["SP500TR"].benchmark_id == bench.id
    assert out["SP500TR"].returns == {"2024-01": 0.0168}


async def test_stale_row_triggers_refetch(session_factory, seed):
    # A row older than the stale window must be re-fetched (a NEW row persisted, append-only).
    old = Benchmark(series="SP500TR", source="yahoo", fetched_at=NOW - timedelta(hours=48))
    seed.add(old)
    await seed.flush()
    md = FakeMarketData(yahoo={"^SP500TR": {"2025-01": 0.02}})
    svc = make_service(session_factory, md, stale_hours=24)
    out = await svc.ensure_fresh(["SP500TR"])
    assert md.calls == [("yahoo", "^SP500TR")]  # refetched
    assert out["SP500TR"].benchmark_id != old.id
    assert out["SP500TR"].returns == {"2025-01": 0.02}
    # append-only: the old row survives
    n = (await seed.execute(select(func.count(Benchmark.id))
                            .where(Benchmark.series == "SP500TR"))).scalar_one()
    assert n == 2


async def test_status_returns_latest_row_per_series(session_factory, seed):
    older = Benchmark(series="SP500TR", source="snapshot", fetched_at=NOW - timedelta(hours=5))
    seed.add(older)
    await seed.flush()
    newer = Benchmark(series="SP500TR", source="yahoo", fetched_at=NOW - timedelta(hours=1))
    seed.add(newer)
    await seed.flush()
    for m in (date(2024, 1, 1), date(2024, 2, 1)):
        seed.add(BenchmarkReturn(benchmark_id=newer.id, month=m, return_decimal=0.01))
    await seed.flush()
    svc = make_service(session_factory, FakeMarketData())
    status = await svc.status()
    items = {i.series: i for i in status.items}
    assert items["SP500TR"].source == "yahoo"   # the newer row wins
    assert items["SP500TR"].n_months == 2
    assert items["SP500TR"].window == ["2024-01", "2024-02"]


async def test_status_empty_when_no_rows(session_factory):
    svc = make_service(session_factory, FakeMarketData())
    status = await svc.status()
    assert status.items == []


async def test_status_zero_month_window(session_factory, seed):
    # A benchmark row with no returns reports window [None, None].
    bench = Benchmark(series="AGG", source="snapshot", fetched_at=None)
    seed.add(bench)
    await seed.flush()
    svc = make_service(session_factory, FakeMarketData())
    status = await svc.status()
    item = next(i for i in status.items if i.series == "AGG")
    assert item.n_months == 0 and item.window == [None, None]
    assert item.fetched_at is None


async def test_row_without_fetched_at_is_not_fresh(session_factory, seed):
    # A row with fetched_at=NULL can't prove freshness → must refetch.
    seed.add(Benchmark(series="SP500TR", source="snapshot", fetched_at=None))
    await seed.flush()
    md = FakeMarketData(yahoo={"^SP500TR": {"2025-05": 0.01}})
    svc = make_service(session_factory, md)
    out = await svc.ensure_fresh(["SP500TR"])
    assert md.calls == [("yahoo", "^SP500TR")]
    assert out["SP500TR"].source == "yahoo"
