"""initial schema: pgvector + all ORM tables, with best-effort Timescale hypertables

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-10

The schema is created from the SQLAlchemy ORM metadata (single source of truth) rather
than hand-written ``op.create_table`` calls, so the migration can never drift from the
models. pgvector is required (the ``doc_chunks.embedding`` column needs it). TimescaleDB
hypertables on the append-only telemetry tables are *best-effort*: on an image without
TimescaleDB — or when a table's unique/primary key excludes the time column — each
attempt is caught and logged, and the table simply stays a regular table. This keeps the
migration portable while still partitioning telemetry where the engine allows it.
"""
from __future__ import annotations

import logging

import sqlalchemy as sa

from alembic import op
from app.adapters.orm import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

# (table, time column) — append-only telemetry; matches the D9 observability model.
_HYPERTABLES = (
    ("spans", "started_at"),
    ("llm_calls", "at"),
    ("pipeline_events", "at"),
)


def _try_enable_timescaledb() -> bool:
    """Create the TimescaleDB extension if available. Returns True on success.

    Runs inside a SAVEPOINT so a failure (image without TimescaleDB) rolls back only this
    step, leaving the outer migration transaction usable.
    """
    bind = op.get_bind()
    try:
        with bind.begin_nested():
            bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
        return True
    except Exception as exc:  # noqa: BLE001 — extension may be unavailable; degrade gracefully
        logger.warning("timescaledb extension unavailable; telemetry stays on plain tables: %s", exc)
        return False


def _try_create_hypertable(table: str, time_column: str) -> None:
    """Best-effort ``create_hypertable``; a failure leaves ``table`` as a regular table.

    Each attempt runs inside a SAVEPOINT (autonomous block): Timescale rejects a hypertable
    whose unique/primary key excludes the partitioning column, which aborts the current
    (sub)transaction — the nested block confines that rollback so the migration as a whole
    still commits. ``if_not_exists`` makes re-runs idempotent; ``migrate_data`` converts a
    table that already holds rows.
    """
    bind = op.get_bind()
    stmt = sa.text(
        "SELECT create_hypertable(:rel, :col, if_not_exists => TRUE, migrate_data => TRUE)"
    ).bindparams(rel=table, col=time_column)
    try:
        with bind.begin_nested():
            bind.execute(stmt)
        logger.info("created hypertable on %s(%s)", table, time_column)
    except Exception as exc:  # noqa: BLE001 — non-fatal: plain table is an acceptable fallback
        logger.warning("skipped hypertable on %s(%s): %s", table, time_column, exc)


def upgrade() -> None:
    bind = op.get_bind()

    # pgvector is required for doc_chunks.embedding; create it before the tables.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # Whole schema from ORM metadata — never drifts from the models.
    Base.metadata.create_all(bind)

    # Least-privilege role for the NL→SQL agent: SELECT on the 6 business tables only.
    # The ask layer runs every generated query under `SET LOCAL ROLE docintel_readonly` +
    # READ ONLY, so the static SQL guard is backed by real DB-enforced privilege (C1).
    _create_readonly_role()

    # Telemetry hypertables (D9). The telemetry tables carry composite (id, time) PKs so
    # this succeeds on a TimescaleDB image; on plain Postgres it degrades to regular tables.
    if _try_enable_timescaledb():
        for table, time_column in _HYPERTABLES:
            _try_create_hypertable(table, time_column)
        _try_continuous_aggregate()


_ASK_TABLES = ("funds", "fund_share_classes", "monthly_returns", "fund_facts", "documents", "fund_aliases")


def _create_readonly_role() -> None:
    """Create/refresh the ``docintel_readonly`` role: USAGE on public + SELECT on the 6
    business tables, nothing else. Granted to the connecting user so ``SET ROLE`` works for
    a non-superuser app account in production. Idempotent (DO block; re-grants are no-ops).
    """
    bind = op.get_bind()
    grants = "\n".join(f"GRANT SELECT ON {t} TO docintel_readonly;" for t in _ASK_TABLES)
    bind.execute(
        sa.text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'docintel_readonly') THEN "
            "CREATE ROLE docintel_readonly NOLOGIN; END IF; END $$;"
        )
    )
    bind.execute(sa.text("GRANT USAGE ON SCHEMA public TO docintel_readonly"))
    bind.execute(sa.text(grants))
    # Let the current (app) user assume the role via SET ROLE.
    bind.execute(sa.text("GRANT docintel_readonly TO CURRENT_USER"))


def _try_continuous_aggregate() -> None:
    """Create the cost/day continuous aggregate over llm_calls — the D9 dashboard source.

    A materialized view maintained incrementally by TimescaleDB; best-effort like the
    hypertables so the migration stays portable to plain Postgres (where the dashboard
    falls back to an ordinary date_trunc aggregate query).
    """
    bind = op.get_bind()
    try:
        with bind.begin_nested():
            bind.execute(
                sa.text(
                    "CREATE MATERIALIZED VIEW IF NOT EXISTS llm_cost_daily "
                    "WITH (timescaledb.continuous) AS "
                    "SELECT time_bucket('1 day', at) AS day, model, "
                    "sum(cost_usd) AS cost_usd, sum(input_tokens) AS input_tokens, "
                    "sum(output_tokens) AS output_tokens, count(*) AS calls "
                    "FROM llm_calls GROUP BY day, model WITH NO DATA"
                )
            )
        logger.info("created continuous aggregate llm_cost_daily")
    except Exception as exc:  # noqa: BLE001 — non-fatal: dashboards fall back to live aggregates
        logger.warning("skipped continuous aggregate llm_cost_daily: %s", exc)


def downgrade() -> None:
    bind = op.get_bind()
    # The continuous aggregate and hypertables aren't in ORM metadata; drop the CAGG first
    # (it depends on llm_calls) so drop_all can remove the underlying tables. Best-effort:
    # on plain Postgres these objects never existed.
    try:
        with bind.begin_nested():
            bind.execute(sa.text("DROP MATERIALIZED VIEW IF EXISTS llm_cost_daily CASCADE"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not drop continuous aggregate: %s", exc)
    Base.metadata.drop_all(bind)
