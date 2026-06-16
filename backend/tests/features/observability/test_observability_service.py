"""ObservabilityService dashboards + SSE stream against real Postgres (rolled back)."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

from app.adapters.orm import (
    Document,
    EvalResult,
    EvalRun,
    Fund,
    FundShareClass,
    LLMCall,
    MonthlyReturn,
    PipelineEvent,
    Span,
    Trace,
)
from app.features.observability.service import ObservabilityService

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _seed_pipeline_trace(seed) -> uuid.UUID:
    """A pipeline trace over one document with two stage spans + llm_calls."""
    doc = Document(name="Atlas.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    trace = Trace(kind="pipeline", ref_id=doc.id, status="ok")
    seed.add(trace)
    await seed.flush()
    classify = Span(trace_id=trace.id, name="classify", duration_ms=120, attrs={})
    extract = Span(trace_id=trace.id, name="extract", duration_ms=900, attrs={})
    seed.add_all([classify, extract])
    await seed.flush()
    seed.add_all([
        LLMCall(span_id=classify.id, purpose="classify", model="gpt-5.4-nano",
                input_tokens=500, output_tokens=20, cost_usd=0.002, latency_ms=110),
        LLMCall(span_id=extract.id, purpose="extract", model="gpt-5.4",
                input_tokens=4000, output_tokens=300, cost_usd=0.05, latency_ms=850),
    ])
    await seed.flush()
    return doc.id


async def test_pipeline_endpoint(seed, session_factory):
    doc_id = await _seed_pipeline_trace(seed)
    # Monthly returns to drive auto_verified_pct: 3 verified of 4.
    fund = Fund(canonical_name="Atlas", strategy="Global Macro")
    seed.add(fund)
    await seed.flush()
    sc = FundShareClass(fund_id=fund.id, share_class="I", currency="USD")
    seed.add(sc)
    await seed.flush()
    seed.add_all([
        MonthlyReturn(share_class_id=sc.id, year=2025, month=m, return_decimal=0.01,
                      status="verified" if m < 4 else "flagged", source_document_id=doc_id)
        for m in range(1, 5)
    ])
    await seed.flush()

    out = await ObservabilityService(session_factory).pipeline()

    assert out["documents"]["ready"] == 1
    assert out["auto_verified_pct"] == 75.0
    # cost_per_doc joins traces->spans->llm_calls.
    assert len(out["cost_per_doc"]) == 1
    row = out["cost_per_doc"][0]
    assert row["document_id"] == str(doc_id)
    assert row["name"] == "Atlas.pdf"
    assert abs(row["cost_usd"] - 0.052) < 1e-9
    assert row["duration_ms"] == 1020
    # stage_p95 over spans grouped by name; with one value per stage p95 == that value.
    p95 = {s["stage"]: s["p95"] for s in out["stage_p95_ms"]}
    assert p95 == {"classify": 120.0, "extract": 900.0}


async def test_pipeline_auto_verified_pct_excludes_superseded(seed, session_factory):
    """R4-F7: the auto-verified headline counts LIVE rows only (superseded_by IS NULL).

    A re-extraction that fixed a flagged value supersedes the old flagged row with a new verified
    one. The live view is 100% verified; including the retired flagged row would wrongly report
    50%. The headline must match the live data the user sees.
    """
    doc_id = await _seed_pipeline_trace(seed)
    fund = Fund(canonical_name="Atlas", strategy="Global Macro")
    seed.add(fund)
    await seed.flush()
    sc = FundShareClass(fund_id=fund.id, share_class="I", currency="USD")
    seed.add(sc)
    await seed.flush()
    live = MonthlyReturn(share_class_id=sc.id, year=2025, month=1, return_decimal=0.01,
                         status="verified", source_document_id=doc_id)
    seed.add(live)
    await seed.flush()
    # The old flagged row, now retired (superseded by the live verified row).
    seed.add(MonthlyReturn(share_class_id=sc.id, year=2025, month=1, return_decimal=0.09,
                           status="flagged", source_document_id=doc_id, superseded_by=live.id))
    await seed.flush()

    out = await ObservabilityService(session_factory).pipeline()
    assert out["auto_verified_pct"] == 100.0  # retired flagged row excluded


async def test_pipeline_endpoint_empty(seed, session_factory):
    # No documents / returns → zero pct, empty lists.
    out = await ObservabilityService(session_factory).pipeline()
    assert out["auto_verified_pct"] == 0.0
    assert out["cost_per_doc"] == []
    assert out["stage_p95_ms"] == []
    assert out["documents"] == {}


async def test_llm_endpoint(seed, session_factory):
    await _seed_pipeline_trace(seed)
    out = await ObservabilityService(session_factory).llm()

    assert out["totals"]["calls"] == 2
    assert abs(out["totals"]["cost_usd"] - 0.052) < 1e-9
    assert out["totals"]["input_tokens"] == 4500
    assert out["totals"]["output_tokens"] == 320
    # cost_per_day grouped by day+model.
    models = {r["model"] for r in out["cost_per_day"]}
    assert models == {"gpt-5.4", "gpt-5.4-nano"}
    for r in out["cost_per_day"]:
        assert "day" in r and len(r["day"]) == 10  # ISO date


async def test_llm_endpoint_empty(seed, session_factory):
    out = await ObservabilityService(session_factory).llm()
    assert out["cost_per_day"] == []
    assert out["totals"] == {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0, "calls": 0}


async def test_evals_endpoint(seed, session_factory):
    run = EvalRun(suite="golden", model="gpt-5.4", scores={"f1": 0.92},
                  started_at=datetime.now(UTC))
    seed.add(run)
    await seed.flush()
    seed.add_all([
        EvalResult(run_id=run.id, field="return", expected={}, got={}, comparator="exact", passed=True),
        EvalResult(run_id=run.id, field="fee", expected={}, got={}, comparator="exact", passed=True),
        EvalResult(run_id=run.id, field="aum", expected={}, got={}, comparator="exact", passed=False),
    ])
    await seed.flush()

    out = await ObservabilityService(session_factory).evals()
    assert len(out["eval_runs"]) == 1
    r = out["eval_runs"][0]
    assert r["suite"] == "golden"
    assert r["model"] == "gpt-5.4"
    assert r["scores"] == {"f1": 0.92}
    assert r["results"] == {"total": 3, "passed": 2, "failed": 1}


async def test_evals_endpoint_run_without_results(seed, session_factory):
    # A run with no eval_results yields a zeroed summary (covers the .get() default branch).
    run = EvalRun(suite="smoke", model=None, scores={}, started_at=datetime.now(UTC))
    seed.add(run)
    await seed.flush()
    out = await ObservabilityService(session_factory).evals()
    assert out["eval_runs"][0]["results"] == {"total": 0, "passed": 0, "failed": 0}
    assert out["eval_runs"][0]["model"] is None


# ── SSE stream ────────────────────────────────────────────────────────────────
async def _event(seed, document_id: uuid.UUID, stage: str) -> int:
    ev = PipelineEvent(document_id=document_id, stage=stage, status="started", detail={"k": 1},
                       at=datetime.now(UTC))
    seed.add(ev)
    await seed.flush()
    return ev.id


async def test_stream_bounded_with_preinserted_rows(seed, session_factory):
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    a = await _event(seed, doc.id, "classify")
    b = await _event(seed, doc.id, "extract")

    service = ObservabilityService(session_factory, poll_interval=0.0, max_iterations=3)
    collected = [ev async for ev in service.stream_events(document_id=None, after_id=0)]

    # iteration 1 yields both rows (in id order); iterations 2 & 3 find nothing → heartbeats.
    data_events = [e for e in collected if "data" in e]
    heartbeats = [e for e in collected if "comment" in e]
    assert len(data_events) == 2
    assert len(heartbeats) == 2
    ids = [json.loads(e["data"])["id"] for e in data_events]
    assert ids == [a, b]
    assert all(e["event"] == "pipeline" for e in data_events)


async def test_stream_picks_up_new_rows_and_filters_after_id(seed, session_factory):
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()

    service = ObservabilityService(session_factory, poll_interval=0.0, max_iterations=3)
    gen = service.stream_events(document_id=None, after_id=0)

    a = await _event(seed, doc.id, "classify")
    first = await gen.__anext__()  # iteration 1 polls, finds A
    assert json.loads(first["data"])["id"] == a

    b = await _event(seed, doc.id, "extract")
    second = await gen.__anext__()  # iteration 2 polls, finds only B (after_id advanced past A)
    assert json.loads(second["data"])["id"] == b

    third = await gen.__anext__()  # iteration 3 polls, nothing new → heartbeat
    assert "comment" in third
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()


async def test_stream_filters_by_document_id(seed, session_factory):
    doc1 = Document(name="d1.pdf", mime_type="application/pdf", source="upload", status="ready")
    doc2 = Document(name="d2.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add_all([doc1, doc2])
    await seed.flush()
    await _event(seed, doc1.id, "classify")
    target = await _event(seed, doc2.id, "extract")
    await _event(seed, doc1.id, "verify")

    service = ObservabilityService(session_factory, poll_interval=0.0, max_iterations=1)
    collected = [ev async for ev in service.stream_events(document_id=doc2.id, after_id=0)]
    data_events = [e for e in collected if "data" in e]
    assert len(data_events) == 1
    assert json.loads(data_events[0]["data"])["id"] == target


async def test_stream_after_id_skips_old(seed, session_factory):
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    old = await _event(seed, doc.id, "classify")
    new = await _event(seed, doc.id, "extract")

    service = ObservabilityService(session_factory, poll_interval=0.0, max_iterations=1)
    collected = [
        ev async for ev in service.stream_events(document_id=None, after_id=old)
    ]
    data_events = [e for e in collected if "data" in e]
    assert len(data_events) == 1
    assert json.loads(data_events[0]["data"])["id"] == new


async def test_stream_empty_only_heartbeats(seed, session_factory):
    service = ObservabilityService(session_factory, poll_interval=0.0, max_iterations=2)
    collected = [ev async for ev in service.stream_events(document_id=None, after_id=0)]
    assert collected == [{"comment": "heartbeat"}, {"comment": "heartbeat"}]


async def test_stream_detail_and_timestamp_serialized(seed, session_factory):
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    at = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    ev = PipelineEvent(document_id=doc.id, stage="extract", status="finished",
                       detail={"rows": 12}, at=at)
    seed.add(ev)
    await seed.flush()

    service = ObservabilityService(session_factory, poll_interval=0.0, max_iterations=1)
    collected = [e async for e in service.stream_events(document_id=None, after_id=0)]
    payload = json.loads(next(e for e in collected if "data" in e)["data"])
    assert payload["detail"] == {"rows": 12}
    assert payload["status"] == "finished"
    assert payload["at"] == at.isoformat()
    assert payload["document_id"] == str(doc.id)
