"""The committed sample universe (tools/gen_universe_csv.py) drives the validation
report end-to-end: every manifest flaw must surface; clean funds must persist."""
from __future__ import annotations

import json
import pathlib

import pytest

from app.features.universe.read_models import ColumnMapping, HeaderMapping
from app.features.universe.service import UniverseService
from tests.fakes import FakeClock, FakeLLM, MemBlobStore

pytestmark = pytest.mark.asyncio(loop_scope="session")

ROOT = pathlib.Path(__file__).resolve().parents[3]
CSV = (ROOT / "sample-data" / "universe" / "universe.csv").read_bytes()
MANIFEST = json.loads((ROOT / "sample-data" / "universe" / "manifest.json").read_text())


def full_mapping() -> HeaderMapping:
    """Deterministic stand-in for the LLM: map the generator's headers exactly."""
    import csv as _csv
    import io

    headers = next(_csv.reader(io.StringIO(CSV.decode())))
    static = {"Fund Name": "fund_name", "Strategy": "strategy", "Mgmt Fee %": "management_fee_pct",
              "Perf Fee %": "incentive_fee_pct", "Redemption": "redemption_frequency",
              "Notice (days)": "notice_days", "Gate %": "gate_pct",
              "Lock-up (mo)": "lockup_months", "AUM ($mm)": "aum_musd", "Notes": "notes"}
    from app.domain.csv_normalize import parse_month_header

    cols: list[ColumnMapping] = []
    for h in headers:
        if h in static:
            cols.append(ColumnMapping(source_header=h, canonical=static[h], confidence="high"))
        else:
            month = parse_month_header(h)
            assert month, f"generator produced unparseable month header {h!r}"
            cols.append(ColumnMapping(source_header=h, canonical="return_month",
                                      month=month, confidence="high"))
    return HeaderMapping(mappings=cols)


async def test_every_manifest_flaw_is_caught(session_factory) -> None:
    llm = FakeLLM()
    llm.queue(full_mapping())
    svc = UniverseService(session_factory=session_factory, llm=llm,
                          blobs=MemBlobStore(), clock=FakeClock())
    ds_id = await svc.create_from_upload(data=CSV, name="universe.csv")
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    assert detail.validation is not None
    rules = {(i.rule, i.fund) for i in detail.validation.issues}
    rule_names = {r for r, _ in rules}

    by_kind: dict[str, list[dict]] = {}
    for flaw in MANIFEST["flaws"]:
        by_kind.setdefault(flaw["kind"], []).append(flaw)

    for flaw in by_kind.get("missing_month", []):
        assert ("missing_month", flaw["fund"]) in rules
    for flaw in by_kind.get("short_track", []):
        assert ("short_track", flaw["fund"]) in rules
    assert "duplicate_month" in rule_names
    assert "duplicate_fund" in rule_names or "near_duplicate_fund" in rule_names
    if by_kind.get("percent_units"):
        assert "unit_conversion" in rule_names
        assert any("percent" in c for c in detail.validation.fix_changelog)
    if by_kind.get("excel_artifacts"):
        assert any("excel_wrapper" in c for c in detail.validation.fix_changelog)
    # dup-month + dup-fund are blockers → dataset blocked (correct: user must resolve)
    assert detail.status == "blocked"
    # AUM outlier + smoothing flags are SCORING-layer concerns (B3) — not asserted here.


async def test_sample_returns_survive_roundtrip(seed, session_factory) -> None:
    """Value fidelity end-to-end: a clean fund's persisted decimal returns equal the
    manifest ground truth (the CSV is percent; pooled inference must divide by 100)."""
    from sqlalchemy import select

    from app.adapters.orm import UniverseFund, UniverseReturn

    llm = FakeLLM()
    llm.queue(full_mapping())
    svc = UniverseService(session_factory=session_factory, llm=llm,
                          blobs=MemBlobStore(), clock=FakeClock())
    ds_id = await svc.create_from_upload(data=CSV, name="universe.csv")
    await svc.process_dataset(ds_id)
    funds = await svc.dataset_funds(ds_id)
    target = MANIFEST["funds"][0]
    row = next(f for f in funds.items if f.name == target["name"])
    months = sorted(target["returns"])
    assert row.n_months == len(months)
    fund_row = (await seed.execute(
        select(UniverseFund).where(UniverseFund.name == target["name"]))).scalars().one()
    first_month = months[0]
    persisted = (await seed.execute(
        select(UniverseReturn).where(
            UniverseReturn.universe_fund_id == fund_row.id))).scalars().all()
    got = next(r for r in persisted if r.month.isoformat()[:7] == first_month)
    # CSV carries 4 decimal places of the percent value → tolerance 1e-6 on the decimal
    assert float(got.return_decimal) == pytest.approx(
        target["returns"][first_month], abs=1e-6)
