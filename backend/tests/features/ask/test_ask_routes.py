"""Ask HTTP routes over ASGITransport, DI overridden to fakes + the test session factory.

These are integration checks that the wired HTTP surface delegates correctly; the read-model
query logic itself is covered directly in test_read_models.py.
"""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.adapters.orm import Conversation, Message
from app.adapters.protocols import ToolCall
from app.features.ask.routes import router
from tests.fakes import FakeLLM
from tests.features.conftest import make_client

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.ask.routes"
_SQL = (
    "SELECT mr.id, f.canonical_name, mr.return_decimal "
    "FROM monthly_returns mr "
    "JOIN fund_share_classes sc ON sc.id = mr.share_class_id "
    "JOIN funds f ON f.id = sc.fund_id "
    "WHERE mr.month = 1 AND mr.superseded_by IS NULL ORDER BY mr.return_decimal DESC"
)


async def _seed(seed) -> uuid.UUID:
    from app.adapters.orm import Document, Fund, FundShareClass, MonthlyReturn

    doc = Document(name="Atlas.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    fund = Fund(canonical_name="Atlas Global Macro", strategy="Global Macro")
    seed.add(fund)
    await seed.flush()
    sc = FundShareClass(fund_id=fund.id, share_class="I", currency="USD")
    seed.add(sc)
    await seed.flush()
    mr = MonthlyReturn(share_class_id=sc.id, year=2025, month=1, return_decimal=0.0512,
                       status="verified", source_document_id=doc.id)
    seed.add(mr)
    await seed.flush()
    return mr.id


async def test_post_ask_then_get_conversation_and_trace(
    seed, session_factory, fake_llm: FakeLLM, settings
):
    return_id = await _seed(seed)
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="c1", name="run_query", arguments=json.dumps({"sql": _SQL}))]
    )
    fake_llm.queue_tool_turn(text="Atlas had the best January return at 5.12%.")

    async with make_client(
        MODULE, router, session_factory=session_factory, llm=fake_llm, settings=settings
    ) as client:
        resp = await client.post("/api/ask", json={"question": "best January?"})
        assert resp.status_code == 200
        body = resp.json()
        assert "Atlas" in body["text"]
        assert body["sql_runs"][0]["ok"] is True
        assert body["sql_runs"][0]["row_count"] == 1

        conv_list = await client.get("/api/conversations")
        assert conv_list.status_code == 200
        listed = conv_list.json()["conversations"]
        entry = next(c for c in listed if c["id"] == body["conversation_id"])
        assert entry["message_count"] == 2
        assert entry["trace_id"] == body["trace_id"]
        assert entry["last_message_preview"] is not None

        conv = await client.get(f"/api/conversations/{body['conversation_id']}")
        assert conv.status_code == 200
        cbody = conv.json()
        assert [m["role"] for m in cbody["messages"]] == ["user", "assistant"]
        assistant = next(m for m in cbody["messages"] if m["role"] == "assistant")
        assert assistant["claims"][0]["ref_kind"] == "return"
        assert assistant["claims"][0]["monthly_return_id"] == str(return_id)
        assert any(m["id"] == body["message_id"] for m in cbody["messages"])

        trace = await client.get(f"/api/traces/{body['trace_id']}")
        assert trace.status_code == 200
        tbody = trace.json()
        assert tbody["trace"]["kind"] == "ask"
        assert tbody["trace"]["id"] == body["trace_id"]
        # One memory_recall span (standing-context lookup) + one ask_turn span per model turn.
        assert len(tbody["spans"]) == 3
        assert sorted(s["name"] for s in tbody["spans"]) == ["ask_turn", "ask_turn", "memory_recall"]
        assert len(tbody["llm_calls"]) == 2  # only ask_turn spans record an llm_call

    assert len((await seed.execute(select(Conversation))).scalars().all()) == 1
    assert len((await seed.execute(select(Message))).scalars().all()) == 2


async def test_get_conversation_404(seed, session_factory):
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get(f"/api/conversations/{uuid.uuid4()}")
        assert resp.status_code == 404
        assert resp.json()["code"] == "not_found"


async def test_get_trace_404(seed, session_factory):
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get(f"/api/traces/{uuid.uuid4()}")
        assert resp.status_code == 404
        assert resp.json()["code"] == "not_found"
