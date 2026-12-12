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
    path = tmp_path / "codex_runner_token"
    assert helper("--save", path, "--from-stdin", input="not a token\n").returncode == 1
    assert not path.exists()
    result = helper("--save", path, "--from-stdin", input=raw, check=True)
    assert path.read_text() == raw
    assert raw.strip() not in result.stdout + result.stderr
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_vps_setup_creates_matching_private_files_and_is_repeatable(tmp_path):
    setup = helper("--prepare", tmp_path, check=True)
    token_file = tmp_path / "secrets" / "codex_runner_token"
    env_file = tmp_path / ".env"
    token = token_file.read_text().rstrip("\n")
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert token not in setup.stdout + setup.stderr
    assert env_file.read_text() == f"RUNNER_TOKEN_SHA256={digest}\n"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    helper("--prepare", tmp_path, check=True)
    assert token_file.read_text() == f"{token}\n"


def test_vps_setup_preserves_existing_installation(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("RUNNER_TOKEN_SHA256=existing\n")
    assert helper("--prepare", tmp_path).returncode == 1
    assert env_file.read_text() == "RUNNER_TOKEN_SHA256=existing\n"
    assert not (tmp_path / "secrets").exists()
