"""SQLAlchemy 2.0 ORM — mirrors docs/architecture/option-a-erd.md.

Conventions: uuid4 PKs generated in Python (test-friendly), timestamptz everywhere,
Numeric(14,8) for return decimals, JSONB for attrs/details, statuses as short text
(checked in app code, not DB enums — keeps migrations trivial).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBED_DIM = 1536


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, uuid.UUID: UUID(as_uuid=True)}


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ── Ingestion ────────────────────────────────────────────────────────────────
class GoogleConnection(Base, TimestampMixin):
    __tablename__ = "google_connections"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    refresh_token_enc: Mapped[bytes] = mapped_column(LargeBinary)
    granted_scopes: Mapped[str] = mapped_column(Text, default="")
    watch_folder_id: Mapped[str | None] = mapped_column(Text)
    watch_folder_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="active")  # active | stale


class Document(Base, TimestampMixin):
    __tablename__ = "documents"
    __table_args__ = (
        # Partial-unique on the LIVE revision of a Drive file only. The predicate must exclude
        # retired rows (superseded OR removed) the same way ``uq_live_return`` excludes
        # ``superseded_by IS NOT NULL`` — otherwise a Drive file whose content reverts md5
        # A→B→A collides with its own superseded A row and aborts the whole ``sync_once``.
        Index("uq_documents_drive_md5", "drive_file_id", "md5", unique=True,
              postgresql_where=text(
                  "drive_file_id IS NOT NULL AND superseded_by IS NULL AND status <> 'removed'")),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("google_connections.id"))
    drive_file_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(Text)
    md5: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(Text)  # drive | upload
    blob_ref: Mapped[str | None] = mapped_column(Text)
    # factsheet|statement|estimate_email|returns_csv|unknown
    doc_type: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="discovered")
    # discovered|downloaded|classified|extracting|verifying|resolving|ready|needs_review
    # |needs_ocr|removed|error
    error: Mapped[str | None] = mapped_column(Text)
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# Telemetry tables (pipeline_events, spans, llm_calls) carry a composite PK
# (id, time_column) so TimescaleDB can partition them into real hypertables — Timescale
# requires the partitioning column in every unique/primary key. `id` stays globally unique
# via its identity sequence; the time column is added to satisfy the constraint. Because of
# this, cross-telemetry references (parent_id, span_id, extraction_call_id) are plain indexed
# BigIntegers, not DB foreign keys — the standard pattern for hypertable telemetry, with
# referential integrity maintained in app code.
def _now() -> datetime:
    return datetime.now(UTC)


class PipelineEvent(Base):
    __tablename__ = "pipeline_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, default=_now, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    stage: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)  # started | finished | failed
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class DocChunk(Base):
    __tablename__ = "doc_chunks"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    page: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[Any | None] = mapped_column(Vector(EMBED_DIM), nullable=True)


# ── Entities & facts ─────────────────────────────────────────────────────────
class Fund(Base, TimestampMixin):
    __tablename__ = "funds"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    canonical_name: Mapped[str] = mapped_column(Text)
    manager: Mapped[str | None] = mapped_column(Text)
    strategy: Mapped[str | None] = mapped_column(Text)
    inception_date: Mapped[datetime | None] = mapped_column(Date)


class FundShareClass(Base):
    __tablename__ = "fund_share_classes"
    __table_args__ = (UniqueConstraint("fund_id", "share_class", "currency", name="uq_share_class"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    fund_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("funds.id"), index=True)
    share_class: Mapped[str] = mapped_column(Text, default="")   # "A", "I", "" = unknown
    currency: Mapped[str] = mapped_column(Text, default="USD")


class FundAlias(Base, TimestampMixin):
    __tablename__ = "fund_aliases"
    __table_args__ = (Index("uq_fund_alias_lower", func.lower(text("alias")), unique=True),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    fund_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("funds.id"), index=True)
    alias: Mapped[str] = mapped_column(Text)
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    decided_by: Mapped[str] = mapped_column(Text)  # exact | fuzzy | llm | user


class ProvenanceMixin:
    source_page: Mapped[int | None] = mapped_column(Integer)
    source_quote: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[str | None] = mapped_column(Text)          # high | medium | low
    logprob_confidence: Mapped[float | None] = mapped_column(Numeric(6, 5))
    status: Mapped[str] = mapped_column(Text, default="verified")  # verified | flagged | mismatch
    flag_reason: Mapped[str | None] = mapped_column(Text)


class MonthlyReturn(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "monthly_returns"
    __table_args__ = (
        Index("uq_live_return", "share_class_id", "year", "month", unique=True,
              postgresql_where=text("superseded_by IS NULL")),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    share_class_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fund_share_classes.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    return_decimal: Mapped[float] = mapped_column(Numeric(14, 8))
    is_estimate: Mapped[bool] = mapped_column(Boolean, default=False)
    vote_agreement: Mapped[int | None] = mapped_column(Integer)
    source_document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    extraction_call_id: Mapped[int | None] = mapped_column(BigInteger)  # llm_calls is a hypertable
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("monthly_returns.id"))


class FundFact(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "fund_facts"
    __table_args__ = (UniqueConstraint("fund_id", "key", "as_of_date", name="uq_fund_fact"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    fund_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("funds.id"), index=True)
    key: Mapped[str] = mapped_column(Text)
    value_text: Mapped[str | None] = mapped_column(Text)
    value_numeric: Mapped[float | None] = mapped_column(Numeric(20, 8))
    as_of_date: Mapped[datetime | None] = mapped_column(Date)
    source_document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    extraction_call_id: Mapped[int | None] = mapped_column(BigInteger)  # llm_calls is a hypertable


class ReviewItem(Base, TimestampMixin):
    __tablename__ = "review_items"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(Text)        # field | merge
    ref_table: Mapped[str] = mapped_column(Text)   # monthly_returns | fund_facts | fund_aliases | memories
    ref_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    failing_check: Mapped[str] = mapped_column(Text)
    suggested_value: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    resolution: Mapped[str | None] = mapped_column(Text)  # accepted | corrected | rejected
    corrected_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ── Ask ──────────────────────────────────────────────────────────────────────
class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    title: Mapped[str | None] = mapped_column(Text)


class Message(Base, TimestampMixin):
    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(Text)  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    trace_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("traces.id"))


class MessageClaim(Base):
    __tablename__ = "message_claims"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id"), index=True)
    claim_text: Mapped[str] = mapped_column(Text)
    ref_kind: Mapped[str] = mapped_column(Text)  # return | fact | chunk | none
    monthly_return_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("monthly_returns.id"))
    fund_fact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fund_facts.id"))
    doc_chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("doc_chunks.id"))
    status: Mapped[str] = mapped_column(Text, default="grounded")  # grounded | unverified


# ── Memory ───────────────────────────────────────────────────────────────────
class Memory(Base, TimestampMixin):
    """Provenance-stamped semantic memory. Append+supersede (never overwritten); bi-temporal
    (created_at = transaction time, valid_to = supersession). Mirrors the monthly_returns
    superseded_by convention. created_at comes from TimestampMixin.

    Dedup note: the ``uq_memory_live`` partial-unique index only enforces one-live-row when
    ALL of (scope_type, scope_id, subject, predicate) are non-NULL — Postgres treats NULLs as
    distinct in unique indexes, and scope_id is NULL for global scope while subject/predicate
    are themselves nullable. So the index is only a race backstop for fully-keyed rows. The
    real dedup mechanism is app-level in the service layer, keyed off
    app.domain.memory_math.dedup_key (which normalizes subject/predicate)."""

    __tablename__ = "memories"
    __table_args__ = (
        # Partial-unique backstop, NOT the primary dedup. Postgres treats NULLs as distinct,
        # so this enforces at most one live row only when (scope_type, scope_id, subject,
        # predicate) are all non-NULL (scope_id is NULL for global scope; subject/predicate
        # are nullable). App-level dedup in the service layer (via memory_math.dedup_key) is
        # the real mechanism; this index just catches concurrent inserts of fully-keyed rows.
        Index(
            "uq_memory_live",
            "scope_type",
            "scope_id",
            "subject",
            "predicate",
            unique=True,
            postgresql_where=text("valid_to IS NULL"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    scope_type: Mapped[str] = mapped_column(Text, default="user")          # user | conversation | global
    scope_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    mem_type: Mapped[str] = mapped_column(Text, default="semantic")        # semantic (phase 1)
    fact_text: Mapped[str] = mapped_column(Text)
    # Dedup key parts; service stores the NORMALIZED form (lowercased/stripped, per
    # app.domain.memory_math.dedup_key) so app-level dedup matches case-insensitively.
    subject: Mapped[str | None] = mapped_column(Text)
    predicate: Mapped[str | None] = mapped_column(Text)
    embedding: Mapped[Any | None] = mapped_column(Vector(EMBED_DIM), nullable=True)
    importance: Mapped[int] = mapped_column(Integer, default=5)            # 1..10
    strength: Mapped[int] = mapped_column(Integer, default=1)              # MemoryBank S; ++ on recall
    access_count: Mapped[int] = mapped_column(Integer, default=0)
    last_accessed: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    source_claim_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("message_claims.id"))
    derived_from: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # NULL = live
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("memories.id"))
    # refinement | contradiction | manual_correction | decayed
    supersede_reason: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(Text, default="active")    # active|flagged|corrected


# ── Memo Builder (Option B) ──────────────────────────────────────────────────
class UniverseWatch(Base, TimestampMixin):
    """B's watched Drive folder on the shared Google connection (one per connection)."""

    __tablename__ = "universe_watch"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("google_connections.id"), unique=True, index=True
    )
    folder_id: Mapped[str] = mapped_column(Text)
    folder_name: Mapped[str] = mapped_column(Text)


class Dataset(Base, TimestampMixin):
    """An uploaded/synced fund-universe CSV — immutable snapshot, append-only lineage."""

    __tablename__ = "datasets"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)  # drive | upload
    status: Mapped[str] = mapped_column(Text, default="received")
    # received | needs_review | processing | validated | blocked | ready | archived
    drive_file_id: Mapped[str | None] = mapped_column(Text)
    drive_md5: Mapped[str | None] = mapped_column(Text)
    drive_modified_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supersedes: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("datasets.id"))
    current_metrics_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    blob_ref: Mapped[str] = mapped_column(Text)
    mapping_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    validation_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class UniverseFund(Base, TimestampMixin):
    __tablename__ = "universe_funds"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    strategy: Mapped[str | None] = mapped_column(Text)
    liquidity_terms: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    fee_terms: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    qualitative_notes: Mapped[str | None] = mapped_column(Text)
    source_row: Mapped[int] = mapped_column(Integer)


class UniverseReturn(Base):
    """One monthly return cell, provenance = CSV row/col + the raw string as uploaded."""

    __tablename__ = "universe_returns"
    __table_args__ = (UniqueConstraint("universe_fund_id", "month", name="uq_universe_return"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    universe_fund_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universe_funds.id"), index=True)
    month: Mapped[datetime] = mapped_column(Date)  # first-of-month date
    return_decimal: Mapped[float] = mapped_column(Numeric(14, 8))
    raw_value: Mapped[str] = mapped_column(Text)
    source_row: Mapped[int] = mapped_column(Integer)
    source_col: Mapped[str] = mapped_column(Text)
    issues: Mapped[list[str] | None] = mapped_column(JSONB)


class Benchmark(Base, TimestampMixin):
    __tablename__ = "benchmarks"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    series: Mapped[str] = mapped_column(Text)  # SP500TR | AGG | DGS3MO | SP500
    source: Mapped[str] = mapped_column(Text)  # fred | yahoo | snapshot
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BenchmarkReturn(Base):
    __tablename__ = "benchmark_returns"
    __table_args__ = (UniqueConstraint("benchmark_id", "month", name="uq_benchmark_return"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    benchmark_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("benchmarks.id"), index=True)
    month: Mapped[datetime] = mapped_column(Date)
    return_decimal: Mapped[float] = mapped_column(Numeric(14, 8))


class MetricFact(Base, TimestampMixin):
    """Append-only computed fact; never deleted (memo claims reference rows by id)."""

    __tablename__ = "metric_facts"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    universe_fund_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universe_funds.id"), index=True)
    metric: Mapped[str] = mapped_column(Text)
    window_start: Mapped[datetime] = mapped_column(Date)
    window_end: Mapped[datetime] = mapped_column(Date)
    n_months: Mapped[int] = mapped_column(Integer)
    value: Mapped[float] = mapped_column(Numeric(20, 8))
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    convention_note: Mapped[str] = mapped_column(Text, default="")
    benchmark_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("benchmarks.id"))


class Mandate(Base, TimestampMixin):
    """Immutable: editing creates a new row."""

    __tablename__ = "mandates"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id"), index=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Screening(Base, TimestampMixin):
    __tablename__ = "screenings"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    mandate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mandates.id"), index=True)
    universe_fund_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("universe_funds.id"), index=True)
    passed: Mapped[bool] = mapped_column(Boolean)
    reasons: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Memo(Base, TimestampMixin):
    __tablename__ = "memos"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    mandate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mandates.id"), index=True)
    model: Mapped[str] = mapped_column(Text)
    # ON DELETE SET NULL: the trace is optional observability metadata — wiping the
    # shared telemetry tables (e.g. Option A's seed reset) must not be blocked by, or
    # destroy, a memo. The memo keeps its content/claims; only the trace pointer clears.
    trace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("traces.id", ondelete="SET NULL")
    )
    sections: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class MemoClaim(Base):
    __tablename__ = "memo_claims"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    memo_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memos.id"), index=True)
    section: Mapped[str] = mapped_column(Text)
    block_idx: Mapped[int] = mapped_column(Integer, default=0)
    claim_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)  # verified | mismatch | unverified | sourced | opinion
    verifier_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class MemoClaimRef(Base):
    __tablename__ = "memo_claim_refs"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memo_claims.id"), index=True)
    ref_type: Mapped[str] = mapped_column(Text)  # fact | field | benchmark
    metric_fact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("metric_facts.id"))
    universe_return_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("universe_returns.id"))
    universe_fund_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("universe_funds.id"))
    field_key: Mapped[str | None] = mapped_column(Text)
    benchmark_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("benchmarks.id"))


# ── Observability ────────────────────────────────────────────────────────────
class Trace(Base):
    __tablename__ = "traces"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(Text)  # pipeline | ask | eval
    ref_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    status: Mapped[str] = mapped_column(Text, default="running")  # running | ok | error
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Span(Base):
    __tablename__ = "spans"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, default=_now, index=True
    )
    trace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("traces.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # app-maintained (hypertable)
    name: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class LLMCall(Base):
    __tablename__ = "llm_calls"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, default=_now, index=True
    )
    span_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # app-maintained (hypertable)
    purpose: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, default="openai")
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Numeric(12, 6), default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(Text, default="ok")  # ok | error
    error: Mapped[str | None] = mapped_column(Text)


# ── Evals ────────────────────────────────────────────────────────────────────
class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    suite: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    prompt_versions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvalResult(Base):
    __tablename__ = "eval_results"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_runs.id"), index=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    field: Mapped[str] = mapped_column(Text)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    got: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    comparator: Mapped[str] = mapped_column(Text)
    passed: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
