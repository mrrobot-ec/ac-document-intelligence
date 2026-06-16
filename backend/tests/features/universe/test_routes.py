"""Universe routes over ASGITransport; container overridden with fakes + test factory."""
from __future__ import annotations

import io
import uuid

import pytest

from app.api import create_app
from app.features.universe.routes import router
from tests.fakes import FakeClock, FakeDrive, FakeLLM, MemBlobStore
from tests.features.conftest import make_client
from tests.features.universe.seeding import seed_dataset, seed_universe_fund

pytestmark = pytest.mark.asyncio(loop_scope="session")

MODULE = "app.features.universe.routes"


def overrides(session_factory, llm: FakeLLM | None = None, *, drive=None, blobs=None,
              settings=None):
    over = {"session_factory": session_factory, "llm": llm or FakeLLM(),
            "blobs": blobs or MemBlobStore(), "clock": FakeClock(),
            "drive": drive or FakeDrive()}
    if settings is not None:
        over["settings"] = settings
    return over


async def test_upload_returns_202_and_lists(seed, session_factory, monkeypatch):
    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        # patch the procrastinate boundary so the real enqueue_dataset body runs (covered)
        deferred.append(kwargs)

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        up = await client.post("/api/universe", files={
            "file": ("u.csv", io.BytesIO(b"Fund Name,2024-01\nA,0.01\nB,0.02\n"), "text/csv")})
        assert up.status_code == 202
        ds_id = up.json()["dataset_id"]
        assert deferred == [{"dataset_id": ds_id}]
        lst = await client.get("/api/universe")
        assert lst.status_code == 200
        assert lst.json()["items"][0]["id"] == ds_id
        assert lst.json()["items"][0]["status"] == "received"


async def test_get_detail_and_funds_and_404(seed, session_factory):
    ds = await seed_dataset(seed)
    await seed_universe_fund(seed, ds.id, name="Alpha Fund")
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        detail = await client.get(f"/api/universe/{ds.id}")
        assert detail.status_code == 200 and detail.json()["status"] == "validated"
        funds = await client.get(f"/api/universe/{ds.id}/funds")
        assert funds.status_code == 200
        assert funds.json()["items"][0]["name"] == "Alpha Fund"
        missing = await client.get(f"/api/universe/{uuid.uuid4()}")
        assert missing.status_code == 404 and missing.json()["code"] == "not_found"


async def test_confirm_mapping_route_validates_state(seed, session_factory):
    ds = await seed_dataset(seed, status="validated")   # not needs_review → 409
    body = {"mapping": {"mappings": [
        {"source_header": "Fund Name", "canonical": "fund_name", "month": None,
         "confidence": "high"}]}, "unit_overrides": {}}
    async with make_client(MODULE, router, **overrides(session_factory)) as client:
        r = await client.post(f"/api/universe/{ds.id}/mapping", json=body)
        assert r.status_code == 409


async def test_confirm_mapping_route_success(seed, session_factory):
    # confirm re-parses from the blob, so the dataset's blob_ref must resolve in this store
    blobs = MemBlobStore()
    ref = blobs.save(b"Fund Name\nAlpha Fund\n", suffix=".csv")
    ds = await seed_dataset(seed, status="needs_review", blob_ref=ref)
    body = {"mapping": {"mappings": [
        {"source_header": "Fund Name", "canonical": "fund_name", "month": None,
         "confidence": "high"}]}, "unit_overrides": {}}
    ov = {"session_factory": session_factory, "llm": FakeLLM(),
          "blobs": blobs, "clock": FakeClock()}
    async with make_client(MODULE, router, **ov) as client:
        r = await client.post(f"/api/universe/{ds.id}/mapping", json=body)
        assert r.status_code == 200
        assert r.json() == {"dataset_id": str(ds.id), "status": "revalidating"}


async def test_openapi_exposes_universe_schemas():
    schema = create_app().openapi()
    for path in ("/api/universe", "/api/universe/{dataset_id}",
                 "/api/universe/{dataset_id}/mapping", "/api/universe/{dataset_id}/funds",
                 "/api/universe/watch", "/api/universe/sync"):
        assert path in schema["paths"]
    for model in ("DatasetList", "DatasetDetail", "DatasetFunds", "ValidationReport",
                  "UniverseWatchStatus", "UniverseSyncResult"):
        assert model in schema["components"]["schemas"]


# ── Drive watch / sync routes (Option B CSV folder) ───────────────────────────────────
async def _seed_conn(seed, settings):
    from app.adapters import crypto
    from app.adapters.orm import GoogleConnection

    conn = GoogleConnection(
        refresh_token_enc=crypto.encrypt_token("rt", settings.token_encryption_key),
        granted_scopes="https://www.googleapis.com/auth/drive.readonly", status="active",
    )
    seed.add(conn)
    await seed.flush()
    return conn


async def test_get_watch_route_disconnected(session_factory, settings):
    async with make_client(MODULE, router, **overrides(session_factory, settings=settings)) as c:
        resp = await c.get("/api/universe/watch")
    assert resp.status_code == 200
    assert resp.json() == {"connected": False, "status": "disconnected",
                           "folder_id": None, "folder_name": None}


async def test_set_watch_route_persists(seed, session_factory, settings):
    from sqlalchemy import select

    from app.adapters.orm import UniverseWatch

    conn = await _seed_conn(seed, settings)
    async with make_client(MODULE, router, **overrides(session_factory, settings=settings)) as c:
        resp = await c.post("/api/universe/watch", data={"folder_id": "f9", "name": "Picked"})
    assert resp.status_code == 200
    assert resp.json() == {"folder_id": "f9", "name": "Picked"}
    watch = await seed.scalar(select(UniverseWatch).where(UniverseWatch.connection_id == conn.id))
    assert watch is not None and watch.folder_id == "f9" and watch.folder_name == "Picked"


async def test_get_watch_route_after_set(seed, session_factory, settings):
    from app.adapters.orm import UniverseWatch

    conn = await _seed_conn(seed, settings)
    seed.add(UniverseWatch(connection_id=conn.id, folder_id="ff", folder_name="Folder"))
    await seed.flush()
    async with make_client(MODULE, router, **overrides(session_factory, settings=settings)) as c:
        resp = await c.get("/api/universe/watch")
    body = resp.json()
    assert body["connected"] is True and body["status"] == "active"
    assert body["folder_id"] == "ff" and body["folder_name"] == "Folder"


async def test_sync_route_returns_202_and_counts(seed, session_factory, settings, monkeypatch):
    from datetime import UTC, datetime

    from app.adapters.orm import UniverseWatch
    from app.adapters.protocols import DriveFile

    deferred: list[dict[str, object]] = []

    async def fake_defer(**kwargs):
        deferred.append(kwargs)

    import app.features.universe.tasks as universe_tasks

    monkeypatch.setattr(universe_tasks.process_universe_csv_task, "defer_async", fake_defer)

    conn = await _seed_conn(seed, settings)
    seed.add(UniverseWatch(connection_id=conn.id, folder_id="csvf", folder_name="CSV"))
    await seed.flush()
    drive = FakeDrive(
        files={"csvf": [DriveFile("c1", "u.csv", "text/csv", "m1", 5,
                                  datetime(2026, 6, 1, tzinfo=UTC))]},
        blobs={"c1": b"Fund Name,2024-01\nA,0.01\n"},
    )
    async with make_client(MODULE, router,
                           **overrides(session_factory, drive=drive, settings=settings)) as c:
        resp = await c.post("/api/universe/sync")
    assert resp.status_code == 202
    assert resp.json() == {"created": 1, "superseded": 0, "skipped": 0}
    assert len(deferred) == 1


async def test_sync_route_no_connection_is_clean_noop(session_factory, settings):
    async with make_client(MODULE, router, **overrides(session_factory, settings=settings)) as c:
        resp = await c.post("/api/universe/sync")
    assert resp.status_code == 202
    assert resp.json() == {"created": 0, "superseded": 0, "skipped": 0}
