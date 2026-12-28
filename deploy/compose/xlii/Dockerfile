# The xlii node: the daemon (your phone's line in) on the locked versions
# (uv.lock), state on a volume. Build context = the repo root.
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY . /app
RUN uv sync --frozen --no-dev --extra daemon \
 && useradd --create-home --home-dir /data --uid 10042 xlii \
 && chown -R xlii:xlii /data
ENV PATH="/app/.venv/bin:${PATH}" \
    HOME=/data \
    XLII_CONFIG_DIR=/data/config \
    XLII_STATE_DIR=/data/state
COPY deploy/compose/xlii/entrypoint.sh /usr/local/bin/xlii-node-entrypoint
USER xlii
ENTRYPOINT ["sh", "/usr/local/bin/xlii-node-entrypoint"]
