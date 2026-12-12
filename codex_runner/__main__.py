import argparse

from .operator_token import add_token_arguments, run_token_command


def main():
    parser = argparse.ArgumentParser(prog="python -m codex_runner")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start the API and scheduler")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=3000)
    token_command = commands.add_parser("token", help="Generate a REST API and MCP bearer token")
    add_token_arguments(token_command)
    args = parser.parse_args()
    if args.command == "token":
        run_token_command(token_command, args)
    else:
        import uvicorn

        uvicorn.run(
            "codex_runner.api:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            workers=1,
            access_log=False,
        )


if __name__ == "__main__":
    main()
