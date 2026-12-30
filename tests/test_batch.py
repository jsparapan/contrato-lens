from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from conftest import COMPACT, CONTRACT, ScriptedClient, extraction

from contrato_lens.analysis.batch import Journal, run_batch
from contrato_lens.analysis.playbook import Playbook
from contrato_lens.config import Settings
from contrato_lens.contract.document import Document, from_text
from contrato_lens.llm import ErrorCategory, LLMError, LLMRequest, LLMResult

BAD = extraction(penalty={**COMPACT["penalty"], "evidence": ["multa inventada de 30%"]})
EXPIRED = LLMError(ErrorCategory.TRANSIENT, "batch_expired", "expirou", is_retryable=True)
INVALID = LLMError(ErrorCategory.VALIDATION, "bad_request", "inválido", is_retryable=False)


class FakeBatches:
    simulated = True
    resumable = True

    def __init__(self, clients: dict[str, ScriptedClient]) -> None:
        self.clients = clients
        self.batches: list[dict[str, LLMRequest]] = []
        self.polls = 0

    def submit(self, requests: Mapping[str, LLMRequest]) -> str:
        self.batches.append(dict(requests))
        return str(len(self.batches) - 1)

    def is_ended(self, batch_id: str) -> bool:
        self.polls += 1
        return self.polls % 2 == 0

    def results(self, batch_id: str) -> Iterator[tuple[str, LLMResult | LLMError]]:
        for custom_id, request in reversed(self.batches[int(batch_id)].items()):
            try:
                yield custom_id, self.clients[custom_id].complete(request)
            except LLMError as error:
                yield custom_id, error


def docs(*names: str) -> list[Document]:
    return [from_text(f"{name}.txt", CONTRACT) for name in names]


def test_only_failed_items_are_resubmitted(playbook: Playbook, settings: Settings) -> None:
    ok, wrong, late, broken = documents = docs("ok", "wrong", "late", "broken")
    fake = FakeBatches(
        {
            ok.doc_id: ScriptedClient(),
            wrong.doc_id: ScriptedClient(extraction=[BAD, extraction()]),
            late.doc_id: ScriptedClient(extraction=[EXPIRED, extraction()]),
            broken.doc_id: ScriptedClient(extraction=[INVALID]),
        }
    )
    sleeps: list[float] = []
    result = run_batch(documents, playbook, settings, fake, poll_seconds=5, sleep=sleeps.append)
    steps = [{cid: r.purpose for cid, r in batch.items()} for batch in fake.batches]
    assert steps[1] == {
        ok.doc_id: "analysis",
        wrong.doc_id: "extraction",
        late.doc_id: "extraction",
    }
    assert "quote_not_found" in fake.batches[1][wrong.doc_id].messages[-1]["content"]
    assert fake.batches[1][late.doc_id] == fake.batches[0][late.doc_id]
    assert set(result.reports) == {ok.doc_id, wrong.doc_id, late.doc_id}
    assert set(result.errors) == {broken.doc_id}
    assert set(sleeps) == {5}


def test_resubmission_is_capped(playbook: Playbook, settings: Settings) -> None:
    [doc] = docs("late")
    fake = FakeBatches({doc.doc_id: ScriptedClient(extraction=[EXPIRED])})
    result = run_batch([doc], playbook, settings, fake, sleep=lambda _: None)
    assert len(fake.batches) == 3
    assert result.errors[doc.doc_id].code == "batch_expired"


def test_interrupted_run_resumes_without_paying_again(
    playbook: Playbook, settings: Settings, tmp_path: Path
) -> None:
    [doc] = docs("late")
    path = tmp_path / "journal.json"
    fake = FakeBatches({doc.doc_id: ScriptedClient(extraction=[EXPIRED, extraction()])})

    def crash(_: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_batch([doc], playbook, settings, fake, journal=Journal(path), sleep=crash)
    assert len(fake.batches) == 1

    result = run_batch([doc], playbook, settings, fake, journal=Journal(path), sleep=lambda _: None)
    assert [r.resumed for r in result.rounds] == [True, False, False, False]
    assert doc.doc_id in result.reports
    assert not path.exists()


def test_duplicate_contracts_are_refused(playbook: Playbook, settings: Settings) -> None:
    with pytest.raises(ValueError, match="repetidos"):
        run_batch(docs("a", "a"), playbook, settings, FakeBatches({}))
