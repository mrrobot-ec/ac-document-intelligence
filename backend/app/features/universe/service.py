"""Universe ingestion: CSV bytes → dataset → (LLM) header mapping → auto-gate →
deterministic validation → persisted funds/returns with cell provenance.

State machine: received → processing → needs_review | validated | blocked.
Auto-gate: every mapping high-confidence AND no ambiguous unit/date
inference → auto-apply; anything ambiguous → needs_review (fail-closed).

Drive auto-ingestion (Option B, mirrors Option A's ingestion slice): a SEPARATE watched
Drive folder of fund-universe CSVs on the SAME shared ``GoogleConnection``. The connection +
its OAuth token are owned by the ingestion slice's tables, but Drive access here goes through
the shared ``DriveClient`` + ``crypto`` adapters — NOT through ``IngestionService`` (vertical
slices never import each other). That keeps the slices independent at the cost of a small,
Dataset-specific copy of the connection-load + token-refresh logic.
"""
from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters import crypto
from app.adapters.orm import Dataset, GoogleConnection, UniverseFund, UniverseReturn, UniverseWatch
from app.adapters.protocols import (
    BlobStore,
    Clock,
    DriveAuthError,
    DriveClient,
    DriveFile,
    LLMClient,
)
from app.core.errors import AppError, InvalidInputError, NotFoundError
from app.core.settings import Settings
from app.domain import csv_normalize as cn
from app.domain.matching import similarity
from app.domain.normalization import fingerprint
from app.features.universe.read_models import (
    DatasetDetail,
    DatasetFunds,
    DatasetList,
    DatasetSummary,
    HeaderMapping,
    UniverseFundRow,
    UniverseWatchStatus,
    ValidationIssue,
    ValidationReport,
)

MAPPING_MODEL = "gpt-5.4-mini"
# app.domain.matching.similarity is a rapidfuzz 0-100 score (NOT 0-1): its own GRAY zone is
# 80-92. We flag a near-duplicate-fund warning at 87 — "<name>" vs "<name> Ltd" scores ~88-91
# (caught) while genuinely distinct funds score well below (Alpha/Bravo ≈ 60).
_DUP_NAME_THRESHOLD = 87.0
_UNIT_FACTORS = {"decimal": 1.0, "percent": 0.01, "bps": 0.0001}

# CSV fund-universe files we auto-ingest from the watched Drive folder. Google reports plain
# CSVs as ``text/csv`` and Excel-exported CSVs as ``application/vnd.ms-excel``; some uploads
# carry a generic octet-stream, so a ``.csv`` filename also qualifies (mirrors Option A's
# mime-OR-suffix acceptance).
_CSV_MIME_EXACT = {"text/csv", "application/vnd.ms-excel"}


@dataclass
class UniverseSyncReport:
    """Outcome of one ``sync_universe_once`` poll (mirrors ingestion's ``SyncReport``)."""

    created: int = 0
    superseded: int = 0
    skipped: int = 0


class _ConflictError(AppError):
    """Operation conflicts with the dataset's current lifecycle state (HTTP 409)."""

    status_code = 409
    code = "invalid_state"


_MAPPING_SYSTEM = (
    "You map CSV column headers from a fund-universe spreadsheet to a canonical schema. "
    "Headers may be messy ('Perf Fee %', 'Lock-up (mo)', month columns in any format). "
    "For month columns use canonical=return_month and month=YYYY-MM. Use confidence=low "
    "whenever a header could plausibly map to two canonical fields."
)


class UniverseService:
    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession], llm: LLMClient,
                 blobs: BlobStore, clock: Clock, drive: DriveClient | None = None,
                 settings: Settings | None = None) -> None:
        self._sf = session_factory
        self._llm = llm
        self._blobs = blobs
        self._clock = clock
        # Drive + settings are only needed by the Drive-sync path; upload-only callers (and
        # the existing upload/validation tests) may omit them. The sync methods assert presence.
        self._drive = drive
        self._settings = settings

    # ── arrival ────────────────────────────────────────────────────────────────
    async def create_from_upload(self, *, data: bytes, name: str) -> uuid.UUID:
        ref = self._blobs.save(data, suffix=".csv")
        async with self._sf() as s:
            ds = Dataset(name=name, source="upload", status="received", blob_ref=ref)
            s.add(ds)
            await s.commit()
            return ds.id

    async def _create_from_drive(self, *, data: bytes, name: str, drive_file: DriveFile,
                                 supersedes: uuid.UUID | None = None) -> uuid.UUID:
        """Persist a Drive-sourced CSV as a Dataset(source='drive') with dedup/lineage fields.

        Mirrors ``create_from_upload`` (same processing path downstream) but stamps the
        ``drive_*`` provenance + an optional ``supersedes`` pointer for append-only lineage.
        """
        ref = self._blobs.save(data, suffix=".csv")
        async with self._sf() as s:
            ds = Dataset(
                name=name, source="drive", status="received", blob_ref=ref,
                drive_file_id=drive_file.file_id,
                drive_md5=drive_file.md5 or hashlib.md5(data).hexdigest(),
                drive_modified_time=drive_file.modified_at,
                supersedes=supersedes,
            )
            s.add(ds)
            await s.commit()
            return ds.id

    # ── Drive watch (Option B: a separate CSV folder on the shared connection) ───
    async def get_universe_watch(self) -> UniverseWatchStatus:
        """Current universe-watch state: is Google connected, and is a CSV folder set?

        ``connected`` reflects the shared ``GoogleConnection`` (single-tenant, owned by the
        ingestion slice but read here directly); ``status`` mirrors the connection's
        active/stale flag, or ``"disconnected"`` when there is no connection at all.
        """
        async with self._sf() as s, s.begin():
            conn = await s.scalar(select(GoogleConnection).limit(1))
            if conn is None:
                return UniverseWatchStatus(connected=False, status="disconnected",
                                           folder_id=None, folder_name=None)
            watch = await s.scalar(
                select(UniverseWatch).where(UniverseWatch.connection_id == conn.id).limit(1)
            )
            return UniverseWatchStatus(
                connected=True, status=conn.status,
                folder_id=watch.folder_id if watch else None,
                folder_name=watch.folder_name if watch else None,
            )

    async def set_universe_watch(self, folder_id: str, name: str) -> None:
        """Upsert the single ``UniverseWatch`` row for the shared connection (one per conn)."""
        async with self._sf() as s, s.begin():
            conn = await self._require_connection(s)
            watch = await s.scalar(
                select(UniverseWatch).where(UniverseWatch.connection_id == conn.id).limit(1)
            )
            if watch is None:
                s.add(UniverseWatch(connection_id=conn.id, folder_id=folder_id, folder_name=name))
            else:
                watch.folder_id = folder_id
                watch.folder_name = name
            await s.flush()

    async def sync_universe_once(self) -> UniverseSyncReport:
        """Poll the watched CSV folder once; create/supersede/skip datasets accordingly.

        No-op (empty report) when there is no active connection or no watch folder, and
        survives a stale-token auth failure (the connection is marked stale, the poll
        returns cleanly) — mirroring ``IngestionService.sync_once``.
        """
        report = UniverseSyncReport()
        process_ids: list[uuid.UUID] = []
        async with self._sf() as s, s.begin():
            conn = await s.scalar(
                select(GoogleConnection).where(GoogleConnection.status == "active").limit(1)
            )
            if conn is None:
                return report
            watch = await s.scalar(
                select(UniverseWatch).where(UniverseWatch.connection_id == conn.id).limit(1)
            )
            if watch is None:
                return report
            try:
                token = await self._get_access_token(s, conn)
                files = await self._drive_client().list_folder_files(token, watch.folder_id)
            except DriveAuthError:
                # _get_access_token already marked the conn stale; survive the poll.
                return report

            for drive_file in files:
                if not _accepts_csv(drive_file):
                    report.skipped += 1
                    continue
                # Isolate each file: a single download/parse failure (a transient Drive 5xx, or a
                # file deleted between list and download) must NOT abort the whole poll and orphan
                # datasets already created earlier in this loop. Log + skip the bad file; the rest
                # proceed and their datasets are still enqueued below (R1-F1).
                try:
                    outcome, new_id = await self._sync_csv(s, token, drive_file)
                except Exception as exc:  # noqa: BLE001 — per-file isolation; poll must survive
                    import logging

                    logging.getLogger(__name__).warning(
                        "universe.sync_file_failed file_id=%s name=%s error=%s",
                        drive_file.file_id, drive_file.name, exc)
                    report.skipped += 1
                    continue
                setattr(report, outcome, getattr(report, outcome) + 1)
                if new_id is not None:
                    process_ids.append(new_id)

        # Defer processing AFTER the sync transaction commits (mirrors ingestion's enqueue).
        for ds_id in process_ids:
            await self._defer_process(ds_id)
        return report

    async def _sync_csv(self, s: AsyncSession, token: str,
                        drive_file: DriveFile) -> tuple[str, uuid.UUID | None]:
        """Dedup one Drive CSV against existing datasets by ``drive_file_id`` + ``drive_md5``.

        Returns ``(outcome, dataset_id_to_process | None)`` where outcome is one of
        ``created`` / ``superseded`` / ``skipped``. Like Option A, when Drive reports an
        unchanged md5 we skip WITHOUT downloading; we only fetch bytes when the file is new,
        changed, or Drive omitted its checksum (then we hash the content to be sure).
        """
        existing = await s.scalar(
            select(Dataset)
            .where(Dataset.drive_file_id == drive_file.file_id)
            .order_by(Dataset.created_at.desc())
            .limit(1)
        )
        if (existing is not None and drive_file.md5 is not None
                and existing.drive_md5 == drive_file.md5):
            return "skipped", None

        data = await self._drive_client().download(token, drive_file.file_id)
        new_md5 = drive_file.md5 or hashlib.md5(data).hexdigest()
        if existing is not None:
            if existing.drive_md5 == new_md5:  # Drive omitted md5; content hash matches → no-op
                return "skipped", None
            ds_id = await self._create_from_drive(
                data=data, name=drive_file.name, drive_file=drive_file, supersedes=existing.id
            )
            return "superseded", ds_id
        ds_id = await self._create_from_drive(
            data=data, name=drive_file.name, drive_file=drive_file
        )
        return "created", ds_id

    # ── shared-Drive plumbing (via the DriveClient + crypto adapters, NOT ingestion) ──
    def _drive_client(self) -> DriveClient:
        if self._drive is None:  # pragma: no cover - guarded by the route/worker wiring
            raise InvalidInputError("drive_client_not_configured")
        return self._drive

    async def _require_connection(self, s: AsyncSession) -> GoogleConnection:
        conn = await s.scalar(
            select(GoogleConnection).where(GoogleConnection.status == "active").limit(1)
        )
        if conn is None:
            raise InvalidInputError("no_active_connection")
        return conn

    async def _get_access_token(self, s: AsyncSession, conn: GoogleConnection) -> str:
        """Refresh + return an access token. On auth failure mark the conn stale + raise.

        Deliberately a small copy of ``IngestionService.get_access_token`` — both decrypt with
        the shared ``crypto`` adapter and refresh via the shared ``DriveClient``; the universe
        slice must not import the ingestion slice.
        """
        if self._settings is None:  # pragma: no cover - guarded by the route/worker wiring
            raise InvalidInputError("settings_not_configured")
        refresh_token = crypto.decrypt_token(
            conn.refresh_token_enc, self._settings.token_encryption_key
        )
        try:
            bundle = await self._drive_client().refresh(refresh_token)
        except DriveAuthError:
            conn.status = "stale"
            await s.flush()
            raise
        return bundle.access_token

    async def _defer_process(self, dataset_id: uuid.UUID) -> None:
        """Post-commit, fail-soft: defer dataset processing onto the queue.

        Mirrors ``_defer_compute`` / ingestion's enqueue — a queue hiccup must not roll back
        a clean sync; the dataset is still recoverable (it is persisted at ``received``)."""
        from app.features.universe.tasks import enqueue_dataset

        try:
            await enqueue_dataset(dataset_id)
        except Exception as exc:  # noqa: BLE001 — queue failure must not undo a clean sync
            import logging

            logging.getLogger(__name__).warning(
                "universe.defer_process_failed dataset_id=%s error=%s", dataset_id, exc)

    # ── processing (called by the task; synchronous-fast) ─────────────────────
    async def process_dataset(self, dataset_id: uuid.UUID) -> None:
        """Parse + map + validate a dataset. Fail-closed: a bad CSV or an LLM/blob failure
        moves the dataset to the terminal ``blocked`` state with the error captured (mirrors
        ``PipelineService.process_document``), instead of stranding it in ``processing`` forever.
        Does NOT re-raise — the worker task logs; a permanent failure is a terminal state, not an
        infinitely-retried job.
        """
        async with self._sf() as s:
            ds = await self._get(s, dataset_id)
            ds.status = "processing"
            await s.commit()
            blob_ref = ds.blob_ref
        try:
            await self._process_body(dataset_id, blob_ref)
        except Exception as exc:  # noqa: BLE001 — fail-closed: record terminal state, don't re-raise
            await self._mark_processing_failed(dataset_id, exc)

    async def _process_body(self, dataset_id: uuid.UUID, blob_ref: str) -> None:
        """The unguarded processing steps (any raise here is caught by ``process_dataset``)."""
        raw = self._blobs.load(blob_ref)
        headers, rows = _read_csv(raw)
        mapping = await self._suggest_mapping(headers, rows)
        ambiguous = _mapping_ambiguous(mapping, headers, rows)
        async with self._sf() as s:
            ds = await self._get(s, dataset_id)
            ds.mapping_json = {"mapping": mapping.model_dump(), "auto_applied": not ambiguous}
            if ambiguous:
                ds.status = "needs_review"
                await s.commit()
                return
            await s.commit()
        await self._validate_and_persist(dataset_id, mapping)

    async def _mark_processing_failed(self, dataset_id: uuid.UUID, exc: Exception) -> None:
        """Move a dataset to the terminal ``blocked`` state, capturing the failure as a synthetic
        single-blocker ValidationReport so the existing UI surfaces it (mirrors process_document's
        ``status='error'`` + recorded reason). A fresh transaction in case the failing step left a
        poisoned session."""
        import logging

        logging.getLogger(__name__).warning(
            "universe.process_failed dataset_id=%s error=%s", dataset_id, exc)
        report = ValidationReport(
            issues=[ValidationIssue(
                severity="blocker", rule="processing_failed",
                detail=f"{type(exc).__name__}: {exc}")],
            fix_changelog=[], n_funds=0, n_returns=0, blockers=1, warnings=0, fixes=0,
        )
        async with self._sf() as s:
            ds = await self._get(s, dataset_id)
            ds.status = "blocked"
            ds.validation_report_json = report.model_dump()
            await s.commit()

    async def confirm_mapping(self, dataset_id: uuid.UUID, mapping: HeaderMapping,
                              *, unit_overrides: dict[str, str]) -> None:
        async with self._sf() as s:
            ds = await self._get(s, dataset_id)
            if ds.status not in ("needs_review", "blocked"):
                raise _ConflictError(f"dataset is {ds.status}; nothing to confirm")
            ds.mapping_json = {"mapping": mapping.model_dump(), "auto_applied": False,
                               "unit_overrides": unit_overrides}
            await s.commit()
        await self._validate_and_persist(dataset_id, mapping, unit_overrides=unit_overrides)

    # ── reads ─────────────────────────────────────────────────────────────────
    async def list_datasets(self) -> DatasetList:
        async with self._sf() as s:
            res = await s.execute(select(Dataset).order_by(Dataset.created_at.desc()))
            datasets = list(res.scalars())
            counts: dict[uuid.UUID, int] = {
                ds_id: n for ds_id, n in (await s.execute(
                    select(UniverseFund.dataset_id, func.count(UniverseFund.id))
                    .group_by(UniverseFund.dataset_id))).all()
            }
        return DatasetList(items=[
            DatasetSummary(id=d.id, name=d.name, source=d.source, status=d.status,
                           n_funds=counts.get(d.id, 0), created_at=d.created_at.isoformat())
            for d in datasets
        ])

    async def get_dataset(self, dataset_id: uuid.UUID) -> DatasetDetail:
        async with self._sf() as s:
            ds = await self._get(s, dataset_id)
        mj = ds.mapping_json or {}
        return DatasetDetail(
            id=ds.id, name=ds.name, source=ds.source, status=ds.status,
            mapping=HeaderMapping.model_validate(mj["mapping"]) if "mapping" in mj else None,
            mapping_auto_applied=mj.get("auto_applied"),
            validation=ValidationReport.model_validate(ds.validation_report_json)
            if ds.validation_report_json else None,
            created_at=ds.created_at.isoformat(),
        )

    async def dataset_funds(self, dataset_id: uuid.UUID) -> DatasetFunds:
        async with self._sf() as s:
            await self._get(s, dataset_id)
            res = await s.execute(
                select(UniverseFund, func.count(UniverseReturn.id))
                .outerjoin(UniverseReturn, UniverseReturn.universe_fund_id == UniverseFund.id)
                .where(UniverseFund.dataset_id == dataset_id)
                .group_by(UniverseFund.id).order_by(UniverseFund.source_row)
            )
            pairs = res.all()
        return DatasetFunds(dataset_id=dataset_id, items=[
            UniverseFundRow(id=f.id, name=f.name, strategy=f.strategy, n_months=n,
                            aum_musd=_as_float((f.fee_terms or {}).get("aum_musd")),
                            fee_terms=f.fee_terms or {}, liquidity_terms=f.liquidity_terms or {})
            for f, n in pairs
        ])

    # ── internals ─────────────────────────────────────────────────────────────
    async def _get(self, s: AsyncSession, dataset_id: uuid.UUID) -> Dataset:
        ds = await s.get(Dataset, dataset_id)
        if ds is None:
            raise NotFoundError("dataset not found", dataset_id=str(dataset_id))
        return ds

    async def _suggest_mapping(self, headers: list[str], rows: list[list[str]]) -> HeaderMapping:
        samples = {h: [r[i] for r in rows[:5] if i < len(r)] for i, h in enumerate(headers)}
        user = "HEADERS AND SAMPLE VALUES:\n" + "\n".join(
            f"- {h!r}: {v}" for h, v in samples.items())
        result = await self._llm.extract_structured(
            schema=HeaderMapping, system=_MAPPING_SYSTEM, user_text=user, model=MAPPING_MODEL)
        return result.parsed

    async def _validate_and_persist(self, dataset_id: uuid.UUID, mapping: HeaderMapping,
                                    *, unit_overrides: dict[str, str] | None = None) -> None:
        async with self._sf() as s:
            ds = await self._get(s, dataset_id)
            raw = self._blobs.load(ds.blob_ref)
            headers, rows = _read_csv(raw)
            report, funds = _validate(headers, rows, mapping, unit_overrides or {})
            # replace any previous parse of this dataset (re-confirm of a blocked dataset):
            # children first — no ORM cascades configured (A's style), FK order matters
            old_ids = [f.id for f in (await s.execute(
                select(UniverseFund).where(UniverseFund.dataset_id == dataset_id)
            )).scalars()]
            if old_ids:
                await s.execute(sa_delete(UniverseReturn)
                                .where(UniverseReturn.universe_fund_id.in_(old_ids)))
                await s.execute(sa_delete(UniverseFund).where(UniverseFund.id.in_(old_ids)))
            for fund in funds:
                uf = UniverseFund(dataset_id=dataset_id, name=fund.name, strategy=fund.strategy,
                                  liquidity_terms=fund.liquidity_terms, fee_terms=fund.fee_terms,
                                  qualitative_notes=fund.notes, source_row=fund.source_row)
                s.add(uf)
                await s.flush()
                # uq_universe_return is (fund, month): a duplicate-month collision is already
                # reported as a blocker — keep the first cell so the insert stays legal.
                seen_months: set[date] = set()
                for r in fund.returns:
                    if r.month in seen_months:
                        continue
                    seen_months.add(r.month)
                    s.add(UniverseReturn(universe_fund_id=uf.id, month=r.month,
                                         return_decimal=r.value, raw_value=r.raw,
                                         source_row=r.row, source_col=r.col, issues=r.issues))
            ds.validation_report_json = report.model_dump()
            ds.status = "blocked" if report.blockers else "validated"
            await s.commit()
            became_validated = ds.status == "validated"
        if became_validated:
            await self._defer_compute(dataset_id)

    async def _defer_compute(self, dataset_id: uuid.UUID) -> None:
        """Post-commit, fail-soft: defer metric computation once a dataset is validated.

        Mirrors ingestion's enqueue pattern — a queue hiccup must never roll back a clean
        validation, so any defer failure is swallowed (the dataset is recomputable via the
        recompute endpoint)."""
        from app.features.metrics.tasks import enqueue_compute_metrics

        try:
            await enqueue_compute_metrics(dataset_id)
        except Exception as exc:  # noqa: BLE001 — queue failure must not undo a clean validation
            import logging

            logging.getLogger(__name__).warning(
                "universe.defer_compute_failed dataset_id=%s error=%s", dataset_id, exc)


# ── pure helpers (module-level; unit-tested through the service) ─────────────
@dataclass
class _ParsedReturn:
    month: date
    value: float
    raw: str
    row: int
    col: str
    issues: list[str] | None = None


@dataclass
class _ParsedFund:
    name: str
    strategy: str | None
    source_row: int
    fee_terms: dict[str, object] = field(default_factory=dict)
    liquidity_terms: dict[str, object] = field(default_factory=dict)
    notes: str | None = None
    returns: list[_ParsedReturn] = field(default_factory=list)


def _as_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _accepts_csv(drive_file: DriveFile) -> bool:
    """A Drive file is an ingestible fund-universe CSV by mimeType OR a ``.csv`` filename."""
    return (drive_file.mime_type in _CSV_MIME_EXACT
            or drive_file.name.lower().endswith(".csv"))


def _read_csv(raw: bytes) -> tuple[list[str], list[list[str]]]:
    """pandas, server-side, dtype=str so raw cell strings survive for provenance.

    Bad input is the user's fault, not ours: a non-UTF-8 encoding, a ragged/malformed CSV,
    or a header-only file all surface as InvalidInputError (HTTP 422) — never an unhandled
    UnicodeDecodeError/ParserError (which would 500 and leave the dataset stuck in 'processing').
    """
    import pandas as pd
    from pandas.errors import EmptyDataError, ParserError

    try:
        frame = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, header=None,
                            skip_blank_lines=True)
    except (UnicodeDecodeError, ParserError, EmptyDataError) as exc:
        raise InvalidInputError("could not parse CSV (encoding or row-shape problem)",
                                reason=type(exc).__name__) from exc
    table = [[str(c) for c in row] for row in frame.itertuples(index=False)]
    table = [row for row in table if any(c.strip() for c in row)]
    if len(table) < 2:
        raise InvalidInputError("CSV has no data rows")
    return table[0], table[1:]


def _pooled_return_values(mapping: HeaderMapping, headers: list[str],
                          rows: list[list[str]]) -> list[float]:
    """All parseable return-cell values across every return_month column.

    Unit inference is POOLED across the whole return block (not per month column):
    a real universe CSV reports all returns in one unit, and per-column inference
    misfires on quiet months (0.8-as-percent looks like a plausible decimal)."""
    col_idx = {h: i for i, h in enumerate(headers)}
    vals: list[float] = []
    for m in mapping.mappings:
        if m.canonical != "return_month" or m.source_header not in col_idx:
            continue
        i = col_idx[m.source_header]
        vals.extend(v for r in rows if i < len(r)
                    if (v := cn.parse_cell(r[i]).value) is not None)
    return vals


def _mapping_ambiguous(mapping: HeaderMapping, headers: list[str],
                       rows: list[list[str]]) -> bool:
    if any(m.confidence != "high" for m in mapping.mappings):
        return True
    return cn.detect_unit_scale(
        _pooled_return_values(mapping, headers, rows), header="").ambiguous


def _validate(headers: list[str], rows: list[list[str]], mapping: HeaderMapping,
              unit_overrides: dict[str, str]) -> tuple[ValidationReport, list[_ParsedFund]]:
    issues: list[ValidationIssue] = []
    changelog: list[str] = []
    col_idx = {h: i for i, h in enumerate(headers)}
    by_canon: dict[str, str] = {m.canonical: m.source_header for m in mapping.mappings
                                if m.canonical not in ("return_month", "ignore")}
    month_cols = [(m.source_header, m.month) for m in mapping.mappings
                  if m.canonical == "return_month" and m.month]

    # unit inference: POOLED across the whole return block ("__returns__" override wins)
    pooled = _pooled_return_values(mapping, headers, rows)
    if (ov := unit_overrides.get("__returns__")) is not None:
        factor = _UNIT_FACTORS[ov]
        unit = ov
        changelog.append(f"unit override for return block: {ov}")
    else:
        guess = cn.detect_unit_scale(pooled, header="")
        factor, unit = guess.factor, guess.unit
    if factor != 1.0:
        changelog.append(f"converted {len(pooled)} return values from {unit} to decimal")
        issues.append(ValidationIssue(severity="fix_applied", rule="unit_conversion",
                                      detail=f"return block: {unit} → decimal"))

    def cell(row: list[str], canon: str) -> str:
        h = by_canon.get(canon)
        i = col_idx.get(h) if h else None
        return row[i].strip() if i is not None and i < len(row) else ""

    funds: list[_ParsedFund] = []
    for row_i0, row in enumerate(rows):
        # source_row is the 1-based data-row number with the header counted as row 0, so the
        # first data row is 1. (It equals the physical CSV line only when no blank rows were
        # dropped upstream by _read_csv; provenance points at the data row, not the file line.)
        row_i = row_i0 + 1
        name = cell(row, "fund_name")
        if not name:
            issues.append(ValidationIssue(severity="blocker", rule="missing_fund_name",
                                          detail=f"row {row_i}: no fund name", row=row_i))
            continue
        fund = _ParsedFund(
            name=name, strategy=cell(row, "strategy") or None, source_row=row_i,
            notes=cell(row, "notes") or None,
            fee_terms=_num_terms(row, cell, ("management_fee_pct", "incentive_fee_pct",
                                             "aum_musd")),
            liquidity_terms={"redemption_frequency": cell(row, "redemption_frequency") or None,
                             **_num_terms(row, cell, ("notice_days", "gate_pct",
                                                      "lockup_months"))},
        )
        months_seen: list[str] = []
        for header, month in month_cols:
            i = col_idx[header]
            raw_cell = row[i] if i < len(row) else ""
            parsed = cn.parse_cell(raw_cell)
            if parsed.value is None:
                if "empty" not in parsed.fixes:
                    issues.append(ValidationIssue(severity="warning", rule="non_numeric_cell",
                                                  detail=f"{name} {month}: {raw_cell!r}",
                                                  fund=name, column=header, row=row_i))
                continue
            for fx in parsed.fixes:
                changelog.append(f"{name} {month}: fix {fx} ({raw_cell!r})")
            value = parsed.value * factor
            if not -0.95 <= value <= 3.0:
                issues.append(ValidationIssue(severity="warning", rule="implausible_return",
                                              detail=f"{name} {month}: {value:.4f}",
                                              fund=name, column=header, row=row_i))
            fund.returns.append(_ParsedReturn(
                month=date.fromisoformat(month + "-01"), value=value, raw=raw_cell,
                row=row_i, col=month, issues=parsed.fixes or None))
            months_seen.append(month)
        for gap in cn.missing_months(months_seen):
            issues.append(ValidationIssue(severity="warning", rule="missing_month",
                                          detail=f"{name}: no return for {gap}", fund=name))
        for dup in cn.duplicate_months(months_seen):
            issues.append(ValidationIssue(severity="blocker", rule="duplicate_month",
                                          detail=f"{name}: duplicated month {dup}", fund=name))
        if len(months_seen) < 12:
            issues.append(ValidationIssue(severity="warning", rule="short_track",
                                          detail=f"{name}: only {len(months_seen)} months "
                                                 "(no annualization)", fund=name))
        funds.append(fund)

    # duplicate funds: identical fingerprints (blocker) or high name similarity (warning)
    seen_fp: dict[str, str] = {}
    for f in funds:
        fp = fingerprint(f.name)
        if fp in seen_fp:
            issues.append(ValidationIssue(severity="blocker", rule="duplicate_fund",
                                          detail=f"{f.name!r} duplicates {seen_fp[fp]!r}",
                                          fund=f.name))
        else:
            for other in seen_fp.values():
                if similarity(f.name, other) >= _DUP_NAME_THRESHOLD:
                    issues.append(ValidationIssue(severity="warning", rule="near_duplicate_fund",
                                                  detail=f"{f.name!r} ~ {other!r}", fund=f.name))
            seen_fp[fp] = f.name

    n_returns = sum(len(f.returns) for f in funds)
    report = ValidationReport(
        issues=issues, fix_changelog=changelog, n_funds=len(funds), n_returns=n_returns,
        blockers=sum(1 for i in issues if i.severity == "blocker"),
        warnings=sum(1 for i in issues if i.severity == "warning"),
        fixes=sum(1 for i in issues if i.severity == "fix_applied"),
    )
    return report, funds


def _num_terms(row: list[str], cell: Callable[[list[str], str], str],
               keys: tuple[str, ...]) -> dict[str, object]:
    out: dict[str, object] = {}
    for k in keys:
        raw = cell(row, k)
        if raw:
            parsed = cn.parse_cell(raw)
            if parsed.value is not None:
                out[k] = parsed.value
    return out
