"""Observability HTTP surface: the three dashboard endpoints + the live SSE event stream.

Dependencies arrive from the DI container mounted on ``app.state.container`` via FastAPI-native
``Depends`` resolvers (container-backed, coverage-friendly).
"""
from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette import EventSourceResponse

from app.features.observability.read_models import (
    EvalsOverview,
    LlmStats,
    PipelineStats,
)
from app.features.observability.service import ObservabilityService

router = APIRouter(tags=["observability"])


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast(
        "async_sessionmaker[AsyncSession]", request.app.state.container.session_factory()
    )


@router.get("/observability/pipeline", response_model=PipelineStats)
async def pipeline(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await ObservabilityService(session_factory).pipeline()


@router.get("/observability/llm", response_model=LlmStats)
async def llm(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await ObservabilityService(session_factory).llm()


@router.get("/observability/evals", response_model=EvalsOverview)
async def evals(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await ObservabilityService(session_factory).evals()


@router.get("/events/stream")
async def events_stream(
    document_id: uuid.UUID | None = Query(default=None),
    after_id: int = Query(default=0),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> EventSourceResponse:
    service = ObservabilityService(session_factory)
    return EventSourceResponse(service.stream_events(document_id=document_id, after_id=after_id))
