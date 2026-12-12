# Codex Runner

Run and schedule Codex tasks on your own server. Manage projects, schedules, and results through REST or MCP.

## Install

On your server, with Docker and the Compose plugin installed, run:

```sh
git clone https://github.com/emoty88/codex-runner.git
cd codex-runner
./scripts/generate-token.sh
docker compose up -d
curl -fsS http://127.0.0.1:3000/healthz
```

Copy `secrets/codex_runner_token` from the server to `~/codex/codex_runner_token` on your computer. The service reads the token's SHA-256 hash from `.env`. [Installation guide and standalone Docker commands](docs/deploy-via-ssh.md)

## Connect

The service listens on `127.0.0.1:3000`. Use an **SSH tunnel** for private access or an **HTTPS reverse proxy** for a public hostname. [Connection examples](docs/deploy-via-ssh.md#connect-securely)

REST uses `/v1` and MCP uses `/mcp`. Both accept the same `Authorization: Bearer <token>` header. The REST API schema is at `/v1/openapi.json`.

## Run tasks

Try the `simulated` provider without credentials. For live tasks, set
`RUNNER_ENABLE_CODEX=true`, leave `OPENAI_API_KEY` empty, and mount persistent
storage at `/data`. Use **browser-based ChatGPT subscription sign-in**, including
on remote, headless, Docker, and Coolify deployments.

From your computer, run:

```sh
python3 scripts/codex-browser-login.py user@server CONTAINER
```

Open the official OpenAI URL printed by Codex, select your ChatGPT account, and
approve access. The helper runs `codex login` in the container, forwards the
localhost callback over SSH, and checks `codex login status` when it finishes.
[Browser login, API keys, and device-code sign-in](docs/deploy-via-ssh.md#enable-live-codex-execution)

[Deploy with Coolify](docs/deploy-via-ssh.md#coolify)

## AI Agent Installation Instructions

Follow the [installation guide](docs/deploy-via-ssh.md) and [AGENTS.md](AGENTS.md).
Deploy and verify the service where authorized. Prefer browser sign-in, start
the callback helper on the computer running the user's browser, and open the
official authorization URL for the user. Let the user select the account and
approve access, then monitor sign-in and verify the result. Preserve the
persistent volume and existing credentials on upgrades. Wait for the user's
instruction before running live tasks or creating schedules.

## Develop

```sh
uv sync --locked
uv run ruff check .
uv run pytest
```
