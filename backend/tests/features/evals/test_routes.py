"""Eval route logic.

The DB work lives in plain coroutines (``fetch_runs`` / ``fetch_run_results`` /
``execute_run``) which we exercise directly — that is where the behaviour and the
branch coverage live. A thin layer of ASGITransport smoke tests then confirms the
HTTP endpoints + the container-backed ``Depends`` wiring are hooked up and that
``AppError`` maps to a problem response.
"""
from __future__ import annotations

import json
import uuid

import pytest

from app.adapters.orm import EvalResult, EvalRun
from app.core.errors import NotFoundError
from app.features.evals.routes import (
    execute_run,
    fetch_run_results,
    fetch_runs,
    router,
)
from app.schemas.extraction import ReturnCell, ReturnsGrid
from tests.features.conftest import make_client

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.evals.routes"


async def _seed_run(seed) -> EvalRun:
    run = EvalRun(suite="grid", model="gpt-test", prompt_versions={"grid": "abc123"},
                  scores={"n_docs": 1, "n_fields": 2, "pass_rate": 0.5})
    seed.add(run)
    await seed.flush()
    seed.add_all([
        EvalResult(run_id=run.id, field="cell:2026-05", comparator="numeric_tol", passed=True,
                   expected={"value": 0.01}, got={"value": 0.01}, detail={"outcome": "correct"}),
        EvalResult(run_id=run.id, field="cell:2026-04", comparator="numeric_tol", passed=False,
                   expected={"value": 0.02}, got={"value": 0.09}, detail={"outcome": "wrong"}),
    ])
    await seed.flush()
    return run


def _write_tiny_corpus(tmp_path) -> tuple:
    docs_dir = tmp_path / "pdfs"
    docs_dir.mkdir()
    (docs_dir / "f.pdf").write_bytes(b"%PDF-1.4 fake")
    manifest = {"documents": [{"file": "f.pdf", "type": "factsheet", "fund": "F",
                               "displayed_cells": {"2026-05": 0.01}, "ytd_by_year": {}}]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    return docs_dir, manifest_path


# ── direct (logic + branch coverage) ──────────────────────────────────────────
async def test_fetch_runs_lists(seed, session_factory):
    await _seed_run(seed)
    out = await fetch_runs(session_factory, limit=50)
    assert len(out["runs"]) == 1
    assert out["runs"][0]["model"] == "gpt-test"
    assert out["runs"][0]["scores"]["pass_rate"] == 0.5


async def test_fetch_run_results_failures_first(seed, session_factory):
    run = await _seed_run(seed)
    out = await fetch_run_results(session_factory, run_id=run.id, limit=100, offset=0)
    assert out["total"] == 2
    assert out["results"][0]["passed"] is False
    assert out["results"][0]["field"] == "cell:2026-04"
    assert out["results"][1]["passed"] is True
    # the prompt_versions/scores ride along on the run summary
    assert out["run"]["prompt_versions"] == {"grid": "abc123"}


async def test_fetch_run_results_pagination(seed, session_factory):
    run = await _seed_run(seed)
    out = await fetch_run_results(session_factory, run_id=run.id, limit=1, offset=1)
    assert out["total"] == 2
    assert len(out["results"]) == 1
    assert out["offset"] == 1
    assert out["results"][0]["passed"] is True  # the success row after the failure


async def test_fetch_run_results_unknown_raises(session_factory):
    with pytest.raises(NotFoundError):
        await fetch_run_results(session_factory, run_id=uuid.uuid4(), limit=10, offset=0)


async def test_execute_run_persists_and_summarises(seed, session_factory, fake_llm, settings,
                                                   tmp_path, monkeypatch):
    docs_dir, manifest_path = _write_tiny_corpus(tmp_path)
    monkeypatch.setenv("DOCS_DIR", str(docs_dir))
    monkeypatch.setenv("MANIFEST_PATH", str(manifest_path))
    fake_llm.queue(ReturnsGrid(table_present=True, structure_note="x", markdown_transcription="x",
                               cells=[ReturnCell(year=2026, month=5, value=0.01)], ytd=[]))

    out = await execute_run(session_factory, fake_llm, settings,
                            suite="grid", limit=None, model="gpt-test")

    assert out["model"] == "gpt-test"
    assert out["scores"]["pass_rate"] == pytest.approx(1.0)
    run = await seed.get(EvalRun, uuid.UUID(out["id"]))
    assert run is not None and run.finished_at is not None


# ── ASGI smoke (wiring + problem mapping) ─────────────────────────────────────
async def test_route_get_evals(seed, session_factory):
    await _seed_run(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get("/api/evals")
    assert resp.status_code == 200
    assert len(resp.json()["runs"]) == 1


async def test_route_get_run(seed, session_factory):
    run = await _seed_run(seed)
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get(f"/api/evals/{run.id}")
    assert resp.status_code == 200
    assert resp.json()["total"] == 2


async def test_route_get_run_unknown_is_404(session_factory):
    async with make_client(MODULE, router, session_factory=session_factory) as client:
        resp = await client.get(f"/api/evals/{uuid.uuid4()}")
    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"


async def test_route_post_run(seed, session_factory, fake_llm, settings, tmp_path, monkeypatch):
    docs_dir, manifest_path = _write_tiny_corpus(tmp_path)
    monkeypatch.setenv("DOCS_DIR", str(docs_dir))
    monkeypatch.setenv("MANIFEST_PATH", str(manifest_path))
    fake_llm.queue(ReturnsGrid(table_present=True, structure_note="x", markdown_transcription="x",
                               cells=[ReturnCell(year=2026, month=5, value=0.01)], ytd=[]))
    async with make_client(MODULE, router, session_factory=session_factory, llm=fake_llm,
                           settings=settings) as client:
        resp = await client.post("/api/evals/run", json={"suite": "grid", "model": "gpt-test"})
    assert resp.status_code == 200
    assert resp.json()["scores"]["pass_rate"] == pytest.approx(1.0)


async def test_route_post_run_unknown_suite_is_422(session_factory, fake_llm, settings,
                                                   tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    monkeypatch.setenv("MANIFEST_PATH", str(tmp_path / "m.json"))
    (tmp_path / "m.json").write_text(json.dumps({"documents": []}))
    async with make_client(MODULE, router, session_factory=session_factory, llm=fake_llm,
                           settings=settings) as client:
        resp = await client.post("/api/evals/run", json={"suite": "identity"})
    assert resp.status_code == 422
