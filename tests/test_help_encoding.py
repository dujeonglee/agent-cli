"""도움말·사용법 오류를 파이프로 받을 때 (Linux·macOS — 지금과 같다) · 콘솔 스크립트의 진입점."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX locale")


def _run(*args: str) -> subprocess.CompletedProcess:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONUTF8", "PYTHONIOENCODING")
    }
    return subprocess.run(
        [sys.executable, "-m", "agent_cli", *args],
        capture_output=True,
        env={**env, "COLUMNS": "100"},
        timeout=120,
        check=False,
    )


@posix_only
def test_help_and_usage_errors_through_a_pipe():
    r = _run("--help")
    assert r.returncode == 0 and r.stderr == b""
    assert "—" in r.stdout.decode("utf-8")
    r = _run("--no-such-option")
    assert r.returncode == 2 and r.stdout == b""
    assert "╭" in r.stderr.decode("utf-8")


def test_the_console_script():
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8")
    assert 'agent-cli = "agent_cli.main:main"' in text.splitlines()
