"""FundsService — the read side of funds/share-classes/returns/facts/aliases.

One async method per endpoint (appended by later tasks); each opens its own session via the
injected factory (the codebase convention). Pure helpers below are unit-tested without a DB.
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Document, Fund, FundAlias, FundFact, FundShareClass, MonthlyReturn
from app.core.errors import NotFoundError
from app.domain.verification import compound
from app.features.funds.read_models import (
    AliasOut,
    FundIdentity,
    FundListItem,
    FundListResponse,
    FundProfile,
    FundReturnsSeries,
    FundStats,
    FundTerm,
    MonthCell,
    Provenance,
    ReturnCell,
    ReturnPoint,
    ReturnsResponse,
    ReturnsRow,
    ShareClassOut,
    SourceDocOut,
)

_REVIEW_STATUSES = ("flagged", "mismatch")


def _ytd(month_returns: list[tuple[int, float]]) -> float:
    """YTD = ∏(1+mᵢ)−1 over a year's months, ordered by month. Reuses domain.compound."""
    ordered = [r for _month, r in sorted(month_returns, key=lambda mr: mr[0])]
    return compound(ordered)


def _primary_share_class(share_class_ids: list[uuid.UUID]) -> uuid.UUID | None:
    """The fund's headline share class: the one with the most live returns.

    Deterministic tie-break on ``str(id)`` so the choice is stable across runs.
    """
    counts: dict[uuid.UUID, int] = {}
    for sc_id in share_class_ids:
        counts[sc_id] = counts.get(sc_id, 0) + 1
    if not counts:
        return None
    return sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))[0][0]


def _newer(candidate: date | None, current: date | None) -> bool:
    """True if ``candidate`` is a later as-of date than ``current`` (None = oldest)."""
    if candidate is None:
        return False
    if current is None:
        return True
    return candidate > current


def _fund_stats(returns: Sequence[MonthlyReturn]) -> FundStats:
    """Headline stats over the fund's primary share class (+ corpus-wide month count)."""
    if not returns:
        return FundStats(
            latest_year=None, ytd=None, cumulative_return=None,
            best_month=None, worst_month=None, months_count=0,
        )
    primary = _primary_share_class([mr.share_class_id for mr in returns])
    primary_returns = [mr for mr in returns if mr.share_class_id == primary]
    values = [float(mr.return_decimal) for mr in primary_returns]
    latest_year = max(mr.year for mr in primary_returns)
    ytd = _ytd(
        [(mr.month, float(mr.return_decimal)) for mr in primary_returns if mr.year == latest_year]
    )
    return FundStats(
        latest_year=latest_year,
        ytd=ytd,
        cumulative_return=compound(values),
        best_month=max(values),
        worst_month=min(values),
        months_count=len(returns),
    )


def _latest_aum(
    rows: list[tuple[uuid.UUID, str | None, date | None]],
) -> dict[uuid.UUID, str | None]:
    """Pick each fund's most recent ``fund_aum`` text by as-of date (None = oldest).

    Order-independent — does not rely on DB row order — so the keep/replace branches are
    covered deterministically by a unit test rather than by chance of scan order.
    """
    best: dict[uuid.UUID, tuple[date | None, str | None]] = {}
    for fund_id, value_text, as_of in rows:
        current = best.get(fund_id)
        if current is None or _newer(as_of, current[0]):
            best[fund_id] = (as_of, value_text)
    return {fund_id: pair[1] for fund_id, pair in best.items()}


def _latest_facts_by_key(facts: Sequence[FundFact]) -> list[FundFact]:
    """Keep the most recent fact per key by as-of date (None = oldest); ordered by key.

    Funds with multiple source documents carry the same fact key at several as-of dates;
    the Key-terms UI wants one row per key. Order-independent for deterministic coverage.
    """
    best: dict[str, FundFact] = {}
    for fact in facts:
        current = best.get(fact.key)
        if current is None or _newer(fact.as_of_date, current.as_of_date):
            best[fact.key] = fact
    return [best[key] for key in sorted(best)]


def _provenance(obj: MonthlyReturn | FundFact) -> Provenance:
    """Build the shared Provenance model from a return or fact ORM row."""
    logprob = obj.logprob_confidence
    return Provenance(
        source_document_id=str(obj.source_document_id),
        source_page=obj.source_page,
        source_quote=obj.source_quote,
        confidence=obj.confidence,
        logprob_confidence=float(logprob) if logprob is not None else None,
        status=obj.status,
        flag_reason=obj.flag_reason,
    )


class FundsService:
    """Read-only queries for the funds + returns screens."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def returns_pivot(
        self,
        *,
        strategy: str | None,
        year: int | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> ReturnsResponse:
        """Funds × months pivot for one year, with YTD per share-class row."""
        async with self._session_factory() as session:
            years_stmt = (
                select(MonthlyReturn.year)
                .join(FundShareClass, FundShareClass.id == MonthlyReturn.share_class_id)
                .join(Fund, Fund.id == FundShareClass.fund_id)
                .where(MonthlyReturn.superseded_by.is_(None))
                .distinct()
                .order_by(MonthlyReturn.year.desc())
            )
            if strategy is not None:
                years_stmt = years_stmt.where(Fund.strategy == strategy)
            years = [int(y) for (y,) in (await session.execute(years_stmt)).all()]

            resolved_year = year if year is not None else (years[0] if years else None)
            if resolved_year is None:
                return ReturnsResponse(
                    year=None, years=years, rows=[], total=0, limit=limit, offset=offset
                )

            header_stmt = (
                select(
                    FundShareClass.id,
                    Fund.id,
                    Fund.canonical_name,
                    FundShareClass.share_class,
                    FundShareClass.currency,
                    Fund.strategy,
                )
                .join(Fund, Fund.id == FundShareClass.fund_id)
                .join(MonthlyReturn, MonthlyReturn.share_class_id == FundShareClass.id)
                .where(
                    MonthlyReturn.superseded_by.is_(None),
                    MonthlyReturn.year == resolved_year,
                )
            )
            if strategy is not None:
                header_stmt = header_stmt.where(Fund.strategy == strategy)
            if status is not None:
                header_stmt = header_stmt.where(MonthlyReturn.status == status)
            header_stmt = header_stmt.distinct().order_by(
                Fund.canonical_name, FundShareClass.share_class, FundShareClass.currency
            )
            headers = (await session.execute(header_stmt)).all()
            total = len(headers)
            page = headers[offset : offset + limit]
            if not page:
                return ReturnsResponse(
                    year=resolved_year, years=years, rows=[], total=total,
                    limit=limit, offset=offset,
                )

            sc_ids = [row[0] for row in page]
            cells_stmt = (
                select(MonthlyReturn)
                .where(
                    MonthlyReturn.share_class_id.in_(sc_ids),
                    MonthlyReturn.superseded_by.is_(None),
                    MonthlyReturn.year == resolved_year,
                )
                .order_by(MonthlyReturn.month)
            )
            cell_rows = (await session.execute(cells_stmt)).scalars().all()
            by_sc: dict[uuid.UUID, list[MonthlyReturn]] = {}
            for mr in cell_rows:
                by_sc.setdefault(mr.share_class_id, []).append(mr)

            rows: list[ReturnsRow] = []
            for sc_id, fund_id, name, share_class, currency, strat in page:
                mrs = by_sc[sc_id]
                cells = {
                    f"{resolved_year:04d}-{mr.month:02d}": ReturnCell(
                        return_id=str(mr.id),
                        year=mr.year,
                        month=mr.month,
                        value=float(mr.return_decimal),
                        is_estimate=mr.is_estimate,
                        status=mr.status,
                        provenance=_provenance(mr),
                        vote_agreement=mr.vote_agreement,
                    )
                    for mr in mrs
                }
                rows.append(
                    ReturnsRow(
                        fund_id=str(fund_id),
                        share_class_id=str(sc_id),
                        name=name,
                        share_class=share_class,
                        currency=currency,
                        strategy=strat,
                        cells=cells,
                        ytd=_ytd([(mr.month, float(mr.return_decimal)) for mr in mrs]),
                    )
                )
            return ReturnsResponse(
                year=resolved_year, years=years, rows=rows, total=total,
                limit=limit, offset=offset,
            )

    async def list_funds(
        self, *, q: str | None, strategy: str | None, limit: int, offset: int
    ) -> FundListResponse:
        """Paginated fund list with headline AUM / latest YTD / review status."""
        async with self._session_factory() as session:
            strategies = [
                s for (s,) in (
                    await session.execute(
                        select(Fund.strategy)
                        .where(Fund.strategy.is_not(None))
                        .distinct()
                        .order_by(Fund.strategy)
                    )
                ).all()
            ]

            header_stmt = select(
                Fund.id, Fund.canonical_name, Fund.manager, Fund.strategy, Fund.inception_date
            )
            if strategy is not None:
                header_stmt = header_stmt.where(Fund.strategy == strategy)
            if q is not None:
                like = f"%{q}%"
                alias_ids = (
                    select(FundAlias.fund_id).where(FundAlias.alias.ilike(like)).scalar_subquery()
                )
                header_stmt = header_stmt.where(
                    or_(Fund.canonical_name.ilike(like), Fund.id.in_(alias_ids))
                )
            header_stmt = header_stmt.order_by(Fund.canonical_name)
            headers = (await session.execute(header_stmt)).all()
            total = len(headers)
            page = headers[offset : offset + limit]
            if not page:
                return FundListResponse(
                    items=[], total=total, limit=limit, offset=offset, strategies=strategies
                )

            fund_ids = [row[0] for row in page]
            returns = (
                await session.execute(
                    select(
                        FundShareClass.fund_id,
                        MonthlyReturn.share_class_id,
                        MonthlyReturn.year,
                        MonthlyReturn.month,
                        MonthlyReturn.return_decimal,
                        MonthlyReturn.status,
                    )
                    .join(FundShareClass, FundShareClass.id == MonthlyReturn.share_class_id)
                    .where(
                        FundShareClass.fund_id.in_(fund_ids),
                        MonthlyReturn.superseded_by.is_(None),
                    )
                )
            ).all()
            sc_counts = {
                fid: n
                for fid, n in (
                    await session.execute(
                        select(FundShareClass.fund_id, func.count(FundShareClass.id))
                        .where(FundShareClass.fund_id.in_(fund_ids))
                        .group_by(FundShareClass.fund_id)
                    )
                ).all()
            }
            aum_rows = (
                await session.execute(
                    select(FundFact.fund_id, FundFact.value_text, FundFact.as_of_date)
                    .where(FundFact.fund_id.in_(fund_ids), FundFact.key == "fund_aum")
                )
            ).all()
            aum_text = _latest_aum([(r[0], r[1], r[2]) for r in aum_rows])

            returns_by_fund: dict[uuid.UUID, list[Any]] = {}
            for row in returns:
                returns_by_fund.setdefault(row[0], []).append(row)

            items = [
                self._fund_list_item(
                    fund_id=row[0],
                    name=row[1],
                    manager=row[2],
                    strategy=row[3],
                    inception_date=row[4],
                    rows=returns_by_fund.get(row[0], []),
                    share_class_count=int(sc_counts.get(row[0], 0)),
                    aum=aum_text.get(row[0]),
                )
                for row in page
            ]
            return FundListResponse(
                items=items, total=total, limit=limit, offset=offset, strategies=strategies
            )

    def _fund_list_item(
        self, *, fund_id: uuid.UUID, name: str, manager: str | None, strategy: str | None,
        inception_date: date | None, rows: list[Any], share_class_count: int, aum: str | None,
    ) -> FundListItem:
        months_count = len(rows)
        latest_year = max((r[2] for r in rows), default=None)
        latest_ytd: float | None = None
        if latest_year is not None:
            in_year = [r for r in rows if r[2] == latest_year]
            primary = _primary_share_class([r[1] for r in in_year])
            latest_ytd = _ytd(
                [(r[3], float(r[4])) for r in in_year if r[1] == primary]
            )
        status = (
            "needs_review"
            if any(r[5] in _REVIEW_STATUSES for r in rows)
            else "ready"
        )
        return FundListItem(
            id=str(fund_id),
            name=name,
            manager=manager,
            strategy=strategy,
            inception_date=inception_date.isoformat() if inception_date is not None else None,
            aum=aum,
            latest_year=latest_year,
            latest_ytd=latest_ytd,
            share_class_count=share_class_count,
            months_count=months_count,
            status=status,
        )

    async def get_fund(self, fund_id: uuid.UUID) -> FundProfile:
        """Full extracted profile for one fund; 404 if unknown."""
        async with self._session_factory() as session:
            fund = await session.get(Fund, fund_id)
            if fund is None:
                raise NotFoundError("fund not found", fund_id=str(fund_id))

            share_classes = (
                await session.execute(
                    select(FundShareClass)
                    .where(FundShareClass.fund_id == fund_id)
                    .order_by(FundShareClass.share_class, FundShareClass.currency)
                )
            ).scalars().all()

            returns = (
                await session.execute(
                    select(MonthlyReturn)
                    .join(FundShareClass, FundShareClass.id == MonthlyReturn.share_class_id)
                    .where(
                        FundShareClass.fund_id == fund_id,
                        MonthlyReturn.superseded_by.is_(None),
                    )
                    .order_by(MonthlyReturn.year, MonthlyReturn.month)
                )
            ).scalars().all()

            facts = (
                await session.execute(
                    select(FundFact)
                    .where(FundFact.fund_id == fund_id)
                    .order_by(FundFact.key, FundFact.as_of_date)
                )
            ).scalars().all()

            aliases = (
                await session.execute(
                    select(FundAlias)
                    .where(FundAlias.fund_id == fund_id)
                    .order_by(FundAlias.alias)
                )
            ).scalars().all()

            doc_ids = {mr.source_document_id for mr in returns}
            doc_ids.update(f.source_document_id for f in facts)
            documents: list[Document] = []
            if doc_ids:
                documents = list(
                    (
                        await session.execute(
                            select(Document)
                            .where(Document.id.in_(doc_ids))
                            .order_by(Document.created_at, Document.name)
                        )
                    ).scalars().all()
                )

        months_by_sc: dict[uuid.UUID, int] = {}
        for mr in returns:
            months_by_sc[mr.share_class_id] = months_by_sc.get(mr.share_class_id, 0) + 1

        identity = FundIdentity(
            id=str(fund.id),
            name=fund.canonical_name,
            manager=fund.manager,
            strategy=fund.strategy,
            inception_date=fund.inception_date.isoformat() if fund.inception_date else None,
        )
        return FundProfile(
            identity=identity,
            share_classes=[
                ShareClassOut(
                    id=str(sc.id),
                    share_class=sc.share_class,
                    currency=sc.currency,
                    months_count=months_by_sc.get(sc.id, 0),
                )
                for sc in share_classes
            ],
            terms=[
                FundTerm(
                    key=f.key,
                    value_text=f.value_text,
                    value_numeric=float(f.value_numeric) if f.value_numeric is not None else None,
                    as_of_date=f.as_of_date.isoformat() if f.as_of_date else None,
                    provenance=_provenance(f),
                )
                for f in _latest_facts_by_key(facts)
            ],
            returns_by_month=[
                MonthCell(
                    return_id=str(mr.id),
                    share_class_id=str(mr.share_class_id),
                    year=mr.year,
                    month=mr.month,
                    value=float(mr.return_decimal),
                    is_estimate=mr.is_estimate,
                    status=mr.status,
                    provenance=_provenance(mr),
                    vote_agreement=mr.vote_agreement,
                )
                for mr in returns
            ],
            stats=_fund_stats(returns),
            aliases=[
                AliasOut(
                    alias=a.alias,
                    decided_by=a.decided_by,
                    source_document_id=(
                        str(a.source_document_id) if a.source_document_id is not None else None
                    ),
                )
                for a in aliases
            ],
            source_documents=[
                SourceDocOut(id=str(d.id), name=d.name, doc_type=d.doc_type, status=d.status)
                for d in documents
            ],
        )

    async def fund_returns(
        self, fund_id: uuid.UUID, *, share_class_id: uuid.UUID | None
    ) -> FundReturnsSeries:
        """Ordered monthly series + per-year YTD for one share class (chart data)."""
        async with self._session_factory() as session:
            fund = await session.get(Fund, fund_id)
            if fund is None:
                raise NotFoundError("fund not found", fund_id=str(fund_id))

            returns = (
                await session.execute(
                    select(MonthlyReturn)
                    .join(FundShareClass, FundShareClass.id == MonthlyReturn.share_class_id)
                    .where(
                        FundShareClass.fund_id == fund_id,
                        MonthlyReturn.superseded_by.is_(None),
                    )
                    .order_by(MonthlyReturn.year, MonthlyReturn.month)
                )
            ).scalars().all()

            if share_class_id is not None:
                owns = {mr.share_class_id for mr in returns} | set(
                    (
                        await session.execute(
                            select(FundShareClass.id).where(FundShareClass.fund_id == fund_id)
                        )
                    ).scalars().all()
                )
                if share_class_id not in owns:
                    raise NotFoundError(
                        "share class not found for fund",
                        fund_id=str(fund_id), share_class_id=str(share_class_id),
                    )
                chosen: uuid.UUID | None = share_class_id
            else:
                chosen = _primary_share_class([mr.share_class_id for mr in returns])

        series = [mr for mr in returns if mr.share_class_id == chosen]
        by_year: dict[int, list[tuple[int, float]]] = {}
        for mr in series:
            by_year.setdefault(mr.year, []).append((mr.month, float(mr.return_decimal)))
        return FundReturnsSeries(
            fund_id=str(fund_id),
            share_class_id=str(chosen) if chosen is not None else None,
            points=[
                ReturnPoint(
                    return_id=str(mr.id),
                    year=mr.year,
                    month=mr.month,
                    value=float(mr.return_decimal),
                    is_estimate=mr.is_estimate,
                    status=mr.status,
                )
                for mr in series
            ],
            ytd_by_year={str(y): _ytd(months) for y, months in sorted(by_year.items())},
        )
