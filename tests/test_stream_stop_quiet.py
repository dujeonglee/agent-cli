"""응답 머리는 왔고 본문이 조용한 흐름(프리필)에서의 정지·유휴 끊기.

모델 흐름은 읽는 스레드가 `iter_lines` 로 읽고, 메인은 `interruptible_lines` 에서 쪼개 기다리다 정지(■·Ctrl+C·끝내라)나
유휴 시한을 보면 응답을 닫는다. 본문이 한 바이트도 오지 않는 동안 읽는 스레드는 소켓 읽기에 막혀 응답의 읽기 잠금을
쥐고 있다. 실제 서버에 붙여 정지·유휴 뒤 호출이 언제 돌아오는지 본다.
"""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from agent_cli.providers.http import interruptible_lines

#: 정지·유휴가 선 뒤 돌아오기를 기다리는 시간
WAIT_S = 1.0


class _QuietBody(BaseHTTPRequestHandler):
    """머리를 보내고 본문은 보내지 않는다 — 시험이 끝날 때 끝 chunk 를 보내 읽는 스레드를 풀어 준다."""

    protocol_version = "HTTP/1.1"
    release = threading.Event()

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.release.wait(10)
        try:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except OSError:
            pass
        self.close_connection = True


@pytest.fixture
def quiet_stream():
    _QuietBody.release = threading.Event()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _QuietBody)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    r = requests.get(
        f"http://127.0.0.1:{srv.server_address[1]}/", stream=True, timeout=(5, 5)
    )
    yield r
    _QuietBody.release.set()
    srv.shutdown()
    srv.server_close()


def _consume(fn) -> tuple[threading.Thread, dict]:
    out: dict = {}

    def run():
        try:
            fn()
            out["result"] = "returned"
        except Exception as e:
            out["result"] = type(e).__name__

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, out


def test_a_stop_during_a_quiet_body_waits_for_the_first_byte(quiet_stream):
    """지금 값: 정지가 서도 첫 본문 바이트(여기서는 시험이 풀어 줄 때)까지 돌아오지 않는다."""
    stop = threading.Event()
    th, out = _consume(
        lambda: list(interruptible_lines(quiet_stream, stop.is_set, poll_interval=0.05))
    )
    time.sleep(0.2)
    stop.set()
    th.join(WAIT_S)
    assert th.is_alive(), out


def test_an_idle_timeout_during_a_quiet_body_waits_for_the_first_byte(quiet_stream):
    """지금 값: 유휴 시한이 차도 응답을 닫지 못해 돌아오지 않는다."""
    th, out = _consume(
        lambda: list(
            interruptible_lines(
                quiet_stream,
                None,
                poll_interval=0.05,
                idle_threshold=0.2,
                max_idle_ticks=1,
            )
        )
    )
    th.join(0.2 + WAIT_S)
    assert th.is_alive(), out
