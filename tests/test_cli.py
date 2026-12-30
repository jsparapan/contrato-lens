from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import pytest
from support import CONTROL, Server, recorded

from contrato_lens import cli
from contrato_lens.config import Settings

Run = Callable[..., tuple[int, str, str]]


@pytest.fixture
def run(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Run:
    def call(*args: str, server: Server | None = None, **changes: Any) -> tuple[int, str, str]:
        monkeypatch.setattr(cli, "Settings", lambda: replace(settings, demo=False, **changes))
        monkeypatch.setattr(cli, "PublicHttp", lambda _: server.http if server else None)
        code = cli.main(list(args))
        out, err = capsys.readouterr()
        return code, out, err

    return call


def test_demo_analysis_is_labelled_and_shows_the_correction(run: Run) -> None:
    code, out, err = run("analisar", "--demo")
    assert code == 0 and "simuladas" in err
    assert "Multa rescisória de até 10%" in out
    assert "devolvida ao modelo com os erros" in out and "resposta 2: aceita" in out


def test_json_output_is_only_json(run: Run) -> None:
    _, out, _ = run("analisar", "--demo", "--json")
    assert json.loads(out)["simulated"] is True


def test_adjustment_uses_published_rates(run: Run) -> None:
    server = Server(recorded("bcb_ipca.json"))
    code, out, _ = run("analisar", "--demo", "--reajuste", server=server)
    assert code == 0 and "de R$ 10.000,00 para R$ 10.381,25" in out


def test_source_failure_keeps_the_report_and_fails_the_command(run: Run) -> None:
    server = Server(httpx2.Response(400))
    code, out, err = run("analisar", "--demo", "--reajuste", server=server)
    assert code == 2 and "Achados" in out
    assert "Erro (bad_request)" in err and "para R$" not in out


def test_missing_configuration_stops_before_reading_anything(run: Run) -> None:
    code, out, err = run("analisar", "nao-existe.pdf", model="", review_model="")
    assert code == 2 and not out
    assert "Erro (no_model)" in err and "--demo" in err


def test_missing_file_is_named(run: Run) -> None:
    code, _, err = run("analisar", "--demo", "nao-existe.pdf")
    assert code == 2 and "Arquivo não encontrado: nao-existe.pdf" in err


def test_demo_refuses_a_real_contract_before_downloading_it(run: Run) -> None:
    server = Server({})
    code, _, err = run("analisar", "--demo", "--pncp", CONTROL, server=server)
    assert code == 2 and "demo_unknown_contract" in err and not server.requests


def test_model_flag_overrides_the_environment(run: Run) -> None:
    code, _, err = run("analisar", "--modelo", "inexistente/x")
    assert code == 2 and "Erro (unknown_provider)" in err


def test_reviewer_from_the_environment_never_joins_an_explicit_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "Settings", lambda: replace(settings, review_model="openai/externo"))
    parse = cli._parser().parse_args
    local = cli._settings(parse(["analisar", "--modelo", "ollama/local"]))
    assert local.models == ["ollama/local"]
    both = cli._settings(
        parse(["analisar", "--modelo", "ollama/local", "--revisor", "google/outro"])
    )
    assert both.models == ["ollama/local", "google/outro"]


@pytest.mark.parametrize(("name", "value"), [("AUDIT_RATE", "0,1"), ("MAX_TOKENS", "abc")])
def test_invalid_setting_is_named(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(f"CONTRATO_LENS_{name}", value)
    assert cli.main(["analisar", "--demo"]) == 2
    assert f"CONTRATO_LENS_{name}" in capsys.readouterr().err


def test_standalone_adjustment_and_search(run: Run) -> None:
    args = ("reajuste", "IPCA", "10000.00", "2025-03-01", "2026-02-28")
    code, out, _ = run(*args, server=Server(recorded("bcb_ipca.json")))
    assert code == 0 and "Acumulado 3,8125%" in out and "Banco Central" in out
    code, out, _ = run("pncp", "--desde", "2025-03-10", server=Server(recorded("pncp_search.json")))
    assert code == 0 and "Fonte: Portal Nacional" in out


def test_batch_writes_one_report_per_contract(run: Run, tmp_path: Path) -> None:
    code, out, _ = run("lote", "--demo", "--saida", str(tmp_path / "out"))
    assert code == 0 and "Rodada 2" in out
    assert len(list((tmp_path / "out").glob("*.json"))) == 4
