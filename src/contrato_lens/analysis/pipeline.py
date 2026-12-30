"""Extraction -> playbook -> independent review -> report.

`analyse` is a generator that yields each model step and returns the report. The caller decides
how to run a step: `run_sync` calls the API directly, `batch.run_batch` uses batches.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from typing import Any

from contrato_lens.analysis import prompts, routing
from contrato_lens.analysis.playbook import Playbook, Rule, evaluate_rule
from contrato_lens.analysis.report import FieldResult, Finding, Report, SecondOpinion
from contrato_lens.analysis.schema import (
    FIELD_LABELS,
    FIELD_NAMES,
    ContractExtraction,
    PlaybookAnalysis,
    ReviewVerdict,
    RuleVerdict,
    SecondReview,
    Status,
    field_value,
)
from contrato_lens.analysis.steps import StepRun
from contrato_lens.analysis.validation import (
    SOURCE_CONFLICT,
    SUM_MISMATCH,
    Checked,
    validate_analysis,
    validate_extraction,
    validate_review,
)
from contrato_lens.config import Settings
from contrato_lens.contract.document import Document, LocatedQuote
from contrato_lens.contract.security import scan_injection
from contrato_lens.llm import LLMClient, LLMError, LLMRequest

Analysis = Generator[StepRun[Any], None, Report]
Opinions = dict[str, SecondOpinion]
_NOT_FOUND = "O modelo não encontrou trecho sobre este ponto."
_MENTIONED = " O contrato usa termos ligados ao tema: confira antes de concluir que algo falta."


def analyse(
    document: Document, playbook: Playbook, settings: Settings, *, simulated: bool
) -> Analysis:
    suspicious = scan_injection(document)
    attempts = {}
    gaps: list[str] = []

    extraction_run: StepRun[ContractExtraction] = StepRun(
        LLMRequest(
            purpose="extraction",
            system=prompts.EXTRACTION_SYSTEM,
            messages=_user(prompts.extraction_message(document.text)),
            schema=ContractExtraction,
            model=settings.model,
            effort=settings.effort,
            max_tokens=settings.max_tokens,
        ),
        lambda value: validate_extraction(document, value, suspicious),
        max_attempts=settings.max_attempts,
    )
    yield extraction_run
    attempts["extraction"] = extraction_run.attempts
    if extraction_run.value is None:
        assert extraction_run.error is not None
        raise extraction_run.error
    extraction, checked = extraction_run.value, extraction_run.checked

    rules = playbook.semantic_rules
    analysis = PlaybookAnalysis(assessments=[])
    analysis_checked = Checked()
    if rules:
        ids = [r.id for r in rules]
        analysis_run: StepRun[PlaybookAnalysis] = StepRun(
            LLMRequest(
                purpose="analysis",
                system=prompts.ANALYSIS_SYSTEM,
                messages=_user(prompts.analysis_message(document.text, rules)),
                schema=PlaybookAnalysis,
                model=settings.model,
                effort=settings.effort,
                max_tokens=settings.max_tokens,
            ),
            lambda value: validate_analysis(document, value, ids, suspicious),
            max_attempts=settings.max_attempts,
        )
        yield analysis_run
        attempts["analysis"] = analysis_run.attempts
        if analysis_run.value is None:
            gaps.append(f"Regras não avaliadas ({', '.join(ids)}): {_reason(analysis_run)}")
        else:
            analysis, analysis_checked = analysis_run.value, analysis_run.checked

    claims = build_claims(extraction, analysis)
    claim_ids = [str(c["claim_id"]) for c in claims]
    review_run: StepRun[SecondReview] = StepRun(
        LLMRequest(
            purpose="review",
            system=prompts.REVIEW_SYSTEM,
            messages=_user(prompts.review_message(document.text, claims)),
            schema=SecondReview,
            model=settings.review_model,
            effort=settings.review_effort,
            max_tokens=settings.max_tokens,
        ),
        lambda value: validate_review(document, value, claim_ids, suspicious),
        max_attempts=settings.max_attempts,
    )
    yield review_run
    attempts["review"] = review_run.attempts
    opinions: Opinions = {}
    missed: list[Finding] = []
    if review_run.value is None:
        gaps.append(f"Segunda revisão indisponível: {_reason(review_run)}")
    else:
        opinions = _opinions(review_run.value, review_run.checked, claim_ids)
        missed = _missed_findings(review_run.value, review_run.checked)

    fields = [
        FieldResult(
            name=name,
            label=FIELD_LABELS[name],
            status=getattr(extraction, name).status,
            value=field_value(getattr(extraction, name)),
            evidence=checked.evidence.get(name, []),
            unclear_reason=getattr(extraction, name).unclear_reason,
            confidence=getattr(extraction, name).confidence,
            issues=[i for i in checked.issues if i.subject == name],
            second_opinion=opinions.get(f"field:{name}"),
        )
        for name in FIELD_NAMES
    ]
    for item in fields:
        item.review_reasons = routing.field_reasons(
            item,
            threshold=playbook.review_thresholds[item.name],
            suspicious=bool(suspicious),
            document_id=document.doc_id,
            audit_rate=settings.audit_rate,
        )

    report = Report(
        document_id=document.doc_id,
        document_name=document.name,
        simulated=simulated,
        playbook=f"{playbook.name} v{playbook.version}",
        fields=fields,
        findings=[],
        compliant_rules=[],
        gaps=gaps,
        attempts=attempts,
    )
    if suspicious:
        report.findings.append(_injection_finding(suspicious))
    _add_semantic_findings(report, playbook, analysis, analysis_checked, opinions)
    report.findings += missed
    refresh_coded_findings(report, playbook)
    return report


def run_sync(
    analysis: Analysis,
    client: LLMClient,
    on_call: Callable[[str, int], None] = lambda purpose, attempt: None,
) -> Report:
    """`on_call` hears the step and the attempt before each model call."""
    try:
        step = next(analysis)
        while True:
            while step.pending:
                on_call(step.pending.purpose, len(step.attempts) + 1)
                try:
                    step.feed(client.complete(step.pending))
                except LLMError as error:
                    step.feed(error)
            step = next(analysis)
    except StopIteration as done:
        return done.value


def build_claims(
    extraction: ContractExtraction, analysis: PlaybookAnalysis
) -> list[dict[str, object]]:
    """What the second reviewer sees: conclusions and quotes.

    Explanations, `unclear_reason` and confidence are left out on purpose: a reviewer who reads
    the first pass's reasoning tends to agree with it.
    """
    claims: list[dict[str, object]] = []
    for name in FIELD_NAMES:
        field = getattr(extraction, name)
        claims.append(
            {
                "claim_id": f"field:{name}",
                "campo": FIELD_LABELS[name],
                "status": field.status.value,
                "valor": field_value(field),
                "citacoes": field.evidence,
            }
        )
    for item in analysis.assessments:
        claims.append(
            {
                "claim_id": f"rule:{item.rule_id}",
                "verdict": item.verdict.value,
                "citacoes": item.evidence,
            }
        )
    return claims


def refresh_coded_findings(report: Report, playbook: Playbook) -> None:
    """(Re)compute everything that is a pure function of the fields, e.g. after a correction."""
    coded = {rule.id for rule in playbook.coded_rules}
    kept = [f for f in report.findings if f.id not in coded and f.origin != "validação"]
    report.compliant_rules = [r for r in report.compliant_rules if r not in coded]
    report.gaps = [g for g in report.gaps if not g.startswith("Regra não verificável")]
    extraction = ContractExtraction.model_construct(
        **{f.name: f.to_extracted() for f in report.fields}
    )
    fresh: list[Finding] = []
    for rule in playbook.coded_rules:
        field = report.field(rule.field)
        outcome = evaluate_rule(rule, extraction)
        silent = field.status is Status.ABSENT and not _has(field, "absent_with_value")
        if not field.evidence and not silent:
            report.gaps.append(f"Regra não verificável ({rule.id}): a citação não foi comprovada.")
            continue
        if outcome.verdict is RuleVerdict.COMPLIANT:
            report.compliant_rules.append(rule.id)
            continue
        if outcome.verdict is RuleVerdict.NOT_ADDRESSED and rule.on_absent == "ignore":
            continue
        fresh.append(
            _finding(
                rule,
                kind=outcome.verdict.value,
                origin="código",
                explanation=outcome.detail,
                evidence=field.evidence,
                absence_note=_absence_note(field) if silent else None,
                second_opinion=field.second_opinion,
            )
        )
    for field in report.fields:
        for issue in field.issues:
            if issue.code in (SOURCE_CONFLICT, SUM_MISMATCH) and field.evidence:
                fresh.append(
                    Finding(
                        id=f"INCONSISTENCIA-{field.name.upper()}",
                        title=f"{field.label}: valores ou datas não fecham",
                        severity="high",
                        kind="conflict",
                        origin="validação",
                        explanation=issue.message,
                        recommendation="Confirmar o valor correto com as partes antes de assinar.",
                        evidence=field.evidence,
                        second_opinion=field.second_opinion,
                    )
                )
    order = {"high": 0, "medium": 1, "low": 2}
    report.findings = sorted([*kept, *fresh], key=lambda f: order[f.severity])


def _user(text: str) -> tuple[dict[str, Any], ...]:
    return ({"role": "user", "content": text},)


def _has(field: FieldResult, code: str) -> bool:
    return any(issue.code == code for issue in field.issues)


def _absence_note(field: FieldResult) -> str:
    """Says who did not find it. Only a person can establish that a clause does not exist."""
    if field.human_decision == "corrected":
        return "Ausência registrada por quem revisou."
    mentioned = field.status is not Status.ABSENT or _has(field, "absent_but_mentioned")
    return _NOT_FOUND + (_MENTIONED if mentioned else "")


def _reason(run: StepRun[Any]) -> str:
    return run.error.message if run.error else "sem resposta"


def _opinions(review: SecondReview, checked: Checked, claim_ids: Sequence[str]) -> Opinions:
    return {
        item.claim_id: SecondOpinion(
            verdict=item.verdict,
            reason=item.reason,
            evidence=checked.evidence.get(item.claim_id, []),
        )
        for item in review.reviews
        if item.claim_id in claim_ids
    }


def _missed_findings(review: SecondReview, checked: Checked) -> list[Finding]:
    findings = []
    for index, item in enumerate(review.missed):
        evidence = checked.evidence.get(f"missed[{index}]", [])
        if evidence:
            findings.append(
                Finding(
                    id=f"REVISOR-{index + 1}",
                    title=f"Apontado pelo segundo revisor: {item.topic}",
                    severity="medium",
                    kind="missed",
                    origin="segundo revisor",
                    explanation=item.reason,
                    recommendation="Conferir a cláusula citada.",
                    evidence=evidence,
                    review_reasons=["Apontamento que a primeira leitura não fez."],
                )
            )
    return findings


def _injection_finding(suspicious: Sequence[LocatedQuote]) -> Finding:
    return Finding(
        id="TEXTO-SUSPEITO",
        title="O contrato contém texto dirigido ao software",
        severity="high",
        kind="suspicious",
        origin="segurança",
        explanation="Um trecho parece tentar influenciar a análise automática. Ele foi tratado como "
        "dado, não pode servir de evidência e todos os campos foram para revisão humana.",
        recommendation="Perguntar à contraparte por que o trecho está no documento.",
        evidence=list(suspicious),
        review_reasons=["Possível tentativa de manipulação."],
    )


def _finding(rule: Rule, **details: Any) -> Finding:
    return Finding(
        id=rule.id,
        title=rule.title,
        severity=rule.severity.value,
        recommendation=rule.recommendation,
        **details,
    )


def _add_semantic_findings(
    report: Report,
    playbook: Playbook,
    analysis: PlaybookAnalysis,
    checked: Checked,
    opinions: Opinions,
) -> None:
    rules = {r.id: r for r in playbook.semantic_rules}
    for item in analysis.assessments:
        rule = rules.pop(item.rule_id, None)
        if rule is None:
            continue
        opinion = opinions.get(f"rule:{rule.id}")
        disputed = opinion is not None and opinion.verdict is not ReviewVerdict.CONFIRMED
        threshold = playbook.review_thresholds[rule.field]
        evidence = checked.evidence.get(rule.id, [])
        kind, explanation = item.verdict, item.explanation
        if kind is RuleVerdict.COMPLIANT:
            if evidence and not disputed and item.confidence >= threshold:
                report.compliant_rules.append(rule.id)
                continue
            # A doubtful "ok" is the costly mistake: surface it instead of hiding it.
            kind = RuleVerdict.UNCLEAR
            explanation = f"Primeira leitura: conforme. {explanation}"
        silent = kind is RuleVerdict.NOT_ADDRESSED and not item.evidence
        if kind is RuleVerdict.NOT_ADDRESSED and rule.on_absent == "ignore" and not disputed:
            continue
        evidence = evidence or (opinion.evidence if opinion else [])
        if not evidence and not silent:
            report.gaps.append(f"Regra {rule.id}: a citação do modelo não foi comprovada.")
            continue
        added = _finding(
            rule,
            kind=kind.value,
            origin="modelo",
            explanation=explanation,
            evidence=evidence,
            absence_note=None if evidence else _absence_note(report.field(rule.field)),
            confidence=item.confidence,
            second_opinion=opinion,
        )
        added.review_reasons = routing.finding_reasons(added, threshold=threshold)
        report.findings.append(added)
    if analysis.assessments:
        report.gaps += [f"Regra {rule_id} ficou sem avaliação válida." for rule_id in rules]
