"""HTTP API and static UI. There is no authentication: keep it on localhost or behind a proxy."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from contrato_lens import adjustment
from contrato_lens.analysis import labels
from contrato_lens.analysis.decisions import Decision, DecisionError
from contrato_lens.analysis.pipeline import analyse, run_sync
from contrato_lens.analysis.playbook import load_playbook
from contrato_lens.analysis.report import Report
from contrato_lens.analysis.schema import (
    FIELD_LABELS,
    META_KEYS,
    VALUE_LABELS,
    ContractExtraction,
)
from contrato_lens.config import DEMO_NOTICE, DISCLAIMER, Settings
from contrato_lens.contract.document import Document, DocumentError, from_bytes, from_text
from contrato_lens.errors import AppError, ErrorCategory
from contrato_lens.llm import LLMClient
from contrato_lens.llm.demo import refuse_real_contract, sample_catalogue, sample_paths
from contrato_lens.llm.factory import create_client
from contrato_lens.llm.local import installed_models
from contrato_lens.sources import pncp
from contrato_lens.sources.http import Provenance, PublicHttp
from contrato_lens.store import Store

STATIC_DIR = Path(__file__).parent / "static"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_STATUS = {
    ErrorCategory.TRANSIENT: 503,
    ErrorCategory.PERMISSION: 503,
    ErrorCategory.BUSINESS: 422,
    ErrorCategory.VALIDATION: 502,
}
# Errors caused by what the person chose or typed, not by a provider or a source.
_INPUT_CODES = {"invalid_period", "invalid_control", "unknown_model"}


class RunOptions:
    """Sent by the page as headers, because the body differs by source.

    `progress_id` lets the page ask how its own analysis is going. `model` is a local model; empty
    means the configured ones.
    """

    def __init__(
        self,
        progress_id: Annotated[str, Header(alias="X-Progress-Id", max_length=64)] = "",
        model: Annotated[str, Header(alias="X-Model", max_length=200)] = "",
    ) -> None:
        self.progress_id = progress_id
        self.model = model


Options = Annotated[RunOptions, Depends()]


class PastedContract(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    text: str


class SampleChoice(BaseModel):
    name: str


class PublicContractChoice(BaseModel):
    control: str


def create_app(
    settings: Settings,
    client: LLMClient | None = None,
    public: PublicHttp | None = None,
    local_models: Callable[[], list[str]] = installed_models,
) -> FastAPI:
    # Built eagerly so that a missing credential or bad playbook stops the server at startup.
    llm = client or create_client(settings)
    playbook = load_playbook(settings.playbook_path)
    store = Store(settings.store_path)
    http = public or PublicHttp(settings.cache_dir)
    running: dict[str, dict[str, Any]] = {}
    app = FastAPI(title="contrato-lens", docs_url=None, redoc_url=None)
    # Blocks DNS rebinding against a local server that has no login.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    _add_error_handlers(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def view(contract_id: str, document: Document, report: Report) -> dict[str, Any]:
        return {
            "id": contract_id,
            "text": document.text,
            "report": report.model_dump(mode="json"),
            "pending": report.pending_targets(),
            "adjustment": adjustment.suggest(report).model_dump(mode="json"),
        }

    def choose(model: str) -> tuple[Settings, LLMClient]:
        """A local model takes both roles, so that the contract does not leave the machine."""
        if not model:
            return settings, llm
        if llm.simulated or model not in local_models():
            raise AppError(
                ErrorCategory.VALIDATION,
                "unknown_model",
                f"O modelo local {model} não está disponível. Confira se o Ollama está aberto.",
                is_retryable=False,
            )
        # The effort was set for the configured provider.
        chosen = replace(settings, model=model, review_model=model, effort="", review_effort="")
        return chosen, create_client(chosen)

    def analyse_and_store(
        document: Document, options: RunOptions, source: Provenance | None = None
    ) -> dict[str, Any]:
        """The single path every contract takes, whatever its source."""
        progress_id = options.progress_id
        chosen, model = choose(options.model)

        def on_call(step: str, attempt: int) -> None:
            if progress_id:
                running[progress_id] = {"step": step, "attempt": attempt}

        try:
            steps = analyse(document, playbook, chosen, simulated=model.simulated)
            report = run_sync(steps, model, on_call)
        finally:
            running.pop(progress_id, None)
        report.source = source
        return view(store.add(document, report), document, report)

    @app.get("/api/progress/{progress_id}")
    def progress(progress_id: str) -> dict[str, Any]:
        """The current step, or none while the contract is being read or downloaded."""
        return running.get(progress_id, {"step": None, "attempt": 0})

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        return {
            "simulated": llm.simulated,
            "notice": DEMO_NOTICE if llm.simulated else None,
            "disclaimer": DISCLAIMER,
            "models": settings.models,
            "playbook": f"{playbook.name} v{playbook.version}",
            "samples": sample_catalogue(),
        }

    @app.get("/api/local-models")
    def list_local_models() -> list[str]:
        return [] if llm.simulated else local_models()

    @app.get("/api/schema")
    def schema() -> dict[str, Any]:
        """Types and labels, so that the correction form and the UI never drift from the code."""
        full = ContractExtraction.model_json_schema()
        fields = {}
        for name, label in FIELD_LABELS.items():
            definition = full["$defs"][full["properties"][name]["$ref"].rsplit("/", 1)[1]]
            properties = {k: v for k, v in definition["properties"].items() if k not in META_KEYS}
            fields[name] = {"label": label, "properties": properties}
        return {
            "fields": fields,
            "defs": full["$defs"],
            "value_labels": VALUE_LABELS,
            "steps": labels.STEPS,
            "severities": labels.SEVERITIES,
            "outcomes": labels.OUTCOMES,
            "other_failure": labels.OTHER_FAILURE,
        }

    @app.post("/api/contracts/text", status_code=201)
    def from_pasted_text(body: PastedContract, options: Options) -> dict[str, Any]:
        return analyse_and_store(from_text(body.name, body.text), options)

    @app.post("/api/contracts/file", status_code=201)
    def from_upload(file: UploadFile, options: Options) -> dict[str, Any]:
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "O arquivo passa de 10 MB.")
        return analyse_and_store(from_bytes(file.filename or "contrato", data), options)

    @app.post("/api/contracts/sample", status_code=201)
    def from_sample(body: SampleChoice, options: Options) -> dict[str, Any]:
        path = next((p for p in sample_paths() if p.name == body.name), None)
        if path is None:
            raise HTTPException(404, "Exemplo inexistente.")
        return analyse_and_store(from_bytes(path.name, path.read_bytes()), options)

    @app.post("/api/contracts/pncp", status_code=201)
    def from_pncp(body: PublicContractChoice, options: Options) -> dict[str, Any]:
        if llm.simulated:
            raise refuse_real_contract()
        found = pncp.import_contract(http, body.control)
        return analyse_and_store(found.value, options, found.provenance)

    @app.get("/api/contracts")
    def list_contracts() -> list[dict[str, Any]]:
        return store.list()

    @app.get("/api/contracts/{contract_id}")
    def get_contract(contract_id: str) -> dict[str, Any]:
        loaded = store.get(contract_id)
        if loaded is None:
            raise HTTPException(404, "Contrato inexistente.")
        return view(contract_id, *loaded)

    @app.delete("/api/contracts/{contract_id}", status_code=204)
    def delete_contract(contract_id: str) -> None:
        if not store.delete(contract_id):
            raise HTTPException(404, "Contrato inexistente.")

    @app.post("/api/contracts/{contract_id}/decisions")
    def decide(contract_id: str, decision: Decision) -> dict[str, Any]:
        if store.decide(contract_id, decision, playbook) is None:
            raise HTTPException(404, "Contrato inexistente.")
        return get_contract(contract_id)

    @app.get("/api/calibration")
    def calibration() -> list[dict[str, Any]]:
        return store.calibration()

    @app.post("/api/adjustment")
    def calculate_adjustment(body: adjustment.AdjustmentRequest) -> adjustment.AdjustmentResult:
        return adjustment.calculate(http, body)

    @app.get("/api/pncp")
    def search_pncp(first: date, last: date, page: int = 1) -> dict[str, Any]:
        found = pncp.search(http, first, last, page)
        return {
            **found.value.model_dump(mode="json"),
            "provenance": found.provenance.model_dump(mode="json"),
        }

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def _add_error_handlers(app: FastAPI) -> None:
    """Every failure leaves the API in one shape: category, code, retryable and message."""

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        status = 422 if exc.code in _INPUT_CODES else _STATUS[exc.category]
        return JSONResponse(exc.to_dict(), status_code=status)

    @app.exception_handler(DocumentError)
    async def document_error(_: Request, exc: DocumentError) -> JSONResponse:
        error = AppError(ErrorCategory.VALIDATION, "document", str(exc), is_retryable=False)
        return JSONResponse(error.to_dict(), status_code=422)

    @app.exception_handler(DecisionError)
    async def decision_error(_: Request, exc: DecisionError) -> JSONResponse:
        error = AppError(ErrorCategory.VALIDATION, "decision", exc.message, is_retryable=False)
        issues = [issue.model_dump() for issue in exc.issues]
        return JSONResponse({**error.to_dict(), "issues": issues}, status_code=exc.status)
