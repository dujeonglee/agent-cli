"""뒤에서 도는 `run` 과 터미널 읽기 (묶음 F-2, REPRO-bundle-f §3) — 세션 동안 표준입력을 읽는 곳(`read_terminal_line`).

작업 제어 셸에서 `agent-cli run … &` 로 뒤에 돌리면 그 프로세스는 터미널의 전경 프로세스 그룹이 아니다. 그때 `readline` 은
커널이 SIGTTIN 으로 프로세스를 세운다. 전경인가는 `os.tcgetpgrp`·`os.getpgrp` 로만 본다 — 여기서는 둘을 갈아 끼운다(결정적).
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
    monkeypatch.setattr(M.select, "select", lambda r, w, x, t: (r, [], []))
    return MainInput(), stdin


def test_a_background_run_does_not_read_the_terminal(monkeypatch):
    """지금: 뒤에서 도는(전경 그룹이 아닌) 프로세스도 친 줄을 읽는다 — 진짜 터미널이면 그 `readline` 에서 SIGTTIN 으로 선다."""
    q, stdin = _terminal(monkeypatch, "echo hi\n")
    monkeypatch.setattr(M.os, "tcgetpgrp", lambda fd: 111)
    monkeypatch.setattr(M.os, "getpgrp", lambda: 222)
    assert M.read_terminal_line(q, 0) is True
    assert stdin.read() == ""
