"""IngestionService behaviour against real Postgres (rolled-back per test).

Drive is faked (FakeDrive), blobs in-memory, enqueue is a recording stub so we assert
documents are handed to the pipeline without touching procrastinate.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.adapters import crypto
from app.adapters.orm import Document, GoogleConnection, PipelineEvent
from app.adapters.protocols import DriveAuthError, DriveFile, DriveFolder, TokenBundle
from app.core.errors import InvalidInputError
from app.features.ingestion.service import IngestionService, SyncReport, _bump
from tests.fakes import FakeClock, FakeDrive, MemBlobStore

pytestmark = pytest.mark.asyncio(loop_scope="session")

_FOLDER = "folder-1"
_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


class _RecordingEnqueue:
    """Captures every document id handed to the pipeline."""

    def __init__(self) -> None:
        self.ids: list[uuid.UUID] = []

    async def __call__(self, document_id: uuid.UUID) -> None:
        self.ids.append(document_id)


def _service(session_factory, drive: FakeDrive, blobs: MemBlobStore, settings, enqueue=None):
    return IngestionService(
        session_factory=session_factory, drive=drive, blobs=blobs, clock=FakeClock(),
        settings=settings, enqueue=enqueue or _RecordingEnqueue(),
    )


def _drive_file(file_id: str, *, md5: str = "m1", mime: str = "application/pdf",
                name: str = "f.pdf", size: int | None = 10) -> DriveFile:
    return DriveFile(file_id=file_id, name=name, mime_type=mime, md5=md5, size_bytes=size,
                     modified_at=datetime(2026, 6, 1, tzinfo=UTC))


async def _seed_active_connection(seed, settings, *, folder: str | None = _FOLDER) -> GoogleConnection:
    token_enc = crypto.encrypt_token("rt-stored", settings.token_encryption_key)
    conn = GoogleConnection(refresh_token_enc=token_enc, granted_scopes=_SCOPE, status="active",
                            watch_folder_id=folder, watch_folder_name="Watched")
    seed.add(conn)
    await seed.flush()
    return conn


# ── helpers ─────────────────────────────────────────────────────────────────────
async def test_bump_increments_named_counter():
    report = SyncReport()
    _bump(report, "new")
    _bump(report, "new")
    _bump(report, "skipped")
    assert (report.new, report.skipped, report.updated) == (2, 1, 0)


# ── OAuth callback ────────────────────────────────────────────────────────────────
async def test_callback_stores_encrypted_token_and_upserts(seed, session_factory, fake_drive, settings):
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    conn_id = await svc.handle_callback("code-123")

    conn = await seed.get(GoogleConnection, conn_id)
    assert conn is not None
    assert conn.status == "active"
    assert conn.granted_scopes == _SCOPE
    # token is encrypted at rest and decrypts back to FakeDrive's refresh token "rt-1"
    assert conn.refresh_token_enc != b"rt-1"
    assert crypto.decrypt_token(conn.refresh_token_enc, settings.token_encryption_key) == "rt-1"
    assert "exchange:code-123" in fake_drive.calls


async def test_callback_replaces_existing_connection_single_tenant(
    seed, session_factory, fake_drive, settings
):
    old = await _seed_active_connection(seed, settings, folder="old-folder")
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)

    new_id = await svc.handle_callback("code-xyz")

    assert new_id == old.id  # same single row, updated in place
    n = len(list(await seed.scalars(select(GoogleConnection))))
    assert n == 1


async def test_callback_rejects_missing_drive_scope(session_factory, settings):
    class _NoScopeDrive(FakeDrive):
        async def exchange_code(self, code: str) -> TokenBundle:
            return TokenBundle("at", "rt", datetime.now(UTC), "https://www.googleapis.com/auth/userinfo.email")

    svc = _service(session_factory, _NoScopeDrive(), MemBlobStore(), settings)
    with pytest.raises(InvalidInputError, match="drive_scope_not_granted"):
        await svc.handle_callback("code")


async def test_callback_rejects_missing_refresh_token(session_factory, settings):
    class _NoRefreshDrive(FakeDrive):
        async def exchange_code(self, code: str) -> TokenBundle:
            return TokenBundle("at", None, datetime.now(UTC), _SCOPE)

    svc = _service(session_factory, _NoRefreshDrive(), MemBlobStore(), settings)
    with pytest.raises(InvalidInputError, match="no_refresh_token"):
        await svc.handle_callback("code")


async def test_connect_url_delegates_to_drive(session_factory, fake_drive, settings):
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    assert svc.connect_url("state-abc") == "https://accounts.google.example/auth?state=state-abc"


# ── access token refresh / stale ──────────────────────────────────────────────────
async def test_get_access_token_refreshes(seed, session_factory, fake_drive, settings):
    conn = await _seed_active_connection(seed, settings)
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    token = await svc.get_access_token(seed, conn)
    assert token == "at-2"
    assert "refresh:rt-stored" in fake_drive.calls


async def test_get_access_token_marks_stale_on_auth_error(seed, session_factory, settings):
    drive = FakeDrive(fail_refresh=True)
    conn = await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    with pytest.raises(DriveAuthError):
        await svc.get_access_token(seed, conn)
    assert conn.status == "stale"


# ── folders ───────────────────────────────────────────────────────────────────────
async def test_list_drive_folders(seed, session_factory, settings):
    drive = FakeDrive(folders=[DriveFolder("f1", "Reports"), DriveFolder("f2", "Archive")])
    await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)
    folders = await svc.list_drive_folders()
    assert folders == [{"folder_id": "f1", "name": "Reports"},
                       {"folder_id": "f2", "name": "Archive"}]


async def test_list_drive_folders_requires_connection(session_factory, fake_drive, settings):
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    with pytest.raises(InvalidInputError, match="no_active_connection"):
        await svc.list_drive_folders()


async def test_list_drive_folders_auth_error_marks_stale_and_raises(seed, session_factory, settings):
    # R5-F2: a stale/expired token makes get_access_token raise DriveAuthError on the folder path.
    # list_drive_folders must COMMIT the stale marking (so the picker shows it) and re-raise the
    # DriveAuthError (now an AppError → 409), instead of rolling the stale flag back or 500-ing.
    drive = FakeDrive(fail_refresh=True)
    conn = await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)
    with pytest.raises(DriveAuthError) as ei:
        await svc.list_drive_folders()
    assert ei.value.status_code == 409 and ei.value.code == "drive_auth_expired"
    await seed.refresh(conn)
    assert conn.status == "stale"  # marking was committed, not rolled back


async def test_set_watch_folder(seed, session_factory, fake_drive, settings):
    conn = await _seed_active_connection(seed, settings, folder=None)
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    await svc.set_watch_folder("new-folder", "New Folder")
    await seed.refresh(conn)
    assert conn.watch_folder_id == "new-folder" and conn.watch_folder_name == "New Folder"


# ── disconnect ──────────────────────────────────────────────────────────────────
async def test_disconnect_revokes_with_stored_token_and_deletes_row(
    seed, session_factory, settings
):
    drive = FakeDrive()
    await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    await svc.disconnect()

    # revoked with the DECRYPTED stored refresh token, and the row is gone.
    assert drive.calls == ["revoke:rt-stored"]
    assert await seed.scalar(select(GoogleConnection)) is None


async def test_disconnect_swallows_revoke_failure_and_still_deletes(
    seed, session_factory, settings
):
    # A failing revoke (dead/already-revoked token) must not block deleting the local row.
    drive = FakeDrive(fail_revoke=True)
    await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    await svc.disconnect()  # does not raise

    assert drive.calls == ["revoke:rt-stored"]  # revoke was attempted
    assert await seed.scalar(select(GoogleConnection)) is None


async def test_disconnect_no_connection_is_noop(session_factory, settings):
    # Idempotent: nothing to revoke or delete; revoke is not called.
    drive = FakeDrive()
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    await svc.disconnect()  # does not raise

    assert drive.calls == []


# ── sync: new / skip / update-supersede / removed / stale ─────────────────────────
async def test_sync_no_connection_empty_report(session_factory, fake_drive, settings):
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    report = await svc.sync_once()
    assert report == SyncReport()


async def test_sync_no_watch_folder_empty_report(seed, session_factory, fake_drive, settings):
    await _seed_active_connection(seed, settings, folder=None)
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    assert await svc.sync_once() == SyncReport()


async def test_sync_creates_new_document_and_enqueues(seed, session_factory, settings):
    drive = FakeDrive(files={_FOLDER: [_drive_file("d1")]}, blobs={"d1": b"%PDF-1.4 fake"})
    await _seed_active_connection(seed, settings)
    enqueue = _RecordingEnqueue()
    svc = _service(session_factory, drive, MemBlobStore(), settings, enqueue=enqueue)

    report = await svc.sync_once()

    assert report.new == 1

    doc = await seed.scalar(select(Document).where(Document.drive_file_id == "d1"))
    assert doc is not None
    assert doc.status == "downloaded" and doc.source == "drive" and doc.md5 == "m1"
    assert doc.blob_ref and doc.blob_ref.endswith(".pdf")
    event = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == doc.id,
                                    PipelineEvent.stage == "download")
    )
    assert event is not None and event.status == "finished"
    assert enqueue.ids == [doc.id]


async def test_sync_skips_unchanged_md5(seed, session_factory, settings):
    drive = FakeDrive(files={_FOLDER: [_drive_file("d1", md5="same")]}, blobs={"d1": b"x"})
    conn = await _seed_active_connection(seed, settings)
    existing = Document(connection_id=conn.id, drive_file_id="d1", name="f.pdf",
                        mime_type="application/pdf", md5="same", source="drive",
                        blob_ref="mem://old", status="ready")
    seed.add(existing)
    await seed.flush()
    enqueue = _RecordingEnqueue()
    svc = _service(session_factory, drive, MemBlobStore(), settings, enqueue=enqueue)

    report = await svc.sync_once()

    assert report.skipped == 1 and report.new == 0 and report.updated == 0
    assert enqueue.ids == []


async def test_sync_updates_supersedes_on_md5_change(seed, session_factory, settings):
    drive = FakeDrive(files={_FOLDER: [_drive_file("d1", md5="new")]}, blobs={"d1": b"newbytes"})
    conn = await _seed_active_connection(seed, settings)
    old = Document(connection_id=conn.id, drive_file_id="d1", name="f.pdf",
                   mime_type="application/pdf", md5="old", source="drive",
                   blob_ref="mem://old", status="ready")
    seed.add(old)
    await seed.flush()
    enqueue = _RecordingEnqueue()
    svc = _service(session_factory, drive, MemBlobStore(), settings, enqueue=enqueue)

    report = await svc.sync_once()
    await seed.refresh(old)


    assert report.updated == 1
    new_doc = await seed.scalar(
        select(Document).where(Document.drive_file_id == "d1", Document.md5 == "new")
    )
    assert new_doc is not None
    assert old.superseded_by == new_doc.id
    assert old.status == "ready"  # old status unchanged
    assert enqueue.ids == [new_doc.id]


async def test_sync_md5_revert_a_b_a_does_not_violate_unique(seed, session_factory, settings):
    # R5-F1 regression: a Drive file whose content reverts md5 A→B→A must NOT collide with its
    # own superseded A row on the partial-unique index uq_documents_drive_md5 (the predicate now
    # excludes superseded/removed rows). Before the fix this raised UniqueViolationError and
    # aborted the whole sync_once. Drive reports a stable md5 here so each poll downloads only
    # when it changes; we mutate the single file's md5 between polls to simulate the revert.
    drive = FakeDrive(files={_FOLDER: [_drive_file("d1", md5="A")]}, blobs={"d1": b"A-bytes"})
    await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    r1 = await svc.sync_once()                              # A → new
    assert r1.new == 1
    drive.files[_FOLDER] = [_drive_file("d1", md5="B")]     # content changes A→B
    drive.blobs["d1"] = b"B-bytes"
    r2 = await svc.sync_once()                              # B → updated (A row superseded)
    assert r2.updated == 1
    drive.files[_FOLDER] = [_drive_file("d1", md5="A")]     # content reverts B→A
    drive.blobs["d1"] = b"A-bytes"
    r3 = await svc.sync_once()                              # A again → updated, NO UniqueViolation
    assert r3.updated == 1

    # All three rows persist; both A rows coexist — the first A is retired (superseded), the
    # second A is the live revision, and the B row is superseded too.
    a_rows = list(await seed.scalars(
        select(Document).where(Document.drive_file_id == "d1", Document.md5 == "A")
        .order_by(Document.created_at)
    ))
    assert len(a_rows) == 2
    assert a_rows[0].superseded_by is not None              # first A retired
    assert a_rows[1].superseded_by is None                  # latest A is the single live row
    live = list(await seed.scalars(
        select(Document).where(Document.drive_file_id == "d1", Document.superseded_by.is_(None))
    ))
    assert [d.md5 for d in live] == ["A"]                   # exactly one live row, on the revert


async def test_sync_marks_removed_when_file_vanishes(seed, session_factory, settings):
    drive = FakeDrive(files={_FOLDER: []}, blobs={})  # folder now empty
    conn = await _seed_active_connection(seed, settings)
    live = Document(connection_id=conn.id, drive_file_id="gone", name="f.pdf",
                    mime_type="application/pdf", md5="m", source="drive",
                    blob_ref="mem://x", status="ready")
    seed.add(live)
    await seed.flush()
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    report = await svc.sync_once()
    await seed.refresh(live)

    assert report.removed == 1
    assert live.status == "removed"

    event = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == live.id,
                                    PipelineEvent.stage == "remove")
    )
    assert event is not None


async def test_sync_skips_unaccepted_mime(seed, session_factory, settings):
    drive = FakeDrive(
        files={_FOLDER: [_drive_file("img", mime="image/png", name="logo.png")]},
        blobs={"img": b"png"},
    )
    await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)
    report = await svc.sync_once()
    assert report.skipped == 1 and report.new == 0


async def test_sync_stale_returns_report_and_marks_conn(seed, session_factory, settings):
    drive = FakeDrive(files={_FOLDER: [_drive_file("d1")]}, blobs={"d1": b"x"}, fail_refresh=True)
    conn = await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)

    report = await svc.sync_once()  # must survive the auth failure
    await seed.refresh(conn)

    assert report == SyncReport()  # empty, poller survives
    assert conn.status == "stale"


async def test_sync_accepts_eml_and_csv(seed, session_factory, settings):
    drive = FakeDrive(
        files={_FOLDER: [
            _drive_file("eml", mime="message/rfc822", name="est.eml"),
            _drive_file("csv", mime="text/csv", name="returns.csv"),
        ]},
        blobs={"eml": b"From: x", "csv": b"a,b"},
    )
    await _seed_active_connection(seed, settings)
    enqueue = _RecordingEnqueue()
    svc = _service(session_factory, drive, MemBlobStore(), settings, enqueue=enqueue)
    report = await svc.sync_once()
    assert report.new == 2 and len(enqueue.ids) == 2


async def test_sync_falls_back_to_computed_md5_and_size(seed, session_factory, settings):
    # Drive omitted md5 + size → service computes md5 and uses byte length.
    drive = FakeDrive(
        files={_FOLDER: [_drive_file("d1", md5=None, size=None)]}, blobs={"d1": b"payload"}
    )
    await _seed_active_connection(seed, settings)
    svc = _service(session_factory, drive, MemBlobStore(), settings)
    await svc.sync_once()

    doc = await seed.scalar(select(Document).where(Document.drive_file_id == "d1"))
    assert doc.md5 == hashlib.md5(b"payload").hexdigest()
    assert doc.size_bytes == len(b"payload")


# ── upload ─────────────────────────────────────────────────────────────────────────
async def test_upload_creates_document_and_enqueues(seed, session_factory, fake_drive, settings):
    enqueue = _RecordingEnqueue()
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings, enqueue=enqueue)

    doc_id = await svc.upload(data=b"%PDF upload", name="my.pdf", mime="application/pdf")

    doc = await seed.get(Document, doc_id)
    assert doc is not None
    assert doc.source == "upload" and doc.status == "downloaded"
    assert doc.blob_ref and doc.blob_ref.endswith(".pdf")

    assert doc.md5 == hashlib.md5(b"%PDF upload").hexdigest()
    assert doc.size_bytes == len(b"%PDF upload")

    event = await seed.scalar(
        select(PipelineEvent).where(PipelineEvent.document_id == doc_id)
    )
    assert event is not None and event.stage == "download"
    assert enqueue.ids == [doc_id]


# ── connections summary ───────────────────────────────────────────────────────────
async def test_connections_summary_disconnected(session_factory, fake_drive, settings):
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    summary = await svc.connections_summary()
    assert summary == {"connected": False, "status": "disconnected", "documents": 0}


async def test_connections_summary_connected(seed, session_factory, fake_drive, settings):
    await _seed_active_connection(seed, settings)
    seed.add(Document(name="x.pdf", mime_type="application/pdf", source="upload", status="ready"))
    await seed.flush()
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    summary = await svc.connections_summary()
    assert summary["connected"] is True
    assert summary["status"] == "active"
    assert summary["watch_folder_id"] == _FOLDER
    assert summary["documents"] == 1


# ── list / reprocess / read_blob ─────────────────────────────────────────────────
async def test_list_documents_filters_q_and_status(seed, session_factory, fake_drive, settings):
    seed.add_all([
        Document(name="atlas.pdf", mime_type="application/pdf", source="upload", status="ready"),
        Document(name="brava.pdf", mime_type="application/pdf", source="upload", status="error"),
    ])
    await seed.flush()
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)

    all_docs = await svc.list_documents(status=None, q=None, limit=50, offset=0)
    assert len(all_docs["documents"]) == 2
    assert all_docs["counts"] == {"ready": 1, "error": 1}
    assert all_docs["total"] == 2  # R7-F1: unfiltered total

    ready = await svc.list_documents(status="ready", q=None, limit=50, offset=0)
    assert len(ready["documents"]) == 1 and ready["documents"][0]["name"] == "atlas.pdf"
    assert ready["total"] == 1                       # R7-F1: total honours the status filter
    assert ready["counts"] == {"ready": 1, "error": 1}  # counts stays unfiltered (the chips)

    matched = await svc.list_documents(status=None, q="brava", limit=50, offset=0)
    assert len(matched["documents"]) == 1 and matched["documents"][0]["status"] == "error"
    assert matched["total"] == 1                     # R7-F1: total honours the q filter

    # pagination shrinks the page but not the filtered total
    paged = await svc.list_documents(status=None, q=None, limit=1, offset=0)
    assert len(paged["documents"]) == 1 and paged["total"] == 2


async def test_reprocess_resets_and_enqueues(seed, session_factory, fake_drive, settings):
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="error",
                   error="boom")
    seed.add(doc)
    await seed.flush()
    enqueue = _RecordingEnqueue()
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings, enqueue=enqueue)

    await svc.reprocess(doc.id)
    await seed.refresh(doc)

    assert doc.status == "downloaded" and doc.error is None
    assert enqueue.ids == [doc.id]


async def test_reprocess_unknown_raises_not_found(session_factory, fake_drive, settings):
    from app.core.errors import NotFoundError

    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    with pytest.raises(NotFoundError):
        await svc.reprocess(uuid.uuid4())


async def test_read_blob_returns_bytes_mime_md5(seed, session_factory, fake_drive, settings):
    blobs = MemBlobStore()
    ref = blobs.save(b"PDFDATA")
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="ready",
                   blob_ref=ref, md5="etag")
    seed.add(doc)
    await seed.flush()
    svc = _service(session_factory, fake_drive, blobs, settings)

    content, mime, etag = await svc.read_blob(doc.id)
    assert content == b"PDFDATA" and mime == "application/pdf" and etag == "etag"


async def test_read_blob_missing_raises_not_found(seed, session_factory, fake_drive, settings):
    from app.core.errors import NotFoundError

    # A doc with no blob_ref → not found.
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="discovered")
    seed.add(doc)
    await seed.flush()
    svc = _service(session_factory, fake_drive, MemBlobStore(), settings)
    with pytest.raises(NotFoundError):
        await svc.read_blob(doc.id)
    with pytest.raises(NotFoundError):
        await svc.read_blob(uuid.uuid4())
