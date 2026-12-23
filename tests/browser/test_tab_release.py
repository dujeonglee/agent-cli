"""방 페이지의 스트림과 탭 (v10.191.0) — 다른 탭이 열릴 때 숨어 있는 탭은 스트림을 놓는다.

브라우저는 HTTP/1.1 에서 한 주소에 6개까지만 연결한다. 탭마다 스트림 하나를 잡으므로 같은 방을 6탭 열면 그 주소의
요청이 모두 멈췄다(제안서 PROP-tab-connections 의 M1). 숨김은 ``visibilityState`` 를 덮어쓰고 ``visibilitychange``
를 내어 흉내 낸다(실제 탭 전환은 헤드리스에서 재지 못한다).

스트림이 끊겼다 다시 붙는 것은 이 시험 안의 TCP 중계기로 만든다 — 중계기를 거쳐 연 페이지의 연결을 모두 끊으면
EventSource 가 스스로 다시 붙는다(M2).
"""

from __future__ import annotations

import socket
import threading

from tests.browser.test_channel_jump import _wait

HIDE = """(hidden) => {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => (hidden ? "hidden" : "visible"),
  });
  document.dispatchEvent(new Event("visibilitychange"));
}"""
HEALTH = """async () => {
  const c = new AbortController();
  const id = setTimeout(() => c.abort(), 4000);
  try { const r = await fetch("api/health", {signal: c.signal}); clearTimeout(id); return r.status; }
  catch (e) { return "stalled"; }
}"""
CARDS = "() => document.querySelectorAll('#messages > .card').length"


class Relay:
    """``127.0.0.1:<port>`` → 방의 포트. ``cut()`` 은 지금 연결을 모두 끊는다(새 연결은 계속 받는다)."""

    def __init__(self, target: int) -> None:
        self.target = target
        self.lsock = socket.socket()
        self.lsock.bind(("127.0.0.1", 0))
        self.lsock.listen()
        self.port = self.lsock.getsockname()[1]
        self.conns: list[socket.socket] = []
        self.lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                c, _ = self.lsock.accept()
            except OSError:
                return
            u = socket.create_connection(("127.0.0.1", self.target))
            with self.lock:
                self.conns += [c, u]
            threading.Thread(target=self._pipe, args=(c, u), daemon=True).start()
            threading.Thread(target=self._pipe, args=(u, c), daemon=True).start()

    @staticmethod
    def _pipe(src: socket.socket, dst: socket.socket) -> None:
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.close()
                except OSError:
                    pass

    def cut(self) -> None:
        with self.lock:
            conns, self.conns = self.conns, []
        for s in conns:
            try:
                s.shutdown(socket.SHUT_RDWR)
                s.close()
            except OSError:
                pass

    def close(self) -> None:
        self.lsock.close()
        self.cut()


def _loads(page) -> dict:
    n = {"loads": 0}
    page.on("load", lambda: n.__setitem__("loads", n["loads"] + 1))
    return n


def test_one_tab_hidden_and_shown_keeps_its_page_and_draft(stack, page):
    stack.emit_ready()
    stack.renderer.final("answer", 1)
    n = _loads(page)
    page.goto(stack.url)
    assert _wait(lambda: page.evaluate(CARDS) >= 1)
    page.fill("#input", "draft")
    page.evaluate(HIDE, True)
    page.wait_for_timeout(500)
    page.evaluate(HIDE, False)
    page.wait_for_timeout(1000)
    assert n["loads"] == 1  # 다른 탭이 열리지 않았으니 놓지 않았고 새로 그리지 않았다
    assert page.input_value("#input") == "draft"
    assert page.evaluate(HEALTH) == 200


def test_a_reconnected_stream_redraws_once_like_this_now(stack, page):
    stack.emit_ready()
    stack.renderer.final("answer", 1)
    relay = Relay(int(stack.base.rsplit(":", 1)[1]))
    try:
        page.goto(f"http://127.0.0.1:{relay.port}/?token={stack.token}")
        assert _wait(lambda: page.evaluate(CARDS) >= 1)
        before = page.evaluate(CARDS)
        page.fill("#input", "draft")
        relay.cut()
        assert _wait(lambda: page.evaluate(CARDS) > before, timeout=12)
        assert (
            page.evaluate(CARDS) == 2 * before
        )  # 기록 전체를 지금 화면 뒤에 덧그린다(F1)
    finally:
        relay.close()
