"""Insert-and-flush helpers for universe tests (mirrors tests/features/funds/seeding.py)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.orm import Dataset, UniverseFund, UniverseReturn


async def seed_dataset(s: AsyncSession, *, status: str = "validated", name: str = "u.csv",
                       source: str = "upload", blob_ref: str = "mem://x", **kw: Any) -> Dataset:
    ds = Dataset(name=name, source=source, status=status, blob_ref=blob_ref, **kw)
    s.add(ds)
    await s.flush()
    return ds


async def seed_universe_fund(s: AsyncSession, dataset_id: uuid.UUID, *, name: str = "Alpha Fund",
                             strategy: str = "Global Macro", source_row: int = 1,
                             **kw: Any) -> UniverseFund:
    f = UniverseFund(dataset_id=dataset_id, name=name, strategy=strategy,
                     source_row=source_row, **kw)
    s.add(f)
    await s.flush()
    return f


async def seed_universe_return(s: AsyncSession, fund_id: uuid.UUID, *, month: str, value: float,
                               source_row: int = 1) -> UniverseReturn:
    """One monthly return cell for a universe fund. ``month`` is 'YYYY-MM'."""
    r = UniverseReturn(universe_fund_id=fund_id, month=date.fromisoformat(month + "-01"),
                       return_decimal=value, raw_value=str(value), source_row=source_row,
                       source_col=month, issues=None)
    s.add(r)
    await s.flush()
    return r


async def seed_universe_returns(s: AsyncSession, fund_id: uuid.UUID,
                                returns: dict[str, float], *, source_row: int = 1) -> None:
    """Bulk-seed a month->value series for a fund (chronological insert)."""
    for month in sorted(returns):
        await seed_universe_return(s, fund_id, month=month, value=returns[month],
                                   source_row=source_row)
