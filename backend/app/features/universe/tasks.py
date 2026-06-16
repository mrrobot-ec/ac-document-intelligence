"""Procrastinate task: process a universe dataset (both arrival paths defer this).

Registers ``process_universe_csv`` on the same ``task_app`` the pipeline declares, so the
single worker process picks up both document and universe jobs. Mirrors the
``app.features.pipeline.tasks`` pattern: a lazily-built DI container so importing this module
(e.g. in tests / wiring) constructs no real engines/clients; the worker builds the service
from it when a job runs. The connector/container construction lines are worker-only and
excluded from coverage, exactly as in pipeline/tasks.py.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from app.features.pipeline.tasks import task_app

if TYPE_CHECKING:
    from app.features.universe.service import UniverseService

_container = None


def _build_service() -> UniverseService:  # pragma: no cover - exercised only by the live worker
    global _container
    from app.core.container import Container

    if _container is None:
        _container = Container()
    from app.features.universe.service import UniverseService

    return UniverseService(
        session_factory=_container.session_factory(),
        llm=_container.llm(),
        blobs=_container.blobs(),
        clock=_container.clock(),
        drive=_container.drive(),
        settings=_container.settings(),
    )


@task_app.task(name="process_universe_csv", retry=2)
async def process_universe_csv_task(dataset_id: str) -> None:  # pragma: no cover - worker path
    await _build_service().process_dataset(uuid.UUID(dataset_id))


async def enqueue_dataset(dataset_id: uuid.UUID) -> None:
    """Defer processing onto the queue (instant pickup via LISTEN/NOTIFY)."""
    await process_universe_csv_task.defer_async(dataset_id=str(dataset_id))
