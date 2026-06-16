"""Pydantic response models for the review-queue read API.

The typed OpenAPI surface for the review ``GET`` endpoints: each route's
``@router.get(..., response_model=...)`` points here so the frontend's generated client gets
real types instead of ``Record<string, unknown>`` (mirrors ``funds/read_models.py``).

Field names/types mirror ``ReviewService`` exactly — ``_with_context`` for the queue rows and
``stats`` for the headline counters. A queue item's ``context`` shape varies by ``kind``
(field rows carry value/quote/page/document/fund; merge rows carry alias + candidates), so the
union of both branches lives on one ``ReviewContext`` model with every kind-specific key Optional.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ReviewContext(BaseModel):
    """Joined offending-row context — union of the field + merge branches.

    Field items (``_monthly_return_context`` / ``_fund_fact_context``) populate
    value/quote/page/document/fund; merge items (``_merge_context``) populate alias +
    ``candidates``. Every key is therefore Optional so both branches validate. An empty
    ``{}`` (target row vanished) validates as all-default too.
    """

    # field branch (monthly_returns + fund_facts)
    value: float | str | None = None
    quote: str | None = None
    page: int | None = None
    document_id: str | None = None
    document_name: str | None = None
    fund_name: str | None = None
    # monthly_returns-only
    year: int | None = None
    month: int | None = None
    is_estimate: bool | None = None
    # fund_facts-only
    key: str | None = None
    # merge branch (fund_aliases)
    alias: str | None = None
    candidates: list[Any] | None = None


class ReviewItemOut(BaseModel):
    """One queue row — mirrors ``ReviewService._with_context``."""

    id: str
    kind: str
    ref_table: str
    ref_id: str
    failing_check: str
    suggested_value: dict[str, Any] | None = None
    resolution: str | None = None
    corrected_value: dict[str, Any] | None = None
    resolved_at: str | None = None
    context: ReviewContext


class ReviewListResponse(BaseModel):
    """The review queue — mirrors the ``{"items": [...]}`` route payload."""

    items: list[ReviewItemOut]


class ReviewStats(BaseModel):
    """Queue counters + the auto-verified headline — mirrors ``ReviewService.stats``."""

    unresolved: int
    resolved: int
    auto_verified_pct: float


class ResolveResponse(BaseModel):
    """The resolve-mutation acknowledgement — mirrors ``{"status": "ok"}``."""

    status: str
