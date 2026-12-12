import hashlib
import stat
import subprocess
import sys
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "codex_runner" / "operator_token.py"


def helper(*arguments, check=False, **options):
    return subprocess.run(
        [sys.executable, str(HELPER), *map(str, arguments)],
        capture_output=True,
        check=check,
        text=True,
        **options,
    )


def test_token_file_is_private_and_preserved(tmp_path):
    path = tmp_path / "codex" / "codex_runner_token"
    saved = helper("--save", path, check=True)
    token = path.read_text().rstrip("\n")
    expected = hashlib.sha256(token.encode()).hexdigest()
    assert saved.stdout == f"RUNNER_TOKEN_SHA256={expected}\n"
    assert token not in saved.stderr
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert helper("--save", path).returncode == 1
    assert path.read_text() == f"{token}\n"


def test_ssh_pipeline_saves_only_valid_token_without_echo(tmp_path):
    raw = helper("--raw", check=True).stdout
    path = tmp_path / "token"
    assert helper("--save", path, "--from-stdin", input="not a token\n").returncode == 1
    assert not path.exists()
    result = helper("--save", path, "--from-stdin", input=raw, check=True)
    assert path.read_text() == raw
    assert raw.strip() not in result.stdout + result.stderr
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
