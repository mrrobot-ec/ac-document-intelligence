"""Pydantic response models for the funds read API.

These are the typed OpenAPI surface (FastAPI infers ``response_model`` from each route's
return annotation), so the frontend's generated client gets real types — the convention set
by ``app.features.ask.AskResponse``. Endpoint-specific models are appended by later tasks.
"""
from __future__ import annotations

from pydantic import BaseModel


class Provenance(BaseModel):
    """Per-field source trail, shared by returns and facts (mirrors ProvenanceMixin)."""

    source_document_id: str
    source_page: int | None = None
    source_quote: str | None = None
    confidence: str | None = None
    logprob_confidence: float | None = None
    status: str = "verified"
    flag_reason: str | None = None


class ReturnCell(BaseModel):
    return_id: str
    year: int
    month: int
    value: float
    is_estimate: bool
    status: str
    provenance: Provenance
    vote_agreement: int | None = None


class ReturnsRow(BaseModel):
    fund_id: str
    share_class_id: str
    name: str
    share_class: str
    currency: str
    strategy: str | None
    cells: dict[str, ReturnCell]
    ytd: float | None


class ReturnsResponse(BaseModel):
    year: int | None
    years: list[int]
    rows: list[ReturnsRow]
    total: int
    limit: int
    offset: int


class FundListItem(BaseModel):
    id: str
    name: str
    manager: str | None
    strategy: str | None
    inception_date: str | None
    aum: str | None
    latest_year: int | None
    latest_ytd: float | None
    share_class_count: int
    months_count: int
    status: str


class FundListResponse(BaseModel):
    items: list[FundListItem]
    total: int
    limit: int
    offset: int
    strategies: list[str]


class ShareClassOut(BaseModel):
    id: str
    share_class: str
    currency: str
    months_count: int


class FundTerm(BaseModel):
    key: str
    value_text: str | None
    value_numeric: float | None
    as_of_date: str | None
    provenance: Provenance


class MonthCell(BaseModel):
    return_id: str
    share_class_id: str
    year: int
    month: int
    value: float
    is_estimate: bool
    status: str
    provenance: Provenance
    vote_agreement: int | None = None


class AliasOut(BaseModel):
    alias: str
    decided_by: str
    source_document_id: str | None


class SourceDocOut(BaseModel):
    id: str
    name: str
    doc_type: str | None
    status: str


class FundIdentity(BaseModel):
    id: str
    name: str
    manager: str | None
    strategy: str | None
    inception_date: str | None


class FundStats(BaseModel):
    latest_year: int | None
    ytd: float | None
    cumulative_return: float | None
    best_month: float | None
    worst_month: float | None
    months_count: int


class FundProfile(BaseModel):
    identity: FundIdentity
    share_classes: list[ShareClassOut]
    terms: list[FundTerm]
    returns_by_month: list[MonthCell]
    stats: FundStats
    aliases: list[AliasOut]
    source_documents: list[SourceDocOut]


class ReturnPoint(BaseModel):
    return_id: str
    year: int
    month: int
    value: float
    is_estimate: bool
    status: str


class FundReturnsSeries(BaseModel):
    fund_id: str
    share_class_id: str | None
    points: list[ReturnPoint]
    ytd_by_year: dict[str, float]
