"""JSON answers when a provider cannot enforce the schema itself. The pipeline validates them all."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel

# Constraints that some strict-schema implementations reject. Pydantic still enforces them.
_UNSUPPORTED = {"title", "default", "minimum", "maximum", "format"}
_THINKING = re.compile(r"\A\s*<think>.*?</think>", re.DOTALL)
_FENCED = re.compile(r"\A\s*```(?:json)?\s*\n(.*?)\s*```\s*\Z", re.DOTALL | re.IGNORECASE)


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    def clean(node: Any, *, named: bool = False) -> Any:
        """`named` marks maps keyed by property or type names, whose keys are not keywords."""
        if isinstance(node, list):
            return [clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        return {
            key: clean(value, named=not named and key in {"properties", "$defs"})
            for key, value in node.items()
            if named or key not in _UNSUPPORTED
        }

    return clean(model.model_json_schema())


def with_schema(system: str, model: type[BaseModel]) -> str:
    """The system prompt asking for the schema in words."""
    schema = json.dumps(strict_schema(model), ensure_ascii=False)
    return f"{system}\n\nResponda só com um objeto JSON que siga este esquema:\n{schema}"


def json_text(text: str) -> str:
    """Drops the reasoning block and the Markdown fence some models put around the answer."""
    text = _THINKING.sub("", text, count=1)
    fenced = _FENCED.match(text)
    return (fenced[1] if fenced else text).strip()
