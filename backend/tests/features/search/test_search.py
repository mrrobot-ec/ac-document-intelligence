"""Global search service + route against real Postgres FTS."""
from __future__ import annotations

import pytest

from app.adapters.orm import DocChunk, Document, Fund, FundAlias
from app.core.errors import InvalidInputError
from app.features.search.routes import router, search_all
from tests.features.conftest import make_client

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.search.routes"


async def _seed_corpus(seed):
    atlas = Fund(canonical_name="Atlas Global Opportunities Fund")
    meridian = Fund(canonical_name="Meridian Macro Fund")
    seed.add_all([atlas, meridian])
    await seed.flush()
    seed.add_all([
        FundAlias(fund_id=atlas.id, alias="AGO Fund", decided_by="llm"),
        FundAlias(fund_id=atlas.id, alias="Atlas GO Fund", decided_by="fuzzy"),
    ])
    await seed.flush()
    doc = Document(name="atlas-global-opportunities_2026-05.pdf", mime_type="application/pdf",
                   source="upload", status="ready")
    other = Document(name="meridian-macro_2026-05.pdf", mime_type="application/pdf",
                     source="upload", status="ready")
    seed.add_all([doc, other])
    await seed.flush()
    seed.add_all([
        DocChunk(document_id=doc.id, page=1,
                 text="The Atlas fund posted strong annualized returns and low drawdown."),
        DocChunk(document_id=doc.id, page=2,
                 text="Management fee is 1.75% with a quarterly redemption frequency."),
        DocChunk(document_id=other.id, page=1,
                 text="Meridian pursues a global macro strategy across rates and currencies."),
    ])
    await seed.flush()
    return atlas, meridian, doc, other


async def test_search_funds_by_name(seed, session_factory):
    atlas, _, _, _ = await _seed_corpus(seed)
    res = await search_all(session_factory, q="atlas", limit=20)
    fund_ids = [f["id"] for f in res["funds"]]
    assert str(atlas.id) in fund_ids
    hit = next(f for f in res["funds"] if f["id"] == str(atlas.id))
    assert hit["match"] == "Atlas Global Opportunities Fund"


async def test_search_funds_by_alias(seed, session_factory):
    atlas, _, _, _ = await _seed_corpus(seed)
    res = await search_all(session_factory, q="AGO", limit=20)
    assert len(res["funds"]) == 1
    assert res["funds"][0]["id"] == str(atlas.id)
    assert res["funds"][0]["match"] == "AGO Fund"  # matched on the alias, not the name


async def test_search_funds_dedupes_multiple_alias_hits(seed, session_factory):
    # "Fund" matches Atlas's name AND both its aliases → several rows, one fund out.
    atlas, _, _, _ = await _seed_corpus(seed)
    res = await search_all(session_factory, q="Fund", limit=20)
    atlas_hits = [f for f in res["funds"] if f["id"] == str(atlas.id)]
    assert len(atlas_hits) == 1  # deduped


async def test_search_documents(seed, session_factory):
    _, _, doc, _ = await _seed_corpus(seed)
    res = await search_all(session_factory, q="atlas-global", limit=20)
    doc_ids = [d["id"] for d in res["documents"]]
    assert str(doc.id) in doc_ids


async def test_search_chunks_ranked_with_snippet(seed, session_factory):
    _, _, doc, _ = await _seed_corpus(seed)
    res = await search_all(session_factory, q="drawdown", limit=20)
    assert len(res["chunks"]) >= 1
    top = res["chunks"][0]
    assert top["document_id"] == str(doc.id)
    assert top["page"] == 1
    assert "<<" in top["snippet"] and ">>" in top["snippet"]  # ts_headline markers


async def test_search_chunks_websearch_phrase(seed, session_factory):
    await _seed_corpus(seed)
    res = await search_all(session_factory, q="redemption frequency", limit=20)
    assert any("redemption" in c["snippet"].lower() for c in res["chunks"])


async def test_search_respects_limit(seed, session_factory):
    await _seed_corpus(seed)
    res = await search_all(session_factory, q="fund", limit=1)
    assert len(res["funds"]) <= 1


async def test_short_query_rejected(session_factory):
    with pytest.raises(InvalidInputError):
        await search_all(session_factory, q="a", limit=20)


async def test_blank_query_rejected(session_factory):
    with pytest.raises(InvalidInputError):
        await search_all(session_factory, q="   ", limit=20)


async def test_no_hits_returns_empty_lists(seed, session_factory):
    await _seed_corpus(seed)
    res = await search_all(session_factory, q="zzznotfound", limit=20)
    assert res == {"funds": [], "documents": [], "chunks": []}


# ── route ─────────────────────────────────────────────────────────────────────
async def test_route_search_ok(seed, session_factory):
    await _seed_corpus(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/search", params={"q": "atlas"})
    assert resp.status_code == 200
    body = resp.json()
    assert {"funds", "documents", "chunks"} <= body.keys()
    assert len(body["funds"]) >= 1


async def test_route_short_query_is_422(seed, session_factory):
    await _seed_corpus(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/search", params={"q": "a"})
    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_input"


async def test_route_limit_param(seed, session_factory):
    await _seed_corpus(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/search", params={"q": "fund", "limit": 1})
    assert resp.status_code == 200
    assert len(resp.json()["funds"]) <= 1
