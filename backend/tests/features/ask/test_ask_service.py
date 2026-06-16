"""AskService behaviour against real Postgres + a programmable FakeLLM.

Covers the happy path (grounded answer), SQL-error self-correction, guard rejection,
DDL/injection rejection, the two-error + exhausted-turns fallbacks, grounding edge cases
(qualified/unqualified ids, multi-table ambiguity, aggregates with no id, empty results,
documents.id → 'none'), conversation reuse, bad tool arguments, and the documented
statement_timeout guardrail.
"""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from app.adapters.orm import Conversation, LLMCall, Message, MessageClaim, Span, Trace
from app.adapters.protocols import ToolCall
from app.core.errors import ExternalServiceError
from app.features.ask.service import AskService
from tests.fakes import FakeLLM

pytestmark = pytest.mark.asyncio(loop_scope="session")

_BEST_JAN_SQL = (
    "SELECT mr.id, f.canonical_name, mr.return_decimal "
    "FROM monthly_returns mr "
    "JOIN fund_share_classes sc ON sc.id = mr.share_class_id "
    "JOIN funds f ON f.id = sc.fund_id "
    "WHERE mr.month = 1 AND mr.superseded_by IS NULL "
    "ORDER BY mr.return_decimal DESC"
)


async def _seed_returns(seed) -> dict[str, uuid.UUID]:
    from app.adapters.orm import Document, Fund, FundShareClass, MonthlyReturn

    doc = Document(name="Atlas.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    atlas = Fund(canonical_name="Atlas Global Macro", manager="Atlas", strategy="Global Macro")
    helios = Fund(canonical_name="Helios Equity", manager="Helios", strategy="Equity Long/Short")
    seed.add_all([atlas, helios])
    await seed.flush()
    atlas_sc = FundShareClass(fund_id=atlas.id, share_class="I", currency="USD")
    helios_sc = FundShareClass(fund_id=helios.id, share_class="A", currency="USD")
    seed.add_all([atlas_sc, helios_sc])
    await seed.flush()
    best = MonthlyReturn(
        share_class_id=atlas_sc.id, year=2025, month=1, return_decimal=0.0512,
        status="verified", source_document_id=doc.id,
    )
    seed.add_all([
        best,
        MonthlyReturn(
            share_class_id=helios_sc.id, year=2025, month=1, return_decimal=0.0210,
            status="verified", source_document_id=doc.id,
        ),
    ])
    await seed.flush()  # best.id is assigned here, so the supersede ref below is real
    seed.add(
        MonthlyReturn(  # superseded — must be excluded by superseded_by IS NULL
            share_class_id=atlas_sc.id, year=2023, month=1, return_decimal=0.9999,
            status="verified", source_document_id=doc.id, superseded_by=best.id,
        )
    )
    await seed.flush()
    return {"document_id": doc.id, "atlas_fund_id": atlas.id, "best_return_id": best.id}


async def test_happy_path_grounded(seed, session_factory, fake_llm: FakeLLM, settings):
    ids = await _seed_returns(seed)
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="c1", name="run_query", arguments=json.dumps({"sql": _BEST_JAN_SQL}))]
    )
    fake_llm.queue_tool_turn(text="Atlas Global Macro had the best January return at 5.12%.")

    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="Which fund had the best January return?", conversation_id=None)

    # Answer surface.
    assert "Atlas" in answer.text
    assert len(answer.sql_runs) == 1
    assert answer.sql_runs[0].ok is True
    assert answer.sql_runs[0].row_count == 2  # superseded row excluded
    assert answer.sql_runs[0].error is None

    # Persistence visible on the seed connection.
    convs = (await seed.execute(select(Conversation))).scalars().all()
    assert len(convs) == 1
    msgs = (
        await seed.execute(select(Message).where(Message.conversation_id == answer.conversation_id))
    ).scalars().all()
    roles = sorted(m.role for m in msgs)
    assert roles == ["assistant", "user"]
    assistant = next(m for m in msgs if m.role == "assistant")
    assert assistant.trace_id == answer.trace_id

    # Grounding: MessageClaims pointing at monthly_returns ids, including the best row.
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert claims
    assert all(c.ref_kind == "return" and c.status == "grounded" for c in claims)
    grounded_ids = {c.monthly_return_id for c in claims}
    assert ids["best_return_id"] in grounded_ids
    assert all(c.claim_text == answer.text[:300] for c in claims)

    # Trace + spans + llm_calls recorded.
    trace = await seed.get(Trace, answer.trace_id)
    assert trace is not None and trace.kind == "ask" and trace.status == "ok"
    spans = (
        await seed.execute(select(Span).where(Span.trace_id == answer.trace_id))
    ).scalars().all()
    # One memory_recall span (the standing-context lookup) + one ask_turn span per model turn.
    assert sorted(s.name for s in spans) == ["ask_turn", "ask_turn", "memory_recall"]
    recall_span = next(s for s in spans if s.name == "memory_recall")
    assert recall_span.attrs == {"recalled": 0}  # no memories seeded → empty recall
    n_calls = (
        await seed.execute(
            select(func.count())
            .select_from(LLMCall)
            .join(Span, Span.id == LLMCall.span_id)
            .where(Span.trace_id == answer.trace_id)
        )
    ).scalar_one()
    assert n_calls == 2
    assert all(
        c.purpose == "ask_turn"
        for c in (
            await seed.execute(
                select(LLMCall).join(Span, Span.id == LLMCall.span_id).where(Span.trace_id == answer.trace_id)
            )
        ).scalars().all()
    )


async def test_sql_error_then_fix(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # First a guard-rejected query (touches a non-allowlisted table), then a valid one, then text.
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="e1", name="run_query",
                             arguments=json.dumps({"sql": "SELECT * FROM pg_user"}))]
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="c2", name="run_query", arguments=json.dumps({"sql": _BEST_JAN_SQL}))]
    )
    fake_llm.queue_tool_turn(text="Atlas had the best January return.")

    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="best January?", conversation_id=None)

    assert len(answer.sql_runs) == 2
    assert answer.sql_runs[0].ok is False
    assert answer.sql_runs[0].error == "table_not_allowed"
    assert answer.sql_runs[1].ok is True
    assert "Atlas" in answer.text

    # The error was fed back as a tool output; the second turn saw an extra pair of input items.
    tool_turn_calls = [c for c in fake_llm.calls if c["kind"] == "tool_turn"]
    assert tool_turn_calls[0]["n_items"] == 1
    assert tool_turn_calls[1]["n_items"] == 3  # user + function_call + function_call_output
    assert tool_turn_calls[2]["n_items"] == 5


async def test_two_errors_then_text_fallback(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # Three consecutive guard rejections; loop breaks after the error budget, no successful query,
    # and no final text was ever produced → reliability fallback.
    for i in range(3):
        fake_llm.queue_tool_turn(
            tool_calls=[ToolCall(call_id=f"x{i}", name="run_query",
                                 arguments=json.dumps({"sql": "DROP TABLE funds"}))]
        )
    # Extra turns queued but should be unused once the loop breaks.
    fake_llm.queue_tool_turn(text="unused")

    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="nuke it", conversation_id=None)

    assert answer.text == "I couldn't answer that reliably."
    assert all(not r.ok for r in answer.sql_runs)
    assert len(answer.sql_runs) == 3  # broke after exceeding the 2-error budget
    # Unverified 'none' claim recorded.
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert len(claims) == 1
    assert claims[0].ref_kind == "none" and claims[0].status == "unverified"
    # Trace marked not-ok (no successful query).
    trace = await seed.get(Trace, answer.trace_id)
    assert trace.status == "error"


async def test_failed_tool_turn_records_error_llm_call(
    seed, session_factory, fake_llm: FakeLLM, settings, monkeypatch
):
    """A raised tool_turn records an error-status llm_call (committed) + an error trace, then
    propagates — so a failed model call is never invisible in the ⓘ drawer."""
    await _seed_returns(seed)

    async def _boom(*, system, input_items, tools, model, effort=None):
        raise ExternalServiceError("openai 503")

    monkeypatch.setattr(fake_llm, "tool_turn", _boom)
    service = AskService(session_factory, fake_llm, settings)

    with pytest.raises(ExternalServiceError):
        await service.answer(question="boom?", conversation_id=None)

    # The error llm_call persisted (savepoint released) and is visible on the seed connection.
    calls = (await seed.execute(select(LLMCall).where(LLMCall.purpose == "ask_turn"))).scalars().all()
    assert len(calls) == 1
    assert calls[0].status == "error"
    assert "ExternalServiceError" in calls[0].error
    assert calls[0].model == settings.model_agent
    assert calls[0].cost_usd == 0 and calls[0].input_tokens == 0
    # The trace is finished as error (committed before propagating).
    traces = (await seed.execute(select(Trace).where(Trace.kind == "ask"))).scalars().all()
    assert len(traces) == 1 and traces[0].status == "error"


async def test_ddl_injection_rejected(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="i1", name="run_query",
                             arguments=json.dumps({"sql": "SELECT 1; DROP TABLE funds"}))]
    )
    fake_llm.queue_tool_turn(text="done")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="inject", conversation_id=None)

    assert answer.sql_runs[0].ok is False
    assert answer.sql_runs[0].error == "multiple_statements"


async def test_exhausted_turns_fallback(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # Six successful-but-textless turns: the loop hits _MAX_TURNS without a final answer.
    for i in range(6):
        fake_llm.queue_tool_turn(
            tool_calls=[ToolCall(call_id=f"t{i}", name="run_query",
                                 arguments=json.dumps({"sql": _BEST_JAN_SQL}))]
        )
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="loop forever", conversation_id=None)

    assert answer.text == "I couldn't answer that reliably."
    assert len(answer.sql_runs) == 6
    assert all(r.ok for r in answer.sql_runs)
    # Even on fallback, the last successful query grounds the (fallback) claim.
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert claims and all(c.ref_kind == "return" for c in claims)
    # Six ask_turn spans + one memory_recall span recorded.
    n_spans = (
        await seed.execute(select(func.count()).select_from(Span).where(Span.trace_id == answer.trace_id))
    ).scalar_one()
    assert n_spans == 7


async def test_ungroundable_id_records_none_claim(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # Selecting documents.id is a valid query but not a groundable kind → 'none'/'unverified'.
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="d1", name="run_query",
                             arguments=json.dumps({"sql": "SELECT d.id, d.name FROM documents d"}))]
    )
    fake_llm.queue_tool_turn(text="There is one document.")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="how many docs", conversation_id=None)

    assert answer.sql_runs[0].ok is True
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert len(claims) == 1
    assert claims[0].ref_kind == "none" and claims[0].status == "unverified"


async def test_fund_fact_grounding(seed, session_factory, fake_llm: FakeLLM, settings):
    from app.adapters.orm import Document, Fund, FundFact

    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    fund = Fund(canonical_name="Atlas", strategy="Global Macro")
    seed.add(fund)
    await seed.flush()
    fact = FundFact(fund_id=fund.id, key="management_fee_pct", value_numeric=0.0175,
                    status="verified", source_document_id=doc.id)
    seed.add(fact)
    await seed.flush()

    ff_sql = "SELECT ff.id, ff.value_numeric FROM fund_facts ff"
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="f1", name="run_query", arguments=json.dumps({"sql": ff_sql}))]
    )
    fake_llm.queue_tool_turn(text="The management fee is 1.75%.")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="fee?", conversation_id=None)

    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert claims and all(c.ref_kind == "fact" and c.status == "grounded" for c in claims)
    assert claims[0].fund_fact_id == fact.id


async def test_conversation_reuse_and_unknown_id(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # Turn 1: create a fresh conversation.
    fake_llm.queue_tool_turn(text="first answer")
    service = AskService(session_factory, fake_llm, settings)
    a1 = await service.answer(question="q1", conversation_id=None)

    # Turn 2: reuse that conversation id → same conversation, more messages.
    fake_llm.queue_tool_turn(text="second answer")
    a2 = await service.answer(question="q2", conversation_id=a1.conversation_id)
    assert a2.conversation_id == a1.conversation_id

    msgs = (
        await seed.execute(select(Message).where(Message.conversation_id == a1.conversation_id))
    ).scalars().all()
    assert len(msgs) == 4  # 2 user + 2 assistant

    # An unknown conversation id is treated as "start fresh" (creates a new conversation).
    fake_llm.queue_tool_turn(text="third answer")
    a3 = await service.answer(question="q3", conversation_id=uuid.uuid4())
    assert a3.conversation_id != a1.conversation_id


async def test_bad_tool_arguments(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # Non-JSON arguments and a missing 'sql' key both surface as failed SqlRuns.
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="b1", name="run_query", arguments="not json")]
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="b2", name="run_query", arguments=json.dumps({"notsql": 1}))]
    )
    fake_llm.queue_tool_turn(text="couldn't run those")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="garbage", conversation_id=None)

    assert len(answer.sql_runs) == 2
    assert answer.sql_runs[0].ok is False and "invalid tool arguments" in answer.sql_runs[0].error
    assert answer.sql_runs[1].ok is False and "missing 'sql'" in answer.sql_runs[1].error


async def test_empty_result_no_grounding(seed, session_factory, fake_llm: FakeLLM, settings):
    await _seed_returns(seed)
    # Valid groundable query that returns zero rows → no grounding ids → 'none' claim.
    sql = (
        "SELECT mr.id FROM monthly_returns mr "
        "WHERE mr.month = 7 AND mr.superseded_by IS NULL"
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="z1", name="run_query", arguments=json.dumps({"sql": sql}))]
    )
    fake_llm.queue_tool_turn(text="No July returns found.")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="july?", conversation_id=None)

    assert answer.sql_runs[0].ok is True and answer.sql_runs[0].row_count == 0
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert len(claims) == 1 and claims[0].ref_kind == "none"


async def test_unqualified_id_single_table_grounds(seed, session_factory, fake_llm: FakeLLM, settings):
    # Unqualified `id` with a single source table resolves to that table for grounding.
    ids = await _seed_returns(seed)
    sql = "SELECT id FROM monthly_returns mr WHERE mr.month = 1 AND mr.superseded_by IS NULL"
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="u1", name="run_query", arguments=json.dumps({"sql": sql}))]
    )
    fake_llm.queue_tool_turn(text="Two January returns are current.")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="ids?", conversation_id=None)

    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert claims and all(c.ref_kind == "return" and c.status == "grounded" for c in claims)
    assert ids["best_return_id"] in {c.monthly_return_id for c in claims}


async def test_unqualified_id_multiple_tables_not_grounded(
    seed, session_factory, fake_llm: FakeLLM, settings
):
    # Unqualified `id` with >1 table ref (here a CTE join) is ambiguous to resolve → no grounding.
    await _seed_returns(seed)
    sql = (
        "WITH x AS (SELECT 1 AS y) "
        "SELECT id FROM monthly_returns mr JOIN x ON true "
        "WHERE mr.superseded_by IS NULL"
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="m1", name="run_query", arguments=json.dumps({"sql": sql}))]
    )
    fake_llm.queue_tool_turn(text="ambiguous ids")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="ambig", conversation_id=None)

    assert answer.sql_runs[0].ok is True
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert len(claims) == 1 and claims[0].ref_kind == "none"


async def test_aggregate_no_id_column(seed, session_factory, fake_llm: FakeLLM, settings):
    # A successful aggregate query with NO `id` column → no grounding ('id' not in columns).
    await _seed_returns(seed)
    sql = (
        "SELECT avg(mr.return_decimal) AS avg_ret FROM monthly_returns mr "
        "WHERE mr.superseded_by IS NULL"
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="g1", name="run_query", arguments=json.dumps({"sql": sql}))]
    )
    fake_llm.queue_tool_turn(text="The average monthly return is about 3.4%.")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="avg?", conversation_id=None)

    assert answer.sql_runs[0].ok is True and answer.sql_runs[0].row_count == 1
    claims = (
        await seed.execute(select(MessageClaim).where(MessageClaim.message_id == answer.message_id))
    ).scalars().all()
    assert len(claims) == 1 and claims[0].ref_kind == "none"


async def test_date_column_jsonable(seed, session_factory, fake_llm: FakeLLM, settings):
    # Selecting a timestamp/date column exercises the iso-format branch of _jsonable.
    await _seed_returns(seed)
    sql = (
        "SELECT mr.id, mr.created_at FROM monthly_returns mr "
        "WHERE mr.superseded_by IS NULL ORDER BY mr.created_at LIMIT 1"
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="dt1", name="run_query", arguments=json.dumps({"sql": sql}))]
    )
    fake_llm.queue_tool_turn(text="Here is the earliest row.")
    service = AskService(session_factory, fake_llm, settings)
    answer = await service.answer(question="dates", conversation_id=None)
    assert answer.sql_runs[0].ok is True and answer.sql_runs[0].row_count == 1


@pytest.mark.skip(
    reason="Documents the statement_timeout guardrail. Each run_query runs under "
    "`SET LOCAL statement_timeout='5s'` in its own tx, so a query like "
    "`SELECT pg_sleep(10)` would raise QueryCanceled and surface as a failed SqlRun. "
    "Skipped: pg_sleep is blocked by sqlguard's function blocklist anyway, and a real "
    "5s+ wait is too slow for CI — the timeout is asserted by inspection of _execute."
)
async def test_statement_timeout_documented(seed, session_factory, fake_llm: FakeLLM, settings):
    pass  # pragma: no cover
