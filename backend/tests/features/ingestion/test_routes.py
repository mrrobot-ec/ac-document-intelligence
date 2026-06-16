"""Ingestion HTTP routes over httpx ASGITransport against a wired test container.

Uses the shared ``make_client`` helper (tests/features/conftest.py): builds a mini
FastAPI app mounting the ingestion router under /api, overrides container providers
with fakes/the test session factory, and drives it via ASGITransport.

Routes build the service with its default ``enqueue_document`` (procrastinate); we patch
``process_document_task.defer_async`` at that boundary so no queue/DB connection is made.
"""
from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.adapters import crypto
from app.adapters.drive import GoogleDriveClient
from app.adapters.orm import Document, GoogleConnection
from app.adapters.protocols import DriveAuthError, DriveFile, DriveFolder
from app.features.ingestion import routes as ingestion_routes
from app.features.pipeline import tasks as pipeline_tasks
from tests.fakes import FakeClock, FakeDrive, MemBlobStore

pytestmark = pytest.mark.asyncio(loop_scope="session")

_MODULE = "app.features.ingestion.routes"
_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


@pytest.fixture
def captured_jobs(monkeypatch) -> list[dict[str, object]]:
    """Patch the procrastinate defer boundary; collect deferred job kwargs."""
    jobs: list[dict[str, object]] = []

    async def _defer_async(**kwargs):
        jobs.append(kwargs)

    monkeypatch.setattr(pipeline_tasks.process_document_task, "defer_async", _defer_async)
    return jobs


def _overrides(session_factory, *, drive=None, blobs=None, settings=None) -> dict[str, object]:
    over: dict[str, object] = {"session_factory": session_factory, "clock": FakeClock(),
                               "drive": drive or FakeDrive(), "blobs": blobs or MemBlobStore()}
    if settings is not None:
        over["settings"] = settings
    return over


async def _seed_conn(seed, settings, *, folder="folder-1") -> GoogleConnection:
    conn = GoogleConnection(
        refresh_token_enc=crypto.encrypt_token("rt", settings.token_encryption_key),
        granted_scopes=_SCOPE, status="active", watch_folder_id=folder, watch_folder_name="W",
    )
    seed.add(conn)
    await seed.flush()
    return conn


# ── OAuth state helpers (pure, in-module TTL dict) ────────────────────────────────
async def test_state_roundtrip_and_single_use():
    token = ingestion_routes._put_state()
    assert ingestion_routes._check_state(token) is True
    # state is single-use: a second check fails
    assert ingestion_routes._check_state(token) is False


async def test_state_unknown_token_rejected():
    assert ingestion_routes._check_state("never-issued") is False


async def test_state_expired_entry_is_pruned():
    # Seed a stale entry, then a check should drop it from the dict (cleanup branch).
    ingestion_routes._OAUTH_STATE["stale"] = time.time() - 1
    fresh = ingestion_routes._put_state()
    assert ingestion_routes._check_state(fresh) is True
    assert "stale" not in ingestion_routes._OAUTH_STATE


# ── connect / callback ────────────────────────────────────────────────────────────
async def test_connect_redirects_to_google_consent(client_factory, session_factory, settings):
    # Real Drive client so the 302 Location is Google's actual consent URL (not the fake).
    drive = GoogleDriveClient(settings)
    try:
        async with client_factory(_MODULE, ingestion_routes.router,
                                  **_overrides(session_factory, drive=drive, settings=settings)) as client:
            resp = await client.get("/api/google/connect", follow_redirects=False)
    finally:
        await drive.close()
    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    q = parse_qs(urlparse(location).query)
    assert q["client_id"] == [settings.google_client_id]
    assert q["scope"] == ["https://www.googleapis.com/auth/drive.readonly"]
    assert q["access_type"] == ["offline"]
    assert q["prompt"] == ["consent"]
    assert q["state"] and q["state"][0]


async def test_callback_redirects_to_web_origin(
    client_factory, session_factory, seed, settings, fake_drive
):
    # Prime a valid state token by hitting /connect first (shares the in-module dict).
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=fake_drive, settings=settings)) as client:
        connect = await client.get("/api/google/connect", follow_redirects=False)
        state = parse_qs(urlparse(connect.headers["location"]).query)["state"][0]
        resp = await client.get(f"/api/google/callback?code=c1&state={state}",
                                follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{settings.web_origin}/documents?connected=1"
    conn = await seed.scalar(select(GoogleConnection))
    assert conn is not None and conn.status == "active"


async def test_callback_rejects_bad_state(client_factory, session_factory, settings, fake_drive):
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=fake_drive, settings=settings)) as client:
        resp = await client.get("/api/google/callback?code=c1&state=forged",
                                follow_redirects=False)
    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_input"


# ── folders / folder / connections / sync ─────────────────────────────────────────
async def test_folders_endpoint(client_factory, session_factory, seed, settings):
    await _seed_conn(seed, settings)
    drive = FakeDrive(folders=[DriveFolder("f1", "Reports")])
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        resp = await client.get("/api/google/folders")
    assert resp.status_code == 200
    assert resp.json() == {"folders": [{"folder_id": "f1", "name": "Reports"}]}


async def test_folders_drive_auth_error_maps_to_409_not_500(
    client_factory, session_factory, seed, settings
):
    # R5-F2 regression: a stale/expired token makes the drive client raise DriveAuthError on
    # the unwrapped folder-picker path. DriveAuthError is now an AppError (409 drive_auth_expired),
    # so the global handler returns a problem JSON the UI can render as "Reconnect" — NOT a 500.
    conn = await _seed_conn(seed, settings)
    drive = FakeDrive(fail_refresh=True)  # refresh() → DriveAuthError (invalid_grant)
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        resp = await client.get("/api/google/folders")
    assert resp.status_code == 409
    assert resp.json()["code"] == "drive_auth_expired"
    # the connection is marked stale (same discipline as sync_once on an auth failure)
    await seed.refresh(conn)
    assert conn.status == "stale"


async def test_callback_drive_auth_error_maps_to_409_not_500(
    client_factory, session_factory, settings
):
    # R5-F2 regression: a revoked grant on the OAuth callback (exchange_code → DriveAuthError)
    # must surface as a 409 problem, not an unhandled 500.
    class _RevokedDrive(FakeDrive):
        async def exchange_code(self, code: str):
            raise DriveAuthError("Google returned invalid_grant — token expired or revoked")

    drive = _RevokedDrive()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        connect = await client.get("/api/google/connect", follow_redirects=False)
        state = parse_qs(urlparse(connect.headers["location"]).query)["state"][0]
        resp = await client.get(f"/api/google/callback?code=c1&state={state}",
                                follow_redirects=False)
    assert resp.status_code == 409
    assert resp.json()["code"] == "drive_auth_expired"


async def test_callback_user_denied_consent_redirects_not_422(
    client_factory, session_factory, settings, fake_drive
):
    # R4-F5: Google bounces a denial as ?error=access_denied&state=... with NO code. The callback
    # must redirect gracefully to the documents page (drive=cancelled), not 422 on a missing code.
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=fake_drive, settings=settings)) as client:
        connect = await client.get("/api/google/connect", follow_redirects=False)
        state = parse_qs(urlparse(connect.headers["location"]).query)["state"][0]
        resp = await client.get(f"/api/google/callback?error=access_denied&state={state}",
                                follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{settings.web_origin}/documents?drive=cancelled"
    # No token exchange happened (no code to exchange).
    assert fake_drive.calls == []


async def test_callback_missing_code_without_error_param_redirects(
    client_factory, session_factory, settings, fake_drive
):
    # A bare callback with neither code nor error (defensive) also cancels gracefully, not 422.
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=fake_drive, settings=settings)) as client:
        connect = await client.get("/api/google/connect", follow_redirects=False)
        state = parse_qs(urlparse(connect.headers["location"]).query)["state"][0]
        resp = await client.get(f"/api/google/callback?state={state}", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == f"{settings.web_origin}/documents?drive=cancelled"


async def test_callback_denial_with_forged_state_still_422(
    client_factory, session_factory, settings, fake_drive
):
    # Security unchanged: the single-use state check runs first, so a denial carrying a forged
    # state is still rejected (no graceful redirect for an unverified state).
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=fake_drive, settings=settings)) as client:
        resp = await client.get("/api/google/callback?error=access_denied&state=forged",
                                follow_redirects=False)
    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_input"


async def test_set_folder_endpoint(client_factory, session_factory, seed, settings):
    conn = await _seed_conn(seed, settings, folder=None)
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        resp = await client.post("/api/google/folder",
                                 data={"folder_id": "f9", "name": "Picked"})
    assert resp.status_code == 200
    await seed.refresh(conn)
    assert conn.watch_folder_id == "f9" and conn.watch_folder_name == "Picked"


async def test_connections_endpoint(client_factory, session_factory, seed, settings):
    await _seed_conn(seed, settings)
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        resp = await client.get("/api/connections")
    body = resp.json()
    assert body["connected"] is True and body["status"] == "active"


# ── disconnect ─────────────────────────────────────────────────────────────────────
async def test_disconnect_revokes_and_deletes_connection(
    client_factory, session_factory, seed, settings
):
    await _seed_conn(seed, settings)
    drive = FakeDrive()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        resp = await client.post("/api/google/disconnect")
    assert resp.status_code == 200
    assert resp.json() == {"status": "disconnected"}
    # the grant was revoked with the (decrypted) stored refresh token …
    assert drive.calls == ["revoke:rt"]
    # … and the connection row is gone.
    assert await seed.scalar(select(GoogleConnection)) is None


async def test_disconnect_swallows_revoke_failure_and_still_deletes(
    client_factory, session_factory, seed, settings
):
    # A dead/already-revoked token makes revoke raise; disconnect must still 200 + delete.
    await _seed_conn(seed, settings)
    drive = FakeDrive(fail_revoke=True)
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        resp = await client.post("/api/google/disconnect")
    assert resp.status_code == 200
    assert resp.json() == {"status": "disconnected"}
    assert drive.calls == ["revoke:rt"]  # revoke was attempted
    assert await seed.scalar(select(GoogleConnection)) is None


async def test_disconnect_with_no_connection_is_idempotent_200(
    client_factory, session_factory, settings
):
    # No connection row at all → still 200 {"status": "disconnected"}; revoke not attempted.
    drive = FakeDrive()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        resp = await client.post("/api/google/disconnect")
    assert resp.status_code == 200
    assert resp.json() == {"status": "disconnected"}
    assert drive.calls == []


async def test_connections_reports_disconnected_after_disconnect(
    client_factory, session_factory, seed, settings
):
    await _seed_conn(seed, settings)
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        await client.post("/api/google/disconnect")
        resp = await client.get("/api/connections")
    assert resp.json()["connected"] is False


async def test_sync_endpoint(client_factory, session_factory, seed, settings, captured_jobs):
    await _seed_conn(seed, settings)
    drive = FakeDrive(
        files={"folder-1": [DriveFile("d1", "f.pdf", "application/pdf", "m1", 5,
                                      datetime(2026, 6, 1, tzinfo=UTC))]},
        blobs={"d1": b"%PDF"},
    )
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, drive=drive, settings=settings)) as client:
        resp = await client.post("/api/sync")
    assert resp.status_code == 200
    assert resp.json()["new"] == 1
    assert len(captured_jobs) == 1


# ── upload / documents / reprocess / blob ─────────────────────────────────────────
async def test_upload_endpoint(client_factory, session_factory, seed, settings, captured_jobs):
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        resp = await client.post("/api/upload",
                                 files={"file": ("f.pdf", b"%PDF body", "application/pdf")})
    assert resp.status_code == 200
    doc_id = resp.json()["document_id"]
    doc = await seed.get(Document, uuid.UUID(doc_id))
    assert doc is not None and doc.source == "upload"
    assert captured_jobs == [{"document_id": doc_id}]


async def test_list_documents_filters_and_counts(client_factory, session_factory, seed, settings):
    seed.add_all([
        Document(name="atlas.pdf", mime_type="application/pdf", source="upload", status="ready"),
        Document(name="brava.pdf", mime_type="application/pdf", source="upload",
                 status="needs_review"),
        Document(name="other.csv", mime_type="text/csv", source="upload", status="ready"),
    ])
    await seed.flush()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        all_resp = await client.get("/api/documents")
        ready_resp = await client.get("/api/documents?status=ready")
        q_resp = await client.get("/api/documents?q=atlas")
        paged = await client.get("/api/documents?limit=1&offset=0")

    assert len(all_resp.json()["documents"]) == 3
    assert all_resp.json()["counts"]["ready"] == 2
    assert all(d["status"] == "ready" for d in ready_resp.json()["documents"])
    assert len(q_resp.json()["documents"]) == 1
    assert q_resp.json()["documents"][0]["name"] == "atlas.pdf"
    assert len(paged.json()["documents"]) == 1 and paged.json()["limit"] == 1

    # R7-F1: `total` honours the active filter (counts stays the unfiltered breakdown).
    assert all_resp.json()["total"] == 3                 # no filter → all rows
    assert ready_resp.json()["total"] == 2               # status=ready → only the 2 ready
    assert ready_resp.json()["counts"]["ready"] == 2     # chips unchanged (unfiltered)
    assert q_resp.json()["total"] == 1                   # q=atlas → only atlas matches
    assert paged.json()["total"] == 3                    # pagination doesn't shrink the total


async def test_reprocess_resets_status_and_enqueues(
    client_factory, session_factory, seed, settings, captured_jobs
):
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="error",
                   error="boom")
    seed.add(doc)
    await seed.flush()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        resp = await client.post(f"/api/documents/{doc.id}/reprocess")
    assert resp.status_code == 200
    await seed.refresh(doc)
    assert doc.status == "downloaded" and doc.error is None
    assert captured_jobs == [{"document_id": str(doc.id)}]


async def test_reprocess_unknown_document_404(client_factory, session_factory, settings):
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        resp = await client.post(f"/api/documents/{uuid.uuid4()}/reprocess")
    assert resp.status_code == 404


async def test_get_blob_returns_content_with_headers(
    client_factory, session_factory, seed, settings
):
    blobs = MemBlobStore()
    ref = blobs.save(b"%PDF blobdata")
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="ready",
                   blob_ref=ref, md5="etag123")
    seed.add(doc)
    await seed.flush()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, blobs=blobs, settings=settings)) as client:
        resp = await client.get(f"/api/documents/{doc.id}/blob")
    assert resp.status_code == 200
    assert resp.content == b"%PDF blobdata"
    assert resp.headers["etag"] == "etag123"
    assert resp.headers["cache-control"] == "private"
    assert resp.headers["content-type"] == "application/pdf"


async def test_get_blob_without_md5_omits_etag(
    client_factory, session_factory, seed, settings
):
    blobs = MemBlobStore()
    ref = blobs.save(b"%PDF noetag")
    doc = Document(name="x.pdf", mime_type="application/pdf", source="upload", status="ready",
                   blob_ref=ref, md5=None)
    seed.add(doc)
    await seed.flush()
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, blobs=blobs, settings=settings)) as client:
        resp = await client.get(f"/api/documents/{doc.id}/blob")
    assert resp.status_code == 200
    assert "etag" not in resp.headers


async def test_get_blob_unknown_404(client_factory, session_factory, settings):
    async with client_factory(_MODULE, ingestion_routes.router,
                              **_overrides(session_factory, settings=settings)) as client:
        resp = await client.get(f"/api/documents/{uuid.uuid4()}/blob")
    assert resp.status_code == 404
