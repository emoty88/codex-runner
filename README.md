# Codex Runner

Codex Runner is a self-hosted REST API for scheduling and running Codex tasks. One service manages projects, automation schedules, queued executions, and results. It stores state in SQLite and uses separate filesystem workspaces for projects. The simulated provider lets you try the complete workflow without an OpenAI credential.

## Run locally

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --locked
uv run python -m codex_runner token
```

Keep the generated bearer token in your client. Set the generated `RUNNER_TOKEN_SHA256` value in the server environment, then run:

```sh
uv run python -m codex_runner serve
```

The service listens on `127.0.0.1:3000`. For remote management, use an SSH tunnel or a trusted HTTPS reverse proxy. The unauthenticated `GET /healthz` returns only service health. All `/v1` endpoints require the bearer token.

## Try a run

Set `RUNNER_TOKEN` in your client shell to the generated bearer token.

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

## Docker and Coolify

For deployment through your local Copilot or another coding assistant, open this
repository and say “Deploy Codex Runner via SSH to `user@server` and enable Google
sign-in.” The repository includes Copilot and agent instructions that point to
the SSH runbook. The assistant should ask for your owner email and explain how
Google sign-in uses it. [Deploy via SSH](docs/deploy-via-ssh.md)

Put the generated hash in a private Compose `.env` file as `RUNNER_TOKEN_SHA256`, then run `docker compose up --build -d`. The published port is bound to loopback. For Coolify, use the Dockerfile or Compose build, set the same variables in the dashboard, and route HTTPS to container port 3000. Mount a persistent volume at `/data`, writable by UID 10001. Use one replica for each data directory.

The persistent volume contains the SQLite database, project workspaces, skills, and Codex authentication state. For a full backup or restore, stop the service and copy or restore the entire volume while preserving ownership. Protect the backup as you would credentials. Configuration exports contain project and task definitions. Imports create fresh IDs and pause the imported projects so you can review their schedules before starting them. Skills, workspaces, run history, and authentication are part of the volume backup.

## Connect a remote MCP client or authorize a REST API client

Google sign-in is optional. To enable it, configure these settings on the same runner
service used by the REST API (in the private Compose `.env` file or in your deployment
settings):

| Setting | Example or source |
| --- | --- |
| `RUNNER_PUBLIC_URL` | `https://runner.example.com` |
| `RUNNER_OWNER_EMAIL` | The exact Gmail or Google Workspace address authorized to own this installation |
| `RUNNER_GOOGLE_CLIENT_ID` | The client ID of a Google OAuth **Web application** |
| `RUNNER_GOOGLE_CLIENT_SECRET` | The Web application secret, stored privately on the server |

Configure the Google OAuth consent screen and register the exact authorized redirect URI
`https://runner.example.com/oauth/google/callback`. If Google Cloud limits the OAuth app
to test users, add the owner address there. Serve the runner behind HTTPS and forward
the public Host header. Preserve the `/.well-known`, `/oauth`, `/mcp`, `/v1`,
`/authorize`, `/register`, `/token`, and `/revoke` paths. Keep OAuth callback and sign-in
query strings out of proxy access logs. Apply your normal public endpoint request limits,
including on dynamic client registration.

Enter `https://runner.example.com/mcp` in an MCP client that supports Streamable HTTP
and OAuth Dynamic Client Registration. The client opens a browser. Sign in with the
configured Google account and check the client name and return host before authorizing it.
The runner remembers the Google account's subject ID on first approval. Google only
provides identity information. Inbox access and the Codex CLI login required for live jobs
are separate.

REST API clients can use the same browser flow. Discover the authorization server through
`GET /.well-known/oauth-protected-resource/v1`. Register the client at `POST /register`
with its exact redirect URI, `scope: "api"`, and the `authorization_code` and
`refresh_token` grant types. A native public client uses
`token_endpoint_auth_method: "none"`. Request `scope=api` and
`resource=https://runner.example.com/v1` using Authorization Code with S256 PKCE,
then send the resulting access token as an Authorization bearer token. A grant authorizes
one resource. The `mcp` scope is for MCP tools and `api` is for the management API.
Access tokens last up to one hour, and refresh tokens rotate within a 30-day grant.

Keep the original operator bearer token for scripts and authorization administration.
Use it with `GET /v1/oauth/grants` and `DELETE /v1/oauth/grants/{id}` to list and disconnect
clients. OAuth clients can also use the standard revocation endpoint at `POST /revoke`.

Compatibility to verify includes Codex, Claude, Cursor, and other remote clients against
a live Google deployment. Clients that require Client ID Metadata Documents, a custom
callback scheme, or a local stdio server may need additional support.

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
