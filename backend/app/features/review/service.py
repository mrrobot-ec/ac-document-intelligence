"""Review-queue service: list flagged items with context, resolve them.

Two item kinds share one table (``review_items``):

* **field** items point at a flagged ``monthly_returns`` / ``fund_facts`` row. The
  reviewer confirms (→ ``verified``), corrects (→ ``verified`` with
  ``corrected_by_user`` provenance), or rejects (row stays ``flagged``).
* **merge** items point at a freshly-created ``fund_aliases`` row from the entity
  resolver's gray zone. Accept keeps the alias (re-stamped ``decided_by='user'``),
  correct repoints it to the right fund, reject deletes it.

All mutations run inside one session opened from the service's own ``session_factory``;
we ``flush`` so reads see writes and ``resolve`` ``commit``s explicitly at the end of the
``async with`` block before it closes. Resolving the *last* open item that belongs to a
document flips that document ``needs_review`` → ``ready``.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import (
    Document,
    Fund,
    FundAlias,
    FundFact,
    FundShareClass,
    MonthlyReturn,
    ReviewItem,
)
from app.core.errors import InvalidInputError, NotFoundError

# Resolution / status / provenance literals kept in one place.
_ACTIONS = ("accepted", "corrected", "rejected")
_FIELD_TABLES = ("monthly_returns", "fund_facts")


class ReviewService:
    """Stateless over a ``session_factory`` (one AsyncSession per public call)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    # ── reads ─────────────────────────────────────────────────────────────────
    async def list_items(self, *, unresolved_only: bool = True) -> list[dict[str, Any]]:
        """Return review items joined to enough context to render a queue row.

        Field items carry the flagged value, its quote/page, the source document
        (name + id) and fund name. Merge items carry the alias text and the
        candidate funds the resolver suggested (from ``suggested_value``).
        """
        async with self._session_factory() as session:
            stmt = select(ReviewItem).order_by(ReviewItem.created_at)
            if unresolved_only:
                stmt = stmt.where(ReviewItem.resolved_at.is_(None))
            items = (await session.scalars(stmt)).all()
            return [await self._with_context(session, item) for item in items]

    async def stats(self) -> dict[str, Any]:
        """Queue counters + the auto-verified percentage headline.

        ``auto_verified_pct`` = share of LIVE monthly-return + fund-fact rows that landed
        ``verified`` without ever needing a human — i.e. live rows whose status is ``verified``
        over the live row count (0-100, rounded to one decimal). With no rows yet the metric is
        ``100.0`` (nothing has failed).

        "Live" = ``superseded_by IS NULL`` for monthly_returns so the headline reflects the data
        the user actually sees (matching the Ask prompt's live-row count and
        ObservabilityService.pipeline); a retired row — an estimate replaced by a final, or a
        re-extraction that fixed a flagged value — must not drag the headline away from the live
        view. ``fund_facts`` have no supersede column (they are upserted in place), so every
        fund_fact row is live by construction and needs no filter.
        """
        async with self._session_factory() as session:
            unresolved = await self._count(session, ReviewItem.resolved_at.is_(None))
            resolved = await self._count(session, ReviewItem.resolved_at.is_not(None))
            # monthly_returns: live rows only (superseded_by IS NULL). fund_facts have no supersede
            # column (upserted in place), so every row is live → no filter.
            mr_live = MonthlyReturn.superseded_by.is_(None)
            total = (
                await self._count(session, mr_live, model=MonthlyReturn)
                + await self._count(session, None, model=FundFact)
            )
            verified = (
                await self._count(session, mr_live & (MonthlyReturn.status == "verified"),
                                  model=MonthlyReturn)
                + await self._count(session, FundFact.status == "verified", model=FundFact)
            )
            pct = 100.0 if total == 0 else round(verified / total * 100, 1)
            return {"unresolved": unresolved, "resolved": resolved, "auto_verified_pct": pct}

    # ── writes ────────────────────────────────────────────────────────────────
    async def resolve(
        self,
        item_id: uuid.UUID,
        *,
        action: str,
        corrected_value: dict[str, Any] | None = None,
    ) -> None:
        """Apply ``action`` to one review item, idempotently-guarded.

        Raises :class:`NotFoundError` for an unknown id, :class:`InvalidInputError`
        for an already-resolved item, an unknown action, or a malformed
        ``corrected_value``. On success the item records ``resolution`` /
        ``corrected_value`` / ``resolved_at`` and the target row is mutated per kind.
        """
        if action not in _ACTIONS:
            raise InvalidInputError("unknown action", action=action)

        async with self._session_factory() as session:
            item = await session.get(ReviewItem, item_id)
            if item is None:
                raise NotFoundError("review item not found", item_id=str(item_id))
            if item.resolved_at is not None:
                raise InvalidInputError("review item already resolved", item_id=str(item_id))

            document_id = await self._apply(session, item, action, corrected_value)

            item.resolution = action
            item.corrected_value = corrected_value
            item.resolved_at = datetime.now(UTC)
            await session.flush()

            if document_id is not None:
                await self._maybe_mark_ready(session, document_id)
            await session.commit()

    # ── per-kind application; returns the linked document id (field kinds) ─────
    async def _apply(
        self,
        session: AsyncSession,
        item: ReviewItem,
        action: str,
        corrected_value: dict[str, Any] | None,
    ) -> uuid.UUID | None:
        # Memory-ref'd items get a NARROW resolution path here: the agent-memory feature writes
        # review items pointing at the ``memories`` table — ``kind='merge'`` (an ambiguous dedup
        # match or a concurrent-supersede conflict flagged by MemoryService.remember) and
        # ``kind='field'`` (the born-resolved audit MemoryService.correct writes). The merge ones
        # are genuine OPEN tasks: a human must reconcile an ambiguity the writer refused to guess
        # at. But they could not be CLOSED — this guard used to 422 every action — leaving them as
        # permanently-open queue items. Every MUTATING action (accepted/corrected) is STILL blocked:
        # the fund-domain apply paths below would corrupt a memory row's life (e.g. _apply_merge
        # does ``session.get(FundAlias, ref_id)`` and would mutate an unrelated FundAlias sharing
        # the uuid, or 404 misleadingly), and a memory row must NEVER be mutated via the review API
        # (corrections go through /api/memories/{id}/correct). Only the dismiss-style ``rejected``
        # is allowed: it is NON-MUTATING for a memory item — it stamps the item's resolution (done
        # by the caller after this returns) and touches NO row — so it can legitimately close a
        # memory merge item ("reviewed, no action needed") without violating that invariant.
        if item.ref_table == "memories":
            if action == "rejected":
                return None  # dismiss: resolution is stamped by the caller; no memory row touched.
            raise InvalidInputError(
                "memory items can only be dismissed (action='rejected') here; "
                "corrections go through /api/memories/{id}/correct",
                ref_table=item.ref_table,
                kind=item.kind,
                action=action,
            )
        if item.kind == "field":
            return await self._apply_field(session, item, action, corrected_value)
        if item.kind == "merge":
            await self._apply_merge(session, item, action, corrected_value)
            return None
        raise InvalidInputError("unknown review item kind", kind=item.kind)

    async def _apply_field(
        self,
        session: AsyncSession,
        item: ReviewItem,
        action: str,
        corrected_value: dict[str, Any] | None,
    ) -> uuid.UUID:
        target = await self._load_field_target(session, item)

        # Fail closed on a retired target: a monthly_returns row that was superseded by a newer
        # extraction between this item's creation and now is off the live partial-unique index, so
        # an accept/correct here would silently mutate a row the user no longer sees (and could flip
        # the document to ``ready`` on a stale basis). Mirror MemoryService.correct's liveness gate
        # and refuse loudly so the human re-reviews the live row. (fund_facts have no supersede
        # column — they are upserted in place — so this only applies to monthly_returns.)
        if isinstance(target, MonthlyReturn) and target.superseded_by is not None:
            raise InvalidInputError(
                "target monthly_return is superseded (not live); re-review the current row",
                ref_table=item.ref_table,
                ref_id=str(item.ref_id),
                superseded_by=str(target.superseded_by),
            )

        if action == "accepted":
            target.status = "verified"
            target.flag_reason = None
        elif action == "corrected":
            value = self._require_corrected_value(corrected_value)
            self._write_corrected_value(target, value)
            target.status = "verified"
            target.flag_reason = "corrected_by_user"
        else:  # rejected — leave it flagged, only record the decision.
            target.status = "flagged"

        return target.source_document_id

    async def _apply_merge(
        self,
        session: AsyncSession,
        item: ReviewItem,
        action: str,
        corrected_value: dict[str, Any] | None,
    ) -> None:
        alias = await session.get(FundAlias, item.ref_id)
        if alias is None:
            raise NotFoundError("aliased fund row not found", ref_id=str(item.ref_id))

        if action == "accepted":
            # Confirm the resolver's guess: keep the alias, stamp human provenance.
            alias.decided_by = "user"
        elif action == "corrected":
            # Repoint the alias at the correct fund. NOTE (kept simple per spec): if
            # the resolver had *created* a wrong fund/share-class/returns (recorded in
            # suggested_value), those rows are NOT cleaned up here — only the alias is
            # repointed. Full unmerge/garbage-collection is a follow-up.
            fund_id = self._require_fund_id(corrected_value)
            if await session.get(Fund, fund_id) is None:
                raise InvalidInputError("corrected fund_id does not exist", fund_id=str(fund_id))
            alias.fund_id = fund_id
            alias.decided_by = "user"
        else:  # rejected — the merge was spurious; drop the alias entirely.
            await session.delete(alias)

    # ── helpers ───────────────────────────────────────────────────────────────
    async def _load_field_target(
        self, session: AsyncSession, item: ReviewItem
    ) -> MonthlyReturn | FundFact:
        if item.ref_table == "monthly_returns":
            mr = await session.get(MonthlyReturn, item.ref_id)
            if mr is None:
                raise NotFoundError("monthly_return not found", ref_id=str(item.ref_id))
            return mr
        if item.ref_table == "fund_facts":
            ff = await session.get(FundFact, item.ref_id)
            if ff is None:
                raise NotFoundError("fund_fact not found", ref_id=str(item.ref_id))
            return ff
        raise InvalidInputError("unsupported field ref_table", ref_table=item.ref_table)

    @staticmethod
    def _require_corrected_value(corrected_value: dict[str, Any] | None) -> float | str:
        if corrected_value is None or "value" not in corrected_value:
            raise InvalidInputError("corrected_value must include 'value'")
        value = corrected_value["value"]
        if not isinstance(value, (int, float, str)) or isinstance(value, bool):
            raise InvalidInputError("corrected_value['value'] must be a number or string")
        return value

    @staticmethod
    def _require_fund_id(corrected_value: dict[str, Any] | None) -> uuid.UUID:
        if corrected_value is None or "fund_id" not in corrected_value:
            raise InvalidInputError("corrected_value must include 'fund_id'")
        raw = corrected_value["fund_id"]
        try:
            return raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
        except (ValueError, AttributeError, TypeError) as exc:
            raise InvalidInputError("corrected_value['fund_id'] is not a uuid") from exc

    @staticmethod
    def _write_corrected_value(target: MonthlyReturn | FundFact, value: float | str) -> None:
        """Apply a correction to the right column for the row's concrete type.

        ``monthly_returns`` only accepts a numeric correction (it has one numeric
        column). ``fund_facts`` routes a string to ``value_text`` and a number to
        ``value_numeric``, clearing the other.
        """
        if isinstance(target, MonthlyReturn):
            if isinstance(value, str):
                raise InvalidInputError("monthly_returns correction must be numeric")
            target.return_decimal = float(value)
            return
        # fund_facts: numeric corrections set value_numeric, text sets value_text.
        if isinstance(value, str):
            target.value_text = value
            target.value_numeric = None
        else:
            target.value_numeric = float(value)
            target.value_text = None

    async def _maybe_mark_ready(self, session: AsyncSession, document_id: uuid.UUID) -> None:
        """Flip a document ``needs_review`` → ``ready`` once nothing is open for it.

        "Open items for a document" = unresolved field items whose target row's
        ``source_document_id`` matches. Merge items have no document linkage and so
        never hold a document back. ``source_document_id`` is a NOT NULL FK, so the
        document always exists; we only act when it is still awaiting review.
        """
        if await self._open_field_items_for_document(session, document_id) > 0:
            return
        document = await session.get(Document, document_id)
        # source_document_id is a NOT NULL FK, so the row is guaranteed present.
        assert document is not None
        if document.status == "needs_review":
            document.status = "ready"
            await session.flush()

    async def _open_field_items_for_document(
        self, session: AsyncSession, document_id: uuid.UUID
    ) -> int:
        """Count unresolved field items whose target row belongs to ``document_id``."""
        remaining = 0
        for table in (MonthlyReturn, FundFact):
            stmt = (
                select(ReviewItem.id)
                .join(table, table.id == ReviewItem.ref_id)
                .where(
                    ReviewItem.resolved_at.is_(None),
                    table.source_document_id == document_id,
                )
            )
            remaining += len((await session.scalars(stmt)).all())
        return remaining

    async def _with_context(self, session: AsyncSession, item: ReviewItem) -> dict[str, Any]:
        base: dict[str, Any] = {
            "id": str(item.id),
            "kind": item.kind,
            "ref_table": item.ref_table,
            "ref_id": str(item.ref_id),
            "failing_check": item.failing_check,
            "suggested_value": item.suggested_value,
            "resolution": item.resolution,
            "corrected_value": item.corrected_value,
            "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
        }
        if item.kind == "merge":
            base["context"] = await self._merge_context(session, item)
        else:
            base["context"] = await self._field_context(session, item)
        return base

    async def _merge_context(self, session: AsyncSession, item: ReviewItem) -> dict[str, Any]:
        alias = await session.get(FundAlias, item.ref_id)
        candidates = item.suggested_value.get("candidates", []) if item.suggested_value else []
        return {
            "alias": alias.alias if alias else None,
            "candidates": candidates,
        }

    async def _field_context(self, session: AsyncSession, item: ReviewItem) -> dict[str, Any]:
        if item.ref_table == "monthly_returns":
            return await self._monthly_return_context(session, item.ref_id)
        if item.ref_table == "fund_facts":
            return await self._fund_fact_context(session, item.ref_id)
        return {}

    async def _monthly_return_context(
        self, session: AsyncSession, ref_id: uuid.UUID
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                select(MonthlyReturn, Document.name, Document.id, Fund.canonical_name)
                .join(FundShareClass, FundShareClass.id == MonthlyReturn.share_class_id)
                .join(Fund, Fund.id == FundShareClass.fund_id)
                .join(Document, Document.id == MonthlyReturn.source_document_id)
                .where(MonthlyReturn.id == ref_id)
            )
        ).first()
        if row is None:
            return {}
        mr, doc_name, doc_id, fund_name = row
        return {
            "value": float(mr.return_decimal),  # return_decimal is NOT NULL
            "year": mr.year,
            "month": mr.month,
            "is_estimate": mr.is_estimate,
            "quote": mr.source_quote,
            "page": mr.source_page,
            "document_id": str(doc_id),
            "document_name": doc_name,
            "fund_name": fund_name,
        }

    async def _fund_fact_context(self, session: AsyncSession, ref_id: uuid.UUID) -> dict[str, Any]:
        row = (
            await session.execute(
                select(FundFact, Document.name, Document.id, Fund.canonical_name)
                .join(Fund, Fund.id == FundFact.fund_id)
                .join(Document, Document.id == FundFact.source_document_id)
                .where(FundFact.id == ref_id)
            )
        ).first()
        if row is None:
            return {}
        ff, doc_name, doc_id, fund_name = row
        value: float | str | None
        if ff.value_numeric is not None:
            value = float(ff.value_numeric)
        else:
            value = ff.value_text
        return {
            "key": ff.key,
            "value": value,
            "quote": ff.source_quote,
            "page": ff.source_page,
            "document_id": str(doc_id),
            "document_name": doc_name,
            "fund_name": fund_name,
        }

    # ── tiny count helper ─────────────────────────────────────────────────────
    @staticmethod
    async def _count(session: AsyncSession, where: Any, *, model: Any = ReviewItem) -> int:
        stmt = select(func.count()).select_from(model)
        if where is not None:
            stmt = stmt.where(where)
        return int(await session.scalar(stmt) or 0)
