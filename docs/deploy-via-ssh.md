# Install Codex Runner on a VPS

## Docker Compose

On the VPS, install Docker and the Compose plugin, then run:

```sh
git clone https://github.com/emoty88/codex-runner.git
cd codex-runner
./scripts/generate-token.sh
docker compose up -d
curl -fsS http://127.0.0.1:3000/healthz
```

The token script uses Docker's Python runtime. It saves the token to
`secrets/codex_runner_token` with owner-only permissions and its SHA-256 hash to `.env`.
The running service receives the hash. If you already have a deployment, keep
its existing `.env`, bearer token, and persistent volume, and start the updated
service with `docker compose up --build -d`.

If you already have a token file named `secrets/token`, rename it to
`secrets/codex_runner_token` on the VPS. Rename `~/codex/token` to
`~/codex/codex_runner_token` on your computer. Keep the same file contents and
`.env` so the token continues to work.

## Copy the token to your computer

Copy the contents of `secrets/codex_runner_token` on the VPS into `~/codex/codex_runner_token` on your
computer. This example transfers the file over SSH and refuses to overwrite an
existing local copy. Adjust the host and checkout path.

```sh
(
  umask 077
  mkdir -p "$HOME/codex"
  set -C
  token=$(ssh user@server 'cat ~/codex-runner/secrets/codex_runner_token') &&
    test -n "$token" &&
    printf '%s\n' "$token" > "$HOME/codex/codex_runner_token"
)
```

Keep the token inside private files and out of Git and logs.

## Connect securely

For private access, run an SSH tunnel from your computer:

```sh
ssh -N -L 127.0.0.1:3000:127.0.0.1:3000 user@server
```

The REST API is at `http://127.0.0.1:3000/v1` and MCP is at
`http://127.0.0.1:3000/mcp`. Both use `Authorization: Bearer <token>`.

For public access, configure an HTTPS reverse proxy. For Caddy running on the
VPS, point your DNS record at the VPS, allow ports 80 and 443, and add a site
block like this to the Caddyfile:

```caddyfile
runner.example.com {
    reverse_proxy 127.0.0.1:3000
}
```

Keep port 3000 bound to loopback. Verify `https://runner.example.com/healthz`
before sending a token over HTTPS. If you change `RUNNER_PORT`, use that host
port in your tunnel or proxy.

## Standalone Docker

Build the image and generate the same files with a one-off container from the
repository directory:

```sh
docker build -t codex-runner .
docker run --rm --network none --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD,dst=/setup" \
  codex-runner python -m codex_runner token --prepare /setup
```

Start the runner with a persistent volume and a loopback-only port:

```sh
docker run -d --name codex-runner --init --restart unless-stopped \
  --env-file .env --mount type=volume,src=codex-runner-data,dst=/data \
  --publish 127.0.0.1:3000:3000 --cap-drop ALL \
  --security-opt no-new-privileges:true codex-runner
```

Copy the token and connect using the same instructions above.

## Enable live Codex execution

Set `RUNNER_ENABLE_CODEX=true` and select `"provider":"codex"` on a project. The Docker image includes the Codex CLI. A local install uses `codex` on the path, or the executable set by `RUNNER_CODEX_BIN`.

- For API key access, supply `OPENAI_API_KEY` securely to the service.
- For an eligible ChatGPT subscription, use the official `codex login` flow with the service account and the same `CODEX_HOME` the runner uses. In Compose, after starting the service, use `docker compose exec runner sh -c 'CODEX_HOME=/data/codex codex login --device-auth'`. Availability depends on your account and organization settings.
- The runner uses `RUNNER_CODEX_HOME` or `<data directory>/codex`. Projects run in `<data directory>/workspaces/<project ID>`. Place `AGENTS.md` in that workspace for Codex’s native instruction discovery. REST-managed project instructions and requested skills are included in the execution prompt. A project skill with the same name takes precedence over a shared skill.

For MCP, configure trusted servers in the runner’s Codex `config.toml`, set `RUNNER_ALLOWED_MCP_SERVERS` to a JSON array of approved names, and select the names in a project’s `mcp_servers`. Use the server’s native environment-based credential references and configure `RUNNER_MCP_ENV_VARS`, for example `{"reports":["MCP_REPORTS_TOKEN"]}`. The service forwards these variables only to executions selecting the named server. For Compose, pass the mapping and operator-provisioned credentials through your deployment’s environment configuration.

Codex runs with workspace-write sandboxing, approval set to never, shell environment inheritance disabled, and shell network access disabled. Use one instance per trust boundary. Workspaces organize files for a trusted operator, and selected MCP tools may have external side effects. Keep provider credentials scoped to the work the instance should perform. If your host cannot start the Codex sandbox inside Docker, use the native Linux service path on a compatible host. Validate live Codex and your MCP integrations before relying on unattended runs.
