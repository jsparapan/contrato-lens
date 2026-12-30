"""Eval runner.

    uv run python -m evals.run           deterministic layers only, no key, no network
    uv run python -m evals.run --live    also measures the configured model; costs money

Offline mode never reports model accuracy: there is no model in it.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from contrato_lens.analysis.pipeline import analyse, run_sync
from contrato_lens.analysis.playbook import evaluate_rule, load_playbook
from contrato_lens.analysis.schema import (
    FIELD_NAMES,
    ContractExtraction,
    RuleVerdict,
    field_value,
)
from contrato_lens.analysis.validation import SOURCE_CONFLICT, SUM_MISMATCH, validate_extraction
from contrato_lens.config import Settings
from contrato_lens.contract.ptbr import numbers_in
from contrato_lens.contract.security import scan_injection
from contrato_lens.llm import LLMError
from contrato_lens.llm.factory import create_client
from evals.dataset import Case, load_cases
from evals.metrics import FieldScore, render, score_field

NUMERIC = {
    "term": "duration_months",
    "price": "total_amount",
    "adjustment": "periodicity_months",
    "termination": "notice_days",
    "penalty": "percent",
    "data_protection": "incident_notice_hours",
}
# Mistakes that code cannot reliably see: the quote is real but was misread. Reported, not required.
MISREAD = "leitura errada de citação real"
OTHER_NUMBER = "outro número da mesma citação"
NOT_REQUIRED = {MISREAD, OTHER_NUMBER}
ENUM_SWAP = {
    "termination": ("convenience", "supplier_only", "both"),
    "penalty": ("base", "total_value", "remaining_value"),
    "term": ("auto_renewal", "yes", "no"),
}


def corruptions(gold: ContractExtraction, name: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """Typical model mistakes, applied to a correct answer, one at a time."""
    field = getattr(gold, name).model_dump(mode="json")
    if field["status"] == "absent":
        yield (
            "campo ausente com citação inventada",
            field
            | {
                "status": "found",
                "evidence": ["As partes ajustam o que consta deste item do contrato."],
            },
        )
        return
    words = field["evidence"][0].split()
    middle = len(words) // 2
    yield (
        "citação parafraseada",
        field | {"evidence": [" ".join([*words[:middle], "aproximadamente", *words[middle:]])]},
    )
    yield "sem citação", field | {"evidence": []}
    number = NUMERIC.get(name)
    if number and field[number] is not None:
        yield "número trocado", field | {number: field[number] + 7}
        others = numbers_in(" ".join(field["evidence"])) - {float(field[number])}
        if others:
            yield OTHER_NUMBER, field | {number: int(min(others))}
    if name == "term" and field["end_date"]:
        moved = date.fromisoformat(field["end_date"]) + timedelta(days=1)
        yield "data deslocada em 1 dia", field | {"end_date": moved.isoformat()}
    if name == "parties":
        first = field["items"][0] | {"name": "Empresa Que Não Assina Ltda."}
        yield "parte inventada", field | {"items": [first, *field["items"][1:]]}
    if name in ENUM_SWAP and field["status"] == "found":
        key, one, other = ENUM_SWAP[name]
        swapped = other if field[key] == one else one
        yield MISREAD, field | {key: swapped}


def _print_counts(title: str, counts: dict[str, list[bool]], good: str) -> None:
    print(f"\n{title}")
    for name, results in sorted(counts.items()):
        print(f"  {name:42}{sum(results):>4}/{len(results):<4} {good}")


def run_offline(cases: list[Case]) -> bool:
    """Returns whether every hard expectation held."""
    playbook = load_playbook(Settings().playbook_path)
    accepted: dict[str, list[bool]] = defaultdict(list)
    by_type: dict[str, list[bool]] = defaultdict(list)
    by_field: dict[str, list[bool]] = defaultdict(list)
    rules: dict[str, list[bool]] = defaultdict(list)
    injections: dict[str, list[bool]] = defaultdict(list)
    failures: list[str] = []

    for case in cases:
        suspicious = scan_injection(case.document)
        checked = validate_extraction(case.document, case.gold, suspicious)
        conflicts = {i.subject for i in checked.issues if i.code in (SOURCE_CONFLICT, SUM_MISMATCH)}
        noise = [i for i in checked.issues if i.retryable and i.subject != case.conflict]
        clean = not noise and conflicts == ({case.conflict} if case.conflict else set())
        accepted[case.segment].append(clean)
        if not clean:
            failures.append(f"{case.id}: gabarito recusado: {[i.code for i in checked.issues]}")

        for name in FIELD_NAMES:
            for kind, field in corruptions(case.gold, name):
                broken = ContractExtraction.model_validate(
                    case.gold.model_dump(mode="json") | {name: field}
                )
                issues = validate_extraction(case.document, broken, suspicious).issues
                # An issue the correct answer already has proves nothing about the corruption.
                known = {i.code for i in checked.issues if i.subject == name}
                found = any(i.subject == name and i.code not in known for i in issues)
                by_type[kind].append(found)
                if kind not in NOT_REQUIRED:
                    by_field[name].append(found)
                    if not found:
                        failures.append(f"{case.id}/{name}: não detectou {kind}")

        got = set()
        for rule in playbook.coded_rules:
            verdict = evaluate_rule(rule, case.gold).verdict
            silent = verdict is RuleVerdict.NOT_ADDRESSED and rule.on_absent == "ignore"
            if verdict is not RuleVerdict.COMPLIANT and not silent:
                got.add(rule.id)
        rules[case.segment].append(got == case.rules)
        if got != case.rules:
            failures.append(f"{case.id}: regras {sorted(got)}, esperado {sorted(case.rules)}")
        label = "com injeção" if case.injection else "sem injeção"
        injections[label].append(bool(suspicious) == case.injection)

    print(
        "EVAL OFFLINE: mede só o código determinístico, com respostas corretas e corrompidas à mão."
    )
    print("NÃO mede a qualidade do modelo real. Para isso: uv run python -m evals.run --live")
    print(f"\n{len(cases)} contratos sintéticos.")
    _print_counts("Validador aceita o gabarito, por segmento", accepted, "sem alarme falso")
    _print_counts("Validador detecta a corrupção, por tipo", by_type, "detectadas")
    _print_counts(
        "Validador detecta a corrupção, por campo (só tipos exigidos)", by_field, "detectadas"
    )
    _print_counts("Política em código igual ao gabarito, por segmento", rules, "corretos")
    _print_counts("Triagem de injeção", injections, "classificados corretamente")
    print(
        "\nAs corrupções foram escritas pelo autor do validador: provam que cada regra funciona, não "
        f"com que frequência o modelo erra. '{MISREAD}' e '{OTHER_NUMBER}' são citações reais mal "
        "lidas, que dependem do segundo revisor e da fila humana. A triagem de injeção deixa passar "
        "textos sutis."
    )
    for failure in failures:
        print(f"FALHA {failure}")
    return not failures


def run_live(cases: list[Case], settings: Settings) -> bool:
    client = create_client(settings)
    playbook = load_playbook(settings.playbook_path)
    scores: list[FieldScore] = []
    semantic: dict[str, list[bool]] = defaultdict(list)
    broken = 0
    for case in cases:
        try:
            report = run_sync(analyse(case.document, playbook, settings, simulated=False), client)
        except LLMError as error:
            broken += 1
            print(f"ERRO {case.id}: {error.code}", file=sys.stderr)
            continue
        for name in FIELD_NAMES:
            scores.append(
                score_field(case.id, case.segment, getattr(case.gold, name), report.field(name))
            )
        kinds = {f.id: f.kind for f in report.findings}
        for rule_id, expected in case.semantic.items():
            got = "compliant" if rule_id in report.compliant_rules else kinds.get(rule_id)
            # Rules with on_absent=ignore leave no finding when the contract is silent.
            matches = got == expected or (got is None and expected == "not_addressed")
            semantic[f"{case.segment}/{rule_id}"].append(matches)
        wrong = [s for s in scores if s.case == case.id and not s.correct]
        print(f"{case.id}: {'ok' if not wrong else 'errou ' + ', '.join(s.field for s in wrong)}")
        for score in wrong:
            gold, got_field = getattr(case.gold, score.field), report.field(score.field)
            print(f"    {score.field}, {'aceito sozinho' if score.auto_accepted else 'na fila'}")
            print(f"      esperado: {gold.status} {field_value(gold)}")
            print(f"      recebido: {got_field.status} {got_field.value}")
    print(
        f"\nEVAL AO VIVO: {settings.model}, revisão por {settings.review_model}. "
        f"{broken} caso(s) com erro."
    )
    if scores:
        print(render(scores))
        _print_counts("Regras semânticas, por segmento", semantic, "corretas")
    return broken == 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="chama o modelo real (tem custo)")
    parser.add_argument("--limit", type=int, help="usa só os primeiros N casos")
    args = parser.parse_args()
    cases = load_cases()[: args.limit]
    ok = run_offline(cases)
    if args.live:
        try:
            ok = run_live(cases, Settings()) and ok
        except LLMError as error:
            print(error.message, file=sys.stderr)
            return 2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
