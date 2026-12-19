"""명령을 띄우는 일곱 곳이 ``subprocess`` 에 넘기는 (첫 인자, ``shell``, ``executable``) — 지금 값 고정 (Windows 3단계
차례 3-3).

POSIX 에서는 일곱 곳 모두 명령 문자열을 첫 인자로 ``shell=True`` 로 띄운다. bash 를 쓰는 두 곳(백그라운드 작업·
`tool_shell`)은 ``executable`` 에 `jobs.SHELL` 을 넘긴다 — 테스트가 그 이름을 바꿔 끼우면 띄우는 셸이 바뀐다. 나머지
다섯 곳의 ``shell``·``executable`` 은 ``tests/test_shell_executable_now.py`` 가 이미 보므로 여기서는 첫 인자만 본다.
셸은 실제로 띄우지 않는다.
"""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from agent_cli import jobs

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 동작")


class _NotStarted(Exception):
    pass


def _spy(monkeypatch, name: str, result=None) -> list[tuple[tuple, dict]]:
    seen: list[tuple[tuple, dict]] = []

    def call(*args, **kwargs):
        seen.append((args, kwargs))
        if result is None:
            raise _NotStarted
        return result(args)

    monkeypatch.setattr(subprocess, name, call)
    return seen


def _done(stdout):
    return lambda args: subprocess.CompletedProcess(
        args, 0, stdout=stdout, stderr=stdout
    )


def test_background_job_runs_the_command_under_jobs_shell(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "SHELL", "/swapped/bash")
    seen = _spy(monkeypatch, "Popen")
    reg = jobs.JobRegistry(tmp_path)
    reg.deliver = MagicMock()
    with pytest.raises(_NotStarted):
        reg.start("echo hi", owner="main")
    (args, kw) = seen[0]
    assert args == ("echo hi",)
    assert kw["shell"] is True and kw["executable"] == "/swapped/bash"


def test_tool_shell_runs_the_command_under_jobs_shell(tmp_path, monkeypatch):
    from agent_cli.tools.shell import tool_shell

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jobs, "SHELL", "/swapped/bash")
    seen = _spy(monkeypatch, "Popen")
    tool_shell({"command": "echo hi"})
    (args, kw) = seen[0]
    assert args == ("echo hi",)
    assert kw["shell"] is True and kw["executable"] == "/swapped/bash"


def test_the_default_shell_sites_pass_the_command_string(monkeypatch):
    from agent_cli import main
    from agent_cli.hooks.shell import HookEntry, _execute_hook_command
    from agent_cli.monitor.conditions import CommandCondition
    from agent_cli.skills.executor import substitute_arguments
    from agent_cli.web.slash import handle_slash_command

    popen = _spy(monkeypatch, "Popen")
    _execute_hook_command(HookEntry(command="echo hook"), "{}")
    assert popen[0][0] == ("echo hook",)

    run = _spy(monkeypatch, "run", _done(b""))
    main._run_shell_inline("echo sh")
    handle_slash_command("/sh echo web", MagicMock())
    CommandCondition("echo monitor", 60).check({}, now=0.0)
    assert [a for a, _ in run] == [("echo sh",), ("echo web",), ("echo monitor",)]

    run = _spy(monkeypatch, "run", _done("out"))
    substitute_arguments("x !`echo skill` y", "")
    assert run[0][0] == ("echo skill",)
