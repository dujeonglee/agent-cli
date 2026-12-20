"""시작할 수 없는 까닭은 한 문장으로 알리고 끝낸다 (Windows 3단계 차례 3-3, 사용자 결정 3).

모든 명령이 지나는 앱 콜백이 `osdep.startup_problem()` 을 본다(표준 입출력은 그 전에 진입점 `main.main` 이 맞춘다). 문장이 있으면 stderr 에
적고 설정 문제의 종료 코드 2 로 끝낸다. ``--help``·``--version`` 은 그대로 된다 — 하위 명령의 ``--help`` 는 콜백 뒤에
읽히므로 콜백이 명령줄을 보고 지나간다. POSIX 의 까닭은 없다(None).
"""

from __future__ import annotations

import sys

import pytest
from typer.testing import CliRunner

from agent_cli import osdep
from agent_cli.main import app

_WHY = "agent-cli could not start: a test reason."


@pytest.fixture
def problem(monkeypatch):
    monkeypatch.setattr(osdep, "startup_problem", lambda: _WHY)


def test_a_problem_ends_every_command_with_exit_2(problem, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["agent-cli", "knobs", "--json"])
    res = CliRunner().invoke(app, ["knobs", "--json"])
    assert res.exit_code == 2
    assert res.output.strip() == _WHY  # 그 한 문장뿐 — 명령은 돌지 않는다


@pytest.mark.parametrize(
    "argv", [["--help"], ["--version"], ["run", "--help"], ["sessions", "--help"]]
)
def test_help_and_version_still_work(problem, monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["agent-cli", *argv])
    res = CliRunner().invoke(app, argv)
    assert res.exit_code == 0
    assert _WHY not in res.output


def test_no_problem_runs_the_command(monkeypatch):
    monkeypatch.setattr(osdep, "startup_problem", lambda: None)
    res = CliRunner().invoke(app, ["knobs", "--json"])
    assert res.exit_code == 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")
def test_posix_has_no_startup_problem():
    assert osdep.startup_problem() is None
