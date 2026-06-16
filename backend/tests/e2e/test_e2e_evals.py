"""Eval harness against the FAKE LLM (the CLI needs a real key; EvalRunner does not).

``python -m app.features.evals`` builds a real ``Container()`` (hence a real OpenAI
client) and cannot run offline. So per the mission we drive ``EvalRunner`` directly
with FakeLLM + a 2-doc manifest subset and assert an ``eval_runs`` row with a numeric
``pass_rate`` (and per-field ``eval_results``) is written — and that the Evals
observability endpoint then reports it.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.adapters.orm import EvalResult, EvalRun
from app.features.evals.runner import EvalRunner, load_factsheets
from tests.e2e import helpers
from tests.fakes import FakeLLM

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_eval_runner_with_fake_llm(e2e_app, e2e_client, seed, session_factory, e2e_settings):
    fake_llm = FakeLLM()

    # Queue one manifest-matched ReturnsGrid per factsheet in the 2-doc subset, in
    # the order the runner reads them, so the scorer sees near-perfect extractions.
    subset = load_factsheets(helpers.MANIFEST_PATH, limit=2)
    raw = {d["file"]: d for d in json.loads(helpers.MANIFEST_PATH.read_text())["documents"]}
    grids = [helpers.build_grid_from_manifest(raw[fs.file]) for fs in subset]
    fake_llm.queue(grids[0], *grids[1:])

    runner = EvalRunner(
        session_factory,
        fake_llm,
        e2e_settings,
        docs_dir=helpers.PDFS_DIR,
        manifest_path=helpers.MANIFEST_PATH,
    )
    run_id = await runner.run(suite="grid", limit=2)

    # ---- eval_runs row written, with a numeric pass_rate ----
    run = await seed.get(EvalRun, run_id)
    assert run is not None
    assert run.suite == "grid"
    assert run.finished_at is not None
    assert "pass_rate" in run.scores
    pass_rate = run.scores["pass_rate"]
    assert isinstance(pass_rate, (int, float))
    assert 0.0 <= pass_rate <= 1.0
    # manifest-matched extractions -> the vast majority of fields pass
    assert pass_rate > 0.95, f"expected high pass_rate from matched fixtures, got {pass_rate}"
    assert run.scores["n_docs"] == 2

    # ---- per-field eval_results written ----
    results = (
        await seed.execute(select(EvalResult).where(EvalResult.run_id == run_id))
    ).scalars().all()
    assert len(results) > 100, "many per-cell + per-ytd results expected for 2 docs"
    assert all(r.comparator == "numeric_tol" for r in results)
    assert sum(1 for r in results if r.passed) / len(results) > 0.95

    # ---- the Evals observability endpoint reports the run ----
    evals = await e2e_client.get("/api/observability/evals")
    assert evals.status_code == 200
    ebody = evals.json()
    ids = {r["id"] for r in ebody["eval_runs"]}
    assert str(run_id) in ids
    row = next(r for r in ebody["eval_runs"] if r["id"] == str(run_id))
    assert row["results"]["total"] == len(results)
    assert row["results"]["passed"] > 0
