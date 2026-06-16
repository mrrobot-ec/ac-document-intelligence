"""Shared helpers for feature tests that need a real session *factory*.

The root ``db`` fixture hands back a single session on a rolled-back outer
transaction. Our services instead take a ``session_factory`` and open their own
session (with their own ``commit``) per call. ``session_factory`` here binds a
sessionmaker to the *same* connection the seed session uses, so:

* seeded rows (flushed, not committed) are visible to the service's sessions, and
* the service's ``commit`` only releases savepoints — the outer transaction is
  still rolled back at teardown, keeping tests isolated.

``app_client`` builds a throwaway FastAPI app, mounts a feature router, wires the
DI container against fakes/the test factory, and drives it over ASGITransport.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from dependency_injector import providers
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.container import Container
from app.core.errors import AppError


@pytest_asyncio.fixture(loop_scope="session")
async def bound(_db_engine) -> AsyncIterator[tuple[AsyncSession, async_sessionmaker[AsyncSession]]]:
    """Yield ``(seed_session, session_factory)`` sharing one rolled-back connection.

    ``loop_scope="session"`` keeps this fixture on the same event loop as the
    session-scoped ``_db_engine`` (pytest-asyncio 1.x runs function fixtures on a
    per-test loop otherwise, which detaches the asyncpg connection — see the test
    modules' ``pytestmark`` that pins tests to the session loop too).
    """
    async with _db_engine.connect() as conn:
        trans = await conn.begin()
        factory = async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        seed_session = factory()
        try:
            yield seed_session, factory
        finally:
            await seed_session.close()
            await trans.rollback()


@pytest.fixture
def seed(bound) -> AsyncSession:
    """The seeding session (flush after inserts; the service sees them)."""
    return bound[0]


@pytest.fixture
def session_factory(bound) -> async_sessionmaker[AsyncSession]:
    """A factory the service-under-test uses to open its own sessions."""
    return bound[1]


def _problem_app(router: APIRouter, overrides: dict[str, object]) -> FastAPI:
    """Build a minimal app with the feature router and AppError→problem handler.

    Routes resolve dependencies from ``app.state.container``; we attach a real
    ``Container`` with the requested providers overridden by ``Object(...)`` so the
    FakeLLM / test session factory are used instead of the live adapters.
    """
    container = Container()
    for name, value in overrides.items():
        getattr(container, name).override(providers.Object(value))

    app = FastAPI()
    app.state.container = container
    app.include_router(router, prefix="/api")

    @app.exception_handler(AppError)
    async def _on_app_error(_request, exc: AppError):  # type: ignore[no-untyped-def]
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=exc.status_code, content=exc.to_problem())

    return app


@asynccontextmanager
async def make_client(
    module: str, router: APIRouter, **overrides: object
) -> AsyncIterator[AsyncClient]:
    """Yield an ASGI client for ``router`` with container providers overridden.

    ``module`` is accepted for call-site readability (which feature is under test)
    but routes use FastAPI-native ``Depends`` off ``app.state.container``, so no
    dependency-injector wiring step is required.
    """
    _ = module
    app = _problem_app(router, overrides)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def client_factory() -> Callable[..., object]:
    """Expose :func:`make_client` as a fixture for route tests."""
    return make_client
