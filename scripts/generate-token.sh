#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

# Compose requires this variable to resolve the service configuration. The
# bootstrap command overrides the service command and never starts the API.
export RUNNER_TOKEN_SHA256=bootstrap
docker compose build runner
docker compose run --rm --no-deps -T \
    --user "$(id -u):$(id -g)" \
    --volume "$PWD:/setup" \
    runner python -m codex_runner token --prepare /setup
