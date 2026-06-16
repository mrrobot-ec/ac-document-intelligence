"""Ingestion service: OAuth connect, folder sync, upload → documents + enqueue.

Single-tenant by design (one stored Google connection, replaced on reconnect). Each
public method owns its transaction via ``async with self._session_factory() as session,
session.begin():``. New documents land at ``status='downloaded'`` with a ``download``
pipeline event, then are handed to the pipeline via the injected ``enqueue`` callable
(defaulted to the procrastinate helper; tests pass a recording fake).
"""
from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters import crypto
from app.adapters.orm import Document, GoogleConnection, PipelineEvent
from app.adapters.protocols import BlobStore, Clock, DriveAuthError, DriveClient, DriveFile
from app.core.errors import InvalidInputError, NotFoundError
from app.core.settings import Settings
from app.features.pipeline.tasks import enqueue_document

log = structlog.get_logger(__name__)

_DRIVE_READONLY_SCOPE = "drive.readonly"
# Mimes we ingest (PDF factsheets, .eml estimate emails, returns CSVs).
_ACCEPTED_MIME_PREFIXES = ("application/pdf", "message/rfc822", "text/csv")
_ACCEPTED_MIME_EXACT = {"application/pdf", "message/rfc822", "text/csv", "application/vnd.ms-outlook"}


@dataclass
class SyncReport:
    """Outcome of one ``sync_once`` poll."""

    new: int = 0
    updated: int = 0
    removed: int = 0
    skipped: int = 0


def _bump(report: SyncReport, outcome: str) -> None:
    """Increment the report counter named by ``outcome`` ('new'|'updated'|'skipped')."""
    setattr(report, outcome, getattr(report, outcome) + 1)


def _document_json(doc: Document) -> dict[str, object]:
    """Serialise a Document row for the API list/detail responses."""
    return {
        "id": str(doc.id),
        "name": doc.name,
        "mime_type": doc.mime_type,
        "status": doc.status,
        "doc_type": doc.doc_type,
        "source": doc.source,
        "md5": doc.md5,
        "size_bytes": doc.size_bytes,
        "error": doc.error,
        "superseded_by": str(doc.superseded_by) if doc.superseded_by else None,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


class IngestionService:
    """Owns Drive auth, folder polling and uploads."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        drive: DriveClient,
        blobs: BlobStore,
        clock: Clock,
        settings: Settings,
        enqueue: Callable[[uuid.UUID], Awaitable[None]] = enqueue_document,
    ) -> None:
        self._session_factory = session_factory
        self._drive = drive
        self._blobs = blobs
        self._clock = clock
        self._settings = settings
        self._enqueue = enqueue

    # ── OAuth ──────────────────────────────────────────────────────────────────
    def connect_url(self, state: str) -> str:
        """Authorization-URL for the consent screen (state already signed by the route)."""
        return self._drive.auth_url(state)

    async def handle_callback(self, code: str) -> uuid.UUID:
        """Exchange ``code``, require the Drive scope, store the encrypted refresh token.

        Single-tenant: any pre-existing connection is replaced (one row only).
        """
        bundle = await self._drive.exchange_code(code)
        if _DRIVE_READONLY_SCOPE not in bundle.granted_scopes:
            raise InvalidInputError("drive_scope_not_granted")
        if bundle.refresh_token is None:
            raise InvalidInputError("no_refresh_token_returned")
        token_enc = crypto.encrypt_token(bundle.refresh_token, self._settings.token_encryption_key)

        async with self._session_factory() as session, session.begin():
            existing = await session.scalar(select(GoogleConnection).limit(1))
            if existing is None:
                conn = GoogleConnection(
                    refresh_token_enc=token_enc, granted_scopes=bundle.granted_scopes,
                    status="active",
                )
                session.add(conn)
            else:
                conn = existing
                conn.refresh_token_enc = token_enc
                conn.granted_scopes = bundle.granted_scopes
                conn.status = "active"
            await session.flush()
            return conn.id

    async def get_access_token(self, session: AsyncSession, conn: GoogleConnection) -> str:
        """Refresh + return an access token. On auth failure mark the conn stale + raise."""
        refresh_token = crypto.decrypt_token(
            conn.refresh_token_enc, self._settings.token_encryption_key
        )
        try:
            bundle = await self._drive.refresh(refresh_token)
        except DriveAuthError:
            conn.status = "stale"
            await session.flush()
            raise
        return bundle.access_token

    async def disconnect(self) -> None:
        """Drop the Google Drive connection so the owner can switch accounts.

        Steps: (1) best-effort revoke the grant at Google for each stored connection —
        decrypt the refresh token the same way ``get_access_token`` does, then POST it to the
        revoke endpoint; ANY failure is logged and swallowed (the user may have already
        revoked via myaccount.google.com, leaving a dead token that must not block disconnect).
        (2) Delete every ``GoogleConnection`` row (single-tenant → "all" is the one row).

        Idempotent: with no connection present this is a clean no-op that still "succeeds" —
        the caller returns 200 ``{"status": "disconnected"}`` regardless, because the desired
        end state (no connection) already holds; there is nothing to 404 on. Once the rows are
        gone the worker's Drive poll (``sync_once``) finds no active connection and no-ops each
        interval.

        Documents and all extracted data are intentionally NOT deleted — they are the product;
        only the connection row and its OAuth token are removed.
        """
        async with self._session_factory() as session, session.begin():
            conns = list(await session.scalars(select(GoogleConnection)))
            for conn in conns:
                await self._revoke_quietly(conn)
                await session.delete(conn)

    async def _revoke_quietly(self, conn: GoogleConnection) -> None:
        """Best-effort revoke of one connection's grant; log + swallow every failure."""
        try:
            refresh_token = crypto.decrypt_token(
                conn.refresh_token_enc, self._settings.token_encryption_key
            )
            await self._drive.revoke(refresh_token)
        except Exception as exc:  # noqa: BLE001 — a dead/undecryptable token must not block disconnect
            log.warning("ingestion.revoke_failed", connection_id=str(conn.id), error=str(exc))

    # ── folders ────────────────────────────────────────────────────────────────
    async def list_drive_folders(self) -> list[dict[str, str]]:
        # No outer ``session.begin()``: ``get_access_token`` marks the connection ``stale`` on a
        # DriveAuthError, and that marking must be COMMITTED (not rolled back) so the picker shows
        # the stale state — exactly like ``sync_once``. We therefore commit explicitly and, on a
        # DriveAuthError, commit the stale flag before re-raising (the AppError → 409 handler turns
        # it into a "Reconnect" problem instead of a 500).
        async with self._session_factory() as session:
            conn = await self._require_connection(session)
            try:
                token = await self.get_access_token(session, conn)
                folders = await self._drive.list_folders(token)
            except DriveAuthError:
                await session.commit()  # persist the stale marking, then surface as 409
                log.warning("ingestion.folders_stale", connection_id=str(conn.id))
                raise
            await session.commit()
            return [{"folder_id": f.folder_id, "name": f.name} for f in folders]

    async def set_watch_folder(self, folder_id: str, name: str) -> None:
        async with self._session_factory() as session, session.begin():
            conn = await self._require_connection(session)
            conn.watch_folder_id = folder_id
            conn.watch_folder_name = name
            await session.flush()

    # ── sync ───────────────────────────────────────────────────────────────────
    async def sync_once(self) -> SyncReport:
        """Poll the watch folder once; create/supersede/remove documents accordingly."""
        report = SyncReport()
        enqueue_ids: list[uuid.UUID] = []
        async with self._session_factory() as session, session.begin():
            conn = await session.scalar(
                select(GoogleConnection).where(GoogleConnection.status == "active").limit(1)
            )
            if conn is None or conn.watch_folder_id is None:
                return report
            try:
                token = await self.get_access_token(session, conn)
                files = await self._drive.list_folder_files(token, conn.watch_folder_id)
            except DriveAuthError:
                # get_access_token already marked the conn stale; survive the poll.
                log.warning("ingestion.sync_stale", connection_id=str(conn.id))
                return report

            seen_ids = {f.file_id for f in files}
            for drive_file in files:
                if not self._accepts(drive_file.mime_type):
                    report.skipped += 1
                    continue
                outcome = await self._sync_file(session, conn, token, drive_file, enqueue_ids)
                _bump(report, outcome)

            await self._mark_removed(session, conn, seen_ids, report)

        for doc_id in enqueue_ids:
            await self._enqueue(doc_id)
        return report

    async def _sync_file(
        self, session: AsyncSession, conn: GoogleConnection, token: str, drive_file: DriveFile,
        enqueue_ids: list[uuid.UUID],
    ) -> str:
        existing = await session.scalar(
            select(Document)
            .where(
                Document.drive_file_id == drive_file.file_id,
                Document.status != "removed",
                Document.superseded_by.is_(None),
            )
            .order_by(Document.created_at.desc())
            .limit(1)
        )
        if existing is not None:
            if existing.md5 == drive_file.md5:
                return "skipped"
            new_doc = await self._create_drive_doc(session, conn, token, drive_file, enqueue_ids)
            existing.superseded_by = new_doc.id
            return "updated"
        await self._create_drive_doc(session, conn, token, drive_file, enqueue_ids)
        return "new"

    async def _create_drive_doc(
        self, session: AsyncSession, conn: GoogleConnection, token: str, drive_file: DriveFile,
        enqueue_ids: list[uuid.UUID],
    ) -> Document:
        data = await self._drive.download(token, drive_file.file_id)
        blob_ref = self._blobs.save(data, suffix=self._suffix_for(drive_file.mime_type))
        doc = Document(
            connection_id=conn.id, drive_file_id=drive_file.file_id, name=drive_file.name,
            mime_type=drive_file.mime_type, md5=drive_file.md5 or hashlib.md5(data).hexdigest(),
            size_bytes=drive_file.size_bytes if drive_file.size_bytes is not None else len(data),
            source="drive", blob_ref=blob_ref, status="downloaded",
            modified_at=drive_file.modified_at,
        )
        session.add(doc)
        await session.flush()
        session.add(PipelineEvent(document_id=doc.id, stage="download", status="finished",
                                  detail={"source": "drive", "file_id": drive_file.file_id}))
        await session.flush()
        enqueue_ids.append(doc.id)
        return doc

    async def _mark_removed(
        self, session: AsyncSession, conn: GoogleConnection, seen_ids: set[str], report: SyncReport
    ) -> None:
        live_drive_docs = await session.scalars(
            select(Document).where(
                Document.connection_id == conn.id,
                Document.source == "drive",
                Document.status != "removed",
                Document.superseded_by.is_(None),
            )
        )
        for doc in live_drive_docs:
            if doc.drive_file_id is not None and doc.drive_file_id not in seen_ids:
                doc.status = "removed"
                session.add(PipelineEvent(document_id=doc.id, stage="remove", status="finished",
                                          detail={"reason": "missing_from_folder"}))
                report.removed += 1
        await session.flush()

    # ── upload ─────────────────────────────────────────────────────────────────
    async def upload(self, *, data: bytes, name: str, mime: str) -> uuid.UUID:
        """Direct upload (Drive optional). Creates a downloaded document + enqueues it."""
        blob_ref = self._blobs.save(data, suffix=self._suffix_for(mime))
        async with self._session_factory() as session, session.begin():
            doc = Document(
                source="upload", name=name, mime_type=mime, md5=hashlib.md5(data).hexdigest(),
                size_bytes=len(data), blob_ref=blob_ref, status="downloaded",
            )
            session.add(doc)
            await session.flush()
            session.add(PipelineEvent(document_id=doc.id, stage="download", status="finished",
                                      detail={"source": "upload"}))
            await session.flush()
            doc_id = doc.id
        await self._enqueue(doc_id)
        return doc_id

    # ── helpers ────────────────────────────────────────────────────────────────
    async def _require_connection(self, session: AsyncSession) -> GoogleConnection:
        conn = await session.scalar(
            select(GoogleConnection).where(GoogleConnection.status == "active").limit(1)
        )
        if conn is None:
            raise InvalidInputError("no_active_connection")
        return conn

    @staticmethod
    def _accepts(mime: str) -> bool:
        return mime in _ACCEPTED_MIME_EXACT or mime.startswith(_ACCEPTED_MIME_PREFIXES)

    @staticmethod
    def _suffix_for(mime: str) -> str:
        return {
            "application/pdf": ".pdf",
            "message/rfc822": ".eml",
            "text/csv": ".csv",
        }.get(mime, "")

    async def connections_summary(self) -> dict[str, object]:
        """Status summary for the /connections endpoint."""
        async with self._session_factory() as session, session.begin():
            conn = await session.scalar(select(GoogleConnection).limit(1))
            doc_count = await session.scalar(select(func.count()).select_from(Document)) or 0
            if conn is None:
                return {"connected": False, "status": "disconnected", "documents": doc_count}
            return {
                "connected": True,
                "status": conn.status,
                "watch_folder_id": conn.watch_folder_id,
                "watch_folder_name": conn.watch_folder_name,
                "granted_scopes": conn.granted_scopes,
                "documents": doc_count,
            }

    async def list_documents(
        self, *, status: str | None, q: str | None, limit: int, offset: int
    ) -> dict[str, object]:
        """Paginated document rows + per-status counts + the FILTERED total.

        ``counts`` is the UNFILTERED per-status breakdown (drives the status chips). ``total`` is
        the count of documents matching the ACTIVE ``status``/``q`` filter — what the pager needs
        to be exact under a filter (mirrors Returns/Funds, which already return a filtered total).
        """
        # Shared WHERE for the page + the filtered total (counts stays the unfiltered breakdown).
        filters = []
        if status is not None:
            filters.append(Document.status == status)
        if q:
            filters.append(Document.name.ilike(f"%{q}%"))
        async with self._session_factory() as session, session.begin():
            page_stmt = (select(Document).where(*filters)
                         .order_by(Document.created_at.desc()).limit(limit).offset(offset))
            rows = list(await session.scalars(page_stmt))
            total = await session.scalar(
                select(func.count()).select_from(Document).where(*filters)
            ) or 0
            count_rows = await session.execute(
                select(Document.status, func.count()).group_by(Document.status)
            )
            counts = {st: n for st, n in count_rows.all()}
            documents = [_document_json(doc) for doc in rows]
        return {"documents": documents, "counts": counts, "total": total,
                "limit": limit, "offset": offset}

    async def reprocess(self, document_id: uuid.UUID) -> None:
        """Reset a document to 'downloaded' and re-enqueue it ('Reprocess')."""
        async with self._session_factory() as session, session.begin():
            doc = await session.get(Document, document_id)
            if doc is None:
                raise NotFoundError("document_not_found")
            doc.status = "downloaded"
            doc.error = None
            await session.flush()
        await self._enqueue(document_id)

    async def read_blob(self, document_id: uuid.UUID) -> tuple[bytes, str, str | None]:
        """Return (content, media_type, etag_md5) for a document's stored blob."""
        async with self._session_factory() as session, session.begin():
            doc = await session.get(Document, document_id)
            if doc is None or doc.blob_ref is None:
                raise NotFoundError("blob_not_found")
            return self._blobs.load(doc.blob_ref), doc.mime_type, doc.md5
