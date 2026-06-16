"""MemoryService — the agent-memory read/write side (Phase 1: recall + remember).

One async method per capability; each opens its own session via the injected factory (the
codebase convention — see ``FundsService`` / ``AskService``). ``recall`` is the retrieval
path; ``remember`` (extraction + dedup) is implemented here too.

Deliberate deviation from the plan's ``(session_factory, llm, clock)`` signature: this
service takes only ``(session_factory, llm)`` — NO ``clock``. Both temporal paths read time
from the DB instead of an injected clock. ``recall`` measures recency from the DB's ``now()``;
``remember``'s supersession stamps ``valid_to`` with ``func.now()``. The reason is a single
time source per bi-temporal interval: a superseded row's ``valid_to`` and its replacement's
``created_at`` (a ``server_default=now()``) sit on ONE temporal seam, so they must come from
ONE clock. Postgres ``now()`` is transaction-stable, making that seam exact (``old.valid_to ==
new.created_at``); an injected clock would drift against the DB ``server_default`` (in tests a
pinned fake clock predates DB now() and produces a negative/invisible interval; in prod, clock
skew opens gaps or two-live-rows-at-as_of overlaps). With both paths on DB time, ``clock`` is
unused, so it is dropped from the constructor entirely.
"""
from __future__ import annotations

import typing
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, CursorResult, Float, cast, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Memory, ReviewItem
from app.adapters.protocols import LLMClient
from app.core.errors import InvalidInputError, NotFoundError
from app.domain.memory_math import W_IMP, W_REC, W_REL, dedup_key
from app.features.memory.read_models import (
    ExtractedFact,
    MemoryExtraction,
    MemoryListResponse,
    MemoryOut,
    MemoryProvenance,
    RecalledMemory,
)

# Hybrid-score weights are single-sourced from app.domain.memory_math (W_REL/W_REC/W_IMP, the
# same constants memory_score uses as its defaults): memory_math stays the pure, documented
# form of the formula (unit-tested without a DB), while recall reproduces it as a SQL ORDER BY
# so the ranking happens in the database. Importing the constants means there is one source of
# truth for the weights rather than two literal copies to keep in sync.

# review_status values excluded from a LIVE recall only. 'corrected' = superseded by its fix;
# 'flagged' = the design's contradiction state (fail-closed: even though Phase-1 has no writer for
# it, a flagged row must never flow into a prompt as fully-trusted context). These are applied ONLY
# when as_of is None: an as_of (transaction-time) recall reconstructs what we KNEW at that instant
# from the pure temporal window, and a LATER correction (valid_to = correction-instant > as_of)
# must not retroactively erase a row that was live-and-trusted at as_of — the window alone already
# excludes it once as_of advances past valid_to. Applying the status filter unconditionally would
# let a present-day correction falsify a historical recall (the transaction-time guarantee broken).
_LIVE_EXCLUDED_REVIEW_STATUS = ("corrected", "flagged")

# Reason stamped on the retired row when a refined fact supersedes it (one of the Memory
# supersede_reason literals: refinement | contradiction | manual_correction | decayed).
_SUPERSEDE_REASON = "refinement"

# ReviewItem stamps for the fail-closed path. ``kind='merge'`` reuses the review-queue's
# existing "two rows that may be the same thing, a human must decide" semantics (see
# app/features/review/service.py); ``ref_table='memories'`` points the reviewer at this table.
_REVIEW_KIND = "merge"
_REVIEW_REF_TABLE = "memories"
_REVIEW_FAILING_CHECK = "ambiguous_memory_match"
# Fail-closed marker for the supersede liveness race (remember's retire-UPDATE matched 0 rows
# because a concurrent correct()/supersede retired the row between _live_matches and the UPDATE).
# Same merge-item shape as an ambiguous match — a human must reconcile the lost refinement.
_SUPERSEDE_CONFLICT_FAILING_CHECK = "concurrent_supersede_conflict"

# Stamps for the manual-correction path (``correct``). The retired row is marked
# ``review_status='corrected'`` (one of the values a LIVE recall excludes — see
# _LIVE_EXCLUDED_REVIEW_STATUS) and ``supersede_reason='manual_correction'`` (a
# Memory.supersede_reason literal), with NO successor row (``superseded_by`` stays NULL — a
# correction retires a fact, it does not refine it into a replacement). The audit ReviewItem is a
# ``kind='field'`` item (a human asserted ONE row is wrong, the field-item shape, vs the ``merge``
# ambiguity items _flag_conflict writes); ``ref_table='memories'`` points the reviewer at this
# table. It is born RESOLVED: the item records an ALREADY-MADE human decision (the correction just
# happened), not an open task, so it is stamped ``resolution`` + ``resolved_at`` at insert. This
# keeps it out of the review queue's ``unresolved`` counter (a correction should not look like a
# pending action) and mirrors ReviewService.resolve, which stamps ``item.resolution = action`` +
# ``item.resolved_at`` on resolution — we reuse the same vocabulary ('corrected', a ReviewItem
# resolution literal) since a correction IS a "corrected" resolution.
_CORRECTED_STATUS = "corrected"
_CORRECTION_REASON = "manual_correction"
_CORRECTION_REVIEW_KIND = "field"
_CORRECTION_FAILING_CHECK = "user_marked_incorrect"
# Born-resolved stamp for the correction audit item: it records a decision already taken (see
# above), so its resolution mirrors ReviewService.resolve's action vocabulary ('corrected').
_CORRECTION_RESOLUTION = "corrected"

# Durable-facts-only extraction prompt (Phase 1). Static text so OpenAI prefix-caching applies
# and the llm_calls prompt_version stays stable, matching app/features/pipeline/prompts.py.
_EXTRACT_SYSTEM = """\
You distill DURABLE memory for an investment-analyst assistant. Read one conversation turn
and return only facts worth remembering across future conversations — the standing context a
good analyst would carry in their head, not transient chatter.

EXTRACT (when present):
- The allocator's PREFERENCES — report format, level of detail, tone, preferred metrics
  (e.g. "prefers one-page summaries", "wants net-of-fee returns by default").
- MANDATE constraints — risk limits, allocation rules, exclusions, required approvals
  (e.g. "no single fund over 10% of the book", "ESG-screened only").
- WATCHLIST membership — which funds/entities the user is tracking or has asked to monitor.
- Entity ALIASES / resolutions — that two names refer to the same entity
  (e.g. "the macro fund" = "Aurelius Global Macro").

DO NOT EXTRACT:
- Point-in-time data values that live in the database with provenance — returns, NAVs, fees,
  AUM, dates of specific figures. Those are QUERIED on demand, not remembered; storing a
  remembered copy would go stale and contradict the system of record. (A standing PREFERENCE
  about such data — e.g. "always show fees net of incentive" — IS durable; the value itself
  is not.)
- One-off pleasantries, the user's current question, or anything true only for this turn.

For each fact:
- subject: the normalized entity key the fact is about (lowercase, e.g. "aurelius global
  macro"); use a short stable key like "client" for the allocator's own preferences/mandate.
- predicate: a short relation/attribute name (e.g. "redemption_frequency", "report_format",
  "watchlist_membership", "alias_of").
- fact_text: the fact as one self-contained sentence a future turn could read in isolation.
- importance: 1..10, where 10 is mandate-critical (a hard constraint) and 1 is incidental.

Most turns yield NOTHING durable — return an empty list rather than inventing a fact.
"""


class MemoryService:
    """Provenance-stamped semantic memory: recall (retrieval) + reinforcement on access."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | Callable[[], AsyncSession],
        llm: LLMClient,
    ) -> None:
        # No ``clock``: both temporal paths read DB time — see the module docstring for why.
        # The factory union mirrors the alias AskService holds (an async_sessionmaker OR a plain
        # ``() -> AsyncSession`` callable, e.g. the test session factory): both satisfy the only
        # use here — ``async with self._session_factory()`` — so AskService passes its own factory
        # straight through without a cast.
        self._session_factory = session_factory
        self._llm = llm

    async def recall(
        self,
        *,
        scopes: Sequence[tuple[str, uuid.UUID | None]],
        query_text: str,
        as_of: datetime | None = None,
        limit: int = 8,
    ) -> list[RecalledMemory]:
        """Embed the query, retrieve top-k LIVE in-scope memories by hybrid score, reinforce them.

        ``scopes`` is a read-scope UNION: each ``(scope_type, scope_id)`` pair is matched
        NULL-aware (``scope_id is None`` ⇒ the global/NULL bucket), and a memory is in range if it
        matches ANY pair (an OR over the pairs). This is the single-tenant cross-conversation
        lever: AskService recalls ``[("conversation", conversation_id), ("user", user_id)]`` so a
        conversation's own memories AND the durable user-scope facts both surface — without
        widening writes (those stay conversation-scoped; promotion to user scope is a phase-2
        lever). A single-pair list recovers the old single-scope behaviour exactly.

        ``as_of`` is transaction-time: when given, only memories with
        ``created_at <= as_of AND (valid_to IS NULL OR valid_to > as_of)`` are considered
        (point-in-time view); without it, only currently-live rows (``valid_to IS NULL``).

        Trust filtering is asymmetric by intent: a LIVE recall (``as_of is None``) also excludes
        ``review_status in ('corrected', 'flagged')`` — corrected rows were superseded, flagged
        rows are the contradiction state, neither should reach a prompt as trusted. An ``as_of``
        recall applies NO status filter: it reconstructs what was known/trusted at that instant
        purely from the temporal window, so a LATER correction (valid_to > as_of) can't falsify
        the historical view (the window already drops the row once as_of passes valid_to).

        Ordering is the Generative-Agents hybrid (relevance + recency + importance, weights
        per memory_math.memory_score). The returned ``score`` is the bare cosine similarity
        (``1 - cosine_distance``) — the hybrid only orders; per the plan the agent sees the
        relevance signal it can reason about, not the composite.

        Reinforcement (MemoryBank): the rows actually returned get ``strength += 1``,
        ``access_count += 1``, ``last_accessed = now()`` — but ONLY for a live recall
        (``as_of is None``). An ``as_of`` recall is a point-in-time audit/time-travel read, so
        it must not mutate live ranking state; bumping ``strength``/``last_accessed`` from a
        historical query would corrupt the present-day ordering of those memories. Recency is
        measured from the DB's ``now()`` (single time source — see the module docstring). Whatever
        was returned is reinforced, INCLUDING user-scope rows surfaced via the union — that is
        desired (a user-scope fact that proved relevant should strengthen).
        """
        vec = (await self._llm.embed([query_text]))[0]

        distance = Memory.embedding.cosine_distance(vec)
        relevance: ColumnElement[float] = (1.0 - distance).label("relevance")
        # days since last access, from the DB clock (single time source with last_accessed).
        # Clamp to ≥0 (``greatest(..., 0)``) BEFORE dividing — mirroring memory_math.recency's
        # ``max(t, 0)``: a future ``last_accessed`` (an out-of-band write, e.g. clock skew or a
        # manual backfill) makes the epoch delta negative, so -days_since/strength would be a
        # LARGE POSITIVE exponent and ``exp()`` would OVERFLOW in Postgres. Clamping days_since to
        # 0 there pins recency at exp(0)=1 (treated as "just accessed"), keeping it in (0,1].
        days_since = func.greatest(
            cast(func.extract("epoch", func.now() - Memory.last_accessed) / 86400.0, Float),
            0.0,
        )
        # Floor the (negative) exponent at -700 so exp() never underflows in Postgres for a
        # very stale last_accessed: exp(-700) ≈ 1e-304 (recency ≈ 0 there anyway, so the
        # ordering is unchanged). Together with the days_since≥0 clamp above this bounds BOTH ends
        # (memory_math.recency clamps t≥0; this also caps the exponent's magnitude for exp()).
        exponent = func.greatest(-days_since / func.greatest(Memory.strength, 1), -700.0)
        recency = func.exp(exponent)
        score = W_REL * (1.0 - distance) + W_REC * recency + W_IMP * (Memory.importance / 10.0)

        # This hybrid ORDER BY cannot use the HNSW index: pgvector's ANN index only accelerates
        # a bare ``embedding <=> q`` ordering, not a composite expression that also folds in
        # recency/importance — so recall is a seq scan + top-N sort. That is fine at phase-1
        # per-scope cardinality; if scopes grow, revisit with an ANN prefilter (take the top-N
        # by bare distance via the index, then re-rank that candidate set by the hybrid score).
        # ``Memory.id`` is a deterministic secondary sort: equal hybrid scores would otherwise
        # make which rows land in the LIMIT subset planner-dependent (house style engineers a
        # stable tie-break — cf. funds ``_primary_share_class``).
        stmt = (
            select(Memory.id, Memory.fact_text, Memory.subject, relevance)
            .where(
                _scope_union_match(scopes),
                Memory.embedding.is_not(None),
                *_live_status_filter(as_of),
                *_temporal_filter(as_of),
            )
            .order_by(score.desc(), Memory.id)
            .limit(limit)
        )

        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
            if not rows:
                return []

            # Reinforce only on live recalls. An as_of (point-in-time) recall is a read-only
            # audit/time-travel view, so it must leave strength/access_count/last_accessed
            # untouched — otherwise a historical query would mutate present-day ranking.
            if as_of is None:
                ids = [row[0] for row in rows]
                await session.execute(
                    update(Memory)
                    .where(Memory.id.in_(ids))
                    .values(
                        strength=Memory.strength + 1,
                        access_count=Memory.access_count + 1,
                        last_accessed=func.now(),
                    )
                )
                await session.commit()

        return [
            RecalledMemory(
                id=str(mem_id),
                fact_text=fact_text,
                subject=subject,
                score=float(rel),
            )
            for mem_id, fact_text, subject, rel in rows
        ]

    # ── audit/inspect surface (the list/inspect API + manual correction) ───────
    async def list_memories(
        self,
        *,
        scope_type: str,
        scope_id: uuid.UUID | None,
        include_superseded: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> MemoryListResponse:
        """Paginated in-scope memory listing for the audit UI, newest first.

        Live-only (``valid_to IS NULL``) unless ``include_superseded`` — the default view
        is the present-day memory; the toggle exposes the retired rows too (the bi-temporal
        history). ``total`` is the FULL count matching the filter, NOT the page size, so the
        UI can paginate (mirrors ``FundsService.list_funds`` returning the unpaginated total).

        Ordering is ``created_at DESC`` with ``id`` as a deterministic secondary tie-break —
        the same house-style stable tie-break ``recall`` engineers (equal ``created_at`` would
        otherwise make which rows land in a LIMIT page planner-dependent). Rows are mapped to
        the full provenance-stamped ``MemoryOut`` (vs recall's lean ``RecalledMemory``).
        """
        where: tuple[ColumnElement[bool], ...] = (
            Memory.scope_type == scope_type,
            _scope_id_match(scope_id),
        )
        if not include_superseded:
            where = (*where, Memory.valid_to.is_(None))

        async with self._session_factory() as session:
            total = int(
                await session.scalar(
                    select(func.count()).select_from(Memory).where(*where)
                )
                or 0
            )
            rows = (
                await session.scalars(
                    select(Memory)
                    .where(*where)
                    .order_by(Memory.created_at.desc(), Memory.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        return MemoryListResponse(items=[_to_memory_out(m) for m in rows], total=total)

    async def correct(self, memory_id: uuid.UUID) -> None:
        """Supersede a memory a human flagged as wrong, recording the correction for audit.

        Fail-closed + auditable: the memory is retired (``valid_to`` stamped with the DB clock
        ``func.now()`` — the single time source convention; ``review_status='corrected'`` so
        recall drops it; ``supersede_reason='manual_correction'``) and NO successor row is
        written (``superseded_by`` stays NULL — a correction removes a wrong fact, it does not
        refine it into a replacement). A ``ReviewItem`` is inserted so the queue is the durable
        record of the human's decision (``kind='field'``, ``ref_table='memories'``,
        ``failing_check='user_marked_incorrect'``, with the fact's text/scope/key in
        ``suggested_value`` so a reviewer sees what was corrected, not an opaque id). It is born
        RESOLVED (``resolution='corrected'`` + ``resolved_at=func.now()`` at insert): the item is
        an AUDIT of an already-made decision, not an open task, so it must not inflate the review
        queue's ``unresolved`` counter — a correction is done, not pending.

        Raises :class:`NotFoundError` for an unknown id (house convention — cf.
        ``ReviewService.resolve`` / ``FundsService.get_fund``).

        Correcting an already-retired memory is an EXPLICIT 422, not a silent no-op. ``correct``
        retires a LIVE memory, so any row that is already non-live (``valid_to IS NOT NULL``) is
        rejected — whether it was corrected by THIS path or superseded by ``remember``'s
        refinement. This is the plan's "already-corrected/superseded" decision, made explicit
        and tested, and it mirrors ``ReviewService.resolve`` raising ``InvalidInputError`` on an
        already-resolved item. Two concrete reasons it must reject rather than absorb: (1)
        re-stamping a dead row's ``valid_to`` to a later instant would corrupt its existing
        bi-temporal seam (``old.valid_to == successor.created_at`` for a refined row); (2) it
        would write a second, duplicate audit ReviewItem. The signal is the live/retired bit
        (``valid_to``), which subsumes ``review_status == 'corrected'``.

        Race-safe: the UPDATE itself is the liveness gate, not the pre-read. The pre-read serves
        only the 404 (unknown id) and the audit payload (the fact's text/scope/key); it does NOT
        decide liveness. Liveness is asserted by ``Memory.valid_to IS NULL`` in the UPDATE's
        WHERE, so two concurrent corrects of the same live row both pass any pre-read but the
        UPDATE row-locks the row and, under READ COMMITTED, the loser re-evaluates the predicate
        AFTER the winner committed ``valid_to`` → it matches 0 rows. ``rowcount == 0`` is then
        the non-live signal (422), and the audit ReviewItem is inserted ONLY after a winning
        ``rowcount == 1`` update — so the loser never re-stamps the seam and never writes a
        duplicate audit row (the exact corruptions this method promises to prevent), all in one
        session/commit (atomicity preserved).
        """
        async with self._session_factory() as session:
            # Pre-read serves the 404 + the audit payload only; it does NOT gate liveness (the
            # UPDATE's WHERE does — see below). A non-live row is allowed past here and is
            # rejected by rowcount==0, which is what makes concurrent corrects race-safe.
            mem = await session.get(Memory, memory_id)
            if mem is None:
                raise NotFoundError("memory not found", memory_id=str(memory_id))

            # ONE DB-time update that is ALSO the liveness gate: ``valid_to IS NULL`` in the WHERE
            # means a concurrent corrector that already retired the row leaves us matching 0 rows
            # (READ COMMITTED re-evaluates the predicate after the row lock). valid_to from
            # func.now() shares the single DB clock with every other temporal stamp in this
            # feature. No successor → superseded_by NULL.
            # An UPDATE returns a CursorResult at runtime; the cast lets mypy see ``rowcount``
            # (session.execute is typed Result[Any], which does not expose it). ``typing.cast``
            # is qualified because the bare ``cast`` in this module is SQLAlchemy's SQL CAST.
            result = typing.cast(
                "CursorResult[Any]",
                await session.execute(
                    update(Memory)
                    .where(Memory.id == memory_id, Memory.valid_to.is_(None))
                    .values(
                        valid_to=func.now(),
                        review_status=_CORRECTED_STATUS,
                        supersede_reason=_CORRECTION_REASON,
                    )
                ),
            )
            if result.rowcount == 0:
                # The row exists (pre-read found it) but was not live → already corrected or
                # superseded. Same 422 the old pre-read check raised, now race-safe.
                raise InvalidInputError(
                    "memory is not live (already corrected or superseded)",
                    memory_id=str(memory_id),
                    review_status=mem.review_status,
                )

            # Only AFTER a winning update (rowcount == 1) write the audit row, in the same
            # transaction: the loser of a race never reaches here, so no duplicate ReviewItem.
            # Born RESOLVED: this item records a decision the human ALREADY made (the correction
            # just committed), not an open task — so it stamps ``resolution`` + ``resolved_at`` at
            # insert (mirroring how ReviewService.resolve stamps a resolved item). Without this it
            # would sit forever in the review queue's ``unresolved`` count as a phantom open task
            # that no resolve path can legitimately close. ``func.now()`` keeps it on the single DB
            # clock, exactly like the ``valid_to`` stamped just above.
            session.add(
                ReviewItem(
                    kind=_CORRECTION_REVIEW_KIND,
                    ref_table=_REVIEW_REF_TABLE,
                    ref_id=memory_id,
                    failing_check=_CORRECTION_FAILING_CHECK,
                    resolution=_CORRECTION_RESOLUTION,
                    resolved_at=func.now(),
                    suggested_value={
                        "fact_text": mem.fact_text,
                        "scope_type": mem.scope_type,
                        "scope_id": str(mem.scope_id) if mem.scope_id is not None else None,
                        "subject": mem.subject,
                        "predicate": mem.predicate,
                    },
                )
            )
            await session.commit()

    # ── write path: extract + consolidate ──────────────────────────────────────
    async def extract(
        self, *, turn_text: str, model: str = "gpt-5.4-mini"
    ) -> list[ExtractedFact]:
        """Distill durable facts from one conversation turn via a structured-output call.

        No DB access — this is the pure LLM step; ``remember`` consolidates the result. Most
        turns yield an empty list (the prompt instructs the model not to invent facts).
        """
        res = await self._llm.extract_structured(
            schema=MemoryExtraction, system=_EXTRACT_SYSTEM, user_text=turn_text, model=model
        )
        return res.parsed.facts

    async def remember(
        self,
        *,
        scope_type: str,
        scope_id: uuid.UUID | None,
        facts: list[ExtractedFact],
        source_message_id: uuid.UUID | None = None,
        source_claim_id: uuid.UUID | None = None,
    ) -> int:
        """Consolidate facts into live memory (append+supersede). Returns count of rows written.

        Phase-1 consolidation is deterministic — no LLM judge. Per fact, keyed off the
        NORMALIZED ``(subject, predicate)`` (via ``memory_math.dedup_key``, the single source of
        truth for normalization — the same key the ``Memory`` column comments promise is stored):

        * **empty key** (normalized subject OR predicate OR stripped fact_text is "") → SKIP:
          not written, not counted, no ReviewItem (garbage extraction isn't human-actionable).
        * **0 live matches** → ADD a new live row.
        * **1 live match, identical ``fact_text``** → NOOP: bump the match's ``strength``; not counted.
        * **1 live match, different ``fact_text``** → SUPERSEDE: insert the new row, retire the old
          (``valid_to`` = DB ``func.now()``, ``superseded_by`` = new id, reason ``refinement``). The
          old row's text is never overwritten (append+supersede invariant).
        * **>1 live match** (only reachable through the partial-unique index's NULL holes, e.g.
          global scope with NULL ``scope_id``) → FAIL-CLOSED: write a ``ReviewItem`` flagging the
          conflict and SKIP the fact. We never guess which row to refine. Remaining facts proceed.

        ``importance`` is clamped to [1,10] at this write boundary (the extraction prompt asks for
        1..10 but the model can emit out-of-band values, and recall's score folds importance/10
        against relevance capped at 1.0 — an unclamped large importance would pin a memory above
        every perfectly-relevant one forever — the poisoning threat).

        The count is NEW rows inserted (ADD + supersede inserts); NOOP bumps, empty-key skips, and
        fail-closed skips do not count. Embeddings for every to-be-inserted row are computed in a
        single batched ``llm.embed`` up front (the texts are known before the per-fact branching).
        """
        if not facts:
            return 0

        # Batch every fact_text's embedding in one call: a fact only ever embeds its own verbatim
        # text (ADD and supersede both store fact_text), so embedding all of them up front is both
        # correct and the natural single round-trip. Unused vectors (NOOP/fail-closed facts) are
        # simply never read — cheaper than branching the embed call per fact.
        vectors = await self._llm.embed([f.fact_text for f in facts])

        written = 0
        async with self._session_factory() as session:
            for fact, vector in zip(facts, vectors, strict=True):
                # dedup_key normalizes subject/predicate (lowercase/strip) — the one source of
                # truth. scope_id is irrelevant to the normalized parts we match on; we scope the
                # query separately, so pass None for it here purely to reuse the same helper.
                _, _, subject, predicate = dedup_key(scope_type, None, fact.subject, fact.predicate)

                # Write-boundary guard against garbage extraction. An empty subject/predicate/text
                # all normalize to "" — which is NOT NULL, so an empty-key row WOULD join app-level
                # dedup and a later, unrelated empty-key fact would SILENTLY SUPERSEDE it (data
                # corruption masquerading as refinement). Skip such facts entirely: not written,
                # not counted, no ReviewItem (garbage isn't human-actionable; the prompt already
                # demands proper keys). Tested: a whitespace-only subject is dropped and a
                # pre-existing empty-key row is NOT superseded.
                if not subject or not predicate or not fact.fact_text.strip():
                    continue

                live = await self._live_matches(session, scope_type, scope_id, subject, predicate)

                if len(live) > 1:
                    await self._flag_conflict(session, live, fact)
                    continue

                # Clamp importance to the bounded-signals contract in memory_math (memory_score
                # folds importance/10 against relevance ≤ 1.0). Unclamped, importance=99 would
                # outrank every perfectly-relevant memory permanently (the poisoning threat).
                fact = fact.model_copy(update={"importance": min(max(fact.importance, 1), 10)})

                if not live:
                    self._add(session=session, scope_type=scope_type, scope_id=scope_id,
                              subject=subject, predicate=predicate, fact=fact, vector=vector,
                              source_message_id=source_message_id, source_claim_id=source_claim_id)
                    written += 1
                    await session.flush()
                    continue

                existing = live[0]
                if existing.fact_text == fact.fact_text:
                    existing.strength += 1  # NOOP: reinforce, do not insert.
                    await session.flush()
                    continue

                # SUPERSEDE. Retire the old row FIRST (set valid_to) and flush, so when the new
                # live row is inserted there is no second live row sharing the fully-keyed
                # (scope_type, scope_id, subject, predicate) — otherwise the uq_memory_live
                # partial-unique index rejects the transient two-live-rows state. superseded_by
                # is then back-filled once the new row has an id (a second, cheap flush).
                #
                # valid_to is stamped with the DB clock (func.now()) so old.valid_to ==
                # new.created_at EXACTLY on one bi-temporal seam — single time source, see the
                # module docstring.
                #
                # ``valid_to IS NULL`` in the WHERE is the liveness gate (same gate correct() uses):
                # ``existing`` came from _live_matches, but a concurrent correct()/supersede could
                # commit between that read and this UPDATE (READ COMMITTED), retiring the row. Then
                # this UPDATE matches 0 rows. WITHOUT the predicate we would silently re-stamp a
                # corrected row — flipping its supersede_reason manual_correction→refinement and
                # blowing past the human's correction. Fail-closed instead: rowcount==0 → write a
                # merge ReviewItem (a human reconciles the lost refinement), SKIP the fact (do NOT
                # insert the new row), and continue the batch. Remaining facts proceed.
                retire = typing.cast(
                    "CursorResult[Any]",
                    await session.execute(
                        update(Memory)
                        .where(Memory.id == existing.id, Memory.valid_to.is_(None))
                        .values(valid_to=func.now(), supersede_reason=_SUPERSEDE_REASON)
                    ),
                )
                if retire.rowcount == 0:
                    await self._flag_supersede_conflict(session, existing, fact)
                    continue
                await session.flush()
                new_row = self._add(session=session, scope_type=scope_type, scope_id=scope_id,
                                    subject=subject, predicate=predicate, fact=fact, vector=vector,
                                    source_message_id=source_message_id,
                                    source_claim_id=source_claim_id)
                await session.flush()
                existing.superseded_by = new_row.id
                written += 1
                await session.flush()

            await session.commit()
        return written

    async def _live_matches(
        self,
        session: AsyncSession,
        scope_type: str,
        scope_id: uuid.UUID | None,
        subject: str,
        predicate: str,
    ) -> list[Memory]:
        """LIVE rows in-scope whose stored (normalized) subject/predicate equal this fact's key.

        Ordered by ``created_at`` so the result is deterministic: the SUPERSEDE path takes
        ``live[0]`` (oldest), and the fail-closed path stamps ``live[0].id`` as the ReviewItem's
        ``ref_id`` — both must be stable rather than planner-dependent.
        """
        stmt = (
            select(Memory)
            .where(
                Memory.scope_type == scope_type,
                _scope_id_match(scope_id),
                Memory.subject == subject,
                Memory.predicate == predicate,
                Memory.valid_to.is_(None),
            )
            .order_by(Memory.created_at)
        )
        return list((await session.scalars(stmt)).all())

    @staticmethod
    def _add(
        session: AsyncSession,
        scope_type: str,
        scope_id: uuid.UUID | None,
        subject: str,
        predicate: str,
        fact: ExtractedFact,
        vector: list[float],
        source_message_id: uuid.UUID | None,
        source_claim_id: uuid.UUID | None,
    ) -> Memory:
        """Insert one live Memory (normalized key, verbatim text, embedded, provenance carried)."""
        row = Memory(
            scope_type=scope_type,
            scope_id=scope_id,
            fact_text=fact.fact_text,
            subject=subject,
            predicate=predicate,
            embedding=vector,
            importance=fact.importance,
            source_message_id=source_message_id,
            source_claim_id=source_claim_id,
        )
        session.add(row)
        return row

    @staticmethod
    async def _flag_conflict(
        session: AsyncSession, live: list[Memory], fact: ExtractedFact
    ) -> None:
        """Fail-closed: a ReviewItem flags an ambiguous multi-row match; the fact is skipped.

        Mirrors the review-queue conventions (``app/features/review``): ``kind='merge'`` (two+
        rows that may be the same thing — a human decides), ``ref_table='memories'`` and
        ``ref_id`` pointing at the first (oldest, by ``_live_matches`` ordering) conflicting row.
        We never auto-merge or guess which row to refine.

        ``suggested_value`` carries the FULL content needed to action this item, because the
        skipped fact is never written and extraction won't re-run — this queue row is the ONLY
        trace of the dropped fact. It records the incoming fact (``incoming_fact_text`` /
        ``incoming_importance``) and each conflicting row (``conflicting``: id + fact_text)
        alongside the bare ``memory_ids``, so a reviewer sees text, not just opaque ids.

        Note: a repeated re-assertion of an ambiguous key writes a DUPLICATE ReviewItem each time
        (no dedupe across calls). Accepted at phase-1 volume; queue-side dedupe is deferred.
        """
        session.add(
            ReviewItem(
                kind=_REVIEW_KIND,
                ref_table=_REVIEW_REF_TABLE,
                ref_id=live[0].id,
                failing_check=_REVIEW_FAILING_CHECK,
                suggested_value={
                    "memory_ids": [str(m.id) for m in live],
                    "incoming_fact_text": fact.fact_text,
                    "incoming_importance": fact.importance,
                    "conflicting": [
                        {"id": str(m.id), "fact_text": m.fact_text} for m in live
                    ],
                },
            )
        )
        await session.flush()

    @staticmethod
    async def _flag_supersede_conflict(
        session: AsyncSession, existing: Memory, fact: ExtractedFact
    ) -> None:
        """Fail-closed for the supersede liveness race: the matched live row was retired by a
        concurrent correct()/supersede between ``_live_matches`` and the retire-UPDATE, so the
        UPDATE matched 0 rows. We do NOT blindly re-retire it (that would overwrite the other
        transaction's outcome — e.g. flipping a manual_correction back to a refinement); instead a
        ``kind='merge'`` ReviewItem records the lost refinement for a human to reconcile, and the
        incoming fact is skipped (no new row inserted). Same merge-item shape as ``_flag_conflict``
        with ``failing_check='concurrent_supersede_conflict'`` so the reviewer sees WHY it was
        flagged; ``ref_id`` points at the now-retired row. As with ``_flag_conflict``, a repeated
        race writes a duplicate item (no cross-call dedupe) — accepted at phase-1 volume.
        """
        session.add(
            ReviewItem(
                kind=_REVIEW_KIND,
                ref_table=_REVIEW_REF_TABLE,
                ref_id=existing.id,
                failing_check=_SUPERSEDE_CONFLICT_FAILING_CHECK,
                suggested_value={
                    "memory_ids": [str(existing.id)],
                    "incoming_fact_text": fact.fact_text,
                    "incoming_importance": fact.importance,
                    "conflicting": [{"id": str(existing.id), "fact_text": existing.fact_text}],
                },
            )
        )
        await session.flush()


def _to_memory_out(mem: Memory) -> MemoryOut:
    """Map a ``Memory`` ORM row to the audit-surface ``MemoryOut`` (provenance nested).

    UUIDs and timestamps are serialised as strings (the read-model convention — ``MemoryOut``
    carries ``id``/``created_at``/``valid_to`` as ``str``); ``valid_to`` is ``None`` for a live
    row. ``scope_id`` / ``superseded_by`` are stringified UUIDs (``None`` for the global bucket
    and for non-superseded rows respectively); ``supersede_reason`` carries why a row was
    retired. Provenance is the nested ``MemoryProvenance`` mirroring the ORM source columns.
    """
    return MemoryOut(
        id=str(mem.id),
        scope_type=mem.scope_type,
        scope_id=str(mem.scope_id) if mem.scope_id is not None else None,
        mem_type=mem.mem_type,
        fact_text=mem.fact_text,
        subject=mem.subject,
        predicate=mem.predicate,
        importance=mem.importance,
        strength=mem.strength,
        access_count=mem.access_count,
        created_at=mem.created_at.isoformat() if mem.created_at is not None else None,
        valid_to=mem.valid_to.isoformat() if mem.valid_to is not None else None,
        review_status=mem.review_status,
        superseded_by=str(mem.superseded_by) if mem.superseded_by is not None else None,
        supersede_reason=mem.supersede_reason,
        provenance=MemoryProvenance(
            source_message_id=(
                str(mem.source_message_id) if mem.source_message_id is not None else None
            ),
            source_claim_id=(
                str(mem.source_claim_id) if mem.source_claim_id is not None else None
            ),
        ),
    )


def _scope_id_match(scope_id: uuid.UUID | None) -> ColumnElement[bool]:
    """Match the scope_id column, treating ``None`` as the global (NULL scope_id) bucket.

    The ``is_(None)`` branch documents the global-scope bucket explicitly; SQLAlchemy would
    coerce ``Memory.scope_id == None`` to ``IS NULL`` anyway, so this is for readability, not
    correctness.
    """
    if scope_id is None:
        return Memory.scope_id.is_(None)
    return Memory.scope_id == scope_id


def _scope_pair_match(scope_type: str, scope_id: uuid.UUID | None) -> ColumnElement[bool]:
    """Match ONE (scope_type, scope_id) pair: exact scope_type AND NULL-aware scope_id."""
    return (Memory.scope_type == scope_type) & _scope_id_match(scope_id)


def _scope_union_match(
    scopes: Sequence[tuple[str, uuid.UUID | None]],
) -> ColumnElement[bool]:
    """OR over the read scopes: a memory matches if it is in ANY (scope_type, scope_id) pair.

    Each pair is matched exactly + NULL-aware (``_scope_pair_match``), so a conversation scope and
    the single-tenant user scope can be unioned without one leaking the other's rows (the
    scope_type equality keeps the buckets disjoint). The pairs come from the small, caller-fixed
    set AskService passes, never user input, so this is not an unbounded OR.
    """
    return or_(*(_scope_pair_match(st, sid) for st, sid in scopes))


def _live_status_filter(as_of: datetime | None) -> tuple[ColumnElement[bool], ...]:
    """Trust filter applied to LIVE recalls only (see ``recall``'s docstring + X1).

    For a live recall (``as_of is None``) exclude ``review_status in ('corrected','flagged')`` so
    superseded/contradiction rows never reach a prompt as trusted. For an ``as_of`` recall return
    NO predicate: the temporal window alone defines what was known/trusted at that instant, and a
    later correction must not retroactively falsify it (transaction-time guarantee).
    """
    if as_of is None:
        return (Memory.review_status.notin_(_LIVE_EXCLUDED_REVIEW_STATUS),)
    return ()


def _temporal_filter(as_of: datetime | None) -> tuple[ColumnElement[bool], ...]:
    """Live-only (no as_of) or transaction-time point-in-time window (with as_of)."""
    if as_of is None:
        return (Memory.valid_to.is_(None),)
    return (
        Memory.created_at <= as_of,
        (Memory.valid_to.is_(None)) | (Memory.valid_to > as_of),
    )
