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

Try the `simulated` provider without credentials. For live runs, add `RUNNER_ENABLE_CODEX=true` to the server’s `.env`, then choose one authentication method.

**OpenAI API key.** Add `OPENAI_API_KEY=your-api-key` to the same private `.env` file and run `docker compose up -d` to apply it.

**ChatGPT subscription.** Run `docker compose up -d`, then start device sign-in on the server:

```sh
docker compose exec runner sh -c 'CODEX_HOME="$RUNNER_CODEX_HOME" codex login --device-auth'
```

Open the URL shown in your browser and enter the displayed code. This requires an eligible subscription and device sign-in enabled for your account. Sign-in persists in the runner’s data volume.

Set the project’s `provider` to `codex` and try a manual run before scheduling it. [Detailed setup](docs/deploy-via-ssh.md#enable-live-codex-execution)

## Develop

```sh
uv sync --locked
uv run ruff check .
uv run pytest
```
