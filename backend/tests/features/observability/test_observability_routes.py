"""Observability HTTP routes over ASGITransport, DI overridden to the test session factory."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.adapters.orm import Document, EvalRun, LLMCall, PipelineEvent, Span, Trace
from app.features.observability import routes as obs_routes
from app.features.observability.routes import router
from tests.features.conftest import make_client

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.observability.routes"


async def _seed_min(seed) -> uuid.UUID:
    doc = Document(name="Atlas.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    trace = Trace(kind="pipeline", ref_id=doc.id, status="ok")
    seed.add(trace)
    await seed.flush()
    span = Span(trace_id=trace.id, name="classify", duration_ms=120, attrs={})
    seed.add(span)
    await seed.flush()
    seed.add(LLMCall(span_id=span.id, purpose="classify", model="gpt-5.4-nano",
                     input_tokens=500, output_tokens=20, cost_usd=0.002, latency_ms=110))
    seed.add(EvalRun(suite="golden", model="gpt-5.4", scores={"f1": 0.9}, started_at=datetime.now(UTC)))
    await seed.flush()
    return doc.id


async def test_dashboard_endpoints(seed, session_factory):
    doc_id = await _seed_min(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        pipeline = await client.get("/api/observability/pipeline")
        assert pipeline.status_code == 200
        assert pipeline.json()["cost_per_doc"][0]["document_id"] == str(doc_id)

        llm = await client.get("/api/observability/llm")
        assert llm.status_code == 200
        assert llm.json()["totals"]["calls"] == 1

        evals = await client.get("/api/observability/evals")
        assert evals.status_code == 200
        assert evals.json()["eval_runs"][0]["suite"] == "golden"


async def test_events_stream_endpoint(seed, session_factory):
    """Drive the SSE route function directly: it returns an EventSourceResponse whose generator
    emits our pipeline event. We consume a bounded prefix of the (production-infinite) stream and
    close it, so the test always terminates. The session factory is passed explicitly (its
    Depends default is only used under real HTTP), and the route body is line-traced.
    """
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    ev = PipelineEvent(document_id=doc.id, stage="classify", status="started", detail={},
                       at=datetime.now(UTC))
    seed.add(ev)
    await seed.flush()

    response = await obs_routes.events_stream(
        document_id=None, after_id=0, session_factory=session_factory
    )
    assert response.media_type == "text/event-stream"

    collected: list[dict] = []
    iterator = response.body_iterator
    try:
        async for chunk in iterator:
            collected.append(chunk)
            if "data" in chunk:
                break
    finally:
        await iterator.aclose()

    assert any("data" in c and "classify" in c["data"] for c in collected)
