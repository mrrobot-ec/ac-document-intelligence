"""Review-queue HTTP surface.

Thin controllers: validate the request shape with Pydantic, delegate to
:class:`ReviewService`, return JSON. Dependencies arrive via the DI container
(``Provide[Container.session_factory]``); errors propagate as :class:`AppError`
subclasses and are mapped to RFC-7807-ish problem JSON by the app handler.
"""
from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.review.read_models import (
    ResolveResponse,
    ReviewListResponse,
    ReviewStats,
)
from app.features.review.service import ReviewService

router = APIRouter(tags=["review"])


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Resolve the session factory from the Container on the ASGI app (FastAPI-native
    Depends — coverage-friendly and still container-backed)."""
    return cast(
        "async_sessionmaker[AsyncSession]", request.app.state.container.session_factory()
    )


class ResolveRequest(BaseModel):
    action: str
    corrected_value: dict[str, Any] | None = None


@router.get("/review", response_model=ReviewListResponse)
async def list_review(
    unresolved_only: bool = Query(True),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    service = ReviewService(session_factory)
    items = await service.list_items(unresolved_only=unresolved_only)
    return {"items": items}


@router.post("/review/{item_id}/resolve", response_model=ResolveResponse)
async def resolve_review(
    item_id: uuid.UUID,
    body: ResolveRequest,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, str]:
    service = ReviewService(session_factory)
    await service.resolve(item_id, action=body.action, corrected_value=body.corrected_value)
    return {"status": "ok"}


@router.get("/review/stats", response_model=ReviewStats)
async def review_stats(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    service = ReviewService(session_factory)
    return await service.stats()
