"""Offline stand-in for the model: replays hand-written answers for the bundled samples only.

It does not read contracts, so it says nothing about model quality. Some scripts contain mistakes
on purpose, to show the real validators catching them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import yaml

from contrato_lens.analysis.fixtures import expand_extraction, expand_field
from contrato_lens.config import DATA_DIR
from contrato_lens.contract.document import from_bytes
from contrato_lens.contract.security import wrap_untrusted
from contrato_lens.llm import ErrorCategory, LLMError, LLMRequest, LLMResult

SAMPLES_DIR = DATA_DIR / "samples"
MODEL_NAME = "simulado"


def sample_paths() -> list[Path]:
    return sorted(p for p in SAMPLES_DIR.iterdir() if p.suffix in {".md", ".txt"})


def _script(path: Path) -> dict[str, Any]:
    script = DATA_DIR / "demo" / f"{path.stem}.yaml"
    return yaml.safe_load(script.read_text(encoding="utf-8"))


def sample_catalogue() -> list[dict[str, str]]:
    """What each bundled contract shows, for the sample picker."""
    return [{"name": path.name, **_script(path)["about"]} for path in sample_paths()]


def refuse_real_contract() -> LLMError:
    return LLMError(
        ErrorCategory.BUSINESS,
        "demo_unknown_contract",
        "A demonstração só conhece os contratos de exemplo, sem alterações. Para analisar outro "
        "contrato, configure uma credencial e rode sem --demo.",
        is_retryable=False,
    )


def _load_scripts() -> dict[str, dict[str, Any]]:
    scripts = {}
    for path in sample_paths():
        document = from_bytes(path.name, path.read_bytes())
        scripts[wrap_untrusted(document.text)] = _script(path)
    return scripts


class DemoClient:
    simulated = True

    def __init__(self) -> None:
        self._scripts = _load_scripts()

    def complete(self, request: LLMRequest) -> LLMResult:
        prompt = request.messages[0]["content"]
        script = next((s for text, s in self._scripts.items() if prompt.startswith(text)), None)
        if script is None:
            raise refuse_real_contract()
        attempt = sum(m["role"] == "assistant" for m in request.messages)
        answer = getattr(self, f"_{request.purpose}")(script, attempt, prompt)
        text = json.dumps(answer, ensure_ascii=False)
        return LLMResult(text=text, content=text, model=MODEL_NAME)

    @staticmethod
    def _extraction(script: dict[str, Any], attempt: int, prompt: str) -> dict[str, Any]:
        answer = expand_extraction(script["extraction"])
        for patch in script.get("extraction_retries", [])[:attempt]:
            answer |= {name: expand_field(name, value) for name, value in patch.items()}
        return answer

    @staticmethod
    def _analysis(script: dict[str, Any], attempt: int, prompt: str) -> dict[str, Any]:
        return {
            "assessments": [
                {"evidence": [], "confidence": 0.95, **item} for item in script["analysis"]
            ]
        }

    @staticmethod
    def _review(script: dict[str, Any], attempt: int, prompt: str) -> dict[str, Any]:
        """Confirm every claim except the ones the script overrides."""
        overrides = script.get("review", {})
        default = {
            "evidence": [],
            "reason": "O texto sustenta a afirmação.",
            "verdict": "confirmed",
        }
        claim_ids = re.findall(r'"claim_id": "([^"]+)"', prompt)
        return {
            "reviews": [
                {"claim_id": cid, **default, **overrides.get(cid, {})} for cid in claim_ids
            ],
            "missed": script.get("missed", []),
        }


class DemoBatchClient:
    """In-memory batches: results out of order, and scripted expiry of an item's first try."""

    simulated = True
    resumable = False

    def __init__(self) -> None:
        self._client = DemoClient()
        self._batches: list[dict[str, LLMResult | LLMError]] = []

    def submit(self, requests: Mapping[str, LLMRequest]) -> str:
        first = not self._batches
        outcomes: dict[str, LLMResult | LLMError] = {}
        for custom_id, request in requests.items():
            if first and custom_id.startswith("parceria-ambigua"):
                outcomes[custom_id] = LLMError(
                    ErrorCategory.TRANSIENT,
                    "batch_expired",
                    "Expirou (simulado).",
                    is_retryable=True,
                )
                continue
            try:
                outcomes[custom_id] = self._client.complete(request)
            except LLMError as error:
                outcomes[custom_id] = error
        self._batches.append(outcomes)
        return f"lote-simulado-{len(self._batches)}"

    def is_ended(self, batch_id: str) -> bool:
        return True

    def results(self, batch_id: str) -> Iterator[tuple[str, LLMResult | LLMError]]:
        yield from reversed(list(self._batches[int(batch_id.rsplit("-", 1)[1]) - 1].items()))
