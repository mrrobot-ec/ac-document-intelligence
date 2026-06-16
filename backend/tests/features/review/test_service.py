"""ReviewService behaviour against real Postgres (rolled-back per test)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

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
from app.features.review.service import ReviewService

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _seed_flagged_return(seed, *, doc_status: str = "needs_review", flag: str = "low_confidence"):
    """Insert a fund → share class → flagged monthly return + its review item."""
    doc = Document(name="atlas-2026-05.pdf", mime_type="application/pdf", source="upload",
                   status=doc_status)
    fund = Fund(canonical_name="Atlas Global Opportunities Fund")
    seed.add_all([doc, fund])
    await seed.flush()
    sc = FundShareClass(fund_id=fund.id, share_class="A", currency="USD")
    seed.add(sc)
    await seed.flush()
    mr = MonthlyReturn(
        share_class_id=sc.id, year=2026, month=5, return_decimal=0.0123, is_estimate=True,
        source_document_id=doc.id, source_page=2, source_quote="(1.23)%*", status="flagged",
        flag_reason=flag,
    )
    seed.add(mr)
    await seed.flush()
    item = ReviewItem(kind="field", ref_table="monthly_returns", ref_id=mr.id,
                      failing_check=flag, suggested_value={"value": 0.0123})
    seed.add(item)
    await seed.flush()
    return doc, fund, sc, mr, item


async def _seed_flagged_fact(seed, *, doc_status: str = "needs_review"):
    doc = Document(name="atlas-terms.pdf", mime_type="application/pdf", source="upload",
                   status=doc_status)
    fund = Fund(canonical_name="Atlas Global Opportunities Fund")
    seed.add_all([doc, fund])
    await seed.flush()
    ff = FundFact(fund_id=fund.id, key="management_fee_pct", value_numeric=0.0175,
                  as_of_date=None, source_document_id=doc.id, source_page=1,
                  source_quote="1.75%", status="flagged", flag_reason="quote_unverified")
    seed.add(ff)
    await seed.flush()
    item = ReviewItem(kind="field", ref_table="fund_facts", ref_id=ff.id,
                      failing_check="quote_unverified", suggested_value={"value": 0.0175})
    seed.add(item)
    await seed.flush()
    return doc, fund, ff, item


# ── list_items ────────────────────────────────────────────────────────────────
async def test_list_items_returns_monthly_return_context(seed, session_factory):
    _, fund, _, mr, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)

    items = await svc.list_items(unresolved_only=True)

    assert len(items) == 1
    ctx = items[0]["context"]
    assert ctx["value"] == pytest.approx(0.0123)
    assert ctx["year"] == 2026 and ctx["month"] == 5
    assert ctx["quote"] == "(1.23)%*" and ctx["page"] == 2
    assert ctx["fund_name"] == fund.canonical_name
    assert ctx["document_name"] == "atlas-2026-05.pdf"
    assert items[0]["failing_check"] == "low_confidence"


async def test_list_items_returns_fund_fact_context(seed, session_factory):
    _, fund, ff, _ = await _seed_flagged_fact(seed)
    svc = ReviewService(session_factory)

    items = await svc.list_items()

    ctx = items[0]["context"]
    assert ctx["key"] == "management_fee_pct"
    assert ctx["value"] == pytest.approx(0.0175)
    assert ctx["fund_name"] == fund.canonical_name


async def test_list_items_unresolved_only_filter(seed, session_factory):
    _, _, _, _, item = await _seed_flagged_return(seed)
    item.resolution = "accepted"
    item.resolved_at = datetime.now(UTC)
    await seed.flush()
    svc = ReviewService(session_factory)

    assert await svc.list_items(unresolved_only=True) == []
    all_items = await svc.list_items(unresolved_only=False)
    assert len(all_items) == 1
    assert all_items[0]["resolution"] == "accepted"


# ── resolve: field accepted / corrected / rejected ────────────────────────────
async def test_resolve_field_accepted_verifies_and_flips_document(seed, session_factory):
    doc, _, _, mr, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="accepted", corrected_value=None)

    await seed.refresh(mr)
    await seed.refresh(item)
    await seed.refresh(doc)
    assert mr.status == "verified"
    assert mr.flag_reason is None
    assert item.resolution == "accepted"
    assert item.resolved_at is not None
    assert doc.status == "ready"  # last open item resolved → ready


async def test_resolve_field_corrected_numeric_updates_value(seed, session_factory):
    doc, _, _, mr, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="corrected", corrected_value={"value": -0.0123})

    await seed.refresh(mr)
    assert float(mr.return_decimal) == pytest.approx(-0.0123)
    assert mr.status == "verified"
    assert mr.flag_reason == "corrected_by_user"


async def test_resolve_fund_fact_corrected_numeric_sets_value_numeric(seed, session_factory):
    _, _, ff, item = await _seed_flagged_fact(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="corrected", corrected_value={"value": 0.02})

    await seed.refresh(ff)
    assert float(ff.value_numeric) == pytest.approx(0.02)
    assert ff.value_text is None
    assert ff.status == "verified"
    assert ff.flag_reason == "corrected_by_user"


async def test_resolve_fund_fact_corrected_text_sets_value_text(seed, session_factory):
    _, _, ff, item = await _seed_flagged_fact(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="corrected", corrected_value={"value": "Quarterly"})

    await seed.refresh(ff)
    assert ff.value_text == "Quarterly"
    assert ff.value_numeric is None


async def test_resolve_field_rejected_keeps_flagged(seed, session_factory):
    doc, _, _, mr, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="rejected", corrected_value=None)

    await seed.refresh(mr)
    await seed.refresh(item)
    await seed.refresh(doc)
    assert mr.status == "flagged"
    assert item.resolution == "rejected"
    assert item.resolved_at is not None
    # Rejected still counts as resolved → no open items → document flips ready.
    assert doc.status == "ready"


async def test_resolve_last_item_when_doc_already_ready_is_noop(seed, session_factory):
    # Document not in needs_review → the status guard short-circuits, no flip attempted.
    doc, _, _, mr, item = await _seed_flagged_return(seed, doc_status="ready")
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="accepted", corrected_value=None)

    await seed.refresh(doc)
    assert doc.status == "ready"


async def test_document_not_flipped_while_other_items_open(seed, session_factory):
    doc, fund, sc, mr1, item1 = await _seed_flagged_return(seed)
    mr2 = MonthlyReturn(share_class_id=sc.id, year=2026, month=4, return_decimal=0.01,
                        source_document_id=doc.id, status="flagged", flag_reason="x")
    seed.add(mr2)
    await seed.flush()
    item2 = ReviewItem(kind="field", ref_table="monthly_returns", ref_id=mr2.id,
                       failing_check="x", suggested_value={})
    seed.add(item2)
    await seed.flush()
    svc = ReviewService(session_factory)

    await svc.resolve(item1.id, action="accepted", corrected_value=None)
    await seed.refresh(doc)
    assert doc.status == "needs_review"  # item2 still open

    await svc.resolve(item2.id, action="accepted", corrected_value=None)
    await seed.refresh(doc)
    assert doc.status == "ready"


# ── idempotency & validation ──────────────────────────────────────────────────
async def test_double_resolve_raises_invalid_input(seed, session_factory):
    _, _, _, _, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="accepted", corrected_value=None)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="accepted", corrected_value=None)


async def test_resolve_unknown_item_raises_not_found(session_factory):
    svc = ReviewService(session_factory)
    with pytest.raises(NotFoundError):
        await svc.resolve(uuid.uuid4(), action="accepted", corrected_value=None)


async def test_resolve_unknown_action_raises(seed, session_factory):
    _, _, _, _, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="bogus", corrected_value=None)


async def test_corrected_without_value_raises(seed, session_factory):
    _, _, _, _, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="corrected", corrected_value={})


async def test_corrected_bad_value_type_raises(seed, session_factory):
    _, _, _, _, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="corrected", corrected_value={"value": [1, 2]})


async def test_corrected_text_on_monthly_return_rejected(seed, session_factory):
    _, _, _, _, item = await _seed_flagged_return(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="corrected", corrected_value={"value": "nope"})


# ── merge items (fund_aliases) ────────────────────────────────────────────────
async def _seed_merge_item(seed):
    """Two funds + a fresh alias pointing at the (wrong) first one, with a merge item."""
    wrong = Fund(canonical_name="Atlas Global Opportunities Fund")
    right = Fund(canonical_name="Atlas Global Opps Fund Ltd")
    doc = Document(name="atlas.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add_all([wrong, right, doc])
    await seed.flush()
    alias = FundAlias(fund_id=wrong.id, alias="Atlas GO Fund", source_document_id=doc.id,
                      decided_by="llm")
    seed.add(alias)
    await seed.flush()
    item = ReviewItem(
        kind="merge", ref_table="fund_aliases", ref_id=alias.id, failing_check="er_gray_zone",
        suggested_value={"candidates": [
            {"fund_id": str(wrong.id), "name": wrong.canonical_name, "score": 0.71},
            {"fund_id": str(right.id), "name": right.canonical_name, "score": 0.66},
        ]},
    )
    seed.add(item)
    await seed.flush()
    return wrong, right, alias, item


async def test_list_items_merge_context(seed, session_factory):
    _, _, alias, _ = await _seed_merge_item(seed)
    svc = ReviewService(session_factory)

    items = await svc.list_items()

    assert items[0]["kind"] == "merge"
    ctx = items[0]["context"]
    assert ctx["alias"] == "Atlas GO Fund"
    assert len(ctx["candidates"]) == 2


async def test_resolve_merge_accepted_keeps_alias_as_user(seed, session_factory):
    _, _, alias, item = await _seed_merge_item(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="accepted", corrected_value=None)

    await seed.refresh(alias)
    await seed.refresh(item)
    assert alias.decided_by == "user"
    assert item.resolution == "accepted"
    assert item.resolved_at is not None


async def test_resolve_merge_corrected_repoints_fund(seed, session_factory):
    wrong, right, alias, item = await _seed_merge_item(seed)
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="corrected", corrected_value={"fund_id": str(right.id)})

    await seed.refresh(alias)
    assert alias.fund_id == right.id
    assert alias.decided_by == "user"


async def test_resolve_merge_rejected_deletes_alias(seed, session_factory):
    _, _, alias, item = await _seed_merge_item(seed)
    alias_id = alias.id
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="rejected", corrected_value=None)

    seed.expire_all()  # drop the seed session's identity-map view of the deleted row
    assert await seed.get(FundAlias, alias_id) is None


async def test_resolve_merge_corrected_without_fund_id_raises(seed, session_factory):
    _, _, _, item = await _seed_merge_item(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="corrected", corrected_value={"value": 1})


async def test_resolve_merge_corrected_bad_uuid_raises(seed, session_factory):
    _, _, _, item = await _seed_merge_item(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="corrected", corrected_value={"fund_id": "not-a-uuid"})


async def test_resolve_merge_corrected_unknown_fund_raises(seed, session_factory):
    _, _, _, item = await _seed_merge_item(seed)
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="corrected",
                          corrected_value={"fund_id": str(uuid.uuid4())})


async def test_resolve_merge_missing_alias_raises_not_found(seed, session_factory):
    _, _, alias, item = await _seed_merge_item(seed)
    await seed.delete(alias)
    await seed.flush()
    svc = ReviewService(session_factory)
    with pytest.raises(NotFoundError):
        await svc.resolve(item.id, action="accepted", corrected_value=None)


# ── stats ─────────────────────────────────────────────────────────────────────
async def test_stats_counts_and_auto_verified_pct(seed, session_factory):
    doc, fund, sc, mr, item = await _seed_flagged_return(seed)  # 1 flagged return, 1 open item
    # add a verified return so the pct is a clean 50%
    mr2 = MonthlyReturn(share_class_id=sc.id, year=2026, month=4, return_decimal=0.01,
                        source_document_id=doc.id, status="verified")
    seed.add(mr2)
    await seed.flush()
    svc = ReviewService(session_factory)

    stats = await svc.stats()

    assert stats["unresolved"] == 1
    assert stats["resolved"] == 0
    assert stats["auto_verified_pct"] == pytest.approx(50.0)


async def test_stats_auto_verified_pct_excludes_superseded(seed, session_factory):
    """R4-F7: auto_verified_pct counts LIVE monthly_returns only (superseded_by IS NULL).

    A re-extraction that fixed a flagged value retires the old flagged row. The live view is 100%
    verified; the retired flagged row must not drag the headline down to 50%.
    """
    doc, fund, sc, mr, item = await _seed_flagged_return(seed)  # flagged return at (2026, 5)
    # Live verified successor at a different month so two live rows don't trip uq_live_return.
    live = MonthlyReturn(share_class_id=sc.id, year=2026, month=4, return_decimal=0.0150,
                         source_document_id=doc.id, status="verified")
    seed.add(live)
    await seed.flush()
    mr.superseded_by = live.id  # the flagged row is now retired
    await seed.flush()
    svc = ReviewService(session_factory)

    stats = await svc.stats()
    # Only the live verified row counts → 100% (the retired flagged row is excluded).
    assert stats["auto_verified_pct"] == pytest.approx(100.0)


async def test_stats_empty_is_full_auto_verified(session_factory):
    svc = ReviewService(session_factory)
    stats = await svc.stats()
    assert stats == {"unresolved": 0, "resolved": 0, "auto_verified_pct": 100.0}


# ── unknown ref_table / kind guards (defensive) ───────────────────────────────
async def test_resolve_unknown_kind_raises(seed, session_factory):
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    item = ReviewItem(kind="weird", ref_table="monthly_returns", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="accepted", corrected_value=None)


@pytest.mark.parametrize("kind", ["merge", "field"])
@pytest.mark.parametrize("action", ["accepted", "corrected"])
async def test_resolve_memory_ref_table_mutating_action_rejected_loudly(
    seed, session_factory, kind, action
):
    """A MUTATING resolution of a memories-ref'd item is refused loudly — both kinds, both actions.

    MemoryService.remember writes ``kind='merge', ref_table='memories'`` (ambiguous dedup /
    concurrent-supersede conflict) and MemoryService.correct writes ``kind='field',
    ref_table='memories'`` (born-resolved manual correction). The generic apply paths assume a
    fund target (e.g. _apply_merge → session.get(FundAlias)), so an unguarded memory item would
    404 misleadingly or corrupt an unrelated FundAlias. accepted/corrected are the mutating
    actions: both 422 (InvalidInputError) directing the caller to the memory endpoint. A memory
    row must NEVER be mutated via the review API.
    """
    item = ReviewItem(kind=kind, ref_table="memories", ref_id=uuid.uuid4(),
                      failing_check="user_marked_incorrect", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError) as exc:
        await svc.resolve(item.id, action=action, corrected_value=None)
    # The guard's value IS the redirect: it must name the memory endpoint so the caller knows
    # where to correct a memory item, not just that this endpoint refused.
    assert "/api/memories" in str(exc.value)


@pytest.mark.parametrize("kind", ["merge", "field"])
async def test_resolve_memory_item_dismiss_resolves_without_touching_rows(
    seed, session_factory, kind
):
    """The dismiss-style ``rejected`` action CLOSES a memory item without mutating any memory row.

    The merge memory items (ambiguous dedup / concurrent-supersede conflicts) are genuine open
    tasks; before X2b they could not be closed at all (the guard 422'd every action), so they sat
    in the queue forever. ``rejected`` is non-mutating for a memory item — it stamps the item's
    resolution and touches NO row — so it can dismiss the item ("reviewed, no action needed").
    Asserted for both kinds the memory feature writes.
    """
    item = ReviewItem(kind=kind, ref_table="memories", ref_id=uuid.uuid4(),
                      failing_check="ambiguous_memory_match", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)

    await svc.resolve(item.id, action="rejected", corrected_value=None)

    await seed.refresh(item)
    assert item.resolution == "rejected"
    assert item.resolved_at is not None


async def test_resolve_memory_item_dismiss_removes_from_unresolved_count(seed, session_factory):
    """Dismissing a memory merge item moves it from the ``unresolved`` to the ``resolved`` counter.

    Closes the X2 loop end-to-end: a memory merge item starts unresolved; after a dismiss it is
    counted resolved, so the queue's open-task count is honest (no permanently-stuck memory items).
    """
    item = ReviewItem(kind="merge", ref_table="memories", ref_id=uuid.uuid4(),
                      failing_check="concurrent_supersede_conflict", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)

    before = await svc.stats()
    assert before["unresolved"] == 1
    assert before["resolved"] == 0

    await svc.resolve(item.id, action="rejected", corrected_value=None)

    after = await svc.stats()
    assert after["unresolved"] == 0
    assert after["resolved"] == 1


async def test_resolve_field_missing_target_raises_not_found(seed, session_factory):
    item = ReviewItem(kind="field", ref_table="monthly_returns", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    with pytest.raises(NotFoundError):
        await svc.resolve(item.id, action="accepted", corrected_value=None)


@pytest.mark.parametrize("action", ["accepted", "corrected"])
async def test_resolve_field_superseded_target_fails_closed(seed, session_factory, action):
    """R4-F8: a monthly_return superseded between item-creation and resolution must NOT be mutated.

    The accept/correct guard mirrors MemoryService.correct's liveness gate: applying a correction
    to a retired row would silently mutate a row the user no longer sees (it is off the live
    partial-unique index) and could flip the document to ``ready`` on a stale basis. It must fail
    closed with a clear error instead.
    """
    doc, fund, sc, mr, item = await _seed_flagged_return(seed)  # flagged row at (2026, 5)
    # A newer extraction supersedes the flagged row. Use a different month for the live successor
    # so the (share_class, year, month) partial-unique index isn't tripped by two live rows; only
    # the supersede linkage matters for the guard.
    successor = MonthlyReturn(
        share_class_id=sc.id, year=2026, month=4, return_decimal=0.0150,
        source_document_id=doc.id, status="verified",
    )
    seed.add(successor)
    await seed.flush()
    mr.superseded_by = successor.id
    await seed.flush()
    svc = ReviewService(session_factory)

    with pytest.raises(InvalidInputError) as exc:
        await svc.resolve(item.id, action=action, corrected_value={"value": -0.0123})
    assert "superseded" in str(exc.value)

    # The retired row was NOT mutated, the item stays open, and the document stays needs_review.
    await seed.refresh(mr)
    await seed.refresh(item)
    await seed.refresh(doc)
    assert mr.status == "flagged" and float(mr.return_decimal) == pytest.approx(0.0123)
    assert item.resolved_at is None
    assert doc.status == "needs_review"


async def test_resolve_field_unsupported_ref_table_raises(seed, session_factory):
    item = ReviewItem(kind="field", ref_table="fund_aliases", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    with pytest.raises(InvalidInputError):
        await svc.resolve(item.id, action="accepted", corrected_value=None)


async def test_fund_fact_missing_target_raises(seed, session_factory):
    item = ReviewItem(kind="field", ref_table="fund_facts", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    with pytest.raises(NotFoundError):
        await svc.resolve(item.id, action="accepted", corrected_value=None)


# ── list_items context fallbacks (dangling refs / odd ref_table) ──────────────
async def test_list_items_monthly_return_missing_row_empty_context(seed, session_factory):
    item = ReviewItem(kind="field", ref_table="monthly_returns", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    items = await svc.list_items()
    assert items[0]["context"] == {}


async def test_list_items_fund_fact_missing_row_empty_context(seed, session_factory):
    item = ReviewItem(kind="field", ref_table="fund_facts", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    items = await svc.list_items()
    assert items[0]["context"] == {}


async def test_list_items_field_unknown_ref_table_empty_context(seed, session_factory):
    item = ReviewItem(kind="field", ref_table="fund_aliases", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    items = await svc.list_items()
    assert items[0]["context"] == {}


async def test_list_items_merge_missing_alias_null_alias(seed, session_factory):
    item = ReviewItem(kind="merge", ref_table="fund_aliases", ref_id=uuid.uuid4(),
                      failing_check="x", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)
    items = await svc.list_items()
    assert items[0]["context"] == {"alias": None, "candidates": []}


async def test_fund_fact_text_value_context(seed, session_factory):
    """A flagged text-valued fact lists with value_text (the value_numeric-None branch)."""
    doc = Document(name="terms.pdf", mime_type="application/pdf", source="upload",
                   status="needs_review")
    fund = Fund(canonical_name="Atlas")
    seed.add_all([doc, fund])
    await seed.flush()
    ff = FundFact(fund_id=fund.id, key="redemption_frequency", value_text="Quarterly",
                  value_numeric=None, source_document_id=doc.id, source_quote="Quarterly",
                  source_page=1, status="flagged", flag_reason="quote_unverified")
    seed.add(ff)
    await seed.flush()
    item = ReviewItem(kind="field", ref_table="fund_facts", ref_id=ff.id,
                      failing_check="quote_unverified", suggested_value={})
    seed.add(item)
    await seed.flush()
    svc = ReviewService(session_factory)

    items = await svc.list_items()
    assert items[0]["context"]["value"] == "Quarterly"
