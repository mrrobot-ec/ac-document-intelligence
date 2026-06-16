"""Metrics HTTP surface — the Dashboard contract. Mounted on ``/api/universe/{dataset_id}/...``
beside the universe slice; recompute defers the ``compute_metrics`` task."""
from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Dataset
from app.adapters.protocols import Clock, MarketDataClient
from app.core.errors import AppError, NotFoundError
from app.core.settings import Settings
from app.features.benchmarks.service import BenchmarksService
from app.features.metrics.read_models import FundSeries, MetricsTable
from app.features.metrics.service import MetricsService
from app.features.metrics.tasks import enqueue_compute_metrics

router = APIRouter(tags=["metrics"])


class _RecomputeConflict(AppError):
    status_code = 409
    code = "invalid_state"


def get_service(request: Request) -> MetricsService:
    c = request.app.state.container
    settings = cast("Settings", c.settings())
    benchmarks = BenchmarksService(
        session_factory=cast("async_sessionmaker[AsyncSession]", c.session_factory()),
        market_data=cast("MarketDataClient", c.market_data()),
        clock=cast("Clock", c.clock()),
        stale_hours=settings.benchmark_stale_hours,
    )
    return MetricsService(
        session_factory=cast("async_sessionmaker[AsyncSession]", c.session_factory()),
        benchmarks=benchmarks,
    )


@router.get("/universe/{dataset_id}/metrics")
async def get_metrics(dataset_id: uuid.UUID,
                      svc: MetricsService = Depends(get_service)) -> MetricsTable:
    return await svc.metrics_table(dataset_id)


@router.get("/universe/{dataset_id}/funds/{fund_id}/series")
async def get_fund_series(dataset_id: uuid.UUID, fund_id: uuid.UUID,
                          svc: MetricsService = Depends(get_service)) -> FundSeries:
    return await svc.fund_series(dataset_id, fund_id)


@router.post("/universe/{dataset_id}/recompute", status_code=202)
async def recompute(dataset_id: uuid.UUID, request: Request) -> dict[str, str]:
    c = request.app.state.container
    sf = cast("async_sessionmaker[AsyncSession]", c.session_factory())
    async with sf() as s:
        status = (await s.execute(
            select(Dataset.status).where(Dataset.id == dataset_id)
        )).scalar_one_or_none()
    if status is None:
        raise NotFoundError("dataset not found", dataset_id=str(dataset_id))
    if status not in ("validated", "ready"):
        raise _RecomputeConflict(f"dataset is {status}; recompute needs validated|ready")
    await enqueue_compute_metrics(dataset_id)
    return {"dataset_id": str(dataset_id), "status": "recomputing"}
