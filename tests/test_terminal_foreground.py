"""뒤에서 도는 `run` 과 터미널 읽기 (묶음 F-2, REPRO-bundle-f §3) — 세션 동안 표준입력을 읽는 곳(`read_terminal_line`).

작업 제어 셸에서 `agent-cli run … &` 로 뒤에 돌리면 그 프로세스는 터미널의 전경 프로세스 그룹이 아니다. 그때 `readline` 은
커널이 SIGTTIN 으로 프로세스를 세운다 — 그래서 전경일 때만 읽는다(`in_terminal_foreground`). 전경인가는
`os.tcgetpgrp`·`os.getpgrp` 로만 본다 — 여기서는 둘을 갈아 끼운다(결정적). 실제 작업 제어는
`claude-scratch-keep/proposals/repro-f/r65_background.py`(pty + bash -i)로 전·후를 잰다.
"""

from __future__ import annotations

import io

import agent_cli.main as M
from agent_cli.main_input import MainInput


class _Tty(io.StringIO):
    """친 줄이 있는 터미널 — 읽은 만큼 줄어든다(읽지 않았으면 그대로 남는다)."""

    def isatty(self):
        return True

    def fileno(self):
        return 0


def _terminal(monkeypatch, typed: str) -> tuple[MainInput, _Tty]:
    stdin = _Tty(typed)
    monkeypatch.setattr(M.sys, "stdin", stdin)
    monkeypatch.setattr(M.osdep.posix.select, "select", lambda r, w, x, t: (r, [], []))
    return MainInput(), stdin


def _process_group(monkeypatch, *, terminal: int, ours: int) -> None:
    monkeypatch.setattr(M.os, "tcgetpgrp", lambda fd: terminal)
    monkeypatch.setattr(M.os, "getpgrp", lambda: ours)


def test_a_background_run_does_not_read_the_terminal(monkeypatch):
    """뒤에서 도는(전경 그룹이 아닌) 프로세스는 친 줄을 읽지 않는다 — 읽지 않음(None, 파이프와 같은 갈래), 줄은 그대로
    남는다(셸의 것이다). 진짜 터미널이면 그 `readline` 에서 SIGTTIN 으로 섰다."""
    q, stdin = _terminal(monkeypatch, "echo hi\n")
    _process_group(monkeypatch, terminal=111, ours=222)
    assert M.read_terminal_line(q, 0) is None
    assert stdin.read() == "echo hi\n" and q.snapshot() == []


def test_a_foreground_run_reads_the_terminal(monkeypatch):
    q, _ = _terminal(monkeypatch, "skip the tests\n")
    _process_group(monkeypatch, terminal=222, ours=222)
    assert M.read_terminal_line(q, 0) is True
    assert [i["text"] for i in q.snapshot()] == ["skip the tests"]


def test_the_foreground_is_asked_before_every_read(monkeypatch):
    """`fg` 로 올라오면 다음 읽기부터 읽는다 — 판정을 기억하지 않는다."""
    q, _ = _terminal(monkeypatch, "after fg\n")
    groups = iter([111, 222])
    monkeypatch.setattr(M.os, "tcgetpgrp", lambda fd: next(groups))
    monkeypatch.setattr(M.os, "getpgrp", lambda: 222)
    assert M.read_terminal_line(q, 0) is None  # 뒤
    assert M.read_terminal_line(q, 0) is True  # fg 뒤
    assert [i["text"] for i in q.snapshot()] == ["after fg"]


def test_a_terminal_that_cannot_be_asked_is_read(monkeypatch):
    """묻지 못하면(제어 터미널이 아닌 tty — ENOTTY) 전경으로 본다 — 그 조건에서는 SIGTTIN 이 나지 않는다(종전과 같다)."""
    q, _ = _terminal(monkeypatch, "hello\n")

    def not_our_terminal(fd):
        raise OSError(25, "Inappropriate ioctl for device")

    monkeypatch.setattr(M.os, "tcgetpgrp", not_our_terminal)
    assert M.osdep.in_terminal_foreground() is True
    assert M.read_terminal_line(q, 0) is True


def test_without_job_control_the_check_is_skipped(monkeypatch):
    """`os.tcgetpgrp` 가 없는 플랫폼(Windows) — 판정을 건너뛰고 종전대로."""
    q, _ = _terminal(monkeypatch, "hello\n")
    monkeypatch.delattr(M.os, "tcgetpgrp")
    assert M.osdep.in_terminal_foreground() is True
    assert M.read_terminal_line(q, 0) is True
