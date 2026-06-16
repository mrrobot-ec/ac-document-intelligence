"""Universe HTTP surface. Thin controllers; same ``app.state.container`` resolution as funds,
plus container-resolved service deps for the LLM/blobs paths."""
from __future__ import annotations

import uuid
from typing import Annotated, cast

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.protocols import BlobStore, Clock, DriveClient, LLMClient
from app.core.settings import Settings
from app.features.universe.read_models import (
    ConfirmMappingBody,
    DatasetDetail,
    DatasetFunds,
    DatasetList,
    UniverseSyncResult,
    UniverseWatchStatus,
)
from app.features.universe.service import UniverseService
from app.features.universe.tasks import enqueue_dataset

router = APIRouter(tags=["universe"])


def get_service(request: Request) -> UniverseService:
    c = request.app.state.container
    return UniverseService(
        session_factory=cast("async_sessionmaker[AsyncSession]", c.session_factory()),
        llm=cast("LLMClient", c.llm()),
        blobs=cast("BlobStore", c.blobs()),
        clock=cast("Clock", c.clock()),
        # Drive + settings power the Option-B CSV-folder auto-ingestion (shared connection).
        drive=cast("DriveClient", c.drive()),
        settings=cast("Settings", c.settings()),
    )


@router.post("/universe", status_code=202)
async def upload_universe(
    file: UploadFile = File(...),
    svc: UniverseService = Depends(get_service),
) -> dict[str, str]:
    data = await file.read()
    ds_id = await svc.create_from_upload(data=data, name=file.filename or "universe.csv")
    await enqueue_dataset(ds_id)
    return {"dataset_id": str(ds_id), "status": "received"}


@router.get("/universe")
async def list_datasets(svc: UniverseService = Depends(get_service)) -> DatasetList:
    return await svc.list_datasets()


# ── Drive watch (Option B CSV folder on the shared Google connection) ──────────────
# Declared before ``/universe/{dataset_id}`` so the literal paths win over the UUID param.
# The folder PICKER reuses the existing connection-level ``GET /api/google/folders`` (it is
# workspace-agnostic) — there is intentionally no duplicate folder-list endpoint here.
@router.get("/universe/watch")
async def get_universe_watch(svc: UniverseService = Depends(get_service)) -> UniverseWatchStatus:
    return await svc.get_universe_watch()


@router.post("/universe/watch")
async def set_universe_watch(
    folder_id: Annotated[str, Form()], name: Annotated[str, Form()],
    svc: UniverseService = Depends(get_service),
) -> dict[str, str]:
    await svc.set_universe_watch(folder_id, name)
    return {"folder_id": folder_id, "name": name}


@router.post("/universe/sync", status_code=202)
async def sync_universe(svc: UniverseService = Depends(get_service)) -> UniverseSyncResult:
    report = await svc.sync_universe_once()
    return UniverseSyncResult(created=report.created, superseded=report.superseded,
                              skipped=report.skipped)


@router.get("/universe/{dataset_id}")
async def get_dataset(dataset_id: uuid.UUID,
                      svc: UniverseService = Depends(get_service)) -> DatasetDetail:
    return await svc.get_dataset(dataset_id)


@router.post("/universe/{dataset_id}/mapping")
async def confirm_mapping(dataset_id: uuid.UUID, body: ConfirmMappingBody,
                          svc: UniverseService = Depends(get_service)) -> dict[str, str]:
    await svc.confirm_mapping(dataset_id, body.mapping, unit_overrides=body.unit_overrides)
    return {"dataset_id": str(dataset_id), "status": "revalidating"}


@router.get("/universe/{dataset_id}/funds")
async def dataset_funds(dataset_id: uuid.UUID,
                        svc: UniverseService = Depends(get_service)) -> DatasetFunds:
    return await svc.dataset_funds(dataset_id)
