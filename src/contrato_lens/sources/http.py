"""Guarded GETs: HTTPS, fixed hosts, checked redirects, size cap, deadline, bounded retries."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx2
from pydantic import BaseModel, TypeAdapter, ValidationError

from contrato_lens.errors import ErrorCategory, SourceError

logger = logging.getLogger("contrato_lens.sources")

ALLOWED_HOSTS = frozenset({"api.bcb.gov.br", "pncp.gov.br"})
MAX_JSON_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 2
MAX_RETRIES = 2
MAX_RETRY_WAIT = 10.0
DEADLINE_SECONDS = 60.0


class Provenance(BaseModel):
    source: str
    url: str
    fetched_at: datetime
    from_cache: bool


@dataclass(frozen=True)
class Fetched[T]:
    value: T
    provenance: Provenance


class _Retryable(Exception):
    def __init__(self, error: SourceError, wait: float | None = None) -> None:
        super().__init__(error.message)
        self.error = error
        self.wait = wait


def source_error(
    category: ErrorCategory, code: str, message: str, *, is_retryable: bool = False
) -> SourceError:
    return SourceError(category, code, message, is_retryable=is_retryable)


class PublicHttp:
    def __init__(
        self,
        cache_dir: Path | None,
        *,
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._cache_dir = cache_dir
        self._sleep = sleep
        self._now = now
        self._client = httpx2.Client(
            transport=transport,
            follow_redirects=False,
            timeout=httpx2.Timeout(30.0, connect=10.0),
            headers={
                "User-Agent": f"contrato-lens/{version('contrato-lens')}",
                # Compressed bodies could expand far beyond the size cap.
                "Accept-Encoding": "identity",
            },
        )

    def get_json[T](
        self,
        source: str,
        url: str,
        params: Mapping[str, str | int],
        adapter: TypeAdapter[T],
        *,
        ttl: timedelta | None = None,
        empty: Any = None,
        empty_on_404: bool = False,
    ) -> Fetched[T]:
        """Fetch and validate. Only the validated projection is cached, never the raw body.

        `empty` is the payload an HTTP 204 stands for, and also a 404 for a source known to
        answer so when there are no values. An expired copy is refetched, not served.
        """
        full_url = str(httpx2.URL(url, params=dict(params)))
        if ttl and (hit := self._read_cache(source, full_url, adapter, ttl)):
            return hit
        try:
            body = self.get_bytes(source, full_url, MAX_JSON_BYTES)
        except SourceError as exc:
            if not (empty_on_404 and exc.code == "not_found"):
                raise
            body = b""
        try:
            raw = empty if body == b"" and empty is not None else json.loads(body)
            value = adapter.validate_python(raw)
        except (ValueError, ValidationError, RecursionError) as exc:
            raise source_error(
                ErrorCategory.VALIDATION, "malformed", f"{source} devolveu dados fora do formato."
            ) from exc
        fetched = Fetched(
            value,
            Provenance(source=source, url=full_url, fetched_at=self._now(), from_cache=False),
        )
        if ttl and body:
            self._write_cache(fetched, adapter)
        return fetched

    def get_bytes(self, source: str, url: str, max_bytes: int) -> bytes:
        for attempt in range(MAX_RETRIES + 1):
            try:
                return self._get_once(source, url, max_bytes)
            except _Retryable as failure:
                wait = 2.0**attempt if failure.wait is None else failure.wait
                logger.warning(
                    "source=%s attempt=%d code=%s", source, attempt + 1, failure.error.code
                )
                if attempt == MAX_RETRIES or wait > MAX_RETRY_WAIT:
                    raise failure.error from failure
                self._sleep(wait)
        raise AssertionError("unreachable")

    def _get_once(self, source: str, url: str, max_bytes: int) -> bytes:
        deadline = time.monotonic() + DEADLINE_SECONDS
        target = httpx2.URL(url)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                if target.scheme != "https" or target.host not in ALLOWED_HOSTS or target.userinfo:
                    raise source_error(
                        ErrorCategory.PERMISSION,
                        "foreign_host",
                        f"{source} apontou para um endereço não permitido. Nada foi baixado.",
                    )
                with self._client.stream("GET", target) as response:
                    if response.is_redirect:
                        target = target.join(response.headers.get("location", ""))
                        continue
                    self._check_status(source, response)
                    return self._read(source, response, max_bytes, deadline)
        except httpx2.InvalidURL as exc:
            raise source_error(
                ErrorCategory.VALIDATION, "malformed", f"{source} devolveu um endereço inválido."
            ) from exc
        except httpx2.TransportError as exc:
            timed_out = isinstance(exc, httpx2.TimeoutException)
            raise _Retryable(
                source_error(
                    ErrorCategory.TRANSIENT,
                    "timeout" if timed_out else "connection",
                    f"{source} não respondeu a tempo."
                    if timed_out
                    else f"Falha de rede ao consultar {source}.",
                    is_retryable=True,
                )
            ) from exc
        raise source_error(
            ErrorCategory.VALIDATION, "redirect_loop", f"{source} redirecionou vezes demais."
        )

    @staticmethod
    def _check_status(source: str, response: httpx2.Response) -> None:
        status = response.status_code
        if status in (200, 204):
            return
        if status == 429 or status >= 500:
            error = source_error(
                ErrorCategory.TRANSIENT,
                "rate_limit" if status == 429 else "unavailable",
                f"{source} está indisponível ou limitou o acesso (HTTP {status}).",
                is_retryable=True,
            )
            header = response.headers.get("retry-after", "")
            raise _Retryable(error, float(header) if header.isdecimal() else None)
        if status == 404:
            raise source_error(
                ErrorCategory.BUSINESS, "not_found", f"{source} não tem esse registro."
            )
        if status in (401, 403):
            raise source_error(
                ErrorCategory.PERMISSION, "denied", f"{source} negou o acesso (HTTP {status})."
            )
        raise source_error(
            ErrorCategory.VALIDATION, "bad_request", f"{source} recusou a consulta (HTTP {status})."
        )

    @staticmethod
    def _read(source: str, response: httpx2.Response, max_bytes: int, deadline: float) -> bytes:
        if response.headers.get("content-encoding", "identity") != "identity":
            raise source_error(
                ErrorCategory.VALIDATION, "encoded", f"{source} enviou um corpo comprimido."
            )
        body = bytearray()
        for chunk in response.iter_raw():
            body += chunk
            if len(body) > max_bytes:
                raise source_error(
                    ErrorCategory.VALIDATION,
                    "too_large",
                    f"A resposta de {source} passa de {max_bytes // 1024 // 1024} MB.",
                )
            if time.monotonic() > deadline:
                raise _Retryable(
                    source_error(
                        ErrorCategory.TRANSIENT,
                        "timeout",
                        f"{source} demorou demais para enviar os dados.",
                        is_retryable=True,
                    )
                )
        return bytes(body)

    def _cache_path(self, url: str) -> Path | None:
        if self._cache_dir is None:
            return None
        return self._cache_dir / f"{hashlib.sha256(url.encode()).hexdigest()}.json"

    def _read_cache[T](
        self, source: str, url: str, adapter: TypeAdapter[T], ttl: timedelta
    ) -> Fetched[T] | None:
        path = self._cache_path(url)
        if path is None or not path.exists():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = datetime.fromisoformat(entry["fetched_at"])
            if not timedelta(0) <= self._now() - fetched_at < ttl:
                return None
            value = adapter.validate_python(entry["value"])
        except (OSError, ValueError, KeyError, TypeError):
            return None  # A damaged entry is a miss.
        return Fetched(
            value, Provenance(source=source, url=url, fetched_at=fetched_at, from_cache=True)
        )

    def _write_cache[T](self, fetched: Fetched[T], adapter: TypeAdapter[T]) -> None:
        path = self._cache_path(fetched.provenance.url)
        if path is None:
            return
        entry = {
            "url": fetched.provenance.url,
            "fetched_at": fetched.provenance.fetched_at.isoformat(),
            "value": adapter.dump_python(fetched.value, mode="json", by_alias=True),
        }
        temporary = path.with_suffix(".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(entry), encoding="utf-8")
            temporary.replace(path)
        except OSError as exc:
            logger.warning("cache write failed: %s", type(exc).__name__)
