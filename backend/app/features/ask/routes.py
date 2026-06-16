"""Ask HTTP surface: ask a question, read a conversation, open the ⓘ trace payload.

Thin controllers: dependencies arrive from the DI container mounted on ``app.state.container``
via FastAPI-native ``Depends`` resolvers; the read-model query logic lives in
``app.features.ask.service`` (unit-traced). Errors propagate as :class:`AppError` subclasses,
mapped to problem JSON by the app-level handler.
"""
from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.protocols import LLMClient
from app.core.settings import Settings
from app.features.ask.read_models import (
    ConversationDetail,
    ConversationListResponse,
    TraceDetail,
)
from app.features.ask.service import (
    AskAnswer,
    AskService,
    list_conversations,
    load_conversation,
    load_trace,
)

router = APIRouter(tags=["ask"])


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast(
        "async_sessionmaker[AsyncSession]", request.app.state.container.session_factory()
    )


def get_llm(request: Request) -> LLMClient:
    return cast(LLMClient, request.app.state.container.llm())


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.container.settings())


class AskRequest(BaseModel):
    question: str
    conversation_id: uuid.UUID | None = None


class SqlRunOut(BaseModel):
    sql: str
    ok: bool
    error: str | None
    row_count: int


class AskResponse(BaseModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    text: str
    trace_id: uuid.UUID
    sql_runs: list[SqlRunOut]

    @classmethod
    def from_answer(cls, answer: AskAnswer) -> AskResponse:
        return cls(
            conversation_id=answer.conversation_id,
            message_id=answer.message_id,
            text=answer.text,
            trace_id=answer.trace_id,
            sql_runs=[
                SqlRunOut(sql=r.sql, ok=r.ok, error=r.error, row_count=r.row_count) for r in answer.sql_runs
            ],
        )


@router.post("/ask", response_model=AskResponse)
async def ask(
    body: AskRequest,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
    llm: LLMClient = Depends(get_llm),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    service = AskService(session_factory, llm, settings)
    answer = await service.answer(question=body.question, conversation_id=body.conversation_id)
    return AskResponse.from_answer(answer)


@router.get("/conversations", response_model=ConversationListResponse)
async def get_conversations(
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await list_conversations(session_factory)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await load_conversation(session_factory, conversation_id)


@router.get("/traces/{trace_id}", response_model=TraceDetail)
async def get_trace(
    trace_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await load_trace(session_factory, trace_id)
