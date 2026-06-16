"""Benchmarks HTTP surface: the UI source-badge (GET) + a manual refresh (POST, deferred)."""
from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.protocols import Clock, MarketDataClient
from app.core.settings import Settings
from app.features.benchmarks.read_models import BenchmarkStatusList
from app.features.benchmarks.service import BenchmarksService
from app.features.benchmarks.tasks import enqueue_benchmarks_refresh

router = APIRouter(tags=["benchmarks"])


def get_service(request: Request) -> BenchmarksService:
    c = request.app.state.container
    settings = cast("Settings", c.settings())
    return BenchmarksService(
        session_factory=cast("async_sessionmaker[AsyncSession]", c.session_factory()),
        market_data=cast("MarketDataClient", c.market_data()),
        clock=cast("Clock", c.clock()),
        stale_hours=settings.benchmark_stale_hours,
    )


@router.get("/benchmarks")
async def list_benchmarks(svc: BenchmarksService = Depends(get_service)) -> BenchmarkStatusList:
    return await svc.status()


@router.post("/benchmarks/refresh", status_code=202)
async def refresh_benchmarks(svc: BenchmarksService = Depends(get_service)) -> dict[str, str]:
    _ = svc  # keep the DI dependency uniform with the rest of the slice
    await enqueue_benchmarks_refresh()
    return {"status": "refreshing"}
