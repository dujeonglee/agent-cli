"""명령을 돌리는 셸 — 지금 값 고정 (osdep 1단계 이음매 2, 조사 N2-1).

bash 를 쓰는 곳은 `jobs.SHELL` 하나를 읽는다(`tool_shell`·백그라운드 작업·Environment 절 — 이미
`test_jobs.py::TestBashExecutable`·`test_system_prompt.py::TestEnvironmentSection` 이 본다). 그 밖에
``shell=True`` 로 도는 다섯 곳은 실행 파일을 정하지 않는다(``executable`` 이 None = 기본 셸 ``/bin/sh``).
셸을 실제로 띄우지 않고 ``subprocess`` 에 넘긴 인자만 본다.
"""

from __future__ import annotations

import shutil
import subprocess
from unittest.mock import MagicMock

from agent_cli import jobs


def _spy_run(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_jobs_shell_is_bash_from_path():
    assert jobs.SHELL == shutil.which("bash")


def test_hook_command_runs_under_the_default_shell(monkeypatch):
    from agent_cli.hooks.shell import HookEntry, _execute_hook_command

    seen: list[dict] = []

    def popen(*args, **kwargs):
        seen.append(kwargs)
        raise OSError(
            "not started"
        )  # 띄움 실패 = 막지 않음(종전 그대로) — 셸은 띄우지 않는다

    monkeypatch.setattr(subprocess, "Popen", popen)
    _execute_hook_command(HookEntry(command="true"), "{}")
    assert len(seen) == 1
    assert seen[0]["shell"] is True and seen[0].get("executable") is None


def test_run_sh_runs_under_the_default_shell(monkeypatch):
    from agent_cli import main

    seen = _spy_run(monkeypatch)
    assert main._run_shell_inline("true") == 0
    assert len(seen) == 1
    assert seen[0]["shell"] is True and seen[0].get("executable") is None


def test_web_sh_runs_under_the_default_shell(monkeypatch):
    from agent_cli.web.slash import handle_slash_command

    seen = _spy_run(monkeypatch)
    assert handle_slash_command("/sh true", MagicMock()) is True
    assert len(seen) == 1
    assert seen[0]["shell"] is True and seen[0].get("executable") is None


def test_skill_injection_runs_under_the_default_shell(monkeypatch):
    from agent_cli.skills.executor import substitute_arguments

    seen: list[dict] = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, stdout=b"out", stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert "out" in substitute_arguments("x !`true` y", "")
    assert len(seen) == 1
    assert seen[0]["shell"] is True and seen[0].get("executable") is None


def test_monitor_command_runs_under_the_default_shell(monkeypatch):
    from agent_cli.monitor.conditions import CommandCondition

    seen = _spy_run(monkeypatch)
    CommandCondition("true", 60).check({}, now=0.0)
    assert len(seen) == 1
    assert seen[0]["shell"] is True and seen[0].get("executable") is None
