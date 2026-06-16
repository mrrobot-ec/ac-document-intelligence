"""GoogleDriveClient over respx-mocked HTTP — OAuth, listing/pagination, download."""
from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from app.adapters.drive import GoogleDriveClient
from app.adapters.protocols import DriveAuthError
from app.core.errors import ExternalServiceError
from app.core.settings import Settings

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
FILES_URL = "https://www.googleapis.com/drive/v3/files"


@pytest.fixture
def drive_settings() -> Settings:
    return Settings(
        google_client_id="cid-123",
        google_client_secret="csecret-xyz",
        google_redirect_uri="http://localhost:8000/api/google/callback",
    )


@pytest.fixture
async def client(drive_settings: Settings):
    c = GoogleDriveClient(drive_settings)
    yield c
    await c.close()


# ── auth_url ───────────────────────────────────────────────────────────────────
def test_auth_url_query_params(drive_settings: Settings) -> None:
    client = GoogleDriveClient(drive_settings)
    url = client.auth_url("state-token-abc")
    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == "accounts.google.com"
    assert parsed.path == "/o/oauth2/v2/auth"
    q = parse_qs(parsed.query)
    assert q["client_id"] == ["cid-123"]
    assert q["redirect_uri"] == ["http://localhost:8000/api/google/callback"]
    assert q["response_type"] == ["code"]
    assert q["scope"] == ["https://www.googleapis.com/auth/drive.readonly"]
    assert q["access_type"] == ["offline"]
    assert q["prompt"] == ["consent"]
    assert q["include_granted_scopes"] == ["true"]
    assert q["state"] == ["state-token-abc"]


# ── exchange_code / refresh ─────────────────────────────────────────────────────
@respx.mock
async def test_exchange_code_happy(client: GoogleDriveClient) -> None:
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "at-new",
                "refresh_token": "rt-new",
                "expires_in": 3600,
                "scope": "https://www.googleapis.com/auth/drive.readonly",
                "token_type": "Bearer",
            },
        )
    )
    before = datetime.now(UTC)
    bundle = await client.exchange_code("auth-code-123")

    assert bundle.access_token == "at-new"
    assert bundle.refresh_token == "rt-new"
    assert bundle.granted_scopes == "https://www.googleapis.com/auth/drive.readonly"
    assert bundle.expires_at.tzinfo is not None
    # expires_at ≈ now + 3600s
    assert 3590 <= (bundle.expires_at - before).total_seconds() <= 3610

    # form body carried the right grant
    sent = dict(parse_qs(route.calls[0].request.content.decode()))
    assert sent["grant_type"] == ["authorization_code"]
    assert sent["code"] == ["auth-code-123"]
    assert sent["client_id"] == ["cid-123"]
    assert sent["client_secret"] == ["csecret-xyz"]
    assert sent["redirect_uri"] == ["http://localhost:8000/api/google/callback"]


@respx.mock
async def test_refresh_happy_keeps_refresh_token(client: GoogleDriveClient) -> None:
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "at-refreshed",
                "expires_in": 3599,
                "scope": "https://www.googleapis.com/auth/drive.readonly",
                "token_type": "Bearer",
            },
        )
    )
    bundle = await client.refresh("rt-existing")
    assert bundle.access_token == "at-refreshed"
    # Google omits refresh_token on refresh; the client preserves the one passed in.
    assert bundle.refresh_token == "rt-existing"

    sent = dict(parse_qs(route.calls[0].request.content.decode()))
    assert sent["grant_type"] == ["refresh_token"]
    assert sent["refresh_token"] == ["rt-existing"]


@respx.mock
async def test_exchange_invalid_grant_raises_drive_auth_error(client: GoogleDriveClient) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant", "error_description": "expired"})
    )
    with pytest.raises(DriveAuthError):
        await client.exchange_code("stale-code")


@respx.mock
async def test_refresh_invalid_grant_raises_drive_auth_error(client: GoogleDriveClient) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )
    with pytest.raises(DriveAuthError):
        await client.refresh("revoked-rt")


@respx.mock
async def test_token_other_400_is_external_error(client: GoogleDriveClient) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_request"})
    )
    with pytest.raises(ExternalServiceError):
        await client.exchange_code("bad")


@respx.mock
async def test_token_500_is_external_error(client: GoogleDriveClient) -> None:
    # A 5xx from the token endpoint (not a 400, not invalid_grant) → ExternalServiceError.
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(500, text="upstream boom"))
    with pytest.raises(ExternalServiceError):
        await client.exchange_code("code")


# ── revoke ──────────────────────────────────────────────────────────────────────
@respx.mock
async def test_revoke_posts_token_as_query_param(client: GoogleDriveClient) -> None:
    route = respx.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    await client.revoke("rt-to-kill")
    assert route.called
    assert parse_qs(urlparse(str(route.calls[0].request.url)).query)["token"] == ["rt-to-kill"]


@respx.mock
async def test_revoke_swallows_400_already_invalid(client: GoogleDriveClient) -> None:
    # Google answers 400 when the token is already invalid/unknown; that still means the
    # grant is gone, so revoke must NOT raise.
    respx.post(REVOKE_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_token"})
    )
    await client.revoke("already-dead")  # no exception


# ── list_folders ────────────────────────────────────────────────────────────────
@respx.mock
async def test_list_folders(client: GoogleDriveClient) -> None:
    route = respx.get(FILES_URL).mock(
        return_value=httpx.Response(
            200, json={"files": [{"id": "f1", "name": "Funds"}, {"id": "f2", "name": "Reports"}]}
        )
    )
    folders = await client.list_folders("at-1")
    assert [(f.folder_id, f.name) for f in folders] == [("f1", "Funds"), ("f2", "Reports")]

    # folder query: not-trashed folders, name-ordered, pageSize maxed at 1000
    q = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    assert q["q"] == ["mimeType='application/vnd.google-apps.folder' and trashed=false"]
    assert q["orderBy"] == ["name"]
    assert q["pageSize"] == ["1000"]


@respx.mock
async def test_list_folders_paginates_two_pages(client: GoogleDriveClient) -> None:
    # A connection with >1000 folders spans pages; the client must stitch via nextPageToken
    # so the picker receives the COMPLETE list (root cause of "can't find my folder").
    page1 = {"nextPageToken": "PAGE2", "files": [{"id": "f1", "name": "Abril"}]}
    page2 = {"files": [{"id": "f2", "name": "Marzo"}]}

    def responder(request: httpx.Request) -> httpx.Response:
        q = parse_qs(urlparse(str(request.url)).query)
        if q.get("pageToken") == ["PAGE2"]:
            return httpx.Response(200, json=page2)
        return httpx.Response(200, json=page1)

    route = respx.get(FILES_URL).mock(side_effect=responder)
    folders = await client.list_folders("at-1")

    assert route.call_count == 2  # followed nextPageToken to exhaustion
    assert [(f.folder_id, f.name) for f in folders] == [("f1", "Abril"), ("f2", "Marzo")]
    # first call carries orderBy + no pageToken; second carries the token
    first_q = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    assert first_q["orderBy"] == ["name"]
    assert "pageToken" not in first_q
    second_q = parse_qs(urlparse(str(route.calls[1].request.url)).query)
    assert second_q["pageToken"] == ["PAGE2"]


# ── list_folder_files + pagination ──────────────────────────────────────────────
@respx.mock
async def test_list_folder_files_paginates_two_pages(client: GoogleDriveClient) -> None:
    page1 = {
        "nextPageToken": "TOKEN2",
        "files": [
            {
                "id": "d1",
                "name": "a.pdf",
                "mimeType": "application/pdf",
                "md5Checksum": "abc",
                "size": "1024",
                "modifiedTime": "2026-01-02T03:04:05.000Z",
            }
        ],
    }
    page2 = {
        "files": [
            {
                "id": "d2",
                "name": "folder-child",
                "mimeType": "application/vnd.google-apps.folder",
                "modifiedTime": "2026-02-03T04:05:06Z",
            }
        ]
    }

    def responder(request: httpx.Request) -> httpx.Response:
        q = parse_qs(urlparse(str(request.url)).query)
        if q.get("pageToken") == ["TOKEN2"]:
            return httpx.Response(200, json=page2)
        return httpx.Response(200, json=page1)

    route = respx.get(FILES_URL).mock(side_effect=responder)
    files = await client.list_folder_files("at-1", "folder-xyz")

    assert route.call_count == 2  # followed nextPageToken
    assert [f.file_id for f in files] == ["d1", "d2"]

    f1 = files[0]
    assert f1.mime_type == "application/pdf"
    assert f1.md5 == "abc"
    assert f1.size_bytes == 1024
    assert f1.modified_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    f2 = files[1]
    assert f2.md5 is None  # missing md5Checksum
    assert f2.size_bytes is None  # missing size (a folder)
    assert f2.modified_at == datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)

    # the first call carried the folder query + correct fields, no pageToken
    first_q = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    assert first_q["q"] == ["'folder-xyz' in parents and trashed=false"]
    assert "pageToken" not in first_q


# ── download ────────────────────────────────────────────────────────────────────
@respx.mock
async def test_download_returns_bytes(client: GoogleDriveClient) -> None:
    pdf = b"%PDF-1.7 content"
    route = respx.get(f"{FILES_URL}/file-42").mock(return_value=httpx.Response(200, content=pdf))
    out = await client.download("at-token", "file-42")
    assert out == pdf
    # alt=media + bearer header
    assert parse_qs(urlparse(str(route.calls[0].request.url)).query)["alt"] == ["media"]
    assert route.calls[0].request.headers["Authorization"] == "Bearer at-token"


@respx.mock
async def test_download_401_raises_drive_auth_error(client: GoogleDriveClient) -> None:
    respx.get(f"{FILES_URL}/file-x").mock(return_value=httpx.Response(401, json={"error": "unauthorized"}))
    with pytest.raises(DriveAuthError):
        await client.download("expired", "file-x")


@respx.mock
async def test_download_500_raises_external_error(client: GoogleDriveClient) -> None:
    respx.get(f"{FILES_URL}/file-y").mock(return_value=httpx.Response(503))
    with pytest.raises(ExternalServiceError):
        await client.download("at", "file-y")
