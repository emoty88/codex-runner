# Codex Runner repository instructions

When asked to deploy or upgrade Codex Runner, follow [Deploy via SSH](docs/deploy-via-ssh.md).
Use one bearer token for both MCP and REST by default. Generate it on the user's
computer with `python3 codex_runner/operator_token.py --save`. Configure only the hash
on the server. Keep the raw token out of chat, tool output, Git, and logs. For
upgrades, preserve the existing local token and server configuration.

Use an SSH tunnel for private access or configure HTTPS for the requested public
domain. Ask for the Google owner email and explain its use only if the user
specifically requests Google sign-in. [Google OAuth](docs/google-oauth.md)
