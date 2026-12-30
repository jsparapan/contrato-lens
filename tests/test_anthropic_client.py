"""The real adapter against the real SDK, with only the network replaced."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from contrato_lens.llm import ErrorCategory, LLMError, LLMRequest, LLMResult
from contrato_lens.llm.anthropic_client import FALLBACK_BETA, AnthropicBatchClient, AnthropicClient

THINKING = {"type": "thinking", "thinking": "", "signature": "assinatura"}


class Answer(BaseModel):
    ok: bool


REQUEST = LLMRequest(
    purpose="extraction",
    system="regras",
    messages=({"role": "user", "content": "oi"},),
    schema=Answer,
    model="anthropic/claude-opus-5-5",
    effort="medium",
    max_tokens=1000,
)


def sdk(handler: Callable[[httpx2.Request], httpx2.Response]) -> anthropic.Anthropic:
    return anthropic.Anthropic(
        api_key="chave-de-teste",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )


def message(content: list[dict[str, Any]], stop: str = "end_turn", **extra: Any) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 7},
        **extra,
    }


def sse(final: dict[str, Any]) -> httpx2.Response:
    """The event stream that would produce `final`."""
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": final | {"content": [], "stop_reason": None}}
    ]
    for index, block in enumerate(final["content"]):
        empty, deltas = block, []
        if block["type"] == "text":
            empty = block | {"text": ""}
            deltas = [{"type": "text_delta", "text": block["text"]}]
        elif block["type"] == "thinking":
            empty = block | {"signature": ""}
            deltas = [{"type": "signature_delta", "signature": block["signature"]}]
        events.append({"type": "content_block_start", "index": index, "content_block": empty})
        events += [{"type": "content_block_delta", "index": index, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": index})
    delta = {k: final.get(k) for k in ("stop_reason", "stop_sequence", "stop_details")}
    events.append({"type": "message_delta", "delta": delta, "usage": final["usage"]})
    events.append({"type": "message_stop"})
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def test_request_shape_and_result() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return sse(message([THINKING, text('{"ok": true}')]))

    result = AnthropicClient(sdk(handler)).complete(REQUEST)
    assert result.text == '{"ok": true}'
    assert result.content[0] == THINKING, "thinking blocks survive for the replay"
    assert result.usage.cache_read_input_tokens == 7

    body = json.loads(seen[0].content)
    assert FALLBACK_BETA in seen[0].headers["anthropic-beta"]
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "medium"
    schema = body["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False and schema["required"] == ["ok"]
    assert body["model"] == "claude-opus-5-5"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    # All of these are rejected with a 400 by Claude Opus 5.5.
    assert not {"temperature", "tool_choice", "thinking", "top_p"} & set(body)
    assert body["messages"][-1]["role"] == "user"


def test_text_restarted_by_a_fallback_model_is_parsed() -> None:
    switch = {"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}}
    answer = message([text('{"ok": tr'), switch, text('{"ok": false}')])
    result = AnthropicClient(sdk(lambda _: sse(answer))).complete(REQUEST)
    assert result.text == '{"ok": false}'


@pytest.mark.parametrize(
    ("stop", "category", "retryable"),
    [
        ("max_tokens", ErrorCategory.VALIDATION, True),
        ("refusal", ErrorCategory.BUSINESS, False),
        ("pause_turn", ErrorCategory.TRANSIENT, True),
        ("model_context_window_exceeded", ErrorCategory.VALIDATION, False),
        ("tool_use", ErrorCategory.VALIDATION, False),
    ],
)
def test_every_other_stop_reason_is_a_structured_error(
    stop: str, category: ErrorCategory, retryable: bool
) -> None:
    client = AnthropicClient(sdk(lambda _: sse(message([text('{"ok"')], stop))))
    with pytest.raises(LLMError) as caught:
        client.complete(REQUEST)
    error = caught.value
    assert (error.code, error.category, error.is_retryable) == (stop, category, retryable)


@pytest.mark.parametrize(
    ("status", "kind", "category"),
    [
        (401, "authentication_error", ErrorCategory.PERMISSION),
        (404, "not_found_error", ErrorCategory.PERMISSION),
        (429, "rate_limit_error", ErrorCategory.TRANSIENT),
        (529, "overloaded_error", ErrorCategory.TRANSIENT),
        (400, "invalid_request_error", ErrorCategory.VALIDATION),
    ],
)
def test_http_errors_are_translated(status: int, kind: str, category: ErrorCategory) -> None:
    body = {"type": "error", "error": {"type": kind, "message": "x"}}
    client = AnthropicClient(sdk(lambda _: httpx2.Response(status, json=body)))
    with pytest.raises(LLMError) as caught:
        client.complete(REQUEST)
    assert caught.value.category is category


def test_a_rejected_request_shows_the_reason_given_by_the_api() -> None:
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": "motivo real."}}
    client = AnthropicClient(sdk(lambda _: httpx2.Response(400, json=body)))
    with pytest.raises(LLMError, match=r"\(HTTP 400\): motivo real\. "):
        client.complete(REQUEST)


def test_schema_the_api_cannot_compile_moves_to_the_prompt() -> None:
    seen: list[dict[str, Any]] = []
    error = {"type": "invalid_request_error", "message": "The compiled grammar is too large."}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        if "format" in seen[-1].get("output_config", {}):
            return httpx2.Response(400, json={"type": "error", "error": error})
        return sse(message([THINKING, text('```json\n{"ok": true}\n```')]))

    client = AnthropicClient(sdk(handler))
    assert client.complete(REQUEST).text == '{"ok": true}'
    assert '"ok"' in seen[1]["system"][0]["text"]
    assert seen[1]["output_config"] == {"effort": "medium"}
    client.complete(REQUEST)
    assert len(seen) == 3, "the rejected format is not tried again"


def test_connection_error_is_transient() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("sem rede")

    with pytest.raises(LLMError) as caught:
        AnthropicClient(sdk(handler)).complete(REQUEST)
    assert caught.value.code == "connection"


def batch_body(status: str) -> dict[str, Any]:
    return {
        "id": "msgbatch_1",
        "type": "message_batch",
        "processing_status": status,
        "request_counts": {
            "processing": 0, "succeeded": 1, "errored": 2, "canceled": 0, "expired": 1,
        },
        "ended_at": None,
        "created_at": "2027-01-01T00:00:00Z",
        "expires_at": "2027-01-02T00:00:00Z",
        "archived_at": None,
        "cancel_initiated_at": None,
        "results_url": "https://api.anthropic.com/v1/messages/batches/msgbatch_1/results",
    }  # fmt: skip


def errored(kind: str) -> dict[str, Any]:
    error = {"type": "error", "error": {"type": kind, "message": "x"}, "request_id": "req_1"}
    return {"type": "errored", "error": error}


def test_batch_submit_poll_and_results_by_custom_id() -> None:
    created: list[dict[str, Any]] = []
    rows = [
        {"custom_id": "d", "result": {"type": "expired"}},
        {"custom_id": "c", "result": errored("invalid_request_error")},
        {"custom_id": "b", "result": errored("api_error")},
        {
            "custom_id": "a",
            "result": {"type": "succeeded", "message": message([THINKING, text('{"ok": true}')])},
        },
        {
            "custom_id": "e",
            "result": {"type": "succeeded", "message": message([], "refusal")},
        },
    ]

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            created.append(json.loads(request.content))
            return httpx2.Response(200, json=batch_body("in_progress"))
        if request.url.path.endswith("/results"):
            return httpx2.Response(200, text="\n".join(json.dumps(r) for r in rows))
        return httpx2.Response(200, json=batch_body("ended"))

    client = AnthropicBatchClient(sdk(handler))
    batch_id = client.submit({"a": REQUEST, "b": REQUEST})
    assert client.is_ended(batch_id)
    [body] = created
    assert [r["custom_id"] for r in body["requests"]] == ["a", "b"]
    params = body["requests"][0]["params"]
    assert params["output_config"] == {"effort": "medium"}
    assert '"ok"' in params["system"][0]["text"]
    # Batches reject these.
    assert not {"fallbacks", "betas", "stream"} & set(params)

    results = dict(client.results(batch_id))
    assert isinstance(results["a"], LLMResult) and results["a"].content[0] == THINKING
    retryable = {k: v.is_retryable for k, v in results.items() if isinstance(v, LLMError)}
    assert retryable == {"b": True, "c": False, "d": True, "e": False}
