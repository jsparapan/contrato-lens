"""Human decisions on fields and findings. People also have to quote the contract."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from contrato_lens.analysis.pipeline import refresh_coded_findings
from contrato_lens.analysis.playbook import Playbook
from contrato_lens.analysis.report import FieldResult, Finding, Report
from contrato_lens.analysis.schema import ContractExtraction, Status, field_value
from contrato_lens.analysis.validation import Checked, Issue, check_field, schema_issues
from contrato_lens.contract.document import Document
from contrato_lens.contract.security import scan_injection

# A person may know better than the numeric heuristics, but not cite text that does not exist.
_BLOCKING = {
    "quote_not_found",
    "quote_too_short",
    "missing_evidence",
    "absent_with_value",
    "invalid_date",
    "found_without_value",
}
# The number matching is a heuristic, so a person may overrule it, but only in writing.
_NEEDS_NOTE = {"value_not_in_evidence"}


class DecisionError(Exception):
    def __init__(self, status: int, message: str, issues: list[Issue] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.issues = issues or []


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status
    value: dict[str, Any]
    evidence: list[str]
    unclear_reason: str = ""


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str
    action: Literal["approve", "correct", "dismiss"]
    reviewer: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=2000)
    correction: Correction | None = None


def apply_decision(
    report: Report, decision: Decision, document: Document, playbook: Playbook
) -> None:
    """Mutate the report. Only queued items accept a decision, and only once."""
    item = report.reviewables().get(decision.target)
    if item is None:
        raise DecisionError(404, "Item inexistente neste relatório.")
    if decision.target not in report.pending_targets():
        raise DecisionError(409, "Este item não está pendente de revisão.")
    if decision.action == "approve":
        item.human_decision = "approved"
    elif decision.action == "dismiss":
        if not isinstance(item, Finding):
            raise DecisionError(422, "Campos podem ser aprovados ou corrigidos, não descartados.")
        if not decision.note.strip():
            raise DecisionError(422, "Explique por que o achado foi descartado.")
        item.human_decision = "dismissed"
    else:
        if not isinstance(item, FieldResult) or decision.correction is None:
            raise DecisionError(422, "Correção exige um campo e os novos valores.")
        _correct(item, decision.correction, document, decision.note)
        refresh_coded_findings(report, playbook)


def _correct(field: FieldResult, correction: Correction, document: Document, note: str) -> None:
    model = ContractExtraction.model_fields[field.name].annotation
    assert model is not None
    try:
        value = model.model_validate(
            {
                **correction.value,
                "status": correction.status,
                "evidence": correction.evidence,
                "unclear_reason": correction.unclear_reason,
                "confidence": field.confidence,
            }
        )
    except ValidationError as exc:
        message = "Os valores não têm o formato esperado."
        raise DecisionError(422, message, schema_issues(exc)) from exc
    checked = Checked()
    check_field(checked, document, field.name, value, scan_injection(document))
    if blocking := [i for i in checked.issues if i.code in _BLOCKING]:
        raise DecisionError(422, "A correção não passou na validação.", blocking)
    doubts = [i for i in checked.issues if i.code in _NEEDS_NOTE]
    if doubts and not note.strip():
        raise DecisionError(422, "Cite o trecho que afirma o valor ou justifique em nota.", doubts)
    field.status = value.status
    field.value = field_value(value)
    field.evidence = checked.evidence[field.name]
    field.unclear_reason = value.unclear_reason
    field.issues = checked.issues
    field.human_decision = "corrected"
