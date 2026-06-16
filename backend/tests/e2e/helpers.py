"""Shared helpers for the end-to-end flow test.

These build the FakeLLM fixture set from the *real* manifest cells for
``m01_atlas-global-opportunities-fund-ltd_2026-05.pdf`` so that the pipeline's
deterministic verification (quote-in-text + value-matches-quote + YTD arithmetic)
PASSES against the genuine PDF text layer — i.e. the document ends up ``ready``
with every monthly_return ``status='verified'``.

Nothing here is mocked beyond the two real seams (LLM, Drive). The PDF bytes,
the DB, the pipeline, the HTTP surface and the verification math are all real.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.schemas.extraction import (
    ClassifyResult,
    FundIdentity,
    ProvNum,
    ProvStr,
    ReportedStats,
    ReturnCell,
    ReturnsGrid,
    YtdCell,
)

# Repo layout: backend/tests/e2e/helpers.py -> repo root is parents[3].
_REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DIR = _REPO_ROOT / "sample-data" / "generated"
PDFS_DIR = SAMPLE_DIR / "pdfs"
MANIFEST_PATH = SAMPLE_DIR / "manifest.json"

TARGET_FILE = "m01_atlas-global-opportunities-fund-ltd_2026-05.pdf"


def load_manifest_doc(file: str = TARGET_FILE) -> dict:
    raw = json.loads(MANIFEST_PATH.read_text())
    return next(d for d in raw["documents"] if d["file"] == file)


def pdf_bytes(file: str = TARGET_FILE) -> bytes:
    return (PDFS_DIR / file).read_bytes()


def printed_token(val: float, *, estimate: bool = False) -> str:
    """Reproduce how the generator prints a return cell in the PDF text layer.

    e.g. 0.0464 -> '4.64%', -0.0149 -> '-1.49%', 0.0 -> '0.00%'; an estimate
    cell carries a trailing '*' (matches the footnote marker the generator emits).
    Verified in-test: every non-null cell token built this way occurs verbatim in
    the real PDF text and parses back to the manifest value.
    """
    pct = val * 100
    token = f"{pct:.2f}%"
    if abs(pct) < 0.005:  # avoid '-0.00%'
        token = "0.00%"
    if estimate:
        token += "*"
    return token


def build_grid_from_manifest(doc: dict) -> ReturnsGrid:
    """One ReturnsGrid covering every printed cell + YTD, with grounded quotes."""
    cells = doc["displayed_cells"]
    ytd_by_year = doc["ytd_by_year"]
    est_ym = doc["estimate_cell"]["ym"]

    return_cells: list[ReturnCell] = []
    for ym, val in cells.items():
        if val is None:
            continue
        year_s, month_s = ym.split("-")
        is_est = ym == est_ym
        return_cells.append(
            ReturnCell(
                year=int(year_s),
                month=int(month_s),
                value=val,
                is_estimate=is_est,
                source_quote=printed_token(val, estimate=is_est),
                page=1,
            )
        )

    ytd_cells: list[YtdCell] = []
    for year_s, val in ytd_by_year.items():
        # YTD prints as a bare percent at the end of each year row, e.g. '6.92%'.
        ytd_cells.append(
            YtdCell(year=int(year_s), value=val, source_quote=printed_token(val), page=1)
        )

    return ReturnsGrid(
        table_present=True,
        structure_note="rows=years 2019-2026, cols Jan..Dec + YTD; leading-minus negatives; * = estimate",
        markdown_transcription="(transcribed grid omitted in fixture)",
        cells=return_cells,
        ytd=ytd_cells,
    )


def build_identity(doc: dict) -> FundIdentity:
    """Identity with quotes that occur verbatim in the atlas PDF text layer.

    Only fields whose quote really appears in the document are populated, so the
    fund_facts they produce verify (status='verified'); the rest stay null.
    """
    blank = ProvStr()
    return FundIdentity(
        fund_name=ProvStr(
            value=doc["fund"],
            source_quote="Atlas Global Opportunities Fund Ltd",
            page=1,
            confidence="high",
        ),
        manager_firm=ProvStr(
            value="Atlas Capital Management LP", source_quote="Atlas Capital Management LP", page=1
        ),
        share_class=ProvStr(value="Class A", source_quote="Class A", page=1),
        currency=ProvStr(value="USD", source_quote="USD", page=1),
        strategy=ProvStr(
            value="Equity Long/Short", source_quote="Equity Long/Short", page=1, confidence="high"
        ),
        inception=ProvStr(value="Mar 2019", source_quote="Inception Mar 2019", page=1),
        as_of=ProvStr(value="May 2026", source_quote="As of May 2026", page=1),
        management_fee_pct=ProvNum(
            value=0.0175, source_quote="Management Fee 1.75%", page=1, confidence="high"
        ),
        incentive_fee_pct=ProvNum(value=0.15, source_quote="Performance Fee 15%", page=1),
        hurdle=blank,
        high_water_mark=ProvStr(value="yes", source_quote="high-water mark", page=1),
        redemption_frequency=ProvStr(value="Quarterly", source_quote="Monthly / Quarterly", page=1),
        notice_days=ProvNum(value=45.0, source_quote="45 days", page=1),
        lockup_months=ProvNum(value=24.0, source_quote="Lock-up 24 months", page=1),
        gate_pct=ProvNum(value=0.20, source_quote="Gate 20%", page=1),
        administrator=ProvStr(value="SS&C GlobeOp", source_quote="SS&C GlobeOp", page=1),
        auditor=ProvStr(value="RSM US LLP", source_quote="RSM US LLP", page=1),
        prime_brokers=ProvStr(value="Morgan Stanley & BofA", source_quote="Morgan Stanley & BofA", page=1),
        fund_aum=ProvStr(value="$490M", source_quote="$490M", page=1),
        firm_aum=ProvStr(value="$3.6B", source_quote="$3.6B", page=1),
    )


def build_stats() -> ReportedStats:
    """Risk stats with quotes that appear in the atlas RISK STATISTICS block."""
    return ReportedStats(
        annualized_return=ProvNum(value=0.0674, source_quote="6.74%", page=1, confidence="high"),
        annualized_volatility=ProvNum(value=0.0889, source_quote="8.89%", page=1),
        sharpe_ratio=ProvNum(value=0.44, source_quote="0.44", page=1),
        max_drawdown=ProvNum(value=-0.1114, source_quote="-11.14%", page=1),
        positive_months_pct=ProvNum(value=0.59, source_quote="59%", page=1),
        best_month=ProvNum(value=0.0639, source_quote="6.39%", page=1),
        worst_month=ProvNum(value=-0.078, source_quote="-7.80%", page=1),
    )


def build_classify() -> ClassifyResult:
    return ClassifyResult(doc_type="factsheet", confidence="high", reason="monthly performance factsheet")


def queue_factsheet(llm, doc: dict, *, votes: int = 3) -> ReturnsGrid:
    """Queue classify -> identity -> stats -> N identical grids on the FakeLLM.

    Order matters: the pipeline calls classify first, then gathers
    identity/stats/grid×N. FakeLLM pops per-schema, so queueing N grids satisfies
    the N gather() calls. Returns the grid (handy for value assertions).
    """
    grid = build_grid_from_manifest(doc)
    llm.queue(build_classify())
    llm.queue(build_identity(doc))
    llm.queue(build_stats())
    llm.queue(grid, *[build_grid_from_manifest(doc) for _ in range(votes - 1)])
    return grid


# Convenience: count of non-null monthly cells we expect persisted.
def expected_return_count(doc: dict) -> int:
    return sum(1 for v in doc["displayed_cells"].values() if v is not None)
