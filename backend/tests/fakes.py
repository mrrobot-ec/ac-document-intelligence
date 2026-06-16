"""Boundary fakes implementing the Protocols in app/adapters/protocols.py.

Programmable + recording: tests queue results and assert on .calls afterwards.
These are the ONLY stand-ins allowed for business-logic tests; HTTP-level adapter
tests use respx instead.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from app.adapters.protocols import (
    DriveAuthError,
    DriveFile,
    DriveFolder,
    LLMUsage,
    StructuredResult,
    TokenBundle,
    ToolCall,
    ToolSpec,
    ToolTurn,
)
from app.core.errors import ExternalServiceError

_USAGE = LLMUsage(model="fake", input_tokens=100, output_tokens=20, cost_usd=0.001, latency_ms=5)


@dataclass
class FakeLLM:
    """Queue parsed objects per schema name; embed() is deterministic from text hash."""

    queued: dict[str, list[Any]] = field(default_factory=dict)
    tool_turns: list[ToolTurn] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    logprob_confidence: float | None = 0.93

    def queue(self, parsed: BaseModel, *copies: BaseModel) -> None:
        name = type(parsed).__name__
        self.queued.setdefault(name, []).extend([parsed, *copies])

    def queue_tool_turn(self, *, tool_calls: list[ToolCall] | None = None, text: str | None = None) -> None:
        self.tool_turns.append(ToolTurn(tool_calls=tool_calls or [], text=text, usage=_USAGE))

    async def extract_structured(self, *, schema, system, user_text=None, pdf_bytes=None,
                                 pdf_name="document.pdf", model, effort=None, want_logprobs=False,
                                 prompt_cache_key=None) -> StructuredResult:
        self.calls.append({"kind": "extract", "schema": schema.__name__, "model": model,
                           "has_pdf": pdf_bytes is not None, "system": system, "user_text": user_text})
        bucket = self.queued.get(schema.__name__)
        if not bucket:
            raise AssertionError(f"FakeLLM: nothing queued for schema {schema.__name__}")
        parsed = bucket.pop(0)
        return StructuredResult(parsed=parsed, usage=_USAGE,
                                logprob_confidence=self.logprob_confidence if want_logprobs else None)

    async def tool_turn(self, *, system, input_items, tools: list[ToolSpec], model, effort=None) -> ToolTurn:
        self.calls.append({"kind": "tool_turn", "model": model, "n_items": len(input_items),
                           "tools": [t.name for t in tools], "system": system})
        if not self.tool_turns:
            raise AssertionError("FakeLLM: no tool turns queued")
        return self.tool_turns.pop(0)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append({"kind": "embed", "n": len(texts)})
        out: list[list[float]] = []
        for t in texts:
            h = hashlib.sha256(t.encode()).digest()
            out.append([(b - 128) / 128.0 for b in h] * 48)  # 32*48 = 1536 dims
        return out


@dataclass
class FakeDrive:
    files: dict[str, list[DriveFile]] = field(default_factory=dict)   # folder_id -> files
    blobs: dict[str, bytes] = field(default_factory=dict)             # file_id -> content
    folders: list[DriveFolder] = field(default_factory=list)
    fail_refresh: bool = False
    fail_revoke: bool = False
    calls: list[str] = field(default_factory=list)

    def auth_url(self, state: str) -> str:
        return f"https://accounts.google.example/auth?state={state}"

    async def exchange_code(self, code: str) -> TokenBundle:
        self.calls.append(f"exchange:{code}")
        return TokenBundle("at-1", "rt-1", datetime.now(UTC) + timedelta(hours=1),
                           "https://www.googleapis.com/auth/drive.readonly")

    async def refresh(self, refresh_token: str) -> TokenBundle:
        self.calls.append(f"refresh:{refresh_token}")
        if self.fail_refresh:
            raise DriveAuthError("invalid_grant")
        return TokenBundle("at-2", refresh_token, datetime.now(UTC) + timedelta(hours=1),
                           "https://www.googleapis.com/auth/drive.readonly")

    async def list_folders(self, access_token: str) -> list[DriveFolder]:
        return list(self.folders)

    async def list_folder_files(self, access_token: str, folder_id: str) -> list[DriveFile]:
        self.calls.append(f"list:{folder_id}")
        return list(self.files.get(folder_id, []))

    async def download(self, access_token: str, file_id: str) -> bytes:
        self.calls.append(f"download:{file_id}")
        return self.blobs[file_id]

    async def revoke(self, token: str) -> None:
        self.calls.append(f"revoke:{token}")
        if self.fail_revoke:
            raise ExternalServiceError("revoke failed")


@dataclass
class FakeMarketData:
    """Dict-programmable MarketDataClient. ``fail=True`` forces the snapshot-fallback path
    (every call raises). ``.calls`` records (kind, id) tuples for assertions."""

    fred: dict[str, dict[str, float]] = field(default_factory=dict)   # series_id -> {YYYY-MM: value}
    yahoo: dict[str, dict[str, float]] = field(default_factory=dict)  # ticker -> {YYYY-MM: return}
    fail: bool = False
    calls: list[tuple[str, str]] = field(default_factory=list)

    async def fred_monthly(self, series_id: str) -> dict[str, float]:
        self.calls.append(("fred", series_id))
        if self.fail:
            raise ExternalServiceError("forced market-data failure", series_id=series_id)
        return dict(self.fred.get(series_id, {}))

    async def yahoo_monthly_returns(self, ticker: str) -> dict[str, float]:
        self.calls.append(("yahoo", ticker))
        if self.fail:
            raise ExternalServiceError("forced market-data failure", ticker=ticker)
        return dict(self.yahoo.get(ticker, {}))


@dataclass
class FakeClock:
    now_value: datetime = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)

    def __init__(self, now: datetime | None = None) -> None:
        self.now_value = now or datetime(2026, 6, 10, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.now_value


@dataclass
class MemBlobStore:
    data: dict[str, bytes] = field(default_factory=dict)

    def save(self, data: bytes, suffix: str = "") -> str:
        ref = f"mem://{hashlib.md5(data).hexdigest()}{suffix}"
        self.data[ref] = data
        return ref

    def load(self, ref: str) -> bytes:
        return self.data[ref]
