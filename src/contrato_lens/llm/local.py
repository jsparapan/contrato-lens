"""Models installed in Ollama on this machine, offered in the interface as the local option."""

from __future__ import annotations

from typing import Any

import httpx2

from contrato_lens.llm.providers import OLLAMA, ollama_url


def installed_models(transport: httpx2.BaseTransport | None = None) -> list[str]:
    """`ollama/<model>` names. Empty when Ollama is not running: having it is optional."""
    url = f"{ollama_url()}/api/tags"
    timeout = httpx2.Timeout(3.0, connect=0.5)
    try:
        with httpx2.Client(transport=transport, timeout=timeout, trust_env=False) as client:
            response = client.get(url)
            response.raise_for_status()
            models = response.json()["models"]
            return sorted(f"{OLLAMA}/{m['name']}" for m in models if _runs_here(m))
    except (httpx2.HTTPError, ValueError, KeyError, TypeError):
        return []


def _runs_here(model: dict[str, Any]) -> bool:
    """Ollama also lists models that run on its cloud, which would send the contract away."""
    tag = model["name"].rpartition(":")[2]
    remote = model.get("remote_host") or model.get("remote_model") or tag.endswith("cloud")
    embedding = "bert" in ((model.get("details") or {}).get("family") or "")
    return not remote and not embedding
