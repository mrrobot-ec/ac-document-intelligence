"""Google Drive (read-only) over raw httpx — no google SDK.

Hand-rolled: two token endpoints + a handful of Drive v3 calls.
``invalid_grant`` (the 7-day testing-token expiry or a revocation) becomes
``DriveAuthError`` so callers can render a "Reconnect" CTA instead of a 500.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from app.adapters.protocols import DriveAuthError, DriveFile, DriveFolder, TokenBundle
from app.core.errors import ExternalServiceError
from app.core.settings import Settings

_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
_FILES_ENDPOINT = "https://www.googleapis.com/drive/v3/files"
_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
# Drive's files.list caps pageSize at 1000; max it out to minimise round-trips on
# large folders. `_list` still follows nextPageToken to exhaustion regardless.
_PAGE_SIZE = 1000


def _parse_rfc3339(value: str) -> datetime:
    """Parse a Drive RFC3339 timestamp (``...Z``) into an aware UTC datetime."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class GoogleDriveClient:
    """Read-only Drive client. One shared AsyncClient per instance."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(timeout=30.0)

    async def close(self) -> None:
        await self._client.aclose()

    # ── OAuth ────────────────────────────────────────────────────────────────
    def auth_url(self, state: str) -> str:
        params = {
            "client_id": self._settings.google_client_id,
            "redirect_uri": self._settings.google_redirect_uri,
            "response_type": "code",
            "scope": _DRIVE_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return f"{_AUTH_ENDPOINT}?{urlencode(params)}"

    async def _token_request(self, form: dict[str, str]) -> TokenBundle:
        try:
            resp = await self._client.post(_TOKEN_ENDPOINT, data=form)
        except httpx.HTTPError as exc:  # pragma: no cover - network failure
            raise ExternalServiceError(f"Google token endpoint unreachable: {exc}") from exc

        body = self._json(resp)
        if resp.status_code == 400 or body.get("error") == "invalid_grant":
            if body.get("error") == "invalid_grant":
                raise DriveAuthError("Google returned invalid_grant — token expired or revoked")
            raise ExternalServiceError(
                f"Google token exchange failed ({resp.status_code}): {body.get('error')}"
            )
        if resp.status_code >= 400:
            raise ExternalServiceError(f"Google token endpoint error {resp.status_code}")

        expires_in = int(body.get("expires_in", 0))
        return TokenBundle(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token"),
            expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
            granted_scopes=body.get("scope", ""),
        )

    async def exchange_code(self, code: str) -> TokenBundle:
        return await self._token_request(
            {
                "code": code,
                "client_id": self._settings.google_client_id,
                "client_secret": self._settings.google_client_secret,
                "redirect_uri": self._settings.google_redirect_uri,
                "grant_type": "authorization_code",
            }
        )

    async def refresh(self, refresh_token: str) -> TokenBundle:
        bundle = await self._token_request(
            {
                "refresh_token": refresh_token,
                "client_id": self._settings.google_client_id,
                "client_secret": self._settings.google_client_secret,
                "grant_type": "refresh_token",
            }
        )
        # Refresh responses omit the refresh_token; keep the one we already hold.
        if bundle.refresh_token is None:
            bundle = TokenBundle(
                access_token=bundle.access_token,
                refresh_token=refresh_token,
                expires_at=bundle.expires_at,
                granted_scopes=bundle.granted_scopes,
            )
        return bundle

    async def revoke(self, token: str) -> None:
        """Revoke an OAuth grant at Google (``POST /revoke?token=<token>``).

        Accepts a refresh OR access token — revoking either kills the whole grant. Google
        replies 200 on success and 400 if the token is already invalid/unknown; both mean the
        grant is gone, so neither raises. Only a transport failure (endpoint unreachable)
        raises ``ExternalServiceError`` — the caller (``IngestionService.disconnect``) swallows
        even that, since a dead token must never block deleting the local connection.
        """
        try:
            await self._client.post(_REVOKE_ENDPOINT, params={"token": token})
        except httpx.HTTPError as exc:  # pragma: no cover - network failure
            raise ExternalServiceError(f"Google revoke endpoint unreachable: {exc}") from exc

    # ── Drive listing ─────────────────────────────────────────────────────────
    async def _list(
        self, access_token: str, *, q: str, fields: str, order_by: str | None = None
    ) -> list[dict[str, Any]]:
        headers = {"Authorization": f"Bearer {access_token}"}
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, str] = {
                "q": q,
                "fields": fields,
                "pageSize": str(_PAGE_SIZE),
            }
            if order_by:
                params["orderBy"] = order_by
            if page_token:
                params["pageToken"] = page_token
            try:
                resp = await self._client.get(_FILES_ENDPOINT, params=params, headers=headers)
            except httpx.HTTPError as exc:  # pragma: no cover - network failure
                raise ExternalServiceError(f"Drive list unreachable: {exc}") from exc
            self._raise_for_status(resp)
            body = self._json(resp)
            items.extend(body.get("files", []))
            page_token = body.get("nextPageToken")
            if not page_token:
                return items

    async def list_folders(self, access_token: str) -> list[DriveFolder]:
        rows = await self._list(
            access_token,
            q="mimeType='application/vnd.google-apps.folder' and trashed=false",
            fields="nextPageToken,files(id,name)",
            # Server-side name ordering so the picker's alphabetical grouping starts
            # from a sorted list (the UI re-sorts locale-aware, this is a head-start).
            order_by="name",
        )
        return [DriveFolder(folder_id=r["id"], name=r["name"]) for r in rows]

    async def list_folder_files(self, access_token: str, folder_id: str) -> list[DriveFile]:
        rows = await self._list(
            access_token,
            q=f"'{folder_id}' in parents and trashed=false",
            fields="nextPageToken,files(id,name,mimeType,md5Checksum,size,modifiedTime)",
        )
        return [
            DriveFile(
                file_id=r["id"],
                name=r["name"],
                mime_type=r["mimeType"],
                md5=r.get("md5Checksum"),
                size_bytes=int(r["size"]) if r.get("size") is not None else None,
                modified_at=_parse_rfc3339(r["modifiedTime"]),
            )
            for r in rows
        ]

    async def download(self, access_token: str, file_id: str) -> bytes:
        headers = {"Authorization": f"Bearer {access_token}"}
        try:
            resp = await self._client.get(
                f"{_FILES_ENDPOINT}/{file_id}", params={"alt": "media"}, headers=headers
            )
        except httpx.HTTPError as exc:  # pragma: no cover - network failure
            raise ExternalServiceError(f"Drive download unreachable: {exc}") from exc
        self._raise_for_status(resp)
        return resp.content

    # ── helpers ────────────────────────────────────────────────────────────────
    @staticmethod
    def _json(resp: httpx.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _raise_for_status(resp: httpx.Response) -> None:
        if resp.status_code == 401:
            raise DriveAuthError("Google returned 401 — access token invalid or expired")
        if resp.status_code >= 400:
            raise ExternalServiceError(f"Drive API error {resp.status_code}")
