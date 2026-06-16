"""Golden agreement with empyrical-reloaded to 1e-9 — README headline number."""
from __future__ import annotations

import json
import pathlib

import pytest

from app.domain import metrics

FIXTURES = json.loads(
    (pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "metrics_golden.json").read_text()
)
TOL = 1e-9


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_golden_agreement(name: str) -> None:
    c = FIXTURES[name]
    rets, bench, rf = c["returns"], c["bench"], c["rf_monthly"]
    months = [f"{2020 + i // 12}-{i % 12 + 1:02d}" for i in range(len(rets))]
    assert metrics.annualized_return(rets) == pytest.approx(c["annual_return"], abs=TOL)
    assert metrics.annualized_vol(rets) == pytest.approx(c["annual_vol"], abs=TOL)
    assert metrics.sharpe(rets, [rf] * len(rets)) == pytest.approx(c["sharpe"], abs=TOL)
    assert metrics.sortino(rets) == pytest.approx(c["sortino"], abs=TOL)
    assert metrics.max_drawdown(rets, months=months).depth == pytest.approx(
        c["max_drawdown"], abs=TOL
    )
    assert metrics.calmar(rets, months=months) == pytest.approx(c["calmar"], abs=TOL)
    assert metrics.beta_alpha(rets, bench).beta == pytest.approx(c["beta"], abs=TOL)
    # empyrical alpha is annualized: (1 + alpha_monthly)**12 - 1
    ours = (1.0 + metrics.beta_alpha(rets, bench).alpha_monthly) ** 12 - 1.0
    assert ours == pytest.approx(c["alpha_monthly_from_ep_annual"], abs=1e-6)
