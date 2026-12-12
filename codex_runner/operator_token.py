"""Generate, save, and verify the operator token using Python's standard library."""

import argparse
import hashlib
import hmac
import os
import re
import secrets
import sys
from pathlib import Path

DEFAULT_TOKEN_PATH = "~/codex/codex_runner_token"


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def operator_token_matches(token: str, expected_digest: str) -> bool:
    return hmac.compare_digest(token_digest(token), expected_digest)


def save_token(path: Path, token: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Exclusive creation preserves existing tokens and refuses symlink destinations.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(f"{token}\n")
    except OSError:
        path.unlink(missing_ok=True)
        raise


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
    parser.add_argument(
        "--from-stdin",
        action="store_true",
        help="Save a token received on stdin instead of generating one",
    )


def run_token_command(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.from_stdin and args.save is None:
        parser.error("--from-stdin requires --save")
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
            save_token(path, token)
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
    if args.save is None and not args.raw:
        args.save = DEFAULT_TOKEN_PATH
    run_token_command(parser, args)


if __name__ == "__main__":
    main()
