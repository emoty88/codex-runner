# Codex Runner

Codex Runner is a self-hosted REST API for scheduling and running Codex tasks. One service manages projects, automation schedules, queued executions, and results. It stores state in SQLite and uses separate filesystem workspaces for projects. The simulated provider lets you try the complete workflow without an OpenAI credential.

## Install on a VPS

Install Docker with the Compose plugin, then run these commands on the server:

```sh
git clone https://github.com/emoty88/codex-runner.git
cd codex-runner
./scripts/generate-token.sh
docker compose up -d
```

The script builds the image and writes two private files. The VPS token is in
`secrets/codex_runner_token`. Compose reads its SHA-256 hash from `.env` and passes only that
hash to the service. Copy `secrets/codex_runner_token` to `~/codex/codex_runner_token` on your computer.
The same token authenticates both REST and MCP. [Installation and secure token transfer](docs/deploy-via-ssh.md)

The service binds to `127.0.0.1:3000`. For remote access, use an SSH tunnel or an
HTTPS reverse proxy. `GET /healthz` reports service health without a token.

## Try a run

With the service reachable on your local port 3000, load the copied token.

```sh
export RUNNER_TOKEN="$(cat ~/codex/codex_runner_token)"
```

```sh
curl -sS http://127.0.0.1:3000/v1/projects \
  -H "Authorization: Bearer $RUNNER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Reports","provider":"simulated"}'
```

Use the returned ID as `PROJECT_ID`.

```sh
curl -sS "http://127.0.0.1:3000/v1/projects/$PROJECT_ID/runs" \
  -H "Authorization: Bearer $RUNNER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Draft this week’s report."}'
```

A `202` response includes an execution ID. Retrieve the state and result at `GET /v1/executions/{id}`. The authenticated OpenAPI definition is at `GET /v1/openapi.json`.

| Workflow | Endpoint |
| --- | --- |
| List, create, and update projects | `GET /v1/projects`, `POST /v1/projects`, `PUT /v1/projects/{id}` |
| List, create, and update tasks | `GET /v1/tasks`, `POST /v1/tasks`, `PUT /v1/tasks/{id}` |
| Run a saved task or ad-hoc prompt | `POST /v1/tasks/{id}/runs`, `POST /v1/projects/{id}/runs` |
| Review or cancel runs | `GET /v1/executions`, `GET /v1/executions/{id}`, `POST /v1/executions/{id}/cancel` |
| Manage shared or project skills | `GET /v1/skills`, `GET/PUT/DELETE /v1/skills/{name}`, with corresponding routes under `/v1/projects/{id}/skills` |
| List available integration names | `GET /v1/integrations` |
| Export or import definitions | `GET /v1/configuration`, `POST /v1/configuration/import` |

A task accepts a Markdown `prompt`, `project_id`, `name`, and optional `timeout_seconds`, `retries`, `skills`, `enabled`, and `schedule`. Schedule examples:

| Kind | JSON |
| --- | --- |
| Manual | `{"kind":"manual"}` |
| Cron | `{"kind":"cron","cron":"0 9 * * 1-5","timezone":"America/Los_Angeles"}` |
| Interval | `{"kind":"interval","interval_seconds":3600}` |
| One time | `{"kind":"once","run_at":"2027-01-04T09:00:00-08:00"}` |

`PUT` replaces the full definition. Set `enabled: false` to stop a task’s schedule while retaining the ability to run it manually. Set `paused: true` on a project to stop dispatching its schedules and queued runs. Running work continues until completion or explicit cancellation. The scheduler coalesces missed occurrences and keeps at most one scheduled run per task waiting in the queue. Queued work survives a restart. Work already running at shutdown is marked interrupted because replaying it could repeat external actions. Independent projects can run concurrently up to `RUNNER_CONCURRENCY` (default 2). A project runs one execution at a time.

## Storage and deployment

The persistent volume contains the SQLite database, project workspaces, skills,
and Codex authentication state. To back up or restore, stop the service and
copy or restore the entire volume while preserving ownership. Protect the
backup as you would credentials. Configuration exports contain project and task
definitions. Imports create fresh IDs and pause imported projects for review.

For deployments without Compose, build and run the same Dockerfile. Coolify can
route HTTPS to container port 3000. Mount a persistent volume at `/data`,
writable by UID 10001, and run one replica per data directory.
[Standalone Docker instructions](docs/deploy-via-ssh.md#standalone-docker)

The REST API is available under `/v1`. The Streamable HTTP MCP endpoint is
`/mcp`. Both use `Authorization: Bearer <token>`.

## Enable live Codex execution

Set `RUNNER_ENABLE_CODEX=true` and select `"provider":"codex"` on a project. The Docker image includes the Codex CLI. A local install uses `codex` on the path, or the executable set by `RUNNER_CODEX_BIN`.

- For API key access, supply `OPENAI_API_KEY` securely to the service.
- For an eligible ChatGPT subscription, use the official `codex login` flow with the service account and the same `CODEX_HOME` the runner uses. In Compose, after starting the service, use `docker compose exec runner sh -c 'CODEX_HOME=/data/codex codex login --device-auth'`. Availability depends on your account and organization settings.
- The runner uses `RUNNER_CODEX_HOME` or `<data directory>/codex`. Projects run in `<data directory>/workspaces/<project ID>`. Place `AGENTS.md` in that workspace for Codex’s native instruction discovery. REST-managed project instructions and requested skills are included in the execution prompt. A project skill with the same name takes precedence over a shared skill.

For MCP, configure trusted servers in the runner’s Codex `config.toml`, set `RUNNER_ALLOWED_MCP_SERVERS` to a JSON array of approved names, and select the names in a project’s `mcp_servers`. Use the server’s native environment-based credential references and configure `RUNNER_MCP_ENV_VARS`, for example `{"reports":["MCP_REPORTS_TOKEN"]}`. The service forwards these variables only to executions selecting the named server. For Compose, pass the mapping and operator-provisioned credentials through your deployment’s environment configuration.

Codex runs with workspace-write sandboxing, approval set to never, shell environment inheritance disabled, and shell network access disabled. Use one instance per trust boundary. Workspaces organize files for a trusted operator, and selected MCP tools may have external side effects. Keep provider credentials scoped to the work the instance should perform. If your host cannot start the Codex sandbox inside Docker, use the native Linux service path on a compatible host. Validate live Codex and your MCP integrations before relying on unattended runs.

## Develop

```sh
uv sync --locked
uv run ruff check .
uv run pytest
```

The tests exercise authentication, scheduling, queue persistence, project isolation in the scheduler, subprocess cancellation, timeout, and retries without making model API calls.
