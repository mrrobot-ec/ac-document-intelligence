"""``python -m app.features.evals`` — run the grid eval suite for one model.

Builds the real :class:`Container` (settings / llm / session_factory), runs the
:class:`EvalRunner`, and prints a single summary line plus the run id. Call it once
per model to assemble the accuracy-vs-cost table for the README/Evals tab:

    python -m app.features.evals --model gpt-5.4
    python -m app.features.evals --model gpt-5.4-mini --limit 10

``print`` is intentional here (this is the CLI's only job) — ``# noqa: T201`` keeps
ruff's no-print rule honest everywhere else. ``main`` is the argv/asyncio glue and
carries the lone ``pragma: no cover``; the parser and summary formatting below are
ordinary functions and are unit-tested.
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Any

from app.core.container import Container
from app.features.evals.routes import resolve_eval_paths
from app.features.evals.runner import EvalRunner


def build_parser() -> argparse.ArgumentParser:
    default_docs, default_manifest = resolve_eval_paths()
    parser = argparse.ArgumentParser(prog="python -m app.features.evals")
    parser.add_argument("--suite", default="grid")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--model", default=None, help="override settings.model_extract")
    parser.add_argument("--docs-dir", type=Path, default=default_docs)
    parser.add_argument("--manifest", type=Path, default=default_manifest)
    return parser


async def run_cli(args: argparse.Namespace, container: Container) -> tuple[str, dict[str, Any]]:
    """Run one eval with the given container, returning ``(run_id, summary)``."""
    from app.adapters.orm import EvalRun

    settings = container.settings()
    session_factory = container.session_factory()
    runner = EvalRunner(
        session_factory,
        container.llm(),
        settings,
        docs_dir=args.docs_dir,
        manifest_path=args.manifest,
    )
    run_id = await runner.run(suite=args.suite, limit=args.limit, model=args.model)
    async with session_factory() as session:
        run = await session.get(EvalRun, run_id)
        scores = dict(run.scores) if run else {}
        model = run.model if run else args.model
    return str(run_id), {"model": model, **scores}


def format_summary(run_id: str, summary: dict[str, Any]) -> str:
    """One-line, table-friendly digest of a completed eval run."""
    return (
        f"eval run {run_id} model={summary.get('model')} "
        f"docs={summary.get('n_docs')} fields={summary.get('n_fields')} "
        f"pass_rate={summary.get('pass_rate', 0.0):.3f} "
        f"cost_usd={summary.get('cost_usd', 0.0):.4f} "
        f"outcomes={summary.get('by_outcome', {})}"
    )


def main() -> None:  # pragma: no cover - argv / asyncio / real-container glue
    args = build_parser().parse_args()
    run_id, summary = asyncio.run(run_cli(args, Container()))
    print(format_summary(run_id, summary))  # noqa: T201


if __name__ == "__main__":  # pragma: no cover - module entrypoint
    main()
