"""Windows 의 터미널 입력 (Windows 3단계 차례 3-5) — Windows 에서만 돈다.

콘솔에는 "한 줄이 다 찼는가" 를 묻는 길이 없어 `stdin_ready` 는 키가 눌렸는가(`msvcrt.kbhit`)를 시한까지 짧게
되풀이해 묻는다. `in_terminal_foreground` 는 언제나 참(작업 제어 없음). `drop_typeahead` 는 콘솔 입력 버퍼를 비우고,
콘솔이 아니면 `OSError`. 진짜 콘솔에서의 줄 입력·에코·IME 는 여기서 못 본다(3-9 손 점검).
"""

from __future__ import annotations

import os
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 구현")


@pytest.fixture
def win():
    from agent_cli.osdep import windows

    return windows


def test_no_key_within_the_timeout_is_false(win, monkeypatch):
    monkeypatch.setattr(win.msvcrt, "kbhit", lambda: False)
    t0 = time.monotonic()
    assert win.stdin_ready(0.2) is False
    took = time.monotonic() - t0
    assert 0.2 <= took < 0.6


def test_a_zero_timeout_asks_once(win, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(win.msvcrt, "kbhit", lambda: calls.append(1) or False)
    assert win.stdin_ready(0) is False
    assert calls == [1]


def test_a_key_already_pressed_is_true_at_once(win, monkeypatch):
    monkeypatch.setattr(win.msvcrt, "kbhit", lambda: True)
    t0 = time.monotonic()
    assert win.stdin_ready(5) is True
    assert time.monotonic() - t0 < 0.1


def test_a_key_pressed_during_the_wait_is_true(win, monkeypatch):
    answers = iter([False, False, True])
    monkeypatch.setattr(win.msvcrt, "kbhit", lambda: next(answers))
    assert win.stdin_ready(5) is True


def test_the_process_is_always_in_the_foreground(win):
    assert win.in_terminal_foreground() is True


def test_dropping_typeahead_on_a_pipe_is_an_oserror(win):
    r, w = os.pipe()
    try:
        with pytest.raises(OSError):
            win.drop_typeahead(r)
    finally:
        os.close(r)
        os.close(w)


def test_a_piped_stdin_is_not_read(monkeypatch):
    """표준입력이 파이프면 읽지 않는다(`isatty` 가 거짓 — `stdin_ready` 에 닿지 않는다)."""
    import agent_cli.main as M

    r, w = os.pipe()
    try:
        with os.fdopen(r, encoding="utf-8") as pipe:
            monkeypatch.setattr(M.sys, "stdin", pipe)
            assert M.read_terminal_line(None, 0.1) is None
    finally:
        os.close(w)
