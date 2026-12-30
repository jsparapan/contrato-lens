"""Settings come from environment variables, documented in docs/configuracao.md."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from contrato_lens.errors import AppError, ErrorCategory

DATA_DIR = Path(__file__).parent / "data"
DISCLAIMER = (
    "Ferramenta de apoio à triagem. Não presta consultoria jurídica e não substitui a análise "
    "de um advogado."
)
DEMO_NOTICE = (
    "Modo demonstração: as respostas do modelo são simuladas, escritas à mão para os contratos de "
    "exemplo. Validação, política e fila de revisão são o código real."
)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(f"CONTRATO_LENS_{name}") or default


def _number[N: (int, float)](name: str, default: str, kind: Callable[[str], N], top: float) -> N:
    raw = _env(name, default)
    try:
        value = kind(raw)
    except ValueError:
        value = kind("-1")
    if not 0 <= value <= top:
        raise AppError(
            ErrorCategory.VALIDATION,
            "invalid_setting",
            f"CONTRATO_LENS_{name}={raw!r} é inválido. Use um número de 0 a {top:.0f}, com ponto "
            f"decimal se precisar. O padrão é {default}.",
            is_retryable=False,
        )
    return value


@dataclass(frozen=True)
class Settings:
    demo: bool = field(default_factory=lambda: _env("DEMO") == "1")
    # `provider/model`. Empty on purpose: no provider is a default.
    model: str = field(default_factory=lambda: _env("MODEL"))
    review_model: str = field(default_factory=lambda: _env("REVIEW_MODEL", _env("MODEL")))
    # Empty means the provider's own default.
    effort: str = field(default_factory=lambda: _env("EFFORT"))
    review_effort: str = field(default_factory=lambda: _env("REVIEW_EFFORT", _env("EFFORT")))
    json_mode: str = field(default_factory=lambda: _env("JSON_MODE", "schema"))
    max_tokens: int = field(default_factory=lambda: _number("MAX_TOKENS", "32000", int, 1e6))
    max_attempts: int = 3
    audit_rate: float = field(default_factory=lambda: _number("AUDIT_RATE", "0.1", float, 1))
    playbook_path: Path = field(
        default_factory=lambda: Path(_env("PLAYBOOK", str(DATA_DIR / "playbook.yaml")))
    )
    db_path: Path = field(default_factory=lambda: Path(_env("DB", "contrato_lens.db")))
    cache_dir: Path = field(default_factory=lambda: Path(_env("CACHE", ".cache/contrato-lens")))

    @property
    def models(self) -> list[str]:
        """Every model that receives the contract, for telling the person before it is sent."""
        return [] if self.demo else list(dict.fromkeys([self.model, self.review_model]))

    @property
    def store_path(self) -> Path:
        """Simulated reports never share a database with real ones."""
        return self.db_path.with_stem(f"{self.db_path.stem}-demo") if self.demo else self.db_path
