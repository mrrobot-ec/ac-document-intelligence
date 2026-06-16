"""REGRESSION: the deploy path migrates the ORM schema but NOT the Procrastinate queue.

Bug (found by end-to-end integration testing):
  backend/entrypoint.sh runs ``alembic upgrade head`` and execs the api/worker, but
  nothing ever applies Procrastinate's own schema (its tables/types/functions). The
  single migration ``backend/alembic/versions/0001_initial.py`` creates only the ORM
  tables + Timescale objects. So in a freshly-deployed stack, the FIRST upload or Drive
  sync calls ``process_document_task.defer_async(...)`` against a DB with no
  ``procrastinate_*`` objects and fails with:

      UndefinedObject: type "procrastinate_job_to_defer_v1[]" does not exist

  Every unit/integration test missed it because they all stub the ``enqueue`` seam
  (ingestion service takes it as a ctor param) or ``defer_async`` — so the real
  Procrastinate defer is never exercised against a real, only-alembic-migrated DB.

This test builds a THROWAWAY database, applies ONLY the app's alembic migrations (the
exact deploy path), and proves:
  1. the real defer fails (the bug), and
  2. applying the Procrastinate schema — the minimal fix — makes it succeed.

It creates + drops its own database so it never mutates docintel / docintel_test.
"""
from __future__ import annotations

import os
import uuid

import pytest
from procrastinate import App, PsycopgConnector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.asyncio(loop_scope="session")

_ADMIN = "postgresql+asyncpg://postgres:postgres@localhost:5433/postgres"
_SCRATCH_DB = "docintel_qschema_probe"
_SCRATCH_ASYNC = f"postgresql+asyncpg://postgres:postgres@localhost:5433/{_SCRATCH_DB}"
_SCRATCH_QUEUE = f"postgresql://postgres:postgres@localhost:5433/{_SCRATCH_DB}"


async def _recreate_scratch_db() -> None:
    admin = create_async_engine(_ADMIN, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :n AND pid <> pg_backend_pid()"
                ),
                {"n": _SCRATCH_DB},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{_SCRATCH_DB}"'))
            await conn.execute(text(f'CREATE DATABASE "{_SCRATCH_DB}"'))
    finally:
        await admin.dispose()


async def _drop_scratch_db() -> None:
    admin = create_async_engine(_ADMIN, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :n AND pid <> pg_backend_pid()"
                ),
                {"n": _SCRATCH_DB},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{_SCRATCH_DB}"'))
    finally:
        await admin.dispose()


async def _apply_app_migrations() -> None:
    """Run the app's real migration path (ORM tables + Timescale), as entrypoint.sh does.

    We invoke the ORM metadata create + pgvector directly (equivalent to what
    0001_initial.upgrade does on plain Postgres) rather than shelling alembic, to keep
    the test hermetic and fast. The point under test is what this path *omits*
    (Procrastinate schema), not alembic's mechanics.
    """
    engine = create_async_engine(_SCRATCH_ASYNC)
    try:
        from app.adapters.orm import Base

        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


async def test_deploy_path_omits_queue_schema_then_fix_works() -> None:
    try:
        await _recreate_scratch_db()
        await _apply_app_migrations()

        # Sanity: ORM tables exist, procrastinate objects do NOT (the deploy state).
        engine = create_async_engine(_SCRATCH_ASYNC)
        try:
            async with engine.connect() as conn:
                has_documents = await conn.scalar(
                    text("SELECT to_regclass('public.documents') IS NOT NULL")
                )
                has_proc = await conn.scalar(
                    text(
                        "SELECT count(*) FROM pg_tables "
                        "WHERE schemaname='public' AND tablename LIKE 'procrastinate%'"
                    )
                )
        finally:
            await engine.dispose()
        assert has_documents is True, "alembic path must create the ORM tables"
        assert has_proc == 0, "deploy path leaves NO procrastinate tables (the bug's premise)"

        # 1) The REAL defer path fails on the only-alembic-migrated DB.
        app = App(connector=PsycopgConnector(conninfo=_SCRATCH_QUEUE))

        @app.task(name="probe_process_document")
        async def _probe(document_id: str) -> None:  # pragma: no cover - never executed
            ...

        async with app.open_async():
            with pytest.raises(Exception) as excinfo:
                await _probe.defer_async(document_id=str(uuid.uuid4()))
        root = excinfo.value.__cause__ or excinfo.value.__context__ or excinfo.value
        assert "procrastinate" in str(root).lower(), (
            f"expected a missing-procrastinate-object error, got {root!r}"
        )

        # 2) The minimal fix — apply Procrastinate's schema — makes defer succeed.
        app2 = App(connector=PsycopgConnector(conninfo=_SCRATCH_QUEUE))
        async with app2.open_async():
            await app2.schema_manager.apply_schema_async()

        app3 = App(connector=PsycopgConnector(conninfo=_SCRATCH_QUEUE))

        @app3.task(name="probe_process_document_2")
        async def _probe2(document_id: str) -> None:  # pragma: no cover - never executed
            ...

        async with app3.open_async():
            job_id = await _probe2.defer_async(document_id=str(uuid.uuid4()))
        assert job_id is not None, "after schema apply, the real defer path must succeed"
    finally:
        os.environ.pop("QUEUE_DATABASE_URL", None)
        await _drop_scratch_db()
