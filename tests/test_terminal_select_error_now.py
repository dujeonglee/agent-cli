"""표준입력을 고를 수 없으면 읽지 않는다 — 지금 값 고정 (osdep 1단계 이음매 5, 조사 N5-1).

`select` 가 표준입력에 `OSError`(Windows 에서 소켓이 아닌 fd 가 그렇다)·`ValueError`(닫힌 파일)를 던지면
`read_terminal_line` 은 None(읽지 않음)을 돌려주고 main 앞에 아무것도 넣지 않는다. 친 줄은 그대로 남는다.
"""

from __future__ import annotations

import io
import os
import select

import pytest

import agent_cli.main as M
from agent_cli.main_input import MainInput


class _Tty(io.StringIO):
    def isatty(self):
        return True

    def fileno(self):
        return 0


@pytest.mark.parametrize(
    "error", [OSError(10038, "not a socket"), ValueError("closed")]
)
def test_a_stdin_that_cannot_be_selected_is_not_read(monkeypatch, error):
    stdin = _Tty("hello\n")
    monkeypatch.setattr(M.sys, "stdin", stdin)
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: 7, raising=False)
    monkeypatch.setattr(os, "getpgrp", lambda: 7)

    def cannot_select(r, w, x, t):
        raise error

    monkeypatch.setattr(select, "select", cannot_select)
    q = MainInput()
    assert M.read_terminal_line(q, 0) is None
    assert q.snapshot() == [] and stdin.read() == "hello\n"


def test_nothing_typed_within_the_timeout_is_false_and_reads_nothing(monkeypatch):
    """시한 안에 읽을 것이 없으면(select 가 빈 결과) False — 표준입력을 읽지 않고 main 앞에도 넣지 않는다."""
    stdin = _Tty("hello\n")
    monkeypatch.setattr(M.sys, "stdin", stdin)
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: 7, raising=False)
    monkeypatch.setattr(os, "getpgrp", lambda: 7)
    monkeypatch.setattr(select, "select", lambda r, w, x, t: ([], [], []))
    q = MainInput()
    assert M.read_terminal_line(q, 0) is False
    assert q.snapshot() == [] and stdin.read() == "hello\n"
