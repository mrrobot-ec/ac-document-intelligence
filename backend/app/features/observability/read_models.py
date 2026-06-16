"""Pydantic response models for the observability dashboard read API.

The typed OpenAPI surface for the three dashboard ``GET`` endpoints (``/pipeline``, ``/llm``,
``/evals``): each route's ``@router.get(..., response_model=...)`` points here so the frontend's
generated client gets real types instead of ``Record<string, unknown>`` (mirrors
``funds/read_models.py``).

Field names/types mirror ``ObservabilityService`` exactly. ``documents`` is a per-status count
map (``{status: n}``). ``scores`` on an eval run is a free-form metrics blob (JSONB), so it stays
``dict[str, Any]``. The SSE ``/events/stream`` route is intentionally NOT modelled here.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class CostPerDocItem(BaseModel):
    """Per-document pipeline cost + duration — mirrors a ``cost_per_doc`` row."""

    document_id: str
    name: str
    cost_usd: float
    duration_ms: int


class StageP95Item(BaseModel):
    """Per-stage p95 latency — mirrors a ``stage_p95_ms`` row."""

    stage: str
    p95: float


class PipelineStats(BaseModel):
    """Pipeline tab — mirrors ``ObservabilityService.pipeline``."""

    documents: dict[str, int]
    auto_verified_pct: float
    cost_per_doc: list[CostPerDocItem]
    stage_p95_ms: list[StageP95Item]


class CostPerDayItem(BaseModel):
    """Per-day, per-model LLM spend — mirrors a ``cost_per_day`` row."""

    day: str
    model: str
    cost_usd: float
    input_tokens: int
    output_tokens: int


class Totals(BaseModel):
    """Aggregate LLM usage — mirrors the ``totals`` block."""

    cost_usd: float
    input_tokens: int
    output_tokens: int
    calls: int


class LlmStats(BaseModel):
    """LLM tab — mirrors ``ObservabilityService.llm``."""

    cost_per_day: list[CostPerDayItem]
    totals: Totals


class EvalRunResults(BaseModel):
    """Pass/fail tallies for an eval run — mirrors the per-run ``results`` block."""

    total: int
    passed: int
    failed: int


class EvalRunSummary(BaseModel):
    """One eval run with its result tallies — mirrors an ``eval_runs`` row."""

    id: str
    suite: str
    model: str
    scores: dict[str, Any] | None = None
    started_at: str | None = None
    results: EvalRunResults


class EvalsOverview(BaseModel):
    """Evals tab — mirrors ``ObservabilityService.evals``."""

    eval_runs: list[EvalRunSummary]
