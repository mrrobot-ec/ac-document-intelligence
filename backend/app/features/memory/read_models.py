"""Pydantic schemas for the agent-memory feature: the read API surface AND the write-side
extraction schemas.

These are the typed OpenAPI surface (FastAPI infers ``response_model`` from each route's
return annotation), so the frontend's generated client gets real types — the convention set
by ``app.features.funds.read_models``. ``MemoryOut`` / ``MemoryListResponse`` are the
list/inspect surface (used by Task 4's routes); ``RecalledMemory`` is the lean shape recall
hands back to the agent (just what it needs to ground an answer). This module also hosts the
structured-output extraction schemas the write path fills from the LLM — ``ExtractedFact``
and its ``MemoryExtraction`` envelope.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class ExtractedFact(BaseModel):
    """One durable fact the LLM distilled from a conversation turn, ready to consolidate.

    The fill-from-LLM (extraction) side of memory, mirroring ``app.schemas.extraction``'s
    convention: every field documents its meaning via ``Field(description=...)`` so the
    structured-output prompt is self-describing. ``importance`` is a 1..10 ordinal (10 =
    mandate-critical); like ``ReturnCell.month`` ("1-12") the range is stated in prose rather
    than as a Pydantic bound — the model is steered by the prompt + description, and
    ``MemoryService.remember`` is the layer that enforces the contract at the write boundary
    (it clamps an out-of-band ``importance`` to [1,10]). ``subject`` / ``predicate`` are the
    dedup key parts the service normalizes (via ``memory_math.dedup_key``) before
    matching/storing.
    """

    subject: str = Field(description="normalized entity key the fact is about (e.g. 'aurelius global macro')")
    predicate: str = Field(description="short relation/attribute name (e.g. 'redemption_frequency')")
    fact_text: str = Field(description="the durable fact, stated as a self-contained sentence")
    importance: int = Field(
        description="1..10 ordinal; 10 = mandate-critical, 1 = incidental "
        "(MemoryService.remember clamps out-of-band values to [1,10] at write)"
    )


class MemoryExtraction(BaseModel):
    """The structured-output envelope for a single extraction call: zero or more facts.

    Empty ``facts`` is the expected (and common) result — most turns carry no durable fact
    worth remembering, so the prompt instructs the model to return an empty list rather than
    invent one.
    """

    facts: list[ExtractedFact]


class MemoryProvenance(BaseModel):
    """Where a memory came from — the message/claim it was distilled from.

    Both fields are nullable: manually-seeded or system memories have no source row. Mirrors
    the ``Memory`` ORM's ``source_message_id`` / ``source_claim_id`` columns, serialised as
    strings. Named ``MemoryProvenance`` (not ``Provenance``) to avoid colliding in the
    OpenAPI schema with ``app.features.funds.read_models.Provenance``, which has different
    fields; sharing the name would force FastAPI to emit mangled ``app__features__...``
    component names and churn the generated frontend client types.
    """

    source_message_id: str | None = None
    source_claim_id: str | None = None


class MemoryOut(BaseModel):
    """One memory row for the list/inspect UI — the full provenance-stamped surface.

    Deviation from the plan's narrower shape: this carries three extra audit columns —
    ``scope_id`` (the row's scope partition) plus ``superseded_by`` / ``supersede_reason`` —
    because the audit surface must show WHY a row was retired and WHICH row replaced it (a
    bare ``valid_to`` says "retired" but not "refined by <id>, reason refinement"). All three
    are nullable: ``scope_id`` is NULL for the global bucket, and ``superseded_by`` /
    ``supersede_reason`` are NULL for live rows (and for ``correct`` retirements, which set a
    reason but leave ``superseded_by`` NULL — a correction has no successor).
    """

    id: str
    scope_type: str
    scope_id: str | None
    mem_type: str
    fact_text: str
    subject: str | None
    predicate: str | None
    importance: int
    strength: int
    access_count: int
    created_at: str | None
    valid_to: str | None
    review_status: str
    superseded_by: str | None
    supersede_reason: str | None
    provenance: MemoryProvenance


class MemoryListResponse(BaseModel):
    """Paginated memory listing (``total`` is the unpaginated count)."""

    items: list[MemoryOut]
    total: int


class CorrectResponse(BaseModel):
    """The ``POST /memories/{id}/correct`` result: a typed acknowledgement, not a bare dict.

    A one-field envelope (``status`` is always ``"corrected"`` on success) so the endpoint has
    a named OpenAPI component the generated TS client can type against, mirroring the typed
    read-model convention rather than returning an untyped ``dict[str, str]``.
    """

    status: str


class RecalledMemory(BaseModel):
    """A memory surfaced by recall, with its cosine similarity to the query as ``score``.

    Intentionally lean (vs ``MemoryOut``): recall feeds the agent prompt, which only needs
    the fact, its subject, and a relevance signal — not the full provenance/temporal surface.
    """

    id: str
    fact_text: str
    subject: str | None
    score: float
