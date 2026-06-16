"""Ingestion HTTP routes (mounted under ``/api`` by app assembly).

Dependencies are resolved from the DI container held on ``request.app.state.container``
(set by ``app.api.create_app`` in production and by the test ``make_client`` helper).
The :class:`IngestionService` is composed per-request from the container's providers so
routes stay thin and tests override individual providers. OAuth ``state`` is a signed
random token kept in an in-module TTL dict and verified on callback.
"""
from __future__ import annotations

import secrets
import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from starlette.responses import RedirectResponse

from app.core.errors import InvalidInputError
from app.core.settings import Settings
from app.features.ingestion.read_models import (
    ConnectionStatus,
    DisconnectResponse,
    DocumentListResponse,
)
from app.features.ingestion.service import IngestionService

router = APIRouter(tags=["ingestion"])

_STATE_TTL_SECONDS = 600
# In-module store: state-token -> expiry epoch seconds. Single-process demo.
_OAUTH_STATE: dict[str, float] = {}


def _put_state() -> str:
    token = secrets.token_urlsafe(24)
    _OAUTH_STATE[token] = time.time() + _STATE_TTL_SECONDS
    return token


def _check_state(token: str) -> bool:
    expiry = _OAUTH_STATE.pop(token, None)
    now = time.time()
    # Opportunistically drop expired entries to keep the dict bounded.
    for key, exp in list(_OAUTH_STATE.items()):
        if exp < now:
            _OAUTH_STATE.pop(key, None)
    return expiry is not None and expiry >= now


def get_service(request: Request) -> IngestionService:
    """Build an :class:`IngestionService` from the container on ``app.state``."""
    container = request.app.state.container
    return IngestionService(
        session_factory=container.session_factory(),
        drive=container.drive(),
        blobs=container.blobs(),
        clock=container.clock(),
        settings=container.settings(),
    )


def get_settings_dep(request: Request) -> Settings:
    container = request.app.state.container
    settings: Settings = container.settings()
    return settings


ServiceDep = Annotated[IngestionService, Depends(get_service)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


@router.get("/google/connect")
async def google_connect(service: ServiceDep) -> RedirectResponse:
    # The browser navigates here directly (a plain <a href>); 302 to Google's consent screen.
    return RedirectResponse(url=service.connect_url(_put_state()), status_code=302)


@router.get("/google/callback")
async def google_callback(
    state: str,
    service: ServiceDep,
    settings: SettingsDep,
    code: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Google's OAuth redirect target.

    On consent Google sends ``?code=...&state=...``; on a user-denied consent (or any OAuth
    error) it sends ``?error=access_denied&state=...`` with NO ``code``. ``code`` is therefore
    optional and we accept ``error``: a missing code (denial/error) redirects gracefully to the
    documents page with ``?drive=cancelled`` instead of returning a 422. The happy path and the
    single-use state check are unchanged — an invalid/forged state is still rejected.
    """
    if not _check_state(state):
        raise InvalidInputError("invalid_oauth_state")
    if code is None:
        # User denied consent (or Google returned an error): no token to exchange. Bounce back
        # to the app with a cancelled marker so the UI can show "connection cancelled".
        return RedirectResponse(
            url=f"{settings.web_origin}/documents?drive=cancelled", status_code=302
        )
    await service.handle_callback(code)
    return RedirectResponse(url=f"{settings.web_origin}/documents?connected=1", status_code=302)


@router.get("/google/folders")
async def google_folders(service: ServiceDep) -> dict[str, list[dict[str, str]]]:
    return {"folders": await service.list_drive_folders()}


@router.post("/google/folder")
async def set_folder(
    service: ServiceDep, folder_id: Annotated[str, Form()], name: Annotated[str, Form()]
) -> dict[str, str]:
    await service.set_watch_folder(folder_id, name)
    return {"folder_id": folder_id, "name": name}


@router.post("/google/disconnect")
async def google_disconnect(service: ServiceDep) -> DisconnectResponse:
    """Disconnect Google Drive so the owner can switch Google accounts.

    Best-effort revokes the OAuth grant at Google, then deletes the stored connection +
    refresh token. Idempotent: with no connection it is a clean no-op that still returns 200
    ``{"status": "disconnected"}`` (the end state already holds — nothing to 404 on). Ingested
    documents and extracted data are NOT deleted; only the connection/token is removed.
    """
    await service.disconnect()
    return DisconnectResponse(status="disconnected")


@router.get("/connections", response_model=ConnectionStatus)
async def connections(service: ServiceDep) -> dict[str, Any]:
    return await service.connections_summary()


@router.post("/sync")
async def sync_now(service: ServiceDep) -> dict[str, int]:
    report = await service.sync_once()
    return {"new": report.new, "updated": report.updated, "removed": report.removed,
            "skipped": report.skipped}


@router.post("/upload")
async def upload(service: ServiceDep, file: Annotated[UploadFile, File()]) -> dict[str, str]:
    data = await file.read()
    mime = file.content_type or "application/octet-stream"
    doc_id = await service.upload(data=data, name=file.filename or "upload", mime=mime)
    return {"document_id": str(doc_id)}


@router.get("/documents", response_model=DocumentListResponse)
async def list_documents(
    service: ServiceDep,
    status: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    return await service.list_documents(status=status, q=q, limit=limit, offset=offset)


@router.post("/documents/{document_id}/reprocess")
async def reprocess(document_id: uuid.UUID, service: ServiceDep) -> dict[str, str]:
    await service.reprocess(document_id)
    return {"document_id": str(document_id), "status": "downloaded"}


@router.get("/documents/{document_id}/blob")
async def get_blob(document_id: uuid.UUID, service: ServiceDep) -> Response:
    content, media_type, etag = await service.read_blob(document_id)
    headers = {"Cache-Control": "private"}
    if etag:
        headers["ETag"] = etag
    return Response(content=content, media_type=media_type, headers=headers)
