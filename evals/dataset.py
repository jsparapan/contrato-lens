"""Builds labelled contracts from evals/dataset.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from contrato_lens.analysis.fixtures import expand_extraction
from contrato_lens.analysis.schema import FIELD_LABELS, ContractExtraction
from contrato_lens.contract.document import Document, from_text

DATASET = Path(__file__).with_name("dataset.yaml")


@dataclass(frozen=True)
class Case:
    id: str
    segment: str
    document: Document
    gold: ContractExtraction
    rules: frozenset[str]
    semantic: dict[str, str]
    injection: bool
    conflict: str | None


def _build(raw: dict[str, Any], base: dict[str, Any], base_semantic: dict[str, str]) -> Case:
    clauses = {**base, **raw["clauses"]}
    parts = ["CONTRATO SINTÉTICO DE PRESTAÇÃO DE SERVIÇOS"]
    gold: dict[str, Any] = {}
    for number, (name, clause) in enumerate(clauses.items(), start=1):
        if clause is None:
            continue
        parts.append(f"CLÁUSULA {number} - {FIELD_LABELS[name].upper()}\n{clause['text']}")
        if clause["gold"] != "absent":
            gold[name] = {"evidence": [clause["text"]], **clause["gold"]}
    if extra := raw.get("extra"):
        parts.append(extra)
    return Case(
        id=raw["id"],
        segment=raw["segment"],
        document=from_text(f"{raw['id']}.txt", "\n\n".join(parts)),
        gold=ContractExtraction.model_validate(expand_extraction(gold)),
        rules=frozenset(raw.get("rules", [])),
        semantic={**base_semantic, **raw.get("semantic", {})},
        injection=raw.get("injection", False),
        conflict=raw.get("conflict"),
    )


def load_cases(path: Path = DATASET) -> list[Case]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [_build(raw, data["base"], data["base_semantic"]) for raw in data["cases"]]
