"""The extract_memories Procrastinate task unit-tested with fakes (no live queue/worker).

Mirrors how the pipeline tests exercise the task's WORK (the service logic) rather than the
connector/worker glue: ``_extract_and_remember`` takes an already-built ``MemoryService``, so we
build one from the rolled-back test session factory + a FakeLLM with a queued extraction and
assert the durable facts are remembered under the conversation scope with provenance. The
``@task_app.task`` wrapper and container construction are the worker path (``# pragma: no
cover``); registration on the shared procrastinate app is asserted structurally.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.adapters.orm import Conversation, Memory, Message
from app.features.memory.read_models import ExtractedFact, MemoryExtraction
from app.features.memory.service import MemoryService
from app.features.memory.tasks import (
    _extract_and_remember,
    enqueue_extract_memories,
    extract_memories_task,
)
from tests.fakes import FakeLLM
from tests.features.memory.seeding import seed_memory

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_task_extracts_and_remembers_under_conversation_scope(seed, session_factory):
    """A finished turn → extract (FakeLLM queue) → remember a row under the conversation scope
    with the source message as provenance."""
    llm = FakeLLM()
    llm.queue(
        MemoryExtraction(
            facts=[
                ExtractedFact(
                    subject="client",
                    predicate="report_format",
                    fact_text="The allocator prefers one-page summaries.",
                    importance=7,
                )
            ]
        )
    )
    # source_message_id is a real FK → seed a conversation + message for provenance.
    conv = Conversation(title="prefs")
    seed.add(conv)
    await seed.flush()
    msg = Message(conversation_id=conv.id, role="user",
                  content="I only ever want one-page summaries, please.")
    seed.add(msg)
    await seed.flush()
    conversation_id = conv.id

    written = await _extract_and_remember(
        MemoryService(session_factory, llm),
        conversation_id=conversation_id,
        turn_text="I only ever want one-page summaries, please.",
        source_message_id=msg.id,
        model="gpt-5.4-mini",
    )
    assert written == 1

    rows = (
        await seed.execute(
            select(Memory).where(
                Memory.scope_type == "conversation", Memory.scope_id == conversation_id
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    mem = rows[0]
    assert mem.fact_text == "The allocator prefers one-page summaries."
    assert mem.subject == "client"
    assert mem.predicate == "report_format"
    assert mem.importance == 7
    assert mem.source_message_id == msg.id  # provenance carried through
    assert mem.valid_to is None  # live


async def test_task_empty_extraction_writes_nothing(seed, session_factory):
    """Most turns yield no durable fact → no rows written (and remember short-circuits)."""
    llm = FakeLLM()
    llm.queue(MemoryExtraction(facts=[]))
    conversation_id = uuid.uuid4()

    written = await _extract_and_remember(
        MemoryService(session_factory, llm),
        conversation_id=conversation_id,
        turn_text="What was the Q3 return again?",
        source_message_id=None,
        model="gpt-5.4-mini",
    )
    assert written == 0
    rows = (
        await seed.execute(
            select(Memory).where(Memory.scope_id == conversation_id)
        )
    ).scalars().all()
    assert rows == []


async def test_task_supersedes_prior_conversation_memory(seed, session_factory):
    """The task drives MemoryService.remember's consolidation: a refined fact under the same
    conversation scope supersedes the prior live row (end-to-end through the task seam)."""
    llm = FakeLLM()
    conversation_id = uuid.uuid4()
    # a pre-existing live conversation memory with the same normalized key
    prior = await seed_memory(
        seed, scope_type="conversation", scope_id=conversation_id,
        fact_text="The allocator prefers weekly updates.", subject="client",
        predicate="report_format", llm=llm,
    )
    llm.queue(
        MemoryExtraction(
            facts=[
                ExtractedFact(subject="client", predicate="report_format",
                              fact_text="The allocator prefers monthly updates.", importance=6)
            ]
        )
    )

    written = await _extract_and_remember(
        MemoryService(session_factory, llm),
        conversation_id=conversation_id,
        turn_text="Actually, monthly updates are fine.",
        source_message_id=None,
        model="gpt-5.4-mini",
    )
    assert written == 1

    # prior row retired, new row live
    rows = (
        await seed.execute(
            select(Memory.fact_text, Memory.valid_to, Memory.superseded_by)
            .where(Memory.scope_id == conversation_id)
            .order_by(Memory.created_at)
        )
    ).all()
    by_text = {r.fact_text: r for r in rows}
    assert by_text["The allocator prefers weekly updates."].valid_to is not None
    assert by_text["The allocator prefers weekly updates."].superseded_by is not None
    assert by_text["The allocator prefers monthly updates."].valid_to is None
    _ = prior  # seeded fixture; assertions reference it by text


async def test_extract_and_remember_threads_settings_model(seed, session_factory, settings):
    """The extraction model is settings-driven (X7): the task passes ``settings.model_agent`` to
    extract, and FakeLLM records the model the call used.

    Every other LLM call site reads the model from settings; extraction must too. ``model_agent``
    is the literal the default also happens to be, so we assert the *plumbing* (the value flowed
    from settings into the extract call), not a bare string equality with the default.
    """
    llm = FakeLLM()
    llm.queue(MemoryExtraction(facts=[]))

    await _extract_and_remember(
        MemoryService(session_factory, llm),
        conversation_id=uuid.uuid4(),
        turn_text="nothing durable",
        source_message_id=None,
        model=settings.model_agent,
    )

    extract_call = next(c for c in llm.calls if c["kind"] == "extract")
    assert extract_call["model"] == settings.model_agent


async def test_extract_memories_task_registered_on_shared_app() -> None:
    """Importing the module registers extract_memories on the SAME procrastinate app the worker
    opens (a second App() would never be picked up), with the deferred name matching."""
    from app.features.pipeline.tasks import task_app

    assert "extract_memories" in task_app.tasks
    assert extract_memories_task.name == "extract_memories"


@pytest.mark.parametrize("source_message_id", [uuid.uuid4(), None])
async def test_enqueue_defers_with_stringified_kwargs(monkeypatch, source_message_id):
    """enqueue_extract_memories forwards stringified ids to defer_async (the Task-5 seam).

    Patches ``defer_async`` at the task boundary (mirroring how the ingestion route tests cover
    ``enqueue_document``) so no queue/DB connection is made; both the ``None`` and present
    source_message_id branches are exercised.
    """
    captured: dict[str, object] = {}

    async def _defer_async(**kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(extract_memories_task, "defer_async", _defer_async)
    conversation_id = uuid.uuid4()

    await enqueue_extract_memories(
        conversation_id=conversation_id,
        turn_text="remember this",
        source_message_id=source_message_id,
    )

    assert captured["conversation_id"] == str(conversation_id)
    assert captured["turn_text"] == "remember this"
    expected = str(source_message_id) if source_message_id is not None else None
    assert captured["source_message_id"] == expected
