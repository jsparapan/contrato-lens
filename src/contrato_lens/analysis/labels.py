"""Portuguese labels for internal codes. The terminal and the web interface both read them here."""

from __future__ import annotations

STEPS = {
    "extraction": "Extração",
    "analysis": "Regras da política",
    "review": "Segundo revisor",
}
SEVERITIES = {"high": "Alta", "medium": "Média", "low": "Baixa"}
OUTCOMES = {
    "accepted": "aceita",
    "retry": "devolvida ao modelo com os erros",
    "stopped:no_progress": "encerrada: os mesmos erros se repetiram",
    "stopped:retry_cap": "encerrada: limite de tentativas",
    "error:max_tokens": "cortada pelo limite de tokens",
    "error:refusal": "recusada pelo modelo",
}
OTHER_FAILURE = "falhou no fornecedor do modelo"


def outcome(code: str) -> str:
    return OUTCOMES.get(code, OTHER_FAILURE)
