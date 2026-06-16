"""Rebuild the committed benchmark snapshot from LIVE market data.

Fetches the S&P 500 Total Return index (``^SP500TR``) via yfinance (10y of monthly
bars, auto-adjusted) and derives decimal monthly returns keyed ``YYYY-MM`` (~119
months, window 2016-08..present). Optionally fetches the 3-month T-bill yield from
the keyless FRED CSV (``DGS3MO``) and converts the latest monthly end-of-period
annual yield ``y`` to a monthly decimal via ``(1 + y/100)**(1/12) - 1``; if FRED is
unreachable the series is simply absent (the backend's rf=0 fallback is wired/tested).

This REPLACES the partially-synthetic frontend-derived snapshot: the 2024 months were
real, but the 2025 months were synthetic frontend placeholders. We prove continuity by
asserting the 2024 overlap matches the OLD snapshot within 0.005, and print the 2025
overlap (which legitimately differs: synthetic -> real) as evidence.

Output is deterministic-SHAPED (sorted keys, fixed schema) though the data is live.

Usage: uv run --no-sync python tools/gen_benchmark_snapshot.py
Snapshot schema: {"series": {"SP500TR": {"2016-08": 0.0014, ...}, "DGS3MO"?: {...}},
                  "note": "..."}
"""

from __future__ import annotations

import json
import pathlib
import time
import urllib.request

OUT = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "benchmarks_snapshot.json"
OLD = OUT  # we read the existing snapshot (pre-overwrite) for the 2024 continuity check

FETCH_DATE = "2026-06-12"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO"

MIN_MONTHS = 100
MAX_ABS_RETURN = 0.25
OVERLAP_TOL_2024 = 0.005


def _fetch_sp500tr() -> dict[str, float]:
    """Live ^SP500TR monthly returns, keyed YYYY-MM. Retries 3x with backoff on
    network/429 failures (yfinance raises on empty frames too)."""
    import yfinance as yf

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            df = yf.download(
                "^SP500TR", period="10y", interval="1mo", auto_adjust=True, progress=False
            )
            if df is None or df.empty:
                raise RuntimeError("yfinance returned an empty frame")
            close = df["Close"]
            # auto_adjust frames carry a single ticker column; squeeze to a Series.
            if hasattr(close, "columns"):
                close = close.iloc[:, 0]
            rets = close.pct_change().dropna()
            return {d.strftime("%Y-%m"): round(float(v), 6) for d, v in rets.items()}
        except Exception as e:  # noqa: BLE001 - retry any transient fetch/parse failure
            last_err = e
            print(f"yfinance attempt {attempt + 1}/3 failed: {type(e).__name__}: {e}")  # noqa: T201
            if attempt < 2:
                time.sleep(2 ** attempt)
    raise SystemExit(
        f"BLOCKED: yfinance ^SP500TR fetch failed after 3 attempts: {last_err!r}. "
        "Refusing to write a fabricated snapshot."
    )


def _fetch_dgs3mo() -> dict[str, float] | None:
    """Best-effort keyless FRED CSV for DGS3MO. Returns monthly end-of-period decimal
    yields keyed YYYY-MM, or None if FRED is unreachable (rf=0 fallback handles it)."""
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(FRED_URL, timeout=30) as r:  # noqa: S310 - fixed https URL
                text = r.read().decode()
            break
        except Exception as e:  # noqa: BLE001 - FRED frequently times out; degrade gracefully
            last_err = e
            print(f"FRED DGS3MO attempt {attempt + 1}/3 failed: {type(e).__name__}: {e}")  # noqa: T201
            if attempt < 2:
                time.sleep(2 ** attempt)
    else:
        print(f"FRED DGS3MO unavailable ({last_err!r}); proceeding without it (rf=0).")  # noqa: T201
        return None

    # CSV header is "observation_date,DGS3MO" (or legacy "DATE,DGS3MO"); values are
    # annual percent yields, "." for missing. Keep the last observation per month.
    monthly: dict[str, float] = {}
    for line in text.strip().splitlines()[1:]:
        date_s, _, val_s = line.partition(",")
        val_s = val_s.strip()
        if not val_s or val_s == ".":
            continue
        try:
            y = float(val_s)
        except ValueError:
            continue
        month = date_s[:7]  # YYYY-MM
        monthly[month] = round((1.0 + y / 100.0) ** (1.0 / 12.0) - 1.0, 8)
    if not monthly:
        print("FRED DGS3MO CSV parsed empty; proceeding without it (rf=0).")  # noqa: T201
        return None
    return monthly


def _load_old_overlap() -> dict[str, float]:
    if not OLD.exists():
        return {}
    try:
        return json.loads(OLD.read_text())["series"]["SP500TR"]
    except (KeyError, json.JSONDecodeError):
        return {}


def main() -> None:
    series = _fetch_sp500tr()

    # ── cross-checks (abort loudly before writing) ────────────────────────────
    if len(series) < MIN_MONTHS:
        raise SystemExit(f"BLOCKED: only {len(series)} months fetched (need >= {MIN_MONTHS}).")
    worst = max(abs(v) for v in series.values())
    if worst > MAX_ABS_RETURN:
        worst_m = max(series, key=lambda m: abs(series[m]))
        raise SystemExit(
            f"BLOCKED: |max monthly return| = {worst:.4f} at {worst_m} exceeds "
            f"{MAX_ABS_RETURN} - data looks mis-scaled; refusing to write."
        )

    old = _load_old_overlap()
    overlap_2024 = sorted(m for m in series if m.startswith("2024") and m in old)
    print(f"\n2024 continuity overlap (live vs old, must match within {OVERLAP_TOL_2024}):")  # noqa: T201
    bad: list[str] = []
    for m in overlap_2024:
        diff = abs(series[m] - old[m])
        flag = "  <-- DRIFT" if diff > OVERLAP_TOL_2024 else ""
        print(f"  {m}: live={series[m]:+.4f} old={old[m]:+.4f} diff={diff:.4f}{flag}")  # noqa: T201
        if diff > OVERLAP_TOL_2024:
            bad.append(m)
    if bad:
        raise SystemExit(
            f"BLOCKED: 2024 overlap drifted beyond {OVERLAP_TOL_2024} at {bad}; "
            "2024 was real in the old snapshot, so live should match. Investigate."
        )

    overlap_2025 = sorted(m for m in series if m.startswith("2025") and m in old)
    print("\n2025 overlap (live vs old; EXPECTED to differ — synthetic -> real):")  # noqa: T201
    for m in overlap_2025:
        diff = abs(series[m] - old[m])
        print(f"  {m}: live={series[m]:+.4f} old={old[m]:+.4f} diff={diff:.4f}")  # noqa: T201

    out_series: dict[str, dict[str, float]] = {"SP500TR": series}
    dgs3mo = _fetch_dgs3mo()
    if dgs3mo:
        out_series["DGS3MO"] = dgs3mo

    note = (
        f"fetched live via yfinance ^SP500TR on {FETCH_DATE} (+ FRED DGS3MO keyless "
        "CSV if present); replaces the partially-synthetic frontend-derived snapshot; "
        "refreshed by the live benchmarks job"
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"series": out_series, "note": note}, indent=1, sort_keys=True) + "\n"
    )

    dgs_note = f" + DGS3MO {len(dgs3mo)} months" if dgs3mo else " (no DGS3MO; rf=0)"
    print(  # noqa: T201
        f"\nwrote {OUT}: SP500TR {min(series)}..{max(series)} "
        f"({len(series)} months, |max| {worst:.4f}){dgs_note}"
    )


if __name__ == "__main__":
    main()
