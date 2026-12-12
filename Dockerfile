FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM node:22-bookworm-slim AS codex
ARG CODEX_VERSION=0.177.3
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi \
    && npm install --prefix /opt/codex --no-audit --no-fund "@openai/codex@${CODEX_VERSION}"

FROM python:3.12-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:/opt/codex/node_modules/.bin:$PATH" \
    RUNNER_DATA_DIR=/data RUNNER_CODEX_HOME=/data/codex

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 runner \
    && useradd --uid 10001 --gid 10001 --create-home runner \
    && install -d -m 0700 -o runner -g runner /data /data/codex

WORKDIR /app
COPY --from=codex /usr/local/bin/node /usr/local/bin/node
COPY --from=codex /opt/codex /opt/codex
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then \
      cat /etc/ssl/certs/ca-certificates.crt /run/secrets/proxy_ca > /tmp/runner-build-ca.pem; \
      export SSL_CERT_FILE=/tmp/runner-build-ca.pem UV_NATIVE_TLS=1; \
    fi \
    && uv sync --locked --no-dev --no-install-project \
    && rm -f /tmp/runner-build-ca.pem
COPY codex_runner ./codex_runner
RUN chmod -R a+rX /app/codex_runner

USER runner
EXPOSE 3000
CMD ["python", "-m", "codex_runner", "serve", "--host", "0.0.0.0"]
