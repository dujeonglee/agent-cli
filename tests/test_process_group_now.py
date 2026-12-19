"""프로세스 묶음 — 지금 값 고정 (osdep 1단계 이음매 1, 조사 N1-1 ~ N1-5).

신호·조회는 전역 ``os.killpg``·``subprocess`` 를 갈아 끼워 본다 — 그 함수들이 어느 모듈에 있든 부를 때 찾는
이름이다. 프로세스는 띄우지 않는다.
"""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent_cli import jobs
from agent_cli.jobs import GroupHandle, Job, JobRegistry, ProcHandle
from agent_cli.session_slots import set_job_registry
from agent_cli.tools import shell as shell_tool

# ── N1-1: stop_group — 부드럽게 → 세게, 단계마다 communicate(timeout=KILL_GRACE_S) ──


class _StuckProc:
    """끝나지 않는 명령 — `communicate` 는 늘 시간 초과, 받은 시한을 적는다."""

    pid = 4321

    def __init__(self, give_up_after: int | None = None):
        self.timeouts: list[float] = []
        self.give_up_after = give_up_after

    def communicate(self, timeout=None):
        self.timeouts.append(timeout)
        if self.give_up_after is not None and len(self.timeouts) > self.give_up_after:
            return b"out", b"err"
        raise subprocess.TimeoutExpired("cmd", timeout)


def _record_killpg(monkeypatch, *, raises=None) -> list[tuple[int, int]]:
    sent: list[tuple[int, int]] = []

    def killpg(pgid, sig):
        sent.append((pgid, sig))
        if raises is not None:
            raise raises

    monkeypatch.setattr(os, "killpg", killpg)
    return sent


def test_stop_group_goes_soft_then_hard_and_gives_up_empty(monkeypatch):
    sent = _record_killpg(monkeypatch)
    proc = _StuckProc()
    assert shell_tool.stop_group(proc) == (b"", b"")
    assert sent == [(4321, signal.SIGTERM), (4321, signal.SIGKILL)]
    assert proc.timeouts == [jobs.KILL_GRACE_S, jobs.KILL_GRACE_S]


def test_stop_group_stops_at_the_soft_step_when_the_command_ends(monkeypatch):
    sent = _record_killpg(monkeypatch)
    proc = _StuckProc(give_up_after=0)
    assert shell_tool.stop_group(proc) == (b"out", b"err")
    assert sent == [(4321, signal.SIGTERM)]


@pytest.mark.parametrize("error", [ProcessLookupError(), PermissionError()])
def test_stop_group_goes_on_when_the_group_cannot_be_signalled(monkeypatch, error):
    sent = _record_killpg(monkeypatch, raises=error)
    proc = _StuckProc()
    assert shell_tool.stop_group(proc) == (b"", b"")
    assert sent == [(4321, signal.SIGTERM), (4321, signal.SIGKILL)]


# ── N1-2: JobRegistry.kill — poll → stop → (유예) → force → (유예), 끝내 안 끝나면 -1 ──


class _Handle:
    pid = 9999
    stop_hint = "`kill -- -9999`"

    def __init__(self, *, dies_on: str | None):
        self.dies_on = dies_on
        self.calls: list[str] = []
        self.rc = None

    def poll(self):
        self.calls.append("poll")
        return self.rc

    def stop(self):
        self.calls.append("stop")
        if self.dies_on == "stop":
            self.rc = -15

    def force(self):
        self.calls.append("force")
        if self.dies_on == "force":
            self.rc = -9


def _job(reg: JobRegistry, handle) -> Job:
    job = Job(
        id=reg._next_id(),
        pid=handle.pid,
        command="build",
        log=Path(".agent-cli/tmp/jobs/x.log"),
        owner="main",
        handle=handle,
    )
    with reg._lock:
        reg._jobs[job.id] = job
    return job


@pytest.mark.parametrize(
    ("dies_on", "rc", "order"),
    [
        ("stop", -15, ["poll", "stop", "poll"]),
        ("force", -9, ["poll", "stop", "poll", "force", "poll"]),
        (None, -1, ["poll", "stop", "poll", "force", "poll"]),
    ],
)
def test_kill_goes_soft_then_hard(tmp_path, monkeypatch, dies_on, rc, order):
    monkeypatch.setattr(jobs, "KILL_GRACE_S", 0.05)
    reg = JobRegistry(cwd=tmp_path)
    handle = _Handle(dies_on=dies_on)
    job = _job(reg, handle)
    assert reg.kill(job) is True
    assert job.rc == rc
    # 유예 동안 되풀이되는 poll 은 하나로 접는다 — 순서만 본다
    folded = [
        c for i, c in enumerate(handle.calls) if i == 0 or c != handle.calls[i - 1]
    ]
    assert folded == order


# ── N1-3: 넘겨받은 묶음의 프로세스 수 — ps 를 못 쓰면 1 ──


def _adopting_registry():
    reg = SimpleNamespace(
        available=True,
        adopt=lambda cmd, pgid, *, owner: SimpleNamespace(
            id=3, stop_hint=f"`kill -- -{pgid}`"
        ),
    )
    set_job_registry(reg)
    return reg


@pytest.mark.parametrize(
    ("ps", "n"),
    [
        pytest.param(None, 1, id="ps-fails"),
        pytest.param("", 1, id="no-match"),
        pytest.param("  4321\n  4321\n 17\n", 2, id="two"),
    ],
)
def test_the_adopted_group_size_comes_from_ps(monkeypatch, ps, n):
    _record_killpg(monkeypatch)  # 살아 있다(신호 0 이 예외 없이 지나간다)
    monkeypatch.setattr(shell_tool, "ADOPT_SETTLE_S", 0)
    seen: list[list[str]] = []

    def run(argv, **kw):
        seen.append(argv)
        if ps is None:
            raise OSError("no ps")
        return subprocess.CompletedProcess(argv, 0, stdout=ps, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    _adopting_registry()
    try:
        out = shell_tool._adopt_leftovers("srv &", 4321, "main")
    finally:
        set_job_registry(None)
    assert out.startswith(
        f"[{n} process{'es' if n != 1 else ''} kept running after this command; now "
        "tracked as job #3 — stopped when the session ends, `kill -- -4321` stops it now."
    )
    assert seen == [["ps", "-A", "-o", "pgid="]]


# ── N1-4: 핸들의 멈추는 법 문구와 신호 실패 ──


def test_a_job_handle_names_its_process_group():
    assert ProcHandle(SimpleNamespace(pid=555)).stop_hint == "`kill -- -555`"


@pytest.mark.parametrize("error", [ProcessLookupError(), PermissionError()])
def test_a_job_handle_swallows_a_failed_signal(monkeypatch, error):
    sent = _record_killpg(monkeypatch, raises=error)
    h = ProcHandle(SimpleNamespace(pid=555))
    h.stop()
    h.force()
    assert sent == [(555, signal.SIGTERM), (555, signal.SIGKILL)]


def test_a_group_it_may_not_signal_is_not_taken_as_gone(monkeypatch):
    sent = _record_killpg(monkeypatch, raises=PermissionError())
    h = GroupHandle(777)
    h.stop()
    assert h.poll() is None  # 있다 — 다른 사용자 것이라 신호를 못 보낼 뿐
    h.force()
    assert sent == [(777, signal.SIGTERM), (777, 0), (777, signal.SIGKILL)]


# ── N1-5: 묶음 없이 띄우는 네 곳 ──


def _spy_run(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_run_sh_is_not_a_process_group(monkeypatch):
    from agent_cli import main

    seen = _spy_run(monkeypatch)
    main._run_shell_inline("true")
    assert len(seen) == 1 and not seen[0].get("start_new_session")


def test_web_sh_is_not_a_process_group(monkeypatch):
    from agent_cli.web.slash import handle_slash_command

    seen = _spy_run(monkeypatch)
    handle_slash_command("/sh true", MagicMock())
    assert len(seen) == 1 and not seen[0].get("start_new_session")


def test_skill_injection_is_not_a_process_group(monkeypatch):
    from agent_cli.skills.executor import substitute_arguments

    seen: list[dict] = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, stdout="out", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    substitute_arguments("x !`true` y", "")
    assert len(seen) == 1 and not seen[0].get("start_new_session")


def test_monitor_command_is_not_a_process_group(monkeypatch):
    from agent_cli.monitor.conditions import CommandCondition

    seen = _spy_run(monkeypatch)
    CommandCondition("true", 60).check({}, now=0.0)
    assert len(seen) == 1 and not seen[0].get("start_new_session")
