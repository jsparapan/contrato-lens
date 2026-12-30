"""Which fields and findings need a person. Every reason is explicit and shown in the UI."""

from __future__ import annotations

import hashlib

from contrato_lens.analysis.report import FieldResult, Finding, SecondOpinion
from contrato_lens.analysis.schema import ReviewVerdict, Status, uncertain_enums


def in_audit_sample(document_id: str, target: str, rate: float) -> bool:
    """Reproducible random sample of accepted items, to detect confident mistakes."""
    digest = hashlib.sha256(f"{document_id}|{target}".encode()).digest()
    return int.from_bytes(digest[:8]) / 2**64 < rate


def _opinion_reasons(opinion: SecondOpinion | None) -> list[str]:
    if opinion is None:
        return ["Sem segunda revisão disponível."]
    if opinion.verdict is ReviewVerdict.DISPUTED:
        return [f"Segundo revisor contestou: {opinion.reason}"]
    if opinion.verdict is ReviewVerdict.UNCLEAR:
        return ["Segundo revisor não conseguiu decidir."]
    return []


def field_reasons(
    field: FieldResult,
    *,
    threshold: float,
    suspicious: bool,
    document_id: str,
    audit_rate: float,
) -> list[str]:
    reasons = [f"Validação: {issue.message}" for issue in field.issues]
    if field.status is Status.UNCLEAR:
        reasons.append(f"Texto ambíguo: {field.unclear_reason}")
    if uncertain := uncertain_enums(field.to_extracted()):
        reasons.append(f"Valor fora das opções ou incerto: {', '.join(uncertain)}.")
    if field.confidence < threshold:
        reasons.append(f"Confiança de {field.confidence:.0%}, abaixo do mínimo de {threshold:.0%}.")
    reasons += _opinion_reasons(field.second_opinion)
    if suspicious:
        reasons.append("O contrato contém texto que tenta instruir o software.")
    if not reasons and in_audit_sample(document_id, field.name, audit_rate):
        reasons.append("Amostra de auditoria: item aceito, sorteado para conferência.")
    return reasons


def finding_reasons(finding: Finding, *, threshold: float) -> list[str]:
    """Findings made by the model. Coded findings follow the review of their field."""
    reasons = _opinion_reasons(finding.second_opinion)
    if finding.kind == "unclear":
        reasons.append("Conclusão incerta.")
    if finding.severity == "high":
        reasons.append("Severidade alta em regra avaliada pelo modelo.")
    if finding.confidence is not None and finding.confidence < threshold:
        reasons.append(
            f"Confiança de {finding.confidence:.0%}, abaixo do mínimo de {threshold:.0%}."
        )
    return reasons
