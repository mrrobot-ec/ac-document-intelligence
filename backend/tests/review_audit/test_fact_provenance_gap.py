"""ADVERSARIAL AUDIT — a numeric fund_fact can be 'verified' while its own quote
contradicts the stored value (provenance thesis broken for facts).

Returns cells carry a bare-number source_quote ("1.24%") so value_matches_quote can
re-derive the number and catch a value/quote mismatch. But numeric FACTS (fees, AUM,
notice days) usually quote a *sentence* ("Management fee of 1.75% per annum"), which
parse_percent_token cannot parse -> value_matches_quote returns None (abstain) ->
_fact_status(quote_verified=True, value_consistent=None) => 'verified'.

Result: a wrong fee (0.025) whose quote says 1.75% is stored status='verified'. The
arithmetic cross-check silently does not run for prose-quoted numeric facts.

This test reproduces it via the pure _verify_facts path (no DB).
"""
from __future__ import annotations

from app.features.pipeline.service import PipelineService
from app.schemas.extraction import FundIdentity, ProvNum, ProvStr, ReportedStats


def _identity_with_wrong_fee() -> FundIdentity:
    blank = ProvStr()
    return FundIdentity(
        fund_name=ProvStr(value="X Fund"),
        manager_firm=blank,
        share_class=blank,
        currency=blank,
        strategy=blank,
        inception=blank,
        as_of=blank,
        # value 0.025 == 2.5% but the (genuine, in-document) quote says 1.75%.
        management_fee_pct=ProvNum(
            value=0.025,
            source_quote="Management fee of 1.75% per annum",
            page=1,
            confidence="high",
        ),
        incentive_fee_pct=ProvNum(),
        hurdle=blank,
        high_water_mark=blank,
        redemption_frequency=blank,
        notice_days=ProvNum(),
        lockup_months=ProvNum(),
        gate_pct=ProvNum(),
        administrator=blank,
        auditor=blank,
        prime_brokers=blank,
        fund_aum=blank,
        firm_aum=blank,
    )


def _empty_stats() -> ReportedStats:
    return ReportedStats(
        annualized_return=ProvNum(),
        annualized_volatility=ProvNum(),
        sharpe_ratio=ProvNum(),
        max_drawdown=ProvNum(),
        positive_months_pct=ProvNum(),
        best_month=ProvNum(),
        worst_month=ProvNum(),
    )


def test_wrong_numeric_fact_must_not_be_verified_when_quote_contradicts_value() -> None:
    svc = PipelineService.__new__(PipelineService)  # _verify_facts is a pure method
    full_text = "The Management fee of 1.75% per annum is charged to investors."
    specs = svc._verify_facts(_identity_with_wrong_fee(), _empty_stats(), full_text)

    fee = next(s for s in specs if s.key == "management_fee_pct")
    # The quote grounds in the text, but 0.025 != 1.75%. A fail-closed system must NOT
    # call this 'verified'. RED today: it does.
    assert fee.status != "verified", (
        f"fee value {fee.value_numeric} marked {fee.status!r} despite quote "
        f"{fee.source_quote!r} (1.75%) — value/quote arithmetic check did not run"
    )
