"""Pydantic response models for the Ask read endpoints.

The typed OpenAPI surface for the Ask ``GET`` read endpoints so the frontend's generated client
gets real types instead of ``Record<string, unknown>`` (mirrors ``funds/read_models.py``; the
``POST /ask`` response stays the ``AskResponse`` defined in ``ask.routes``):

* ``GET /conversations`` → :class:`ConversationListResponse` (mirrors ``service.list_conversations``)
* ``GET /conversations/{id}`` → :class:`ConversationDetail` (mirrors ``service.load_conversation``)
* ``GET /traces/{id}`` → :class:`TraceDetail` (mirrors ``service.load_trace``)

Field names/types mirror the service dicts exactly. ``attrs`` on a span is a free-form JSONB blob
(``dict[str, Any]``). The span tree is recursive (``SpanNode.children: list[SpanNode]``), so the
model is rebuilt at import to resolve the forward reference.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


# ── GET /conversations (list) ──────────────────────────────────────────────────
class ConversationListItem(BaseModel):
    """One conversation summary — mirrors a ``list_conversations`` row."""

    id: str
    title: str | None = None
    created_at: str | None = None
    message_count: int
    last_message_preview: str | None = None
    trace_id: str | None = None


class ConversationListResponse(BaseModel):
    """The Ask history list — mirrors ``list_conversations`` (``{"conversations": [...]}``)."""

    conversations: list[ConversationListItem]


# ── GET /conversations/{id} ────────────────────────────────────────────────────
class ClaimOut(BaseModel):
    """One grounding claim on a message — mirrors ``_claim_to_dict``."""

    id: str
    claim_text: str
    ref_kind: str
    status: str
    monthly_return_id: str | None = None
    fund_fact_id: str | None = None
    doc_chunk_id: str | None = None


class MessageOut(BaseModel):
    """One conversation message with its claims — mirrors a ``load_conversation`` message."""

    id: str
    role: str
    content: str
    trace_id: str | None = None
    claims: list[ClaimOut]


class ConversationDetail(BaseModel):
    """A conversation's messages (chronological) — mirrors ``load_conversation``."""

    conversation_id: str
    messages: list[MessageOut]


# ── GET /traces/{id} ───────────────────────────────────────────────────────────
class LlmCallOut(BaseModel):
    """One recorded LLM call — mirrors ``_llm_call_to_dict`` (+ ``span_id`` on the flat list)."""

    id: int
    purpose: str
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    cost_usd: float
    latency_ms: int | None = None
    status: str | None = None
    error: str | None = None
    span_id: int | None = None


class SpanNode(BaseModel):
    """A span and its nested children — mirrors a node in ``load_trace``'s span tree."""

    id: int
    parent_id: int | None = None
    name: str
    duration_ms: int | None = None
    attrs: dict[str, Any] | None = None
    llm_calls: list[LlmCallOut]
    children: list[SpanNode]


class TraceMeta(BaseModel):
    """The trace header row — mirrors ``load_trace``'s ``trace`` block."""

    id: str
    kind: str
    ref_id: str | None = None
    status: str
    started_at: str | None = None
    finished_at: str | None = None


class TraceDetail(BaseModel):
    """The ⓘ trace payload — mirrors ``load_trace``."""

    trace: TraceMeta
    spans: list[SpanNode]
    llm_calls: list[LlmCallOut]


# Resolve the recursive ``SpanNode.children`` forward reference.
SpanNode.model_rebuild()
