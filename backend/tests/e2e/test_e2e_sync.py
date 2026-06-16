"""Step 6 — Drive sync path with a REAL DB + FakeDrive.

Done at BOTH levels and reported:
  (a) service-level ``IngestionService.sync_once`` (real DB, FakeDrive serving the
      genuine atlas PDF, a seeded GoogleConnection with an AES-GCM-encrypted refresh
      token + watch folder). Asserts a new Document appears + is enqueued, then drives
      the real pipeline on it.
  (b) the HTTP ``POST /api/sync`` route on the wired app, seeded the same way.

The enqueue seam is stubbed to call process_document inline (the worker isn't running).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.adapters import crypto
from app.adapters.orm import Document, GoogleConnection, MonthlyReturn
from app.adapters.protocols import DriveFile
from app.features.ingestion.service import IngestionService
from app.features.pipeline.service import PipelineService
from tests.e2e import helpers
from tests.fakes import FakeDrive, FakeLLM

pytestmark = pytest.mark.asyncio(loop_scope="session")

_FOLDER_ID = "folder-atlas"
_FILE_ID = "drivefile-atlas-2026-05"


async def _seed_connection(seed, settings) -> GoogleConnection:
    """A single active GoogleConnection with an encrypted refresh token + watch folder,
    encrypted exactly the way IngestionService.get_access_token will decrypt it."""
    token_enc = crypto.encrypt_token("rt-fake-refresh", settings.token_encryption_key)
    conn = GoogleConnection(
        refresh_token_enc=token_enc,
        granted_scopes="https://www.googleapis.com/auth/drive.readonly",
        status="active",
        watch_folder_id=_FOLDER_ID,
        watch_folder_name="Atlas Folder",
    )
    seed.add(conn)
    await seed.flush()
    return conn


def _drive_with_pdf() -> FakeDrive:
    pdf = helpers.pdf_bytes()
    drive = FakeDrive()
    drive.files[_FOLDER_ID] = [
        DriveFile(
            file_id=_FILE_ID,
            name=helpers.TARGET_FILE,
            mime_type="application/pdf",
            md5="md5-atlas-1",
            size_bytes=len(pdf),
            modified_at=datetime(2026, 5, 31, tzinfo=UTC),
        )
    ]
    drive.blobs[_FILE_ID] = pdf
    return drive


async def test_sync_once_service_level(e2e_app, seed, e2e_settings, fake_llm: FakeLLM):
    """(a) Service-level sync_once on the real DB + FakeDrive, then real pipeline."""
    container = e2e_app.state.container
    drive = _drive_with_pdf()
    await _seed_connection(seed, e2e_settings)

    enqueued: list[uuid.UUID] = []

    async def _enqueue(doc_id: uuid.UUID) -> None:
        enqueued.append(doc_id)

    ingestion = IngestionService(
        session_factory=container.session_factory(),
        drive=drive,
        blobs=container.blobs(),
        clock=container.clock(),
        settings=e2e_settings,
        enqueue=_enqueue,
    )

    report = await ingestion.sync_once()
    assert report.new == 1, f"one new doc expected, report={report}"
    assert report.skipped == 0
    assert len(enqueued) == 1, "the new drive doc must be enqueued"

    # A new drive-sourced Document landed at 'downloaded'.
    new_doc = (
        await seed.execute(select(Document).where(Document.drive_file_id == _FILE_ID))
    ).scalars().one()
    assert new_doc.id == enqueued[0]
    assert new_doc.source == "drive"
    assert new_doc.status == "downloaded"
    assert new_doc.connection_id is not None

    # Drive client was actually exercised (refresh + list + download).
    assert any(c.startswith("refresh:") for c in drive.calls)
    assert f"list:{_FOLDER_ID}" in drive.calls
    assert f"download:{_FILE_ID}" in drive.calls

    # Drive the real pipeline inline (what the worker's enqueue would have triggered).
    doc = helpers.load_manifest_doc()
    helpers.queue_factsheet(fake_llm, doc, votes=e2e_settings.grid_votes)
    pipeline = PipelineService(
        session_factory=container.session_factory(),
        llm=fake_llm,
        blobs=container.blobs(),
        settings=e2e_settings,
        clock=container.clock(),
    )
    await pipeline.process_document(new_doc.id)

    await seed.refresh(new_doc)
    assert new_doc.status == "ready"
    n_returns = len(
        (await seed.execute(select(MonthlyReturn).where(MonthlyReturn.source_document_id == new_doc.id)))
        .scalars()
        .all()
    )
    assert n_returns == helpers.expected_return_count(doc)

    # Idempotency: a second sync with the same md5 is a no-op (skipped, not duplicated).
    report2 = await ingestion.sync_once()
    assert report2.new == 0
    assert report2.skipped == 1


async def test_sync_via_http_route(e2e_app, e2e_client, seed, e2e_settings):
    """(b) The wired POST /api/sync route, seeded with a connection + folder.

    The route builds the IngestionService from the container, whose ``enqueue`` is the
    real procrastinate helper. To avoid needing an open queue connector, we stub the
    deferral at its source (process_document_task.defer_async) to a no-op recorder so
    the HTTP path runs end-to-end without a worker.
    """
    container = e2e_app.state.container
    drive = _drive_with_pdf()
    # Point the container's drive at the folder-loaded fake for this test.
    from dependency_injector import providers

    container.drive.override(providers.Object(drive))
    await _seed_connection(seed, e2e_settings)

    import app.features.pipeline.tasks as tasks

    deferred: list[str] = []
    original_defer = tasks.process_document_task.defer_async

    async def _fake_defer(**kwargs):
        deferred.append(kwargs.get("document_id"))

    tasks.process_document_task.defer_async = _fake_defer  # type: ignore[assignment]
    try:
        resp = await e2e_client.post("/api/sync")
    finally:
        tasks.process_document_task.defer_async = original_defer  # type: ignore[assignment]

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["new"] == 1, f"HTTP sync should report one new doc; got {body}"
    assert len(deferred) == 1, "route must defer the new document to the queue"

    new_doc = (
        await seed.execute(select(Document).where(Document.drive_file_id == _FILE_ID))
    ).scalars().one()
    assert str(new_doc.id) == deferred[0]
    assert new_doc.source == "drive"
