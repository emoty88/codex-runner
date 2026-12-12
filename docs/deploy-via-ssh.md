# Deploy Codex Runner via SSH

Use this procedure when the operator asks you to deploy Codex Runner through
SSH. Run commands on the intended server and verify the deployed workflow.

## Collect deployment details

- Use the SSH target, port, repository revision, and deployment path the operator
  provided. Confirm any missing detail that prevents access or could affect an
  existing installation. Use the operator's configured SSH identity and known-hosts
  verification.
- Confirm whether to enable Google sign-in for remote MCP or the REST API. If
  requested, ask for the public HTTPS origin and use this question if the owner
  address is missing: “Which Gmail or Google Workspace email should own this
  Codex Runner installation? Google sign-in will use that address to verify
  who can approve MCP and REST API clients. This grants no access to your inbox.”
- For Google sign-in, help the operator configure a Google OAuth **Web application**
  with `https://<public-host>/oauth/google/callback` as its exact authorized redirect
  URI. If the Google app is in testing mode, have them add their account to its
  test users. The OAuth client ID identifies the web app. The client secret belongs
  in the server's private configuration. Have the operator enter it directly in
  a secret store or private SSH session. Keep Google passwords, private SSH keys,
  and bearer tokens out of assistant chat and command output.
- Determine whether to start with simulated runs or enable live Codex. Simulated
  runs need no provider credentials. Live Codex uses a separate API key or official
  Codex login, even when Google sign-in is enabled. See the README for the provider
  settings.

## Prepare and start the service

1. Inspect the server over SSH. Check `docker version` and `docker compose version`,
   free disk space, port availability, the target directory, and any existing
   Compose service. Reuse an existing checkout and data volume when upgrading.
   Preserve the existing environment file and credentials. Before a planned upgrade,
   back up the persistent data as described in the README.
2. Clone the requested repository revision into the agreed directory for a fresh
   deployment, or update the existing checkout after checking for local changes.
   Verify the revision has `Dockerfile` and `compose.yaml`. A Git clone fetches
   published commits, so if the requested revision includes local changes, use the
   explicitly requested source transfer or tell the operator which revision is missing.
3. Generate the operator token with `uv run python -m codex_runner token` in a
   private terminal, or use the service's existing token. If the operator has Docker
   and lacks a local Python environment, build the image first with
   `docker build -t codex-runner:local .`, then use
   `docker run --rm codex-runner:local python -m codex_runner token` in their private
   terminal. Save only the token's SHA-256 hash as `RUNNER_TOKEN_SHA256` in the
   service environment. Keep the original token in the operator's client or password
   manager. An operator token is required even when Google OAuth is enabled.
4. Set the deployment variables in the server's secret store or a private
   `.env` file beside `compose.yaml` (owner-readable permissions, such as `0600`).
   Preserve existing values when upgrading. With Google enabled, set all four
   values:

   | Variable | Value |
   | --- | --- |
   | `RUNNER_OWNER_EMAIL` | The Gmail or Google Workspace address the operator gave you |
   | `RUNNER_PUBLIC_URL` | The public HTTPS origin, with no path |
   | `RUNNER_GOOGLE_CLIENT_ID` | The Google OAuth Web application client ID |
   | `RUNNER_GOOGLE_CLIENT_SECRET` | The Google OAuth Web application client secret |

   For a private bearer-token-only installation, leave the four Google settings
   unset. If a required value is missing for a requested Google-enabled deployment,
   identify it and report Google setup as pending.
5. Run `docker compose config --quiet` and `docker compose up --build -d` from the
   checkout on the server. Keep the persistent `runner-data` volume and use one
   replica per data directory. The published port binds to loopback. Use an SSH
   tunnel for private access, or have the server's HTTPS reverse proxy route the
   requested public host to that port. Preserve the public Host header and forward
   the OAuth, discovery, MCP, and API paths listed in the README. Keep OAuth codes
   and state values out of reverse-proxy logs.

## Verify and report

- Check `docker compose ps` and request `GET /healthz` on the deployed port. Verify
  an unauthenticated `GET /v1/projects` returns 401.
- When the operator credential is available through an authorized secret channel,
  run an authenticated simulated execution and confirm that it succeeds. Use a new
  test project and avoid modifying or scheduling work in an existing project.
- For Google-enabled installs, check the public HTTPS health endpoint and the
  discovery documents at `/.well-known/oauth-protected-resource/mcp` and
  `/.well-known/oauth-protected-resource/v1`. Confirm both point to the
  configured public origin, and an unauthenticated `/mcp` request prompts for
  OAuth via its bearer challenge. Give the operator the public `/mcp` URL so they
  can connect their client and complete Google sign-in and consent in their browser.
  Confirm a tool call only after that flow succeeds. If the operator has yet to
  complete sign-in, report exactly which setup checks passed.
- Report the host, revision, verification results, and any remaining action.
  Keep credential values out of the report.

[Application and OAuth settings](../README.md)
