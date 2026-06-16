"""Pure-function tests for the runner's manifest loading + prompt sourcing (no DB)."""
from __future__ import annotations

import builtins
import json
from pathlib import Path

from app.features.evals import routes as routes_mod
from app.features.evals import runner as runner_mod
from app.features.evals.routes import resolve_eval_paths
from app.features.evals.runner import load_factsheets


def _write_manifest(tmp_path: Path) -> Path:
    manifest = {
        "documents": [
            {"file": "fund_a_2026-05.pdf", "type": "factsheet", "fund": "Fund A",
             "displayed_cells": {"2026-05": -0.02}, "ytd_by_year": {"2026": -0.02}},
            {"file": "stmt.pdf", "type": "statement", "fund": "Fund A", "period": "2026-05"},
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path


def test_load_factsheets_filters_and_limits(tmp_path):
    manifest_path = _write_manifest(tmp_path)
    all_fs = load_factsheets(manifest_path)
    assert len(all_fs) == 1                       # the statement is filtered out
    assert all_fs[0].file == "fund_a_2026-05.pdf"
    assert all_fs[0].document_id is None
    assert load_factsheets(manifest_path, limit=0) == []


def test_load_factsheets_missing_keys_default_empty(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"documents": [{"file": "x.pdf", "type": "factsheet"}]}))
    fs = load_factsheets(path)
    assert fs[0].displayed_cells == {} and fs[0].ytd_by_year == {} and fs[0].fund == ""


def test_load_factsheets_no_documents_key(tmp_path):
    path = tmp_path / "empty.json"
    path.write_text(json.dumps({"managers": []}))
    assert load_factsheets(path) == []


def test_grid_prompt_uses_pipeline_when_present():
    text, version = runner_mod._grid_prompt_and_version()
    # The pipeline registry is present in-repo → non-fallback text/version.
    assert text != runner_mod._FALLBACK_GRID_PROMPT
    assert version != runner_mod._FALLBACK_VERSION
    assert len(version) == 12   # sha256[:12] from the pipeline's prompt_version


def test_grid_prompt_falls_back_when_pipeline_missing(monkeypatch):
    real_import = builtins.__import__

    def _blocked(name, *args, **kwargs):
        if name == "app.features.pipeline.prompts":
            raise ImportError("simulated: pipeline not present")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked)
    text, version = runner_mod._grid_prompt_and_version()
    assert text == runner_mod._FALLBACK_GRID_PROMPT
    assert version == runner_mod._FALLBACK_VERSION


# ── path resolution (routes helper, pure) ─────────────────────────────────────
def test_resolve_eval_paths_env_override(monkeypatch):
    monkeypatch.setenv("DOCS_DIR", "/tmp/d")
    monkeypatch.setenv("MANIFEST_PATH", "/tmp/m.json")
    docs, manifest = resolve_eval_paths()
    assert docs == Path("/tmp/d")
    assert manifest == Path("/tmp/m.json")


def test_resolve_eval_paths_finds_sample_data(monkeypatch):
    monkeypatch.delenv("DOCS_DIR", raising=False)
    monkeypatch.delenv("MANIFEST_PATH", raising=False)
    docs, manifest = resolve_eval_paths()
    # walks up to the repo's bundled sample-data/generated
    assert docs.name == "pdfs"
    assert manifest.name == "manifest.json"
    assert manifest.exists()


def test_find_generated_dir_fallback_when_absent(monkeypatch):
    # Force every candidate to "not exist" so the upward walk exhausts and the
    # repo-root-relative fallback is returned.
    monkeypatch.delenv("DOCS_DIR", raising=False)
    monkeypatch.delenv("MANIFEST_PATH", raising=False)
    monkeypatch.setattr(routes_mod.Path, "exists", lambda self: False)
    docs, manifest = resolve_eval_paths()
    assert docs.name == "pdfs"
    assert manifest.name == "manifest.json"
    assert docs.parent.name == "generated"   # the .../sample-data/generated guess
