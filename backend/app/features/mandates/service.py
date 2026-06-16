"""MandatesService — create an immutable mandate, screen + score the dataset's funds against it
synchronously, persist ``screenings``, and read the ranked results back.

Screening/scoring is deterministic (``app.domain.scoring``): hard filters → pass/fail with
reasons; for passers, peer z-scores on the COMMON metric set → composite score → red-flag
deductions → rank by score desc. The LLM never enters here (that's B4) — code ranks, the memo
later only explains. Requires the dataset to be ``ready`` (a current metrics run exists)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Dataset, Mandate, MetricFact, Screening, UniverseFund
from app.core.errors import AppError, NotFoundError
from app.domain import scoring as S
from app.features.mandates.read_models import (
    CreateMandateBody,
    EffectiveLiquidityOut,
    FailedFilterOut,
    KeyMetrics,
    MandateDetail,
    MandateList,
    MandateListItem,
    MandateParamsIn,
    MandateSummary,
    RedFlagOut,
    ScreeningResult,
)

# metric_facts.metric → composite z-score key.
_Z_METRICS = {
    "annualized_return": "cagr", "sharpe": "sharpe", "max_drawdown": "maxdd",
    "annualized_vol": "vol", "pct_positive_months": "pct_positive",
}


class _MandateConflict(AppError):
    status_code = 409
    code = "invalid_state"


@dataclass
class _FundFacts:
    fund: UniverseFund
    metrics: dict[str, float]  # metric name -> value
    n_months: int


class MandatesService:
    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    # ── create + screen ───────────────────────────────────────────────────────
    async def create(self, body: CreateMandateBody) -> MandateSummary:
        params = body.params
        async with self._sf() as s:
            ds = await self._get_dataset(s, body.dataset_id)
            if ds.status != "ready" or ds.current_metrics_run_id is None:
                raise _MandateConflict(f"dataset is {ds.status}; screening needs a ready dataset")
            fund_facts = await self._load_fund_facts(s, body.dataset_id, ds.current_metrics_run_id)

            mandate = Mandate(dataset_id=body.dataset_id, params=params.model_dump())
            s.add(mandate)
            await s.flush()

            results = _screen_and_score(params, fund_facts)
            for r in results:
                s.add(Screening(
                    mandate_id=mandate.id, universe_fund_id=r.fund_id, passed=r.passed,
                    reasons=_reasons_json(r),
                ))
            await s.commit()
            return MandateSummary(
                mandate_id=mandate.id, dataset_id=body.dataset_id,
                n_funds=len(results), n_passed=sum(1 for r in results if r.passed),
            )

    # ── reads ─────────────────────────────────────────────────────────────────
    async def get(self, mandate_id: uuid.UUID) -> MandateDetail:
        async with self._sf() as s:
            mandate = await s.get(Mandate, mandate_id)
            if mandate is None:
                raise NotFoundError("mandate not found", mandate_id=str(mandate_id))
            screenings = (await s.execute(
                select(Screening, UniverseFund)
                .join(UniverseFund, UniverseFund.id == Screening.universe_fund_id)
                .where(Screening.mandate_id == mandate_id)
            )).all()
        results = [_result_from_reasons(sc, fund) for sc, fund in screenings]
        results.sort(key=lambda r: (r.rank if r.rank is not None else 10**9, r.name))
        return MandateDetail(
            mandate=MandateParamsIn.model_validate(mandate.params),
            mandate_id=mandate.id, dataset_id=mandate.dataset_id, results=results,
        )

    async def list_for_dataset(self, dataset_id: uuid.UUID) -> MandateList:
        async with self._sf() as s:
            mandates = (await s.execute(
                select(Mandate).where(Mandate.dataset_id == dataset_id)
                .order_by(Mandate.created_at.desc())
            )).scalars().all()
            counts: dict[uuid.UUID, int] = {
                mid: n for mid, n in (await s.execute(
                    select(Screening.mandate_id, func.count(Screening.id))
                    .where(Screening.passed.is_(True)).group_by(Screening.mandate_id))).all()
            }
        return MandateList(items=[
            MandateListItem(mandate_id=m.id, dataset_id=m.dataset_id,
                            created_at=m.created_at.isoformat(), n_passed=counts.get(m.id, 0))
            for m in mandates
        ])

    # ── internals ─────────────────────────────────────────────────────────────
    async def _get_dataset(self, s: AsyncSession, dataset_id: uuid.UUID) -> Dataset:
        ds = await s.get(Dataset, dataset_id)
        if ds is None:
            raise NotFoundError("dataset not found", dataset_id=str(dataset_id))
        return ds

    async def _load_fund_facts(
        self, s: AsyncSession, dataset_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[_FundFacts]:
        funds = (await s.execute(
            select(UniverseFund).where(UniverseFund.dataset_id == dataset_id)
            .order_by(UniverseFund.source_row)
        )).scalars().all()
        facts = (await s.execute(
            select(MetricFact).where(MetricFact.run_id == run_id)
        )).scalars().all()
        by_fund: dict[uuid.UUID, dict[str, float]] = {}
        for fact in facts:
            by_fund.setdefault(fact.universe_fund_id, {})[fact.metric] = float(fact.value)
        out: list[_FundFacts] = []
        for f in funds:
            m = by_fund.get(f.id, {})
            out.append(_FundFacts(fund=f, metrics=m, n_months=int(m.get("n_months", 0))))
        return out


# ── pure screening/scoring (unit-tested through the service) ──────────────────
def _liquidity_for(fund: UniverseFund) -> S.EffectiveLiquidity:
    lt = fund.liquidity_terms or {}
    return S.effective_days_to_cash(
        _as_str(lt.get("redemption_frequency")), _as_float(lt.get("notice_days")),
        _as_float(lt.get("gate_pct")), _as_float(lt.get("lockup_months")),
    )


def _screen_and_score(params: MandateParamsIn, fund_facts: list[_FundFacts]) -> list[ScreeningResult]:
    mandate = _to_mandate(params)
    liquidity = {ff.fund.id: _liquidity_for(ff.fund) for ff in fund_facts}
    # hard filters
    fails: dict[uuid.UUID, list[S.FailedFilter]] = {}
    passers: list[_FundFacts] = []
    for ff in fund_facts:
        row = S.FundRow(
            fund_id=str(ff.fund.id), name=ff.fund.name, strategy=ff.fund.strategy,
            n_months=ff.n_months, vol=ff.metrics.get("annualized_vol"),
            max_drawdown=ff.metrics.get("max_drawdown"), liquidity=liquidity[ff.fund.id],
        )
        f = S.hard_filters(mandate, row)
        fails[ff.fund.id] = f
        if not f:
            passers.append(ff)

    # peer z-scores across PASSERS only (the eligible peer group); keyed by fund-id string.
    zmaps = {
        zkey: S.peer_zscores({str(ff.fund.id): ff.metrics.get(metric) for ff in passers})
        for metric, zkey in _Z_METRICS.items()
    }
    peer_median_aum = _median([_aum(ff.fund) for ff in passers])

    scored: list[tuple[_FundFacts, float, dict[str, float], list[S.RedFlag]]] = []
    for ff in passers:
        z = {zkey: zmaps[zkey][str(ff.fund.id)] for zkey in _Z_METRICS.values()}
        cs = S.composite_score(z)
        flags = S.red_flags(S.RedFlagInputs(
            lag1_autocorr=ff.metrics.get("lag1_autocorr"),
            smoothing_adj_sharpe=ff.metrics.get("smoothing_adj_sharpe"),
            sharpe=ff.metrics.get("sharpe"), n_months=ff.n_months,
            aum_musd=_aum(ff.fund), peer_median_aum=peer_median_aum,
        ))
        final = S.apply_red_flags(cs.score, flags)
        scored.append((ff, final, cs.contributions, flags))

    ranks = _rank([(ff.fund.id, score) for ff, score, _c, _f in scored])
    by_id = {ff.fund.id: (score, contrib, flags) for ff, score, contrib, flags in scored}

    results: list[ScreeningResult] = []
    for ff in fund_facts:
        passed = not fails[ff.fund.id]
        score, contrib, flags = by_id.get(ff.fund.id, (0.0, {}, []))
        results.append(ScreeningResult(
            fund_id=ff.fund.id, name=ff.fund.name, strategy=ff.fund.strategy, passed=passed,
            rank=ranks.get(ff.fund.id), score=score,
            effective_liquidity=_liq_out(liquidity[ff.fund.id]),
            failed_filters=[_fail_out(x) for x in fails[ff.fund.id]],
            red_flags=[_flag_out(x) for x in flags], score_contributions=contrib,
            key_metrics=KeyMetrics(
                cagr=ff.metrics.get("annualized_return"), vol=ff.metrics.get("annualized_vol"),
                sharpe=ff.metrics.get("sharpe"), maxdd=ff.metrics.get("max_drawdown")),
        ))
    return results


def _to_mandate(p: MandateParamsIn) -> S.MandateParams:
    return S.MandateParams(
        max_liquidity_bucket=p.max_liquidity_bucket, target_vol_min=p.target_vol_min,
        target_vol_max=p.target_vol_max, max_drawdown=p.max_drawdown,
        strategies_include=list(p.strategies_include),
        strategies_exclude=list(p.strategies_exclude), min_track_months=p.min_track_months,
    )


def _rank(scores: list[tuple[uuid.UUID, float]]) -> dict[uuid.UUID, int]:
    """Rank passers by score desc; deterministic tie-break on fund id string."""
    ordered = sorted(scores, key=lambda kv: (-kv[1], str(kv[0])))
    return {fid: i + 1 for i, (fid, _score) in enumerate(ordered)}


def _reasons_json(r: ScreeningResult) -> dict[str, object]:
    return {
        "failed_filters": [f.model_dump() for f in r.failed_filters],
        "effective_liquidity": r.effective_liquidity.model_dump(),
        "score": r.score, "score_contributions": r.score_contributions,
        "red_flags": [f.model_dump() for f in r.red_flags], "rank": r.rank,
        "key_metrics": r.key_metrics.model_dump(),
    }


def _result_from_reasons(sc: Screening, fund: UniverseFund) -> ScreeningResult:
    reasons = sc.reasons or {}
    return ScreeningResult(
        fund_id=fund.id, name=fund.name, strategy=fund.strategy, passed=sc.passed,
        rank=reasons.get("rank"), score=float(reasons.get("score", 0.0)),
        effective_liquidity=EffectiveLiquidityOut.model_validate(reasons["effective_liquidity"]),
        failed_filters=[FailedFilterOut.model_validate(f) for f in reasons.get("failed_filters", [])],
        red_flags=[RedFlagOut.model_validate(f) for f in reasons.get("red_flags", [])],
        score_contributions=dict(reasons.get("score_contributions", {})),
        key_metrics=KeyMetrics.model_validate(reasons.get("key_metrics", {
            "cagr": None, "vol": None, "sharpe": None, "maxdd": None})),
    )


def _liq_out(el: S.EffectiveLiquidity) -> EffectiveLiquidityOut:
    return EffectiveLiquidityOut(days=el.days, bucket=el.bucket,
                                 gated_quarters=el.gated_quarters, explanation=el.explanation)


def _fail_out(f: S.FailedFilter) -> FailedFilterOut:
    return FailedFilterOut(rule=f.rule, detail=f.detail, fact_ref=f.fact_ref)


def _flag_out(f: S.RedFlag) -> RedFlagOut:
    return RedFlagOut(kind=f.kind, detail=f.detail, deduction=f.deduction)


def _aum(fund: UniverseFund) -> float | None:
    return _as_float((fund.fee_terms or {}).get("aum_musd"))


def _median(values: list[float | None]) -> float | None:
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return None
    n = len(xs)
    mid = n // 2
    return xs[mid] if n % 2 else (xs[mid - 1] + xs[mid]) / 2.0


def _as_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) else None
