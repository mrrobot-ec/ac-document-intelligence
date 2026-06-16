"""Shared fixtures. Philosophy (docs/architecture/code-architecture.md):
mocks ONLY at process boundaries (LLM/Drive/clock via fakes, HTTP via respx);
database tests run against REAL Postgres (compose db), each test in a rolled-back tx.
Domain tests need none of this and always run.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.settings import Settings
from tests.fakes import FakeClock, FakeDrive, FakeLLM, MemBlobStore

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5433/docintel_test"
)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=TEST_DATABASE_URL,
        openai_api_key="sk-test",
        google_client_id="cid",
        google_client_secret="csecret",
        data_dir=str(tmp_path / "blobs"),
        token_encryption_key="11" * 32,
    )


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def fake_drive() -> FakeDrive:
    return FakeDrive()


@pytest.fixture
def fixed_clock() -> FakeClock:
    return FakeClock(now=datetime(2026, 6, 10, 12, 0, tzinfo=UTC))


@pytest.fixture
def mem_blobs() -> MemBlobStore:
    return MemBlobStore()


# ── real-Postgres session (skips cleanly when the compose db isn't up) ────────
@pytest.fixture(scope="session")
async def _db_engine():
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    db_name = TEST_DATABASE_URL.rsplit("/", 1)[1]
    try:
        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        async with admin.connect() as conn:
            from sqlalchemy import text

            exists = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": db_name})
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        await admin.dispose()
    except Exception as exc:  # pragma: no cover - environment guard
        pytest.skip(f"test Postgres unavailable at {admin_url}: {exc}")

    engine = create_async_engine(TEST_DATABASE_URL)
    from sqlalchemy import text

    from app.adapters.orm import Base, Document

    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        # create_all is create-if-absent at TABLE granularity: when `documents` already exists
        # from an earlier run it skips the table AND its indexes, so a changed partial-index
        # PREDICATE (uq_documents_drive_md5 gaining the superseded/removed exclusion, migration
        # 0005) never reaches a pre-seeded test DB. Force-reconcile that index from the current
        # ORM Index DDL: drop then re-create. Idempotent; schema-only (no row writes).
        await conn.execute(text("DROP INDEX IF EXISTS uq_documents_drive_md5"))
        _idx = next(i for i in Document.__table__.indexes if i.name == "uq_documents_drive_md5")
        await conn.run_sync(_idx.create)
        # Mirror the migration's least-privilege ask role so tests exercise the real
        # read-only path (the ask service runs queries under SET LOCAL ROLE).
        await conn.execute(
            text(
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles "
                "WHERE rolname='docintel_readonly') THEN CREATE ROLE docintel_readonly NOLOGIN; "
                "END IF; END $$;"
            )
        )
        await conn.execute(text("GRANT USAGE ON SCHEMA public TO docintel_readonly"))
        for _t in ("funds", "fund_share_classes", "monthly_returns", "fund_facts",
                   "documents", "fund_aliases",
                   "datasets", "universe_funds", "universe_returns", "benchmarks",
                   "benchmark_returns", "metric_facts"):
            await conn.execute(text(f"GRANT SELECT ON {_t} TO docintel_readonly"))
        await conn.execute(text("GRANT docintel_readonly TO CURRENT_USER"))
    yield engine
    await engine.dispose()


@pytest.fixture
async def db(_db_engine) -> AsyncIterator[AsyncSession]:
    """Session bound to an outer transaction that is always rolled back."""
    async with _db_engine.connect() as conn:
        trans = await conn.begin()
        factory = async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        async with factory() as session:
            yield session
        await trans.rollback()


@pytest.fixture
def doc_id() -> uuid.UUID:
    return uuid.uuid4()
