"""Provider choice and the Chat Completions adapter, with only the network replaced."""

from __future__ import annotations

import ast
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import pytest
from conftest import ScriptedClient

import contrato_lens
from contrato_lens.analysis.schema import ContractExtraction
from contrato_lens.config import Settings
from contrato_lens.llm import LLMError, LLMRequest
from contrato_lens.llm.chat_completions import ChatCompletionsClient, strict_schema
from contrato_lens.llm.factory import RoutedClient, create_client
from contrato_lens.llm.local import installed_models
from contrato_lens.llm.providers import CHAT_COMPLETIONS, chat_provider, ollama_url, split_model

REQUEST = LLMRequest(
    purpose="extraction",
    system="regras",
    messages=({"role": "user", "content": "oi"},),
    schema=ContractExtraction,
    model="custom/familia/modelo-x",
    effort="",
    max_tokens=1000,
)


def answer(
    content: str | None = "{}", reason: str | None = "stop", **message: Any
) -> dict[str, Any]:
    return {
        "model": "modelo-x-2027",
        "choices": [{"message": {"content": content, **message}, "finish_reason": reason}],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 7},
        },
    }


Build = Callable[..., tuple[ChatCompletionsClient, list[httpx2.Request], list[float]]]


@pytest.fixture
def build(monkeypatch: pytest.MonkeyPatch) -> Build:
    monkeypatch.setenv("CONTRATO_LENS_BASE_URL", "https://modelos.exemplo.test/v1/")
    monkeypatch.setenv("CONTRATO_LENS_API_KEY", "chave-de-teste")

    def make(*answers: Any, json_mode: str = "schema"):
        queue, seen, waits = list(answers), [], []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            item = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(item, Exception):
                raise item
            return item if isinstance(item, httpx2.Response) else httpx2.Response(200, json=item)

        client = ChatCompletionsClient(
            chat_provider("custom"),
            json_mode=json_mode,
            transport=httpx2.MockTransport(handler),
            sleep=waits.append,
        )
        return client, seen, waits

    return make


def test_only_the_optional_adapter_imports_a_vendor_sdk() -> None:
    package = Path(contrato_lens.__file__).parent
    vendors = {"anthropic", "openai", "google", "mistralai", "litellm"}
    importers = set()
    for path in package.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            if vendors & {name.split(".")[0] for name in names}:
                importers.add(path.name)
    assert importers == {"anthropic_client.py"}


def test_no_model_is_chosen_by_default(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTRATO_LENS_MODEL", raising=False)
    monkeypatch.delenv("CONTRATO_LENS_REVIEW_MODEL", raising=False)
    assert Settings().model == "" and Settings().review_model == ""
    with pytest.raises(LLMError) as caught:
        create_client(replace(settings, demo=False, model="", review_model=""))
    assert caught.value.code == "no_model"


@pytest.mark.parametrize("name", ["modelo-sem-fornecedor", "outro/modelo", "openai/"])
def test_malformed_model_names_are_refused(name: str) -> None:
    with pytest.raises(LLMError) as caught:
        split_model(name)
    assert caught.value.code == "unknown_provider"


def test_missing_key_names_the_right_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("openai", "google"):
        variable = CHAT_COMPLETIONS[name].key_variable
        monkeypatch.delenv(variable, raising=False)
        with pytest.raises(LLMError, match=variable):
            ChatCompletionsClient(chat_provider(name))
    ChatCompletionsClient(chat_provider("ollama"))


@pytest.mark.parametrize("url", ["", "http://modelos.exemplo.test/v1", "ftp://localhost/v1"])
def test_contracts_never_leave_in_clear_text(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTRATO_LENS_BASE_URL", url)
    with pytest.raises(LLMError) as caught:
        chat_provider("custom")
    assert caught.value.code == "invalid_base_url"


def test_request_and_result(build: Build) -> None:
    client, seen, _ = build(answer('{"ok": true}'))
    result = client.complete(REQUEST)
    assert (result.text, result.model) == ('{"ok": true}', "modelo-x-2027")
    assert (result.usage.input_tokens, result.usage.cache_read_input_tokens) == (3, 7)
    [request] = seen
    assert str(request.url) == "https://modelos.exemplo.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer chave-de-teste"
    body = json.loads(request.content)
    assert body["model"] == "familia/modelo-x", "model ids may contain slashes"
    assert body["messages"][0] == {"role": "system", "content": "regras"}
    assert body["response_format"]["json_schema"]["strict"] is True
    assert "reasoning_effort" not in body, "the provider's default applies unless one is set"


def test_object_mode_puts_the_schema_in_the_prompt(build: Build) -> None:
    client, seen, _ = build(answer(), json_mode="object")
    client.complete(replace(REQUEST, effort="low"))
    body = json.loads(seen[0].content)
    assert body["response_format"] == {"type": "json_object"}
    assert "data_protection" in body["messages"][0]["content"]
    assert body["reasoning_effort"] == "low"


def test_schema_is_strict_and_portable() -> None:
    schema = strict_schema(ContractExtraction)
    # A property may be called like a keyword; only keywords are removed.
    pending: list[Any] = [schema]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending += node
        elif isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
                pending += node["properties"].values()
                assert "title" not in node
            else:
                assert not {"minimum", "maximum", "default", "format"} & set(node)
                pending += node.values()
    assert set(schema["properties"]) == set(ContractExtraction.model_fields)


@pytest.mark.parametrize(
    ("reply", "code", "retryable"),
    [
        (answer("{", "length"), "max_tokens", True),
        (answer(None, "stop", refusal="não"), "refusal", False),
        (answer("", "content_filter"), "refusal", False),
        (answer(None, "tool_calls"), "unexpected_stop", False),
        ({"choices": []}, "malformed", False),
        (httpx2.Response(200, text="<html>"), "malformed", False),
        (httpx2.Response(401), "auth", False),
        (httpx2.Response(404), "not_found", False),
        (httpx2.Response(400, json={"error": {"message": "sem suporte"}}), "bad_request", False),
        (httpx2.Response(429), "rate_limit", True),
        (httpx2.Response(503), "server_error", True),
        (httpx2.ConnectError("x"), "connection", True),
        (httpx2.ReadTimeout("x"), "timeout", False),
    ],
)
def test_failures_are_structured(build: Build, reply: Any, code: str, retryable: bool) -> None:
    client, seen, _ = build(reply)
    with pytest.raises(LLMError) as caught:
        client.complete(REQUEST)
    assert (caught.value.code, caught.value.is_retryable) == (code, retryable)
    transport = code in {"rate_limit", "server_error", "connection"}
    assert len(seen) == (3 if transport else 1)


def test_bad_request_explains_the_way_out(build: Build) -> None:
    client, *_ = build(httpx2.Response(400, json={"error": {"message": "sem suporte"}}))
    with pytest.raises(LLMError, match=r"sem suporte.*JSON_MODE=object"):
        client.complete(REQUEST)


def test_token_limit_errors_point_to_the_token_setting(build: Build) -> None:
    body = [{"error": {"message": "max_tokens is too large: at most 16384 completion tokens"}}]
    client, *_ = build(httpx2.Response(400, json=body))
    with pytest.raises(LLMError, match="CONTRATO_LENS_MAX_TOKENS") as caught:
        client.complete(REQUEST)
    assert "JSON_MODE" not in caught.value.message


def test_adapts_to_servers_that_use_the_other_token_parameter(build: Build) -> None:
    refusal = {"error": {"message": "Unsupported: 'max_tokens'. Use 'max_completion_tokens'."}}
    client, seen, _ = build(httpx2.Response(400, json=refusal), answer())
    client.complete(REQUEST)
    client.complete(REQUEST)
    names = [set(json.loads(r.content)) & {"max_tokens", "max_completion_tokens"} for r in seen]
    assert names == [{"max_tokens"}, {"max_completion_tokens"}, {"max_completion_tokens"}]


@pytest.mark.parametrize(
    "text",
    [
        '```json\n{"a": 1}\n```',
        '<think>pensando {"a": 2}</think>\n{"a": 1}',
        '<think>x</think>\n```\n{"a": 1}\n```\n',
    ],
)
def test_wrapping_around_the_json_is_removed(build: Build, text: str) -> None:
    client, *_ = build(answer(text))
    assert json.loads(client.complete(REQUEST).text) == {"a": 1}


def test_missing_finish_reason_is_tolerated(build: Build) -> None:
    client, *_ = build(answer("{}", None))
    assert client.complete(REQUEST).text == "{}"


def test_text_mode_sends_no_response_format(build: Build) -> None:
    client, seen, _ = build(answer(), json_mode="text")
    client.complete(REQUEST)
    body = json.loads(seen[0].content)
    assert "response_format" not in body and "data_protection" in body["messages"][0]["content"]


def test_retry_after_is_respected(build: Build) -> None:
    client, _, waits = build(httpx2.Response(429, headers={"retry-after": "7"}), answer())
    client.complete(REQUEST)
    assert waits == [7.0]


def test_only_models_that_run_on_this_machine_are_offered_as_local() -> None:
    models = [
        {"name": "qwen:8b", "details": {"family": "qwen3"}},
        {"name": "gemma:cloud"},
        {"name": "gpt-oss:120b-cloud"},
        {"name": "outro:latest", "remote_host": "https://ollama.com"},
        {"name": "nomic-embed-text:latest", "details": {"family": "nomic-bert"}},
    ]
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json={"models": models}))
    assert installed_models(transport) == ["ollama/qwen:8b"]


@pytest.mark.parametrize("reply", [httpx2.ConnectError("x"), httpx2.Response(500)])
def test_ollama_is_optional(reply: Any) -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        if isinstance(reply, Exception):
            raise reply
        return reply

    assert installed_models(httpx2.MockTransport(handler)) == []


def test_local_models_never_point_to_another_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTRATO_LENS_OLLAMA_HOST", "ollama")
    assert chat_provider("ollama").base_url == "http://ollama:11434/v1"
    monkeypatch.setenv("CONTRATO_LENS_OLLAMA_HOST", "servidor.exemplo.test")
    with pytest.raises(LLMError) as caught:
        ollama_url()
    assert caught.value.code == "invalid_ollama_host"


def test_each_step_can_use_a_different_provider() -> None:
    first, second = ScriptedClient(), ScriptedClient()
    router = RoutedClient({"openai": first, "ollama": second})
    router.complete(replace(REQUEST, model="openai/a"))
    router.complete(replace(REQUEST, model="ollama/b"))
    assert [r.model for r in first.requests] == ["openai/a"]
    assert [r.model for r in second.requests] == ["ollama/b"]
