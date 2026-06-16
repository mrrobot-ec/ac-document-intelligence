"""IoC container (owner decision: dependency-injector).

Wiring happens in api.py / worker.py via container.wire(modules=[...]); feature code
declares dependencies with @inject + Provide[Container.x]. Tests override providers:
    container.llm.override(providers.Object(fake_llm))
"""
from __future__ import annotations

from dependency_injector import containers, providers
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.blobs import FsBlobStore
from app.adapters.clock import SystemClock
from app.adapters.drive import GoogleDriveClient
from app.adapters.llm import OpenAILLMClient
from app.adapters.market_data import HttpMarketDataClient
from app.core.settings import Settings


def _engine(settings: Settings) -> AsyncEngine:
    # pool_pre_ping: validate a pooled connection before handing it out and transparently
    # reconnect if it is dead. Without it, a connection left broken by a cancelled SSE stream
    # (e.g. the memo-generate endpoint when the client navigates away mid-draft) or closed by a
    # server-side idle timeout gets reused and fails the next request with asyncpg
    # "connection is closed". pool_recycle proactively retires connections before that timeout.
    return create_async_engine(
        settings.database_url,
        pool_size=10,
        max_overflow=5,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


def _session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


class Container(containers.DeclarativeContainer):
    settings: providers.Provider[Settings] = providers.Singleton(Settings)

    engine = providers.Singleton(_engine, settings)
    session_factory = providers.Singleton(_session_factory, engine)

    clock = providers.Singleton(SystemClock)
    blobs = providers.Singleton(FsBlobStore, root=settings.provided.data_dir)
    llm = providers.Singleton(OpenAILLMClient, settings=settings)
    drive = providers.Singleton(GoogleDriveClient, settings=settings)
    market_data = providers.Singleton(HttpMarketDataClient, settings=settings)


WIRE_MODULES = [
    "app.features.ingestion.routes",
    "app.features.ingestion.service",
    "app.features.pipeline.tasks",
    "app.features.pipeline.service",
    "app.features.review.routes",
    "app.features.funds.routes",
    "app.features.universe.routes",
    "app.features.universe.service",
    "app.features.universe.tasks",
    "app.features.benchmarks.routes",
    "app.features.benchmarks.tasks",
    "app.features.metrics.routes",
    "app.features.metrics.tasks",
    "app.features.mandates.routes",
    "app.features.memo.routes",
    "app.features.ask.routes",
    "app.features.memory.routes",
    "app.features.search.routes",
    "app.features.observability.routes",
    "app.features.evals.routes",
]
