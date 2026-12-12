# Codex Runner repository instructions

When the user asks you to install, deploy, or upgrade Codex Runner on a server,
follow [Deploy via SSH](docs/deploy-via-ssh.md). Read it before changing the
server. It covers the information to collect, Google owner setup, and how to
verify the deployment.

For Google sign-in, ask the user which Gmail or Google Workspace email should
own the installation, unless they already supplied it. Explain that the address
is used to authorize the instance owner through Google for remote MCP and REST
API access. Ask the user to enter credentials through their secret store or a
private session on the target server.
