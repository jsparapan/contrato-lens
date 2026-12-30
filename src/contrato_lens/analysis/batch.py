"""Analyse many contracts in batches, whatever the provider.

Each round submits one batch holding the pending request of every unfinished contract, keyed by
custom_id. Contracts that passed validation move to their next step; only the failed ones are sent
again, with their own feedback. Different contracts can be at different steps in the same batch.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from contrato_lens.analysis.pipeline import Analysis, analyse
from contrato_lens.analysis.playbook import Playbook
from contrato_lens.analysis.report import Report
from contrato_lens.analysis.steps import StepRun
from contrato_lens.config import Settings
from contrato_lens.contract.document import Document, DocumentError
from contrato_lens.llm import BatchClient, ErrorCategory, LLMError, LLMRequest

logger = logging.getLogger("contrato_lens.analysis.batch")


@dataclass
class Round:
    batch_id: str
    steps: dict[str, str]
    resumed: bool


@dataclass
class BatchOutcome:
    reports: dict[str, Report] = field(default_factory=dict)
    errors: dict[str, LLMError] = field(default_factory=dict)
    rounds: list[Round] = field(default_factory=list)


class Journal:
    """Maps the content of a submitted round to its batch id.

    Batches can take hours. If the process dies, rerunning the same command finds the batches
    already paid for by the hash of their requests instead of submitting them again.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._known: dict[str, str] = {}
        if path and path.exists():
            self._known = json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def key(round_number: int, requests: Mapping[str, LLMRequest]) -> str:
        """The round number keeps an identical resubmission from matching the failed batch."""
        payload = [
            round_number,
            {
                cid: [r.system, r.messages, r.schema.__name__, r.model, r.effort, r.max_tokens]
                for cid, r in requests.items()
            },
        ]
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def get(self, key: str) -> str | None:
        return self._known.get(key)

    def record(self, key: str, batch_id: str) -> None:
        self._known[key] = batch_id
        if self._path:
            self._path.write_text(json.dumps(self._known, indent=1), encoding="utf-8")

    def clear(self) -> None:
        """After a complete run, a new run is a new analysis."""
        self._known = {}
        if self._path:
            self._path.unlink(missing_ok=True)


def run_batch(
    documents: Sequence[Document],
    playbook: Playbook,
    settings: Settings,
    client: BatchClient,
    *,
    journal: Journal | None = None,
    poll_seconds: float = 60,
    sleep: Callable[[float], None] = time.sleep,
) -> BatchOutcome:
    if len({d.doc_id for d in documents}) != len(documents):
        raise DocumentError("Há contratos repetidos no lote (mesmo nome e conteúdo).")
    journal = journal or Journal()
    result = BatchOutcome()
    active: dict[str, tuple[Analysis, StepRun]] = {}
    for document in documents:
        generator = analyse(document, playbook, settings, simulated=client.simulated)
        active[document.doc_id] = (generator, next(generator))

    while active:
        requests = {cid: step.pending for cid, (_, step) in active.items() if step.pending}
        key = journal.key(len(result.rounds), requests)
        batch_id = journal.get(key)
        resumed = batch_id is not None
        if batch_id is None:
            batch_id = client.submit(requests)
            journal.record(key, batch_id)
        result.rounds.append(
            Round(batch_id, {cid: r.purpose for cid, r in requests.items()}, resumed)
        )
        logger.info("batch=%s items=%d resumed=%s", batch_id, len(requests), resumed)
        while not client.is_ended(batch_id):
            sleep(poll_seconds)

        outcomes = dict(client.results(batch_id))
        for custom_id in requests:
            generator, step = active[custom_id]
            outcome = outcomes.get(custom_id) or LLMError(
                ErrorCategory.TRANSIENT,
                "batch_missing",
                "O lote terminou sem resultado para este contrato.",
                is_retryable=True,
            )
            step.feed(outcome, may_resubmit=True)
            if step.pending:
                continue
            try:
                active[custom_id] = (generator, next(generator))
            except StopIteration as done:
                result.reports[custom_id] = done.value
                del active[custom_id]
            except LLMError as error:
                # One bad contract must not take the rest of the batch down.
                result.errors[custom_id] = error
                del active[custom_id]
    journal.clear()
    return result
