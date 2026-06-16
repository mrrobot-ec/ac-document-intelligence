"""Procrastinate task: refresh all benchmark series (manual trigger / scheduled).

Mirrors ``app.features.universe.tasks``: registers ``refresh_benchmarks`` on the shared
``task_app``; a lazily-built DI container so importing this module constructs no real
engines/clients. The container construction lines are worker-only and excluded from coverage.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.features.pipeline.tasks import task_app

if TYPE_CHECKING:
    from app.features.benchmarks.service import BenchmarksService

_container = None


def _build_service() -> BenchmarksService:  # pragma: no cover - exercised only by the live worker
    global _container
    from app.core.container import Container

    if _container is None:
        _container = Container()
    from app.features.benchmarks.service import BenchmarksService

    return BenchmarksService(
        session_factory=_container.session_factory(),
        market_data=_container.market_data(),
        clock=_container.clock(),
        stale_hours=_container.settings().benchmark_stale_hours,
    )


@task_app.task(name="refresh_benchmarks", retry=2)
async def refresh_benchmarks_task() -> None:  # pragma: no cover - worker path
    from app.features.benchmarks.service import SERIES

    await _build_service().ensure_fresh(list(SERIES))


async def enqueue_benchmarks_refresh() -> None:
    """Defer a ``refresh_benchmarks`` job (instant pickup via LISTEN/NOTIFY)."""
    await refresh_benchmarks_task.defer_async()
