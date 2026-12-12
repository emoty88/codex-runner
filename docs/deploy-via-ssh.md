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

## Coolify

1. Add a Docker Compose application from this GitHub repository. Select
   `main` and `compose.yaml`.
2. Set `RUNNER_TOKEN_SHA256` in the application's environment. Generate a
   management token with `python3 codex_runner/operator_token.py --save` on
   your computer and enter the printed hash. Keep the original token private.
   For subscription execution, set `RUNNER_ENABLE_CODEX=true` and leave
   `OPENAI_API_KEY` empty. Preserve the Compose volume mounted at `/data`.
3. In Coolify, configure a domain for the `runner` service and route HTTPS
   through Traefik to container port `3000`. Keep the Compose host mapping on
   loopback. If that port is in use on the host, set `RUNNER_PORT` to another
   free host port. Keep callback port `1455` out of all published ports and routes.
4. Deploy the application. The Docker container name may change on each
   deployment. Read it in Coolify's deployment view or find it on the server:

   ```sh
   ssh user@server 'docker ps --filter label=com.docker.compose.service=runner --format "{{.Names}}"'
   ```

   If several containers match, identify the one for the intended app in
   Coolify. Use SSH for container commands that Coolify MCP cannot execute.
5. Complete [browser sign-in](#browser-sign-in-recommended) with that container
   name. Verify [health, REST, MCP, and subscription status](#verify-the-deployment).

The browser and SSH workflow was verified on a production Coolify deployment.

## Enable live Codex execution

Set `RUNNER_ENABLE_CODEX=true` and retain a persistent volume mounted at `/data`.
For Compose, apply configuration changes with `docker compose up -d`. For
Coolify, redeploy with the same volume. For standalone Docker, recreate the
container with the same volume and `--env-file .env`.

### Browser sign-in (recommended)

Use a ChatGPT account with Codex access and leave `OPENAI_API_KEY` empty. Run
the helper from the computer where you will open the browser. It needs Python 3
and SSH access to the server with permission to use Docker. For a Compose
installation, obtain the container ID with `docker compose ps -q runner` on
the server. For standalone Docker, use the container's name or ID.

```sh
python3 scripts/codex-browser-login.py user@server CONTAINER
```

The helper sets `CODEX_HOME` to the container's `RUNNER_CODEX_HOME`, defaulting
to `/data/codex`, then runs the standard `codex login`. Open the official
OpenAI authorization URL printed by Codex in your local browser, select the
ChatGPT subscription account, and approve. Keep the helper running until it
confirms sign-in. Press Ctrl+C to cancel. The helper checks for existing
credentials before starting login.

The callback listens on container loopback port `1455`. Forwarding to the
Docker host's loopback reaches a different network namespace. The helper binds
your computer's `127.0.0.1:1455` and forwards each connection over SSH to
`docker exec -i`, where Python connects to the container's `127.0.0.1:1455`.
It removes the local listener and stops forwarding when login finishes or is
canceled. If port `1455` is busy, close the previous login session and retry.

Use the runner's persistent volume for credentials. Keep authentication files
and tokens out of logs and Git. Start a fresh sign-in in the container and
retain the desktop authentication cache on the desktop.
[Official Codex authentication documentation](https://learn.chatgpt.com/docs/auth)

### Device-code sign-in

`codex login --device-auth` is an optional alternative. If ChatGPT reports
that device-code sign-in must be enabled in **Settings → Security**, use the
standard browser flow. Browser sign-in works with device-code sign-in disabled.
Run either command with the same `CODEX_HOME` used by the runner.

### OpenAI API key

Use an OpenAI Platform API key with API billing enabled. Set `OPENAI_API_KEY`
in the server's private `.env` or in the deployment's secret settings and
apply the change. The runner supplies the key to live Codex executions.

### Verify the deployment

Check the container's live execution setting and confirm subscription sign-in:

```sh
docker exec CONTAINER sh -c 'test "$RUNNER_ENABLE_CODEX" = true &&
  test -z "$OPENAI_API_KEY" &&
  CODEX_HOME="${RUNNER_CODEX_HOME:-/data/codex}" codex login status'
```

Expect a healthy `GET /healthz`, a successful bearer-authenticated
`GET /v1/projects`, and a successful authenticated MCP `tools/list` request
at `/mcp` after MCP initialization. Use the SSH tunnel or HTTPS URL from your
installation. These checks do not run a model or create schedules. When the
operator requests a live test, select the `codex` provider on a project and
verify one manual execution.

Projects run under `/data/workspaces/<project ID>`. Put `AGENTS.md` there for
Codex's native instruction discovery. The runner includes project instructions
and selected skills in the prompt. Configure trusted external MCP servers in
the runner's Codex `config.toml`, allow them in `RUNNER_ALLOWED_MCP_SERVERS`,
and select them in the project's `mcp_servers`. Use `RUNNER_MCP_ENV_VARS` for
explicit credential forwarding. Live jobs require a host that supports the
Codex sandbox.
