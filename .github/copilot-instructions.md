# GitHub Copilot instructions

For deployment requests, follow [Deploy via SSH](../docs/deploy-via-ssh.md).
Default to the shared MCP and REST bearer token. Run
`python3 codex_runner/operator_token.py --save` on the user's computer to save the
token in `~/codex/codex_runner_token` and get the hash for the server. Keep the
raw token out of chat, tool output, Git, and logs. Use a fresh filename for
additional servers and preserve existing credentials during upgrades.

Use the SSH tunnel for private access or HTTPS for a public hostname. Ask for
the owner's Google email only if the user requests Google sign-in.
