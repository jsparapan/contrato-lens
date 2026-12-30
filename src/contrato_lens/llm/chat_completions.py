"""Adapter for any provider that speaks the Chat Completions protocol.

Schema enforcement varies by provider and model, so it is a request, not a guarantee: every answer
is validated again by the pipeline. `json_mode` is "schema", "object" for models without schema
support, or "text" for servers that refuse `response_format`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import httpx2

from contrato_lens.contract.security import clean_external
from contrato_lens.llm import ErrorCategory, LLMError, LLMRequest, LLMResult, Usage
from contrato_lens.llm.json_answers import json_text, strict_schema, with_schema
from contrato_lens.llm.providers import Provider, split_model

logger = logging.getLogger("contrato_lens.llm")

MAX_RETRIES = 2
MAX_RETRY_WAIT = 60.0


class ChatCompletionsClient:
    simulated = False

    def __init__(
        self,
        provider: Provider,
        *,
        json_mode: str = "schema",
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._provider = provider
        self._json_mode = json_mode
        self._tokens_parameter = provider.tokens_parameter
        self._sleep = sleep
        key = provider.api_key()
        self._client = httpx2.Client(
            transport=transport,
            timeout=httpx2.Timeout(provider.answer_timeout, connect=10.0),
            headers={"Authorization": f"Bearer {key}"} if key else {},
        )

    def complete(self, request: LLMRequest) -> LLMResult:
        body = self._send(request)
        try:
            return _to_result(body)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(
                ErrorCategory.VALIDATION,
                "malformed",
                f"{self._provider.name} devolveu uma resposta fora do protocolo.",
                is_retryable=False,
            ) from exc

    def _send(self, request: LLMRequest) -> dict[str, Any]:
        sent = self._tokens_parameter
        try:
            return self._post(self._payload(request, sent))
        except LLMError as error:
            # Some servers accept only one of the two names, and say so.
            other = "max_tokens" if sent == "max_completion_tokens" else "max_completion_tokens"
            if error.code != "bad_request" or other not in error.message:
                raise
            body = self._post(self._payload(request, other))
            self._tokens_parameter = other
            return body

    def _payload(self, request: LLMRequest, tokens_parameter: str) -> dict[str, Any]:
        system = request.system
        if self._json_mode != "schema":
            system = with_schema(system, request.schema)
        payload: dict[str, Any] = {
            "model": split_model(request.model)[1],
            "messages": [{"role": "system", "content": system}, *request.messages],
            tokens_parameter: request.max_tokens,
        }
        if self._json_mode == "schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.purpose,
                    "strict": True,
                    "schema": strict_schema(request.schema),
                },
            }
        elif self._json_mode == "object":
            payload["response_format"] = {"type": "json_object"}
        if request.effort:
            payload["reasoning_effort"] = request.effort
        return payload

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._provider.base_url}/chat/completions"
        for attempt in range(MAX_RETRIES + 1):
            wait = 2.0**attempt
            try:
                response = self._client.post(url, json=payload)
            except httpx2.ReadTimeout as exc:
                # Asking again would take as long, and may be charged twice.
                minutes = self._provider.answer_timeout / 60
                raise LLMError(
                    ErrorCategory.TRANSIENT,
                    "timeout",
                    f"{self._provider.name} não terminou a resposta em {minutes:.0f} minutos. "
                    "Use um modelo mais rápido ou um contrato menor.",
                    is_retryable=False,
                ) from exc
            except httpx2.TransportError as exc:
                error = LLMError(
                    ErrorCategory.TRANSIENT,
                    "connection",
                    f"Não foi possível falar com {self._provider.name}.",
                    is_retryable=True,
                )
                error.__cause__ = exc
            else:
                if response.status_code == 200:
                    return self._json(response)
                error = self._http_error(response)
                header = response.headers.get("retry-after", "")
                wait = float(header) if header.isdecimal() else wait
            logger.warning(
                "provider=%s attempt=%d code=%s", self._provider.name, attempt + 1, error.code
            )
            if not error.is_retryable or attempt == MAX_RETRIES or wait > MAX_RETRY_WAIT:
                raise error
            self._sleep(wait)
        raise AssertionError("unreachable")

    def _json(self, response: httpx2.Response) -> dict[str, Any]:
        try:
            return response.json()
        except ValueError as exc:
            raise LLMError(
                ErrorCategory.VALIDATION,
                "malformed",
                f"{self._provider.name} não devolveu JSON. Confira o endereço configurado.",
                is_retryable=False,
            ) from exc

    def _http_error(self, response: httpx2.Response) -> LLMError:
        status, name = response.status_code, self._provider.name
        if status in (401, 403):
            text = f"{name} recusou a credencial ou o acesso ao modelo."
            return LLMError(ErrorCategory.PERMISSION, "auth", text, is_retryable=False)
        if status == 404:
            text = f"{name} não tem esse modelo ou endereço."
            return LLMError(ErrorCategory.PERMISSION, "not_found", text, is_retryable=False)
        if status == 429:
            text = f"{name} limitou o uso. Tente mais tarde."
            return LLMError(ErrorCategory.TRANSIENT, "rate_limit", text, is_retryable=True)
        if status in (408, 409) or status >= 500:
            text = f"{name} está indisponível (HTTP {status})."
            return LLMError(ErrorCategory.TRANSIENT, "server_error", text, is_retryable=True)
        detail = _detail(response)
        text = f"{name} recusou o pedido (HTTP {status}): {detail}."
        if "token" in detail.casefold():
            text += " Se for o limite de tokens, ajuste CONTRATO_LENS_MAX_TOKENS."
        elif self._json_mode != "text":
            simpler = "object" if self._json_mode == "schema" else "text"
            text += f" Se for o formato JSON, use CONTRATO_LENS_JSON_MODE={simpler}."
        return LLMError(ErrorCategory.VALIDATION, "bad_request", text, is_retryable=False)


def _detail(response: httpx2.Response) -> str:
    """The provider's own explanation, which is what tells one incompatibility from another."""
    try:
        body = response.json()
        message = str((body[0] if isinstance(body, list) else body)["error"]["message"])
    except (ValueError, KeyError, TypeError, IndexError):
        return "sem detalhe"
    return clean_external(" ".join(message.split())[:300]).rstrip(". ")


def _to_result(body: dict[str, Any]) -> LLMResult:
    choice = body["choices"][0]
    message, reason = choice["message"], choice.get("finish_reason")
    if message.get("refusal") or reason == "content_filter":
        raise LLMError(
            ErrorCategory.BUSINESS, "refusal", "O modelo recusou a solicitação.", is_retryable=False
        )
    if reason == "length":
        raise LLMError(
            ErrorCategory.VALIDATION,
            "max_tokens",
            "A resposta foi cortada pelo limite de tokens. Aumente CONTRATO_LENS_MAX_TOKENS ou "
            "use um modelo que aceite respostas maiores.",
            is_retryable=True,
        )
    text = message["content"]
    # Some compatible servers leave the reason out. The schema check still applies.
    if reason not in ("stop", None) or not isinstance(text, str):
        raise LLMError(
            ErrorCategory.VALIDATION,
            "unexpected_stop",
            f"Parada inesperada do modelo: {reason}.",
            is_retryable=False,
        )
    text = json_text(text)
    usage = body.get("usage") or {}
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return LLMResult(
        text=text,
        content=text,
        model=body.get("model") or "",
        usage=Usage(
            input_tokens=max((usage.get("prompt_tokens") or 0) - cached, 0),
            output_tokens=usage.get("completion_tokens") or 0,
            cache_read_input_tokens=cached,
        ),
    )
