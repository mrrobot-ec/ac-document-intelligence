"""Generate golden metric fixtures from empyrical-reloaded (the oracle).

Usage:  uv run --group tools python tools/gen_metric_fixtures.py
Writes: fixtures/metrics_golden.json  (committed; tests assert app/domain/metrics.py
matches to 1e-9). Deterministic: seeded RNG, fixed series.
"""
from __future__ import annotations

import json
import pathlib

import empyrical as ep
import numpy as np
import pandas as pd

OUT = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "metrics_golden.json"
rng = np.random.default_rng(42)

CASES: dict[str, list[float]] = {
    "steady_up": list(rng.normal(0.008, 0.02, 36)),
    "volatile": list(rng.normal(0.004, 0.06, 48)),
    "crash_recover": [0.02] * 12 + [-0.15, -0.10, 0.05] + [0.03] * 21,
    "short_track": list(rng.normal(0.01, 0.03, 14)),
    "negative_drift": list(rng.normal(-0.002, 0.04, 36)),
}
BENCH = list(rng.normal(0.007, 0.045, 48))
RF = 0.003  # monthly, constant for fixture purposes


def main() -> None:
    out: dict[str, dict[str, object]] = {}
    for name, rets in CASES.items():
        s = pd.Series(rets)
        b = pd.Series(BENCH[: len(rets)])
        out[name] = {
            "returns": rets, "bench": list(b), "rf_monthly": RF,
            "annual_return": float(ep.annual_return(s, period="monthly")),
            "annual_vol": float(ep.annual_volatility(s, period="monthly")),
            "sharpe": float(ep.sharpe_ratio(s - RF, period="monthly")),
            "sortino": float(ep.sortino_ratio(s, required_return=0.0, period="monthly")),
            "max_drawdown": float(ep.max_drawdown(s)),
            "calmar": float(ep.calmar_ratio(s, period="monthly")),
            "beta": float(ep.beta(s, b)),
            "alpha_monthly_from_ep_annual": float(ep.alpha(s, b, period="monthly")),
        }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1))
    print(f"wrote {OUT} ({len(out)} cases)")  # noqa: T201


if __name__ == "__main__":
    main()
