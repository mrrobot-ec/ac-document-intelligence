"""Direct tests for the Ask read-models (load_conversation / load_trace).

These hold the route query logic; calling them directly keeps the assembly + nesting branches
line-traced (DB awaits inside the route coroutine under ASGITransport aren't reliably traced).
"""
from __future__ import annotations

import uuid

import pytest

from app.adapters.orm import (
    Conversation,
    Document,
    Fund,
    FundShareClass,
    LLMCall,
    Message,
    MessageClaim,
    MonthlyReturn,
    Span,
    Trace,
)
from app.core.errors import NotFoundError
from app.features.ask.service import list_conversations, load_conversation, load_trace

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _seed_return(seed) -> uuid.UUID:
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    fund = Fund(canonical_name="Atlas", strategy="Global Macro")
    seed.add(fund)
    await seed.flush()
    sc = FundShareClass(fund_id=fund.id, share_class="I", currency="USD")
    seed.add(sc)
    await seed.flush()
    mr = MonthlyReturn(share_class_id=sc.id, year=2025, month=1, return_decimal=0.05,
                       status="verified", source_document_id=doc.id)
    seed.add(mr)
    await seed.flush()
    return mr.id


async def test_load_conversation_orders_and_attaches_claims(seed, session_factory):
    return_id = await _seed_return(seed)
    conv = Conversation(title="t")
    seed.add(conv)
    await seed.flush()
    user = Message(conversation_id=conv.id, role="user", content="q")
    seed.add(user)
    await seed.flush()
    assistant = Message(conversation_id=conv.id, role="assistant", content="a")
    seed.add(assistant)
    await seed.flush()
    # A grounded return claim + a 'none' claim shapes the claim serialization.
    seed.add_all([
        MessageClaim(message_id=assistant.id, claim_text="a", ref_kind="return", status="grounded",
                     monthly_return_id=return_id),
        MessageClaim(message_id=assistant.id, claim_text="a", ref_kind="none", status="unverified"),
    ])
    await seed.flush()

    out = await load_conversation(session_factory, conv.id)
    assert out["conversation_id"] == str(conv.id)
    assert [m["role"] for m in out["messages"]] == ["user", "assistant"]
    assistant_msg = out["messages"][1]
    kinds = sorted(c["ref_kind"] for c in assistant_msg["claims"])
    assert kinds == ["none", "return"]
    grounded = next(c for c in assistant_msg["claims"] if c["ref_kind"] == "return")
    assert grounded["monthly_return_id"] is not None
    assert grounded["fund_fact_id"] is None
    assert grounded["doc_chunk_id"] is None
    # The user message has no claims.
    assert out["messages"][0]["claims"] == []


async def test_load_conversation_404(seed, session_factory):
    with pytest.raises(NotFoundError):
        await load_conversation(session_factory, uuid.uuid4())


async def test_load_trace_nested(seed, session_factory):
    trace = Trace(kind="ask", status="ok")
    seed.add(trace)
    await seed.flush()
    root = Span(trace_id=trace.id, name="ask_turn", duration_ms=10, attrs={"turn": 1})
    seed.add(root)
    await seed.flush()
    child = Span(trace_id=trace.id, parent_id=root.id, name="run_query", duration_ms=3, attrs={})
    seed.add(child)
    await seed.flush()
    seed.add(LLMCall(span_id=root.id, purpose="ask_turn", model="gpt-5.4-mini",
                     input_tokens=100, output_tokens=20, cost_usd=0.001, latency_ms=5))
    await seed.flush()

    out = await load_trace(session_factory, trace.id)
    assert out["trace"]["kind"] == "ask"
    assert out["trace"]["id"] == str(trace.id)
    assert len(out["spans"]) == 1
    root_node = out["spans"][0]
    assert len(root_node["children"]) == 1
    assert root_node["children"][0]["name"] == "run_query"
    assert root_node["llm_calls"][0]["purpose"] == "ask_turn"
    assert root_node["llm_calls"][0]["cost_usd"] == 0.001
    assert len(out["llm_calls"]) == 1
    assert out["llm_calls"][0]["span_id"] == root.id


async def test_load_trace_no_spans(seed, session_factory):
    trace = Trace(kind="ask", status="ok")
    seed.add(trace)
    await seed.flush()
    out = await load_trace(session_factory, trace.id)
    assert out["spans"] == []
    assert out["llm_calls"] == []
    assert out["trace"]["finished_at"] is None


async def test_load_trace_404(seed, session_factory):
    with pytest.raises(NotFoundError):
        await load_trace(session_factory, uuid.uuid4())


async def test_list_conversations_orders_and_summarises(seed, session_factory):
    from datetime import UTC, datetime

    trace = Trace(kind="ask", status="ok")
    seed.add(trace)
    await seed.flush()

    # Older conversation with a user + assistant pair → preview is the assistant content,
    # trace_id is the assistant message's trace, message_count is 2.
    older = Conversation(title="older", created_at=datetime(2026, 1, 1, tzinfo=UTC))
    seed.add(older)
    await seed.flush()
    seed.add_all([
        Message(conversation_id=older.id, role="user", content="q1",
                created_at=datetime(2026, 1, 1, tzinfo=UTC)),
        Message(conversation_id=older.id, role="assistant", content="a1", trace_id=trace.id,
                created_at=datetime(2026, 1, 1, tzinfo=UTC)),
    ])
    # Newer conversation with no messages → empty summary (count 0, no preview/trace).
    newer = Conversation(title="newer", created_at=datetime(2026, 2, 1, tzinfo=UTC))
    seed.add(newer)
    await seed.flush()

    out = await list_conversations(session_factory)
    by_id = {c["id"]: c for c in out["conversations"]}
    # Newest-first ordering.
    ids = [c["id"] for c in out["conversations"]]
    assert ids.index(str(newer.id)) < ids.index(str(older.id))

    older_out = by_id[str(older.id)]
    assert older_out["message_count"] == 2
    assert older_out["last_message_preview"] == "a1"
    assert older_out["trace_id"] == str(trace.id)
    assert older_out["title"] == "older"
    assert older_out["created_at"] is not None

    newer_out = by_id[str(newer.id)]
    assert newer_out["message_count"] == 0
    assert newer_out["last_message_preview"] is None
    assert newer_out["trace_id"] is None


async def test_list_conversations_truncates_preview(seed, session_factory):
    conv = Conversation(title="long")
    seed.add(conv)
    await seed.flush()
    seed.add(Message(conversation_id=conv.id, role="user", content="x" * 500))
    await seed.flush()

    out = await list_conversations(session_factory)
    row = next(c for c in out["conversations"] if c["id"] == str(conv.id))
    # Preview is clipped to the 140-char cap; no assistant message → trace_id None.
    assert len(row["last_message_preview"]) == 140
    assert row["trace_id"] is None
    assert row["message_count"] == 1


async def test_list_conversations_empty(session_factory):
    out = await list_conversations(session_factory)
    assert out == {"conversations": []}
