"""Funds HTTP surface: the Returns Explorer pivot + the Funds list/profile/series endpoints.

Thin controllers — the session factory is resolved from the Container on ``app.state.container``
via a FastAPI-native ``Depends`` resolver; query logic lives in ``FundsService``. Endpoints are
appended by later tasks; the router is registered globally in the final task.
"""
from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.funds.read_models import (
    FundListResponse,
    FundProfile,
    FundReturnsSeries,
    ReturnsResponse,
)
from app.features.funds.service import FundsService

router = APIRouter(tags=["funds"])


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Resolve the session factory from the Container on the ASGI app."""
    return cast(
        "async_sessionmaker[AsyncSession]", request.app.state.container.session_factory()
    )


@router.get("/returns")
async def returns(
    strategy: str | None = Query(default=None),
    year: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> ReturnsResponse:
    return await FundsService(session_factory).returns_pivot(
        strategy=strategy, year=year, status=status, limit=limit, offset=offset
    )


@router.get("/funds")
async def list_funds(
    q: str | None = Query(default=None, min_length=1),
    strategy: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> FundListResponse:
    return await FundsService(session_factory).list_funds(
        q=q, strategy=strategy, limit=limit, offset=offset
    )


@router.get("/funds/{fund_id}")
async def get_fund(
    fund_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> FundProfile:
    return await FundsService(session_factory).get_fund(fund_id)


@router.get("/funds/{fund_id}/returns")
async def fund_returns(
    fund_id: uuid.UUID,
    share_class_id: uuid.UUID | None = Query(default=None),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> FundReturnsSeries:
    return await FundsService(session_factory).fund_returns(
        fund_id, share_class_id=share_class_id
    )
