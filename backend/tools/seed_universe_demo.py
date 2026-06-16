"""Seed the dev ``docintel`` database with a demo Universe (Memo Builder) pair.

Makes the Option-B Universe screens render real data **without any API keys**: a
tiny ``_StaticLLM`` stands in for the OpenAI-backed header-mapping call, returning
the deterministic header→canonical mapping the committed sample CSV warrants (the
same shape ``tests/features/universe/test_sample_universe.py::full_mapping``
produces — reimplemented here, because tools must not import from ``tests/``).

Everything else is the *real* slice: a real ``Container()`` (settings → dev
``docintel`` DB + ``FsBlobStore``) and the real ``UniverseService`` running its
real ``process_dataset`` (CSV read → mapping → auto-gate → validate → persist).

Seeds two datasets, **idempotent by name** (skip if one already exists):

  1. ``"Demo universe — dirty (sample-data)"`` — the committed
     ``sample-data/universe/universe.csv`` as-is. Its trailing duplicate-month
     column collides with the in-grid 2024-06 column and the ``Cascade Long
     Fund``/``Cascade Long Fund Ltd`` pair are duplicates → the dataset ends
     **blocked** carrying the full validation report (the showpiece).
  2. ``"Demo universe — cleaned"`` — an in-memory cleaned copy: drop the trailing
     duplicate-month column **and** the ``Cascade Long Fund Ltd`` row → the
     dataset ends **validated** with 25 funds persisted.

Run from ``backend/``::

    uv run --no-sync python -m tools.seed_universe_demo

Reads ``DATABASE_URL`` from the environment via ``Settings`` (default: the local
compose DB on :5433). Re-running prints ``skipped (exists)`` for both datasets.
"""
from __future__ import annotations

import asyncio
import csv as _csv
import io
import pathlib
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Dataset
from app.adapters.protocols import LLMUsage, StructuredResult
from app.core.container import Container
from app.domain.csv_normalize import parse_month_header
from app.features.universe.read_models import ColumnMapping, HeaderMapping
from app.features.universe.service import UniverseService

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "sample-data" / "universe" / "universe.csv"

DIRTY_NAME = "Demo universe — dirty (2016-2026)"
CLEANED_NAME = "Demo universe — cleaned (2016-2026)"

# The fund whose name carries the institutional " Ltd" suffix and duplicates
# "Cascade Long Fund" — dropped in the cleaned copy to clear the duplicate-fund
# blocker. (Sourced from the committed manifest's duplicate_fund_pair flaw.)
DUP_FUND_NAME = "Cascade Long Fund Ltd"

# Static header→canonical map for the non-month columns the sample CSV uses.
# Month columns are parsed via parse_month_header (the domain helper) so the
# mapping tracks the real header formats ("2024-01", "Feb 2024", "03/2024", …).
_STATIC_HEADERS: dict[str, str] = {
    "Fund Name": "fund_name",
    "Strategy": "strategy",
    "Mgmt Fee %": "management_fee_pct",
    "Perf Fee %": "incentive_fee_pct",
    "Redemption": "redemption_frequency",
    "Notice (days)": "notice_days",
    "Gate %": "gate_pct",
    "Lock-up (mo)": "lockup_months",
    "AUM ($mm)": "aum_musd",
    "Notes": "notes",
}


def _mapping_for(csv_bytes: bytes) -> HeaderMapping:
    """The deterministic header mapping for *this* CSV's header row.

    Mirrors ``test_sample_universe.full_mapping``: the known fixed columns map by
    the static table; everything else is a month column (``return_month`` +
    ``month=YYYY-MM``). Built per-CSV so the cleaned copy (one fewer column) gets
    its own correct mapping.
    """
    headers = next(_csv.reader(io.StringIO(csv_bytes.decode())))
    cols: list[ColumnMapping] = []
    for h in headers:
        if h in _STATIC_HEADERS:
            cols.append(ColumnMapping(source_header=h, canonical=_STATIC_HEADERS[h],
                                      confidence="high"))
            continue
        month = parse_month_header(h)
        if not month:
            raise ValueError(f"unmappable header {h!r} in {CSV_PATH.name}")
        cols.append(ColumnMapping(source_header=h, canonical="return_month",
                                  month=month, confidence="high"))
    return HeaderMapping(mappings=cols)


def _clean_csv(csv_bytes: bytes) -> bytes:
    """In-memory cleaned copy: drop the trailing duplicate-month column AND the
    ``Cascade Long Fund Ltd`` row.

    The committed CSV's last column is a second ``Jun 2024`` that parses to the
    same month as the in-grid ``06/2024`` (a duplicate-month blocker), and the
    final data row duplicates ``Cascade Long Fund``. Removing both yields a
    universe that passes validation (25 funds).
    """
    rows = list(_csv.reader(io.StringIO(csv_bytes.decode())))
    header, data = rows[0], rows[1:]

    # Identify the trailing duplicate-month column: the LAST column whose parsed
    # month already appears earlier in the header. (Don't hard-code the index —
    # derive it so the tool stays honest if the sample CSV changes.)
    seen_months: set[str] = set()
    drop_idx: int | None = None
    for i, h in enumerate(header):
        m = parse_month_header(h)
        if m is None:
            continue
        if m in seen_months:
            drop_idx = i  # keep the last collision (the trailing artifact column)
        else:
            seen_months.add(m)
    if drop_idx is None:
        raise ValueError("expected a duplicate-month column in the sample CSV")

    name_idx = header.index("Fund Name")

    def _strip(row: list[str]) -> list[str]:
        return [c for j, c in enumerate(row) if j != drop_idx]

    out_rows = [_strip(header)]
    for row in data:
        if name_idx < len(row) and row[name_idx].strip() == DUP_FUND_NAME:
            continue  # drop the duplicate-fund row
        out_rows.append(_strip(row))

    buf = io.StringIO()
    _csv.writer(buf, lineterminator="\n").writerows(out_rows)
    return buf.getvalue().encode()


class _StaticLLM:
    """A no-network ``LLMClient`` whose ``extract_structured`` returns a fixed
    ``HeaderMapping``. Only ``extract_structured`` is exercised by
    ``UniverseService``; the other protocol methods raise if ever called.
    """

    def __init__(self, mapping: HeaderMapping) -> None:
        self._mapping = mapping

    async def extract_structured(self, **_kwargs: object) -> StructuredResult[HeaderMapping]:
        # A real StructuredResult so the service's `.parsed` access (and any usage
        # bookkeeping) behaves exactly as with the live adapter.
        return StructuredResult(
            parsed=self._mapping,
            usage=LLMUsage(model="static-seed", input_tokens=0, output_tokens=0),
            logprob_confidence=None,
        )

    async def tool_turn(self, **_kwargs: object) -> object:  # pragma: no cover - unused
        raise NotImplementedError("_StaticLLM only maps headers")

    async def embed(self, texts: list[str]) -> list[list[float]]:  # pragma: no cover - unused
        raise NotImplementedError("_StaticLLM only maps headers")


async def _existing_id(sf: async_sessionmaker[AsyncSession], name: str) -> uuid.UUID | None:
    async with sf() as s:
        return (await s.execute(select(Dataset.id).where(Dataset.name == name))).scalar_one_or_none()


_TERMINAL = {"needs_review", "validated", "blocked", "ready", "archived"}


async def _seed_one(c: Container, *, name: str, csv_bytes: bytes) -> tuple[uuid.UUID, str, bool]:
    """Seed one dataset by name (idempotent). Returns (id, status, created_now).

    Skip only when the existing dataset reached a terminal state; a half-seeded
    dataset (crash between create and process → stuck received/processing) is
    completed by re-running process_dataset on it instead of being skipped.
    """
    sf = c.session_factory()
    svc = UniverseService(session_factory=sf, llm=_StaticLLM(_mapping_for(csv_bytes)),
                          blobs=c.blobs(), clock=c.clock())
    existing = await _existing_id(sf, name)
    if existing is not None:
        async with sf() as s:
            status = (await s.execute(
                select(Dataset.status).where(Dataset.id == existing))).scalar_one()
        if status in _TERMINAL:
            return existing, status, False
        await svc.process_dataset(existing)
        return existing, (await svc.get_dataset(existing)).status, True

    ds_id = await svc.create_from_upload(data=csv_bytes, name=name)
    await svc.process_dataset(ds_id)
    detail = await svc.get_dataset(ds_id)
    return ds_id, detail.status, True


async def main() -> None:
    raw = CSV_PATH.read_bytes()
    cleaned = _clean_csv(raw)

    c = Container()
    results: list[tuple[str, uuid.UUID, str, bool]] = []
    for name, data in ((DIRTY_NAME, raw), (CLEANED_NAME, cleaned)):
        ds_id, status, created = await _seed_one(c, name=name, csv_bytes=data)
        results.append((name, ds_id, status, created))

    print("seeded universe demo:")  # noqa: T201 — dev tool, intentional stdout
    for name, ds_id, status, created in results:
        tag = "created" if created else "skipped (exists)"
        print(  # noqa: T201 — dev tool, intentional stdout
            f"  • {name}\n      id={ds_id}  status={status}  [{tag}]\n"
            f"      http://localhost:3000/universe/{ds_id}"
        )

    await c.engine().dispose()


if __name__ == "__main__":
    asyncio.run(main())
