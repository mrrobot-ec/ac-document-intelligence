"""Unit tests for the ``python -m app.features.evals`` CLI helpers.

``main`` itself (argv parsing + ``asyncio.run`` + ``print`` against the *real*
Container) is pragma'd glue; everything it composes — the parser, the run driver,
and the summary formatter — is exercised here.
"""
from __future__ import annotations

import argparse
import json

import pytest
from dependency_injector import providers

from app.adapters.orm import EvalRun
from app.core.container import Container
from app.features.evals.__main__ import build_parser, format_summary, run_cli
from app.schemas.extraction import ReturnCell, ReturnsGrid


def test_build_parser_defaults():
    parser = build_parser()
    args = parser.parse_args([])
    assert args.suite == "grid"
    assert args.limit is None
    assert args.model is None
    assert args.docs_dir.name == "pdfs"
    assert args.manifest.name == "manifest.json"


def test_build_parser_overrides():
    parser = build_parser()
    args = parser.parse_args(["--suite", "grid", "--limit", "5", "--model", "gpt-x",
                              "--docs-dir", "/tmp/d", "--manifest", "/tmp/m.json"])
    assert args.limit == 5
    assert args.model == "gpt-x"
    assert str(args.docs_dir) == "/tmp/d"
    assert str(args.manifest) == "/tmp/m.json"


def test_format_summary_line():
    line = format_summary("abc", {"model": "gpt-x", "n_docs": 2, "n_fields": 10,
                                  "pass_rate": 0.9, "cost_usd": 0.0123,
                                  "by_outcome": {"correct": 9, "wrong": 1}})
    assert "eval run abc" in line
    assert "model=gpt-x" in line
    assert "pass_rate=0.900" in line
    assert "cost_usd=0.0123" in line
    assert "outcomes=" in line


def test_format_summary_handles_missing_keys():
    line = format_summary("xyz", {})
    assert "pass_rate=0.000" in line
    assert "cost_usd=0.0000" in line
    assert "outcomes={}" in line


@pytest.mark.asyncio(loop_scope="session")
async def test_run_cli_executes_against_test_container(seed, session_factory, fake_llm, settings,
                                                       tmp_path):
    docs_dir = tmp_path / "pdfs"
    docs_dir.mkdir()
    (docs_dir / "f.pdf").write_bytes(b"%PDF-1.4 fake")
    manifest = {"documents": [{"file": "f.pdf", "type": "factsheet", "fund": "F",
                               "displayed_cells": {"2026-05": 0.01}, "ytd_by_year": {}}]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    fake_llm.queue(ReturnsGrid(table_present=True, structure_note="x", markdown_transcription="x",
                               cells=[ReturnCell(year=2026, month=5, value=0.01)], ytd=[]))

    container = Container()
    container.session_factory.override(providers.Object(session_factory))
    container.llm.override(providers.Object(fake_llm))
    container.settings.override(providers.Object(settings))

    args = argparse.Namespace(suite="grid", limit=None, model="gpt-cli",
                              docs_dir=docs_dir, manifest=manifest_path)
    run_id, summary = await run_cli(args, container)

    assert summary["model"] == "gpt-cli"
    assert summary["pass_rate"] == pytest.approx(1.0)
    line = format_summary(run_id, summary)
    assert "model=gpt-cli" in line
    # the run is actually persisted
    import uuid
    run = await seed.get(EvalRun, uuid.UUID(run_id))
    assert run is not None
