"""`osdep.unblock_socket_read` — 다른 스레드가 소켓 읽기에 막혀 있을 때 그것을 푼다 (모든 OS).

모델 흐름의 정지·유휴 끊기(`providers.http._abort`)가 응답을 닫기 전에 부른다. 맨 소켓의 ``recv`` 와, ``http.client``
처럼 ``makefile("rb")`` 로 읽는 경우 둘 다 본다 — 풀린 읽기는 빈 읽기나 ``OSError`` 로 돌아오고(OS 마다 다르다), 그 뒤
파일 객체의 닫기가 곧 끝난다. 기다림은 상한 있는 ``join`` 이다.
"""

from __future__ import annotations

import socket
import threading

import pytest

from agent_cli import osdep

LIMIT_S = 3.0


def _blocked(read) -> tuple[threading.Thread, dict]:
    out: dict = {}

    def run():
        try:
            out["data"] = read()
        except OSError as e:
            out["error"] = type(e).__name__

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, out


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield a, b
    for s in (a, b):
        s.close()


def test_a_blocked_recv_is_released(pair):
    a, _b = pair
    th, out = _blocked(lambda: a.recv(1))
    th.join(0.3)
    assert th.is_alive()  # 아무것도 오지 않아 막혀 있다
    osdep.unblock_socket_read(a)
    th.join(LIMIT_S)
    assert not th.is_alive()
    assert out.get("data") == b"" or "error" in out


def test_a_blocked_buffered_read_is_released_and_the_file_closes(pair):
    a, _b = pair
    f = a.makefile("rb")
    th, out = _blocked(lambda: f.read(1))
    th.join(0.3)
    assert th.is_alive()
    osdep.unblock_socket_read(a)
    th.join(LIMIT_S)
    assert not th.is_alive()
    assert out.get("data") == b"" or "error" in out
    closer = threading.Thread(target=f.close, daemon=True)
    closer.start()
    closer.join(LIMIT_S)
    assert not closer.is_alive()  # 읽는 스레드가 잠금을 놓아 닫기가 곧 끝난다
