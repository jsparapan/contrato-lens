"""Compact hand-written extractions (demo scripts and eval labels) expanded to the full schema."""

from __future__ import annotations

import types
import typing
from typing import Any

from contrato_lens.analysis.schema import META_KEYS, ContractExtraction

ABSENT = "absent"


def _empty(annotation: Any) -> Any:
    origin = typing.get_origin(annotation)
    if origin is list:
        return []
    if origin in (types.UnionType, typing.Union):
        return None
    return "not_stated"


def expand_field(name: str, compact: dict[str, Any] | str | None) -> dict[str, Any]:
    """`absent` or a dict with only what matters; the rest becomes null/[]/not_stated."""
    model = ContractExtraction.model_fields[name].annotation
    assert model is not None
    full: dict[str, Any] = {
        key: _empty(info.annotation)
        for key, info in model.model_fields.items()
        if key not in META_KEYS
    }
    meta = {"evidence": [], "unclear_reason": "", "confidence": 0.95}
    if compact is None or compact == ABSENT:
        return {"status": "absent", **meta, **full}
    assert isinstance(compact, dict)
    return {"status": "found", **meta, **full, **compact}


def expand_extraction(compact: dict[str, Any]) -> dict[str, Any]:
    return {name: expand_field(name, compact.get(name)) for name in ContractExtraction.model_fields}
