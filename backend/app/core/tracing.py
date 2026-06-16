"""Trace / span / llm_call recording — every pipeline run, Ask turn, and eval gets one.

Plain functions over the ORM (no OTel dependency; spans are OTel-shaped so an exporter
is a later add). All helpers commit-light: they flush, callers own the transaction.
"""
from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.orm import LLMCall, Span, Trace
from app.adapters.protocols import LLMUsage


async def start_trace(session: AsyncSession, kind: str, ref_id: uuid.UUID | None) -> Trace:
    trace = Trace(kind=kind, ref_id=ref_id, status="running")
    session.add(trace)
    await session.flush()
    return trace


async def finish_trace(session: AsyncSession, trace: Trace, *, ok: bool) -> None:
    trace.status = "ok" if ok else "error"
    trace.finished_at = datetime.now(UTC)
    await session.flush()


@asynccontextmanager
async def span(
    session: AsyncSession,
    trace_id: uuid.UUID,
    name: str,
    parent_id: int | None = None,
    **attrs: Any,
) -> AsyncIterator[Span]:
    row = Span(trace_id=trace_id, parent_id=parent_id, name=name, attrs=dict(attrs))
    session.add(row)
    await session.flush()
    t0 = time.monotonic()
    try:
        yield row
    finally:
        row.duration_ms = int((time.monotonic() - t0) * 1000)
        await session.flush()


async def record_llm_call(
    session: AsyncSession,
    *,
    span_id: int | None,
    purpose: str,
    usage: LLMUsage,
    prompt_version: str | None = None,
    status: str = "ok",
    error: str | None = None,
) -> LLMCall:
    call = LLMCall(
        span_id=span_id,
        purpose=purpose,
        model=usage.model,
        prompt_version=prompt_version,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cached_tokens=usage.cached_tokens,
        cost_usd=usage.cost_usd,
        latency_ms=usage.latency_ms,
        status=status,
        error=error,
    )
    session.add(call)
    await session.flush()
    return call


async def record_llm_error(
    session: AsyncSession,
    *,
    span_id: int | None,
    purpose: str,
    model: str,
    error: BaseException,
    prompt_version: str | None = None,
) -> LLMCall:
    """Record an ``status='error'`` llm_call for a raised/failed model call.

    The success path writes its real tokens/cost/latency from the returned usage; a failed
    call has none of that, so this records 0 tokens / 0 cost / unknown model label with the
    error message. Callers invoke this from the ``except`` that wraps the LLM call, then let
    the exception propagate/handle as before — observability gets a trace row either way.
    """
    return await record_llm_call(
        session,
        span_id=span_id,
        purpose=purpose,
        usage=LLMUsage(model=model),
        prompt_version=prompt_version,
        status="error",
        error=f"{type(error).__name__}: {error}",
    )
