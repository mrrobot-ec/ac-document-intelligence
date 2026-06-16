"""Procrastinate task glue for the pipeline (the queue IS the orchestration layer).

The api / worker processes own the connector lifecycle (open/close); this module just
declares the ``App``, the ``process_document`` task, and an ``enqueue_document`` helper
that assumes an open app. Tests monkeypatch ``enqueue_document`` (the ingestion service
takes it as a constructor param) and never touch Postgres-backed procrastinate, so the
connector/app construction lines are excluded from coverage.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from procrastinate import App, PsycopgConnector

from app.core.settings import Settings

if TYPE_CHECKING:
    from app.features.pipeline.service import PipelineService

task_app = App(  # pragma: no cover - procrastinate connector glue (owned by api/worker)
    connector=PsycopgConnector(conninfo=Settings().queue_database_url)
)

# Lazily-built DI container so importing this module (e.g. in tests) does not construct
# real engines/clients; the worker builds the service from it when a job runs.
_container = None


def _build_service() -> PipelineService:  # pragma: no cover - exercised only by the live worker
    global _container
    from app.core.container import Container

    if _container is None:
        _container = Container()
    from app.features.pipeline.service import PipelineService

    return PipelineService(
        session_factory=_container.session_factory(),
        llm=_container.llm(),
        blobs=_container.blobs(),
        settings=_container.settings(),
        clock=_container.clock(),
    )


@task_app.task(name="process_document", retry=2)
async def process_document_task(document_id: str) -> None:  # pragma: no cover - worker path
    service = _build_service()
    await service.process_document(uuid.UUID(document_id))


async def enqueue_document(document_id: uuid.UUID) -> None:
    """Defer a ``process_document`` job (assumes the app's connector is open)."""
    await process_document_task.defer_async(document_id=str(document_id))
