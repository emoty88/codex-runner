# Deploy Codex Runner via SSH

Codex Runner uses the same operator bearer token for the REST API and MCP. You
can use an SSH tunnel for private access or an HTTPS reverse proxy for a public
address. Google sign-in is an optional deployment mode. [Google OAuth](google-oauth.md)

## 1. Generate the token on your computer

From the repository on your computer, run:

```sh
python3 codex_runner/operator_token.py --save
```

The standalone script uses Python's standard library. It saves the token at
`~/codex/codex_runner_token` with mode `0600` and prints only the
`RUNNER_TOKEN_SHA256=...` assignment. Put that assignment in the server's
`.env`. Keep the token file on your computer and out of Git, chat, and logs.
For a second server, pass a separate filename with `--save PATH`.

If the checkout is already on the server and you prefer to generate the token
there, pipe stdout over SSH directly into the local helper:

```sh
ssh user@server 'python3 /opt/codex-runner/codex_runner/operator_token.py --raw' \
  | python3 codex_runner/operator_token.py --save --from-stdin
```

Adjust the SSH target and remote checkout path. Avoid running the remote
`--raw` command on its own. The pipeline saves the token locally without
displaying it. The local-only method above keeps the token off the remote
host during generation.

## 2. Install on the server

SSH into the intended host using your configured SSH identity. Verify
`docker version` and `docker compose version`. For a fresh installation:

```sh
git clone https://github.com/emoty88/codex-runner.git
cd codex-runner
umask 077
touch .env
```

Add the `RUNNER_TOKEN_SHA256=...` assignment to `.env`, and then run:

```sh
docker compose config --quiet
docker compose up --build -d
curl -fsS http://127.0.0.1:3000/healthz
```

For an upgrade, reuse the existing checkout, `.env`, token, and persistent
volume. Verify local changes before updating the checkout. Set `RUNNER_PORT`
if the default host port is in use. Live Codex jobs require a separate Codex
login or API key. [Live provider setup](../README.md#enable-live-codex-execution)

## 3. Connect over SSH or HTTPS

**SSH tunnel.** On your computer, leave this command running:

```sh
ssh -N -L 127.0.0.1:3000:127.0.0.1:3000 user@server
```

Use `http://127.0.0.1:3000/v1` for REST and
`http://127.0.0.1:3000/mcp` for MCP. The client connects to a local port and SSH
encrypts traffic to the remote host.

**HTTPS.** Point a DNS record such as `runner.example.com` at the server and
use your existing HTTPS reverse proxy or install Caddy on the host. Keep
Compose's port bound to loopback. For Caddy running directly on the server,
add this site block to the existing Caddyfile:

```caddyfile
runner.example.com {
    reverse_proxy 127.0.0.1:3000
}
```

Substitute your hostname and Compose port. With DNS and public ports 80 and 443
reachable, Caddy can obtain and renew the certificate automatically. Validate
the Caddyfile and reload the service. For Coolify, configure HTTPS on the
service domain and route to container port 3000. Verify
`https://runner.example.com/healthz` from your computer before sending the
bearer token. Use `https://runner.example.com/v1` and
`https://runner.example.com/mcp` as the client URLs.

Send `Authorization: Bearer <token>` on requests. In token-only mode, use a
native MCP client that supports bearer headers without a browser Origin.
The token grants full management access. If it is lost or exposed, generate
a replacement at a new local path, update `RUNNER_TOKEN_SHA256` on the server,
restart the Compose service with `docker compose up -d`, and update clients.
Changing the hash invalidates the previous token.

## 4. Verify the deployment

Check that `/healthz` succeeds and that requests without a token to
`/v1/projects` and `/mcp` receive 401. Use the token file from your computer to
verify an authenticated project listing and MCP tool listing. Run a simulated
test job if the operator wants execution verified. Report the server,
revision, URLs, and test results without including token values.
