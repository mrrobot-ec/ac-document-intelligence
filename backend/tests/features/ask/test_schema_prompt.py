"""build_schema_prompt renders enriched, LIVE schema context."""
from __future__ import annotations

import pytest

from app.adapters.orm import Document, Fund, FundFact
from app.features.ask.service import AskService

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_schema_prompt_with_live_hints(seed, session_factory, fake_llm, settings):
    doc = Document(name="d.pdf", mime_type="application/pdf", source="upload", status="ready")
    seed.add(doc)
    await seed.flush()
    fund = Fund(canonical_name="Atlas", strategy="Global Macro")
    seed.add(fund)
    await seed.flush()
    seed.add(FundFact(fund_id=fund.id, key="management_fee_pct", value_numeric=0.0175,
                      status="verified", source_document_id=doc.id))
    await seed.flush()

    service = AskService(session_factory, fake_llm, settings)
    async with session_factory() as s:
        prompt = await service.build_schema_prompt(s)

    # Live enum hints surfaced.
    assert "'Global Macro'" in prompt
    assert "'management_fee_pct'" in prompt
    # Structural rules present.
    assert "superseded_by IS NULL" in prompt
    assert "0.0124 == 1.24%" in prompt
    assert "month = 1 across all years" in prompt
    assert "surface ALL tied rows" in prompt
    # Exemplars present (a couple of the archetypes).
    assert "exp(sum(ln(1 + mr.return_decimal)))" in prompt
    assert "Best January return" in prompt
    # Live counts rendered.
    assert "1 funds" in prompt


async def test_schema_prompt_empty_db(seed, session_factory, fake_llm, settings):
    # No funds / facts seeded → the "(none yet)" fallbacks render.
    service = AskService(session_factory, fake_llm, settings)
    async with session_factory() as s:
        prompt = await service.build_schema_prompt(s)
    assert "(none yet)" in prompt
    assert "0 funds" in prompt
