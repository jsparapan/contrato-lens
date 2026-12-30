"""Optional native Anthropic adapter: prompt caching, refusal fallbacks and Message Batches.

Nothing outside `factory.py` knows this module. The same models also work through Chat Completions,
without these three features, with `custom/<model>` and Anthropic's compatible endpoint.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator, Mapping
from typing import Any

import anthropic
from anthropic.types import Message
from anthropic.types.beta import BetaMessage
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request
from pydantic import BaseModel

from contrato_lens.llm import ErrorCategory, LLMError, LLMRequest, LLMResult, Usage
from contrato_lens.llm.json_answers import json_text, with_schema
from contrato_lens.llm.providers import split_model

logger = logging.getLogger("contrato_lens.anthropic")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_SCHEMA_REJECTED = re.compile(r"grammar|schema", re.IGNORECASE)
_STOP_ERRORS: dict[str, tuple[ErrorCategory, bool, str]] = {
    "max_tokens": (
        ErrorCategory.VALIDATION,
        True,
        "A resposta foi cortada pelo limite de tokens. Aumente CONTRATO_LENS_MAX_TOKENS.",
    ),
    "refusal": (ErrorCategory.BUSINESS, False, "O modelo recusou a solicitação."),
    "pause_turn": (ErrorCategory.TRANSIENT, True, "O modelo pausou antes de terminar."),
    "model_context_window_exceeded": (
        ErrorCategory.VALIDATION,
        False,
        "O contrato não cabe na janela de contexto. Divida o documento.",
    ),
}


def create_sdk_client() -> anthropic.Anthropic:
    client = anthropic.Anthropic()
    if client.api_key is None and client.auth_token is None and client.credentials is None:
        raise LLMError(
            ErrorCategory.PERMISSION,
            "no_credentials",
            "Nenhuma credencial da Anthropic foi encontrada. Defina ANTHROPIC_API_KEY, use "
            "`ant auth login` ou rode com --demo para respostas simuladas.",
            is_retryable=False,
        )
    return client


def _cached(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def _params(request: LLMRequest, *, enforce_schema: bool) -> dict[str, Any]:
    """Shared by both transports. Without enforcement, the prompt asks for the schema."""
    # The breakpoint lets a validation retry read the contract from the cache.
    first, *rest = request.messages
    system = request.system if enforce_schema else with_schema(request.system, request.schema)
    output: dict[str, Any] = {"effort": request.effort} if request.effort else {}
    if enforce_schema:
        output["format"] = {
            "type": "json_schema",
            "schema": anthropic.transform_schema(request.schema),
        }
    return {
        "model": split_model(request.model)[1],
        "max_tokens": request.max_tokens,
        "system": _cached(system),
        "messages": [{**first, "content": _cached(first["content"])}, *rest],
        **({"output_config": output} if output else {}),
    }


def _answer_text(content: list[dict[str, Any]]) -> str:
    """JSON answer. After a mid-output fallback, text may restart following the fallback block."""
    whole = json_text("".join(b["text"] for b in content if b["type"] == "text"))
    switches = [i for i, b in enumerate(content) if b["type"] == "fallback"]
    if switches:
        try:
            json.loads(whole)
        except ValueError:
            last = "".join(b["text"] for b in content[switches[-1] :] if b["type"] == "text")
            return json_text(last)
    return whole


def _to_result(message: Message | BetaMessage) -> LLMResult:
    if message.stop_reason != "end_turn":
        reason = str(message.stop_reason)
        # tool_use cannot happen (no tools are declared); like any unknown reason, it is a bug.
        category, retryable, text = _STOP_ERRORS.get(
            reason, (ErrorCategory.VALIDATION, False, f"Parada inesperada do modelo: {reason}.")
        )
        if reason == "refusal" and message.stop_details:
            text += f" Categoria: {message.stop_details.category}."
        raise LLMError(category, reason, text, is_retryable=retryable)
    content = message.to_dict()["content"]
    assert isinstance(content, list)
    usage = message.usage
    return LLMResult(
        text=_answer_text(content),
        content=content,
        model=message.model,
        usage=Usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_input_tokens=usage.cache_read_input_tokens or 0,
            cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
        ),
    )


def _detail(exc: anthropic.APIStatusError) -> str:
    """The provider's own explanation: a 400 can be a bad parameter or an account problem."""
    error = exc.body.get("error") if isinstance(exc.body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        return "sem detalhe"
    return " ".join(message.split())[:300].rstrip(". ")


def _translate(exc: anthropic.APIError) -> LLMError:
    """Most specific first. The SDK has already retried what was worth retrying."""
    match exc:
        case anthropic.AuthenticationError() | anthropic.PermissionDeniedError():
            return LLMError(
                ErrorCategory.PERMISSION,
                "auth",
                "Credencial recusada ou sem acesso ao modelo configurado.",
                is_retryable=False,
            )
        case anthropic.NotFoundError():
            return LLMError(
                ErrorCategory.PERMISSION,
                "not_found",
                "Modelo ou recurso inexistente. Confira CONTRATO_LENS_MODEL.",
                is_retryable=False,
            )
        case anthropic.RateLimitError():
            return LLMError(
                ErrorCategory.TRANSIENT,
                "rate_limit",
                "Limite de uso atingido. Tente mais tarde ou use o modo em lote.",
                is_retryable=True,
            )
        case anthropic.APIStatusError() if exc.status_code >= 500:
            return LLMError(
                ErrorCategory.TRANSIENT, "server_error", "Serviço indisponível.", is_retryable=True
            )
        case anthropic.APIStatusError():
            return LLMError(
                ErrorCategory.VALIDATION,
                "bad_request",
                f"A API recusou o pedido (HTTP {exc.status_code}): {_detail(exc)}. "
                f"Código do pedido: {exc.request_id}.",
                is_retryable=False,
            )
        case anthropic.APIConnectionError():
            return LLMError(
                ErrorCategory.TRANSIENT, "connection", "Falha de rede.", is_retryable=True
            )
        case _:
            return LLMError(
                ErrorCategory.TRANSIENT, "api_error", "Falha na chamada à API.", is_retryable=True
            )


class AnthropicClient:
    simulated = False

    def __init__(self, sdk: anthropic.Anthropic) -> None:
        self._sdk = sdk
        self._not_enforceable: set[type[BaseModel]] = set()

    def complete(self, request: LLMRequest) -> LLMResult:
        if request.schema not in self._not_enforceable:
            try:
                return self._send(request, enforce_schema=True)
            except LLMError as error:
                # The API compiles the schema into a grammar, whose size limit is not published.
                cause = error.__cause__
                if not isinstance(cause, anthropic.BadRequestError) or not _SCHEMA_REJECTED.search(
                    _detail(cause)
                ):
                    raise
                logger.info("schema=%s moved to the prompt", request.schema.__name__)
                self._not_enforceable.add(request.schema)
        return self._send(request, enforce_schema=False)

    def _send(self, request: LLMRequest, *, enforce_schema: bool) -> LLMResult:
        params = _params(request, enforce_schema=enforce_schema)
        if not params["model"].startswith("claude-haiku"):
            params |= {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        try:
            with self._sdk.beta.messages.stream(**params) as stream:
                message = stream.get_final_message()
        except anthropic.APIError as exc:
            raise _translate(exc) from exc
        logger.info("purpose=%s request_id=%s", request.purpose, stream.request_id)
        return _to_result(message)


class AnthropicBatchClient:
    simulated = False
    resumable = True

    def __init__(self, sdk: anthropic.Anthropic) -> None:
        self._sdk = sdk

    def submit(self, requests: Mapping[str, LLMRequest]) -> str:
        # Batches reject `fallbacks`, so a refusal here surfaces as a per-item error. A schema the
        # API cannot compile would too, only after the wait, so the prompt always carries it.
        items = [
            Request(
                custom_id=custom_id,
                params=MessageCreateParamsNonStreaming(**_params(request, enforce_schema=False)),
            )
            for custom_id, request in requests.items()
        ]
        try:
            return self._sdk.messages.batches.create(requests=items).id
        except anthropic.APIError as exc:
            raise _translate(exc) from exc

    def is_ended(self, batch_id: str) -> bool:
        try:
            return self._sdk.messages.batches.retrieve(batch_id).processing_status == "ended"
        except anthropic.APIError as exc:
            raise _translate(exc) from exc

    def results(self, batch_id: str) -> Iterator[tuple[str, LLMResult | LLMError]]:
        try:
            for item in self._sdk.messages.batches.results(batch_id):
                yield item.custom_id, _batch_outcome(item.result)
        except anthropic.APIError as exc:
            raise _translate(exc) from exc


def _batch_outcome(result: Any) -> LLMResult | LLMError:
    if result.type == "succeeded":
        try:
            return _to_result(result.message)
        except LLMError as error:
            return error
    if result.type == "errored" and result.error.error.type == "invalid_request_error":
        return LLMError(
            ErrorCategory.VALIDATION,
            "bad_request",
            f"Pedido inválido no lote ({result.error.request_id}). Reenviar igual não resolve.",
            is_retryable=False,
        )
    # errored on the server, canceled or expired: the same request may succeed next time.
    return LLMError(
        ErrorCategory.TRANSIENT,
        f"batch_{result.type}",
        f"Item do lote terminou como {result.type}.",
        is_retryable=True,
    )
