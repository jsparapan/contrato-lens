"""Which model client a run uses. The choice is explicit: demo is never a fallback."""

from __future__ import annotations

from collections.abc import Mapping
from types import ModuleType

from contrato_lens.config import Settings
from contrato_lens.llm import LLMClient, LLMRequest, LLMResult
from contrato_lens.llm.chat_completions import ChatCompletionsClient
from contrato_lens.llm.demo import DemoClient
from contrato_lens.llm.providers import (
    ANTHROPIC,
    chat_provider,
    configuration_error,
    split_model,
)

JSON_MODES = ("schema", "object", "text")


class RoutedClient:
    """Sends each request to the provider named in its model, so steps can use different ones."""

    simulated = False

    def __init__(self, clients: Mapping[str, LLMClient]) -> None:
        self._clients = clients

    def complete(self, request: LLMRequest) -> LLMResult:
        return self._clients[split_model(request.model)[0]].complete(request)


def _providers(settings: Settings) -> set[str]:
    return {split_model(name)[0] for name in (settings.model, settings.review_model)}


def _anthropic_adapter() -> ModuleType:
    try:
        from contrato_lens.llm import anthropic_client
    except ImportError as exc:
        raise configuration_error(
            "missing_extra", "O adaptador anthropic é opcional. Rode: uv sync --extra anthropic"
        ) from exc
    return anthropic_client


def _create(provider: str, settings: Settings) -> LLMClient:
    if provider == ANTHROPIC:
        adapter = _anthropic_adapter()
        return adapter.AnthropicClient(adapter.create_sdk_client())
    if settings.json_mode not in JSON_MODES:
        raise configuration_error(
            "invalid_json_mode", f"CONTRATO_LENS_JSON_MODE aceita {' ou '.join(JSON_MODES)}."
        )
    return ChatCompletionsClient(chat_provider(provider), json_mode=settings.json_mode)


def create_client(settings: Settings) -> LLMClient:
    if settings.demo:
        return DemoClient()
    return RoutedClient({name: _create(name, settings) for name in _providers(settings)})
