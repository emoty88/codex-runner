"""Generate, save, and verify the operator token using Python's standard library."""

import argparse
import hashlib
import hmac
import os
import re
import secrets
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

DEFAULT_TOKEN_PATH = "~/codex/codex_runner_token"


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def operator_token_matches(token: str, expected_digest: str) -> bool:
    return hmac.compare_digest(token_digest(token), expected_digest)


def save_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish a completed file atomically and refuse existing destinations.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as handle:
        handle.write(content)
        handle.flush()
        os.link(handle.name, path)


def prepare_server(directory: Path) -> None:
    token_path = directory / "secrets" / "codex_runner_token"
    env_path = directory / ".env"
    if any(path.is_symlink() for path in (token_path.parent, token_path, env_path)):
        raise ValueError("Server credential paths must not be symbolic links")
    if env_path.exists():
        if not token_path.is_file():
            raise ValueError(
                ".env already exists. Keep your existing server token and configuration."
            )
        token = token_path.read_text().rstrip("\n")
        expected = f"RUNNER_TOKEN_SHA256={token_digest(token)}"
        assignments = [
            line
            for line in env_path.read_text().splitlines()
            if line.lstrip().startswith("RUNNER_TOKEN_SHA256=")
        ]
        if not token or assignments != [expected]:
            raise ValueError(
                ".env does not match secrets/codex_runner_token. Existing files were preserved."
            )
        return

    try:
        token = secrets.token_urlsafe(32)
        save_private_file(token_path, f"{token}\n")
    except FileExistsError:
        if token_path.is_symlink() or not token_path.is_file():
            raise ValueError("secrets/codex_runner_token must be a regular file") from None
        token = token_path.read_text().rstrip("\n")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError(
                "secrets/codex_runner_token does not contain a generated runner token"
            ) from None
    try:
        save_private_file(env_path, f"RUNNER_TOKEN_SHA256={token_digest(token)}\n")
    except FileExistsError:
        # Another invocation may have saved the same configuration first.
        prepare_server(directory)


def add_token_arguments(parser: argparse.ArgumentParser) -> None:
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--save",
        nargs="?",
        const=DEFAULT_TOKEN_PATH,
        metavar="PATH",
        help=f"Save privately without printing the token (default path: {DEFAULT_TOKEN_PATH})",
    )
    output.add_argument("--raw", action="store_true", help="Write just the token to stdout")
    output.add_argument(
        "--prepare",
        type=Path,
        metavar="DIRECTORY",
        help="Prepare private secrets/codex_runner_token and .env files for a server installation",
    )
    parser.add_argument(
        "--from-stdin",
        action="store_true",
        help="Save a token received on stdin instead of generating one",
    )


def run_token_command(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.from_stdin and args.save is None:
        parser.error("--from-stdin requires --save")
    if args.prepare is not None:
        try:
            prepare_server(args.prepare)
        except (OSError, ValueError) as error:
            parser.exit(1, f"Could not prepare server: {error}\n")
        print(
            "Server configuration is ready. Copy secrets/codex_runner_token to your computer as ~/codex/codex_runner_token."
        )
        return
    if args.from_stdin:
        token = sys.stdin.read(46).removesuffix("\n")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            parser.exit(1, "Expected one Codex Runner token on stdin\n")
    else:
        token = secrets.token_urlsafe(32)
    if args.raw:
        print(token)
        return
    if args.save is not None:
        path = Path(args.save).expanduser()
        try:
            save_private_file(path, f"{token}\n")
        except FileExistsError:
            parser.exit(1, f"Token file already exists: {path}\n")
        except OSError as error:
            parser.exit(1, f"Could not save token: {error}\n")
        print(f"Token saved to {path}", file=sys.stderr)
    else:
        print(f"Bearer token: {token}")
    print(f"RUNNER_TOKEN_SHA256={token_digest(token)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_token_arguments(parser)
    args = parser.parse_args()
    if args.save is None and not args.raw and args.prepare is None:
        args.save = DEFAULT_TOKEN_PATH
    run_token_command(parser, args)


if __name__ == "__main__":
    main()
