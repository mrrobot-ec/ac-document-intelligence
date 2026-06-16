"""Reusable async seed builder for memory-feature tests (real Postgres, rolled back).

Mirrors ``tests/features/funds/seeding.py``: insert via the seed session and ``flush``
(never ``commit`` — the service's own session shares the connection and sees the flushed
row; the outer transaction is rolled back at teardown). ``created_at`` / ``last_accessed`` /
``valid_to`` are insertable overrides (they have ``server_default``/are nullable) so tests
can build explicit transaction-time timelines for ``as_of`` recall.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.orm import Memory
from app.adapters.protocols import LLMClient


async def seed_memory(
    seed: AsyncSession,
    *,
    scope_type: str = "user",
    scope_id: uuid.UUID | None,
    fact_text: str,
    subject: str | None,
    predicate: str | None,
    importance: int = 5,
    embedding: list[float] | None = None,
    valid_to: datetime | None = None,
    llm: LLMClient | None = None,
    mem_type: str = "semantic",
    strength: int = 1,
    access_count: int = 0,
    review_status: str = "active",
    created_at: datetime | None = None,
    last_accessed: datetime | None = None,
    superseded_by: uuid.UUID | None = None,
    supersede_reason: str | None = None,
) -> Memory:
    """Insert one ``Memory`` and flush. Embeds ``fact_text`` via ``llm`` when no embedding given.

    Pass ``embedding=None`` with no ``llm`` to seed a NULL-embedding row (recall excludes it).
    Only non-``None`` ``created_at`` / ``last_accessed`` are passed through, so the ORM's
    ``server_default=func.now()`` still applies when a test does not pin them.
    """
    if embedding is None and llm is not None:
        embedding = (await llm.embed([fact_text]))[0]

    extra: dict[str, object] = {}
    if created_at is not None:
        extra["created_at"] = created_at
    if last_accessed is not None:
        extra["last_accessed"] = last_accessed

    mem = Memory(
        scope_type=scope_type,
        scope_id=scope_id,
        mem_type=mem_type,
        fact_text=fact_text,
        subject=subject,
        predicate=predicate,
        embedding=embedding,
        importance=importance,
        strength=strength,
        access_count=access_count,
        review_status=review_status,
        valid_to=valid_to,
        superseded_by=superseded_by,
        supersede_reason=supersede_reason,
        **extra,
    )
    seed.add(mem)
    await seed.flush()
    return mem
