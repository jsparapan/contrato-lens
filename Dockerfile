# The interface only. docker-compose.yml runs it together with Ollama.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
# Every provider's adapter, so that the choice stays with whoever runs it.
RUN uv sync --locked --no-dev --all-extras --no-cache

RUN useradd --create-home app && mkdir /data && chown app /data
USER app
ENV CONTRATO_LENS_DB=/data/contrato_lens.db CONTRATO_LENS_CACHE=/data/cache PATH="/app/.venv/bin:$PATH"
EXPOSE 8101
CMD ["contrato-lens", "--host", "0.0.0.0"]
