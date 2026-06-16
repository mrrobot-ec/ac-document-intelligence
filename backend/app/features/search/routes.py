"""Global search — funds, documents, chunks in one cheap query set.

* **Funds** — ILIKE over ``funds.canonical_name`` *and* ``fund_aliases.alias``,
  deduplicated to one row per fund. ``match`` says which side hit (``name`` vs the
  matched alias text) so the UI can show "matched on alias X".
* **Documents** — ILIKE over ``documents.name``.
* **Chunks** — Postgres FTS: ``websearch_to_tsquery('english', q)`` ranked by
  ``ts_rank`` over ``to_tsvector('english', text)``, with a ``ts_headline`` snippet.
  ``websearch_to_tsquery`` never raises on free text (unlike ``to_tsquery``), so
  arbitrary user input is safe; we still bind ``q`` as a parameter.

Service logic lives here (no separate service module) — it is a few read-only
queries with no state. ``q`` shorter than 2 characters is rejected (an ILIKE
``%a%`` over the whole corpus is neither useful nor cheap).
"""
from __future__ import annotations

from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Document, Fund, FundAlias
from app.core.errors import InvalidInputError

router = APIRouter(tags=["search"])

MIN_QUERY_LEN = 2


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Resolve the session factory from the Container on the ASGI app."""
    return cast(
        "async_sessionmaker[AsyncSession]", request.app.state.container.session_factory()
    )


async def search_all(
    session_factory: async_sessionmaker[AsyncSession], *, q: str, limit: int = 20
) -> dict[str, Any]:
    """Run the three searches and assemble the response payload."""
    cleaned = q.strip()
    if len(cleaned) < MIN_QUERY_LEN:
        raise InvalidInputError("search query must be at least 2 characters", q=q)

    async with session_factory() as session:
        return {
            "funds": await _search_funds(session, cleaned, limit),
            "documents": await _search_documents(session, cleaned, limit),
            "chunks": await _search_chunks(session, cleaned, limit),
        }


async def _search_funds(session: AsyncSession, q: str, limit: int) -> list[dict[str, Any]]:
    like = f"%{q}%"
    rows = (
        await session.execute(
            select(Fund.id, Fund.canonical_name, FundAlias.alias)
            .outerjoin(FundAlias, FundAlias.fund_id == Fund.id)
            .where(or_(Fund.canonical_name.ilike(like), FundAlias.alias.ilike(like)))
            .order_by(Fund.canonical_name)
        )
    ).all()

    seen: set[Any] = set()
    out: list[dict[str, Any]] = []
    needle = q.lower()
    for fund_id, name, alias in rows:
        if fund_id in seen:
            continue
        seen.add(fund_id)
        # Prefer reporting the name match; otherwise surface the alias that hit.
        if needle in name.lower():
            match = name
        else:
            match = alias
        out.append({"id": str(fund_id), "name": name, "match": match})
        if len(out) >= limit:
            break
    return out


async def _search_documents(session: AsyncSession, q: str, limit: int) -> list[dict[str, Any]]:
    like = f"%{q}%"
    rows = (
        await session.execute(
            select(Document.id, Document.name)
            .where(Document.name.ilike(like))
            .order_by(Document.name)
            .limit(limit)
        )
    ).all()
    return [{"id": str(doc_id), "name": name} for doc_id, name in rows]


async def _search_chunks(session: AsyncSession, q: str, limit: int) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT document_id,
               page,
               ts_headline('english', text, websearch_to_tsquery('english', :q),
                           'StartSel=<<, StopSel=>>, MaxFragments=1, MaxWords=18, MinWords=5'
               ) AS snippet
        FROM doc_chunks
        WHERE to_tsvector('english', text) @@ websearch_to_tsquery('english', :q)
        ORDER BY ts_rank(to_tsvector('english', text),
                         websearch_to_tsquery('english', :q)) DESC
        LIMIT :limit
        """
    )
    rows = (await session.execute(sql, {"q": q, "limit": limit})).all()
    return [
        {"document_id": str(document_id), "page": page, "snippet": snippet}
        for document_id, page, snippet in rows
    ]


@router.get("/search")
async def search(
    q: str = Query(...),
    limit: int = Query(20, ge=1, le=100),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await search_all(session_factory, q=q, limit=limit)
