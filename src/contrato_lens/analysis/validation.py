"""Deterministic checks on model output.

`retryable` answers one question: could a second look at the same text fix this? A misquote,
yes. A clause that is not in the contract, no: asking again only pressures the model to invent.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from contrato_lens.analysis.schema import (
    FIELD_LABELS,
    AdjustmentField,
    ContractExtraction,
    DataProtectionField,
    ExtractedField,
    JurisdictionField,
    PartiesField,
    PenaltyField,
    PlaybookAnalysis,
    PriceField,
    ReviewVerdict,
    RuleVerdict,
    SecondReview,
    Status,
    TermField,
    TerminationField,
    field_value,
    is_empty_value,
)
from contrato_lens.contract import ptbr
from contrato_lens.contract.document import MIN_QUOTE_CHARS, Document, LocatedQuote

SOURCE_CONFLICT = "source_conflict"
SUM_MISMATCH = "sum_mismatch"
YEARS, MONTHS, DAYS = (12, "anos?"), (30, "m[êe]s(?:es)?"), (24, "dias?")

FIELD_TERMS = {
    "parties": r"\bCNPJ\b|\bCPF\b",
    "term": r"vig[êe]ncia|prazo de",
    "price": r"R\$|US\$|€",
    "adjustment": r"reajust|corre[çc][ãa]o monet[áa]ria",
    "termination": r"rescis|rescind|resili|den[úu]ncia",
    "penalty": r"\bmulta|cl[áa]usula penal",
    "jurisdiction": r"\bforo\b|arbitra",
    "data_protection": r"dados pessoais|LGPD",
}
_PERIOD_WORDS = {"anual": 12, "semestral": 6, "trimestral": 3, "mensal": 1}

_PLACES = FIELD_LABELS | {
    "assessments": "avaliação das regras",
    "reviews": "conferência das conclusões",
    "missed": "pontos não vistos",
}
_PROPERTIES = {
    "start_date": "A data de início",
    "end_date": "A data de término",
    "duration_months": "O prazo em meses",
    "total_amount": "O valor total",
    "periodicity_months": "O intervalo do reajuste em meses",
    "notice_days": "O aviso prévio em dias",
    "percent": "O percentual da multa",
    "incident_notice_hours": "O prazo de aviso de incidente em horas",
    "city": "A cidade do foro",
}
_SCHEMA_PROBLEMS = {
    "missing": "não foi preenchido",
    "json_invalid": "a resposta não é um JSON válido",
    "enum": "o valor não está entre as opções aceitas",
    "literal_error": "o valor não está entre as opções aceitas",
    "extra_forbidden": "não faz parte do formato pedido",
}


class Issue(BaseModel):
    subject: str
    code: str
    message: str
    retryable: bool
    # Instruction for the model's retry. People only see the message.
    hint: str = ""


@dataclass
class Checked:
    """Issues plus the located evidence, keyed by field name, rule id or claim id."""

    issues: list[Issue] = field(default_factory=list)
    evidence: dict[str, list[LocatedQuote]] = field(default_factory=dict)

    def add(
        self, subject: str, code: str, message: str, *, retryable: bool = True, hint: str = ""
    ) -> None:
        self.issues.append(
            Issue(subject=subject, code=code, message=message, retryable=retryable, hint=hint)
        )


def schema_issues(error: ValidationError) -> list[Issue]:
    """Pydantic's errors: a message for people and the original text as a hint for the model."""
    issues = []
    for item in error.errors():
        path = [str(part) for part in item["loc"]]
        problem = _SCHEMA_PROBLEMS.get(item["type"], "o valor não tem o formato esperado")
        hint = item["msg"]
        if item["type"] == "json_invalid":
            hint = "Responda só com o objeto JSON, sem texto antes ou depois."
        elif path:
            place = " > ".join([_PLACES.get(path[0], path[0]), *path[1:]])
            problem = f"{place}: {problem}"
        issues.append(
            Issue(
                subject=".".join(path) or "resposta",
                code="schema_invalid",
                message=f"{problem[0].upper()}{problem[1:]}.",
                retryable=True,
                hint=hint,
            )
        )
    return issues


def check_quotes(
    out: Checked,
    document: Document,
    subject: str,
    quotes: Iterable[str],
    suspicious: Sequence[LocatedQuote],
) -> None:
    located: list[LocatedQuote] = []
    for quote in quotes:
        if len(quote.strip()) < MIN_QUOTE_CHARS:
            out.add(
                subject, "quote_too_short", f"A citação {quote!r} é curta demais para provar algo."
            )
            continue
        hit = document.locate(quote)
        if hit is None:
            out.add(
                subject,
                "quote_not_found",
                f"A citação {quote!r} não existe no contrato.",
                hint="Copie o trecho literalmente, sem resumir, juntar partes distantes ou usar "
                "reticências.",
            )
        elif any(hit.start < s.end and s.start < hit.end for s in suspicious):
            out.add(
                subject,
                "evidence_in_suspicious_text",
                "A evidência está em trecho que tenta instruir o software.",
                retryable=False,
            )
        else:
            located.append(hit)
    out.evidence[subject] = located


def _supported(value: float, evidence: str, larger_unit: tuple[int, str] | None = None) -> bool:
    """True when the evidence states the number, directly or in a larger unit (2 anos = 24)."""
    if any(abs(value - n) < 0.005 for n in ptbr.numbers_in(evidence)):
        return True
    if larger_unit is None:
        return False
    factor, unit = larger_unit
    return any(abs(value - n * factor) < 0.005 for n in ptbr.numbers_before(evidence, unit))


def _contains(needle: str, evidence: str) -> bool:
    def squash(text: str) -> str:
        return " ".join(text.casefold().split())

    return squash(needle) in squash(evidence)


def _check_parties(out: Checked, value: PartiesField, evidence: str) -> None:
    for party in value.items:
        if not _contains(party.name, evidence):
            _unsupported(out, "parties", "name", party.name, "O nome")
        if party.tax_id and not _contains(party.tax_id, evidence):
            _unsupported(out, "parties", "tax_id", party.tax_id, "O CNPJ ou CPF")
        if party.role == "other" and not party.role_detail:
            _no_detail(out, "parties", "O papel da parte", "role")


def _unsupported(
    out: Checked, subject: str, name: str, value: object, label: str | None = None
) -> None:
    """`name` is the property the model filled in; people read its label."""
    shown = f"{value:g}" if isinstance(value, float) and value < 1e6 else str(value)
    out.add(
        subject,
        "value_not_in_evidence",
        f"{label or _PROPERTIES[name]} ({shown}) não aparece nas citações.",
        hint=f"Propriedade: {name}. Cite o trecho que a afirma ou corrija o valor; se o contrato "
        "não a afirma, use null. Não calcule valores.",
    )


def _no_detail(out: Checked, subject: str, label: str, name: str) -> None:
    out.add(
        subject,
        "other_without_detail",
        f"{label} consta como “outro”, sem dizer qual.",
        hint=f"{name}=other exige {name}_detail.",
    )


def _check_term(out: Checked, value: TermField, evidence: str) -> None:
    stated = ptbr.dates_in(evidence)
    parsed = {}
    for name in ("start_date", "end_date"):
        raw = getattr(value, name)
        if raw is None:
            continue
        day = ptbr.parse_iso(raw)
        if day is None:
            out.add(
                "term",
                "invalid_date",
                f"{_PROPERTIES[name]} ({raw}) não é uma data válida.",
                hint=f"{name} exige o formato AAAA-MM-DD.",
            )
        elif day not in stated:
            _unsupported(out, "term", name, raw)
        else:
            parsed[name] = day
    months = value.duration_months
    if months is not None and not _supported(months, evidence, YEARS):
        _unsupported(out, "term", "duration_months", months)
        months = None
    start, end = parsed.get("start_date"), parsed.get("end_date")
    if start and end:
        # Each date was matched to the text, so a contradiction belongs to the contract.
        if end <= start:
            _conflict(out, "term", f"O término ({end}) não é posterior ao início ({start}).")
        elif months is not None and abs(ptbr.months_between(start, end) - months) > 0.15:
            _conflict(
                out,
                "term",
                f"O prazo de {months} meses não corresponde ao período {start} a {end}.",
            )


def _conflict(out: Checked, subject: str, message: str) -> None:
    out.add(subject, SOURCE_CONFLICT, message, retryable=False)


def _check_price(out: Checked, value: PriceField, evidence: str) -> None:
    all_supported = True
    amounts: list[tuple[str, float, str | None]] = []
    if value.total_amount is not None:
        amounts.append(("total_amount", value.total_amount, None))
    for item in value.installments:
        label = f"da parcela “{item.description}”"
        amounts.append(("unit_amount", item.unit_amount, f"O valor {label}"))
        if item.quantity != 1:
            amounts.append(("quantity", float(item.quantity), f"A quantidade {label}"))
    for name, amount, label in amounts:
        if not _supported(amount, evidence):
            all_supported = False
            _unsupported(out, "price", name, amount, label)
    if value.total_amount is None or not value.installments or not all_supported:
        return
    # Compare in cents: these are money values that arrived as JSON floats.
    total = round(value.total_amount * 100)
    summed = sum(round(i.unit_amount * 100) * i.quantity for i in value.installments)
    if total != summed:
        out.add(
            "price",
            SUM_MISMATCH,
            f"As parcelas somam R$ {ptbr.format_brl(summed / 100)}, mas o total informado é "
            f"R$ {ptbr.format_brl(total / 100)}.",
            hint="Verifique se faltou ou sobrou alguma parcela. Se o próprio contrato for "
            "inconsistente, mantenha os valores literais.",
        )


def _check_adjustment(out: Checked, value: AdjustmentField, evidence: str) -> None:
    months = value.periodicity_months
    if months is not None:
        by_word = any(w in evidence.casefold() and n == months for w, n in _PERIOD_WORDS.items())
        if not by_word and not _supported(months, evidence, YEARS):
            _unsupported(out, "adjustment", "periodicity_months", months)
    if value.index == "other" and not value.index_detail:
        _no_detail(out, "adjustment", "O índice", "index")


def _check_scalar(out: Checked, name: str, value: ExtractedField, evidence: str) -> None:
    match value:
        case TerminationField(notice_days=int(days)) if not _supported(days, evidence, MONTHS):
            _unsupported(out, name, "notice_days", days)
        case PenaltyField(percent=float(percent)) if not _supported(percent, evidence):
            _unsupported(out, name, "percent", percent)
        case DataProtectionField(incident_notice_hours=int(hours)) if not _supported(
            hours, evidence, DAYS
        ):
            _unsupported(out, name, "incident_notice_hours", hours)
        case JurisdictionField(city=str(city)) if not _contains(city, evidence):
            _unsupported(out, name, "city", city)
    if isinstance(value, PenaltyField) and value.base == "other" and not value.base_detail:
        _no_detail(out, name, "A base da multa", "base")


def check_values(out: Checked, name: str, value: ExtractedField, evidence: str) -> None:
    match value:
        case PartiesField():
            _check_parties(out, value, evidence)
        case TermField():
            _check_term(out, value, evidence)
        case PriceField():
            _check_price(out, value, evidence)
        case AdjustmentField():
            _check_adjustment(out, value, evidence)
        case _:
            _check_scalar(out, name, value, evidence)


def check_field(
    out: Checked,
    document: Document,
    name: str,
    value: ExtractedField,
    suspicious: Sequence[LocatedQuote],
) -> None:
    if value.status is Status.ABSENT:
        out.evidence[name] = []
        if value.evidence or not is_empty_value(value):
            out.add(
                name,
                "absent_with_value",
                "O tema foi marcado como ausente, mas veio com valor ou citação.",
                hint="status=absent não admite evidência nem valores. Se a cláusula existe, use found; se não existe, deixe null, lista vazia ou "
                "not_stated.",
            )
        elif re.search(FIELD_TERMS[name], document.text, re.IGNORECASE):
            out.add(
                name,
                "absent_but_mentioned",
                "O modelo não encontrou a cláusula, mas o texto contém termos relacionados.",
                retryable=False,
            )
        return
    if not value.evidence:
        out.add(
            name,
            "missing_evidence",
            "A resposta veio sem citação do contrato.",
            hint=f"status={value.status} exige ao menos uma citação literal.",
        )
        out.evidence[name] = []
        return
    if value.status is Status.FOUND and is_empty_value(value):
        out.add(
            name,
            "found_without_value",
            "O tema foi marcado como encontrado, mas sem nenhum valor.",
            hint=f"Propriedades vazias: {sorted(field_value(value))}. "
            "Use unclear e explique, ou preencha o que o texto afirma.",
        )
    if value.status is Status.UNCLEAR and not value.unclear_reason.strip():
        out.add(
            name,
            "unclear_without_reason",
            "O tema foi marcado como ambíguo, sem explicar por quê.",
            hint="Preencha unclear_reason.",
        )
    before = len(out.issues)
    check_quotes(out, document, name, value.evidence, suspicious)
    if len(out.issues) == before:
        check_values(out, name, value, "\n".join(q.text for q in out.evidence[name]))


def validate_extraction(
    document: Document, extraction: ContractExtraction, suspicious: Sequence[LocatedQuote]
) -> Checked:
    out = Checked()
    for name in ContractExtraction.model_fields:
        check_field(out, document, name, getattr(extraction, name), suspicious)
    return out


def _check_coverage(out: Checked, expected: Sequence[str], given: Sequence[str]) -> None:
    for item in expected:
        if given.count(item) != 1:
            out.add(item, "wrong_coverage", f"{item} deve aparecer exatamente uma vez na resposta.")
    for item in sorted(set(given) - set(expected)):
        out.add(item, "unknown_id", f"{item} não foi pedido. Remova-o.")


def validate_analysis(
    document: Document,
    analysis: PlaybookAnalysis,
    rule_ids: Sequence[str],
    suspicious: Sequence[LocatedQuote],
) -> Checked:
    out = Checked()
    _check_coverage(out, rule_ids, [a.rule_id for a in analysis.assessments])
    for item in analysis.assessments:
        if item.verdict in (RuleVerdict.COMPLIANT, RuleVerdict.DEVIATION) and not item.evidence:
            out.add(
                item.rule_id,
                "missing_evidence",
                "A conclusão veio sem citação do contrato.",
                hint=f"verdict={item.verdict} exige citação literal.",
            )
        check_quotes(out, document, item.rule_id, item.evidence, suspicious)
    return out


def validate_review(
    document: Document,
    review: SecondReview,
    claim_ids: Sequence[str],
    suspicious: Sequence[LocatedQuote],
) -> Checked:
    out = Checked()
    _check_coverage(out, claim_ids, [r.claim_id for r in review.reviews])
    for item in review.reviews:
        if item.verdict is ReviewVerdict.DISPUTED and not item.reason.strip():
            out.add(
                item.claim_id,
                "missing_reason",
                "A contestação veio sem motivo.",
                hint="disputed exige reason.",
            )
        check_quotes(out, document, item.claim_id, item.evidence, suspicious)
    for index, missed in enumerate(review.missed):
        subject = f"missed[{index}]"
        if not missed.evidence:
            out.add(
                subject,
                "missing_evidence",
                "Um ponto não visto veio sem citação do contrato.",
                hint="Todo item em missed exige citação literal.",
            )
        check_quotes(out, document, subject, missed.evidence, suspicious)
    return out
