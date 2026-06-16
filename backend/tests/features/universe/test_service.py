"""UniverseService against real Postgres (rolled-back tx) + FakeLLM + MemBlobStore."""
from __future__ import annotations

import uuid

import pytest

from app.features.universe.read_models import ColumnMapping, HeaderMapping
from app.features.universe.service import UniverseService
from tests.fakes import FakeClock, FakeLLM, MemBlobStore

pytestmark = pytest.mark.asyncio(loop_scope="session")

# shared non-month header columns (kept short so physical lines stay <= 110 chars)
_META = (b"Fund Name,Strategy,Mgmt Fee %,Perf Fee %,Redemption,Notice (days),"
         b"Gate %,Lock-up (mo),AUM ($mm),Notes")

CLEAN_CSV = (
    _META + b",2024-01,2024-02,2024-03\n"
    + b"Alpha Fund,Global Macro,2,20,monthly,30,0,0,1200,solid ops,0.012,-0.004,0.021\n"
    + b"Bravo Fund,Credit,2,20,quarterly,90,25,12,800,smooth marks,0.008,0.007,0.009\n"
)

AMBIGUOUS_CSV = (
    _META + b",Jan 2024,Feb 2024\n"
    + b"Charlie Fund,CTA,1.5,15,monthly,15,0,0,500,trend,1.1,1.3\n"
)
# Charlie's return magnitudes sit in the 1.0-1.5 overlap zone with NO % header → unit ambiguity


def hi_mapping(*months: str) -> HeaderMapping:
    cols = [
        ColumnMapping(source_header="Fund Name", canonical="fund_name", confidence="high"),
        ColumnMapping(source_header="Strategy", canonical="strategy", confidence="high"),
        ColumnMapping(source_header="Mgmt Fee %", canonical="management_fee_pct", confidence="high"),
        ColumnMapping(source_header="Perf Fee %", canonical="incentive_fee_pct", confidence="high"),
        ColumnMapping(source_header="Redemption", canonical="redemption_frequency", confidence="high"),
        ColumnMapping(source_header="Notice (days)", canonical="notice_days", confidence="high"),
        ColumnMapping(source_header="Gate %", canonical="gate_pct", confidence="high"),
        ColumnMapping(source_header="Lock-up (mo)", canonical="lockup_months", confidence="high"),
        ColumnMapping(source_header="AUM ($mm)", canonical="aum_musd", confidence="high"),
        ColumnMapping(source_header="Notes", canonical="notes", confidence="high"),
    ]
    for m in months:
        cols.append(ColumnMapping(source_header=m, canonical="return_month",
                                  month=_iso(m), confidence="high"))
    return HeaderMapping(mappings=cols)


def _iso(header: str) -> str:
    return {"2024-01": "2024-01", "2024-02": "2024-02", "2024-03": "2024-03",
            "Jan 2024": "2024-01", "Feb 2024": "2024-02"}[header]


def make_service(session_factory, llm: FakeLLM, blobs: MemBlobStore) -> UniverseService:
    return UniverseService(session_factory=session_factory, llm=llm, blobs=blobs,
                           clock=FakeClock())


async def test_clean_csv_auto_proceeds_to_validated(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="universe.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "validated"
    assert detail.mapping_auto_applied is True
    assert detail.validation is not None and detail.validation.blockers == 0
    funds = await svc.dataset_funds(ds_id)
    assert {f.name for f in funds.items} == {"Alpha Fund", "Bravo Fund"}
    assert all(f.n_months == 3 for f in funds.items)


async def test_returns_persist_with_cell_provenance(session_factory, fake_llm, mem_blobs, seed):
    from sqlalchemy import select

    from app.adapters.orm import UniverseReturn

    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="u.csv")
    await svc.process_dataset(ds_id)
    rows = (await seed.execute(select(UniverseReturn))).scalars().all()
    assert len(rows) == 6
    sample = next(r for r in rows if float(r.return_decimal) == pytest.approx(-0.004))
    assert sample.raw_value == "-0.004"
    # source_row=1 == the first data row (header is row 0; see service._validate)
    assert sample.source_col == "2024-02" and sample.source_row == 1


async def test_low_confidence_mapping_holds_for_review(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    m = hi_mapping("2024-01", "2024-02", "2024-03")
    m.mappings[2].confidence = "low"
    fake_llm.queue(m)
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="u.csv")
    await svc.process_dataset(ds_id)
    assert (await svc.get_dataset(ds_id)).status == "needs_review"


async def test_ambiguous_units_hold_for_review(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("Jan 2024", "Feb 2024"))
    ds_id = await svc.create_from_upload(data=AMBIGUOUS_CSV, name="amb.csv")
    await svc.process_dataset(ds_id)
    assert (await svc.get_dataset(ds_id)).status == "needs_review"


async def test_confirm_mapping_revalidates_and_persists(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    m = hi_mapping("2024-01", "2024-02", "2024-03")
    m.mappings[2].confidence = "low"
    fake_llm.queue(m)
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="u.csv")
    await svc.process_dataset(ds_id)
    confirmed = hi_mapping("2024-01", "2024-02", "2024-03")
    await svc.confirm_mapping(ds_id, confirmed, unit_overrides={})
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "validated" and detail.mapping_auto_applied is False


async def test_blocker_blocks(session_factory, fake_llm, mem_blobs):
    dup = CLEAN_CSV + b"Alpha Fund,Global Macro,2,20,monthly,30,0,0,1200,dup,0.01,0.02,0.03\n"
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=dup, name="dup.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert detail.validation is not None and detail.validation.blockers >= 1


async def test_get_missing_dataset_raises_not_found(session_factory, fake_llm, mem_blobs):
    import uuid

    from app.core.errors import AppError

    svc = make_service(session_factory, fake_llm, mem_blobs)
    with pytest.raises(AppError):
        await svc.get_dataset(uuid.uuid4())


# ── coverage micro-tests (straggler branches) ─────────────────────────────────
PERCENT_CSV = (
    _META + b",2024-01,2024-02,2024-03\n"
    + b"Delta Fund,CTA,1.5,15,monthly,15,0,0,500,trend,2.50,-1.80,3.20\n"
    + b"Echo Fund,Credit,2,20,quarterly,90,25,12,800,marks,1.90,2.10,2.80\n"
)
# magnitudes pool > 1.5 → unambiguously percent; conversion divides by 100 → fix_applied changelog


async def test_list_datasets_empty(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    out = await svc.list_datasets()
    assert out.items == []


async def test_list_datasets_after_upload(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    await svc.create_from_upload(data=CLEAN_CSV, name="a.csv")
    out = await svc.list_datasets()
    assert len(out.items) == 1 and out.items[0].n_funds == 0


async def test_dataset_funds_empty(session_factory, fake_llm, mem_blobs, seed):
    from tests.features.universe.seeding import seed_dataset

    svc = make_service(session_factory, fake_llm, mem_blobs)
    ds = await seed_dataset(seed)
    funds = await svc.dataset_funds(ds.id)
    assert funds.items == []


async def test_percent_block_converts_and_logs(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=PERCENT_CSV, name="pct.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "validated"
    assert detail.validation is not None
    assert detail.validation.fixes >= 1
    assert any("percent" in c or "to decimal" in c for c in detail.validation.fix_changelog)
    funds = await svc.dataset_funds(ds_id)
    assert {f.name for f in funds.items} == {"Delta Fund", "Echo Fund"}


async def test_empty_csv_blocks_not_stuck_processing(session_factory, fake_llm, mem_blobs):
    # R4-F3 fail-closed: a header-only CSV is bad input; process_dataset must move the dataset to
    # the terminal `blocked` state (with the reason captured), NOT strand it in `processing`.
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01"))
    ds_id = await svc.create_from_upload(data=b"Fund Name,2024-01\n", name="head.csv")
    await svc.process_dataset(ds_id)  # must NOT raise — fail-closed records a terminal state
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert detail.validation is not None
    assert any(i.rule == "processing_failed" for i in detail.validation.issues)


async def test_undecodable_csv_blocks_not_stuck_processing(session_factory, fake_llm, mem_blobs):
    # a non-UTF-8 (utf-16) file must NOT surface as an unhandled UnicodeDecodeError (500) nor strand
    # the dataset in `processing`; it lands in `blocked` with the failure recorded.
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01"))
    raw = "Fund Name,2024-01\nAlpha,0.01\nBravo,0.02\n".encode("utf-16")
    ds_id = await svc.create_from_upload(data=raw, name="utf16.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert any(i.rule == "processing_failed" for i in detail.validation.issues)


async def test_ragged_overfull_row_blocks_not_stuck_processing(session_factory, fake_llm, mem_blobs):
    # a data row with MORE cells than the header makes pandas raise ParserError → fail-closed to
    # `blocked`, never a 500 and never stuck in `processing`.
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01"))
    raw = b"Fund Name,2024-01\nAlpha,0.01,0.02,0.03\nBravo,0.02\n"
    ds_id = await svc.create_from_upload(data=raw, name="ragged.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert any(i.rule == "processing_failed" for i in detail.validation.issues)


async def test_read_csv_still_raises_invalid_input_on_bad_input(mem_blobs):
    # The underlying parse guard is unchanged: _read_csv itself maps bad input to a 422
    # InvalidInputError (the trigger process_dataset now catches and turns into `blocked`).
    from app.core.errors import InvalidInputError
    from app.features.universe.service import _read_csv

    for raw in (b"Fund Name,2024-01\n",                                   # header-only
                "Fund Name,2024-01\nA,0.01\n".encode("utf-16"),           # undecodable
                b"Fund Name,2024-01\nA,0.01,0.02,0.03\nB,0.02\n"):        # ragged
        with pytest.raises(InvalidInputError) as ei:
            _read_csv(raw)
        assert ei.value.status_code == 422


async def test_llm_failure_during_processing_blocks(session_factory, fake_llm, mem_blobs):
    # R4-F3 / R1-F1: an LLM failure in _suggest_mapping (the unguarded path the brief flags) must
    # also be fail-closed → `blocked`, not a dataset stranded in `processing` after retries exhaust.
    class _BoomLLM:
        async def extract_structured(self, **kwargs):
            raise RuntimeError("LLM upstream 503")

        async def tool_turn(self, **kwargs):  # pragma: no cover - unused
            raise NotImplementedError

        async def embed(self, texts):  # pragma: no cover - unused
            raise NotImplementedError

    svc = make_service(session_factory, _BoomLLM(), mem_blobs)
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="clean.csv")
    await svc.process_dataset(ds_id)  # must not raise
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert any(i.rule == "processing_failed" for i in detail.validation.issues)


async def test_inf_cell_does_not_crash_and_warns(session_factory, fake_llm, mem_blobs, seed):
    # 'inf' parses to float('inf') via Python; it must NOT reach Numeric(14,8) (overflow→500 and
    # the dataset stranded in 'processing'). It becomes a non_numeric warning; the rest persists.
    from sqlalchemy import select

    from app.adapters.orm import UniverseFund, UniverseReturn

    csv = (b"Fund Name,Strategy,2024-01,2024-02\n"
           b"Alpha Fund,Macro,inf,0.02\n")
    mapping = HeaderMapping(mappings=[
        ColumnMapping(source_header="Fund Name", canonical="fund_name", confidence="high"),
        ColumnMapping(source_header="Strategy", canonical="strategy", confidence="high"),
        ColumnMapping(source_header="2024-01", canonical="return_month", month="2024-01",
                      confidence="high"),
        ColumnMapping(source_header="2024-02", canonical="return_month", month="2024-02",
                      confidence="high"),
    ])
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(mapping)
    ds_id = await svc.create_from_upload(data=csv, name="inf.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "validated"           # reached a terminal state, not stuck processing
    assert detail.validation is not None
    assert any(i.rule == "non_numeric_cell" for i in detail.validation.issues)
    fund = (await seed.execute(
        select(UniverseFund).where(UniverseFund.dataset_id == ds_id))).scalars().one()
    persisted = (await seed.execute(select(UniverseReturn).where(
        UniverseReturn.universe_fund_id == fund.id))).scalars().all()
    # only the finite 2024-02 cell persisted; the inf cell was dropped
    assert [r.source_col for r in persisted] == ["2024-02"]
    assert all(float(r.return_decimal) == pytest.approx(0.02) for r in persisted)


async def test_nan_cell_never_persists(session_factory, fake_llm, mem_blobs, seed):
    # 'nan%' → float('nan'); NaN persists silently in Numeric and corrupts every metric over the
    # fund. It must be rejected as non-numeric, so the column shows a gap, not a NaN row.
    import math

    from sqlalchemy import select

    from app.adapters.orm import UniverseFund, UniverseReturn

    csv = (b"Fund Name,Strategy,2024-01,2024-02,2024-03\n"
           b"Alpha Fund,Macro,0.01,nan%,0.03\n")
    mapping = HeaderMapping(mappings=[
        ColumnMapping(source_header="Fund Name", canonical="fund_name", confidence="high"),
        ColumnMapping(source_header="Strategy", canonical="strategy", confidence="high"),
        *[ColumnMapping(source_header=m, canonical="return_month", month=m, confidence="high")
          for m in ("2024-01", "2024-02", "2024-03")],
    ])
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(mapping)
    ds_id = await svc.create_from_upload(data=csv, name="nan.csv")
    await svc.process_dataset(ds_id)
    fund = (await seed.execute(
        select(UniverseFund).where(UniverseFund.dataset_id == ds_id))).scalars().one()
    persisted = (await seed.execute(select(UniverseReturn).where(
        UniverseReturn.universe_fund_id == fund.id))).scalars().all()
    assert {r.source_col for r in persisted} == {"2024-01", "2024-03"}     # 2024-02 dropped
    assert not any(math.isnan(float(r.return_decimal)) for r in persisted)  # no NaN reached the DB


async def test_missing_fund_name_is_blocker(session_factory, fake_llm, mem_blobs):
    csv = (b"Fund Name,Strategy,Mgmt Fee %,Perf Fee %,Redemption,Notice (days),Gate %,"
           b"Lock-up (mo),AUM ($mm),Notes,2024-01,2024-02,2024-03\n"
           b",Global Macro,2,20,monthly,30,0,0,1200,blank name,0.01,0.02,0.03\n")
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=csv, name="noname.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert detail.validation is not None
    assert any(i.rule == "missing_fund_name" for i in detail.validation.issues)


async def test_non_numeric_and_implausible_cells_warn(session_factory, fake_llm, mem_blobs):
    # 'oops' → non_numeric warning; 5.0 (decimal) → implausible_return (>3.0) warning
    csv = (b"Fund Name,Strategy,Mgmt Fee %,Perf Fee %,Redemption,Notice (days),Gate %,"
           b"Lock-up (mo),AUM ($mm),Notes,2024-01,2024-02,2024-03\n"
           b"Foxtrot Fund,CTA,1.5,15,monthly,15,0,0,500,note,0.01,oops,5.0\n")
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=csv, name="dirty.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.validation is not None
    rules = {i.rule for i in detail.validation.issues}
    assert "non_numeric_cell" in rules
    assert "implausible_return" in rules


async def test_excel_artifact_fix_logged(session_factory, fake_llm, mem_blobs):
    csv = (b'Fund Name,Strategy,Mgmt Fee %,Perf Fee %,Redemption,Notice (days),Gate %,'
           b'Lock-up (mo),AUM ($mm),Notes,2024-01,2024-02,2024-03\n'
           b'Golf Fund,CTA,1.5,15,monthly,15,0,0,500,note,="0.01",0.02,0.03\n')
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=csv, name="excel.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.validation is not None
    assert any("excel_wrapper" in c for c in detail.validation.fix_changelog)


async def test_missing_interior_month_warns(session_factory, fake_llm, mem_blobs):
    # gap: 2024-01 present, 2024-02 empty, 2024-03 present → missing_month for 2024-02
    csv = (b"Fund Name,Strategy,Mgmt Fee %,Perf Fee %,Redemption,Notice (days),Gate %,"
           b"Lock-up (mo),AUM ($mm),Notes,2024-01,2024-02,2024-03\n"
           b"Hotel Fund,CTA,1.5,15,monthly,15,0,0,500,note,0.01,,0.03\n")
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=csv, name="gap.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.validation is not None
    assert any(i.rule == "missing_month" for i in detail.validation.issues)


async def test_near_duplicate_fund_warns(session_factory, fake_llm, mem_blobs):
    csv = (b"Fund Name,Strategy,Mgmt Fee %,Perf Fee %,Redemption,Notice (days),Gate %,"
           b"Lock-up (mo),AUM ($mm),Notes,2024-01,2024-02,2024-03\n"
           b"Iceberg Capital Fund,CTA,1.5,15,monthly,15,0,0,500,note,0.01,0.02,0.03\n"
           b"Iceberg Capital Fund Ltd,CTA,1.5,15,monthly,15,0,0,510,note,0.01,0.02,0.03\n")
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=csv, name="near.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.validation is not None
    assert any(i.rule == "near_duplicate_fund" for i in detail.validation.issues)


async def test_confirm_on_validated_dataset_conflicts(session_factory, fake_llm, mem_blobs, seed):
    from app.core.errors import AppError
    from tests.features.universe.seeding import seed_dataset

    svc = make_service(session_factory, fake_llm, mem_blobs)
    ds = await seed_dataset(seed, status="validated")
    with pytest.raises(AppError):
        await svc.confirm_mapping(ds.id, hi_mapping("2024-01"), unit_overrides={})


async def test_confirm_on_blocked_reparses_and_can_validate(session_factory, fake_llm, mem_blobs):
    # First processing blocks (duplicate fund row); confirm re-parses the corrected mapping.
    dup = CLEAN_CSV + b"Alpha Fund,Global Macro,2,20,monthly,30,0,0,1200,dup,0.01,0.02,0.03\n"
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=dup, name="dup.csv")
    await svc.process_dataset(ds_id)
    assert (await svc.get_dataset(ds_id)).status == "blocked"
    # re-confirm with a percent override exercises the override branch + the delete-old path
    await svc.confirm_mapping(ds_id, hi_mapping("2024-01", "2024-02", "2024-03"),
                              unit_overrides={"__returns__": "decimal"})
    detail = await svc.get_dataset(ds_id)
    # still blocked (the duplicate fund persists) but the re-parse ran without error
    assert detail.status == "blocked"
    assert detail.mapping_auto_applied is False


async def test_duplicate_month_is_blocker(session_factory, fake_llm, mem_blobs):
    # two differently-styled headers both resolve to 2024-01 → duplicate_month blocker
    csv = (b"Fund Name,Strategy,2024-01,Jan 2024,2024-02\n"
           b"Juliet Fund,CTA,0.01,0.011,0.02\n")
    mapping = HeaderMapping(mappings=[
        ColumnMapping(source_header="Fund Name", canonical="fund_name", confidence="high"),
        ColumnMapping(source_header="Strategy", canonical="strategy", confidence="high"),
        ColumnMapping(source_header="2024-01", canonical="return_month", month="2024-01",
                      confidence="high"),
        ColumnMapping(source_header="Jan 2024", canonical="return_month", month="2024-01",
                      confidence="high"),
        ColumnMapping(source_header="2024-02", canonical="return_month", month="2024-02",
                      confidence="high"),
    ])
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(mapping)
    ds_id = await svc.create_from_upload(data=csv, name="dupmonth.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "blocked"
    assert detail.validation is not None
    assert any(i.rule == "duplicate_month" for i in detail.validation.issues)


async def test_full_year_fund_no_short_track_and_term_edge_cases(session_factory, fake_llm,
                                                                  mem_blobs):
    # 12 months → short_track branch skipped; empty AUM cell + non-numeric notice → term skips
    months = [f"2024-{mo:02d}" for mo in range(1, 13)]
    header = "Fund Name,Strategy,Notice (days),AUM ($mm)," + ",".join(months) + "\n"
    vals = ",".join(f"{0.01 + i * 0.001:.4f}" for i in range(12))
    # Notice column carries 'soon' (non-numeric numeric-key) and AUM is blank (empty numeric-key)
    row = "Kilo Fund,CTA,soon,," + vals + "\n"
    csv = (header + row).encode()
    cols = [
        ColumnMapping(source_header="Fund Name", canonical="fund_name", confidence="high"),
        ColumnMapping(source_header="Strategy", canonical="strategy", confidence="high"),
        ColumnMapping(source_header="Notice (days)", canonical="notice_days", confidence="high"),
        ColumnMapping(source_header="AUM ($mm)", canonical="aum_musd", confidence="high"),
    ]
    for m in months:
        cols.append(ColumnMapping(source_header=m, canonical="return_month", month=m,
                                  confidence="high"))
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(HeaderMapping(mappings=cols))
    ds_id = await svc.create_from_upload(data=csv, name="year.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "validated"
    assert detail.validation is not None
    assert not any(i.rule == "short_track" for i in detail.validation.issues)
    funds = await svc.dataset_funds(ds_id)
    fund = funds.items[0]
    assert fund.n_months == 12
    # non-numeric notice + empty aum → neither key recorded
    assert "notice_days" not in fund.liquidity_terms or fund.liquidity_terms.get("notice_days") is None
    assert fund.aum_musd is None


async def test_three_distinct_funds_no_false_dupes(session_factory, fake_llm, mem_blobs):
    # three clearly-distinct names: the 3rd is compared against TWO prior fingerprints,
    # the first comparison is below threshold and the loop continues (no near-dup flagged)
    csv = (b"Fund Name,Strategy,2024-01,2024-02,2024-03\n"
           b"Lima Capital,CTA,0.01,0.02,0.03\n"
           b"Mike Partners,Credit,0.01,0.02,0.03\n"
           b"November Advisors,Macro,0.01,0.02,0.03\n")
    mapping = HeaderMapping(mappings=[
        ColumnMapping(source_header="Fund Name", canonical="fund_name", confidence="high"),
        ColumnMapping(source_header="Strategy", canonical="strategy", confidence="high"),
        ColumnMapping(source_header="2024-01", canonical="return_month", month="2024-01",
                      confidence="high"),
        ColumnMapping(source_header="2024-02", canonical="return_month", month="2024-02",
                      confidence="high"),
        ColumnMapping(source_header="2024-03", canonical="return_month", month="2024-03",
                      confidence="high"),
    ])
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(mapping)
    ds_id = await svc.create_from_upload(data=csv, name="three.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.validation is not None
    assert not any(i.rule in ("duplicate_fund", "near_duplicate_fund")
                   for i in detail.validation.issues)
    assert detail.validation.n_funds == 3


async def test_validated_dataset_defers_compute_metrics(session_factory, fake_llm, mem_blobs,
                                                         monkeypatch):
    # the validated → compute trigger: a clean CSV defers compute_metrics post-commit
    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.metrics.tasks as metrics_tasks

    monkeypatch.setattr(metrics_tasks.compute_metrics_task, "defer_async", fake_defer)
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="universe.csv")
    await svc.process_dataset(ds_id)
    assert (await svc.get_dataset(ds_id)).status == "validated"
    assert deferred == [{"dataset_id": str(ds_id)}]


async def test_blocked_dataset_does_not_defer_compute(session_factory, fake_llm, mem_blobs,
                                                       monkeypatch):
    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.metrics.tasks as metrics_tasks

    monkeypatch.setattr(metrics_tasks.compute_metrics_task, "defer_async", fake_defer)
    dup = CLEAN_CSV + b"Alpha Fund,Global Macro,2,20,monthly,30,0,0,1200,dup,0.01,0.02,0.03\n"
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=dup, name="dup.csv")
    await svc.process_dataset(ds_id)
    assert (await svc.get_dataset(ds_id)).status == "blocked"
    assert deferred == []  # blocked datasets never trigger compute


async def test_defer_compute_failure_is_swallowed(session_factory, fake_llm, mem_blobs,
                                                  monkeypatch):
    # a queue hiccup must not roll back a clean validation (fail-soft)
    async def boom(**kwargs):
        raise RuntimeError("queue down")

    import app.features.metrics.tasks as metrics_tasks

    monkeypatch.setattr(metrics_tasks.compute_metrics_task, "defer_async", boom)
    svc = make_service(session_factory, fake_llm, mem_blobs)
    fake_llm.queue(hi_mapping("2024-01", "2024-02", "2024-03"))
    ds_id = await svc.create_from_upload(data=CLEAN_CSV, name="u.csv")
    await svc.process_dataset(ds_id)   # must not raise despite the defer failure
    assert (await svc.get_dataset(ds_id)).status == "validated"


async def test_confirm_with_percent_override_converts(session_factory, fake_llm, mem_blobs):
    svc = make_service(session_factory, fake_llm, mem_blobs)
    m = hi_mapping("Jan 2024", "Feb 2024")  # ambiguous units → needs_review
    fake_llm.queue(m)
    ds_id = await svc.create_from_upload(data=AMBIGUOUS_CSV, name="amb.csv")
    await svc.process_dataset(ds_id)
    assert (await svc.get_dataset(ds_id)).status == "needs_review"
    await svc.confirm_mapping(ds_id, hi_mapping("Jan 2024", "Feb 2024"),
                              unit_overrides={"__returns__": "percent"})
    detail = await svc.get_dataset(ds_id)
    assert detail.status == "validated" and detail.mapping_auto_applied is False
    assert detail.validation is not None
    assert any("override" in c for c in detail.validation.fix_changelog)
    funds = await svc.dataset_funds(ds_id)
    # 1.1 percent → 0.011 decimal: aum present, returns converted
    assert funds.items[0].n_months == 2


# ── Option B: Drive CSV auto-ingestion (separate folder, shared connection) ───────────
# Mirrors tests/features/ingestion/test_service.py's sync suite, but for fund-universe CSVs
# landing as Dataset(source="drive") rows with dedup/supersede lineage.
_UNIV_FOLDER = "csv-folder-1"
_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


def _drive_svc(session_factory, drive, blobs, settings, *, llm=None):
    from app.features.universe.service import UniverseService

    return UniverseService(session_factory=session_factory, llm=llm or FakeLLM(), blobs=blobs,
                           clock=FakeClock(), drive=drive, settings=settings)


def _csv_file(file_id="c1", *, md5="m1", mime="text/csv", name="universe.csv",
              size=10):
    from datetime import UTC, datetime

    from app.adapters.protocols import DriveFile

    return DriveFile(file_id=file_id, name=name, mime_type=mime, md5=md5, size_bytes=size,
                     modified_at=datetime(2026, 6, 1, tzinfo=UTC))


async def _seed_conn(seed, settings, *, status="active"):
    from app.adapters import crypto
    from app.adapters.orm import GoogleConnection

    conn = GoogleConnection(
        refresh_token_enc=crypto.encrypt_token("rt-stored", settings.token_encryption_key),
        granted_scopes=_DRIVE_SCOPE, status=status,
    )
    seed.add(conn)
    await seed.flush()
    return conn


async def _seed_watch(seed, conn, *, folder=_UNIV_FOLDER, name="CSV Folder"):
    from app.adapters.orm import UniverseWatch

    watch = UniverseWatch(connection_id=conn.id, folder_id=folder, folder_name=name)
    seed.add(watch)
    await seed.flush()
    return watch


# ── watch get/set ─────────────────────────────────────────────────────────────────
async def test_get_universe_watch_disconnected(session_factory, fake_drive, mem_blobs, settings):
    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)
    status = await svc.get_universe_watch()
    assert status.connected is False and status.status == "disconnected"
    assert status.folder_id is None and status.folder_name is None


async def test_get_universe_watch_connected_no_folder(seed, session_factory, fake_drive,
                                                      mem_blobs, settings):
    await _seed_conn(seed, settings)
    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)
    status = await svc.get_universe_watch()
    assert status.connected is True and status.status == "active"
    assert status.folder_id is None  # connection but no UniverseWatch yet


async def test_get_universe_watch_with_folder(seed, session_factory, fake_drive, mem_blobs,
                                              settings):
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn, folder="f9", name="My CSVs")
    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)
    status = await svc.get_universe_watch()
    assert status.folder_id == "f9" and status.folder_name == "My CSVs"


async def test_set_universe_watch_inserts_then_updates(seed, session_factory, fake_drive,
                                                       mem_blobs, settings):
    from sqlalchemy import func, select

    from app.adapters.orm import UniverseWatch

    conn = await _seed_conn(seed, settings)
    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)

    await svc.set_universe_watch("folder-A", "Folder A")
    watch = await seed.scalar(select(UniverseWatch).where(UniverseWatch.connection_id == conn.id))
    assert watch is not None and watch.folder_id == "folder-A"

    # second call upserts the SAME row (one per connection), not a duplicate
    await svc.set_universe_watch("folder-B", "Folder B")
    await seed.refresh(watch)
    assert watch.folder_id == "folder-B" and watch.folder_name == "Folder B"
    n = await seed.scalar(select(func.count()).select_from(UniverseWatch))
    assert n == 1


async def test_set_universe_watch_requires_connection(session_factory, fake_drive, mem_blobs,
                                                      settings):
    from app.core.errors import InvalidInputError

    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)
    with pytest.raises(InvalidInputError, match="no_active_connection"):
        await svc.set_universe_watch("f", "F")


# ── sync: no-op branches ────────────────────────────────────────────────────────────
async def test_sync_universe_no_connection_empty_report(session_factory, fake_drive, mem_blobs,
                                                        settings):
    from app.features.universe.service import UniverseSyncReport

    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)
    assert await svc.sync_universe_once() == UniverseSyncReport()


async def test_sync_universe_no_folder_empty_report(seed, session_factory, fake_drive, mem_blobs,
                                                    settings):
    from app.features.universe.service import UniverseSyncReport

    await _seed_conn(seed, settings)  # connection but no UniverseWatch
    svc = _drive_svc(session_factory, fake_drive, mem_blobs, settings)
    assert await svc.sync_universe_once() == UniverseSyncReport()


async def test_sync_universe_stale_token_survives_and_marks_conn(seed, session_factory,
                                                                 mem_blobs, settings):
    from app.features.universe.service import UniverseSyncReport
    from tests.fakes import FakeDrive

    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file()]}, blobs={"c1": b"x"}, fail_refresh=True)
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()  # must not raise
    await seed.refresh(conn)
    assert report == UniverseSyncReport()
    assert conn.status == "stale"


# ── sync: create / skip / supersede ─────────────────────────────────────────────────
async def test_sync_universe_creates_dataset_from_new_csv(seed, session_factory, mem_blobs,
                                                          settings, monkeypatch):
    from sqlalchemy import select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)

    body = b"Fund Name,2024-01\nAlpha Fund,0.01\n"
    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file(md5="md5-A")]}, blobs={"c1": body})
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()
    assert (report.created, report.superseded, report.skipped) == (1, 0, 0)

    ds = await seed.scalar(select(Dataset).where(Dataset.drive_file_id == "c1"))
    assert ds is not None
    assert ds.source == "drive" and ds.status == "received"
    assert ds.drive_md5 == "md5-A" and ds.name == "universe.csv"
    assert ds.drive_modified_time is not None
    assert ds.supersedes is None
    assert mem_blobs.load(ds.blob_ref) == body  # bytes saved to the blob store
    # processing was kicked onto the queue for the new dataset
    assert deferred == [{"dataset_id": str(ds.id)}]
    assert "download:c1" in drive.calls


async def test_sync_universe_one_bad_file_skipped_others_created(seed, session_factory, mem_blobs,
                                                                 settings, monkeypatch):
    # R1-F1 regression: a mid-loop download failure on ONE file must NOT abort the whole poll and
    # orphan datasets created for the other files. The failing file is logged + skipped; the rest
    # are created AND still enqueued for processing.
    from sqlalchemy import select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)

    # file "b1" is missing from blobs → FakeDrive.download raises KeyError mid-loop.
    drive = FakeDrive(
        files={_UNIV_FOLDER: [
            _csv_file(file_id="a1", name="a.csv", md5="A"),
            _csv_file(file_id="b1", name="b.csv", md5="B"),  # download will fail
            _csv_file(file_id="c1", name="c.csv", md5="C"),
        ]},
        blobs={"a1": b"Fund Name,2024-01\nA,0.01\n",
               "c1": b"Fund Name,2024-01\nC,0.03\n"},   # no "b1" → KeyError on download
    )
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()  # must not raise despite the bad file

    # the two good files were created; the bad one counted as skipped (isolated)
    assert report.created == 2
    assert report.skipped == 1
    created = {d.drive_file_id for d in (await seed.scalars(
        select(Dataset).where(Dataset.source == "drive")))}
    assert created == {"a1", "c1"}              # b1 orphaned nothing
    # both good datasets were still enqueued for processing (not lost)
    enqueued_files = set()
    for kw in deferred:
        ds = await seed.scalar(select(Dataset).where(Dataset.id == uuid.UUID(str(kw["dataset_id"]))))
        enqueued_files.add(ds.drive_file_id)
    assert enqueued_files == {"a1", "c1"}


async def test_sync_universe_skips_unchanged_md5(seed, session_factory, mem_blobs, settings):
    from sqlalchemy import func, select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file(md5="same")]}, blobs={"c1": b"x"})
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    # pre-existing drive dataset with the identical md5
    seed.add(Dataset(name="universe.csv", source="drive", status="validated", blob_ref="mem://o",
                     drive_file_id="c1", drive_md5="same"))
    await seed.flush()
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()
    assert (report.created, report.superseded, report.skipped) == (0, 0, 1)
    n = await seed.scalar(select(func.count()).select_from(Dataset))
    assert n == 1  # no new row created


async def test_sync_universe_skips_when_drive_omits_md5_but_content_unchanged(
    seed, session_factory, mem_blobs, settings
):
    # Drive omitted md5Checksum AND a dataset already exists whose stored md5 equals the
    # content hash → skip (the download-then-hash fallback path for an existing file).
    import hashlib

    from sqlalchemy import func, select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    body = b"Fund Name,2024-01\nAlpha,0.01\n"
    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file(md5=None)]}, blobs={"c1": body})
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    seed.add(Dataset(name="universe.csv", source="drive", status="validated", blob_ref="mem://o",
                     drive_file_id="c1", drive_md5=hashlib.md5(body).hexdigest()))
    await seed.flush()
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()
    assert (report.created, report.superseded, report.skipped) == (0, 0, 1)
    n = await seed.scalar(select(func.count()).select_from(Dataset))
    assert n == 1  # content unchanged → no new row despite the missing Drive md5


async def test_sync_universe_supersedes_on_md5_change(seed, session_factory, mem_blobs, settings,
                                                      monkeypatch):
    from sqlalchemy import select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)

    new_body = b"Fund Name,2024-01\nAlpha Fund,0.02\n"
    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file(md5="new")]}, blobs={"c1": new_body})
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    old = Dataset(name="universe.csv", source="drive", status="validated", blob_ref="mem://old",
                  drive_file_id="c1", drive_md5="old")
    seed.add(old)
    await seed.flush()
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()
    assert (report.created, report.superseded, report.skipped) == (0, 1, 0)

    new_ds = await seed.scalar(
        select(Dataset).where(Dataset.drive_file_id == "c1", Dataset.drive_md5 == "new")
    )
    assert new_ds is not None
    assert new_ds.supersedes == old.id  # append-only lineage points back at the old row
    await seed.refresh(old)
    assert old.status == "validated"  # the old snapshot is untouched (immutable)
    assert deferred == [{"dataset_id": str(new_ds.id)}]


async def test_sync_universe_computes_md5_when_drive_omits_it(seed, session_factory, mem_blobs,
                                                             settings, monkeypatch):
    # Drive omitted md5Checksum → service hashes the downloaded bytes (so dedup still works).
    import hashlib

    from sqlalchemy import select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    async def fake_defer(**kwargs):
        pass

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)

    body = b"Fund Name,2024-01\nAlpha,0.01\n"
    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file(md5=None)]}, blobs={"c1": body})
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    await svc.sync_universe_once()
    ds = await seed.scalar(select(Dataset).where(Dataset.drive_file_id == "c1"))
    assert ds.drive_md5 == hashlib.md5(body).hexdigest()


# ── sync: file acceptance (mime + .csv suffix) ──────────────────────────────────────
async def test_sync_universe_skips_non_csv(seed, session_factory, mem_blobs, settings):
    from tests.fakes import FakeDrive

    drive = FakeDrive(
        files={_UNIV_FOLDER: [_csv_file(file_id="pdf1", mime="application/pdf", name="doc.pdf")]},
        blobs={"pdf1": b"%PDF"},
    )
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()
    assert (report.created, report.skipped) == (0, 1)


async def test_sync_universe_accepts_ms_excel_and_csv_suffix(seed, session_factory, mem_blobs,
                                                            settings, monkeypatch):
    # An Excel-exported CSV (vnd.ms-excel) AND an octet-stream named *.csv both qualify.
    from sqlalchemy import func, select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    async def fake_defer(**kwargs):
        pass

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)

    drive = FakeDrive(
        files={_UNIV_FOLDER: [
            _csv_file(file_id="x1", mime="application/vnd.ms-excel", name="excel.csv", md5="a"),
            _csv_file(file_id="x2", mime="application/octet-stream", name="weird.CSV", md5="b"),
        ]},
        blobs={"x1": b"Fund Name,2024-01\nA,0.01\n", "x2": b"Fund Name,2024-01\nB,0.02\n"},
    )
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()
    assert report.created == 2
    n = await seed.scalar(select(func.count()).select_from(Dataset))
    assert n == 2


async def test_sync_universe_defer_failure_is_swallowed(seed, session_factory, mem_blobs,
                                                        settings, monkeypatch):
    # a queue hiccup must not roll back a clean sync — the dataset is still persisted.
    from sqlalchemy import select

    from app.adapters.orm import Dataset
    from tests.fakes import FakeDrive

    async def boom(**kwargs):
        raise RuntimeError("queue down")

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", boom)

    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file()]},
                      blobs={"c1": b"Fund Name,2024-01\nA,0.01\n"})
    conn = await _seed_conn(seed, settings)
    await _seed_watch(seed, conn)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    report = await svc.sync_universe_once()  # must not raise
    assert report.created == 1
    ds = await seed.scalar(select(Dataset).where(Dataset.drive_file_id == "c1"))
    assert ds is not None  # persisted despite the defer failure


async def test_sync_universe_ignores_other_connections_watch(seed, session_factory, mem_blobs,
                                                            settings):
    # A stale connection's watch row must not drive sync (only the ACTIVE connection's does).
    from app.features.universe.service import UniverseSyncReport
    from tests.fakes import FakeDrive

    drive = FakeDrive(files={_UNIV_FOLDER: [_csv_file()]}, blobs={"c1": b"x"})
    stale = await _seed_conn(seed, settings, status="stale")
    await _seed_watch(seed, stale)
    svc = _drive_svc(session_factory, drive, mem_blobs, settings)

    # no ACTIVE connection → clean no-op even though a (stale) connection has a watch folder
    assert await svc.sync_universe_once() == UniverseSyncReport()
