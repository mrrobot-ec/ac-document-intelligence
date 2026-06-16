"""Public market-data adapter (MarketDataClient protocol) — FRED + Yahoo.

FRED via plain ``httpx`` JSON GET (free ``FRED_API_KEY``); Yahoo via ``yfinance`` run in a
thread (its API is synchronous). Both are best-effort: the benchmarks service wraps every call
in try/except and falls back to the committed snapshot, so any failure here surfaces as an
``ExternalServiceError`` the service catches — it must never crash the worker.

Conventions (verified June 2026):
* FRED ``series/observations`` with ``frequency=m&aggregation_method=eop`` → month-end levels;
  values are STRINGS and missing values come through as ``"."`` (both handled).
* Yahoo adjusted close (``auto_adjust=True``, the yfinance default) ≈ total-return proxy;
  month-end ratios → ``pct_change`` → drop the first (NaN) month.
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.adapters.protocols import MarketDataClient
from app.core.errors import ExternalServiceError
from app.core.settings import Settings

_FRED_ENDPOINT = "https://api.stlouisfed.org/fred/series/observations"


class HttpMarketDataClient(MarketDataClient):
    """Real implementation. One shared AsyncClient for FRED; yfinance owns its own session."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(timeout=30.0)

    async def close(self) -> None:  # pragma: no cover - lifecycle parity with GoogleDriveClient
        await self._client.aclose()

    async def fred_monthly(self, series_id: str) -> dict[str, float]:
        key = self._settings.fred_api_key
        if not key:
            raise ExternalServiceError("FRED_API_KEY not set", series_id=series_id)
        params = {
            "series_id": series_id,
            "api_key": key,
            "file_type": "json",
            "frequency": "m",
            "aggregation_method": "eop",
        }
        try:
            resp = await self._client.get(_FRED_ENDPOINT, params=params)
        except httpx.HTTPError as exc:  # pragma: no cover - network failure
            raise ExternalServiceError(f"FRED unreachable: {exc}", series_id=series_id) from exc
        if resp.status_code >= 400:
            raise ExternalServiceError(
                f"FRED error {resp.status_code}", series_id=series_id
            )
        body = self._json(resp)
        observations = body.get("observations")
        if not isinstance(observations, list):
            raise ExternalServiceError("FRED payload missing observations", series_id=series_id)
        out: dict[str, float] = {}
        for obs in observations:
            value = obs.get("value")
            date = obs.get("date")
            if value in (None, ".") or not isinstance(date, str):
                continue  # FRED's "." missing-value sentinel
            try:
                out[date[:7]] = float(value)
            except (TypeError, ValueError):
                continue
        return out

    async def yahoo_monthly_returns(self, ticker: str) -> dict[str, float]:
        return await asyncio.to_thread(self._yahoo_sync, ticker)

    @staticmethod
    def _yahoo_sync(ticker: str) -> dict[str, float]:  # pragma: no cover - real network/yfinance
        import yfinance as yf

        hist = yf.Ticker(ticker).history(period="10y", interval="1mo", auto_adjust=True)
        close = hist["Close"]
        returns = close.pct_change().dropna()
        out: dict[str, float] = {}
        for ts, value in returns.items():
            out[f"{ts.year:04d}-{ts.month:02d}"] = float(value)
        if not out:
            raise ExternalServiceError("Yahoo returned no monthly data", ticker=ticker)
        return out

    @staticmethod
    def _json(resp: httpx.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}
