"""명령을 묶음으로 띄우는 세 자리는 띄운 직후 `osdep.track_group` 을 부른다 (Windows 3단계 차례 3-7).

전경 `shell`·백그라운드 작업·훅. POSIX 의 `track_group` 은 아무것도 하지 않고(묶음은 ``start_new_session`` 의
프로세스 그룹), Windows 는 Job 에 넣는다. 실제 명령을 띄워 부른 것과 그 ``Popen`` 을 본다.
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock

import pytest

from agent_cli import jobs, osdep


@pytest.fixture
def tracked(monkeypatch):
    seen: list[subprocess.Popen] = []
    real = osdep.track_group

    def spy(proc):
        seen.append(proc)
        real(proc)

    monkeypatch.setattr(osdep, "track_group", spy)
    return seen


def test_foreground_shell_tracks_its_command(tracked, tmp_path, monkeypatch):
    from agent_cli.tools.shell import tool_shell

    monkeypatch.chdir(tmp_path)
    assert tool_shell({"command": "echo hi"}).success
    assert len(tracked) == 1 and isinstance(tracked[0], subprocess.Popen)


def test_a_background_job_tracks_its_command(tracked, tmp_path):
    reg = jobs.JobRegistry(tmp_path)
    reg.deliver = MagicMock()
    try:
        job = reg.start("echo hi", owner="main")
        assert len(tracked) == 1 and tracked[0].pid == job.pid
    finally:
        reg.stop_all()


def test_a_hook_tracks_its_command(tracked):
    from agent_cli.hooks.shell import HookEntry, _execute_hook_command

    _execute_hook_command(HookEntry(command="echo hi"), "{}")
    assert len(tracked) == 1 and isinstance(tracked[0], subprocess.Popen)
