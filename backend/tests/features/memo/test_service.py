"""MemoService end-to-end against real Postgres (rolled-back tx) with a FakeLLM.

The fixture seeds a real ready dataset → mandate → screenings → metric_facts; tests build
RankedShortlist + MemoSection objects that quote the REAL seeded fact values, so the verifier
computes honest statuses. Covers: happy path (verified/sourced/opinion all present), a wrong
number → mismatch → regen consumes a second queued section → fixed, a nonexistent fact_id in the
shortlist → retry consumed → success, retry exhausted → 502, performance-section opinion ban,
the deterministic appendix, ledger 409s, and the audit-drawer ref resolution.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.adapters.orm import MemoClaim, MemoClaimRef, Trace
from app.core.errors import AppError, NotFoundError
from app.features.memo.read_models import (
    BlockIn,
    ClaimIn,
    ClaimRefIn,
    ExcludedNotable,
    MemoSection,
    RankedShortlist,
    ShortlistEntry,
)
from app.features.memo.service import SECTION_OUTLINE
from tests.features.memo.conftest import (
    build_memo_fixture,
    make_memo_service,
)
from tests.features.universe.seeding import seed_dataset

pytestmark = pytest.mark.asyncio(loop_scope="session")

_SECTION_NAMES = [name for name, _t in SECTION_OUTLINE]


def _pct(value: float) -> str:
    """Render a decimal fact as a percent token the verifier will bind (e.g. 0.1234 → '12.34%')."""
    return f"{value * 100:.2f}%"


def _good_section(fx, name: str, *, opinion=False) -> MemoSection:  # type: ignore[no-untyped-def]
    """A section quoting a real fact value (→ verified), a notes field ref (→ sourced), and an
    opinion (→ opinion, except performance which bans it)."""
    first_fund = next(iter(fx.funds))
    fund_id = fx.funds[first_fund]
    fact = fx.facts[fund_id]["annualized_return"]
    claims: list[ClaimIn] = [
        ClaimIn(
            claim_text=f"{first_fund} returned {_pct(float(fact.value))} annualized.",
            refs=[ClaimRefIn(ref_type="fact", fact_id=str(fact.id))],
        ),
        ClaimIn(
            claim_text="The PM has a clean operational review.",
            refs=[ClaimRefIn(ref_type="field", fund_id=str(fund_id),
                             field_key="qualitative_notes")],
        ),
    ]
    if opinion:
        claims.append(ClaimIn(claim_text="This is a high-conviction allocation.", refs=[]))
    title = dict(SECTION_OUTLINE)[name]
    return MemoSection(title=title, blocks=[BlockIn(text=" ".join(c.claim_text for c in claims),
                                                    claims=claims)])


def _bad_number_section(fx, name: str) -> MemoSection:  # type: ignore[no-untyped-def]
    """A section quoting a WRONG number near a real fact → mismatch."""
    first_fund = next(iter(fx.funds))
    fund_id = fx.funds[first_fund]
    fact = fx.facts[fund_id]["annualized_return"]
    wrong = float(fact.value) + 0.05  # +5pp: plausible scale, out of tolerance → mismatch
    claim = ClaimIn(
        claim_text=f"{first_fund} returned {_pct(wrong)} annualized.",
        refs=[ClaimRefIn(ref_type="fact", fact_id=str(fact.id))],
    )
    title = dict(SECTION_OUTLINE)[name]
    return MemoSection(title=title, blocks=[BlockIn(text=claim.claim_text, claims=[claim])])


async def _detail(fx, session_factory):  # type: ignore[no-untyped-def]
    from app.features.mandates.service import MandatesService
    return await MandatesService(session_factory=session_factory).get(fx.mandate_id)


async def _valid_shortlist(fx, session_factory) -> RankedShortlist:  # type: ignore[no-untyped-def]
    detail = await _detail(fx, session_factory)
    entries: list[ShortlistEntry] = []
    excluded: list[ExcludedNotable] = []
    for r in detail.results:
        if r.passed and r.rank is not None:
            fact = fx.facts[r.fund_id].get("annualized_return")
            entries.append(ShortlistEntry(
                fund_id=str(r.fund_id), rank=r.rank,
                rationale=f"{r.name} ranks {r.rank}.",
                supporting_fact_ids=[str(fact.id)] if fact else [],
            ))
        else:
            excluded.append(ExcludedNotable(fund_id=str(r.fund_id), reason="failed a hard filter"))
    return RankedShortlist(shortlist=entries, excluded_notable=excluded)


# ── ledger ────────────────────────────────────────────────────────────────────
async def test_build_ledger_assembles_funds_facts_and_benchmark(seed, session_factory):
    fx = await build_memo_fixture(session_factory, seed)
    svc = make_memo_service(session_factory, llm=__import__("tests.fakes", fromlist=["FakeLLM"]).FakeLLM())
    ledger = await svc.build_ledger(fx.mandate_id)
    assert ledger.mandate_id == str(fx.mandate_id)
    assert len(ledger.funds) == 2
    # passers come first, ranked
    assert ledger.funds[0].screening.passed is True
    assert ledger.funds[0].screening.rank == 1
    # facts carry the real values + convention notes
    fund = ledger.funds[0]
    assert any(f.metric == "annualized_return" for f in fund.facts)
    assert ledger.benchmark.series == "SP500TR"
    assert ledger.benchmark.id is not None


async def test_build_ledger_409_when_no_screenings(seed, session_factory):
    from app.adapters.orm import Mandate
    ds = await seed_dataset(seed, status="ready", current_metrics_run_id=uuid.uuid4())
    mandate = Mandate(dataset_id=ds.id, params={})
    seed.add(mandate)
    await seed.flush()
    svc = make_memo_service(session_factory, llm=__import__("tests.fakes", fromlist=["FakeLLM"]).FakeLLM())
    with pytest.raises(AppError) as ei:
        await svc.build_ledger(mandate.id)
    assert ei.value.status_code == 409


async def test_build_ledger_409_when_dataset_not_ready(seed, session_factory):
    from app.adapters.orm import Mandate
    ds = await seed_dataset(seed, status="validated")  # not ready
    mandate = Mandate(dataset_id=ds.id, params={})
    seed.add(mandate)
    await seed.flush()
    svc = make_memo_service(session_factory, llm=__import__("tests.fakes", fromlist=["FakeLLM"]).FakeLLM())
    with pytest.raises(AppError) as ei:
        await svc.build_ledger(mandate.id)
    assert ei.value.status_code == 409


async def test_build_ledger_404_unknown_mandate(seed, session_factory):
    svc = make_memo_service(session_factory, llm=__import__("tests.fakes", fromlist=["FakeLLM"]).FakeLLM())
    with pytest.raises(NotFoundError):
        await svc.build_ledger(uuid.uuid4())


# ── happy path generation ──────────────────────────────────────────────────────
async def test_generate_happy_path_all_statuses_present(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        # performance bans opinions; queue an opinion only for non-performance sections
        fake_llm.queue(_good_section(fx, name, opinion=(name != "performance")))
    svc = make_memo_service(session_factory, llm=fake_llm)

    events = [ev async for ev in svc.generate(fx.mandate_id)]
    kinds = [e["type"] for e in events]
    assert kinds[-1] == "done"
    # 6 LLM sections + 1 appendix section event + done
    assert kinds.count("section") == len(_SECTION_NAMES) + 1
    done = events[-1]
    stats = done["stats"]
    assert stats["verified"] >= 1 and stats["sourced"] >= 1 and stats["opinion"] >= 1
    assert stats["mismatch"] == 0 and stats["unverified"] == 0

    # persisted: a memo row + claims with the resolved refs, and a finished trace
    memo_id = uuid.UUID(done["memo_id"])
    n_claims = (await seed.execute(
        select(func.count(MemoClaim.id)).where(MemoClaim.memo_id == memo_id))).scalar_one()
    assert n_claims == stats["total"]
    n_refs = (await seed.execute(
        select(func.count(MemoClaimRef.id))
        .join(MemoClaim, MemoClaim.id == MemoClaimRef.claim_id)
        .where(MemoClaim.memo_id == memo_id))).scalar_one()
    assert n_refs >= 1
    from app.adapters.orm import Memo
    memo = await seed.get(Memo, memo_id)
    trace = await seed.get(Trace, memo.trace_id)
    assert trace.status == "ok"
    assert "data_appendix" in memo.sections


async def test_appendix_is_deterministic_no_llm_call(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        fake_llm.queue(_good_section(fx, name, opinion=(name != "performance")))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    # exactly 1 shortlist + 6 section extract calls (the appendix is NOT an LLM call)
    extract_calls = [c for c in fake_llm.calls if c["kind"] == "extract"]
    assert len(extract_calls) == 1 + len(_SECTION_NAMES)
    appendix_event = next(e for e in events if e.get("name") == "data_appendix")
    assert appendix_event["blocks"]  # per-fund table rows
    assert all(b["claims"] == [] for b in appendix_event["blocks"])  # implicit/no claims


# ── mismatch → regen pass → fixed ──────────────────────────────────────────────
async def test_mismatch_triggers_regen_consuming_second_section(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    # queue performance section with a WRONG number first; the regen will consume a good one
    for name in _SECTION_NAMES:
        if name == "performance":
            fake_llm.queue(_bad_number_section(fx, name))
        else:
            fake_llm.queue(_good_section(fx, name, opinion=False))
    # the regen re-call for performance → a corrected section
    fake_llm.queue(_good_section(fx, "performance", opinion=False))
    svc = make_memo_service(session_factory, llm=fake_llm)

    events = [ev async for ev in svc.generate(fx.mandate_id)]
    # a regenerated performance section event is emitted
    regen = [e for e in events if e.get("type") == "section" and e.get("regenerated")]
    assert any(e["name"] == "performance" for e in regen)
    done = events[-1]
    # after regen, no mismatch remains; the section's claims were replaced (not duplicated)
    assert done["stats"]["mismatch"] == 0
    memo_id = uuid.UUID(done["memo_id"])
    perf_statuses = (await seed.execute(
        select(MemoClaim.status).where(MemoClaim.memo_id == memo_id,
                                       MemoClaim.section == "performance"))).scalars().all()
    assert "mismatch" not in perf_statuses
    # the old mismatch claim was deleted on replace; the corrected section's claims are the only
    # performance rows (verified + sourced from _good_section), never duplicated atop the old one.
    assert sorted(perf_statuses) == ["sourced", "verified"]


async def test_regen_still_failing_ships_flagged(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        if name == "performance":
            fake_llm.queue(_bad_number_section(fx, name))
        else:
            fake_llm.queue(_good_section(fx, name, opinion=False))
    # the regen call ALSO returns a bad number → the mismatch ships visibly flagged
    fake_llm.queue(_bad_number_section(fx, "performance"))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    assert events[-1]["stats"]["mismatch"] >= 1  # honest fail-closed: still flagged


async def test_every_section_mismatches_regen_is_bounded_and_ships_flagged(
    seed, session_factory, fake_llm
):
    """Worst case: all six sections return a wrong number AND the regen also returns a wrong
    number. Generation must stay bounded (regen runs once per section, no recursion) and complete
    cleanly with all six mismatches shipped visibly flagged — not loop or raise."""
    fx = await build_memo_fixture(session_factory, seed)
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        fake_llm.queue(_bad_number_section(fx, name))
    # the single bounded regen for each of the six failing sections — still wrong.
    for name in _SECTION_NAMES:
        fake_llm.queue(_bad_number_section(fx, name))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    assert events[-1]["type"] == "done"
    assert events[-1]["stats"]["mismatch"] == len(_SECTION_NAMES)
    # exactly 1 shortlist + 6 first-pass + 6 regen extract calls — bounded, never more.
    extract_calls = [c for c in fake_llm.calls if c["kind"] == "extract"]
    assert len(extract_calls) == 1 + 2 * len(_SECTION_NAMES)


async def test_ledger_carries_mandate_params(seed, session_factory, fake_llm):
    """Regression: the memo ledger must surface the mandate's full constraints (so the LLM can
    narrate "vs mandate"), not an empty/null block. Constraints flow create→screening→ledger."""
    from app.features.mandates.read_models import MandateParamsIn

    params = MandateParamsIn(
        max_liquidity_bucket="liquid_quarter", target_vol_max=0.5, max_drawdown=-0.3,
        strategies_exclude=["Credit"], min_track_months=12,
    )
    fx = await build_memo_fixture(session_factory, seed, params=params)
    svc = make_memo_service(session_factory, llm=fake_llm)
    ledger = await svc.build_ledger(fx.mandate_id)
    assert ledger.mandate_params == params.model_dump()
    # the constraint is actually applied: the excluded-strategy fund did not pass screening
    by_name = {f.name: f for f in ledger.funds}
    assert by_name["Beta Credit"].screening.passed is False


async def test_zero_passers_produces_honest_memo_not_a_crash(seed, session_factory, fake_llm):
    """A mandate that excludes every fund's strategy yields zero passers → an empty shortlist.
    Generation must still complete with an honest memo (qualitative/opinion claims), never crash."""
    from app.features.mandates.read_models import MandateParamsIn

    params = MandateParamsIn(strategies_exclude=["Global Macro", "Credit"])
    fx = await build_memo_fixture(session_factory, seed, params=params)
    svc = make_memo_service(session_factory, llm=fake_llm)
    ledger = await svc.build_ledger(fx.mandate_id)
    assert sum(1 for f in ledger.funds if f.screening.passed) == 0  # nobody cleared the mandate

    fake_llm.queue(RankedShortlist(shortlist=[], excluded_notable=[]))
    for name in _SECTION_NAMES:
        sec = MemoSection(title=dict(SECTION_OUTLINE)[name], blocks=[BlockIn(
            text="No fund cleared the mandate.",
            claims=[ClaimIn(claim_text="No fund cleared the mandate.", refs=[])])])
        fake_llm.queue(sec)
    # the performance section's bare claim is unverified (opinion banned there) → one regen.
    fake_llm.queue(MemoSection(title="Performance vs Benchmark", blocks=[BlockIn(
        text="No fund cleared the mandate.",
        claims=[ClaimIn(claim_text="No fund cleared the mandate.", refs=[])])]))

    events = [ev async for ev in svc.generate(fx.mandate_id)]
    assert events[-1]["type"] == "done"  # honest completion, no crash
    stats = events[-1]["stats"]
    assert stats["verified"] == 0  # nothing numeric to verify
    assert stats["opinion"] >= 1   # the qualitative narrative is allowed (outside performance)


# ── shortlist validation retry ─────────────────────────────────────────────────
async def test_shortlist_nonexistent_fact_id_retried_then_succeeds(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    good = await _valid_shortlist(fx, session_factory)
    # first shortlist cites a bogus fact id → rejected; retry returns the good one
    bad = good.model_copy(deep=True)
    bad.shortlist[0].supporting_fact_ids = [str(uuid.uuid4())]
    fake_llm.queue(bad, good)
    for name in _SECTION_NAMES:
        fake_llm.queue(_good_section(fx, name, opinion=(name != "performance")))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    assert events[-1]["type"] == "done"
    # two shortlist calls were made (the retry consumed the second queued one)
    rank_calls = [c for c in fake_llm.calls if c["kind"] == "extract"
                  and c["schema"] == "RankedShortlist"]
    assert len(rank_calls) == 2
    assert "PREVIOUS ERROR" in rank_calls[1]["system"]


async def test_shortlist_wrong_rank_retried(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    good = await _valid_shortlist(fx, session_factory)
    bad = good.model_copy(deep=True)
    bad.shortlist[0].rank = 99  # the LLM tried to re-rank → rejected
    fake_llm.queue(bad, good)
    for name in _SECTION_NAMES:
        fake_llm.queue(_good_section(fx, name, opinion=(name != "performance")))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    assert events[-1]["type"] == "done"


async def test_shortlist_retry_exhausted_502(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    good = await _valid_shortlist(fx, session_factory)
    bad = good.model_copy(deep=True)
    bad.shortlist[0].fund_id = str(uuid.uuid4())  # nonexistent fund, twice → 502
    bad2 = bad.model_copy(deep=True)
    fake_llm.queue(bad, bad2)
    svc = make_memo_service(session_factory, llm=fake_llm)
    with pytest.raises(AppError) as ei:
        _ = [ev async for ev in svc.generate(fx.mandate_id)]
    assert ei.value.status_code == 502
    assert ei.value.code == "memo_generation_failed"
    # the trace was finished with status error
    traces = (await seed.execute(
        select(Trace).where(Trace.kind == "memo_generate"))).scalars().all()
    assert any(t.status == "error" for t in traces)


async def test_failed_llm_call_records_error_llm_call(seed, session_factory, fake_llm, monkeypatch):
    """A raised model call inside _call records an error-status llm_call (committed) so a failed
    memo generation still leaves a trace of the failed call, then propagates."""
    from app.adapters.orm import LLMCall
    from app.core.errors import ExternalServiceError

    fx = await build_memo_fixture(session_factory, seed)

    async def _boom(*, schema, system, user_text=None, pdf_bytes=None, pdf_name="document.pdf",
                    model, effort=None, want_logprobs=False, prompt_cache_key=None):
        raise ExternalServiceError("openai 500")

    monkeypatch.setattr(fake_llm, "extract_structured", _boom)
    svc = make_memo_service(session_factory, llm=fake_llm)

    with pytest.raises(ExternalServiceError):
        _ = [ev async for ev in svc.generate(fx.mandate_id)]

    # The first call is memo_rank; its failure recorded an error row (visible on seed connection).
    calls = (await seed.execute(
        select(LLMCall).where(LLMCall.status == "error"))).scalars().all()
    assert len(calls) == 1
    assert calls[0].purpose == "memo_rank"
    assert "ExternalServiceError" in calls[0].error
    assert calls[0].cost_usd == 0 and calls[0].input_tokens == 0
    # generate()'s finally still marks the trace error.
    traces = (await seed.execute(
        select(Trace).where(Trace.kind == "memo_generate"))).scalars().all()
    assert any(t.status == "error" for t in traces)


# ── performance-section opinion ban ────────────────────────────────────────────
async def test_performance_section_opinion_downgraded_to_unverified(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        if name == "performance":
            # a bare opinion in performance → verifier downgrades to unverified
            sec = MemoSection(title="Performance vs Benchmark", blocks=[
                BlockIn(text="The fund performed admirably.",
                        claims=[ClaimIn(claim_text="The fund performed admirably.", refs=[])])])
            fake_llm.queue(sec)
            # regen will be triggered (unverified) — queue a corrected one
        else:
            fake_llm.queue(_good_section(fx, name, opinion=False))
    fake_llm.queue(_good_section(fx, "performance", opinion=False))  # the regen
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    # the FIRST performance event carried an unverified status (opinion banned there)
    perf_events = [e for e in events if e.get("name") == "performance"]
    first_statuses = [c["status"] for b in perf_events[0]["blocks"] for c in b["claims"]]
    assert "unverified" in first_statuses
    assert "opinion" not in first_statuses


# ── read API: detail, list, markdown ───────────────────────────────────────────
async def _generate_memo(fx, session_factory, fake_llm) -> uuid.UUID:  # type: ignore[no-untyped-def]
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    for name in _SECTION_NAMES:
        fake_llm.queue(_good_section(fx, name, opinion=(name != "performance")))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    return uuid.UUID(events[-1]["memo_id"])


async def test_get_memo_resolves_all_three_ref_types(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    first_fund = next(iter(fx.funds))
    fund_id = fx.funds[first_fund]
    fact = fx.facts[fund_id]["annualized_return"]
    bench_id = fact.benchmark_id  # may be None for fund-level facts; use a benchmark-relative one
    bench_fact = fx.facts[fund_id].get("beta")
    # build one section exercising fact + field + benchmark refs in distinct claims
    fake_llm.queue(await _valid_shortlist(fx, session_factory))
    benchmark_ref = ClaimRefIn(ref_type="benchmark",
                               benchmark_id=str(bench_fact.benchmark_id) if bench_fact else None)
    special = MemoSection(title="Executive Summary", blocks=[BlockIn(
        text="fact field benchmark", claims=[
            ClaimIn(claim_text=f"{first_fund} returned {_pct(float(fact.value))} annualized.",
                    refs=[ClaimRefIn(ref_type="fact", fact_id=str(fact.id))]),
            ClaimIn(claim_text="The PM has a clean operational review.",
                    refs=[ClaimRefIn(ref_type="field", fund_id=str(fund_id),
                                     field_key="qualitative_notes")]),
            ClaimIn(claim_text="Measured against the equity benchmark.", refs=[benchmark_ref]),
        ])])
    fake_llm.queue(special)
    for name in _SECTION_NAMES[1:]:
        fake_llm.queue(_good_section(fx, name, opinion=(name != "performance")))
    svc = make_memo_service(session_factory, llm=fake_llm)
    events = [ev async for ev in svc.generate(fx.mandate_id)]
    memo_id = uuid.UUID(events[-1]["memo_id"])

    detail = await svc.get_memo(memo_id)
    exec_section = next(s for s in detail.sections if s.name == "exec_summary")
    ref_types = {r.ref_type for b in exec_section.blocks for c in b.claims for r in c.refs}
    assert {"fact", "field", "benchmark"} <= ref_types
    # the fact evidence carries the resolved value + fund name + window
    fact_ev = next(r.fact for b in exec_section.blocks for c in b.claims
                   for r in c.refs if r.fact is not None)
    assert fact_ev.metric == "annualized_return"
    assert fact_ev.fund_name == first_fund
    # the benchmark evidence carries the series + source
    bench_ev = next(r.benchmark for b in exec_section.blocks for c in b.claims
                    for r in c.refs if r.benchmark is not None)
    assert bench_ev.series == "SP500TR"
    # the field evidence carries the raw notes text
    field_ev = next(r.field for b in exec_section.blocks for c in b.claims
                    for r in c.refs if r.field is not None)
    assert field_ev.field_key == "qualitative_notes"
    assert field_ev.value is not None
    assert detail.stats.total >= 3
    _ = bench_id  # the fund-level fact's benchmark_id is None; covered by the relative fact above


async def test_get_memo_404(seed, session_factory, fake_llm):
    svc = make_memo_service(session_factory, llm=fake_llm)
    with pytest.raises(NotFoundError):
        await svc.get_memo(uuid.uuid4())


async def test_list_memos_by_mandate_and_dataset(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    memo_id = await _generate_memo(fx, session_factory, fake_llm)
    svc = make_memo_service(session_factory, llm=fake_llm)

    by_mandate = await svc.list_memos(mandate_id=fx.mandate_id)
    assert [i.memo_id for i in by_mandate.items] == [memo_id]
    assert by_mandate.items[0].dataset_id == fx.dataset_id
    assert by_mandate.items[0].stats.total >= 1

    by_dataset = await svc.list_memos(dataset_id=fx.dataset_id)
    assert memo_id in [i.memo_id for i in by_dataset.items]

    empty = await svc.list_memos(mandate_id=uuid.uuid4())
    assert empty.items == []


async def test_markdown_has_footnotes_and_stats_header(seed, session_factory, fake_llm):
    fx = await build_memo_fixture(session_factory, seed)
    memo_id = await _generate_memo(fx, session_factory, fake_llm)
    svc = make_memo_service(session_factory, llm=fake_llm)
    md = await svc.markdown(memo_id)
    assert md.startswith("<!-- memo")           # stats header comment
    assert "verified" in md and "opinion" in md  # stats counts named
    assert "## Executive Summary" in md          # section header
    assert "## Data Appendix" in md              # the deterministic appendix is rendered
    assert "[^1]:" in md                          # footnote definitions
    assert "[^1]" in md                           # an inline footnote marker


# ── ledger with no benchmark (short windows → no benchmark-relative facts) ─────
async def test_build_ledger_without_benchmark(seed, session_factory):
    """A dataset whose funds have a short common window yields no benchmark-relative facts, so the
    ledger benchmark is empty (id=None) — the no-benchmark branch."""
    from app.features.mandates.read_models import CreateMandateBody, MandateParamsIn
    from app.features.mandates.service import MandatesService
    from tests.features.metrics.conftest import make_service as make_metrics
    from tests.features.metrics.conftest import months_from
    from tests.features.universe.seeding import (
        seed_universe_fund,
        seed_universe_returns,
    )
    # NO benchmark seeded + FakeMarketData empty → metrics compute finds no benchmark series.
    months = months_from("2024-01", 6)  # only 6 months → benchmark-relative suppressed anyway
    ds = await seed_dataset(seed, status="validated")
    f1 = await seed_universe_fund(seed, ds.id, name="ShortA", source_row=1,
                                  liquidity_terms={"redemption_frequency": "monthly",
                                                   "notice_days": 30}, fee_terms={"aum_musd": 100})
    f2 = await seed_universe_fund(seed, ds.id, name="ShortB", source_row=2,
                                  liquidity_terms={"redemption_frequency": "monthly",
                                                   "notice_days": 30}, fee_terms={"aum_musd": 100})
    for i, f in enumerate((f1, f2), start=1):
        await seed_universe_returns(seed, f.id, {m: 0.01 + 0.001 * i for m in months}, source_row=i)
    await make_metrics(session_factory).compute(ds.id)
    await seed.refresh(ds)
    mandate = await MandatesService(session_factory=session_factory).create(
        CreateMandateBody(dataset_id=ds.id, params=MandateParamsIn()))

    from tests.fakes import FakeLLM
    svc = make_memo_service(session_factory, llm=FakeLLM())
    ledger = await svc.build_ledger(mandate.mandate_id)
    assert ledger.benchmark.id is None
    assert ledger.benchmark.series is None
    assert ledger.rf_source == "zero"


# ── _persist_section replace-with-no-prior-claims branch ──────────────────────
async def test_persist_section_replace_with_no_prior_claims(seed, session_factory, fake_llm):
    """Directly exercise the replace path when the section had no persisted claims yet (the
    `if old_ids:` False branch) — regen of a section whose prior pass wrote zero claim rows."""
    from app.adapters.orm import Memo
    fx = await build_memo_fixture(session_factory, seed)
    svc = make_memo_service(session_factory, llm=fake_llm)
    # create a bare memo row
    memo = Memo(mandate_id=fx.mandate_id, model="gpt-5.4", sections={})
    seed.add(memo)
    await seed.flush()
    await seed.commit()
    # replace a section that has NO prior claim rows → old_ids empty → skip the delete branch
    section = MemoSection(title="Executive Summary",
                          blocks=[BlockIn(text="prose", claims=[])])
    await svc._persist_section(memo.id, "exec_summary", section, [], replace=True)
    refreshed = await seed.get(Memo, memo.id)
    await seed.refresh(refreshed)
    assert "exec_summary" in refreshed.sections
