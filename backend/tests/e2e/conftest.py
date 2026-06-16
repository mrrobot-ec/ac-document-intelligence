"""E2E fixtures: build the REAL FastAPI app, override ONLY the two seams.

The DB seam is pointed at the rolled-back test transaction (the conftest
``bound`` pattern) so the test is isolated; everything between the HTTP edge and
the SQL is the production code path.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from dependency_injector import providers
from httpx import ASGITransport, AsyncClient

from app.api import create_app
from app.core.settings import Settings
from tests.fakes import FakeDrive, FakeLLM

# Re-export the feature-test fixtures (bound / seed / session_factory) — the
# rolled-back-transaction + shared-connection machinery these e2e tests rely on.
# (pytest_plugins can't live in a non-top-level conftest, so import them here.)
from tests.features.conftest import bound as bound
from tests.features.conftest import seed as seed
from tests.features.conftest import session_factory as session_factory


@pytest.fixture
def e2e_settings(tmp_path) -> Settings:
    """Real Settings, isolated blob dir + test token key. DB url is irrelevant
    here because the session_factory provider is overridden to the test factory."""
    return Settings(
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5433/docintel_test",
        openai_api_key="sk-test",
        google_client_id="cid",
        google_client_secret="csecret",
        data_dir=str(tmp_path / "blobs"),
        token_encryption_key="11" * 32,
    )


@pytest_asyncio.fixture(loop_scope="session")
async def e2e_app(session_factory, e2e_settings, fake_llm: FakeLLM, fake_drive: FakeDrive):
    """The genuine ``create_app()`` with the DI container's llm/drive overridden by
    fakes, settings swapped for the isolated test Settings, and session_factory bound
    to the rolled-back test transaction. Lifespan is intentionally NOT entered (it
    would open a real procrastinate Postgres connection); routes never need it.
    """
    app = create_app()
    container = app.state.container
    container.llm.override(providers.Object(fake_llm))
    container.drive.override(providers.Object(fake_drive))
    container.settings.override(providers.Object(e2e_settings))
    container.session_factory.override(providers.Object(session_factory))
    yield app
    container.llm.reset_override()
    container.drive.reset_override()
    container.settings.reset_override()
    container.session_factory.reset_override()


@asynccontextmanager
async def _client(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture(loop_scope="session")
async def e2e_client(e2e_app) -> AsyncIterator[AsyncClient]:
    async with _client(e2e_app) as client:
        yield client
