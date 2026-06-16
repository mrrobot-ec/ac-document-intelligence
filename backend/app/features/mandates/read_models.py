"""Pydantic models for the mandate (screening + scoring) slice."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

# The valid CFA time-to-cash buckets (mirrors app.domain.scoring._BUCKET_ORDER). Constrained as a
# Literal so a bad value (e.g. "monthly") is a 422 at the boundary, not an uncaught ValueError /
# HTTP 500 from `_BUCKET_ORDER.index()` deep in screening.
LiquidityBucket = Literal["liquid_week", "liquid_quarter", "semi_liquid", "illiquid"]


class MandateParamsIn(BaseModel):
    """Mandate constraints (the constraint form). Optional bands are None when unconstrained."""

    max_liquidity_bucket: LiquidityBucket = "illiquid"
    target_vol_min: float | None = None
    target_vol_max: float | None = None
    max_drawdown: float | None = None  # NEGATIVE tolerance, e.g. -0.25
    strategies_include: list[str] = Field(default_factory=list)
    strategies_exclude: list[str] = Field(default_factory=list)
    min_track_months: int = 0


class CreateMandateBody(BaseModel):
    dataset_id: uuid.UUID
    params: MandateParamsIn


class EffectiveLiquidityOut(BaseModel):
    days: int
    bucket: str
    gated_quarters: int
    explanation: str


class FailedFilterOut(BaseModel):
    rule: str
    detail: str
    fact_ref: str


class RedFlagOut(BaseModel):
    kind: str
    detail: str
    deduction: int


class KeyMetrics(BaseModel):
    cagr: float | None
    vol: float | None
    sharpe: float | None
    maxdd: float | None


class ScreeningResult(BaseModel):
    fund_id: uuid.UUID
    name: str
    strategy: str | None
    passed: bool
    rank: int | None  # only for passers, by score desc
    score: float
    effective_liquidity: EffectiveLiquidityOut
    failed_filters: list[FailedFilterOut]
    red_flags: list[RedFlagOut]
    key_metrics: KeyMetrics
    score_contributions: dict[str, float]


class MandateSummary(BaseModel):
    mandate_id: uuid.UUID
    dataset_id: uuid.UUID
    n_funds: int
    n_passed: int


class MandateDetail(BaseModel):
    mandate: MandateParamsIn
    mandate_id: uuid.UUID
    dataset_id: uuid.UUID
    results: list[ScreeningResult]  # ordered rank-then-name


class MandateListItem(BaseModel):
    mandate_id: uuid.UUID
    dataset_id: uuid.UUID
    created_at: str
    n_passed: int


class MandateList(BaseModel):
    items: list[MandateListItem]
