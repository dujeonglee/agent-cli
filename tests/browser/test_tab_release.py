"""방 페이지의 스트림과 탭 (v10.192.0) — 방 스트림은 4개까지, 넘으면 가장 오래 안 본 숨은 탭이 놓는다.

브라우저는 HTTP/1.1 에서 한 주소에 6개까지만 연결한다. 탭마다 스트림 하나를 잡으므로 같은 방을 6탭 열면 그 주소의
요청이 모두 멈췄다(제안서 PROP-tab-connections 의 M1). 숨김은 ``visibilityState`` 를 덮어쓰고 ``visibilitychange``
를 내어 흉내 낸다(실제 탭 전환은 헤드리스에서 재지 못한다).

스트림이 끊겼다 다시 붙는 것은 이 시험 안의 TCP 중계기로 만든다 — 중계기를 거쳐 연 페이지의 연결을 모두 끊으면
EventSource 가 스스로 다시 붙는다(M2).
"""

from __future__ import annotations

import socket
import threading

import pytest

from tests.browser.test_channel_jump import _wait
from tests.browser.test_tray_answers import AGT, PEER, _publish, _row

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
# 페이지가 연 EventSource 를 붙들어 둔다 — 그 탭이 스트림을 놓았는지(닫았는지) 본다
KEEP_ES = """(() => {
  const Real = window.EventSource;
  window.EventSource = class extends Real {
    constructor(url) { super(url); window.__es = this; }
  };
})()"""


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


def _loaded(page, n: dict, times: int) -> bool:
    """페이지가 ``times`` 번 떴나 — 기다리는 동안 Playwright 를 돌려 ``load`` 알림이 닿게 한다."""
    page.wait_for_timeout(50)
    return n["loads"] == times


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


def test_a_reconnected_stream_redraws_the_page_and_keeps_the_draft(stack, page):
    stack.emit_ready()
    stack.renderer.final("answer", 1)
    relay = Relay(int(stack.base.rsplit(":", 1)[1]))
    try:
        n = _loads(page)
        page.goto(f"http://127.0.0.1:{relay.port}/?token={stack.token}")
        assert _wait(lambda: page.evaluate(CARDS) >= 1)
        before = page.evaluate(CARDS)
        page.fill("#input", "draft")
        relay.cut()
        assert _wait(
            lambda: _loaded(page, n, 2), timeout=12
        )  # 다시 열린 스트림 → 새로 그렸다
        assert _wait(lambda: page.evaluate(CARDS) == before)
        page.wait_for_timeout(500)
        assert page.evaluate(CARDS) == before  # 덧그리지 않는다
        assert page.input_value("#input") == "draft"
    finally:
        relay.close()


def _open_channel(page, key: str) -> None:
    page.click(f".ov-ch[data-key='{key}']")
    assert _wait(lambda: _channel(page) == key)


def _channel(page) -> str:
    return page.get_attribute(".ov-ch.on", "data-key")


def _answer(page, qid: str):
    return page.locator(f'#ask-tray .ask-item[data-qid="{qid}"] .ask-answer')


def _cut_and_redrawn(stack, page, n: dict, between=lambda: None) -> None:
    """서버 쪽에서 스트림을 끊는다 — 약 3초 뒤 다시 붙어 새로 그린다. ``between`` 은 끊긴 사이에 일어난 일."""
    before = n["loads"]
    for c in list(stack.renderer.hub._connections):
        stack.renderer.hub.unregister(c)
    between()
    assert _wait(lambda: _loaded(page, n, before + 1), timeout=12)
    page.wait_for_function("() => !document.body.classList.contains('loading')")


def test_drafts_come_back_to_their_channel_and_their_question(stack, page):
    stack.emit_ready()
    _publish(stack, [_row(AGT, [("q-1", "which file?"), ("q-2", "which branch?")])])
    n = _loads(page)
    page.goto(stack.url)
    _open_channel(page, AGT)
    page.fill("#input", "for the agent")
    _answer(page, "q-1").fill("one")
    _answer(page, "q-2").fill("two")

    # 끊긴 사이 q-1 이 닫히고 q-3 이 열렸다
    def between():
        _publish(stack, [_row(AGT, [("q-2", "which branch?"), ("q-3", "new")])])

    _cut_and_redrawn(stack, page, n, between)
    assert _channel(page) == AGT
    assert page.input_value("#input") == "for the agent"
    assert _answer(page, "q-2").input_value() == "two"
    assert _answer(page, "q-3").input_value() == ""
    assert _answer(page, "q-1").count() == 0
    assert page.evaluate("() => sessionStorage.length") == 0  # 꺼내며 지웠다


def test_a_draft_for_an_agent_that_is_gone_stays_in_mains_input(stack, page):
    stack.emit_ready()
    _publish(stack, [_row(AGT, []), _row(PEER, [])])
    n = _loads(page)
    page.goto(stack.url)
    _open_channel(page, AGT)
    page.fill("#input", "for the agent")
    _cut_and_redrawn(stack, page, n, lambda: _publish(stack, [_row(PEER, [])]))
    assert _channel(page) == "main"
    assert page.input_value("#input") == "for the agent"


def test_a_second_cut_before_the_page_is_drawn_keeps_the_draft(stack, page):
    """새로 그리는 도중(스냅샷이 다 오기 전)에 또 끊겨 한 번 더 새로 그려도 글은 남는다."""
    stack.emit_ready()
    streams = {"n": 0}

    def half(route) -> None:
        streams["n"] += 1
        if streams["n"] in (2, 3, 4):  # 스냅샷이 끝나지 않고 끊기는 스트림
            route.fulfill(
                status=200, content_type="text/event-stream", body="retry: 200\n\n"
            )
        else:
            route.continue_()

    page.route("**/api/stream", half)
    n = _loads(page)
    page.goto(stack.url)
    page.wait_for_function("() => !document.body.classList.contains('loading')")
    page.fill("#input", "draft")
    for c in list(stack.renderer.hub._connections):
        stack.renderer.hub.unregister(c)
    assert _wait(lambda: _loaded(page, n, 3), timeout=15)  # 두 번 새로 그렸다
    page.wait_for_function("() => !document.body.classList.contains('loading')")
    assert page.input_value("#input") == "draft"


def test_a_browser_that_blocks_storage_still_opens_and_redraws(stack, page):
    """저장소가 막힌 브라우저 — 읽기만 해도 예외다. 글은 못 지켜도 페이지는 뜨고, 다시 붙으면 새로 그린다."""
    stack.emit_ready()
    stack.renderer.final("answer", 1)
    page.add_init_script(
        "Object.defineProperty(window, 'sessionStorage', "
        "{get() { throw new DOMException('denied', 'SecurityError'); }});"
    )
    relay = Relay(int(stack.base.rsplit(":", 1)[1]))
    try:
        n = _loads(page)
        page.goto(f"http://127.0.0.1:{relay.port}/?token={stack.token}")
        assert _wait(lambda: page.evaluate(CARDS) >= 1)
        before = page.evaluate(CARDS)
        page.fill("#input", "draft")
        relay.cut()
        assert _wait(lambda: _loaded(page, n, 2), timeout=12)
        assert _wait(lambda: page.evaluate(CARDS) == before)
    finally:
        relay.close()


class Tabs:
    """한 브라우저의 방 탭들 — 여는 탭·보는 탭 하나만 보이고 나머지는 숨는다."""

    def __init__(self, stack, browser) -> None:
        self.stack = stack
        self.ctx = browser.new_context()
        self.ctx.add_init_script(KEEP_ES)
        self.pages: list = []
        self.loads: list[dict] = []

    def _new(self, wait_until: str) -> None:
        page = self.ctx.new_page()
        self.pages.append(page)
        self.loads.append(_loads(page))
        page.goto(self.stack.url, wait_until=wait_until, timeout=6000)

    def open(self) -> None:
        self.hide_all()
        self._new("load")
        self.settle()

    def show(self, i: int) -> None:
        self.hide_all(but=i)
        self.pages[i].evaluate(HIDE, False)
        self.settle()

    def hide_all(self, but: int | None = None) -> None:
        for i, page in enumerate(self.pages):
            if i != but:
                page.evaluate(HIDE, True)

    def settle(self) -> None:
        """묻고 답하고 놓고(또는 새로 그리고) 서버가 끊김을 알 때까지."""
        self.pages[-1].wait_for_timeout(700)

    def holding(self) -> list[int]:
        """스트림을 잡고 있는 탭의 번호."""
        return [
            i
            for i, page in enumerate(self.pages)
            if page.evaluate("() => window.__es.readyState !== 2")
        ]

    def drawn(self) -> list[int]:
        return [n["loads"] for n in self.loads]

    def streams(self) -> int:
        return self.pages[-1].evaluate(
            "async () => (await (await fetch('api/health')).json()).viewers"
        )


@pytest.fixture
def tabs(stack, browser):
    stack.emit_ready()
    t = Tabs(stack, browser)
    yield t
    t.ctx.close()


def test_going_back_and_forth_between_two_tabs(tabs):
    """한도를 넘지 않으면 아무도 놓지 않는다 — 오가도 새로 그리지 않는다(v10.192.0, 종전엔 오갈 때마다)."""
    tabs.open()
    tabs.open()
    assert tabs.holding() == [0, 1] and tabs.streams() == 2
    for i in (0, 1, 0):
        tabs.show(i)
    assert tabs.drawn() == [1, 1]
    assert tabs.holding() == [0, 1] and tabs.streams() == 2


def test_eight_tabs_opened_one_by_one_hold_four_streams(tabs):
    """다섯째부터는 가장 먼저 숨은 탭이 하나씩 놓는다 — 6번째 이후도 요청이 돌아온다."""
    held = []
    for _ in range(8):
        tabs.open()
        held.append(tabs.holding())
        assert tabs.pages[-1].evaluate(HEALTH) == 200
        assert tabs.streams() == len(held[-1])
    assert held == [
        [0],
        [0, 1],
        [0, 1, 2],
        [0, 1, 2, 3],
        [1, 2, 3, 4],
        [2, 3, 4, 5],
        [3, 4, 5, 6],
        [4, 5, 6, 7],
    ]
    assert tabs.drawn() == [1] * 8


def test_a_released_tab_is_redrawn_when_seen_and_the_least_recently_seen_lets_go(tabs):
    for _ in range(5):
        tabs.open()
    assert tabs.holding() == [1, 2, 3, 4]
    tabs.show(1)  # 붙어 있는 탭 — 그대로다. 이제 가장 오래 안 본 것은 2 다
    assert tabs.drawn() == [1] * 5
    tabs.show(0)  # 놓은 탭 — 이 탭만 새로 그린다
    assert tabs.drawn() == [2, 1, 1, 1, 1]
    assert tabs.holding() == [0, 1, 3, 4] and tabs.streams() == 4
    for i in (1, 3, 4, 0):
        tabs.show(i)
    assert tabs.drawn() == [2, 1, 1, 1, 1]


def test_a_repeated_hidden_event_does_not_make_a_tab_look_recently_seen(tabs):
    for _ in range(4):
        tabs.open()
    tabs.pages[0].evaluate(HIDE, True)  # 이미 숨어 있다 — 보인 적은 없다
    tabs.open()
    assert tabs.holding() == [1, 2, 3, 4]


def test_tabs_that_start_together_still_hold_four_streams(tabs):
    for _ in range(4):
        tabs.open()
    tabs.hide_all()
    for _ in range(3):
        tabs._new("commit")
    tabs.settle()
    assert tabs.holding() == [3, 4, 5, 6] and tabs.streams() == 4
    assert tabs.pages[-1].evaluate(HEALTH) == 200


def test_visible_tabs_never_let_go(tabs):
    """놓을 숨은 탭이 없으면 한도를 넘어도 그대로다."""
    for _ in range(5):
        tabs._new("load")
        tabs.settle()
    assert tabs.holding() == [0, 1, 2, 3, 4] and tabs.streams() == 5
    assert tabs.pages[-1].evaluate(HEALTH) == 200


def test_a_freezing_tab_lets_go_and_is_redrawn_when_it_resumes_in_view(tabs):
    """헤드리스 크롬은 탭을 얼리지 않는다 — 이벤트를 내어 우리 쪽 배선만 본다."""
    tabs.open()
    tabs.open()
    first = tabs.pages[0]
    first.evaluate("() => document.dispatchEvent(new Event('freeze'))")
    tabs.settle()
    assert tabs.holding() == [1] and tabs.streams() == 1
    first.evaluate("() => document.dispatchEvent(new Event('resume'))")
    tabs.settle()
    assert tabs.drawn() == [1, 1]  # 숨은 채 깨어났다 — 볼 때 그린다
    tabs.show(0)
    assert tabs.drawn() == [2, 1]
    assert tabs.holding() == [0, 1]


def test_a_tab_that_already_let_go_is_not_counted(tabs):
    for _ in range(4):
        tabs.open()
    tabs.pages[2].evaluate("() => document.dispatchEvent(new Event('freeze'))")
    tabs.settle()
    tabs.open()  # 잡고 있는 셋 + 나 = 4 — 아무도 더 놓지 않는다
    assert tabs.holding() == [0, 1, 3, 4] and tabs.streams() == 4
