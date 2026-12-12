# AI Agent Installation Instructions

Use the [installation guide](docs/deploy-via-ssh.md) when asked to deploy
Codex Runner. Complete authorized deployment steps and verification. For
Coolify, use SSH for Docker commands unavailable through Coolify MCP.

- Preserve the existing volume at `/data`, the runner token configuration, and
  Codex credentials during upgrades. Check sign-in status before initiating a
  new login.
- For ChatGPT subscriptions, set `RUNNER_ENABLE_CODEX=true`, leave
  `OPENAI_API_KEY` empty, and prefer standard browser sign-in. Use
  `scripts/codex-browser-login.py` on the same computer as the user's browser.
  If your execution environment is separate, use an authorized local execution
  path or have the user start the helper on that computer.
- Open the authorization URL printed by Codex after verifying that it is an
  official OpenAI URL. Let the user select their account and approve access.
  Monitor the helper until it exits, and verify `codex login status` with the
  runner's configured `CODEX_HOME`.
- Keep OAuth callback ports on loopback. Keep credentials, including access
  tokens, refresh tokens, and `auth.json`, out of tool output, logs, and Git.
  Use fresh container sign-in by default and keep the user's desktop cache on
  their computer. Use browser login when device-code sign-in is disabled.
- Verify health, REST, MCP, and the live execution setting. Avoid running model
  jobs or creating schedules unless the user asked for them.
