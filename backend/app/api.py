"""FastAPI app assembly: container wiring, CORS, error mapping, routers, lifespan.

The app must boot even before sibling feature modules land — router includes and the
procrastinate lifespan tolerate ``ImportError`` with a logged warning so the API surface
(``/healthz``, ``/docs``) is always available while features are filled in concurrently.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import Request
from fastapi.responses import JSONResponse

from app.core.container import WIRE_MODULES, Container
from app.core.errors import AppError
from app.core.settings import get_settings

logger = logging.getLogger(__name__)

# Feature packages whose ``routes`` module exposes ``router = APIRouter()``.
# Mounted under ``/api``; missing modules are skipped (features land concurrently).
FEATURE_ROUTERS = (
    "app.features.ingestion.routes",
    "app.features.funds.routes",
    "app.features.universe.routes",
    "app.features.benchmarks.routes",
    "app.features.metrics.routes",
    "app.features.mandates.routes",
    "app.features.memo.routes",
    "app.features.review.routes",
    "app.features.ask.routes",
    "app.features.memory.routes",
    "app.features.search.routes",
    "app.features.observability.routes",
    "app.features.evals.routes",
)


def _importable(modules: tuple[str, ...] | list[str]) -> list[str]:
    """Return the subset of ``modules`` that import cleanly.

    ``container.wire`` imports every path it is given; during concurrent development some
    feature modules do not exist yet, so we wire only those present and log the rest. Once
    all features land, every module is importable and the full set is wired.
    """
    present: list[str] = []
    for module_path in modules:
        try:
            importlib.import_module(module_path)
        except ImportError as exc:  # feature not landed yet
            logger.warning("not wiring %s (not importable yet): %s", module_path, exc)
            continue
        present.append(module_path)
    return present


def _include_feature_routers(app: FastAPI) -> None:
    """Include each feature's ``router`` under ``/api``; tolerate not-yet-written modules."""
    for module_path in FEATURE_ROUTERS:
        try:
            module = importlib.import_module(module_path)
        except ImportError as exc:  # feature not landed yet — boot anyway
            logger.warning("skipping router %s (not importable yet): %s", module_path, exc)
            continue
        router = getattr(module, "router", None)
        if not isinstance(router, APIRouter):
            logger.warning("module %s has no APIRouter 'router'; skipping", module_path)
            continue
        app.include_router(router, prefix="/api")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Ensure the data dir exists and hold the procrastinate connection pool open.

    The pipeline tasks module is imported lazily here (never at import time) to avoid
    cycles, and an ``ImportError`` is tolerated so the API can boot before the pipeline
    feature exists.
    """
    settings = get_settings()
    await asyncio.to_thread(Path(settings.data_dir).mkdir, parents=True, exist_ok=True)

    try:
        from app.features.pipeline.tasks import task_app
    except ImportError as exc:  # pipeline feature not landed yet — boot without the queue
        logger.warning("pipeline tasks unavailable; queue not opened: %s", exc)
        yield
        return

    async with task_app.open_async():
        yield


def create_app() -> FastAPI:
    settings = get_settings()

    container = Container()
    container.wire(modules=_importable(WIRE_MODULES))

    app = FastAPI(title="DocIntel API", lifespan=_lifespan)
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_problem())

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    _include_feature_routers(app)
    return app


# Module-level app for ``uvicorn app.api:app``. Import side effects stay cheap: wiring is
# tolerant of absent feature modules and no I/O runs until the lifespan opens.
app = create_app()
