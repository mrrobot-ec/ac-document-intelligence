"""Pydantic models for the memo slice: the two LLM schemas, the internal fact ledger, the
SSE event payloads, and the audit-drawer read models.

The LLM schemas (``RankedShortlist``, ``MemoSection``) are what ``LLMClient.extract_structured``
parses; FakeLLM queues by these class names. The ledger models are the deterministic fact table
injected into every LLM call (the same table per section prevents numeric drift). The
read models back the audit drawer — every claim resolves to fact/field/benchmark evidence.
"""
from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


# ── LLM schema: ranked-shortlist rationale (call 1) ───────────────────────────
class ShortlistRisk(BaseModel):
    text: str
    fact_ids: list[str] = Field(default_factory=list)


class ShortlistEntry(BaseModel):
    fund_id: str
    rank: int
    rationale: str
    supporting_fact_ids: list[str] = Field(default_factory=list)
    risks: list[ShortlistRisk] = Field(default_factory=list)


class ExcludedNotable(BaseModel):
    fund_id: str
    reason: str


class RankedShortlist(BaseModel):
    shortlist: list[ShortlistEntry] = Field(default_factory=list)
    excluded_notable: list[ExcludedNotable] = Field(default_factory=list)


# ── LLM schema: one memo section (call per section) ───────────────────────────
class ClaimRefIn(BaseModel):
    """A ref the LLM attaches to a claim; the service resolves it to a value for verification."""

    ref_type: str  # fact | field | benchmark
    fact_id: str | None = None
    fund_id: str | None = None
    field_key: str | None = None
    benchmark_id: str | None = None


class ClaimIn(BaseModel):
    claim_text: str
    refs: list[ClaimRefIn] = Field(default_factory=list)


class BlockIn(BaseModel):
    text: str
    claims: list[ClaimIn] = Field(default_factory=list)


class MemoSection(BaseModel):
    title: str
    blocks: list[BlockIn] = Field(default_factory=list)


# ── internal ledger (the deterministic fact table injected into every LLM call) ───
class LedgerFact(BaseModel):
    id: str  # the metric_facts.id (stable, append-only) — what the LLM cites
    metric: str
    value: float
    window_start: str | None
    window_end: str | None
    n_months: int
    convention_note: str


class LedgerScreening(BaseModel):
    passed: bool
    rank: int | None
    score: float
    red_flags: list[str] = Field(default_factory=list)
    effective_liquidity: str  # the human explanation string


class LedgerFund(BaseModel):
    fund_id: str
    name: str
    strategy: str | None
    fee_terms: dict[str, object] = Field(default_factory=dict)
    liquidity_terms: dict[str, object] = Field(default_factory=dict)
    qualitative_notes: str | None
    screening: LedgerScreening
    facts: list[LedgerFact] = Field(default_factory=list)


def _empty_window() -> list[str | None]:
    return [None, None]


class LedgerBenchmark(BaseModel):
    id: str | None
    series: str | None
    source: str | None
    window: list[str | None] = Field(default_factory=_empty_window)


class Ledger(BaseModel):
    mandate_id: str
    dataset_id: str
    mandate_params: dict[str, object] = Field(default_factory=dict)
    benchmark: LedgerBenchmark
    rf_source: str
    funds: list[LedgerFund] = Field(default_factory=list)


# ── SSE events ────────────────────────────────────────────────────────────────
class ClaimStatus(BaseModel):
    claim_text: str
    status: str  # verified | mismatch | unverified | sourced | opinion


class BlockStatuses(BaseModel):
    text: str
    claims: list[ClaimStatus] = Field(default_factory=list)


class MemoStats(BaseModel):
    """Counts by claim status — the audit headline ("audit the memo in 60 seconds")."""

    verified: int = 0
    mismatch: int = 0
    unverified: int = 0
    sourced: int = 0
    opinion: int = 0
    total: int = 0


# ── audit-drawer read models ──────────────────────────────────────────────────
class FactEvidence(BaseModel):
    metric: str
    value: float
    window: list[str | None]
    n_months: int
    note: str
    fund_name: str | None


class FieldEvidence(BaseModel):
    fund_name: str | None
    field_key: str | None
    value: str | None
    source_row: int | None


class BenchmarkEvidence(BaseModel):
    series: str | None
    source: str | None
    fetched_at: str | None


class ClaimRefOut(BaseModel):
    ref_type: str  # fact | field | benchmark
    fact: FactEvidence | None = None
    field: FieldEvidence | None = None
    benchmark: BenchmarkEvidence | None = None


class ClaimDetail(BaseModel):
    claim_text: str
    status: str
    verifier_detail: dict[str, object] | None
    refs: list[ClaimRefOut] = Field(default_factory=list)


class BlockDetail(BaseModel):
    text: str
    claims: list[ClaimDetail] = Field(default_factory=list)


class SectionDetail(BaseModel):
    name: str
    title: str
    blocks: list[BlockDetail] = Field(default_factory=list)


class MemoDetail(BaseModel):
    memo_id: uuid.UUID
    mandate_id: uuid.UUID
    model: str
    trace_id: uuid.UUID | None
    created_at: str
    sections: list[SectionDetail] = Field(default_factory=list)
    stats: MemoStats


class MemoListItem(BaseModel):
    memo_id: uuid.UUID
    mandate_id: uuid.UUID
    dataset_id: uuid.UUID
    model: str
    created_at: str
    stats: MemoStats


class MemoList(BaseModel):
    items: list[MemoListItem] = Field(default_factory=list)
