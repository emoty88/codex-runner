import argparse
import hashlib
import secrets

import uvicorn


def main():
    parser = argparse.ArgumentParser(prog="python -m codex_runner")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start the API and scheduler")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=3000)
    commands.add_parser("token", help="Generate an API bearer token and its SHA-256 hash")
    args = parser.parse_args()
    if args.command == "token":
        token = secrets.token_urlsafe(32)
        print(f"Bearer token: {token}")
        print(f"RUNNER_TOKEN_SHA256={hashlib.sha256(token.encode()).hexdigest()}")
    else:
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
