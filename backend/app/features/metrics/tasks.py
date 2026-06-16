"""Procrastinate task: compute metric facts for a dataset (deferred on ``validated`` + recompute).

Mirrors ``app.features.universe.tasks``: registers ``compute_metrics`` on the shared
``task_app``; a lazily-built DI container so importing this module constructs no real
engines/clients. Construction lines are worker-only and excluded from coverage.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from app.features.pipeline.tasks import task_app

if TYPE_CHECKING:
    from app.features.metrics.service import MetricsService

_container = None


def _build_service() -> MetricsService:  # pragma: no cover - exercised only by the live worker
    global _container
    from app.core.container import Container

    if _container is None:
        _container = Container()
    from app.features.benchmarks.service import BenchmarksService
    from app.features.metrics.service import MetricsService

    benchmarks = BenchmarksService(
        session_factory=_container.session_factory(),
        market_data=_container.market_data(),
        clock=_container.clock(),
        stale_hours=_container.settings().benchmark_stale_hours,
    )
    return MetricsService(session_factory=_container.session_factory(), benchmarks=benchmarks)


@task_app.task(name="compute_metrics", retry=2)
async def compute_metrics_task(dataset_id: str) -> None:  # pragma: no cover - worker path
    await _build_service().compute(uuid.UUID(dataset_id))


async def enqueue_compute_metrics(dataset_id: uuid.UUID) -> None:
    """Defer a ``compute_metrics`` job (instant pickup via LISTEN/NOTIFY)."""
    await compute_metrics_task.defer_async(dataset_id=str(dataset_id))
