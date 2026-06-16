"""Pydantic response models for the ingestion read API.

These are the typed OpenAPI surface for the ingestion ``GET`` endpoints: each route's
``@router.get(..., response_model=...)`` points here, so the frontend's generated client
gets real types instead of ``Record<string, unknown>`` (mirrors ``funds/read_models.py``).

Field names/types mirror the service dicts exactly — ``IngestionService._document_json``
(dates/UUIDs already serialised to ``str``), ``connections_summary`` (branch-only keys are
Optional with defaults so the disconnected branch validates), and ``list_documents``.
"""
from __future__ import annotations

from pydantic import BaseModel


class DocumentOut(BaseModel):
    """One document row — mirrors ``IngestionService._document_json``."""

    id: str
    name: str
    mime_type: str
    status: str
    doc_type: str | None
    source: str
    md5: str | None
    size_bytes: int | None
    error: str | None
    superseded_by: str | None
    created_at: str | None


class DocumentListResponse(BaseModel):
    """Paginated documents + per-status counts + filtered total — mirrors ``list_documents``.

    ``counts`` is the UNFILTERED per-status breakdown (the chips); ``total`` is the count of
    documents matching the active ``status``/``q`` filter (the pager uses this to be exact under
    a filter, like Returns/Funds).
    """

    documents: list[DocumentOut]
    counts: dict[str, int]
    total: int
    limit: int
    offset: int


class ConnectionStatus(BaseModel):
    """Connection summary — mirrors ``connections_summary`` (both branches).

    ``connected``/``status``/``documents`` are always present; the remaining keys appear
    only in the connected branch, so they are Optional with defaults.
    """

    connected: bool
    status: str
    documents: int
    watch_folder_id: str | None = None
    watch_folder_name: str | None = None
    granted_scopes: str | None = None


class DisconnectResponse(BaseModel):
    """The ``POST /google/disconnect`` result: a typed acknowledgement, not a bare dict.

    A one-field envelope (``status`` is always ``"disconnected"`` on success) so the endpoint
    has a named OpenAPI component the generated TS client can type against — mirroring the
    typed read-model convention (cf. ``memory.read_models.CorrectResponse``) rather than
    returning an untyped ``dict[str, str]``. Disconnect drops the Google connection/token
    only; the ingested documents and extracted data are kept (they are the product), so this
    response carries no document count — nothing about the documents changed.
    """

    status: str
