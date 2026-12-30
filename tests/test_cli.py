from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from contrato_lens import cli
from contrato_lens.config import Settings

Run = Callable[..., tuple[int, str]]


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **options: calls.append(options))
    return calls


@pytest.fixture
def run(
    settings: Settings,
    served: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Run:
    def call(*args: str, **changes: Any) -> tuple[int, str]:
        monkeypatch.setattr(cli, "Settings", lambda: replace(settings, demo=False, **changes))
        return cli.main(list(args)), capsys.readouterr().err

    return call


def test_demo_opens_the_interface_on_this_machine_only(
    run: Run, served: list[dict[str, Any]]
) -> None:
    code, err = run("--demo")
    assert code == 0 and "simuladas" in err
    assert served == [{"host": "127.0.0.1", "port": 8101}]


def test_models_that_receive_the_contracts_are_announced(run: Run) -> None:
    code, err = run("--modelo", "ollama/local")
    assert code == 0 and "enviado a: ollama/local." in err


def test_missing_model_stops_before_serving(run: Run, served: list[dict[str, Any]]) -> None:
    code, err = run(model="", review_model="")
    assert code == 2 and not served
    assert "Erro (no_model)" in err and "--demo" in err


def test_model_flag_overrides_the_environment(run: Run) -> None:
    code, err = run("--modelo", "inexistente/x")
    assert code == 2 and "Erro (unknown_provider)" in err


def test_reviewer_from_the_environment_never_joins_an_explicit_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "Settings", lambda: replace(settings, review_model="openai/externo"))
    parse = cli._parser().parse_args
    local = cli._settings(parse(["--modelo", "ollama/local"]))
    assert local.models == ["ollama/local"]
    both = cli._settings(parse(["--modelo", "ollama/local", "--revisor", "google/outro"]))
    assert both.models == ["ollama/local", "google/outro"]


@pytest.mark.parametrize(("name", "value"), [("AUDIT_RATE", "0,1"), ("MAX_TOKENS", "abc")])
def test_invalid_setting_is_named(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(f"CONTRATO_LENS_{name}", value)
    assert cli.main(["--demo"]) == 2
    assert f"CONTRATO_LENS_{name}" in capsys.readouterr().err
