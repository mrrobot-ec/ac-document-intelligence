"""Memo HTTP surface — generate (SSE, section-by-section) + read the memo, list, and markdown.

The generate endpoint streams ``section``/``done``/``error`` events as the LLM writes and the
verifier checks each section (the "watch it build, claim-by-claim" demo). Reads back the audit
drawer: every claim resolves to fact/field/benchmark evidence.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import cast

import structlog
from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette import EventSourceResponse

from app.adapters.protocols import LLMClient
from app.core.errors import AppError
from app.core.settings import Settings
from app.features.memo.read_models import MemoDetail, MemoList
from app.features.memo.service import MemoService

router = APIRouter(tags=["memo"])
log = structlog.get_logger(__name__)


def get_service(request: Request) -> MemoService:
    c = request.app.state.container
    settings = cast("Settings", c.settings())
    return MemoService(
        session_factory=cast("async_sessionmaker[AsyncSession]", c.session_factory()),
        llm=cast("LLMClient", c.llm()),
        settings_model=settings.model_memo,
    )


async def _event_source(svc: MemoService, mandate_id: uuid.UUID) -> AsyncIterator[dict[str, str]]:
    """Adapt the service's event dicts to sse-starlette's {event, data} shape; surface errors
    as a terminal ``error`` event rather than a broken stream (fail-closed, visible)."""
    try:
        async for event in svc.generate(mandate_id):
            kind = str(event.get("type", "section"))
            yield {"event": kind, "data": json.dumps(event)}
    except AppError as exc:
        yield {"event": "error", "data": json.dumps(exc.to_problem())}
    except Exception:  # noqa: BLE001 — any non-AppError failure (e.g. a DB InterfaceError)
        # becomes a clean terminal error event, never a broken stream the browser reports as a
        # generic "network error". CancelledError (client disconnect) is BaseException, not
        # Exception, so it still propagates and is not swallowed here.
        log.exception("memo.generate_failed", mandate_id=str(mandate_id))
        yield {
            "event": "error",
            "data": json.dumps(
                {"code": "memo_generation_failed", "message": "Memo generation failed unexpectedly."}
            ),
        }


@router.post("/mandates/{mandate_id}/memo")
async def generate_memo(
    mandate_id: uuid.UUID, svc: MemoService = Depends(get_service)
) -> EventSourceResponse:
    return EventSourceResponse(_event_source(svc, mandate_id))


@router.get("/memos")
async def list_memos(
    mandate_id: uuid.UUID | None = Query(default=None),
    dataset_id: uuid.UUID | None = Query(default=None),
    svc: MemoService = Depends(get_service),
) -> MemoList:
    return await svc.list_memos(mandate_id=mandate_id, dataset_id=dataset_id)


@router.get("/memos/{memo_id}")
async def get_memo(memo_id: uuid.UUID, svc: MemoService = Depends(get_service)) -> MemoDetail:
    return await svc.get_memo(memo_id)


@router.get("/memos/{memo_id}/markdown")
async def get_memo_markdown(
    memo_id: uuid.UUID, svc: MemoService = Depends(get_service)
) -> Response:
    text = await svc.markdown(memo_id)
    return Response(content=text, media_type="text/markdown")
