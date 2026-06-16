"""Review routes over ASGITransport with the DI container overridden."""
from __future__ import annotations

import pytest

from app.adapters.orm import (
    Document,
    Fund,
    FundShareClass,
    MonthlyReturn,
    ReviewItem,
)
from app.features.review.routes import router
from tests.features.conftest import make_client

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.review.routes"


async def _seed(seed):
    doc = Document(name="atlas.pdf", mime_type="application/pdf", source="upload",
                   status="needs_review")
    fund = Fund(canonical_name="Atlas Global Opportunities Fund")
    seed.add_all([doc, fund])
    await seed.flush()
    sc = FundShareClass(fund_id=fund.id, share_class="A", currency="USD")
    seed.add(sc)
    await seed.flush()
    mr = MonthlyReturn(share_class_id=sc.id, year=2026, month=5, return_decimal=0.0123,
                       source_document_id=doc.id, source_page=2, source_quote="(1.23)%*",
                       status="flagged", flag_reason="low_confidence")
    seed.add(mr)
    await seed.flush()
    item = ReviewItem(kind="field", ref_table="monthly_returns", ref_id=mr.id,
                      failing_check="low_confidence", suggested_value={"value": 0.0123})
    seed.add(item)
    await seed.flush()
    return doc, mr, item


async def test_get_review_lists_items(seed, session_factory):
    await _seed(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/review")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["context"]["fund_name"] == "Atlas Global Opportunities Fund"


async def test_get_review_unresolved_only_false(seed, session_factory):
    _, _, item = await _seed(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/review", params={"unresolved_only": "false"})
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1


async def test_post_resolve_accepts(seed, session_factory):
    doc, mr, item = await _seed(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.post(f"/api/review/{item.id}/resolve", json={"action": "accepted"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    await seed.refresh(mr)
    await seed.refresh(doc)
    assert mr.status == "verified"
    assert doc.status == "ready"


async def test_post_resolve_corrected(seed, session_factory):
    _, mr, item = await _seed(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.post(
            f"/api/review/{item.id}/resolve",
            json={"action": "corrected", "corrected_value": {"value": -0.0123}},
        )
    assert resp.status_code == 200
    await seed.refresh(mr)
    assert float(mr.return_decimal) == pytest.approx(-0.0123)


async def test_post_resolve_double_resolve_is_422(seed, session_factory):
    _, _, item = await _seed(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        first = await client.post(f"/api/review/{item.id}/resolve", json={"action": "accepted"})
        assert first.status_code == 200
        second = await client.post(f"/api/review/{item.id}/resolve", json={"action": "accepted"})
    assert second.status_code == 422
    assert second.json()["code"] == "invalid_input"


async def test_get_stats(seed, session_factory):
    await _seed(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/review/stats")
    assert resp.status_code == 200
    body = resp.json()
    assert body["unresolved"] == 1
    assert body["resolved"] == 0
    assert "auto_verified_pct" in body
