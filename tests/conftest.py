from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contrato_lens.analysis.fixtures import expand_extraction
from contrato_lens.analysis.playbook import Playbook, load_playbook
from contrato_lens.config import DATA_DIR, Settings
from contrato_lens.contract.document import Document, from_text
from contrato_lens.llm import LLMError, LLMRequest, LLMResult

CONTRACT = """CONTRATO SINTÉTICO

CONTRATANTE: Oficina Nuvem Fictícia Ltda., CNPJ 11.111.111/0001-11.
CONTRATADA: Mapa de Areia Imaginário Ltda., CNPJ 22.222.222/0001-22.

CLÁUSULA 1 - PRAZO
O contrato vigorará por 12 (doze) meses, de 01/02/2027 a 31/01/2028.

CLÁUSULA 2 - PREÇO
O preço total é de R$ 24.000,00, pago em 12 (doze) parcelas de R$ 2.000,00.

CLÁUSULA 3 - MULTA
O encerramento antecipado sujeita a parte a multa de 30% sobre o valor total do contrato.
"""

COMPACT: dict[str, Any] = {
    "parties": {
        "evidence": [
            "CONTRATANTE: Oficina Nuvem Fictícia Ltda., CNPJ 11.111.111/0001-11.",
            "CONTRATADA: Mapa de Areia Imaginário Ltda., CNPJ 22.222.222/0001-22.",
        ],
        "items": [
            {
                "name": "Oficina Nuvem Fictícia Ltda.",
                "role": "customer",
                "role_detail": None,
                "tax_id": "11.111.111/0001-11",
            }
        ],
    },
    "term": {
        "evidence": ["O contrato vigorará por 12 (doze) meses, de 01/02/2027 a 31/01/2028."],
        "start_date": "2027-02-01",
        "end_date": "2028-01-31",
        "duration_months": 12,
    },
    "price": {
        "evidence": ["O preço total é de R$ 24.000,00, pago em 12 (doze) parcelas de R$ 2.000,00."],
        "currency": "BRL",
        "total_amount": 24000,
        "installments": [{"description": "Parcela", "quantity": 12, "unit_amount": 2000}],
    },
    "penalty": {
        "evidence": ["multa de 30% sobre o valor total do contrato."],
        "percent": 30,
        "base": "total_value",
    },
}


def extraction(**changes: Any) -> dict[str, Any]:
    return expand_extraction({**COMPACT, **changes})


def analysis_answer(**verdicts: str) -> dict[str, Any]:
    ids = ("RENOVACAO-SILENCIOSA", "DADOS-FINALIDADE")
    return {
        "assessments": [
            {
                "rule_id": rule,
                "evidence": [],
                "explanation": "SEGREDO-DO-RACIOCINIO",
                "verdict": verdicts.get(rule, "not_addressed"),
                "confidence": 0.95,
            }
            for rule in ids
        ]
    }


def review_answer(request: LLMRequest, **overrides: Any) -> dict[str, Any]:
    text = request.messages[0]["content"]
    claims = json.loads(text.split("<afirmacoes>")[1].split("</afirmacoes>")[0])
    default = {"evidence": [], "reason": "ok", "verdict": "confirmed"}
    return {
        "reviews": [
            {"claim_id": c["claim_id"], **default, **overrides.get(c["claim_id"], {})}
            for c in claims
        ],
        "missed": [],
    }


Answer = dict[str, Any] | LLMError | Callable[[LLMRequest], dict[str, Any]]


class ScriptedClient:
    """Answers per step, in order; the last one repeats. Records every request."""

    simulated = True

    def __init__(self, **answers: list[Answer]) -> None:
        self.answers = {
            "extraction": [extraction()],
            "analysis": [analysis_answer()],
            "review": [review_answer],
            **answers,
        }
        self.requests: list[LLMRequest] = []

    def of(self, purpose: str) -> list[LLMRequest]:
        return [r for r in self.requests if r.purpose == purpose]

    def complete(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        queue = self.answers[request.purpose]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, LLMError):
            raise answer
        text = json.dumps(answer(request) if callable(answer) else answer, ensure_ascii=False)
        content = [
            {"type": "opaque-to-the-pipeline"},
            {"type": "text", "text": text},
        ]
        return LLMResult(text=text, content=content, model="fake")


@pytest.fixture
def document() -> Document:
    return from_text("contrato.txt", CONTRACT)


@pytest.fixture
def playbook() -> Playbook:
    return load_playbook(DATA_DIR / "playbook.yaml")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        demo=True,
        model="openai/modelo-a",
        review_model="ollama/modelo-b",
        audit_rate=0.0,
        playbook_path=DATA_DIR / "playbook.yaml",
        db_path=tmp_path / "test.db",
        cache_dir=tmp_path / "cache",
    )
