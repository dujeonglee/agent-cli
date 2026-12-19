"""Windows 의 프로세스 묶음 = Job Object (Windows 3단계 차례 3-7) — Windows 에서만 돈다.

명령을 띄운 직후 `osdep.track_group` 이 Job 에 넣고, 그 명령이 띄우는 자식·손자도 같은 Job 에 든다. 끝내기는
부드러운 단계 없이 곧바로 Job 전체(`signal_group` 의 ``hard`` 와 무관), agent-cli 가 끝나면 Job 도 끝난다
(``KILL_ON_JOB_CLOSE``). 멈추는 법 문구는 Job 에 지금 든 프로세스 전부의 ``taskkill //F //PID …``.

실제 Git Bash 로 띄우는 것과 대역으로 보는 것(넣기 실패)을 나눴다. 시간에 기대는 기다림은 상한 있는 폴링이다.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time

import pytest

from agent_cli import osdep

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 구현")

LIMIT_S = 15.0


def _until(cond, limit: float = LIMIT_S) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def _spawn(command: str, **kw) -> subprocess.Popen:
    cmd_args, shell_kw = osdep.shell_args(command, osdep.bash_path())
    proc = subprocess.Popen(cmd_args, **shell_kw, **osdep.group_popen_kwargs(), **kw)
    osdep.track_group(proc)
    return proc


def _alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return f'"{pid}"' in out


class TestRealGitBash:
    def test_grandchildren_are_in_the_group_and_end_with_it(self):
        proc = _spawn("sleep 300 & sleep 300 & sleep 300")
        assert _until(lambda: osdep.group_size(proc.pid) >= 4)  # bash + sleep 셋
        osdep.signal_group(proc.pid, hard=False)  # 부드러운 단계 없음 — 곧바로 끝난다
        proc.wait(timeout=LIMIT_S)
        assert _until(lambda: not osdep.group_alive(proc.pid))
        with pytest.raises(ProcessLookupError):
            osdep.signal_group(proc.pid, hard=True)

    def test_what_the_command_left_behind_stays_in_the_group(self):
        proc = _spawn("nohup sleep 300 >/dev/null 2>&1 & exit 0")
        proc.wait(timeout=LIMIT_S)
        assert osdep.group_alive(proc.pid)
        assert osdep.group_size(proc.pid) >= 1
        osdep.signal_group(proc.pid, hard=False)
        assert _until(lambda: not osdep.group_alive(proc.pid))

    def test_the_stop_hint_names_every_process_in_the_group(self):
        proc = _spawn("sleep 300 & sleep 300")
        try:
            assert _until(lambda: osdep.group_size(proc.pid) >= 3)
            hint = osdep.group_stop_hint(proc.pid)
            assert re.fullmatch(r"`taskkill //F( //PID \d+)+`", hint)
            assert f"//PID {proc.pid}" in hint
            assert hint.count("//PID") >= 3
        finally:
            osdep.signal_group(proc.pid, hard=True)
            proc.wait(timeout=LIMIT_S)

    def test_a_finished_group_is_swept_at_the_next_track(self):
        from agent_cli.osdep import windows

        done = _spawn("exit 0")
        done.wait(timeout=LIMIT_S)
        nxt = _spawn("sleep 300")
        try:
            with windows._GROUPS_LOCK:
                assert done.pid not in windows._GROUPS
                assert nxt.pid in windows._GROUPS
        finally:
            osdep.signal_group(nxt.pid, hard=True)
            nxt.wait(timeout=LIMIT_S)

    def test_our_death_ends_what_we_started(self):
        """agent-cli 가 어떻게 끝나든(여기서는 ``os._exit``) Job 의 마지막 핸들이 닫혀 띄운 명령이 끝난다."""
        code = (
            "import os, subprocess; from agent_cli import osdep; "
            "a, k = osdep.shell_args('sleep 300 & sleep 300', osdep.bash_path()); "
            "p = subprocess.Popen(a, **k, **osdep.group_popen_kwargs()); osdep.track_group(p); "
            "import time; time.sleep(2); "
            "print(osdep.group_stop_hint(p.pid), flush=True); os._exit(0)"
        )
        out = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=LIMIT_S,
            check=True,
        ).stdout
        pids = [int(p) for p in re.findall(r"//PID (\d+)", out)]
        assert pids
        assert _until(lambda: not any(_alive(p) for p in pids))

    def test_a_stopped_foreground_command_ends_at_once(self, tmp_path, monkeypatch):
        from agent_cli.tools.shell import tool_shell

        monkeypatch.chdir(tmp_path)
        t0 = time.monotonic()
        r = tool_shell({"command": "sleep 30"}, stopped=lambda: True)
        assert r.stopped
        assert time.monotonic() - t0 < 10


class TestStubbed:
    def test_a_failed_assign_ends_the_command_and_closes_its_pipes(self, monkeypatch):
        from agent_cli.osdep import windows

        monkeypatch.setattr(
            windows, "_AssignProcessToJobObject", lambda job, proc: False
        )
        cmd_args, shell_kw = osdep.shell_args("sleep 30", osdep.bash_path())
        proc = subprocess.Popen(
            cmd_args,
            **shell_kw,
            **osdep.group_popen_kwargs(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        with pytest.raises(OSError):
            osdep.track_group(proc)
        assert proc.poll() is not None
        assert proc.stdout.closed and proc.stderr.closed
        with windows._GROUPS_LOCK:
            assert proc.pid not in windows._GROUPS

    def test_an_unknown_group(self):
        pid = 4_000_000_000
        with pytest.raises(ProcessLookupError):
            osdep.signal_group(pid, hard=False)
        assert not osdep.group_alive(pid)
        assert osdep.group_size(pid) == 1
        assert osdep.group_stop_hint(pid) == f"`taskkill //F //PID {pid}`"
