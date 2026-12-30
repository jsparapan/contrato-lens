"""The company playbook: a YAML of rules, each evaluated by code or, if semantic, by the model."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from contrato_lens.analysis.schema import (
    VALUE_LABELS,
    ContractExtraction,
    RuleVerdict,
    Status,
    YesNo,
)


class PlaybookError(ValueError):
    pass


class Severity(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LimitCheck(_Strict):
    type: Literal["max", "min"]
    path: str
    value: float


class OneOfCheck(_Strict):
    type: Literal["one_of"]
    path: str
    values: list[str]


class RequiredCheck(_Strict):
    type: Literal["required"]


class SemanticCheck(_Strict):
    """Needs reading comprehension. The criteria go verbatim into the analysis prompt."""

    type: Literal["semantic"]
    question: str
    compliant: str
    deviation: str


Check = Annotated[
    LimitCheck | OneOfCheck | RequiredCheck | SemanticCheck, Field(discriminator="type")
]


class Rule(_Strict):
    id: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,30}$")
    title: str
    field: str
    severity: Severity
    check: Check
    on_absent: Literal["finding", "ignore"]
    recommendation: str

    @model_validator(mode="after")
    def _path_exists(self) -> Rule:
        info = ContractExtraction.model_fields.get(self.field)
        if info is None:
            raise ValueError(f"campo desconhecido: {self.field}")
        path = getattr(self.check, "path", None)
        if path and path not in info.annotation.model_fields:
            raise ValueError(f"{self.field} não tem a propriedade {path}")
        return self


class Playbook(_Strict):
    name: str
    version: str
    review_thresholds: dict[str, float]
    rules: list[Rule]

    @model_validator(mode="after")
    def _consistent(self) -> Playbook:
        ids = [rule.id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("há regras com id repetido")
        if set(self.review_thresholds) != set(ContractExtraction.model_fields):
            raise ValueError("review_thresholds deve cobrir exatamente os campos extraídos")
        return self

    @property
    def semantic_rules(self) -> list[Rule]:
        return [r for r in self.rules if isinstance(r.check, SemanticCheck)]

    @property
    def coded_rules(self) -> list[Rule]:
        return [r for r in self.rules if not isinstance(r.check, SemanticCheck)]


def load_playbook(path: Path) -> Playbook:
    try:
        return Playbook.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError, OSError) as exc:
        raise PlaybookError(f"Política inválida em {path}: {exc}") from exc


class RuleOutcome(BaseModel):
    verdict: RuleVerdict
    detail: str


def evaluate_rule(rule: Rule, extraction: ContractExtraction) -> RuleOutcome:
    """Compare one coded rule with validated values. No model involved."""
    field = getattr(extraction, rule.field)
    if field.status is Status.ABSENT:
        return RuleOutcome(verdict=RuleVerdict.NOT_ADDRESSED, detail="Cláusula não encontrada.")
    if field.status is Status.UNCLEAR:
        return RuleOutcome(
            verdict=RuleVerdict.UNCLEAR, detail=f"Texto ambíguo: {field.unclear_reason}"
        )
    check = rule.check
    if isinstance(check, RequiredCheck):
        return RuleOutcome(verdict=RuleVerdict.COMPLIANT, detail="Cláusula presente.")
    assert isinstance(check, LimitCheck | OneOfCheck)
    value = getattr(field, check.path)
    if value is None or value == YesNo.NOT_STATED:
        return RuleOutcome(
            verdict=RuleVerdict.NOT_ADDRESSED,
            detail="A cláusula existe, mas não informa este ponto.",
        )
    if value == YesNo.UNCLEAR:
        return RuleOutcome(verdict=RuleVerdict.UNCLEAR, detail="Valor ambíguo no contrato.")
    if isinstance(check, LimitCheck):
        ok = value <= check.value if check.type == "max" else value >= check.value
        bound = "máximo" if check.type == "max" else "mínimo"
        detail = f"Contrato: {value:g}. Política: {bound} {check.value:g}."
    else:
        ok = str(value).casefold() in {v.casefold() for v in check.values}
        accepted = ", ".join(VALUE_LABELS.get(v, v) for v in check.values)
        detail = f"Contrato: {VALUE_LABELS.get(str(value), value)}. Política aceita: {accepted}."
    return RuleOutcome(
        verdict=RuleVerdict.COMPLIANT if ok else RuleVerdict.DEVIATION, detail=detail
    )
