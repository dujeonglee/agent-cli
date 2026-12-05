"""``browser`` tool against a real headless browser (opt-in: AGENT_CLI_BROWSER_TESTS=1).

Three local pages the unit layer cannot exercise: a table drawn by JavaScript
after a delay, a section revealed by a button, and a form with a dropdown.
Served from a thread-local ``http.server`` so the tool's http(s)-only rule holds.
"""

from __future__ import annotations

import http.server
import socket
import threading
import time

import pytest

from agent_cli import browser as B
from agent_cli import media

pytestmark = pytest.mark.browser

PAGES = {
    "/shop.html": """<!doctype html><title>Gadget Shop</title><h1>Gadget Shop</h1><div id=l>Loading…</div>
<script>setTimeout(()=>{document.getElementById('l').innerHTML='<table><tr><th>Item</th><th>Price</th></tr>'
+'<tr><td><a href="item.html">Aurora Lamp</a></td><td>$39.50</td></tr></table>'},300)</script>""",
    "/item.html": """<!doctype html><title>Item</title><h1>Aurora Lamp</h1><button id=b>Show specifications</button>
<div id=s hidden></div><script>b.onclick=()=>{s.hidden=false;s.innerHTML='<p>SKU: AL-4471</p>'}</script>""",
    "/search.html": """<!doctype html><title>Library</title><form id=f><label>Title <input id=q></label>
<label>Branch <select id=b><option value=all>All</option><option value=river>Riverside</option></select></label>
<button>Search</button></form><div id=r></div><script>f.onsubmit=e=>{e.preventDefault();
r.textContent=q.value+' @ '+b.value+' → Shelf R-03'}</script>""",
    # v10.106.0: 키 입력은 변수만 바꾸고 rAF 루프가 글을 그린다 (캔버스 게임의 HUD 모양).
    # 매 프레임 그린다 (v10.106.1) — 네 프레임 판은 느린 CI 에서 정착 안에 안 들어왔다.
    "/raf.html": """<!doctype html><title>Floors</title><canvas width=40 height=40></canvas>
<p id=h>Floor 1</p><script>let floor=1;addEventListener('keydown',e=>{if(e.key==='r')floor++});
(function loop(){h.textContent='Floor '+floor;requestAnimationFrame(loop)})()</script>""",
    "/challenge.html": """<!doctype html><title>Just a moment…</title><p>Unfortunately, bots use this site too.
Please complete the following challenge to confirm you are human.</p><input type=checkbox id=c><label for=c>I am not a robot</label>""",
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # http.server API name
        body = PAGES.get(self.path.split("?")[0])
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((body or "").encode())

    def log_message(self, *a):  # quiet
        pass


@pytest.fixture(scope="module")
def site():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


@pytest.fixture
def session():
    pytest.importorskip("playwright.sync_api")
    s = B.BrowserSession(
        knobs={"enabled": True, "hosts": ("127.0.0.1",), "executable": ""}
    )
    yield s
    s.close()


def _ref(s, role, name):
    return next(k for k, r in s._refs.items() if r.role == role and r.name == name)


def test_delayed_table_link_and_revealed_section(session, site):
    s = session
    out = s.open(f"{site}/shop.html")
    assert out.startswith(f"[page] {site}/shop.html — Gadget Shop")
    time.sleep(0.6)
    out = s.snapshot()
    assert '- link "Aurora Lamp" [ref=' in out and 'cell "$39.50"' in out
    out = s.click(_ref(s, "link", "Aurora Lamp"))
    assert (
        out.startswith('clicked link "Aurora Lamp" — page changed')
        and "/item.html" in out
    )
    out = s.click(_ref(s, "button", "Show specifications"))
    # v10.106.0: 펼친 영역은 같은 페이지의 트리 변화 — 결과에 실린다
    assert out.startswith(
        'clicked button "Show specifications" — same page, changed in place\n[page]'
    )
    assert "SKU: AL-4471" in s.text()
    assert "SKU: AL-4471" in s.find(text="SKU")


def test_form_type_select_submit(session, site):
    s = session
    s.open(f"{site}/search.html")
    s.type(_ref(s, "textbox", "Title"), "glass")
    s.select(_ref(s, "combobox", "Branch"), "Riverside")
    out = s.click(_ref(s, "button", "Search"))
    assert out.startswith('clicked button "Search" — same page, changed in place')
    assert "glass @ river → Shelf R-03" in s.text()


def test_challenge_page_is_blocked_when_headless_is_pinned(site):
    """사람 확인 페이지: ``AGENT_CLI_BROWSER_HEADLESS=1`` 이면 창 없이 ``[blocked]``,
    조작은 거부 (auto 의 창 띄우기는 화면이 필요해 여기서 안 돈다)."""
    pytest.importorskip("playwright.sync_api")
    s = B.BrowserSession(
        knobs={
            "enabled": True,
            "hosts": ("127.0.0.1",),
            "executable": "",
            "headless": "1",
        }
    )
    try:
        out = s.open(f"{site}/challenge.html")
        assert out.startswith(f"[blocked] {site}/challenge.html — bot challenge (")
        assert "AGENT_CLI_BROWSER_HEADLESS=1" in out and not s.visible
        with pytest.raises(B.BrowserError, match="human-verification challenge"):
            s.press("Enter")
        assert "I am not a robot" in s.text()  # reading is still allowed
    finally:
        s.close()


def test_host_rule_and_engine_label(session, site):
    s = session
    with pytest.raises(B.BrowserError, match="AGENT_CLI_BROWSER_HOSTS"):
        s.open("http://example.com/")
    s.open(f"{site}/item.html")
    assert s.engine in ("chrome", "chromium")


def test_open_recovers_after_the_page_is_closed(session, site):
    """실제 브라우저: 페이지(컨텍스트)가 닫힌 뒤 ``open`` 은 새로 띄워 이어 간다 —
    종전엔 ``TargetClosedError`` 가 반복됐다 (v10.41.1)."""
    s = session
    s.open(f"{site}/item.html")
    s._call(lambda: s._page.context.close())  # 사용자가 창을 닫은 것과 같다
    with pytest.raises(B.BrowserError, match="window was closed"):
        s.snapshot()
    out = s.open(f"{site}/item.html")
    assert (
        out.startswith(f"[page] {site}/item.html")
        and "[browser] the previous window was closed" in out
    )
    assert "[browser]" not in s.snapshot()


def test_screenshot_writes_a_real_png(session, site, tmp_path):
    """v10.61.0 — 실브라우저의 `page.screenshot` 이 우리 경로로 PNG 를 쓴다."""
    from agent_cli import images as _images

    session.open(f"{site}/item.html")
    dest = tmp_path / "shot.png"
    head = session.screenshot(str(dest))
    assert head.startswith("[screenshot of ")
    assert _images.sniff_file(dest) == "image/png"
    ref = media.make_ref(dest)
    assert ref.width > 100 and ref.height > 100
    full = tmp_path / "full.png"
    assert "(full page)" in session.screenshot(str(full), full_page=True)
    assert _images.sniff_file(full) == "image/png"


def test_action_without_effect_reports_unchanged_tree(session, site):
    """v10.106.0: 실 Chromium 에서도 아무것도 바꾸지 않는 조작은 "unchanged" —
    ref 번호가 새로 찍혀도 비교에 끼지 않는다."""
    s = session
    s.open(f"{site}/search.html")
    out = s.press("Shift")
    assert "the accessibility tree is unchanged" in out, out


def test_frame_loop_update_is_reported_as_changed(session, site):
    """v10.106.0: rAF 루프로 그려지는 변화도 그 조작의 결과로 잡힌다 — 실브라우저 스모크.

    역할 분담 (v10.106.1): 이 테스트는 "실 Chromium 에서도 다음 프레임에 그려진
    변화가 결과에 실린다" 만 본다(매 프레임 갱신 페이지). 결함 재현 — 정착 없이
    읽으면 늦은 갱신을 놓친다 — 은 FakePage 의 ``mutates_late`` 유닛 테스트
    (tests/test_browser_tool.py ``test_late_change_is_caught_by_the_one_retry``)가
    결정적으로 맡는다. 네 프레임마다 그리는 판은 로컬 macOS 에서 옛 코드 5/5 실패를
    보였지만 CI(Linux 헤드리스)는 프레임 속도를 믿을 수 없어 새 코드도 놓쳤다."""
    s = session
    out = s.open(f"{site}/raf.html")
    assert "Floor 1" in out
    out = s.press("r")
    assert out.startswith("pressed r — same page, changed in place"), out
    assert "Floor 2" in out
    out = s.press("Shift")
    assert "the accessibility tree is unchanged" in out, out
