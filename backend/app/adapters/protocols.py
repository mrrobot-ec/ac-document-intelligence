"""The two real seams (LLM, Drive) plus small infra protocols — faked in tests, injected via DI.

These are `typing.Protocol`s, not ABCs: implementations register nothing, tests pass fakes.
DTOs are frozen dataclasses so fakes and the real adapters share exact shapes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from app.core.errors import AppError

TModel = TypeVar("TModel", bound=BaseModel)


# ── LLM ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class LLMUsage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


@dataclass(frozen=True)
class StructuredResult[TModel]:
    parsed: TModel
    usage: LLMUsage
    # mean token probability over the output, None when logprobs unavailable
    logprob_confidence: float | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema, additionalProperties=False, strict


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: str  # raw JSON string — caller parses


@dataclass(frozen=True)
class ToolTurn:
    """One model turn in an agent loop: either tool calls to execute, or final text."""
    tool_calls: list[ToolCall]
    text: str | None
    usage: LLMUsage
    response_id: str | None = None


class LLMClient(Protocol):
    async def extract_structured(
        self,
        *,
        schema: type[TModel],
        system: str,
        user_text: str | None = None,
        pdf_bytes: bytes | None = None,
        pdf_name: str = "document.pdf",
        model: str,
        effort: str | None = None,
        want_logprobs: bool = False,
        prompt_cache_key: str | None = None,
    ) -> StructuredResult[TModel]: ...

    async def tool_turn(
        self,
        *,
        system: str,
        input_items: list[dict[str, Any]],  # accumulated Responses-API input items
        tools: list[ToolSpec],
        model: str,
        effort: str | None = None,
    ) -> ToolTurn: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


# ── Google Drive ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TokenBundle:
    access_token: str
    refresh_token: str | None
    expires_at: datetime
    granted_scopes: str


@dataclass(frozen=True)
class DriveFile:
    file_id: str
    name: str
    mime_type: str
    md5: str | None
    size_bytes: int | None
    modified_at: datetime


@dataclass(frozen=True)
class DriveFolder:
    folder_id: str
    name: str


class DriveAuthError(AppError):
    """Raised on invalid_grant / revoked tokens — callers mark the connection stale.

    An ``AppError`` (409 ``drive_auth_expired``) so it is mapped by the global
    AppError→problem-details handler: an expired/revoked token on the unwrapped paths
    (``GET /api/google/folders``, ``GET /api/google/callback``) returns a 409 problem the UI
    can render as a "Reconnect" CTA, instead of a bare HTTP 500. The status mirrors how the
    connection is marked ``stale`` — the grant must be re-authorized, not retried."""

    status_code = 409
    code = "drive_auth_expired"


class DriveClient(Protocol):
    def auth_url(self, state: str) -> str: ...
    async def exchange_code(self, code: str) -> TokenBundle: ...
    async def refresh(self, refresh_token: str) -> TokenBundle: ...
    async def list_folders(self, access_token: str) -> list[DriveFolder]: ...
    async def list_folder_files(self, access_token: str, folder_id: str) -> list[DriveFile]: ...
    async def download(self, access_token: str, file_id: str) -> bytes: ...
    async def revoke(self, token: str) -> None: ...


# ── Market data (benchmarks) ─────────────────────────────────────────────────
class MarketDataClient(Protocol):
    """Public market-data seam: FRED (free key) + Yahoo (yfinance). Network = boundary;
    everything downstream of the benchmarks service is testable with FakeMarketData."""

    async def fred_monthly(self, series_id: str) -> dict[str, float]:
        """YYYY-MM -> raw monthly value (e.g. annualized yield % for DGS3MO)."""
        ...

    async def yahoo_monthly_returns(self, ticker: str) -> dict[str, float]:
        """YYYY-MM -> decimal monthly total return (adjusted-close pct change)."""
        ...


# ── Infra ────────────────────────────────────────────────────────────────────
class BlobStore(Protocol):
    def save(self, data: bytes, suffix: str = "") -> str: ...
    def load(self, ref: str) -> bytes: ...


class Clock(Protocol):
    def now(self) -> datetime: ...


@dataclass
class FakeRecorder:
    """Shared scratchpad fakes can append to in tests."""
    events: list[dict[str, Any]] = field(default_factory=list)
