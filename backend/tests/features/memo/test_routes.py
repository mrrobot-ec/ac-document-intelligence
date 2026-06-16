"""Memo routes over ASGITransport: the SSE generate endpoint + the read endpoints, with the
container's llm + session_factory overridden by the FakeLLM / test factory.

The SSE test drives the route function directly (its EventSourceResponse generator), collecting a
bounded prefix and asserting we see ``section`` then ``done`` events — the "watch it build" demo.
"""
from __future__ import annotations

import json
import uuid

import pytest

from app.api import create_app
from app.features.memo import routes as memo_routes
from app.features.memo.read_models import (
    BlockIn,
    ClaimIn,
    ClaimRefIn,
    ExcludedNotable,
    MemoSection,
    RankedShortlist,
    ShortlistEntry,
)
from app.features.memo.routes import router
from app.features.memo.service import SECTION_OUTLINE
from tests.features.conftest import make_client
from tests.features.memo.conftest import build_memo_fixture, make_memo_service

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.memo.routes"
_SECTION_NAMES = [name for name, _t in SECTION_OUTLINE]


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


async def _valid_shortlist(fx, session_factory) -> RankedShortlist:  # type: ignore[no-untyped-def]
    from app.features.mandates.service import MandatesService
    detail = await MandatesService(session_factory=session_factory).get(fx.mandate_id)
    entries: list[ShortlistEntry] = []
    excluded: list[ExcludedNotable] = []
    for r in detail.results:
        if r.passed and r.rank is not None:
            fact = fx.facts[r.fund_id].get("annualized_return")
            entries.append(ShortlistEntry(
                fund_id=str(r.fund_id), rank=r.rank, rationale=f"{r.name} ranks {r.rank}.",
                supporting_fact_ids=[str(fact.id)] if fact else []))
        else:
            excluded.append(ExcludedNotable(fund_id=str(r.fund_id), reason="failed a filter"))
    return RankedShortlist(shortlist=entries, excluded_notable=excluded)


def _good_section(fx, name: str) -> MemoSection:  # type: ignore[no-untyped-def]
    first_fund = next(iter(fx.funds))
    fund_id = fx.funds[first_fund]
    fact = fx.facts[fund_id]["annualized_return"]
    claims = [
        ClaimIn(claim_text=f"{first_fund} returned {_pct(float(fact.value))} annualized.",
                refs=[ClaimRefIn(ref_type="fact", fact_id=str(fact.id))]),
        ClaimIn(claim_text="The PM has a clean operational review.",
                refs=[ClaimRefIn(ref_type="field", fund_id=str(fund_id),
                                 field_key="qualitative_notes")]),
    ]
    return MemoSection(title=dict(SECTION_OUTLINE)[name],
                       blocks=[BlockIn(text=" ".join(c.claim_text for c in claims), claims=claims)])


async def _queue_full_memo(fx, session_factory, fake_llm) -> None:  # type: ignore[no-untyped-def]
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        fake_llm.queue(_good_section(fx, name))


# ── SSE generate ────────────────────────────────────────────────────────────────
async def test_generate_sse_streams_sections_then_done(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    await _queue_full_memo(fx, session_factory, fake_llm)
    svc = make_memo_service(session_factory, llm=fake_llm)

    response = await memo_routes.generate_memo(fx.mandate_id, svc=svc)
    assert response.media_type == "text/event-stream"

    collected: list[dict] = []
    iterator = response.body_iterator
    try:
        async for chunk in iterator:
            collected.append(chunk)
    finally:
        await iterator.aclose()

    events = [c for c in collected if "data" in c]
    assert events[0]["event"] == "section"
    assert events[-1]["event"] == "done"
    done_payload = json.loads(events[-1]["data"])
    assert done_payload["type"] == "done"
    assert done_payload["stats"]["verified"] >= 1


async def test_generate_sse_emits_error_event_on_failure(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    good = await _valid_shortlist(fx, session_factory)
    bad = good.model_copy(deep=True)
    bad.shortlist[0].fund_id = str(uuid.uuid4())  # nonexistent → 502 after retry
    fake_llm.queue(bad, bad.model_copy(deep=True))
    svc = make_memo_service(session_factory, llm=fake_llm)

    response = await memo_routes.generate_memo(fx.mandate_id, svc=svc)
    collected: list[dict] = []
    iterator = response.body_iterator
    try:
        async for chunk in iterator:
            collected.append(chunk)
    finally:
        await iterator.aclose()
    error_events = [c for c in collected if c.get("event") == "error"]
    assert error_events
    payload = json.loads(error_events[0]["data"])
    assert payload["code"] == "memo_generation_failed"


async def test_generate_sse_emits_error_event_on_non_apperror(seed, session_factory, fake_llm):
    """A non-AppError raised mid-generation (e.g. a DB InterfaceError) must surface as a clean
    terminal ``error`` event — never an abnormally-broken stream the browser reports as a generic
    "network error". Guards the broad ``except Exception`` branch in ``_event_source``."""
    svc = make_memo_service(session_factory, llm=fake_llm)

    async def boom(_mandate_id):  # type: ignore[no-untyped-def]
        raise RuntimeError("connection is closed")
        yield  # pragma: no cover - present only to make this an async generator

    svc.generate = boom  # type: ignore[method-assign]

    collected = [ev async for ev in memo_routes._event_source(svc, uuid.uuid4())]
    error_events = [c for c in collected if c.get("event") == "error"]
    assert error_events
    payload = json.loads(error_events[0]["data"])
    assert payload["code"] == "memo_generation_failed"


# ── read endpoints over HTTP ──────────────────────────────────────────────────
async def test_read_endpoints_over_http(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    await _queue_full_memo(fx, session_factory, fake_llm)
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    memo_id = events[-1]["memo_id"]

    async with make_client(MODULE, router, session_factory=session_factory, llm=fake_llm) as client:
        detail = await client.get(f"/api/memos/{memo_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["stats"]["total"] >= 1
        assert any(s["name"] == "data_appendix" for s in body["sections"])

        listing = await client.get("/api/memos", params={"mandate_id": str(fx.mandate_id)})
        assert listing.status_code == 200
        assert len(listing.json()["items"]) == 1

        listing_ds = await client.get("/api/memos", params={"dataset_id": str(fx.dataset_id)})
        assert memo_id in [i["memo_id"] for i in listing_ds.json()["items"]]

        md = await client.get(f"/api/memos/{memo_id}/markdown")
        assert md.status_code == 200
        assert md.headers["content-type"].startswith("text/markdown")
        assert "## Executive Summary" in md.text


async def test_get_memo_404_over_http(seed, session_factory, fake_llm):
    async with make_client(MODULE, router, session_factory=session_factory, llm=fake_llm) as client:
        r = await client.get(f"/api/memos/{uuid.uuid4()}")
        assert r.status_code == 404


# ── OpenAPI ────────────────────────────────────────────────────────────────────
async def test_openapi_exposes_memo_routes_and_schemas():
    schema = create_app().openapi()
    for path in ("/api/mandates/{mandate_id}/memo", "/api/memos",
                 "/api/memos/{memo_id}", "/api/memos/{memo_id}/markdown"):
        assert path in schema["paths"], path
    # the read models surface (the LLM schemas RankedShortlist/MemoSection are internal — not
    # request/response models — so they correctly do NOT appear in components).
    for model in ("MemoDetail", "MemoList", "SectionDetail", "ClaimDetail",
                  "FactEvidence", "FieldEvidence", "BenchmarkEvidence", "MemoStats"):
        assert model in schema["components"]["schemas"], model
    assert "RankedShortlist" not in schema["components"]["schemas"]
