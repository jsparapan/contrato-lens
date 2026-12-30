"""The live eval, with a scripted model in place of the real one."""

from __future__ import annotations

import pytest

from contrato_lens.config import Settings
from evals import run
from evals.dataset import load_cases
from tests.conftest import ScriptedClient


def test_live_eval_shows_what_was_expected_and_what_came(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    [case] = load_cases()[:1]
    answer = case.gold.model_dump(mode="json")
    answer["penalty"]["base"] = "total_value"
    monkeypatch.setattr(run, "create_client", lambda _: ScriptedClient(extraction=[answer]))

    assert run.run_live([case], settings)
    out = capsys.readouterr().out
    assert f"{case.id}: errou penalty\n    penalty, " in out
    expected, got = (line for line in out.splitlines() if line.startswith("      "))
    assert "esperado: found" in expected and "remaining_value" in expected
    assert "recebido: found" in got and "total_value" in got
