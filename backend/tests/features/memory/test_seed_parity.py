"""Drift guards pinning ``tools.seed_demo``'s demo-memory seeding to the app's real contracts.

Pure, DB-free, sync checks (``tools/`` is outside the coverage gate, so these add no coverage
burden). They pin two parities the seed quietly relies on:

* ``_embed_local`` must stay byte-identical to ``FakeLLM.embed`` (it replicates those lines
  rather than importing ``tests`` — see ``_embed_local``'s docstring) and produce ``EMBED_DIM``
  floats, so a seeded memory's vector matches what tests would compute.
* every ``DEMO_MEMORY_SPECS`` subject/predicate must be a FIXPOINT of ``dedup_key`` normalization
  — i.e. already lowercase/stripped — so ``_seed_memories`` running them through the real
  ``dedup_key`` (as ``MemoryService.remember`` does) stores them verbatim and the demo rows stay
  indistinguishable from Ask-written ones.
"""
from __future__ import annotations

import asyncio

from app.adapters.orm import EMBED_DIM
from app.core.settings import SINGLE_TENANT_USER_ID
from app.domain.memory_math import dedup_key
from tests.fakes import FakeLLM
from tools.seed_demo import DEMO_MEMORY_SPECS, DEMO_USER_ID, _embed_local


def test_embed_local_matches_fake_llm_embed() -> None:
    """Seed's local embedding equals FakeLLM.embed for the same text (called as production does)."""
    sample = "Aurelius reports NAV with a ~15-day lag."
    # FakeLLM.embed is async and batched; invoke it the way callers do — one text, take [0].
    expected = asyncio.run(FakeLLM().embed([sample]))[0]
    assert _embed_local(sample) == expected
    assert len(_embed_local(sample)) == EMBED_DIM


def test_demo_memory_spec_keys_are_dedup_fixpoints() -> None:
    """Each authored subject/predicate already equals its normalized form (dedup_key idempotent)."""
    for subject, predicate, _fact_text, _importance in DEMO_MEMORY_SPECS:
        _, _, norm_subject, norm_predicate = dedup_key("user", None, subject, predicate)
        assert norm_subject == subject, f"subject {subject!r} is not pre-normalized"
        assert norm_predicate == predicate, f"predicate {predicate!r} is not pre-normalized"


def test_seed_user_id_is_the_app_single_tenant_constant() -> None:
    """The seed's DEMO_USER_ID is sourced from the app's SINGLE_TENANT_USER_ID, not a duplicated
    literal (X4) — so seeded user-scope memories land under the SAME id AskService unions into
    recall, and the demo cross-conversation alias actually reaches the agent."""
    assert DEMO_USER_ID is SINGLE_TENANT_USER_ID
