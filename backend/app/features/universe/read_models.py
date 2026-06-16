"""Pydantic read models + the LLM mapping schema for the universe slice."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

CanonicalField = Literal[
    "fund_name", "strategy", "management_fee_pct", "incentive_fee_pct",
    "redemption_frequency", "notice_days", "gate_pct", "lockup_months",
    "aum_musd", "notes", "return_month", "ignore",
]


class ColumnMapping(BaseModel):
    source_header: str
    canonical: CanonicalField
    month: str | None = Field(default=None, description="YYYY-MM when canonical=return_month")
    confidence: Literal["high", "medium", "low"]


class HeaderMapping(BaseModel):
    """LLM output schema (FakeLLM keys on this class name)."""

    mappings: list[ColumnMapping]


class ValidationIssue(BaseModel):
    severity: Literal["blocker", "fix_applied", "warning"]
    rule: str
    detail: str
    fund: str | None = None
    column: str | None = None
    row: int | None = None


class ValidationReport(BaseModel):
    issues: list[ValidationIssue]
    fix_changelog: list[str]
    n_funds: int
    n_returns: int
    blockers: int
    warnings: int
    fixes: int


class DatasetSummary(BaseModel):
    id: uuid.UUID
    name: str
    source: str
    status: str
    n_funds: int
    created_at: str


class DatasetDetail(BaseModel):
    id: uuid.UUID
    name: str
    source: str
    status: str
    mapping: HeaderMapping | None
    mapping_auto_applied: bool | None
    validation: ValidationReport | None
    created_at: str


class DatasetList(BaseModel):
    items: list[DatasetSummary]


class UniverseFundRow(BaseModel):
    id: uuid.UUID
    name: str
    strategy: str | None
    n_months: int
    aum_musd: float | None
    fee_terms: dict[str, object]
    liquidity_terms: dict[str, object]


class DatasetFunds(BaseModel):
    dataset_id: uuid.UUID
    items: list[UniverseFundRow]


class ConfirmMappingBody(BaseModel):
    """POST body for mapping confirmation. unit_overrides: {"__returns__": "percent"} —
    the pooled return-block unit; per-column overrides are YAGNI until a real need."""

    mapping: HeaderMapping
    unit_overrides: dict[str, str] = Field(default_factory=dict)


class UniverseWatchStatus(BaseModel):
    """``GET /api/universe/watch`` — the watched CSV folder + shared-connection status.

    Mirrors ingestion's ``ConnectionStatus`` shape for the Option-B CSV folder. ``connected``
    reflects the shared ``GoogleConnection``; ``status`` is ``active`` | ``stale`` |
    ``disconnected``; ``folder_id``/``folder_name`` are null until a folder is picked.
    """

    connected: bool
    status: str
    folder_id: str | None = None
    folder_name: str | None = None


class UniverseSyncResult(BaseModel):
    """``POST /api/universe/sync`` — counts from one poll of the watched CSV folder."""

    created: int
    superseded: int
    skipped: int
