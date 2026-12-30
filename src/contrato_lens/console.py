"""Plain-text rendering for the terminal. Every function returns lines and prints nothing."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from contrato_lens.adjustment import AdjustmentResult, Cycle
from contrato_lens.analysis import labels
from contrato_lens.analysis.batch import BatchOutcome
from contrato_lens.analysis.report import FieldResult, Finding, Report
from contrato_lens.analysis.schema import VALUE_LABELS
from contrato_lens.contract.ptbr import format_brl
from contrato_lens.sources.http import Provenance
from contrato_lens.sources.pncp import SearchResult


def _heading(text: str) -> list[str]:
    return ["", text, "─" * len(text)]


def _one_line(text: str) -> str:
    return " ".join(text.split())


def report_lines(report: Report) -> list[str]:
    pending = len(report.pending_targets())
    return [
        *_heading(report.document_name),
        report.playbook,
        *(_provenance(report.source) if report.source else []),
        f"{len(report.findings)} achado(s), {pending} item(ns) para revisão humana",
        *_heading("Achados"),
        *(line for finding in report.findings for line in _finding(finding)),
        *(f"Lacuna: {gap}" for gap in report.gaps),
        *_heading("Termos extraídos"),
        *(line for field in report.fields for line in _field(field)),
        *_heading("Validação automática"),
        *_attempts(report),
        "",
        report.disclaimer,
    ]


def _finding(finding: Finding) -> Iterable[str]:
    yield f"[{labels.SEVERITIES[finding.severity].upper()}] {finding.title}"
    yield f"    {finding.explanation}"
    for quote in finding.evidence:
        page = f", pág. {quote.page}" if quote.page else ""
        yield f"    linha {quote.line}{page}: “{_one_line(quote.text)}”"
    if finding.absence_note:
        yield f"    {finding.absence_note}"


def _field(field: FieldResult) -> Iterable[str]:
    state = "revisar" if field.review_reasons else "aceito"
    status = VALUE_LABELS[field.status.value]
    yield f"{field.label:18} {status:11} {state:8} confiança declarada {field.confidence:.0%}"
    for reason in field.review_reasons:
        yield f"    {reason}"


def _attempts(report: Report) -> Iterable[str]:
    for step, attempts in report.attempts.items():
        for attempt in attempts:
            model = "" if report.simulated else f" ({attempt.requested})"
            outcome = labels.outcome(attempt.outcome)
            yield f"{labels.STEPS[step]}, resposta {attempt.number}{model}: {outcome}"
            for issue in attempt.issues:
                yield f"    {issue.message}"
    usage = [attempt.usage for attempts in report.attempts.values() for attempt in attempts]
    if sent := sum(u.input_tokens + u.cache_creation_input_tokens for u in usage):
        cached = sum(u.cache_read_input_tokens for u in usage)
        received = sum(u.output_tokens for u in usage)
        yield f"Tokens: {sent} enviados, {cached} lidos do cache, {received} recebidos"


def adjustment_lines(result: AdjustmentResult) -> list[str]:
    request = result.request
    lines = [
        *_heading(f"Reajuste pelo {request.index}"),
        f"R$ {format_brl(float(request.amount))}, de {request.start:%d/%m/%Y} a "
        f"{request.end:%d/%m/%Y}, a cada {request.periodicity_months} mês(es)",
    ]
    if not result.cycles:
        lines.append("A vigência termina antes de completar o primeiro ciclo. Nada foi consultado.")
    for cycle in result.cycles:
        lines += _cycle(cycle)
    if result.provenance:
        lines += _provenance(result.provenance)
    return [*lines, result.convention]


def _cycle(cycle: Cycle) -> list[str]:
    span = f"{cycle.months[0].month:%m/%Y} a {cycle.months[-1].month:%m/%Y}"
    lines = [f"A partir de {cycle.effective:%d/%m/%Y} (índices de {span})"]
    if cycle.missing:
        months = ", ".join(f"{month:%m/%Y}" for month in cycle.missing)
        return [*lines, f"    Sem cálculo: {months} sem publicação. Nenhum valor foi estimado."]
    assert cycle.accumulated_percent is not None
    text = f"    Acumulado {_percent(cycle.accumulated_percent)}"
    if cycle.amount_before is not None and cycle.amount_after is not None:
        before, after = (
            format_brl(float(cycle.amount_before)),
            format_brl(float(cycle.amount_after)),
        )
        text += f": de R$ {before} para R$ {after}"
    return [*lines, text]


def search_lines(result: SearchResult, provenance: Provenance, page: int) -> list[str]:
    lines = [f"{result.total} contrato(s) no período. Página {page} de {result.pages}."]
    for item in result.contracts:
        lines += [
            "",
            f"{item.control}  {item.orgao_entidade.razao_social}",
            f"    {_one_line(item.objeto_contrato or 'Objeto não informado')[:150]}",
        ]
    if result.hidden_individuals:
        lines += ["", f"{result.hidden_individuals} contrato(s) sem empresa contratada omitido(s)."]
    return [*lines, "", *_provenance(provenance)]


def batch_lines(result: BatchOutcome) -> list[str]:
    lines = []
    for number, round_ in enumerate(result.rounds, start=1):
        lines += _heading(f"Rodada {number} ({round_.batch_id})")
        lines += [f"{custom_id}: {labels.STEPS[step]}" for custom_id, step in round_.steps.items()]
    lines += _heading("Resultado")
    for custom_id, report in result.reports.items():
        pending = len(report.pending_targets())
        lines.append(f"{custom_id}: {len(report.findings)} achado(s), {pending} para revisão")
    return lines


def _provenance(provenance: Provenance) -> list[str]:
    origin = "cópia local de" if provenance.from_cache else "consulta em"
    when = f"{provenance.fetched_at:%d/%m/%Y %H:%M} UTC"
    return [f"Fonte: {provenance.source}, {origin} {when}", provenance.url]


def _percent(value: Decimal) -> str:
    return f"{value}%".replace(".", ",")
