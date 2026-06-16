"""Wiring-hygiene checks (the 5 the mission calls out), as reproducible assertions.

None of these touch the network or the DB; they exercise import/registration/signature
invariants that unit tests with mocked boundaries don't cover.
"""
from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path

from app.api import create_app
from app.core.container import WIRE_MODULES
from app.features.ingestion.service import IngestionService

_BACKEND = Path(__file__).resolve().parents[2]


def test_api_route_count() -> None:
    """create_app() mounts a non-trivial /api surface (every feature router included)."""
    app = create_app()
    api_routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api")]
    # B3 added 8 routes (benchmarks ×2, metrics ×3, mandates ×3): 37 → 45.
    # B4 added 4 routes (memo SSE ×1, memos read ×3): 45 → 49.
    # B5 added 3 routes (universe Drive watch GET/POST + sync): 49 → 52.
    assert len(api_routes) == 52, f"expected 52 /api routes, found {len(api_routes)}"
    # sanity: the load-bearing endpoints are present
    paths = {getattr(r, "path", "") for r in api_routes}
    for required in ("/api/ask", "/api/upload", "/api/sync", "/api/review",
                     "/api/search", "/api/observability/pipeline", "/api/traces/{trace_id}",
                     "/api/returns", "/api/funds", "/api/funds/{fund_id}",
                     "/api/conversations", "/api/universe", "/api/universe/{dataset_id}",
                     "/api/universe/watch", "/api/universe/sync",
                     "/api/memories", "/api/benchmarks", "/api/mandates",
                     "/api/universe/{dataset_id}/metrics",
                     "/api/universe/{dataset_id}/funds/{fund_id}/series",
                     "/api/mandates/{mandate_id}/memo", "/api/memos",
                     "/api/memos/{memo_id}", "/api/memos/{memo_id}/markdown"):
        assert required in paths, f"missing route {required}"


def test_all_wire_modules_import() -> None:
    """Every module in WIRE_MODULES imports cleanly (container.wire would import them)."""
    for module_path in WIRE_MODULES:
        importlib.import_module(module_path)


def test_worker_ingestion_kwargs_match_signature() -> None:
    """worker.py's IngestionService(...) kwargs == IngestionService.__init__ params."""
    sig = inspect.signature(IngestionService.__init__)
    init_params = [p for p in sig.parameters if p != "self"]

    src = (_BACKEND / "app" / "worker.py").read_text()
    tree = ast.parse(src)
    worker_kwargs = None
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "IngestionService"
        ):
            worker_kwargs = [kw.arg for kw in node.keywords]
    assert worker_kwargs is not None, "could not find IngestionService(...) call in worker.py"

    unknown = [k for k in worker_kwargs if k not in init_params]
    missing_required = [
        p for p in init_params
        if sig.parameters[p].default is inspect.Parameter.empty and p not in worker_kwargs
    ]
    assert not unknown, f"worker passes kwargs not in __init__: {unknown}"
    assert not missing_required, f"worker omits required params: {missing_required}"


def test_process_document_task_registered() -> None:
    """importing the tasks module registers process_document on the procrastinate app."""
    tasks = importlib.import_module("app.features.pipeline.tasks")
    assert "process_document" in tasks.task_app.tasks
    # the enqueue helper defers that exact task
    assert tasks.process_document_task.name == "process_document"


def test_evals_cli_uses_real_container() -> None:
    """Documenting the eval-CLI constraint: `python -m app.features.evals` constructs a
    real Container() (real OpenAI client), so it can't run offline — the e2e eval test
    drives EvalRunner with FakeLLM instead. Asserted structurally here (no network)."""
    main_mod = importlib.import_module("app.features.evals.__main__")
    src = inspect.getsource(main_mod.main)
    assert "Container()" in src, "evals CLI is expected to build a real Container()"
