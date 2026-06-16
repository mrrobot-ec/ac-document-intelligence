"""Eval HTTP surface (Evals tab).

* ``GET /evals`` — recent runs (id, suite, model, scores, timing).
* ``GET /evals/{run_id}`` — that run's per-field results, **failures first**, paginated.
* ``POST /evals/run`` — kick a run and return its summary. Synchronous ``await`` is
  fine at demo scale (a handful of golden docs through a fast model); the
  background-task variant is a one-line change if the corpus grows.

The runner needs ``docs_dir`` / ``manifest_path``; :func:`resolve_eval_paths` finds
the bundled ``sample-data/generated`` from the repo root or the ``DOCS_DIR`` /
``MANIFEST_PATH`` env overrides, so the same code works in tests and in the app.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import EvalResult, EvalRun
from app.adapters.protocols import LLMClient
from app.core.errors import NotFoundError
from app.core.settings import Settings
from app.features.evals.read_models import EvalRunDetail, EvalRunListResponse
from app.features.evals.runner import EvalRunner

router = APIRouter(tags=["evals"])


# DI: read providers off the container attached to the ASGI app. FastAPI-native
# Depends (rather than dependency-injector's @inject) keeps handler bodies traceable
# for coverage and still resolves everything from the one Container.
def _container(request: Request) -> Any:
    return request.app.state.container


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast("async_sessionmaker[AsyncSession]", _container(request).session_factory())


def get_llm(request: Request) -> LLMClient:
    return cast("LLMClient", _container(request).llm())


def get_settings(request: Request) -> Settings:
    return cast("Settings", _container(request).settings())


class RunRequest(BaseModel):
    suite: str = "grid"
    limit: int | None = None
    model: str | None = None


def resolve_eval_paths() -> tuple[Path, Path]:
    """Return ``(docs_dir, manifest_path)`` for the golden corpus.

    Resolution order:

    1. ``DOCS_DIR`` *and* ``MANIFEST_PATH`` env vars when both are set (explicit win,
       e.g. CI or a relocated corpus);
    2. otherwise walk up from this file to the bundled ``sample-data/generated``
       (repo layout: ``backend/app/...`` alongside ``sample-data``);
    3. failing that, a repo-root-relative guess so callers still get usable paths.
    """
    env_docs = os.environ.get("DOCS_DIR")
    env_manifest = os.environ.get("MANIFEST_PATH")
    if env_docs and env_manifest:
        return Path(env_docs), Path(env_manifest)

    generated = _find_generated_dir()
    return generated / "pdfs", generated / "manifest.json"


def _find_generated_dir() -> Path:
    """Walk up to the bundled ``sample-data/generated``; guess from repo root if absent."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "sample-data" / "generated"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parents[3] / "sample-data" / "generated"


# Service-style plain coroutines hold the DB logic; the endpoints below are thin
# delegations. FastAPI invokes endpoints through its own task machinery (where the
# line tracer isn't reliably attached across DB awaits), so keeping the real work in
# ordinary coroutines — exactly as the search feature does — keeps it test-traceable.
async def fetch_runs(
    session_factory: async_sessionmaker[AsyncSession], *, limit: int
) -> dict[str, Any]:
    async with session_factory() as session:
        runs = (
            await session.scalars(
                select(EvalRun).order_by(EvalRun.started_at.desc()).limit(limit)
            )
        ).all()
        return {"runs": [_run_summary(r) for r in runs]}


async def fetch_run_results(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    run_id: uuid.UUID,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    async with session_factory() as session:
        run = await session.get(EvalRun, run_id)
        if run is None:
            raise NotFoundError("eval run not found", run_id=str(run_id))
        total = len((await session.scalars(
            select(EvalResult.id).where(EvalResult.run_id == run_id)
        )).all())
        rows = (
            await session.scalars(
                select(EvalResult)
                .where(EvalResult.run_id == run_id)
                # failures first, then a stable field ordering for pagination
                .order_by(EvalResult.passed.asc(), EvalResult.field.asc())
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return {
            "run": _run_summary(run),
            "total": total,
            "limit": limit,
            "offset": offset,
            "results": [_result_row(r) for r in rows],
        }


async def execute_run(
    session_factory: async_sessionmaker[AsyncSession],
    llm: LLMClient,
    settings: Settings,
    *,
    suite: str,
    limit: int | None,
    model: str | None,
) -> dict[str, Any]:
    docs_dir, manifest_path = resolve_eval_paths()
    runner = EvalRunner(
        session_factory, llm, settings, docs_dir=docs_dir, manifest_path=manifest_path
    )
    run_id = await runner.run(suite=suite, limit=limit, model=model)
    async with session_factory() as session:
        run = await session.get(EvalRun, run_id)
        assert run is not None  # just created in the same factory
        return _run_summary(run)


@router.get("/evals", response_model=EvalRunListResponse)
async def list_runs(
    limit: int = Query(50, ge=1, le=200),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await fetch_runs(session_factory, limit=limit)


@router.get("/evals/{run_id}", response_model=EvalRunDetail)
async def get_run(
    run_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, Any]:
    return await fetch_run_results(session_factory, run_id=run_id, limit=limit, offset=offset)


@router.post("/evals/run")
async def run_eval(
    body: RunRequest,
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
    llm: LLMClient = Depends(get_llm),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return await execute_run(
        session_factory, llm, settings, suite=body.suite, limit=body.limit, model=body.model
    )


def _run_summary(run: EvalRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "suite": run.suite,
        "model": run.model,
        "prompt_versions": run.prompt_versions,
        "scores": run.scores,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def _result_row(r: EvalResult) -> dict[str, Any]:
    return {
        "field": r.field,
        "comparator": r.comparator,
        "passed": r.passed,
        "expected": r.expected,
        "got": r.got,
        "detail": r.detail,
        "document_id": str(r.document_id) if r.document_id else None,
    }
