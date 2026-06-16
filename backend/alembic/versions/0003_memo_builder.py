"""add Memo Builder (Option B) tables: datasets, universe, benchmarks, metrics, memos

Revision ID: 0003_memo_builder
Revises: 0002_memory
Create Date: 2026-06-12

Creates the 12 Option-B tables (universe_watch, datasets, universe_funds, universe_returns,
benchmarks, benchmark_returns, metric_facts, mandates, screenings, memos, memo_claims,
memo_claim_refs). The DDL here adds CHECK constraints the ORM deliberately omits (statuses
are validated in app code, per the orm.py convention), so the migration is the source of the
DB-enforced enums.

Defensive against 0001's metadata-driven style. 0001 runs ``Base.metadata.create_all``, so on
a fresh DB the ORM tables (including these B tables, now declared on ``Base``) ALREADY exist —
running ``op.create_table`` again would raise ``DuplicateTable``. We therefore guard the whole
block on the existence of ``datasets`` (the anchor table):
- Scenario A (fresh DB / dev/test create_all): ``datasets`` present → guard no-ops.
- Scenario B (DB stamped at 0002 before the B models existed): ``datasets`` absent → we
  create all 12 tables, their indexes, unique constraints, and CHECK constraints here.
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0003_memo_builder"
down_revision = "0002_memory"
branch_labels = None
depends_on = None


def _created_at() -> sa.Column[sa.DateTime]:
    """A fresh ``created_at`` column (TimestampMixin equivalent) per table — a single
    ``sa.Column`` object must not be reused across ``create_table`` calls."""
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _create_all() -> None:
    op.create_table(
        "universe_watch",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "connection_id",
            UUID(as_uuid=True),
            sa.ForeignKey("google_connections.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("folder_id", sa.Text, nullable=False),
        sa.Column("folder_name", sa.Text, nullable=False),
        _created_at(),
    )
    op.create_index("ix_universe_watch_connection_id", "universe_watch", ["connection_id"])

    op.create_table(
        "datasets",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="received"),
        sa.Column("drive_file_id", sa.Text, nullable=True),
        sa.Column("drive_md5", sa.Text, nullable=True),
        sa.Column("drive_modified_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes", UUID(as_uuid=True), sa.ForeignKey("datasets.id"), nullable=True),
        sa.Column("current_metrics_run_id", UUID(as_uuid=True), nullable=True),
        sa.Column("blob_ref", sa.Text, nullable=False),
        sa.Column("mapping_json", JSONB, nullable=True),
        sa.Column("validation_report_json", JSONB, nullable=True),
        _created_at(),
        sa.CheckConstraint("source IN ('drive','upload')", name="ck_dataset_source"),
        sa.CheckConstraint(
            "status IN ('received','needs_review','processing','validated','blocked',"
            "'ready','archived')",
            name="ck_dataset_status",
        ),
    )

    op.create_table(
        "universe_funds",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("dataset_id", UUID(as_uuid=True), sa.ForeignKey("datasets.id"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("strategy", sa.Text, nullable=True),
        sa.Column("liquidity_terms", JSONB, nullable=False, server_default="{}"),
        sa.Column("fee_terms", JSONB, nullable=False, server_default="{}"),
        sa.Column("qualitative_notes", sa.Text, nullable=True),
        sa.Column("source_row", sa.Integer, nullable=False),
        _created_at(),
    )
    op.create_index("ix_universe_funds_dataset_id", "universe_funds", ["dataset_id"])

    op.create_table(
        "universe_returns",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "universe_fund_id",
            UUID(as_uuid=True),
            sa.ForeignKey("universe_funds.id"),
            nullable=False,
        ),
        sa.Column("month", sa.Date, nullable=False),
        sa.Column("return_decimal", sa.Numeric(14, 8), nullable=False),
        sa.Column("raw_value", sa.Text, nullable=False),
        sa.Column("source_row", sa.Integer, nullable=False),
        sa.Column("source_col", sa.Text, nullable=False),
        sa.Column("issues", JSONB, nullable=True),
        sa.UniqueConstraint("universe_fund_id", "month", name="uq_universe_return"),
    )
    op.create_index("ix_universe_returns_universe_fund_id", "universe_returns", ["universe_fund_id"])

    op.create_table(
        "benchmarks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("series", sa.Text, nullable=False),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.CheckConstraint("source IN ('fred','yahoo','snapshot')", name="ck_benchmark_source"),
    )

    op.create_table(
        "benchmark_returns",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("benchmark_id", UUID(as_uuid=True), sa.ForeignKey("benchmarks.id"), nullable=False),
        sa.Column("month", sa.Date, nullable=False),
        sa.Column("return_decimal", sa.Numeric(14, 8), nullable=False),
        sa.UniqueConstraint("benchmark_id", "month", name="uq_benchmark_return"),
    )
    op.create_index("ix_benchmark_returns_benchmark_id", "benchmark_returns", ["benchmark_id"])

    op.create_table(
        "metric_facts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "universe_fund_id",
            UUID(as_uuid=True),
            sa.ForeignKey("universe_funds.id"),
            nullable=False,
        ),
        sa.Column("metric", sa.Text, nullable=False),
        sa.Column("window_start", sa.Date, nullable=False),
        sa.Column("window_end", sa.Date, nullable=False),
        sa.Column("n_months", sa.Integer, nullable=False),
        sa.Column("value", sa.Numeric(20, 8), nullable=False),
        sa.Column("inputs_json", JSONB, nullable=False, server_default="{}"),
        sa.Column("convention_note", sa.Text, nullable=False, server_default=""),
        sa.Column("benchmark_id", UUID(as_uuid=True), sa.ForeignKey("benchmarks.id"), nullable=True),
        _created_at(),
    )
    op.create_index("ix_metric_facts_run_id", "metric_facts", ["run_id"])
    op.create_index("ix_metric_facts_universe_fund_id", "metric_facts", ["universe_fund_id"])

    op.create_table(
        "mandates",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("dataset_id", UUID(as_uuid=True), sa.ForeignKey("datasets.id"), nullable=False),
        sa.Column("params", JSONB, nullable=False, server_default="{}"),
        _created_at(),
    )
    op.create_index("ix_mandates_dataset_id", "mandates", ["dataset_id"])

    op.create_table(
        "screenings",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("mandate_id", UUID(as_uuid=True), sa.ForeignKey("mandates.id"), nullable=False),
        sa.Column(
            "universe_fund_id",
            UUID(as_uuid=True),
            sa.ForeignKey("universe_funds.id"),
            nullable=False,
        ),
        sa.Column("passed", sa.Boolean, nullable=False),
        sa.Column("reasons", JSONB, nullable=False, server_default="{}"),
        _created_at(),
    )
    op.create_index("ix_screenings_mandate_id", "screenings", ["mandate_id"])
    op.create_index("ix_screenings_universe_fund_id", "screenings", ["universe_fund_id"])

    op.create_table(
        "memos",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("mandate_id", UUID(as_uuid=True), sa.ForeignKey("mandates.id"), nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("trace_id", UUID(as_uuid=True), sa.ForeignKey("traces.id"), nullable=True),
        sa.Column("sections", JSONB, nullable=False, server_default="{}"),
        _created_at(),
    )
    op.create_index("ix_memos_mandate_id", "memos", ["mandate_id"])

    op.create_table(
        "memo_claims",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("memo_id", UUID(as_uuid=True), sa.ForeignKey("memos.id"), nullable=False),
        sa.Column("section", sa.Text, nullable=False),
        sa.Column("block_idx", sa.Integer, nullable=False, server_default="0"),
        sa.Column("claim_text", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("verifier_detail", JSONB, nullable=True),
        sa.CheckConstraint(
            "status IN ('verified','mismatch','unverified','sourced','opinion')",
            name="ck_claim_status",
        ),
    )
    op.create_index("ix_memo_claims_memo_id", "memo_claims", ["memo_id"])

    op.create_table(
        "memo_claim_refs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("claim_id", UUID(as_uuid=True), sa.ForeignKey("memo_claims.id"), nullable=False),
        sa.Column("ref_type", sa.Text, nullable=False),
        sa.Column(
            "metric_fact_id", UUID(as_uuid=True), sa.ForeignKey("metric_facts.id"), nullable=True
        ),
        sa.Column(
            "universe_return_id",
            UUID(as_uuid=True),
            sa.ForeignKey("universe_returns.id"),
            nullable=True,
        ),
        sa.Column(
            "universe_fund_id",
            UUID(as_uuid=True),
            sa.ForeignKey("universe_funds.id"),
            nullable=True,
        ),
        sa.Column("field_key", sa.Text, nullable=True),
        sa.Column("benchmark_id", UUID(as_uuid=True), sa.ForeignKey("benchmarks.id"), nullable=True),
        sa.CheckConstraint("ref_type IN ('fact','field','benchmark')", name="ck_ref_type"),
    )
    op.create_index("ix_memo_claim_refs_claim_id", "memo_claim_refs", ["claim_id"])


def upgrade() -> None:
    # Guard against 0001's create_all already having built the B tables (scenario A). Only the
    # legacy path (scenario B) reaches _create_all() below.
    if not sa.inspect(op.get_bind()).has_table("datasets"):
        _create_all()


def downgrade() -> None:
    # Reverse-dependency order: children before the tables they reference.
    for _t in (
        "memo_claim_refs",
        "memo_claims",
        "memos",
        "screenings",
        "mandates",
        "metric_facts",
        "benchmark_returns",
        "benchmarks",
        "universe_returns",
        "universe_funds",
        "datasets",
        "universe_watch",
    ):
        op.execute(f"DROP TABLE IF EXISTS {_t}")
