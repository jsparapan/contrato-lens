# contrato-lens

Contract triage: the model extracts, code verifies, people decide. Code in English; commands, prompts, UI and docs in pt-BR.

## Commands

- `uv run pytest` (no network). `uv run pytest -m network` calls the real public sources.
- `uv run ruff check` and `uv run ruff format`
- `uv run python -m evals.run` (offline). `--live` costs money: only when the user asks.
- `uv run contrato-lens --demo` opens the interface (port 8101)

## Invariants

Providers
- No model provider is a default or a requirement. Vendor formats and SDKs stay inside their adapter in `llm/` (tested).
- Provider schema enforcement is never trusted: every answer goes through Pydantic and `validation.py`.
- Demo mode is always labelled, never a silent fallback, and never shares a database with real runs.

Analysis
- People analyse contracts only in the web interface. Do not add analysis commands.
- A finding needs a quote located in the source, or an explicit absence note (`report.py`). Never relax `Document.locate` to fuzzy matching.
- Absence is never retryable. Retries carry only the specific errors, and the retry policy lives only in `steps.py`.
- `build_claims` must not leak explanations, `unclear_reason` or confidence to the second reviewer, who never changes a value.
- At most 16 nullable properties per output schema, all properties required (tested).

Data
- Every contract takes the same path, whatever its source. Do not add a second reader or report for one source.
- Contract data in the repo is synthetic, with obviously fake names and CNPJs. Never commit a real contract; `tests/recorded/` is redacted.
- Public data goes through `sources/http.py`, with URLs built from validated values, and only when a person asks for it.
- A source failure is an error, never an empty result, a stale value or an estimate.
- Adjustment values are computed in `adjustment.py` with `Decimal`, never by the model.

## Map

`analysis/pipeline.py:analyse` is a generator that yields `StepRun`s; `run_sync` drives it. See `docs/arquitetura.md`.
Editing a sample contract requires updating its script in `data/demo/`.
