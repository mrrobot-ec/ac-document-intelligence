"""Agent-memory HTTP surface: the audit/inspect list + manual correction.

Thin controllers mirroring ``app.features.funds.routes`` / ``app.features.ask.routes``: the
session factory AND the LLM are resolved from the Container on ``app.state.container`` via
FastAPI-native ``Depends`` resolvers (coverage-friendly and still container-backed). Why the
unused LLM is threaded through anyway: see ``_service``. Query logic lives in ``MemoryService``.
"""
from __future__ import annotations

import uuid
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.protocols import LLMClient
from app.features.memory.read_models import CorrectResponse, MemoryListResponse
from app.features.memory.service import MemoryService

router = APIRouter(tags=["memory"])

# scope_type is a closed set (the Memory.scope_type literals). Typing the query param as a
# Literal makes FastAPI validate it (422 on anything else) and surfaces it as an enum in the
# OpenAPI schema — the typed-client convention, without a hand-rolled validator. There is no
# existing Enum/Literal query-param precedent in the codebase, so this introduces the pattern
# minimally where the plan requires the constraint.
ScopeType = Literal["user", "conversation", "global"]


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Resolve the session factory from the Container on the ASGI app."""
    return cast(
        "async_sessionmaker[AsyncSession]", request.app.state.container.session_factory()
    )


def get_llm(request: Request) -> LLMClient:
    """Resolve the LLM client from the Container on the ASGI app (mirrors ask.routes)."""
    return cast(LLMClient, request.app.state.container.llm())


def _service(
    session_factory: async_sessionmaker[AsyncSession], llm: LLMClient
) -> MemoryService:
    """Build a MemoryService for the DB-only audit endpoints.

    Neither endpoint touches the LLM (list is a read; correct is a supersede + audit insert), but
    ``MemoryService`` requires an ``LLMClient`` in its constructor, so the real container provider
    (a Singleton) is threaded through rather than fabricated — the same resolver pattern the ask
    routes use, with route tests overriding ``llm`` via ``make_client``.
    """
    return MemoryService(session_factory, llm)


# The single most surprising thing about this surface: omitting ``scope_id`` does NOT mean
# "all rows of this scope_type" — it filters to the NULL-scope bucket (e.g. global memories).
# Stated here once and reused in the operation docstring + the scope_id Query description so it
# is visible in the OpenAPI/Swagger surface (the generated client and docs page), not just here.
_SCOPE_ID_NOTE = (
    "omitted scope_id = the NULL-scope bucket (e.g. global memories), not a wildcard "
    "for every row of this scope_type"
)


@router.get("/memories")
async def list_memories(
    scope_type: ScopeType = Query(
        ..., description="memory scope partition: user | conversation | global (required)"
    ),
    scope_id: uuid.UUID | None = Query(default=None, description=_SCOPE_ID_NOTE),
    include_superseded: bool = Query(
        default=False,
        description="include retired (valid_to set) rows too; default is live-only",
    ),
    limit: int = Query(default=50, ge=1, le=200, description="page size (1-200)"),
    offset: int = Query(default=0, ge=0, description="rows to skip for pagination"),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
    llm: LLMClient = Depends(get_llm),
) -> MemoryListResponse:
    """List in-scope memories for the audit UI, newest first (paginated).

    Scoping is (scope_type, scope_id). NOTE: omitting ``scope_id`` filters to the NULL-scope
    bucket (e.g. global memories) — it is NOT a wildcard for every row of that scope_type. To
    list a specific user/conversation's memories, pass that scope_id; to list the global
    (NULL-scope) rows, pass scope_type=global with no scope_id.
    """
    return await _service(session_factory, llm).list_memories(
        scope_type=scope_type,
        scope_id=scope_id,
        include_superseded=include_superseded,
        limit=limit,
        offset=offset,
    )


@router.post("/memories/{memory_id}/correct")
async def correct_memory(
    memory_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
    llm: LLMClient = Depends(get_llm),
) -> CorrectResponse:
    """Retire a memory a human flagged as wrong, recording the correction for audit.

    Supersedes the row (sets ``valid_to``, ``review_status='corrected'``, no successor) and
    writes an auditable ReviewItem. 404 for an unknown id; 422 if the row is already non-live
    (already corrected or superseded by a refinement).
    """
    await _service(session_factory, llm).correct(memory_id)
    return CorrectResponse(status="corrected")
