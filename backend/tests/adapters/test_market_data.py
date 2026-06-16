"""HttpMarketDataClient: FRED over respx; Yahoo path via monkeypatch (no real network)."""
from __future__ import annotations

import httpx
import pytest
import respx

from app.adapters.market_data import HttpMarketDataClient
from app.core.errors import ExternalServiceError
from app.core.settings import Settings

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"


@pytest.fixture
def md_settings() -> Settings:
    return Settings(fred_api_key="testkey")


@pytest.fixture
async def client(md_settings: Settings):
    c = HttpMarketDataClient(md_settings)
    yield c
    await c.close()


# ── FRED ───────────────────────────────────────────────────────────────────────
@respx.mock
async def test_fred_monthly_happy(client: HttpMarketDataClient) -> None:
    route = respx.get(FRED_URL).mock(return_value=httpx.Response(200, json={
        "observations": [
            {"date": "2024-01-31", "value": "5.25"},
            {"date": "2024-02-29", "value": "5.30"},
            {"date": "2024-03-31", "value": "."},      # missing-value sentinel → skipped
            {"date": "2024-04-30", "value": "bad"},     # unparseable → skipped
            {"value": "5.40"},                            # no date → skipped
        ],
    }))
    out = await client.fred_monthly("DGS3MO")
    assert out == {"2024-01": 5.25, "2024-02": 5.30}
    # request carried the documented params
    sent = route.calls.last.request
    assert "series_id=DGS3MO" in str(sent.url)
    assert "aggregation_method=eop" in str(sent.url)
    assert "api_key=testkey" in str(sent.url)


async def test_fred_empty_key_raises() -> None:
    c = HttpMarketDataClient(Settings(fred_api_key=""))
    with pytest.raises(ExternalServiceError):
        await c.fred_monthly("DGS3MO")
    await c.close()


@respx.mock
async def test_fred_500_raises(client: HttpMarketDataClient) -> None:
    respx.get(FRED_URL).mock(return_value=httpx.Response(500, text="boom"))
    with pytest.raises(ExternalServiceError):
        await client.fred_monthly("SP500")


@respx.mock
async def test_fred_missing_observations_raises(client: HttpMarketDataClient) -> None:
    respx.get(FRED_URL).mock(return_value=httpx.Response(200, json={"error_code": 400}))
    with pytest.raises(ExternalServiceError):
        await client.fred_monthly("SP500")


@respx.mock
async def test_fred_non_json_body_raises(client: HttpMarketDataClient) -> None:
    # 200 with a non-JSON body → _json returns {} → missing observations → raises
    respx.get(FRED_URL).mock(return_value=httpx.Response(200, text="not json"))
    with pytest.raises(ExternalServiceError):
        await client.fred_monthly("SP500")


# ── Yahoo (monkeypatched yfinance; no real network) ────────────────────────────
async def test_yahoo_monthly_returns_via_thread(client, monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_sync(ticker: str) -> dict[str, float]:
        captured["ticker"] = ticker
        return {"2024-01": 0.012, "2024-02": -0.004}

    monkeypatch.setattr(HttpMarketDataClient, "_yahoo_sync", staticmethod(fake_sync))
    out = await client.yahoo_monthly_returns("^SP500TR")
    assert out == {"2024-01": 0.012, "2024-02": -0.004}
    assert captured["ticker"] == "^SP500TR"
