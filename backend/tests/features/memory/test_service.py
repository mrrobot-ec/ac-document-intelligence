"""MemoryService.recall against real Postgres (rolled back) + FakeLLM.

Schema note: these tests run against a ``Base.metadata.create_all`` schema (see
``tests/conftest.py``), which has NO HNSW index on ``memories.embedding`` — recall does an
exact sequential scan here, which is correct and deterministic for small seeds. Production
gets the HNSW index from the Alembic migration, but recall's hybrid ORDER BY (relevance +
recency + importance) can't use that index anyway — pgvector's ANN index only accelerates a
bare ``embedding <=> q`` ordering — so this query is a seq scan + top-N sort in production
too, and these tests exercise the identical plan. (Where HNSW *is* usable it is an
approximate index and CAN change which rows come back, not merely the plan — so this is not a
claim that an index never affects results, only that it doesn't here.)

FakeLLM.embed is deterministic per text, so a memory's embedding is identical to the
embedding of a query equal to its ``fact_text`` → cosine similarity 1.0 (self-match). Seeds
share equal importance and do NOT pin ``last_accessed`` (all get DB ``now()`` at ~one
instant → equal recency), so cosine relevance alone decides ordering.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.adapters.orm import Memory, ReviewItem
from app.core.errors import InvalidInputError, NotFoundError
from app.features.memory.read_models import ExtractedFact
from app.features.memory.service import MemoryService
from tests.fakes import FakeLLM
from tests.features.memory.seeding import seed_memory

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _service(session_factory, llm: FakeLLM) -> MemoryService:
    """Build the service under test (no clock — recall measures recency from DB now())."""
    return MemoryService(session_factory, llm)


async def test_recall_ranks_exact_text_match_first(seed, session_factory):
    """The memory whose fact_text equals the query embeds identically → cosine 1.0 → first."""
    llm = FakeLLM()
    user = uuid.uuid4()
    target = "Apple was founded in 1976."
    await seed_memory(seed, scope_id=user, fact_text="Tesla makes electric cars.",
                      subject="tesla", predicate="makes", llm=llm)
    await seed_memory(seed, scope_id=user, fact_text=target,
                      subject="apple", predicate="founded", llm=llm)
    await seed_memory(seed, scope_id=user, fact_text="Microsoft sells Windows.",
                      subject="microsoft", predicate="sells", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text=target
    )

    assert len(out) == 3
    assert out[0].fact_text == target
    assert out[0].subject == "apple"
    # score is the cosine similarity (1 - distance); self-match is ~1.0.
    assert out[0].score == pytest.approx(1.0, abs=1e-6)
    # …and strictly the best of the three.
    assert out[0].score > out[1].score


async def test_recall_respects_limit(seed, session_factory):
    """limit caps the count AND keeps the BEST k: the exact-text self-match ranks first."""
    llm = FakeLLM()
    user = uuid.uuid4()
    for i in range(5):
        await seed_memory(seed, scope_id=user, fact_text=f"Fact number {i}.",
                          subject=f"s{i}", predicate="is", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Fact number 2.", limit=2
    )
    assert len(out) == 2
    # Not merely capped: the kept rows are the best-ranked. The query equals "Fact number 2.",
    # whose embedding is identical → cosine 1.0 → it must be the first of the returned 2.
    assert out[0].fact_text == "Fact number 2."
    assert out[0].score == pytest.approx(1.0, abs=1e-6)


async def test_recall_scope_filter_excludes_other_scope_id(seed, session_factory):
    """A memory in a different scope_id (same scope_type) is not recalled."""
    llm = FakeLLM()
    mine = uuid.uuid4()
    theirs = uuid.uuid4()
    text = "Shared fact text."
    await seed_memory(seed, scope_id=mine, fact_text=text, subject="x", predicate="is", llm=llm)
    await seed_memory(seed, scope_id=theirs, fact_text=text, subject="x", predicate="is", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", mine)], query_text=text
    )
    assert len(out) == 1


async def test_recall_scope_filter_excludes_other_scope_type(seed, session_factory):
    """Same scope_id but a different scope_type is not recalled."""
    llm = FakeLLM()
    sid = uuid.uuid4()
    text = "Scoped by type."
    await seed_memory(seed, scope_type="user", scope_id=sid, fact_text=text,
                      subject="x", predicate="is", llm=llm)
    await seed_memory(seed, scope_type="conversation", scope_id=sid, fact_text=text,
                      subject="x", predicate="is", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", sid)], query_text=text
    )
    assert len(out) == 1
    assert out[0].score == pytest.approx(1.0, abs=1e-6)


async def test_recall_empty_scope_returns_empty_list(seed, session_factory):
    """No in-scope memories → []  (and no UPDATE branch executed)."""
    llm = FakeLLM()
    out = await _service(session_factory, llm).recall(
        scopes=[("user", uuid.uuid4())], query_text="anything"
    )
    assert out == []


async def test_recall_excludes_null_embedding(seed, session_factory):
    """A memory with no embedding can't be scored → excluded."""
    llm = FakeLLM()
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Has embedding.",
                      subject="a", predicate="is", llm=llm)
    # No llm + embedding=None → NULL embedding column.
    await seed_memory(seed, scope_id=user, fact_text="No embedding.",
                      subject="b", predicate="is", embedding=None)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="No embedding."
    )
    assert [m.fact_text for m in out] == ["Has embedding."]


async def test_recall_excludes_corrected_and_flagged_review_status(seed, session_factory):
    """A LIVE recall excludes BOTH review_status='corrected' AND 'flagged' (only 'active' stays).

    'corrected' = superseded by its fix; 'flagged' = the design's contradiction state. Both are
    fail-closed out of live recall so neither reaches a prompt as fully-trusted context (X1b).
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Good memory.",
                      subject="a", predicate="is", llm=llm, review_status="active")
    await seed_memory(seed, scope_id=user, fact_text="Corrected memory.",
                      subject="b", predicate="is", llm=llm, review_status="corrected")
    await seed_memory(seed, scope_id=user, fact_text="Flagged memory.",
                      subject="c", predicate="is", llm=llm, review_status="flagged")

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Corrected memory."
    )
    texts = {m.fact_text for m in out}
    assert "Corrected memory." not in texts
    assert "Flagged memory." not in texts
    assert texts == {"Good memory."}


async def test_recall_excludes_superseded_when_no_as_of(seed, session_factory):
    """Without as_of, only LIVE (valid_to IS NULL) memories are recalled."""
    llm = FakeLLM()
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Live fact.",
                      subject="a", predicate="is", llm=llm, valid_to=None)
    await seed_memory(seed, scope_id=user, fact_text="Superseded fact.",
                      subject="b", predicate="is", llm=llm,
                      valid_to=datetime(2026, 1, 1, tzinfo=UTC))

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Superseded fact."
    )
    assert [m.fact_text for m in out] == ["Live fact."]


async def test_recall_as_of_transaction_time_window(seed, session_factory):
    """as_of selects memories created at/before it AND live at it (valid_to IS NULL or > as_of).

    Boundaries follow the ``created_at <= as_of`` / ``valid_to > as_of`` convention, so a row
    whose ``created_at`` exactly equals ``as_of`` is INCLUDED and a row whose ``valid_to``
    exactly equals ``as_of`` is EXCLUDED.

    Timeline (transaction time), as_of = 2026-05-01:
      * 'old live'        created 2026-01-01, valid_to NULL        → in window (OR-null branch)
      * 'superseded'      created 2026-01-01, valid_to 2026-06-01  → in window (valid_to > as_of)
      * 'created at as_of' created 2026-05-01, valid_to NULL       → in window (created_at == as_of, <=)
      * 'future'          created 2026-09-01, valid_to NULL        → excluded (created_at > as_of)
      * 'retired early'   created 2026-01-01, valid_to 2026-02-01  → excluded (valid_to <= as_of)
      * 'valid_to at as_of' created 2026-01-01, valid_to 2026-05-01 → excluded (valid_to == as_of, not >)
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    jan = datetime(2026, 1, 1, tzinfo=UTC)
    as_of = datetime(2026, 5, 1, tzinfo=UTC)

    await seed_memory(seed, scope_id=user, fact_text="old live", subject="a", predicate="is",
                      llm=llm, created_at=jan, valid_to=None)
    await seed_memory(seed, scope_id=user, fact_text="superseded", subject="b", predicate="is",
                      llm=llm, created_at=jan, valid_to=datetime(2026, 6, 1, tzinfo=UTC))
    # Boundary: created_at exactly == as_of is included (<=).
    await seed_memory(seed, scope_id=user, fact_text="created at as_of", subject="e", predicate="is",
                      llm=llm, created_at=as_of, valid_to=None)
    await seed_memory(seed, scope_id=user, fact_text="future", subject="c", predicate="is",
                      llm=llm, created_at=datetime(2026, 9, 1, tzinfo=UTC), valid_to=None)
    await seed_memory(seed, scope_id=user, fact_text="retired early", subject="d", predicate="is",
                      llm=llm, created_at=jan, valid_to=datetime(2026, 2, 1, tzinfo=UTC))
    # Boundary: valid_to exactly == as_of is excluded (window needs valid_to > as_of).
    await seed_memory(seed, scope_id=user, fact_text="valid_to at as_of", subject="f", predicate="is",
                      llm=llm, created_at=jan, valid_to=as_of)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="anything", as_of=as_of
    )
    assert {m.fact_text for m in out} == {"old live", "superseded", "created at as_of"}


async def test_recall_bumps_strength_access_count_and_last_accessed(seed, session_factory):
    """Recall reinforces ONLY the returned memories: strength++ , access_count++ , last_accessed=now."""
    llm = FakeLLM()
    user = uuid.uuid4()
    # last_accessed pinned to 2020-01-01 (~6 years stale): days_since/strength is far past 700,
    # so this is also what exercises recall's -700 exp() underflow floor in the SQL recency term
    # (greatest(..., -700.0)). The recall still succeeds and ranks correctly — recency ≈ 0 there.
    before = datetime(2020, 1, 1, tzinfo=UTC)
    hit = await seed_memory(seed, scope_id=user, fact_text="Recalled fact.",
                            subject="a", predicate="is", llm=llm,
                            strength=3, access_count=7, last_accessed=before)
    # A different scope's memory must NOT be touched.
    other = await seed_memory(seed, scope_id=uuid.uuid4(), fact_text="Untouched fact.",
                              subject="b", predicate="is", llm=llm,
                              strength=3, access_count=7, last_accessed=before)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Recalled fact.", limit=1
    )
    assert [m.id for m in out] == [str(hit.id)]

    # Re-read via Core column selects (same connection): these bypass the seed session's
    # identity-map cache, so we observe the freshly committed service-session UPDATE rather
    # than the stale ORM instances flushed at seed time.
    rows = (
        await seed.execute(
            select(Memory.id, Memory.strength, Memory.access_count, Memory.last_accessed)
            .where(Memory.id.in_([hit.id, other.id]))
        )
    ).all()
    by_id = {row.id: row for row in rows}

    bumped = by_id[hit.id]
    assert bumped.strength == 4
    assert bumped.access_count == 8
    assert bumped.last_accessed > before

    untouched = by_id[other.id]
    assert untouched.strength == 3
    assert untouched.access_count == 7
    assert untouched.last_accessed == before


async def test_recall_only_bumps_returned_when_limited(seed, session_factory):
    """With limit < matches, only the rows actually returned get reinforced."""
    llm = FakeLLM()
    user = uuid.uuid4()
    before = datetime(2020, 1, 1, tzinfo=UTC)
    target = "The exact query fact."
    hit = await seed_memory(seed, scope_id=user, fact_text=target, subject="a", predicate="is",
                            llm=llm, strength=1, access_count=0, last_accessed=before)
    miss = await seed_memory(seed, scope_id=user, fact_text="A very different statement entirely.",
                             subject="b", predicate="is", llm=llm,
                             strength=1, access_count=0, last_accessed=before)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text=target, limit=1
    )
    assert [m.id for m in out] == [str(hit.id)]

    rows = (
        await seed.execute(
            select(Memory.id, Memory.access_count, Memory.last_accessed)
            .where(Memory.id.in_([hit.id, miss.id]))
        )
    ).all()
    by_id = {row.id: row for row in rows}
    assert by_id[hit.id].access_count == 1
    # The lower-ranked, not-returned memory is left alone.
    assert by_id[miss.id].access_count == 0
    assert by_id[miss.id].last_accessed == before


async def test_recall_global_scope_null_scope_id(seed, session_factory):
    """scope_id=None (global scope) matches the NULL-scope_id rows, not user-scoped ones."""
    llm = FakeLLM()
    text = "Global truth."
    await seed_memory(seed, scope_type="global", scope_id=None, fact_text=text,
                      subject="x", predicate="is", llm=llm)
    await seed_memory(seed, scope_type="global", scope_id=uuid.uuid4(), fact_text=text,
                      subject="x", predicate="is", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("global", None)], query_text=text
    )
    assert len(out) == 1
    assert out[0].score == pytest.approx(1.0, abs=1e-6)


async def test_recall_as_of_excludes_future_only(seed, session_factory):
    """A single future-created live memory under as_of yields [] (created_at > as_of branch)."""
    llm = FakeLLM()
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Created later.", subject="a", predicate="is",
                      llm=llm, created_at=datetime(2026, 9, 1, tzinfo=UTC), valid_to=None)
    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Created later.",
        as_of=datetime(2026, 5, 1, tzinfo=UTC),
    )
    assert out == []


async def test_recall_as_of_does_not_reinforce(seed, session_factory):
    """An as_of (point-in-time/audit) recall RETURNS the memory but must NOT mutate ranking state.

    A historical read bumping strength/access_count/last_accessed would corrupt present-day
    ordering, so reinforcement is gated to ``as_of is None``. Here the row is in-window and
    returned, yet its strength/access_count/last_accessed are unchanged afterward.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    before = datetime(2020, 1, 1, tzinfo=UTC)
    created = datetime(2026, 1, 1, tzinfo=UTC)
    hit = await seed_memory(seed, scope_id=user, fact_text="Historical fact.",
                            subject="a", predicate="is", llm=llm,
                            strength=3, access_count=7, last_accessed=before,
                            created_at=created, valid_to=None)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Historical fact.",
        as_of=datetime(2026, 5, 1, tzinfo=UTC),
    )
    # The memory IS recalled (in-window) — this is not the empty-result path.
    assert [m.id for m in out] == [str(hit.id)]

    row = (
        await seed.execute(
            select(Memory.strength, Memory.access_count, Memory.last_accessed)
            .where(Memory.id == hit.id)
        )
    ).one()
    # No reinforcement: the audit read left live ranking state exactly as seeded.
    assert row.strength == 3
    assert row.access_count == 7
    assert row.last_accessed == before


async def test_recall_as_of_not_falsified_by_a_later_correction(seed, session_factory):
    """A correction made TODAY must not erase a row from an as_of recall in the PAST (X1).

    Transaction-time guarantee: an as_of recall reconstructs what we KNEW at that instant. A row
    that was live (and trusted) at as_of, then corrected later (valid_to = correction-instant >
    as_of), is still in the as_of window — the later transaction can't change history. The status
    filter is therefore NOT applied to as_of recalls; only the temporal window decides. The SAME
    row is excluded from a LIVE recall (it is now corrected + retired).

    Timeline: the fact is seeded live at jan; as_of = may (the fact is live & active at may); we
    then ``correct`` it (stamps valid_to=now() ≫ may, review_status='corrected'). The as_of=may
    recall STILL returns it; a live recall does not.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    jan = datetime(2026, 1, 1, tzinfo=UTC)
    as_of = datetime(2026, 5, 1, tzinfo=UTC)
    target = "Known at as_of."
    mem = await seed_memory(seed, scope_id=user, fact_text=target, subject="a", predicate="is",
                            llm=llm, created_at=jan, valid_to=None)
    svc = _service(session_factory, llm)

    # The correction happens "today" — well after as_of (valid_to = func.now() ≫ may).
    await svc.correct(mem.id)

    # as_of recall: the row was live-and-trusted at may, so a later correction must not falsify it.
    past = await svc.recall(scopes=[("user", user)], query_text=target, as_of=as_of)
    assert [m.id for m in past] == [str(mem.id)]

    # live recall: the same row is now corrected + retired → excluded.
    live = await svc.recall(scopes=[("user", user)], query_text=target)
    assert live == []


async def test_recall_future_last_accessed_does_not_overflow(seed, session_factory):
    """A future ``last_accessed`` (out-of-band write) must not overflow exp() in the SQL recency
    term — the days_since≥0 clamp pins recency at exp(0)=1 there, so recall still succeeds (X5).

    Without the clamp, -days_since/strength would be a large POSITIVE exponent (days_since < 0) and
    Postgres ``exp()`` would raise a numeric-overflow error, failing the whole recall.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    # last_accessed ~100 years in the future → epoch delta strongly negative.
    future = datetime(2125, 1, 1, tzinfo=UTC)
    hit = await seed_memory(seed, scope_id=user, fact_text="Future-stamped fact.",
                            subject="a", predicate="is", llm=llm, last_accessed=future)

    out = await _service(session_factory, llm).recall(
        scopes=[("user", user)], query_text="Future-stamped fact."
    )
    # No overflow: the recall returned the row and ranked it (self-match cosine ≈ 1.0).
    assert [m.id for m in out] == [str(hit.id)]
    assert out[0].score == pytest.approx(1.0, abs=1e-6)


# ── recall: read-scope UNION (X4 cross-conversation) ──────────────────────────
async def test_recall_scope_union_surfaces_user_and_conversation(seed, session_factory):
    """A recall over [conversation, user] surfaces BOTH scopes' memories in one block (X4).

    This is the cross-conversation lever: a durable user-scope fact (the seeded "the macro fund"
    style alias) reaches a conversation recall alongside that conversation's own memories.
    """
    llm = FakeLLM()
    conv = uuid.uuid4()
    user = uuid.uuid4()
    await seed_memory(seed, scope_type="conversation", scope_id=conv,
                      fact_text="Conversation-local note.", subject="a", predicate="is", llm=llm)
    await seed_memory(seed, scope_type="user", scope_id=user,
                      fact_text="'the macro fund' means Aurelius.", subject="the macro fund",
                      predicate="alias_of", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("conversation", conv), ("user", user)], query_text="anything"
    )
    assert {m.fact_text for m in out} == {
        "Conversation-local note.",
        "'the macro fund' means Aurelius.",
    }


async def test_recall_scope_union_does_not_leak_other_conversation(seed, session_factory):
    """The union is exact per pair: a DIFFERENT conversation's memories never leak in (X4).

    Unioning [conversation=mine, user] must not pull in conversation=theirs — scope_type+scope_id
    equality keeps the buckets disjoint.
    """
    llm = FakeLLM()
    mine = uuid.uuid4()
    theirs = uuid.uuid4()
    user = uuid.uuid4()
    await seed_memory(seed, scope_type="conversation", scope_id=mine,
                      fact_text="My conversation fact.", subject="a", predicate="is", llm=llm)
    await seed_memory(seed, scope_type="conversation", scope_id=theirs,
                      fact_text="Their conversation fact.", subject="b", predicate="is", llm=llm)
    await seed_memory(seed, scope_type="user", scope_id=user,
                      fact_text="A user-scope fact.", subject="c", predicate="is", llm=llm)

    out = await _service(session_factory, llm).recall(
        scopes=[("conversation", mine), ("user", user)], query_text="anything"
    )
    texts = {m.fact_text for m in out}
    assert texts == {"My conversation fact.", "A user-scope fact."}
    assert "Their conversation fact." not in texts


# ── list_memories (the audit/inspect surface) ─────────────────────────────────
async def test_list_memories_orders_created_at_desc_with_provenance(seed, session_factory):
    """Newest-first, mapped to the full MemoryOut shape including nested provenance.

    No llm needed (list is a pure read); embedding is irrelevant to listing, so rows are seeded
    with explicit created_at to assert the DESC ordering deterministically.
    """
    user = uuid.uuid4()
    old = await seed_memory(seed, scope_id=user, fact_text="Older fact.", subject="a",
                            predicate="is", importance=4, strength=2, access_count=1,
                            created_at=datetime(2026, 1, 1, tzinfo=UTC))
    new = await seed_memory(seed, scope_id=user, fact_text="Newer fact.", subject="b",
                            predicate="is", created_at=datetime(2026, 3, 1, tzinfo=UTC))

    res = await _service(session_factory, FakeLLM()).list_memories(
        scope_type="user", scope_id=user
    )

    assert res.total == 2
    assert [m.id for m in res.items] == [str(new.id), str(old.id)]  # created_at DESC
    first = res.items[0]
    assert first.fact_text == "Newer fact."
    assert first.subject == "b"
    assert first.review_status == "active"
    assert first.valid_to is None
    # full MemoryOut surface, provenance nested (no source rows seeded → both None)
    assert first.mem_type == "semantic"
    assert first.provenance.source_message_id is None
    assert first.provenance.source_claim_id is None
    older = res.items[1]
    assert older.importance == 4
    assert older.strength == 2
    assert older.access_count == 1


async def test_list_memories_excludes_superseded_by_default(seed, session_factory):
    """Default view is live-only (valid_to IS NULL); the retired row is hidden and not counted."""
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Live.", subject="a", predicate="is")
    await seed_memory(seed, scope_id=user, fact_text="Retired.", subject="b", predicate="is",
                      valid_to=datetime(2026, 1, 1, tzinfo=UTC))

    res = await _service(session_factory, FakeLLM()).list_memories(
        scope_type="user", scope_id=user
    )
    assert res.total == 1
    assert [m.fact_text for m in res.items] == ["Live."]


async def test_list_memories_include_superseded_shows_all(seed, session_factory):
    """include_superseded=True surfaces retired rows too, and total counts them."""
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Live.", subject="a", predicate="is")
    await seed_memory(seed, scope_id=user, fact_text="Retired.", subject="b", predicate="is",
                      valid_to=datetime(2026, 1, 1, tzinfo=UTC))

    res = await _service(session_factory, FakeLLM()).list_memories(
        scope_type="user", scope_id=user, include_superseded=True
    )
    assert res.total == 2
    assert {m.fact_text for m in res.items} == {"Live.", "Retired."}


async def test_list_memories_pagination_total_is_full_count(seed, session_factory):
    """limit/offset page the rows, but total stays the FULL filtered count (not the page size)."""
    user = uuid.uuid4()
    for i in range(5):
        await seed_memory(seed, scope_id=user, fact_text=f"Fact {i}.", subject=f"s{i}",
                          predicate="is", created_at=datetime(2026, 1, i + 1, tzinfo=UTC))

    page = await _service(session_factory, FakeLLM()).list_memories(
        scope_type="user", scope_id=user, limit=2, offset=1
    )
    assert page.total == 5             # full count, independent of the page window
    assert len(page.items) == 2
    # created_at DESC: Fact 4, Fact 3, Fact 2, Fact 1, Fact 0 → offset 1 limit 2 = Fact 3, Fact 2
    assert [m.fact_text for m in page.items] == ["Fact 3.", "Fact 2."]


async def test_list_memories_scopes_by_type_and_id(seed, session_factory):
    """Listing is scoped: a different scope_id (or a global NULL bucket) is excluded."""
    mine = uuid.uuid4()
    await seed_memory(seed, scope_id=mine, fact_text="Mine.", subject="a", predicate="is")
    await seed_memory(seed, scope_id=uuid.uuid4(), fact_text="Theirs.", subject="b", predicate="is")
    await seed_memory(seed, scope_type="global", scope_id=None, fact_text="Global.",
                      subject="c", predicate="is")

    res = await _service(session_factory, FakeLLM()).list_memories(
        scope_type="user", scope_id=mine
    )
    assert res.total == 1
    assert [m.fact_text for m in res.items] == ["Mine."]


async def test_list_memories_global_scope_null_id(seed, session_factory):
    """scope_id=None lists the global (NULL scope_id) bucket, not user-scoped rows."""
    await seed_memory(seed, scope_type="global", scope_id=None, fact_text="Global.",
                      subject="a", predicate="is")
    await seed_memory(seed, scope_type="global", scope_id=uuid.uuid4(), fact_text="Scoped global.",
                      subject="b", predicate="is")

    res = await _service(session_factory, FakeLLM()).list_memories(
        scope_type="global", scope_id=None
    )
    assert res.total == 1
    assert [m.fact_text for m in res.items] == ["Global."]


# ── correct (manual correction: supersede + audit) ────────────────────────────
async def test_correct_supersedes_and_writes_review_item(seed, session_factory):
    """correct retires the row (valid_to set, review_status='corrected', reason, NO successor)
    and writes an auditable field ReviewItem carrying the fact's text/scope/key."""
    user = uuid.uuid4()
    mem = await seed_memory(seed, scope_id=user, fact_text="Wrong fact.", subject="apple",
                            predicate="founded", importance=6)

    await _service(session_factory, FakeLLM()).correct(mem.id)

    # Re-read via Core (bypass the seed identity map) to see the committed service UPDATE.
    row = (
        await seed.execute(
            select(Memory.valid_to, Memory.review_status, Memory.supersede_reason,
                   Memory.superseded_by)
            .where(Memory.id == mem.id)
        )
    ).one()
    assert row.valid_to is not None
    assert row.review_status == "corrected"
    assert row.supersede_reason == "manual_correction"
    assert row.superseded_by is None  # a correction has no successor row

    items = (
        await seed.execute(select(ReviewItem).where(ReviewItem.ref_id == mem.id))
    ).scalars().all()
    assert len(items) == 1
    item = items[0]
    assert item.kind == "field"
    assert item.ref_table == "memories"
    assert item.failing_check == "user_marked_incorrect"
    assert item.suggested_value["fact_text"] == "Wrong fact."
    assert item.suggested_value["scope_type"] == "user"
    assert item.suggested_value["scope_id"] == str(user)
    assert item.suggested_value["subject"] == "apple"
    assert item.suggested_value["predicate"] == "founded"
    # Born RESOLVED (X2a): the audit item records an already-made decision, so it must NOT sit in
    # the review queue's unresolved count as a phantom open task.
    assert item.resolution == "corrected"
    assert item.resolved_at is not None


async def test_correct_global_scope_null_scope_id_in_audit(seed, session_factory):
    """A global (NULL scope_id) memory records scope_id=None in the audit item (no crash)."""
    mem = await seed_memory(seed, scope_type="global", scope_id=None, fact_text="Global wrong.",
                            subject="x", predicate="is")

    await _service(session_factory, FakeLLM()).correct(mem.id)

    item = (
        await seed.execute(select(ReviewItem).where(ReviewItem.ref_id == mem.id))
    ).scalars().one()
    assert item.suggested_value["scope_id"] is None
    assert item.suggested_value["scope_type"] == "global"


async def test_correct_unknown_id_raises_not_found(session_factory):
    """Unknown memory id → NotFoundError (house 404 convention)."""
    with pytest.raises(NotFoundError):
        await _service(session_factory, FakeLLM()).correct(uuid.uuid4())


async def test_correct_already_corrected_raises_invalid_input(seed, session_factory):
    """Double-correct is an EXPLICIT 422, not a silent no-op (mirrors review double-resolve).

    The decision: re-correcting would write a second duplicate audit item and re-stamp valid_to,
    so it is rejected. After the rejection, exactly ONE audit item exists (the original).
    """
    user = uuid.uuid4()
    mem = await seed_memory(seed, scope_id=user, fact_text="Wrong.", subject="a", predicate="is")
    svc = _service(session_factory, FakeLLM())
    await svc.correct(mem.id)

    with pytest.raises(InvalidInputError):
        await svc.correct(mem.id)

    # the rejected second correction did not add a duplicate audit item
    items = (
        await seed.execute(select(ReviewItem).where(ReviewItem.ref_id == mem.id))
    ).scalars().all()
    assert len(items) == 1


async def test_correct_already_superseded_by_refinement_raises(seed, session_factory):
    """A row retired by remember's refinement (valid_to set, review_status still 'active') is
    non-live, so correcting it is rejected too — the guard keys on the live/retired bit, not
    only on review_status='corrected'."""
    user = uuid.uuid4()
    superseded = await seed_memory(
        seed, scope_id=user, fact_text="Refined away.", subject="a", predicate="is",
        review_status="active", valid_to=datetime(2026, 1, 1, tzinfo=UTC),
    )
    with pytest.raises(InvalidInputError):
        await _service(session_factory, FakeLLM()).correct(superseded.id)


async def test_list_memories_surfaces_supersede_audit_fields(seed, session_factory):
    """include_superseded exposes WHY a row was retired + its successor on MemoryOut (F5b).

    Two retirement shapes are asserted via the real write paths (not hand-seeded valid_to):
      * a ``remember`` refinement → retired row carries supersede_reason='refinement' AND a
        superseded_by pointing at the new live row's id;
      * a ``correct`` → retired row carries supersede_reason='manual_correction' and
        superseded_by None (a correction has no successor).
    """
    llm = FakeLLM()
    svc = _service(session_factory, llm)

    refined_scope = uuid.uuid4()
    await seed_memory(seed, scope_id=refined_scope, fact_text="Aurelius redeems monthly.",
                      subject="aurelius", predicate="redemption", llm=llm)
    await svc.remember(
        scope_type="user", scope_id=refined_scope,
        facts=[ExtractedFact(subject="aurelius", predicate="redemption",
                             fact_text="Aurelius redeems quarterly.", importance=5)],
    )

    refined = await svc.list_memories(
        scope_type="user", scope_id=refined_scope, include_superseded=True
    )
    by_text = {m.fact_text: m for m in refined.items}
    retired = by_text["Aurelius redeems monthly."]
    live = by_text["Aurelius redeems quarterly."]
    assert retired.valid_to is not None
    assert retired.supersede_reason == "refinement"
    assert retired.superseded_by == live.id  # successor id surfaced on the audit row
    # The live successor row carries neither a retirement reason nor a successor.
    assert live.valid_to is None
    assert live.supersede_reason is None
    assert live.superseded_by is None

    corrected_scope = uuid.uuid4()
    mem = await seed_memory(seed, scope_id=corrected_scope, fact_text="Wrong fact.",
                            subject="a", predicate="is")
    await svc.correct(mem.id)
    corrected = await svc.list_memories(
        scope_type="user", scope_id=corrected_scope, include_superseded=True
    )
    assert len(corrected.items) == 1
    row = corrected.items[0]
    assert row.supersede_reason == "manual_correction"
    assert row.superseded_by is None  # a correction retires without a successor


async def test_correct_drops_memory_from_recall(seed, session_factory):
    """Integration: a corrected memory is excluded from a subsequent recall.

    recall already filters review_status='corrected' AND live-only (correct sets valid_to), so
    after correcting the only in-scope hit, recall returns the remaining live memory.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    target = "Delete me."
    bad = await seed_memory(seed, scope_id=user, fact_text=target, subject="a",
                            predicate="is", llm=llm)
    await seed_memory(seed, scope_id=user, fact_text="Keep me.", subject="b",
                      predicate="is", llm=llm)
    svc = _service(session_factory, llm)

    await svc.correct(bad.id)

    out = await svc.recall(scopes=[("user", user)], query_text=target)
    ids = {m.id for m in out}
    assert str(bad.id) not in ids
    assert {m.fact_text for m in out} == {"Keep me."}
