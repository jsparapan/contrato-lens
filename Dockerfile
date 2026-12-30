# docker build -t contrato-lens .
# docker run --rm -e CONTRATO_LENS_DEMO=1 -p 127.0.0.1:8101:8101 -v contrato-lens:/data contrato-lens
# There is no authentication: publish the port on 127.0.0.1 only.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
# For the optional native adapter: --build-arg EXTRAS='--extra anthropic'
ARG EXTRAS=
RUN uv sync --locked --no-dev $EXTRAS

RUN useradd --create-home app && mkdir /data && chown app /data
USER app
ENV CONTRATO_LENS_DB=/data/contrato_lens.db CONTRATO_LENS_CACHE=/data/cache PATH="/app/.venv/bin:$PATH"
EXPOSE 8101
CMD ["contrato-lens", "web", "--host", "0.0.0.0"]
