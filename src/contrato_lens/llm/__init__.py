"""The seam between the pipeline and any model provider: two small protocols and their data."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel

from contrato_lens.errors import ErrorCategory as ErrorCategory
from contrato_lens.errors import LLMError as LLMError


@dataclass(frozen=True)
class LLMRequest:
    purpose: str
    system: str
    # {"role", "content"}. Content is text, or what a previous LLMResult carried.
    messages: tuple[dict[str, Any], ...]
    schema: type[BaseModel]
    # `provider/model`. An empty effort leaves the provider's default.
    model: str
    effort: str
    max_tokens: int


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass(frozen=True)
class LLMResult:
    text: str
    # Opaque to the pipeline: replayed unchanged to the same adapter on retries.
    content: Any
    model: str
    usage: Usage = field(default_factory=Usage)


class LLMClient(Protocol):
    simulated: bool

    def complete(self, request: LLMRequest) -> LLMResult:
        """Return a complete answer or raise LLMError."""
        ...


class BatchClient(Protocol):
    simulated: bool
    # Whether a batch id is still valid in a later process.
    resumable: bool

    def submit(self, requests: Mapping[str, LLMRequest]) -> str: ...

    def is_ended(self, batch_id: str) -> bool: ...

    def results(self, batch_id: str) -> Iterator[tuple[str, LLMResult | LLMError]]:
        """Yield (custom_id, outcome) in any order."""
        ...
