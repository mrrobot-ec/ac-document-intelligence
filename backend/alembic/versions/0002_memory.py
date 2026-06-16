"""add memories table: semantic memory with provenance + bi-temporal supersession

Revision ID: 0002_memory
Revises: 0001_initial
Create Date: 2026-06-11

Creates the ``memories`` table with:
- Append+supersede semantics (valid_to IS NULL = live, mirroring monthly_returns)
- Partial unique index on (scope_type, scope_id, subject, predicate) WHERE valid_to IS NULL —
  a race backstop only (NULLs are distinct in Postgres, so it binds only on fully-keyed rows);
  app-level dedup in the service layer is the real mechanism
- HNSW index on embedding (vector_cosine_ops). NOTE: phase-1 recall does NOT use this index —
  its hybrid ORDER BY folds recency + importance into the cosine term, and pgvector's ANN index
  only accelerates a BARE ``embedding <=> q`` ordering, so recall is a seq scan + top-N sort. The
  index is kept for a phase-2 ANN PREFILTER (take the top-N by bare distance via the index, then
  re-rank that candidate set by the full hybrid score) once per-scope cardinality grows.

Defensive against 0001's metadata-driven style. 0001 runs ``Base.metadata.create_all``,
so on a fresh DB it ALREADY creates ``memories`` and its ORM-declared indexes
(``uq_memory_live`` + ``ix_memories_scope_id``) from the live ``Memory`` model — running
``op.create_table`` again here would raise ``DuplicateTable``. We therefore guard the
table/index creation on existence (scenario A: fresh DB → skip), while still ensuring the
HNSW index — which is migration-only, NOT declared in the ORM, so ``create_all`` never
builds it — exists in BOTH scenarios:
- Scenario A (fresh DB): 0001 created the table+indexes → we only add the HNSW index.
- Scenario B (DB stamped at 0001 before the Memory model existed, e.g. current dev/prod):
  ``memories`` is absent → we create the table, its indexes, and the HNSW index here.
"""
from __future__ import annotations

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0002_memory"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

EMBED_DIM = 1536


def upgrade() -> None:
    bind = op.get_bind()

    # Guard against 0001's create_all already having built the table (scenario A). Only the
    # legacy path (scenario B) reaches the create_table/create_index block below.
    if not sa.inspect(bind).has_table("memories"):
        op.create_table(
            "memories",
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("scope_type", sa.Text, nullable=False, server_default="user"),
            sa.Column("scope_id", UUID(as_uuid=True), nullable=True),
            sa.Column("mem_type", sa.Text, nullable=False, server_default="semantic"),
            sa.Column("fact_text", sa.Text, nullable=False),
            sa.Column("subject", sa.Text, nullable=True),
            sa.Column("predicate", sa.Text, nullable=True),
            sa.Column("embedding", Vector(EMBED_DIM), nullable=True),
            sa.Column("importance", sa.Integer, nullable=False, server_default="5"),
            sa.Column("strength", sa.Integer, nullable=False, server_default="1"),
            sa.Column("access_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column(
                "last_accessed",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "source_message_id", UUID(as_uuid=True), sa.ForeignKey("messages.id"), nullable=True
            ),
            sa.Column(
                "source_claim_id", UUID(as_uuid=True), sa.ForeignKey("message_claims.id"), nullable=True
            ),
            sa.Column("derived_from", JSONB, nullable=False, server_default="{}"),
            sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "superseded_by", UUID(as_uuid=True), sa.ForeignKey("memories.id"), nullable=True
            ),
            sa.Column("supersede_reason", sa.Text, nullable=True),
            sa.Column("review_status", sa.Text, nullable=False, server_default="active"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
        )

        # Index on scope_id for lookup by scope (mirrors the ORM's scope_id index=True).
        op.create_index("ix_memories_scope_id", "memories", ["scope_id"])

        # Partial unique index, a race backstop — NOT the primary dedup mechanism. Postgres
        # treats NULLs as distinct in unique indexes, so this enforces at most one live record
        # only when (scope_type, scope_id, subject, predicate) are all non-NULL (scope_id is
        # NULL for global scope; subject/predicate are nullable). App-level dedup in the service
        # layer (app.domain.memory_math.dedup_key) is the real mechanism; this index just
        # catches concurrent inserts of fully-keyed rows. Mirrors the ORM __table_args__.
        op.create_index(
            "uq_memory_live",
            "memories",
            ["scope_type", "scope_id", "subject", "predicate"],
            unique=True,
            postgresql_where=sa.text("valid_to IS NULL"),
        )

    # HNSW vector index for cosine similarity search — migration-only (not in ORM metadata),
    # so it must be created in BOTH scenarios. IF NOT EXISTS keeps re-runs idempotent.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_memory_embedding "
        "ON memories USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    # Drop defensively: the table may already be absent (e.g. partial state), and dropping the
    # table removes its indexes (including the migration-only HNSW index) with it.
    op.execute("DROP TABLE IF EXISTS memories")
