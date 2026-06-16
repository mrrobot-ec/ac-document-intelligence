"""Mandates HTTP surface — create (immutable, screens synchronously) + read the ranked results."""
from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.mandates.read_models import (
    CreateMandateBody,
    MandateDetail,
    MandateList,
    MandateSummary,
)
from app.features.mandates.service import MandatesService

router = APIRouter(tags=["mandates"])


def get_service(request: Request) -> MandatesService:
    c = request.app.state.container
    return MandatesService(
        session_factory=cast("async_sessionmaker[AsyncSession]", c.session_factory()),
    )


@router.post("/mandates", status_code=201)
async def create_mandate(body: CreateMandateBody,
                         svc: MandatesService = Depends(get_service)) -> MandateSummary:
    return await svc.create(body)


@router.get("/mandates")
async def list_mandates(dataset_id: uuid.UUID,
                        svc: MandatesService = Depends(get_service)) -> MandateList:
    return await svc.list_for_dataset(dataset_id)


@router.get("/mandates/{mandate_id}")
async def get_mandate(mandate_id: uuid.UUID,
                      svc: MandatesService = Depends(get_service)) -> MandateDetail:
    return await svc.get(mandate_id)
