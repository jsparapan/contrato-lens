"""The report a lawyer reads. Its types refuse findings without evidence."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, model_validator

from contrato_lens.analysis.schema import ContractExtraction, ExtractedField, ReviewVerdict, Status
from contrato_lens.analysis.steps import Attempt
from contrato_lens.analysis.validation import Issue
from contrato_lens.config import DISCLAIMER
from contrato_lens.contract.document import LocatedQuote
from contrato_lens.sources.http import Provenance


class SecondOpinion(BaseModel):
    verdict: ReviewVerdict
    reason: str
    evidence: list[LocatedQuote]


class Reviewable(BaseModel):
    """Anything a person may have to confirm. Empty reasons mean it was accepted by the rules."""

    review_reasons: list[str] = []
    human_decision: str | None = None


class FieldResult(Reviewable):
    name: str
    label: str
    status: Status
    value: dict[str, Any]
    evidence: list[LocatedQuote]
    unclear_reason: str
    confidence: float
    issues: list[Issue]
    second_opinion: SecondOpinion | None = None

    def to_extracted(self) -> ExtractedField:
        model = ContractExtraction.model_fields[self.name].annotation
        assert model is not None
        return model.model_validate(
            {
                **self.value,
                "status": self.status,
                "evidence": [q.text for q in self.evidence],
                "unclear_reason": self.unclear_reason,
                "confidence": self.confidence,
            }
        )


class Finding(Reviewable):
    id: str
    title: str
    severity: str
    kind: str
    origin: str
    explanation: str
    recommendation: str
    evidence: list[LocatedQuote]
    absence_note: str | None = None
    confidence: float | None = None
    second_opinion: SecondOpinion | None = None

    @model_validator(mode="after")
    def _has_basis(self) -> Finding:
        if not self.evidence and not self.absence_note:
            raise ValueError(f"achado {self.id} sem citação nem registro de ausência")
        return self


class Report(BaseModel):
    document_id: str
    document_name: str
    simulated: bool
    playbook: str
    fields: list[FieldResult]
    findings: list[Finding]
    compliant_rules: list[str]
    gaps: list[str]
    attempts: dict[str, list[Attempt]]
    # Set when the contract was downloaded from a public source.
    source: Provenance | None = None
    disclaimer: str = DISCLAIMER

    def field(self, name: str) -> FieldResult:
        return next(f for f in self.fields if f.name == name)

    def reviewables(self) -> dict[str, FieldResult | Finding]:
        return {
            **{f"field:{f.name}": f for f in self.fields},
            **{f"finding:{f.id}": f for f in self.findings},
        }

    def pending_targets(self) -> list[str]:
        return [
            target
            for target, item in self.reviewables().items()
            if item.review_reasons and not item.human_decision
        ]
