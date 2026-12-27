"""Windows: 파이프로 받은 도움말·사용법 오류의 인코딩.

파이프·파일로 이어진 표준 출력은 로캘 인코딩(한국어 Windows 는 cp949)이라 도움말의 ``—`` 를 쓰지
못했다(``UnicodeEncodeError``). 진입점(`main.main`)이 어떤 출력보다 먼저 표준 입출력을 UTF-8 로 맞춘다(v10.190.36).
한국어 Windows 의 모양을 어느 Windows 에서든 재현하려고 ``PYTHONIOENCODING=cp949`` 로도 띄운다 — 맞추기가 그것도
덮는다. ``PYTHONUTF8``·``PYTHONIOENCODING`` 은 늘 뺀다.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows code pages")


def _run(*args: str, **env: str) -> subprocess.CompletedProcess:
    base = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONUTF8", "PYTHONIOENCODING")
    }
    return subprocess.run(
        [sys.executable, "-m", "agent_cli", *args],
        capture_output=True,
        env={**base, "COLUMNS": "100", **env},
        timeout=120,
        check=False,
    )


@pytest.mark.parametrize(
    "env", [{}, {"PYTHONIOENCODING": "cp949"}], ids=["locale", "cp949"]
)
def test_top_level_help_through_a_pipe(env):
    r = _run("--help", **env)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    out = r.stdout.decode("utf-8", errors="strict")
    assert "—" in out and "Usage:" in out
    # 끊기지 않았다 — 맨 마지막 명령(`wiki`, 마지막에 붙인 하위 앱)이 끝자락에 있다. 상자 글자는 OS 마다 다르다
    assert "wiki" in out[-400:]


@pytest.mark.parametrize(
    "args",
    [(), ("--no-such-option",), ("no-such-command",)],
    ids=["bare", "option", "command"],
)
def test_usage_errors_before_the_callback_through_a_pipe(args):
    r = _run(*args, PYTHONIOENCODING="cp949")
    assert r.returncode == 2, r.stderr.decode("utf-8", "replace")
    assert b"UnicodeEncodeError" not in r.stderr
    assert "Usage:" in r.stderr.decode("utf-8")


@pytest.mark.parametrize("sub", ["run", "mcp", "stats", "sessions", "web"])
def test_subcommand_help_through_a_pipe(sub):
    r = _run(sub, "--help", PYTHONIOENCODING="cp949")
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "Usage:" in r.stdout.decode("utf-8", errors="strict")


def test_version_through_a_pipe():
    r = _run("--version", PYTHONIOENCODING="cp949")
    assert r.returncode == 0 and r.stdout.decode("utf-8").startswith("agent-cli ")


def test_the_console_script_entry_point_does_the_same():
    """콘솔 스크립트는 `agent_cli.main:main` 을 부른다 — 같은 진입점을 직접 불러 본다."""
    base = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONUTF8", "PYTHONIOENCODING")
    }
    r = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; sys.argv[1:] = ['--help']; "
                "from agent_cli.main import main; main()"
            ),
        ],
        capture_output=True,
        env={**base, "COLUMNS": "100", "PYTHONIOENCODING": "cp949"},
        timeout=120,
        check=False,
    )
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "—" in r.stdout.decode("utf-8")
