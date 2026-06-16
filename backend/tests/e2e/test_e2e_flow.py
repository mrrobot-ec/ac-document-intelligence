"""End-to-end flow: upload -> pipeline -> facts -> ask -> observability -> review -> search.

REAL: FastAPI app (app.api.create_app), DI container, PipelineService, AskService,
observability/review/search SQL, the Postgres DB (rolled-back per test), the genuine
PDF bytes + text layer, and all verification math.

FAKE (the two boundary seams only): OpenAI (FakeLLM, queued to return manifest-matched
extractions and a real-SQL tool turn) and Google Drive (FakeDrive).

The whole flow runs inside ONE rolled-back transaction (the conftest ``bound`` pattern)
so step 2's persisted rows are visible to steps 3-5. The queue worker is not running
in-test, so the pipeline PROCESS function is invoked directly (built from the same
container providers the worker would use).
"""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.adapters.orm import (
    DocChunk,
    Document,
    Fund,
    FundAlias,
    FundFact,
    FundShareClass,
    LLMCall,
    MonthlyReturn,
    Span,
    Trace,
)
from app.adapters.protocols import ToolCall
from app.features.pipeline.service import PipelineService
from tests.e2e import helpers
from tests.fakes import FakeLLM

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _build_pipeline(container) -> PipelineService:
    """Construct the REAL PipelineService exactly as tasks._build_service would,
    but from the (overridden) e2e container — so llm/drive are fakes, the rest real."""
    return PipelineService(
        session_factory=container.session_factory(),
        llm=container.llm(),
        blobs=container.blobs(),
        settings=container.settings(),
        clock=container.clock(),
    )


async def test_full_flow(e2e_app, e2e_client, seed, fake_llm: FakeLLM):
    """Steps 1-5 of the mission, in one transaction."""
    container = e2e_app.state.container
    doc = helpers.load_manifest_doc()
    pdf = helpers.pdf_bytes()
    expected_cells = helpers.expected_return_count(doc)

    # ── STEP 1+2a: ingestion upload through the genuine IngestionService ─────────
    # The ingestion service enqueues via the procrastinate helper; with no worker
    # running that defer would need an open connector. We pass the documented
    # ``enqueue`` seam (a recorder) and drive the pipeline ourselves right after,
    # exactly mirroring what the worker does (record the id, then process it).
    enqueued: list[uuid.UUID] = []

    from app.features.ingestion.service import IngestionService

    ingestion = IngestionService(
        session_factory=container.session_factory(),
        drive=container.drive(),
        blobs=container.blobs(),
        clock=container.clock(),
        settings=container.settings(),
        enqueue=lambda doc_id: _record_enqueue(enqueued, doc_id),
    )
    document_id = await ingestion.upload(data=pdf, name=helpers.TARGET_FILE, mime="application/pdf")

    assert enqueued == [document_id], "upload should enqueue exactly the new document"

    # The uploaded row exists and is 'downloaded' with a download pipeline_event.
    created = await seed.get(Document, document_id)
    assert created is not None
    assert created.status == "downloaded"
    assert created.source == "upload"

    # Queue the manifest-matched extractions so verification PASSES.
    helpers.queue_factsheet(fake_llm, doc, votes=container.settings().grid_votes)

    # ── STEP 2b: invoke the REAL pipeline PROCESS function directly ──────────────
    pipeline = _build_pipeline(container)
    await pipeline.process_document(document_id)

    # ---- assert: document ready ----
    processed = await seed.get(Document, document_id)
    await seed.refresh(processed)
    assert processed.status == "ready", f"expected ready, got {processed.status} err={processed.error}"
    assert processed.doc_type == "factsheet"

    # ---- assert: monthly_returns verified with correct decimals ----
    returns = (
        await seed.execute(
            select(MonthlyReturn).where(MonthlyReturn.source_document_id == document_id)
        )
    ).scalars().all()
    assert len(returns) == expected_cells, f"expected {expected_cells} returns, got {len(returns)}"
    statuses = {r.status for r in returns}
    assert statuses == {"verified"}, f"all returns should verify; saw {statuses}"
    # spot-check a few exact decimal values against the manifest
    by_ym = {(r.year, r.month): float(r.return_decimal) for r in returns}
    assert by_ym[(2022, 12)] == pytest.approx(0.0639)
    assert by_ym[(2026, 5)] == pytest.approx(0.0464)
    assert by_ym[(2024, 1)] == pytest.approx(-0.0541)
    est = next(r for r in returns if (r.year, r.month) == (2026, 5))
    assert est.is_estimate is True, "May 2026 cell is the estimate cell"

    # ---- assert: fund + share_class + alias created ----
    fund = (await seed.execute(select(Fund))).scalars().one()
    assert "Atlas" in fund.canonical_name
    sc = (
        await seed.execute(select(FundShareClass).where(FundShareClass.fund_id == fund.id))
    ).scalars().one()
    assert sc.share_class == "Class A"
    assert sc.currency == "USD"
    alias = (await seed.execute(select(FundAlias).where(FundAlias.fund_id == fund.id))).scalars().one()
    assert alias.alias == doc["fund"]

    # ---- assert: fund_facts persisted + verified ----
    facts = (await seed.execute(select(FundFact).where(FundFact.fund_id == fund.id))).scalars().all()
    fact_keys = {f.key for f in facts}
    assert "management_fee_pct" in fact_keys
    mgmt = next(f for f in facts if f.key == "management_fee_pct")
    assert float(mgmt.value_numeric) == pytest.approx(0.0175)
    assert mgmt.status == "verified"

    # ---- assert: traces/spans/llm_calls written ----
    trace = (
        await seed.execute(select(Trace).where(Trace.kind == "pipeline", Trace.ref_id == document_id))
    ).scalars().one()
    assert trace.status == "ok"
    spans = (await seed.execute(select(Span).where(Span.trace_id == trace.id))).scalars().all()
    span_names = {s.name for s in spans}
    assert {"chunk_embed", "classify", "extract", "resolve"}.issubset(span_names)
    span_ids = [s.id for s in spans]
    llm_calls = (
        await seed.execute(select(LLMCall).where(LLMCall.span_id.in_(span_ids)))
    ).scalars().all()
    purposes = {c.purpose for c in llm_calls}
    assert {"classify", "extract_identity", "extract_stats", "extract_grid"}.issubset(purposes)
    assert any(float(c.cost_usd) > 0 for c in llm_calls), "llm_calls must record cost"

    # ---- assert: doc_chunks with embeddings ----
    chunks = (
        await seed.execute(select(DocChunk).where(DocChunk.document_id == document_id))
    ).scalars().all()
    assert len(chunks) >= 1
    assert all(c.embedding is not None for c in chunks), "every chunk should be embedded"
    assert len(list(chunks[0].embedding)) == 1536

    # ── STEP 3: POST /api/ask with a real-SQL tool turn, then a final text turn ──
    best_sql = (
        "SELECT mr.id, f.canonical_name, mr.year, mr.month, mr.return_decimal "
        "FROM monthly_returns mr "
        "JOIN fund_share_classes sc ON sc.id = mr.share_class_id "
        "JOIN funds f ON f.id = sc.fund_id "
        "WHERE mr.superseded_by IS NULL AND mr.status = 'verified' "
        "ORDER BY mr.return_decimal DESC LIMIT 5"
    )
    fake_llm.queue_tool_turn(
        tool_calls=[ToolCall(call_id="c1", name="run_query", arguments=json.dumps({"sql": best_sql}))]
    )
    fake_llm.queue_tool_turn(
        text="The strongest month was Atlas Global Opportunities Fund Ltd in December 2022 at 6.39%."
    )

    resp = await e2e_client.post("/api/ask", json={"question": "What was the single best monthly return?"})
    assert resp.status_code == 200, resp.text
    ask_body = resp.json()
    assert "Atlas" in ask_body["text"]
    assert ask_body["sql_runs"][0]["ok"] is True
    assert ask_body["sql_runs"][0]["row_count"] == 5, "SQL ran against real data and returned rows"
    trace_id = ask_body["trace_id"]
    conversation_id = ask_body["conversation_id"]

    # ---- assert: MessageClaims are grounded to real monthly_return ids ----
    conv = await e2e_client.get(f"/api/conversations/{conversation_id}")
    assert conv.status_code == 200
    cbody = conv.json()
    assistant = next(m for m in cbody["messages"] if m["role"] == "assistant")
    assert assistant["claims"], "assistant message must carry grounding claims"
    grounded = [c for c in assistant["claims"] if c["status"] == "grounded"]
    assert grounded, "claims should be grounded (not unverified)"
    assert all(c["ref_kind"] == "return" for c in grounded)
    grounded_ids = {c["monthly_return_id"] for c in grounded}
    real_ids = {str(r.id) for r in returns}
    assert grounded_ids <= real_ids, "every grounded id must be a real monthly_returns row"
    # the top row (best return = 2022-12 = 0.0639) must be among the grounded ids
    top = next(r for r in returns if (r.year, r.month) == (2022, 12))
    assert str(top.id) in grounded_ids

    # ---- assert: GET /api/traces/{trace_id} returns nested ⓘ payload ----
    trace_resp = await e2e_client.get(f"/api/traces/{trace_id}")
    assert trace_resp.status_code == 200
    tbody = trace_resp.json()
    assert tbody["trace"]["kind"] == "ask"
    assert tbody["trace"]["id"] == trace_id
    # One memory_recall span (standing-context lookup) + two ask_turn spans (tool turn + final
    # text). Only the ask_turn spans record an llm_call; memory_recall wraps the embed-only recall.
    assert sorted(s["name"] for s in tbody["spans"]) == ["ask_turn", "ask_turn", "memory_recall"]
    assert len(tbody["llm_calls"]) == 2

    # ── STEP 4: observability dashboards reflect step-2 real numbers (not zeros) ──
    pipe = await e2e_client.get("/api/observability/pipeline")
    assert pipe.status_code == 200
    pbody = pipe.json()
    assert pbody["documents"].get("ready", 0) >= 1
    assert pbody["auto_verified_pct"] == pytest.approx(100.0), "all returns verified"
    cost_doc = next(c for c in pbody["cost_per_doc"] if c["document_id"] == str(document_id))
    assert cost_doc["cost_usd"] > 0, "pipeline cost must be non-zero"
    assert cost_doc["duration_ms"] >= 0
    assert pbody["stage_p95_ms"], "stage latencies present"

    obs_llm = await e2e_client.get("/api/observability/llm")
    assert obs_llm.status_code == 200
    lbody = obs_llm.json()
    assert lbody["totals"]["cost_usd"] > 0
    assert lbody["totals"]["calls"] >= len(llm_calls)
    assert lbody["totals"]["input_tokens"] > 0
    assert lbody["cost_per_day"], "per-day cost rows present"

    # ── STEP 5: review queue + search show real results ──────────────────────────
    review = await e2e_client.get("/api/review")
    assert review.status_code == 200
    rbody = review.json()
    # Happy-path doc verifies cleanly -> no flagged field items expected.
    assert rbody["items"] == [], f"clean doc should leave the queue empty; saw {len(rbody['items'])}"

    review_stats = await e2e_client.get("/api/review/stats")
    assert review_stats.status_code == 200
    assert review_stats.json()["auto_verified_pct"] == pytest.approx(100.0)

    search = await e2e_client.get("/api/search", params={"q": "atlas"})
    assert search.status_code == 200
    sbody = search.json()
    fund_hits = [f for f in sbody["funds"] if "Atlas" in f["name"]]
    assert fund_hits, "search should find the Atlas fund"
    doc_hits = [d for d in sbody["documents"] if "atlas" in d["name"].lower()]
    assert doc_hits, "search should find the atlas document by name"
    # chunk FTS over the real embedded/extracted text
    assert any("atlas" in c["snippet"].lower() for c in sbody["chunks"]), "chunk FTS should hit 'atlas'"


def _record_enqueue(sink: list[uuid.UUID], doc_id: uuid.UUID):
    """Async no-op that records the enqueued id (stands in for the procrastinate defer)."""

    async def _inner() -> None:
        sink.append(doc_id)

    return _inner()
