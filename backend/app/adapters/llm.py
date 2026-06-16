"""OpenAI adapter (LLMClient protocol) — Responses API, structured outputs, tools, embeddings.

Built against the verified June-2026 surface and introspected
against openai-python 2.41.x:
  * ``responses.parse(text_format=Schema, ...)`` → ``.output_parsed`` (typed) + ``.usage``.
  * PDFs ride in as an ``input_file`` content part (base64 data URI) before the prompt text.
  * System prompt via ``instructions=`` (static-first ⇒ automatic prompt caching).
  * ``prompt_cache_key``, ``reasoning``, ``include``, ``top_logprobs`` are first-class kwargs.

Every call is gated by an ``asyncio.Semaphore`` and timed; ``openai.APIError`` is
translated to ``app.core.errors.ExternalServiceError`` so the rest of the app sees
one exception family.
"""
from __future__ import annotations

import asyncio
import base64
import math
import time
from typing import TYPE_CHECKING, Any

import openai
from openai import AsyncOpenAI

from app.adapters.protocols import (
    LLMUsage,
    StructuredResult,
    ToolCall,
    ToolSpec,
    ToolTurn,
)
from app.core.errors import ExternalServiceError
from app.core.settings import Settings

if TYPE_CHECKING:
    from pydantic import BaseModel

# (uncached_input, cached_input, output) USD per 1M tokens — OpenAI list prices (verified June 2026).
PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-5.4": (2.50, 0.25, 15.00),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "gpt-5.4-nano": (0.20, 0.02, 1.25),
    "text-embedding-3-small": (0.02, 0.0, 0.0),
}

_LOGPROBS_INCLUDE = "message.output_text.logprobs"


def _cost_usd(model: str, *, uncached_in: int, cached: int, out: int) -> float:
    """Per-1M-token pricing; unknown models cost 0 (never crash on a new model id)."""
    price = PRICES.get(model)
    if price is None:
        return 0.0
    in_rate, cached_rate, out_rate = price
    return (uncached_in * in_rate + cached * cached_rate + out * out_rate) / 1e6


class OpenAILLMClient:
    """Async OpenAI client wrapper implementing the LLMClient protocol."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(api_key=settings.openai_api_key)
        self._sem = asyncio.Semaphore(settings.llm_concurrency)

    # ── structured extraction ──────────────────────────────────────────────────
    async def extract_structured(
        self,
        *,
        schema: type[BaseModel],
        system: str,
        user_text: str | None = None,
        pdf_bytes: bytes | None = None,
        pdf_name: str = "document.pdf",
        model: str,
        effort: str | None = None,
        want_logprobs: bool = False,
        prompt_cache_key: str | None = None,
    ) -> StructuredResult[Any]:
        content: list[dict[str, Any]] = []
        if pdf_bytes is not None:
            b64 = base64.b64encode(pdf_bytes).decode("ascii")
            # PDF first so the (volatile) prompt text trails the (often reused) document.
            content.append(
                {
                    "type": "input_file",
                    "filename": pdf_name,
                    "file_data": f"data:application/pdf;base64,{b64}",
                }
            )
        content.append({"type": "input_text", "text": user_text or ""})
        input_items: list[dict[str, Any]] = [{"role": "user", "content": content}]

        kwargs: dict[str, Any] = {
            "model": model,
            "input": input_items,
            "text_format": schema,
            "instructions": system,
        }
        if effort is not None:
            kwargs["reasoning"] = {"effort": effort}
        if prompt_cache_key is not None:
            kwargs["prompt_cache_key"] = prompt_cache_key
        if want_logprobs:
            kwargs["include"] = [_LOGPROBS_INCLUDE]
            kwargs["top_logprobs"] = 0

        start = time.perf_counter()
        async with self._sem:
            try:
                response = await self._client.responses.parse(**kwargs)
            except openai.APIError as exc:
                raise ExternalServiceError(f"OpenAI extract_structured failed: {exc}") from exc
        latency_ms = int((time.perf_counter() - start) * 1000)

        usage = self._usage(model, response, latency_ms)
        confidence = self._logprob_confidence(response) if want_logprobs else None
        return StructuredResult(parsed=response.output_parsed, usage=usage, logprob_confidence=confidence)

    # ── tool-calling turn ──────────────────────────────────────────────────────
    async def tool_turn(
        self,
        *,
        system: str,
        input_items: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        effort: str | None = None,
    ) -> ToolTurn:
        tool_params: list[dict[str, Any]] = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
                "strict": True,
            }
            for t in tools
        ]
        kwargs: dict[str, Any] = {
            "model": model,
            "instructions": system,
            "input": input_items,
            "tools": tool_params,
        }
        if effort is not None:
            kwargs["reasoning"] = {"effort": effort}

        start = time.perf_counter()
        async with self._sem:
            try:
                response = await self._client.responses.create(**kwargs)
            except openai.APIError as exc:
                raise ExternalServiceError(f"OpenAI tool_turn failed: {exc}") from exc
        latency_ms = int((time.perf_counter() - start) * 1000)

        tool_calls: list[ToolCall] = []
        texts: list[str] = []
        for item in response.output:
            item_type = getattr(item, "type", None)
            if item_type == "function_call":
                tool_calls.append(
                    ToolCall(call_id=item.call_id, name=item.name, arguments=item.arguments)
                )
            elif item_type == "message":
                for part in getattr(item, "content", []) or []:
                    if getattr(part, "type", None) == "output_text":
                        texts.append(part.text)

        text = "".join(texts) if texts else None
        usage = self._usage(model, response, latency_ms)
        return ToolTurn(tool_calls=tool_calls, text=text, usage=usage, response_id=response.id)

    # ── embeddings ─────────────────────────────────────────────────────────────
    async def embed(self, texts: list[str]) -> list[list[float]]:
        async with self._sem:
            try:
                response = await self._client.embeddings.create(
                    model=self._settings.model_embed, input=texts
                )
            except openai.APIError as exc:
                raise ExternalServiceError(f"OpenAI embed failed: {exc}") from exc
        return [item.embedding for item in response.data]

    # ── helpers ────────────────────────────────────────────────────────────────
    @staticmethod
    def _usage(model: str, response: Any, latency_ms: int) -> LLMUsage:
        raw = getattr(response, "usage", None)
        input_tokens = int(getattr(raw, "input_tokens", 0) or 0)
        output_tokens = int(getattr(raw, "output_tokens", 0) or 0)
        details = getattr(raw, "input_tokens_details", None)
        cached = int(getattr(details, "cached_tokens", 0) or 0)
        uncached_in = max(input_tokens - cached, 0)
        return LLMUsage(
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached,
            cost_usd=_cost_usd(model, uncached_in=uncached_in, cached=cached, out=output_tokens),
            latency_ms=latency_ms,
        )

    @staticmethod
    def _logprob_confidence(response: Any) -> float | None:
        """Mean of ``exp(logprob)`` over output-text token logprobs; None when absent."""
        probs: list[float] = []
        for item in getattr(response, "output", []) or []:
            if getattr(item, "type", None) != "message":
                continue
            for part in getattr(item, "content", []) or []:
                if getattr(part, "type", None) != "output_text":
                    continue
                for lp in getattr(part, "logprobs", None) or []:
                    logprob = getattr(lp, "logprob", None)
                    if logprob is not None:
                        probs.append(math.exp(logprob))
        if not probs:
            return None
        return sum(probs) / len(probs)
