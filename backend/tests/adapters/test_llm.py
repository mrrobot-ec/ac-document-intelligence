"""OpenAILLMClient over respx — realistic Responses-API JSON run through the real SDK.

The fixtures below are deserialized by ``openai.responses.parse`` / ``.create``; if a
shape were wrong the SDK would raise on parse, so these double as contract tests against
openai-python 2.41.x.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
from typing import Any

import httpx
import pytest
import respx
from pydantic import BaseModel

from app.adapters.llm import PRICES, OpenAILLMClient, _cost_usd
from app.adapters.protocols import ToolSpec
from app.core.errors import ExternalServiceError
from app.core.settings import Settings

RESPONSES_URL = "https://api.openai.com/v1/responses"
EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"


class Invoice(BaseModel):
    total: float
    vendor: str


@pytest.fixture
def llm_settings() -> Settings:
    return Settings(
        openai_api_key="sk-test",
        model_embed="text-embedding-3-small",
        llm_concurrency=4,
    )


@pytest.fixture
def client(llm_settings: Settings) -> OpenAILLMClient:
    return OpenAILLMClient(llm_settings)


# ── JSON fixture builders (shapes verified against the SDK) ─────────────────────
def _usage_block(*, input_tokens: int, cached: int, output_tokens: int) -> dict[str, Any]:
    return {
        "input_tokens": input_tokens,
        "input_tokens_details": {"cached_tokens": cached},
        "output_tokens": output_tokens,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": input_tokens + output_tokens,
    }


def _parsed_response(
    *,
    parsed: dict[str, Any],
    usage: dict[str, Any],
    logprobs: list[float] | None = None,
) -> dict[str, Any]:
    text_part: dict[str, Any] = {
        "type": "output_text",
        "text": json.dumps(parsed),
        "annotations": [],
    }
    if logprobs is not None:
        text_part["logprobs"] = [
            {"token": str(i), "logprob": lp, "bytes": [48 + i], "top_logprobs": []}
            for i, lp in enumerate(logprobs)
        ]
    return {
        "id": "resp_parse_1",
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "error": None,
        "incomplete_details": None,
        "instructions": "sys",
        "max_output_tokens": None,
        "model": "gpt-5.4",
        "output": [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [text_part],
            }
        ],
        "parallel_tool_calls": True,
        "temperature": 1.0,
        "tool_choice": "auto",
        "tools": [],
        "top_p": 1.0,
        "usage": usage,
        "metadata": {},
    }


def _tool_response(*, usage: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "resp_tool_1",
        "object": "response",
        "created_at": 1,
        "status": "completed",
        "error": None,
        "incomplete_details": None,
        "instructions": "sys",
        "max_output_tokens": None,
        "model": "gpt-5.4-mini",
        "output": [
            {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call_xyz",
                "name": "run_sql",
                "arguments": '{"query": "SELECT 1"}',
                "status": "completed",
            },
            {
                "id": "msg_2",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "All set", "annotations": []}],
            },
        ],
        "parallel_tool_calls": True,
        "temperature": 1.0,
        "tool_choice": "auto",
        "tools": [],
        "top_p": 1.0,
        "usage": usage,
        "metadata": {},
    }


# ── extract_structured ──────────────────────────────────────────────────────────
@respx.mock
async def test_extract_structured_request_and_parse(client: OpenAILLMClient) -> None:
    route = respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(
            200,
            json=_parsed_response(
                parsed={"total": 42.5, "vendor": "ACME"},
                usage=_usage_block(input_tokens=2000, cached=1024, output_tokens=50),
            ),
        )
    )
    pdf = b"%PDF-1.7 hello"
    result = await client.extract_structured(
        schema=Invoice,
        system="You extract invoices.",
        user_text="Pull the totals.",
        pdf_bytes=pdf,
        pdf_name="invoice.pdf",
        model="gpt-5.4",
        effort="low",
        prompt_cache_key="extract-stage",
    )

    # typed parse
    assert isinstance(result.parsed, Invoice)
    assert result.parsed.total == 42.5
    assert result.parsed.vendor == "ACME"

    body = json.loads(route.calls[0].request.content)
    assert body["model"] == "gpt-5.4"
    assert body["instructions"] == "You extract invoices."
    assert body["prompt_cache_key"] == "extract-stage"
    assert body["reasoning"] == {"effort": "low"}

    # the user message carries the PDF as a data-URI input_file BEFORE the input_text
    content = body["input"][0]["content"]
    assert content[0]["type"] == "input_file"
    assert content[0]["filename"] == "invoice.pdf"
    b64 = base64.b64encode(pdf).decode("ascii")
    assert content[0]["file_data"] == f"data:application/pdf;base64,{b64}"
    assert content[0]["file_data"].startswith("data:application/pdf;base64,")
    assert content[1]["type"] == "input_text"
    assert content[1]["text"] == "Pull the totals."

    # text.format is a strict json_schema (the SDK derives this from text_format=Invoice)
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["strict"] is True
    assert fmt["schema"]["additionalProperties"] is False


@respx.mock
async def test_extract_no_effort_no_cache_key_omits_fields(client: OpenAILLMClient) -> None:
    route = respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(
            200,
            json=_parsed_response(
                parsed={"total": 1.0, "vendor": "X"},
                usage=_usage_block(input_tokens=10, cached=0, output_tokens=2),
            ),
        )
    )
    await client.extract_structured(
        schema=Invoice, system="s", user_text="t", model="gpt-5.4"
    )
    body = json.loads(route.calls[0].request.content)
    assert "reasoning" not in body
    assert "prompt_cache_key" not in body
    assert "include" not in body  # want_logprobs defaults False
    # no PDF ⇒ single input_text content part
    assert [c["type"] for c in body["input"][0]["content"]] == ["input_text"]


@respx.mock
async def test_extract_usage_and_cost_with_cached_tokens(client: OpenAILLMClient) -> None:
    respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(
            200,
            json=_parsed_response(
                parsed={"total": 1.0, "vendor": "X"},
                usage=_usage_block(input_tokens=2000, cached=1024, output_tokens=500),
            ),
        )
    )
    result = await client.extract_structured(
        schema=Invoice, system="s", user_text="t", model="gpt-5.4"
    )
    u = result.usage
    assert u.model == "gpt-5.4"
    assert u.input_tokens == 2000
    assert u.cached_tokens == 1024
    assert u.output_tokens == 500
    assert u.latency_ms >= 0

    # exact cost: uncached=2000-1024=976 @2.50, cached 1024 @0.25, out 500 @15.00, per 1M
    expected = (976 * 2.50 + 1024 * 0.25 + 500 * 15.00) / 1e6
    assert u.cost_usd == pytest.approx(expected)


@respx.mock
async def test_extract_want_logprobs_mean_probability(client: OpenAILLMClient) -> None:
    logprobs = [-0.01, -0.2, -0.5]
    route = respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(
            200,
            json=_parsed_response(
                parsed={"total": 1.0, "vendor": "X"},
                usage=_usage_block(input_tokens=10, cached=0, output_tokens=3),
                logprobs=logprobs,
            ),
        )
    )
    result = await client.extract_structured(
        schema=Invoice, system="s", user_text="t", model="gpt-5.4", want_logprobs=True
    )
    expected = sum(math.exp(lp) for lp in logprobs) / len(logprobs)
    assert result.logprob_confidence == pytest.approx(expected)

    body = json.loads(route.calls[0].request.content)
    assert body["include"] == ["message.output_text.logprobs"]
    assert body["top_logprobs"] == 0


@respx.mock
async def test_extract_logprobs_skips_noise_items(client: OpenAILLMClient) -> None:
    # Output mixes a reasoning item, a refusal part, and a text part with one
    # null-logprob token: confidence must average only the real logprob.
    resp = _parsed_response(
        parsed={"total": 1.0, "vendor": "X"},
        usage=_usage_block(input_tokens=10, cached=0, output_tokens=3),
        logprobs=[-0.1],
    )
    resp["output"] = [
        {"id": "rs_1", "type": "reasoning", "summary": []},  # non-message item → skipped
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [
                {"type": "refusal", "refusal": "no"},  # non-output_text part → skipped
                {
                    "type": "output_text",
                    "text": json.dumps({"total": 1.0, "vendor": "X"}),
                    "annotations": [],
                    "logprobs": [
                        {"token": "a", "logprob": -0.1, "bytes": [97], "top_logprobs": []},
                        {"token": "b", "logprob": None, "bytes": [98], "top_logprobs": []},
                    ],
                },
            ],
        },
    ]
    respx.post(RESPONSES_URL).mock(return_value=httpx.Response(200, json=resp))
    result = await client.extract_structured(
        schema=Invoice, system="s", user_text="t", model="gpt-5.4", want_logprobs=True
    )
    assert result.logprob_confidence == pytest.approx(math.exp(-0.1))


@respx.mock
async def test_extract_logprobs_absent_returns_none(client: OpenAILLMClient) -> None:
    respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(
            200,
            json=_parsed_response(
                parsed={"total": 1.0, "vendor": "X"},
                usage=_usage_block(input_tokens=10, cached=0, output_tokens=3),
                logprobs=None,  # API returned no logprobs even though we asked
            ),
        )
    )
    result = await client.extract_structured(
        schema=Invoice, system="s", user_text="t", model="gpt-5.4", want_logprobs=True
    )
    assert result.logprob_confidence is None


@respx.mock
async def test_extract_api_error_wrapped(client: OpenAILLMClient) -> None:
    respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(400, json={"error": {"message": "bad request", "type": "invalid"}})
    )
    with pytest.raises(ExternalServiceError):
        await client.extract_structured(
            schema=Invoice, system="s", user_text="t", model="gpt-5.4"
        )


# ── tool_turn ────────────────────────────────────────────────────────────────────
@respx.mock
async def test_tool_turn_parses_calls_and_text(client: OpenAILLMClient) -> None:
    route = respx.post(RESPONSES_URL).mock(
        return_value=httpx.Response(
            200, json=_tool_response(usage=_usage_block(input_tokens=100, cached=0, output_tokens=20))
        )
    )
    tools = [
        ToolSpec(
            name="run_sql",
            description="Execute a read-only SQL query",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        )
    ]
    turn = await client.tool_turn(
        system="You are a SQL agent.",
        input_items=[{"role": "user", "content": "count rows"}],
        tools=tools,
        model="gpt-5.4-mini",
        effort="medium",
    )

    assert turn.response_id == "resp_tool_1"
    assert turn.text == "All set"
    assert len(turn.tool_calls) == 1
    call = turn.tool_calls[0]
    assert call.call_id == "call_xyz"
    assert call.name == "run_sql"
    assert json.loads(call.arguments) == {"query": "SELECT 1"}
    assert turn.usage.model == "gpt-5.4-mini"

    body = json.loads(route.calls[0].request.content)
    assert body["instructions"] == "You are a SQL agent."
    assert body["reasoning"] == {"effort": "medium"}
    tool = body["tools"][0]
    assert tool["type"] == "function"
    assert tool["name"] == "run_sql"
    assert tool["strict"] is True
    assert tool["parameters"]["additionalProperties"] is False


@respx.mock
async def test_tool_turn_text_only(client: OpenAILLMClient) -> None:
    resp = _tool_response(usage=_usage_block(input_tokens=10, cached=0, output_tokens=5))
    resp["output"] = [
        {
            "id": "msg_only",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "Final answer.", "annotations": []}],
        }
    ]
    respx.post(RESPONSES_URL).mock(return_value=httpx.Response(200, json=resp))
    turn = await client.tool_turn(
        system="s", input_items=[{"role": "user", "content": "hi"}], tools=[], model="gpt-5.4-mini"
    )
    assert turn.tool_calls == []
    assert turn.text == "Final answer."


@respx.mock
async def test_tool_turn_calls_only_text_none(client: OpenAILLMClient) -> None:
    resp = _tool_response(usage=_usage_block(input_tokens=10, cached=0, output_tokens=5))
    resp["output"] = [
        {
            "id": "fc_only",
            "type": "function_call",
            "call_id": "call_1",
            "name": "run_sql",
            "arguments": "{}",
            "status": "completed",
        }
    ]
    respx.post(RESPONSES_URL).mock(return_value=httpx.Response(200, json=resp))
    turn = await client.tool_turn(
        system="s", input_items=[{"role": "user", "content": "hi"}], tools=[], model="gpt-5.4-mini"
    )
    assert turn.text is None
    assert [c.call_id for c in turn.tool_calls] == ["call_1"]


@respx.mock
async def test_tool_turn_api_error_wrapped(client: OpenAILLMClient) -> None:
    respx.post(RESPONSES_URL).mock(return_value=httpx.Response(400, json={"error": {"message": "x"}}))
    with pytest.raises(ExternalServiceError):
        await client.tool_turn(
            system="s", input_items=[{"role": "user", "content": "hi"}], tools=[], model="gpt-5.4-mini"
        )


# ── embed ────────────────────────────────────────────────────────────────────────
@respx.mock
async def test_embed_returns_vectors(client: OpenAILLMClient) -> None:
    route = respx.post(EMBEDDINGS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]},
                    {"object": "embedding", "index": 1, "embedding": [0.4, 0.5, 0.6]},
                ],
                "model": "text-embedding-3-small",
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            },
        )
    )
    vectors = await client.embed(["alpha", "beta"])
    assert vectors == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    body = json.loads(route.calls[0].request.content)
    assert body["model"] == "text-embedding-3-small"
    assert body["input"] == ["alpha", "beta"]


@respx.mock
async def test_embed_api_error_wrapped(client: OpenAILLMClient) -> None:
    respx.post(EMBEDDINGS_URL).mock(return_value=httpx.Response(400, json={"error": {"message": "x"}}))
    with pytest.raises(ExternalServiceError):
        await client.embed(["x"])


# ── cost helper (unit) ───────────────────────────────────────────────────────────
def test_cost_unknown_model_is_zero() -> None:
    assert _cost_usd("some-future-model", uncached_in=1000, cached=500, out=200) == 0.0


def test_cost_known_models_match_prices() -> None:
    for model, (in_rate, cached_rate, out_rate) in PRICES.items():
        cost = _cost_usd(model, uncached_in=1_000_000, cached=1_000_000, out=1_000_000)
        assert cost == pytest.approx(in_rate + cached_rate + out_rate)


def test_unknown_model_usage_does_not_crash(client: OpenAILLMClient) -> None:
    # _usage tolerates an unknown model id and yields zero cost.
    usage = OpenAILLMClient._usage(
        "mystery-model",
        type("R", (), {"usage": None})(),
        latency_ms=3,
    )
    assert usage.cost_usd == 0.0
    assert usage.input_tokens == 0


# ── semaphore (concurrency bound) ────────────────────────────────────────────────
@respx.mock
async def test_semaphore_limits_concurrency(llm_settings: Settings) -> None:
    settings = llm_settings.model_copy(update={"llm_concurrency": 2})
    client = OpenAILLMClient(settings)

    in_flight = 0
    peak = 0

    async def slow_responder(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.02)
        in_flight -= 1
        return httpx.Response(
            200,
            json=_parsed_response(
                parsed={"total": 1.0, "vendor": "X"},
                usage=_usage_block(input_tokens=1, cached=0, output_tokens=1),
            ),
        )

    respx.post(RESPONSES_URL).mock(side_effect=slow_responder)

    await asyncio.gather(
        *(
            client.extract_structured(schema=Invoice, system="s", user_text="t", model="gpt-5.4")
            for _ in range(6)
        )
    )
    assert peak <= 2  # semaphore(2) never exceeded
