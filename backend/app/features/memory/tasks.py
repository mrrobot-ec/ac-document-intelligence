"""Procrastinate task glue for agent-memory extraction (the post-Ask "remember" step).

Mirrors ``app.features.pipeline.tasks`` exactly: the task is registered on the SAME
``task_app`` the worker opens (``app/worker.py`` opens one App — a second ``App()`` would never
be picked up), the DI container is lazily built AND cached in a module-global so the long-lived
worker reuses one ``Container`` (hence one ``AsyncEngine``/pool) across every job rather than
constructing — and leaking — a fresh engine per job, and the connector/container glue carries
``# pragma: no cover`` because tests never touch Postgres-backed procrastinate.

The MemoryService work itself (extract → remember) is factored into ``_extract_and_remember``,
which takes an already-built service so it can be unit-tested with a FakeLLM + the test session
factory (the pipeline tests likewise exercise the service logic and exclude the worker/connector
construction from coverage). NOTE: ``MemoryService`` is ``(session_factory, llm)`` — NO clock
(removed in Task 3; the DB ``now()`` is the single time source).
"""
from __future__ import annotations

import uuid

from app.features.memory.service import MemoryService
from app.features.pipeline.tasks import task_app

# Lazily-built, process-global DI container so importing this module (e.g. in tests) does not
# construct real engines/clients, and the long-lived worker reuses ONE container (one
# AsyncEngine + connection pool) across all jobs — a fresh Container per job would create a new
# pooled engine that is never disposed, exhausting Postgres connections. Mirrors pipeline.tasks.
_container = None


def _build_service() -> MemoryService:  # pragma: no cover - exercised only by the live worker
    global _container
    from app.core.container import Container

    if _container is None:
        _container = Container()
    return MemoryService(
        session_factory=_container.session_factory(),
        llm=_container.llm(),
    )


def _extract_model() -> str:  # pragma: no cover - exercised only by the live worker
    """The settings-driven extraction model (``model_agent``), from the same cached container the
    service is built from — so extraction is settings-driven like every other LLM call site."""
    global _container
    from app.core.container import Container

    if _container is None:
        _container = Container()
    return _container.settings().model_agent


async def _extract_and_remember(
    service: MemoryService,
    *,
    conversation_id: uuid.UUID,
    turn_text: str,
    source_message_id: uuid.UUID | None,
    model: str,
) -> int:
    """Distill durable facts from one finished Ask turn and consolidate them into memory.

    The unit of the task. A finished Ask turn is remembered under the conversation scope
    (``scope_type='conversation'``, ``scope_id=conversation_id``) so future turns in the same
    conversation can recall it; provenance points back at the message the turn came from.
    Returns the number of new memory rows written (most turns yield nothing durable → 0).

    ``model`` is passed through to ``extract`` so the extraction model is settings-driven like
    every other LLM call site (the worker path threads ``settings.model_agent``); the value is
    explicit here rather than relying on ``extract``'s signature default, which exists only as a
    convenience for direct unit calls.
    """
    facts = await service.extract(turn_text=turn_text, model=model)
    return await service.remember(
        scope_type="conversation",
        scope_id=conversation_id,
        facts=facts,
        source_message_id=source_message_id,
    )


@task_app.task(name="extract_memories", retry=2)
async def extract_memories_task(  # pragma: no cover - worker path
    conversation_id: str,
    turn_text: str,
    source_message_id: str | None = None,
) -> None:
    service = _build_service()
    await _extract_and_remember(
        service,
        conversation_id=uuid.UUID(conversation_id),
        turn_text=turn_text,
        source_message_id=uuid.UUID(source_message_id) if source_message_id else None,
        model=_extract_model(),
    )


async def enqueue_extract_memories(
    *,
    conversation_id: uuid.UUID,
    turn_text: str,
    source_message_id: uuid.UUID | None = None,
) -> None:
    """Defer an ``extract_memories`` job (assumes the app's connector is open).

    Mirrors ``pipeline.tasks.enqueue_document``; Task 5 calls this from the Ask path so the
    "remember" step runs off the request thread.
    """
    await extract_memories_task.defer_async(
        conversation_id=str(conversation_id),
        turn_text=turn_text,
        source_message_id=str(source_message_id) if source_message_id else None,
    )
