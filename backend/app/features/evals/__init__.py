"""Eval harness: type-aware field scoring against the golden manifest.

Comparators (pure) + runner (LLM extraction vs manifest truth, persisted to
``eval_runs`` / ``eval_results``) + routes + a ``python -m app.features.evals`` CLI
that runs the grid suite per model for the accuracy-vs-cost table.
"""
from __future__ import annotations
