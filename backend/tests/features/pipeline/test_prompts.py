"""Prompt registry: keys present, versions stable + distinct, conventions encoded."""
from __future__ import annotations

import hashlib

import pytest

from app.features.pipeline.prompts import PROMPTS, prompt_version


def test_all_keys_present():
    assert set(PROMPTS) == {"classify", "identity", "grid", "stats", "er_selection"}


def test_prompt_version_is_sha256_prefix():
    for name, text in PROMPTS.items():
        expected = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        assert prompt_version(name) == expected
        assert len(prompt_version(name)) == 12


def test_versions_distinct_per_prompt():
    versions = {name: prompt_version(name) for name in PROMPTS}
    assert len(set(versions.values())) == len(PROMPTS)


def test_unknown_prompt_raises():
    with pytest.raises(KeyError):
        prompt_version("does_not_exist")


def test_grid_prompt_encodes_conventions():
    grid = PROMPTS["grid"].lower()
    # transcribe-then-extract: markdown + structure narration FIRST
    assert "markdown_transcription" in grid
    assert "structure_note" in grid
    assert "transcribe first" in grid
    # the four hard conventions
    assert "parenthes" in grid and "negative" in grid  # parentheses = negative
    assert "footnote" in grid  # footnote markers not part of the number
    assert "estimate" in grid  # is_estimate
    assert "ytd is its own column" in grid  # YTD never month 12
    assert "null" in grid and "never 0" in grid  # missing = null never 0
    assert "decimal fraction" in grid  # 1.24% -> 0.0124
    assert "source_quote" in grid  # exact cell text
