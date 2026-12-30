"""Which model client a run uses. The choice is explicit: demo is never a fallback."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType

from contrato_lens.config import Settings
from contrato_lens.llm import BatchClient, LLMClient, LLMError, LLMRequest, LLMResult
from contrato_lens.llm.chat_completions import ChatCompletionsClient
from contrato_lens.llm.demo import DemoBatchClient, DemoClient
from contrato_lens.llm.providers import (
    ANTHROPIC,
    chat_provider,
    configuration_error,
    split_model,
)

MAX_PARALLEL_REQUESTS = 4
JSON_MODES = ("schema", "object", "text")


class RoutedClient:
    """Sends each request to the provider named in its model, so steps can use different ones."""

    simulated = False

    def __init__(self, clients: Mapping[str, LLMClient]) -> None:
        self._clients = clients

    def complete(self, request: LLMRequest) -> LLMResult:
        return self._clients[split_model(request.model)[0]].complete(request)


class ParallelBatchClient:
    """Batches for any provider: direct calls in parallel, without a batch discount or resume."""

    resumable = False

    def __init__(self, client: LLMClient) -> None:
        self._client = client
        self.simulated = client.simulated
        self._batches: list[dict[str, LLMResult | LLMError]] = []

    def _outcome(self, request: LLMRequest) -> LLMResult | LLMError:
        try:
            return self._client.complete(request)
        except LLMError as error:
            return error

    def submit(self, requests: Mapping[str, LLMRequest]) -> str:
        with ThreadPoolExecutor(MAX_PARALLEL_REQUESTS) as pool:
            outcomes = list(pool.map(self._outcome, requests.values()))
        self._batches.append(dict(zip(requests, outcomes, strict=True)))
        return f"paralelo-{len(self._batches)}"

    def is_ended(self, batch_id: str) -> bool:
        return True

    def results(self, batch_id: str) -> Iterator[tuple[str, LLMResult | LLMError]]:
        yield from self._batches[int(batch_id.rsplit("-", 1)[1]) - 1].items()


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


def create_batch_client(settings: Settings) -> BatchClient:
    """The provider's own batch API when there is an adapter for it, parallel calls otherwise."""
    if settings.demo:
        return DemoBatchClient()
    if _providers(settings) == {ANTHROPIC}:
        adapter = _anthropic_adapter()
        return adapter.AnthropicBatchClient(adapter.create_sdk_client())
    return ParallelBatchClient(create_client(settings))
