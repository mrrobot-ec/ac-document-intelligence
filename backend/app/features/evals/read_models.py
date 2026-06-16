"""Pydantic response models for the eval read API (Evals tab).

The typed OpenAPI surface for ``GET /evals`` (recent runs) and ``GET /evals/{run_id}`` (a run's
per-field results, failures first, paginated): each route's ``@router.get(..., response_model=...)``
points here so the frontend's generated client gets real types instead of ``Record<string,
unknown>`` (mirrors ``funds/read_models.py``).

Field names/types mirror the route helpers exactly — ``_run_summary`` and ``_result_row``.
``scores`` / ``prompt_versions`` / ``expected`` / ``got`` / ``detail`` are free-form JSONB blobs,
so they stay ``dict[str, Any]``.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class EvalRunOut(BaseModel):
    """One eval run — mirrors ``_run_summary``."""

    id: str
    suite: str
    model: str
    prompt_versions: dict[str, Any] | None = None
    scores: dict[str, Any] | None = None
    started_at: str | None = None
    finished_at: str | None = None


class EvalRunListResponse(BaseModel):
    """Recent eval runs — mirrors ``fetch_runs`` (``{"runs": [...]}``)."""

    runs: list[EvalRunOut]


class EvalResultOut(BaseModel):
    """One per-field eval result — mirrors ``_result_row``."""

    field: str
    comparator: str
    passed: bool
    expected: dict[str, Any] | None = None
    got: dict[str, Any] | None = None
    detail: dict[str, Any] | None = None
    document_id: str | None = None


class EvalRunDetail(BaseModel):
    """A run + its paginated results — mirrors ``fetch_run_results``."""

    run: EvalRunOut
    total: int
    limit: int
    offset: int
    results: list[EvalResultOut]
