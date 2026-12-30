from __future__ import annotations

from dataclasses import replace
from typing import Any

import httpx2
import pytest
from conftest import CONTRACT, ScriptedClient, extraction
from fastapi.testclient import TestClient
from support import CONTROL, Server, make_pdf, pncp_server, recorded

from contrato_lens.config import Settings
from contrato_lens.llm import LLMRequest, LLMResult
from contrato_lens.llm.demo import sample_paths
from contrato_lens.web.app import create_app
from evals.dataset import load_cases
from evals.metrics import FieldScore, confidence_band, render


class LiveScriptedClient(ScriptedClient):
    simulated = False


def http(
    settings: Settings, client: Any = None, public: Any = None, local: tuple[str, ...] = ()
) -> TestClient:
    app = create_app(settings, client, public, lambda: list(local))
    return TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture
def demo(settings: Settings) -> TestClient:
    return http(settings)


def analyse_sample(demo: TestClient, name: str) -> dict[str, Any]:
    response = demo.post("/api/contracts/sample", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def test_demo_is_labelled_and_page_is_served(demo: TestClient) -> None:
    config = demo.get("/api/config").json()
    assert config["simulated"] and "simuladas" in config["notice"]
    assert "não substitui" in config["disclaimer"]
    page = demo.get("/")
    assert (
        page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    )


@pytest.mark.parametrize("name", [p.name for p in sample_paths()])
def test_every_sample_runs_end_to_end(demo: TestClient, name: str) -> None:
    body = analyse_sample(demo, name)
    assert body["report"]["simulated"] and not body["report"]["gaps"]
    for finding in body["report"]["findings"]:
        for quote in finding["evidence"]:
            assert body["text"][quote["start"] : quote["end"]] == quote["text"]


def test_page_can_follow_its_own_analysis(settings: Settings) -> None:
    seen: list[dict[str, Any]] = []

    class Watched(ScriptedClient):
        def complete(self, request: LLMRequest) -> LLMResult:
            seen.append(web.get("/api/progress/pagina-1").json())
            return super().complete(request)

    broken = extraction(penalty={"evidence": ["multa inventada de 30%"], "percent": 30})
    web = http(settings, Watched(extraction=[broken, extraction()]))
    body = {"name": "x", "text": CONTRACT}
    response = web.post("/api/contracts/text", json=body, headers={"X-Progress-Id": "pagina-1"})
    assert response.status_code == 201
    assert [(s["step"], s["attempt"]) for s in seen] == [
        ("extraction", 1),
        ("extraction", 2),
        ("analysis", 1),
        ("review", 1),
    ]
    assert web.get("/api/progress/pagina-1").json()["step"] is None, "nothing is kept afterwards"


def test_injection_sample_queues_every_field(demo: TestClient) -> None:
    body = analyse_sample(demo, "fornecimento-com-injecao.md")
    assert sum(t.startswith("field:") for t in body["pending"]) == 8
    assert "finding:TEXTO-SUSPEITO" in body["pending"]


def test_demo_refuses_unknown_contract(demo: TestClient) -> None:
    response = demo.post("/api/contracts/text", json={"name": "x", "text": "outro contrato"})
    assert response.status_code == 422
    assert response.json()["code"] == "demo_unknown_contract"


def test_review_queue_approve_correct_and_dismiss(demo: TestClient) -> None:
    body = analyse_sample(demo, "parceria-ambigua.md")
    url = f"/api/contracts/{body['id']}/decisions"
    assert "field:termination" in body["pending"]

    correction = {
        "target": "field:termination",
        "action": "correct",
        "reviewer": "Revisora Teste",
        "correction": {
            "status": "found",
            "value": {"convenience": "both", "notice_days": 120},
            "evidence": ["exige aviso de 200 dias em qualquer caso"],
        },
    }
    rejected = demo.post(url, json=correction)
    assert rejected.status_code == 422
    assert rejected.json()["issues"][0]["code"] == "quote_not_found"

    correction["correction"]["evidence"] = [
        "O acordo pode ser encerrado por qualquer parte, com aviso de 30 (trinta) dias."
    ]
    unproven = demo.post(url, json=correction)
    assert unproven.status_code == 422
    assert unproven.json()["issues"][0]["code"] == "value_not_in_evidence"

    correction["correction"]["evidence"] = [
        "O encerramento por iniciativa da revendedora exige aviso de 120 (cento e vinte) dias."
    ]
    accepted = demo.post(url, json=correction).json()
    assert "field:termination" not in accepted["pending"]
    # The playbook is re-evaluated on the corrected value.
    ids = {f["id"] for f in accepted["report"]["findings"]}
    assert "AVISO-PREVIO" in ids
    assert "AVISO-PREVIO" not in {f["id"] for f in body["report"]["findings"]}

    assert demo.post(url, json=correction).status_code == 409
    approve = {"target": "field:price", "action": "approve", "reviewer": "Revisora Teste"}
    assert demo.post(url, json=approve).status_code == 200
    dismiss = {"target": "finding:DADOS-FINALIDADE", "action": "dismiss", "reviewer": "R"}
    assert demo.post(url, json=dismiss).status_code == 422, "a reason is mandatory"
    assert demo.post(url, json=dismiss | {"note": "Aceito pelo jurídico."}).status_code == 200

    stats = {row["field"]: row for row in demo.get("/api/calibration").json()}
    assert stats["price"]["approved_unchanged"] == 1
    assert stats["termination"]["approved_unchanged"] == 0


def test_upload_list_and_delete(settings: Settings) -> None:
    client = http(settings, ScriptedClient())
    created = client.post("/api/contracts/file", files={"file": ("c.txt", CONTRACT.encode())})
    assert created.status_code == 201
    [item] = client.get("/api/contracts").json()
    assert item["id"] == created.json()["id"]
    assert client.delete(f"/api/contracts/{item['id']}").status_code == 204
    assert client.get(f"/api/contracts/{item['id']}").status_code == 404
    bad = client.post("/api/contracts/file", files={"file": ("c.exe", b"x")})
    assert bad.status_code == 422 and bad.json()["error_category"] == "validation"


def test_unknown_host_is_blocked(settings: Settings) -> None:
    client = TestClient(create_app(settings), base_url="http://malicioso.test")
    assert client.get("/api/contracts").status_code == 400


def test_correcting_to_absent_removes_the_finding(settings: Settings) -> None:
    low = extraction(jurisdiction="absent")
    low["penalty"]["confidence"] = 0.2
    client = http(settings, ScriptedClient(extraction=[low]))
    body = client.post("/api/contracts/text", json={"name": "c.txt", "text": CONTRACT}).json()
    assert "MULTA-TETO" in {f["id"] for f in body["report"]["findings"]}
    value = {"percent": None, "base": "not_stated", "base_detail": None}
    decision = {
        "target": "field:penalty",
        "action": "correct",
        "reviewer": "R",
        "correction": {"status": "absent", "value": value, "evidence": []},
    }
    after = client.post(f"/api/contracts/{body['id']}/decisions", json=decision).json()
    assert "MULTA-TETO" not in {f["id"] for f in after["report"]["findings"]}


def test_demo_and_real_reports_never_share_a_database(settings: Settings) -> None:
    analyse_sample(http(settings), "servicos-software.md")
    real = http(replace(settings, demo=False), LiveScriptedClient())
    assert real.get("/api/contracts").json() == []


def test_every_model_that_receives_the_contract_is_named(settings: Settings) -> None:
    real = http(replace(settings, demo=False), LiveScriptedClient())
    assert real.get("/api/config").json()["models"] == ["openai/modelo-a", "ollama/modelo-b"]
    assert http(settings).get("/api/config").json()["models"] == []


def test_local_model_chosen_on_the_page_takes_both_roles(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote, local = LiveScriptedClient(), LiveScriptedClient()
    monkeypatch.setattr("contrato_lens.web.app.create_client", lambda _: local)
    web = http(replace(settings, demo=False, effort="high"), remote, local=("ollama/qwen:8b",))
    assert web.get("/api/local-models").json() == ["ollama/qwen:8b"]
    body = {"name": "x", "text": CONTRACT}
    headers = {"X-Model": "ollama/qwen:8b"}
    assert web.post("/api/contracts/text", json=body, headers=headers).status_code == 201
    assert not remote.requests, "nothing may reach the configured provider"
    assert {(r.model, r.effort) for r in local.requests} == {("ollama/qwen:8b", "")}

    headers = {"X-Model": "openai/outro"}
    refused = web.post("/api/contracts/text", json=body, headers=headers)
    assert refused.status_code == 422 and refused.json()["code"] == "unknown_model"
    assert not remote.requests

    assert web.post("/api/contracts/text", json=body).status_code == 201
    assert {r.model for r in remote.requests} == {"openai/modelo-a", "ollama/modelo-b"}


def test_sample_catalogue_explains_every_sample(demo: TestClient) -> None:
    samples = demo.get("/api/config").json()["samples"]
    assert [s["name"] for s in samples] == [p.name for p in sample_paths()]
    assert all(s["title"] and s["summary"] for s in samples)
    assert demo.post("/api/contracts/sample", json={"name": "../x"}).status_code == 404


def test_public_contract_takes_the_same_path_as_any_other(settings: Settings) -> None:
    client = http(
        settings, LiveScriptedClient(), pncp_server(make_pdf(*CONTRACT.split("\n\n"))).http
    )
    response = client.post("/api/contracts/pncp", json={"control": CONTROL})
    assert response.status_code == 201, response.text
    report = response.json()["report"]
    assert report["document_name"].startswith("PNCP 99999999000199")
    assert report["source"]["url"].startswith("https://pncp.gov.br/")
    assert len(client.get("/api/contracts").json()) == 1


def test_demo_refuses_a_public_contract_before_downloading_it(settings: Settings) -> None:
    server = Server({})
    client = http(settings, public=server.http)
    response = client.post("/api/contracts/pncp", json={"control": CONTROL})
    assert response.json()["code"] == "demo_unknown_contract" and not server.requests


def test_adjustment_is_prefilled_and_calculated(settings: Settings) -> None:
    client = http(settings, public=Server(recorded("bcb_ipca.json")).http)
    suggested = analyse_sample(client, "servicos-software.md")["adjustment"]
    assert suggested["missing"] == [] and suggested["amount"] == "10000.0"
    result = client.post("/api/adjustment", json=suggested).json()
    assert result["cycles"][0]["amount_after"] == "10381.25"
    assert result["provenance"]["source"].startswith("Banco Central")


def test_source_failures_keep_their_shape(settings: Settings) -> None:
    client = http(settings, public=Server(httpx2.Response(503)).http)
    suggested = analyse_sample(client, "servicos-software.md")["adjustment"]
    down = client.post("/api/adjustment", json=suggested)
    assert down.status_code == 503 and down.json()["is_retryable"] is True
    params = {"first": "2025-01-01", "last": "2025-12-31"}
    assert client.get("/api/pncp", params=params).status_code == 422


def test_eval_dataset_and_segmented_metrics() -> None:
    cases = load_cases()
    assert len(cases) >= 20
    assert {c.segment for c in cases} == {"claro", "ausente", "ambiguo", "adversarial"}
    scores = [
        FieldScore("a", "claro", "term", True, False, False, 0.95, True),
        FieldScore("b", "ausente", "term", False, True, False, 0.95, True),
        FieldScore("c", "ausente", "price", True, False, False, 0.5, False),
    ]
    assert [confidence_band(s) for s in scores] == ["0.90-1.00", "0.90-1.00", "0.00-0.74"]
    text = render(scores)
    row = next(line for line in text.splitlines() if line.strip().startswith("ausente "))
    assert row.split() == ["ausente", "2", "50%", "1", "0", "1", "1/1"]
