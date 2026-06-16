"""Agent-memory HTTP routes over ASGITransport, DI overridden to the test session factory.

Mirrors ``tests/features/ask/test_ask_routes.py``: drive the feature router through ``make_client``
with the container's ``session_factory`` overridden to the rolled-back test factory AND ``llm``
overridden to a ``FakeLLM``. Both endpoints are pure DB ops, but the routes now resolve the real
``container.llm()`` to build ``MemoryService`` (the constructor requires an ``LLMClient``), so the
override keeps the resolver off the live OpenAI client. The recall-exclusion integration check
builds a MemoryService directly with a FakeLLM (recall needs to embed the query).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.adapters.orm import Memory, ReviewItem
from app.features.memory.routes import router
from app.features.memory.service import MemoryService
from tests.fakes import FakeLLM
from tests.features.conftest import make_client
from tests.features.memory.seeding import seed_memory

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.memory.routes"


async def test_list_memories_returns_typed_shape(seed, session_factory):
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Older.", subject="a", predicate="is",
                      importance=4, created_at=_dt(1))
    await seed_memory(seed, scope_id=user, fact_text="Newer.", subject="b", predicate="is",
                      created_at=_dt(3))
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.get("/api/memories", params={"scope_type": "user", "scope_id": str(user)})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert [m["fact_text"] for m in body["items"]] == ["Newer.", "Older."]  # created_at DESC
    first = body["items"][0]
    # typed MemoryOut surface incl. the audit fields (scope_id/superseded_by/supersede_reason)
    # and nested provenance
    for key in ("id", "scope_type", "scope_id", "mem_type", "subject", "predicate",
                "importance", "strength", "access_count", "created_at", "valid_to",
                "review_status", "superseded_by", "supersede_reason", "provenance"):
        assert key in first
    assert first["provenance"] == {"source_message_id": None, "source_claim_id": None}
    assert first["review_status"] == "active"
    assert first["scope_id"] == str(user)  # live, scoped row → its scope_id is surfaced
    assert first["superseded_by"] is None and first["supersede_reason"] is None


async def test_list_memories_include_superseded_toggle(seed, session_factory):
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Live.", subject="a", predicate="is")
    await seed_memory(seed, scope_id=user, fact_text="Retired.", subject="b", predicate="is",
                      valid_to=_dt(1))
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        default = await client.get(
            "/api/memories", params={"scope_type": "user", "scope_id": str(user)}
        )
        with_super = await client.get(
            "/api/memories",
            params={"scope_type": "user", "scope_id": str(user), "include_superseded": "true"},
        )
    assert default.json()["total"] == 1
    assert {m["fact_text"] for m in default.json()["items"]} == {"Live."}
    assert with_super.json()["total"] == 2
    assert {m["fact_text"] for m in with_super.json()["items"]} == {"Live.", "Retired."}


async def test_list_memories_pagination(seed, session_factory):
    user = uuid.uuid4()
    for i in range(5):
        await seed_memory(seed, scope_id=user, fact_text=f"Fact {i}.", subject=f"s{i}",
                          predicate="is", created_at=_dt(i + 1))
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.get(
            "/api/memories",
            params={"scope_type": "user", "scope_id": str(user), "limit": 2, "offset": 1},
        )
    body = r.json()
    assert body["total"] == 5  # full count, not the page size
    assert [m["fact_text"] for m in body["items"]] == ["Fact 3.", "Fact 2."]


async def test_list_memories_global_scope_without_scope_id(seed, session_factory):
    """scope_id omitted → global NULL bucket (a valid query, not a 422)."""
    await seed_memory(seed, scope_type="global", scope_id=None, fact_text="Global.",
                      subject="a", predicate="is")
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.get("/api/memories", params={"scope_type": "global"})
    assert r.status_code == 200
    assert [m["fact_text"] for m in r.json()["items"]] == ["Global."]


async def test_list_memories_omitted_scope_id_is_null_bucket_not_wildcard(seed, session_factory):
    """Omitting scope_id filters to the NULL-scope bucket, NOT every row of that scope_type.

    The API-visibility contract behind the F3 docs: with a scope_type=user row that HAS a
    scope_id and a scope_type=user row with NULL scope_id, ``?scope_type=user`` (no scope_id)
    returns ONLY the NULL-scope row — proving omission is not a wildcard.
    """
    scoped = uuid.uuid4()
    await seed_memory(seed, scope_type="user", scope_id=scoped, fact_text="Scoped to a user.",
                      subject="a", predicate="is")
    await seed_memory(seed, scope_type="user", scope_id=None, fact_text="User NULL bucket.",
                      subject="b", predicate="is")
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.get("/api/memories", params={"scope_type": "user"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert [m["fact_text"] for m in body["items"]] == ["User NULL bucket."]


async def test_list_memories_param_validation(seed, session_factory):
    user = uuid.uuid4()
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        bad_limit = await client.get(
            "/api/memories", params={"scope_type": "user", "scope_id": str(user), "limit": -1}
        )
        bad_uuid = await client.get(
            "/api/memories", params={"scope_type": "user", "scope_id": "not-a-uuid"}
        )
        bad_scope = await client.get("/api/memories", params={"scope_type": "team"})
        missing_scope = await client.get("/api/memories")
    assert bad_limit.status_code == 422
    assert bad_uuid.status_code == 422
    assert bad_scope.status_code == 422       # scope_type constrained to the Literal set
    assert missing_scope.status_code == 422   # scope_type is required


async def test_correct_supersedes_and_records_review_item(seed, session_factory):
    user = uuid.uuid4()
    mem = await seed_memory(seed, scope_id=user, fact_text="Wrong fact.", subject="apple",
                            predicate="founded")
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.post(f"/api/memories/{mem.id}/correct")
    assert r.status_code == 200
    assert r.json() == {"status": "corrected"}

    row = (
        await seed.execute(
            select(Memory.valid_to, Memory.review_status, Memory.supersede_reason)
            .where(Memory.id == mem.id)
        )
    ).one()
    assert row.valid_to is not None
    assert row.review_status == "corrected"
    assert row.supersede_reason == "manual_correction"

    item = (
        await seed.execute(select(ReviewItem).where(ReviewItem.ref_id == mem.id))
    ).scalars().one()
    assert item.kind == "field"
    assert item.ref_table == "memories"
    assert item.failing_check == "user_marked_incorrect"
    assert item.suggested_value["fact_text"] == "Wrong fact."


async def test_correct_unknown_id_is_404(seed, session_factory):
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.post(f"/api/memories/{uuid.uuid4()}/correct")
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


async def test_correct_double_correct_is_422(seed, session_factory):
    user = uuid.uuid4()
    mem = await seed_memory(seed, scope_id=user, fact_text="Wrong.", subject="a", predicate="is")
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        first = await client.post(f"/api/memories/{mem.id}/correct")
        assert first.status_code == 200
        second = await client.post(f"/api/memories/{mem.id}/correct")
    assert second.status_code == 422
    assert second.json()["code"] == "invalid_input"


async def test_corrected_memory_excluded_from_recall(seed, session_factory):
    """End-to-end: POST /correct then a recall (built with a FakeLLM) no longer returns it."""
    llm = FakeLLM()
    user = uuid.uuid4()
    target = "Delete me."
    bad = await seed_memory(seed, scope_id=user, fact_text=target, subject="a",
                            predicate="is", llm=llm)
    await seed_memory(seed, scope_id=user, fact_text="Keep me.", subject="b",
                      predicate="is", llm=llm)
    async with make_client(
        MODULE, router, session_factory=session_factory, llm=FakeLLM()
    ) as client:
        r = await client.post(f"/api/memories/{bad.id}/correct")
        assert r.status_code == 200

    out = await MemoryService(session_factory, llm).recall(
        scopes=[("user", user)], query_text=target
    )
    assert str(bad.id) not in {m.id for m in out}
    assert {m.fact_text for m in out} == {"Keep me."}


async def test_openapi_exposes_typed_memory_schemas():
    """The router emits typed component schemas (typed TS client) and the two paths.

    The memory router is registered globally only in Task 6 (must not touch app/api.py here),
    so this mounts the router on a throwaway app — the same way ``make_client`` builds the test
    app — and asserts the paths + typed ``MemoryListResponse``/``MemoryOut``/``MemoryProvenance``
    components are present on ITS openapi(), proving the response_model contract independent of
    global registration. (The funds variant uses ``create_app()`` because funds is already
    registered; memory parallels the intent with a locally-mounted router.)
    """
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router, prefix="/api")
    schema = app.openapi()
    assert "/api/memories" in schema["paths"]
    assert "/api/memories/{memory_id}/correct" in schema["paths"]
    components = schema["components"]["schemas"]
    # CorrectResponse is the typed correct-endpoint envelope (F4) — no bare dict schema.
    for model in ("MemoryListResponse", "MemoryOut", "MemoryProvenance", "CorrectResponse"):
        assert model in components, f"missing typed schema {model}"


def _dt(day: int) -> datetime:
    return datetime(2026, 1, day, tzinfo=UTC)
