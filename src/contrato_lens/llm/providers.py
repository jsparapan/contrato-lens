"""Model names are `provider/model`. No provider is a default: the person running it chooses.

Adding a provider that speaks Chat Completions takes one entry here, or none at all with
`custom/<model>` and CONTRATO_LENS_BASE_URL.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from contrato_lens.llm import ErrorCategory, LLMError

CUSTOM = "custom"
ANTHROPIC = "anthropic"
OLLAMA = "ollama"
# This machine, or the service in docker-compose.yml. The interface says that local models keep
# the contract here, so no other address is accepted.
OLLAMA_HOSTS = ("127.0.0.1", "localhost", "ollama")


@dataclass(frozen=True)
class Provider:
    """A Chat Completions endpoint. `key_variable` is None when no key is needed."""

    name: str
    base_url: str
    key_variable: str | None
    tokens_parameter: str = "max_tokens"
    answer_timeout: float = 600.0

    def api_key(self) -> str | None:
        if self.key_variable is None:
            return None
        key = os.environ.get(self.key_variable)
        if not key and self.name != CUSTOM:
            raise configuration_error(
                "no_credentials",
                f"Falta a chave do fornecedor {self.name}. Defina {self.key_variable} ou rode "
                "com --demo para respostas simuladas.",
            )
        return key


CHAT_COMPLETIONS = {
    p.name: p
    for p in (
        Provider("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", "max_completion_tokens"),
        Provider(
            "google", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"
        ),
        # Without a graphics card, a single answer can take many minutes.
        Provider(OLLAMA, "http://127.0.0.1:11434/v1", None, answer_timeout=1800.0),
    )
}
NAMES = (*CHAT_COMPLETIONS, ANTHROPIC, CUSTOM)


def configuration_error(code: str, message: str) -> LLMError:
    return LLMError(ErrorCategory.PERMISSION, code, message, is_retryable=False)


def split_model(name: str) -> tuple[str, str]:
    """`openai/some-model` -> (`openai`, `some-model`). Model ids may contain slashes."""
    provider, _, model = name.partition("/")
    if not name:
        raise configuration_error(
            "no_model",
            "Nenhum modelo foi escolhido. Use --modelo FORNECEDOR/MODELO ou CONTRATO_LENS_MODEL, "
            f"com fornecedor {', '.join(NAMES)}. Para respostas simuladas, use --demo.",
        )
    if provider not in NAMES or not model:
        raise configuration_error(
            "unknown_provider",
            f"Modelo inválido: {name!r}. O formato é FORNECEDOR/MODELO, com fornecedor "
            f"{', '.join(NAMES)}.",
        )
    return provider, model


def ollama_url() -> str:
    host = os.environ.get("CONTRATO_LENS_OLLAMA_HOST") or OLLAMA_HOSTS[0]
    if host not in OLLAMA_HOSTS:
        raise configuration_error(
            "invalid_ollama_host",
            f"CONTRATO_LENS_OLLAMA_HOST aceita {', '.join(OLLAMA_HOSTS)}. Para um servidor em outra "
            "máquina, use o fornecedor custom, com https.",
        )
    return f"http://{host}:11434"


def chat_provider(name: str) -> Provider:
    if name == OLLAMA:
        return replace(CHAT_COMPLETIONS[name], base_url=f"{ollama_url()}/v1")
    if name != CUSTOM:
        return CHAT_COMPLETIONS[name]
    base_url = os.environ.get("CONTRATO_LENS_BASE_URL", "").rstrip("/")
    parts = urlsplit(base_url)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    # A contract must not cross the network in clear text.
    if not parts.hostname or not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise configuration_error(
            "invalid_base_url",
            "O fornecedor custom exige CONTRATO_LENS_BASE_URL com https, ou http em localhost.",
        )
    return Provider(CUSTOM, base_url, "CONTRATO_LENS_API_KEY")
