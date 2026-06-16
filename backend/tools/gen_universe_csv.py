"""Generate a realistic-but-dirty fund-universe CSV + ground-truth manifest.

Usage: uv run python tools/gen_universe_csv.py
Deterministic (seeded). Returns are factor-model vs the REAL S&P 500 TR series from
fixtures/benchmarks_snapshot.json: r_fund = alpha_m + beta * r_bench + eps, so betas,
correlations, vols and drawdowns computed later are believable and drawdown months
align with real market events. The credit archetype is smoothed via Getmansky-Lo
(theta-weighted MA of true returns) so the lag-1 autocorrelation flag fires honestly.

Injected flaws (all recorded in manifest.json; validation tests assert each is caught):
  messy mixed-style month headers / ENTIRE return block reported in percent (stitched-
  source story; pooled unit inference must convert) / one month duplicated via two
  colliding header styles (one fund affected) / missing months / near-duplicate fund
  pair / Excel artifacts / short-track fund / AUM outlier / Getmansky-Lo smoothed fund.
"""
from __future__ import annotations

import csv
import json
import pathlib

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
SNAP = json.loads((ROOT / "fixtures" / "benchmarks_snapshot.json").read_text())
OUT_DIR = ROOT / "sample-data" / "universe"
rng = np.random.default_rng(7)

BENCH = SNAP["series"]["SP500TR"]            # {YYYY-MM: decimal}
MONTHS = sorted(BENCH)                        # ALL real months (22: 2024-01..2025-10)
B = np.array([BENCH[m] for m in MONTHS])

# name, strategy, beta, alpha_yr, idio_vol_yr, fees(mgmt,perf), liq(freq,notice,gate,lockup), aum
ARCHETYPES = [
    ("Long/Short Equity", 0.50, 0.020, 0.06, (1.5, 20), ("monthly", 30, 0, 0), (400, 2500)),
    ("Global Macro",      0.15, 0.030, 0.07, (2.0, 20), ("monthly", 45, 0, 0), (800, 6000)),
    ("Credit",            0.25, 0.035, 0.03, (2.0, 20), ("quarterly", 90, 25, 12), (600, 4000)),
    ("CTA",              -0.10, 0.040, 0.10, (1.5, 15), ("monthly", 15, 0, 0), (300, 3000)),
    ("Equity Market Neutral", 0.05, 0.030, 0.035, (1.5, 20), ("monthly", 30, 0, 0), (200, 1500)),
    ("Event Driven",      0.35, 0.025, 0.05, (1.5, 20), ("quarterly", 60, 0, 0), (500, 3500)),
    ("Fixed Income Arb",  0.10, 0.030, 0.02, (2.0, 20), ("quarterly", 90, 0, 6), (400, 2800)),
]
MANAGERS = ["Atlas", "Beacon", "Cascade", "Drummond", "Ellsworth", "Fairfield", "Granite",
            "Halcyon", "Ironwood", "Juniper", "Kestrel", "Larkspur", "Meridian", "Northgate",
            "Oakfield", "Pinnacle", "Quarry", "Ridgeline", "Sycamore", "Thornbury",
            "Umberton", "Vantage", "Westbrook", "Yorkfield", "Zephyr"]
NOTES = {
    "Long/Short Equity": "PM ex-{firm}; fundamental L/S, {n} names; net 30-60%.",
    "Global Macro": "Discretionary macro, rates/FX tilt; launched {yr}; ops review clean.",
    "Credit": "Stressed/perf credit; side-pocket history none; marks via third-party admin.",
    "CTA": "Systematic trend, 60+ markets; crisis-alpha mandate fit.",
    "Equity Market Neutral": "Stat-arb, factor-neutralized; capacity-aware sizing.",
    "Event Driven": "Merger-arb tilt; deal-break risk concentrated in Q4 {yr}.",
    "Fixed Income Arb": "RV in govvies/swap spreads; leverage 4-6x; nickels-steamroller profile.",
}
FIRMS = ["Citadel", "Millennium", "Brevan", "Point72", "DE Shaw"]
MON_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def gl_smooth(true_r: np.ndarray, theta=(0.5, 0.3, 0.2)) -> np.ndarray:
    """Getmansky-Lo observed returns: weighted MA of current+lagged true returns."""
    out = np.copy(true_r)
    for t in range(len(true_r)):
        acc, wsum = 0.0, 0.0
        for k, w in enumerate(theta):
            if t - k >= 0:
                acc, wsum = acc + w * true_r[t - k], wsum + w
        out[t] = acc / wsum
    return out


def series_for(beta: float, alpha_yr: float, idio_yr: float, *, smooth: bool,
               theta=(0.5, 0.3, 0.2)) -> np.ndarray:
    alpha_m, idio_m = alpha_yr / 12.0, idio_yr / np.sqrt(12.0)
    eps = rng.normal(0.0, idio_m, len(B))
    r = alpha_m + beta * B + eps
    return gl_smooth(r, theta) if smooth else r


def fmt_month(m: str, style: str) -> str:
    y, mo = m[:4], m[5:7]
    return {"iso": m, "slash": f"{mo}/{y}", "name": f"{MON_ABBR[int(mo) - 1]} {y}"}[style]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {"seed": 7, "months": MONTHS, "flaws": []}
    flaws: list[dict[str, object]] = manifest["flaws"]  # type: ignore[assignment]

    month_styles = ["iso", "name", "slash"]  # mixed header styles = mapping work for the LLM
    header_style = {m: month_styles[i % 3] for i, m in enumerate(MONTHS)}
    month_headers = [fmt_month(m, header_style[m]) for m in MONTHS]

    rows: list[list[str]] = []
    funds: list[dict[str, object]] = []
    fund_idx = 0
    for arch_i, (strat, beta, a_yr, iv_yr, fees, liq, aum_rng) in enumerate(ARCHETYPES):
        n = 4 if arch_i < 4 else 3                       # 4+4+4+4+3+3+3 = 25
        for _j in range(n):
            name = f"{MANAGERS[fund_idx]} {strat.split('/')[0].split()[0]} Fund"
            b_j = beta * float(rng.uniform(0.8, 1.2))
            a_j = a_yr * float(rng.uniform(0.6, 1.4))
            smooth = strat == "Credit"
            r = series_for(b_j, a_j, iv_yr, smooth=smooth)
            aum = float(rng.uniform(*aum_rng))
            funds.append({
                "name": name, "strategy": strat, "beta_true": round(b_j, 4),
                "alpha_yr_true": round(a_j, 4), "smoothed": smooth,
                "mgmt_fee": fees[0], "perf_fee": fees[1],
                "redemption": liq[0], "notice_days": liq[1], "gate_pct": liq[2],
                "lockup_months": liq[3], "aum_musd": round(aum, 1),
                "returns": {m: round(float(x), 6) for m, x in zip(MONTHS, r, strict=True)},
            })
            fund_idx += 1

    # ── inject flaws (record each in the manifest) ────────────────────────────
    # 1. smoothed fund boosted alpha → "too good to be true" showcase
    funds[8]["alpha_yr_true"] = 0.06
    r8 = series_for(float(funds[8]["beta_true"]), 0.06, 0.03, smooth=True)
    funds[8]["returns"] = {m: round(float(x), 6) for m, x in zip(MONTHS, r8, strict=True)}
    flaws.append({"kind": "smoothed_fund", "fund": funds[8]["name"]})
    # 2. gate fund: quarterly + 90d notice + 25% gate (Credit archetype) — the demo case
    gate_fund = next(f for f in funds if f["strategy"] == "Credit")
    flaws.append({"kind": "gate_liquidity_demo", "fund": gate_fund["name"]})
    # 3. short-track fund: only last 10 months
    short = funds[20]
    short["returns"] = {m: v for m, v in short["returns"].items() if m >= MONTHS[-10]}  # type: ignore[union-attr]
    flaws.append({"kind": "short_track", "fund": short["name"], "n_months": 10})
    # 4. missing months: drop interior months from two funds (indices valid for 22 months)
    for fi, miss_at in ((3, 4), (12, 15)):
        dropped = MONTHS[miss_at]
        del funds[fi]["returns"][dropped]  # type: ignore[union-attr]
        flaws.append({"kind": "missing_month", "fund": funds[fi]["name"], "month": dropped})
    # 5. duplicated month (two colliding header styles; realized at CSV-write below)
    flaws.append({"kind": "duplicate_month", "fund": funds[15]["name"], "month": MONTHS[5]})
    # 6. near-duplicate fund pair
    dup = dict(funds[2])
    dup["name"] = str(funds[2]["name"]).replace(" Fund", " Fund Ltd")
    dup["aum_musd"] = funds[2]["aum_musd"]
    funds.append(dup)
    flaws.append({"kind": "duplicate_fund_pair", "funds": [funds[2]["name"], dup["name"]]})
    # 7. AUM outlier
    funds[18]["aum_musd"] = 28000.0
    flaws.append({"kind": "aum_outlier", "fund": funds[18]["name"], "aum_musd": 28000.0})
    # 8. the ENTIRE return block is in percent (stitched-source reality; pooled inference)
    flaws.append({"kind": "percent_units", "scope": "all_return_columns"})
    # 9. Excel artifacts on fund 7's first 3 cells
    flaws.append({"kind": "excel_artifacts", "fund": funds[7]["name"], "cells": 3})

    # ── write the messy wide CSV ──────────────────────────────────────────────
    # duplicate-month flaw: a second column whose differently-styled header collides
    # with MONTHS[5]; only fund 15 has a value there (others empty)
    dup_m = MONTHS[5]
    dup_header = fmt_month(dup_m, "name" if header_style[dup_m] != "name" else "slash")
    headers = ["Fund Name", "Strategy", "Mgmt Fee %", "Perf Fee %", "Redemption",
               "Notice (days)", "Gate %", "Lock-up (mo)", "AUM ($mm)", "Notes",
               *month_headers, dup_header]
    rows.append(headers)
    for i, f in enumerate(funds):
        note = NOTES[str(f["strategy"])].format(
            firm=FIRMS[i % len(FIRMS)], n=int(rng.integers(40, 120)), yr=2019 + i % 4)
        rets: dict[str, float] = f["returns"]  # type: ignore[assignment]
        cells: list[str] = []
        for k, m in enumerate(MONTHS):
            if m not in rets:
                cells.append("")
                continue
            pv = rets[m] * 100.0                      # whole block in percent
            if i == 7 and k < 3:
                cells.append(f'="{pv:.4f}"')          # Excel artifact on top of percent
            else:
                cells.append(f"{pv:.4f}")
        # the colliding duplicate-month column: value only for fund 15
        cells.append(f"{rets[dup_m] * 100.0:.4f}" if i == 15 and dup_m in rets else "")
        rows.append([str(f["name"]), str(f["strategy"]), f'{f["mgmt_fee"]}', f'{f["perf_fee"]}',
                     str(f["redemption"]), str(f["notice_days"]), str(f["gate_pct"]),
                     str(f["lockup_months"]), str(f["aum_musd"]), note, *cells])

    with (OUT_DIR / "universe.csv").open("w", newline="") as fh:
        csv.writer(fh).writerows(rows)
    manifest["funds"] = funds
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"wrote {OUT_DIR}/universe.csv ({len(rows) - 1} rows) + manifest.json "  # noqa: T201
          f"({len(flaws)} flaws)")


if __name__ == "__main__":
    main()
