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

Add `RUNNER_ENABLE_CODEX=true` to the server's existing private `.env` file.
Choose one of these sign-in methods.

### OpenAI API key

Add `OPENAI_API_KEY=your-api-key` to that file. Use an API key from an OpenAI
Platform project with API billing enabled. Apply the change with
`docker compose up -d`. For standalone Docker, recreate the container with the
same volume and `--env-file .env` to apply the new settings.

### ChatGPT subscription

Use a ChatGPT account with Codex access. Leave `OPENAI_API_KEY` unset when using
subscription sign-in. Run `docker compose up -d` and then:

```sh
docker compose exec runner sh -c 'CODEX_HOME="$RUNNER_CODEX_HOME" codex login --device-auth'
```

Open the URL and enter the code in your browser. If device sign-in is disabled,
enable it under **ChatGPT Settings → Security** if your account or workspace
allows it. To check sign-in:

```sh
docker compose exec runner sh -c 'CODEX_HOME="$RUNNER_CODEX_HOME" codex login status'
```

For standalone Docker, use `docker exec -it codex-runner` instead of
`docker compose exec runner` in those commands. Sign-in state persists in the
`/data` volume.

After either method, set the project's `provider` to `codex` and verify a manual
execution before using a schedule. Projects run in
`<data directory>/workspaces/<project ID>`. Put `AGENTS.md` there for Codex's
native instruction discovery. The runner also includes REST-managed project
instructions and selected skills in the prompt.

For MCP, configure trusted servers in the runner’s Codex `config.toml`, set `RUNNER_ALLOWED_MCP_SERVERS` to a JSON array of approved names, and select the names in a project’s `mcp_servers`. Use the server’s native environment-based credential references and configure `RUNNER_MCP_ENV_VARS`, for example `{"reports":["MCP_REPORTS_TOKEN"]}`. The service forwards these variables only to executions selecting the named server. For Compose, pass the mapping and operator-provisioned credentials through your deployment’s environment configuration.

Codex runs with workspace-write sandboxing, approval set to never, shell environment inheritance disabled, and shell network access disabled. Use one instance per trust boundary. Workspaces organize files for a trusted operator, and selected MCP tools may have external side effects. Keep provider credentials scoped to the work the instance should perform. If your host cannot start the Codex sandbox inside Docker, use the native Linux service path on a compatible host. Validate live Codex and your MCP integrations before relying on unattended runs.
