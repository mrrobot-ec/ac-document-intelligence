"""MemoryService.extract + remember against real Postgres (rolled back) + FakeLLM.

Split from ``test_service`` (recall) per house style: one test module per concern. These
exercise the write path — LLM extraction and the deterministic Phase-1 consolidation
(append+supersede, fail-closed on ambiguous matches).

Conventions mirror ``test_service``: real Postgres on a rolled-back outer transaction, the
service opens its own session via ``session_factory`` and commits (savepoint-only, so the
outer rollback still isolates), and rows the *service* mutated are re-read via Core column
selects on the seed connection to bypass the seed session's identity-map cache.

FakeLLM.embed is deterministic per text. The service takes NO clock: supersession stamps
``valid_to`` with the DB's ``func.now()``, which (Postgres ``now()`` being transaction-stable)
equals the replacement row's ``created_at`` exactly — one clock, one bi-temporal seam. The
supersede tests assert that equality directly (``old.valid_to == new.created_at``) rather than
against a pinned fake clock.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update

from app.adapters.orm import Conversation, Memory, Message, MessageClaim, ReviewItem
from app.features.memory.read_models import ExtractedFact, MemoryExtraction
from app.features.memory.service import _EXTRACT_SYSTEM, MemoryService
from tests.fakes import FakeLLM
from tests.features.memory.seeding import seed_memory

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _service(session_factory, llm: FakeLLM) -> MemoryService:
    return MemoryService(session_factory, llm)


def _fact(subject: str, predicate: str, fact_text: str, importance: int = 5) -> ExtractedFact:
    return ExtractedFact(subject=subject, predicate=predicate, fact_text=fact_text,
                         importance=importance)


async def _seed_provenance(seed) -> tuple[uuid.UUID, uuid.UUID]:
    """Seed a real Message + MessageClaim so memory provenance FKs resolve; return their ids.

    ``source_message_id`` / ``source_claim_id`` are real FKs (messages / message_claims), so a
    provenance ADD test needs concrete rows rather than arbitrary UUIDs.
    """
    conv = Conversation()
    seed.add(conv)
    await seed.flush()
    msg = Message(conversation_id=conv.id, role="user", content="Aurelius redeems monthly.")
    seed.add(msg)
    await seed.flush()
    claim = MessageClaim(message_id=msg.id, claim_text="Aurelius redeems monthly.", ref_kind="none")
    seed.add(claim)
    await seed.flush()
    return msg.id, claim.id


async def _live_rows(seed, scope_type: str, scope_id: uuid.UUID | None) -> list[Memory]:
    """LIVE rows in a scope, read on the seed connection (sees the service's committed writes)."""
    stmt = select(Memory).where(
        Memory.scope_type == scope_type, Memory.valid_to.is_(None)
    )
    stmt = stmt.where(Memory.scope_id.is_(None) if scope_id is None else Memory.scope_id == scope_id)
    return list((await seed.execute(stmt)).scalars().all())


# ── extract ───────────────────────────────────────────────────────────────────
async def test_extract_returns_facts_and_records_call(session_factory):
    """extract() returns the queued facts AND issues the call with the right schema/system/model."""
    llm = FakeLLM()
    facts = [
        _fact("aurelius global macro", "redemption_frequency", "Aurelius redeems monthly.", 8),
        _fact("client", "report_format", "The client prefers one-page summaries.", 4),
    ]
    llm.queue(MemoryExtraction(facts=facts))

    out = await _service(session_factory, llm).extract(
        turn_text="Aurelius redeems monthly; I like one-page summaries.", model="gpt-5.4-mini"
    )

    assert out == facts
    call = next(c for c in llm.calls if c["kind"] == "extract")
    assert call["schema"] == "MemoryExtraction"
    assert call["model"] == "gpt-5.4-mini"
    assert call["system"] == _EXTRACT_SYSTEM
    assert call["user_text"] == "Aurelius redeems monthly; I like one-page summaries."


async def test_extract_default_model(session_factory):
    """The default model is gpt-5.4-mini when the caller does not override it."""
    llm = FakeLLM()
    llm.queue(MemoryExtraction(facts=[]))

    out = await _service(session_factory, llm).extract(turn_text="nothing durable here")

    assert out == []
    call = next(c for c in llm.calls if c["kind"] == "extract")
    assert call["model"] == "gpt-5.4-mini"


# ── remember: ADD ──────────────────────────────────────────────────────────────
async def test_remember_add_inserts_live_row_normalized_with_provenance(seed, session_factory):
    """A brand-new fact inserts ONE live row: embedded, normalized key, verbatim text, provenance."""
    llm = FakeLLM()
    user = uuid.uuid4()
    msg_id, claim_id = await _seed_provenance(seed)
    # Mixed-case + surrounding whitespace on subject/predicate → must be stored normalized.
    fact = _fact("  Aurelius Global Macro ", " Redemption_Frequency  ",
                 "Aurelius Global Macro redeems monthly.", importance=9)

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user, facts=[fact],
        source_message_id=msg_id, source_claim_id=claim_id,
    )
    assert written == 1

    rows = await _live_rows(seed, "user", user)
    assert len(rows) == 1
    row = rows[0]
    # Subject/predicate stored NORMALIZED (lowercased/stripped via dedup_key), text VERBATIM.
    assert row.subject == "aurelius global macro"
    assert row.predicate == "redemption_frequency"
    assert row.fact_text == "Aurelius Global Macro redeems monthly."
    assert row.importance == 9
    assert row.source_message_id == msg_id
    assert row.source_claim_id == claim_id
    assert row.valid_to is None
    # Embedded the fact_text (deterministic fake embed of the verbatim text).
    expected_vec = (await llm.embed([fact.fact_text]))[0]
    assert row.embedding is not None
    assert list(row.embedding) == pytest.approx(expected_vec)


async def test_remember_add_optional_provenance_defaults_none(seed, session_factory):
    """Provenance ids are optional; omitting them leaves the columns NULL."""
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("tesla", "makes", "Tesla makes electric cars.")],
    )
    assert written == 1

    row = (await _live_rows(seed, "user", user))[0]
    assert row.source_message_id is None
    assert row.source_claim_id is None


async def test_remember_separate_subjects_insert_separately(seed, session_factory):
    """Two facts with different dedup keys both ADD → two live rows, count 2."""
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[
            _fact("apple", "founded", "Apple was founded in 1976."),
            _fact("microsoft", "sells", "Microsoft sells Windows."),
        ],
    )
    assert written == 2

    rows = await _live_rows(seed, "user", user)
    assert {r.subject for r in rows} == {"apple", "microsoft"}


# ── remember: NOOP ───────────────────────────────────────────────────────────────
async def test_remember_noop_identical_text_bumps_strength_no_insert(seed, session_factory):
    """Same (subject,predicate) AND identical fact_text → strength++ on the existing row, count 0."""
    llm = FakeLLM()
    user = uuid.uuid4()
    text = "Aurelius redeems monthly."
    existing = await seed_memory(seed, scope_id=user, fact_text=text,
                                 subject="aurelius", predicate="redemption", llm=llm, strength=2)

    # Mixed-case key matches the normalized stored key; text is byte-identical → NOOP.
    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("Aurelius", "REDEMPTION", text)],
    )
    assert written == 0

    rows = await _live_rows(seed, "user", user)
    assert len(rows) == 1  # still exactly one live row
    bumped = (
        await seed.execute(select(Memory.strength).where(Memory.id == existing.id))
    ).scalar_one()
    assert bumped == 3  # strength 2 → 3


# ── remember: SUPERSEDE ───────────────────────────────────────────────────────────
async def test_remember_supersede_same_key_new_text(seed, session_factory):
    """Same key, different text → insert new live row; old row retired (valid_to/superseded_by)."""
    llm = FakeLLM()
    user = uuid.uuid4()
    old = await seed_memory(seed, scope_id=user, fact_text="Aurelius redeems monthly.",
                            subject="aurelius", predicate="redemption", llm=llm)

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("aurelius", "redemption", "Aurelius redeems quarterly.")],
    )
    assert written == 1

    # Exactly one live row now, and it is the NEW text. Read created_at too — it must equal the
    # retired row's valid_to (single DB clock; transaction-stable now() makes the seam exact).
    live_rows = (
        await seed.execute(
            select(Memory.id, Memory.fact_text, Memory.created_at)
            .where(Memory.scope_type == "user", Memory.scope_id == user, Memory.valid_to.is_(None))
        )
    ).all()
    assert len(live_rows) == 1
    new_row = live_rows[0]
    assert new_row.fact_text == "Aurelius redeems quarterly."
    assert new_row.id != old.id

    # The old row is retired: valid_to = DB now(), superseded_by = new id, reason refinement.
    old_after = (
        await seed.execute(
            select(Memory.fact_text, Memory.valid_to, Memory.superseded_by, Memory.supersede_reason)
            .where(Memory.id == old.id)
        )
    ).one()
    assert old_after.fact_text == "Aurelius redeems monthly."  # append+supersede: text NOT overwritten
    # ONE temporal seam, ONE clock: the retired row's valid_to is EXACTLY the new row's created_at
    # (both come from the same transaction-stable func.now()) — no gap, no overlap, no drift.
    assert old_after.valid_to == new_row.created_at
    assert old_after.superseded_by == new_row.id
    assert old_after.supersede_reason == "refinement"


async def test_remember_supersede_then_recall_sees_only_new(seed, session_factory):
    """After a supersede, recall returns only the live (new) row, not the retired one."""
    llm = FakeLLM()
    user = uuid.uuid4()
    await seed_memory(seed, scope_id=user, fact_text="Aurelius redeems monthly.",
                      subject="aurelius", predicate="redemption", llm=llm)

    svc = _service(session_factory, llm)
    await svc.remember(
        scope_type="user", scope_id=user,
        facts=[_fact("aurelius", "redemption", "Aurelius redeems quarterly.")],
    )

    out = await svc.recall(scopes=[("user", user)], query_text="Aurelius redeems quarterly.")
    assert [m.fact_text for m in out] == ["Aurelius redeems quarterly."]


# ── remember: FAIL-CLOSED ─────────────────────────────────────────────────────────
async def test_remember_fail_closed_on_multiple_live_matches(seed, session_factory):
    """Two live rows sharing a dedup key (global/NULL scope_id hole) → ReviewItem, no insert.

    Other facts in the same call are still processed (the dup only skips its own fact).
    """
    llm = FakeLLM()
    # Global scope with scope_id=None: the partial-unique index treats NULL scope_id as
    # distinct, so two live rows with the same (scope_type, subject, predicate) coexist.
    m1 = await seed_memory(seed, scope_type="global", scope_id=None,
                           fact_text="Macro fund redeems monthly.",
                           subject="macro fund", predicate="redemption", llm=llm)
    m2 = await seed_memory(seed, scope_type="global", scope_id=None,
                           fact_text="Macro fund redeems quarterly.",
                           subject="macro fund", predicate="redemption", llm=llm)

    written = await _service(session_factory, llm).remember(
        scope_type="global", scope_id=None,
        facts=[
            _fact("Macro Fund", "redemption", "Macro fund redeems annually."),  # ambiguous → skip
            _fact("watchlist", "membership", "Helios is on the watchlist."),    # clean → ADD
        ],
    )
    # Only the clean fact was written; the ambiguous one was skipped.
    assert written == 1

    # A ReviewItem flags the conflict, referencing the conflicting memory ids.
    items = list((await seed.execute(select(ReviewItem))).scalars().all())
    assert len(items) == 1
    item = items[0]
    assert item.kind == "merge"
    assert item.ref_table == "memories"
    assert item.failing_check == "ambiguous_memory_match"
    # ref_id points at one conflicting row. m1/m2 are inserted in the SAME (seed) transaction,
    # so Postgres' transaction-stable now() gives them identical created_at — the
    # order_by(created_at) tie between them is not broken by seed order, so the set hedge stays.
    assert item.ref_id in {m1.id, m2.id}
    payload = item.suggested_value
    assert set(payload["memory_ids"]) == {str(m1.id), str(m2.id)}
    # Actionable payload: the skipped fact is never written and extraction won't re-run, so the
    # queue item must carry the incoming fact text + both conflicting texts (not just ids).
    assert payload["incoming_fact_text"] == "Macro fund redeems annually."
    assert payload["incoming_importance"] == 5
    conflicting = {c["id"]: c["fact_text"] for c in payload["conflicting"]}
    assert conflicting == {
        str(m1.id): "Macro fund redeems monthly.",
        str(m2.id): "Macro fund redeems quarterly.",
    }

    # No new global row for the ambiguous (subject,predicate); the clean fact did land.
    live = await _live_rows(seed, "global", None)
    subjects = sorted(r.subject for r in live)
    assert subjects == ["macro fund", "macro fund", "watchlist"]  # 2 originals + 1 new clean row
    # The ambiguous pair was untouched (no new redemption row, neither retired).
    redemption = [r for r in live if r.predicate == "redemption"]
    assert {r.id for r in redemption} == {m1.id, m2.id}


async def test_remember_empty_facts_writes_nothing(seed, session_factory):
    """An empty fact list is a no-op returning 0 (loop never enters) AND skips the embed call.

    The early-out must precede the batched ``llm.embed`` — embedding an empty list is a wasted
    round-trip — so ``llm.calls`` stays empty.
    """
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user, facts=[]
    )
    assert written == 0
    assert await _live_rows(seed, "user", user) == []
    assert llm.calls == []  # no embed (or any) call when there are no facts


async def test_remember_add_then_supersede_in_one_call(seed, session_factory):
    """Two facts on the same key within ONE call: first ADDs, second SUPERSEDEs the first.

    Exercises matching against rows written earlier in the same ``remember`` call (the second
    fact must see the freshly-flushed live row from the first), and the batched-embedding path
    over multiple to-embed texts.
    """
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[
            _fact("nova", "strategy", "Nova runs a long/short strategy."),
            _fact("nova", "strategy", "Nova runs a market-neutral strategy."),
        ],
    )
    # Both are inserts (ADD + supersede-insert) → count 2.
    assert written == 2

    live = await _live_rows(seed, "user", user)
    assert len(live) == 1
    assert live[0].fact_text == "Nova runs a market-neutral strategy."


# ── remember: WRITE-BOUNDARY GUARDS (garbage extraction) ───────────────────────────
async def test_remember_skips_empty_key_fact_and_does_not_supersede(seed, session_factory):
    """A fact whose normalized key is empty is dropped: not written, not counted, supersedes nothing.

    An empty subject/predicate/text all normalize to "" (which is NOT NULL), so without the guard
    an empty-key fact would join app-level dedup and SILENTLY SUPERSEDE an unrelated earlier
    empty-key row. Here a pre-existing empty-key row must survive untouched.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    # A pre-existing empty-key live row (the kind a prior garbage extraction could have left).
    pre = await seed_memory(seed, scope_id=user, fact_text="Stale empty-key fact.",
                            subject="", predicate="", llm=llm)

    # Whitespace-only subject → normalizes to "" → skipped before matching.
    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("   ", "  ", "Some incoming fact.")],
    )
    assert written == 0

    # The pre-existing empty-key row is untouched: still live, same text, not superseded.
    live = await _live_rows(seed, "user", user)
    assert [r.id for r in live] == [pre.id]
    after = (
        await seed.execute(
            select(Memory.fact_text, Memory.valid_to, Memory.superseded_by)
            .where(Memory.id == pre.id)
        )
    ).one()
    assert after.fact_text == "Stale empty-key fact."
    assert after.valid_to is None
    assert after.superseded_by is None


async def test_remember_skips_blank_fact_text(seed, session_factory):
    """A fact with a non-empty key but whitespace-only fact_text is skipped (no row, count 0)."""
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("aurelius", "redemption", "   ")],
    )
    assert written == 0
    assert await _live_rows(seed, "user", user) == []


async def test_remember_clamps_importance_above_range(seed, session_factory):
    """An out-of-band importance=99 is clamped to 10 at the write boundary (poisoning guard)."""
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("nova", "strategy", "Nova runs a long/short strategy.", importance=99)],
    )
    assert written == 1
    row = (await _live_rows(seed, "user", user))[0]
    assert row.importance == 10


async def test_remember_clamps_importance_below_range(seed, session_factory):
    """An out-of-band importance=0 is clamped to 1 at the write boundary."""
    llm = FakeLLM()
    user = uuid.uuid4()

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user,
        facts=[_fact("nova", "strategy", "Nova runs a long/short strategy.", importance=0)],
    )
    assert written == 1
    row = (await _live_rows(seed, "user", user))[0]
    assert row.importance == 1


# ── remember: BATCH SHAPES (duplicate facts, supersede chains) ──────────────────────
async def test_remember_same_batch_duplicate_fact_adds_then_noops(seed, session_factory):
    """One call with the SAME fact twice: first ADDs, second NOOPs against the pending row.

    LLMs repeat facts within a turn, so this is the most likely real batch shape. The second
    occurrence must match the row the first one flushed in the same session (identical text →
    NOOP, strength bump), not insert a duplicate.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    fact = _fact("aurelius", "redemption", "Aurelius redeems monthly.")

    written = await _service(session_factory, llm).remember(
        scope_type="user", scope_id=user, facts=[fact, fact],
    )
    # Only the first ADD counts; the second is a NOOP bump.
    assert written == 1

    live = await _live_rows(seed, "user", user)
    assert len(live) == 1
    bumped = (
        await seed.execute(select(Memory.strength).where(Memory.id == live[0].id))
    ).scalar_one()
    assert bumped == 2  # default strength 1, bumped once by the duplicate's NOOP


async def test_remember_supersede_chain_a_b_c(seed, session_factory):
    """A→B→C: each supersede finds exactly one live row; A's superseded_by still points at B.

    The second supersede must NOT re-aim A's pointer at C — append+supersede keeps the original
    chain links intact (A→B, B→C), with only C live at the end.
    """
    llm = FakeLLM()
    user = uuid.uuid4()
    svc = _service(session_factory, llm)

    await svc.remember(scope_type="user", scope_id=user,
                       facts=[_fact("nova", "strategy", "A: long/short.")])
    a = (await _live_rows(seed, "user", user))[0]

    await svc.remember(scope_type="user", scope_id=user,
                       facts=[_fact("nova", "strategy", "B: market-neutral.")])
    # Exactly one live row (B); A is retired pointing at B.
    live_after_b = await _live_rows(seed, "user", user)
    assert len(live_after_b) == 1
    b = live_after_b[0]
    assert b.fact_text == "B: market-neutral."

    await svc.remember(scope_type="user", scope_id=user,
                       facts=[_fact("nova", "strategy", "C: global macro.")])
    live_after_c = await _live_rows(seed, "user", user)
    assert len(live_after_c) == 1
    c = live_after_c[0]
    assert c.fact_text == "C: global macro."

    # Chain links are stable: A→B (NOT re-aimed at C), B→C; only C is live.
    a_after = (
        await seed.execute(select(Memory.valid_to, Memory.superseded_by).where(Memory.id == a.id))
    ).one()
    b_after = (
        await seed.execute(select(Memory.valid_to, Memory.superseded_by).where(Memory.id == b.id))
    ).one()
    assert a_after.superseded_by == b.id  # A still points at B, not C
    assert a_after.valid_to is not None
    assert b_after.superseded_by == c.id
    assert b_after.valid_to is not None


# ── remember: SUPERSEDE LIVENESS RACE (X3 concurrent-supersede fail-closed) ────────
async def test_remember_supersede_concurrent_retire_fails_closed(seed, session_factory, monkeypatch):
    """If the matched live row is retired between _live_matches and the retire-UPDATE, remember
    FAILS CLOSED: it writes a merge ReviewItem, does NOT insert the new row, does NOT touch the
    already-retired row, and continues the batch (X3).

    Deterministic injection at the seam: a true race (a concurrent correct() committing in the
    window) can't be reproduced reliably in one process, so we monkeypatch ``_live_matches`` to
    return a STALE row that has ALREADY been retired in the DB. The retire-UPDATE's
    ``valid_to IS NULL`` predicate then matches 0 rows — exactly the state a lost race produces —
    driving the fail-closed branch. A clean fact in the same call still ADDs (the conflict only
    skips its own fact).
    """
    from datetime import UTC, datetime

    llm = FakeLLM()
    user = uuid.uuid4()
    # Seed a row and retire it (this stands in for "a concurrent correct() already committed").
    stale = await seed_memory(seed, scope_id=user, fact_text="Aurelius redeems monthly.",
                              subject="aurelius", predicate="redemption", llm=llm)
    await seed.execute(
        update(Memory).where(Memory.id == stale.id).values(
            valid_to=datetime(2026, 1, 1, tzinfo=UTC),
            review_status="corrected", supersede_reason="manual_correction",
        )
    )
    await seed.flush()

    svc = _service(session_factory, llm)
    real_live_matches = svc._live_matches

    async def _stale_then_real(session, scope_type, scope_id, subject, predicate):
        # For the ambiguous (aurelius) key, hand back the stale (now-retired) row so the
        # retire-UPDATE sees valid_to already set. Other keys use the real lookup so the clean
        # fact in the same batch behaves normally.
        if subject == "aurelius":
            return [stale]
        return await real_live_matches(session, scope_type, scope_id, subject, predicate)

    monkeypatch.setattr(svc, "_live_matches", _stale_then_real)

    written = await svc.remember(
        scope_type="user", scope_id=user,
        facts=[
            _fact("aurelius", "redemption", "Aurelius redeems quarterly."),  # races → fail-closed
            _fact("watchlist", "membership", "Helios is on the watchlist."),  # clean → ADD
        ],
    )
    # Only the clean fact was written; the raced one was skipped.
    assert written == 1

    # A merge ReviewItem records the lost refinement, pointing at the retired row.
    items = list((await seed.execute(select(ReviewItem))).scalars().all())
    assert len(items) == 1
    item = items[0]
    assert item.kind == "merge"
    assert item.ref_table == "memories"
    assert item.failing_check == "concurrent_supersede_conflict"
    assert item.ref_id == stale.id
    assert item.suggested_value["incoming_fact_text"] == "Aurelius redeems quarterly."
    assert item.suggested_value["memory_ids"] == [str(stale.id)]

    # The stale row was NOT re-stamped: its correction (valid_to + manual_correction) survives —
    # the supersede did NOT flip its reason to 'refinement' (the exact corruption X3 prevents).
    after = (
        await seed.execute(
            select(Memory.valid_to, Memory.supersede_reason, Memory.superseded_by,
                   Memory.review_status)
            .where(Memory.id == stale.id)
        )
    ).one()
    assert after.supersede_reason == "manual_correction"
    assert after.superseded_by is None
    assert after.review_status == "corrected"

    # No new 'aurelius' live row was inserted; only the clean 'watchlist' row is live.
    live = await _live_rows(seed, "user", user)
    assert [r.subject for r in live] == ["watchlist"]
