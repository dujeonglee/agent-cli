"""방 페이지의 스트림과 탭 — 규칙 하나 (v10.192.0). 동작은 실브라우저 시험(tests/browser/test_tab_release.py)이 본다.

- R1 한 주소의 방 스트림은 4개까지. 방 탭은 뜰 때 누가 잡고 있나 묻고(``who`` → ``held``), 넘는 만큼 가장 오래 안 본
  숨은 탭에게 놓으라고 한다(``release``). 놓은 탭은 다시 보일 때 새로 그린다.
- R2 스트림이 다시 열리면 새로 그린다(``redraw`` 하나).
- R3 새로 그리기 전 쓰던 글을 자리(채널·항목 번호)와 함께 sessionStorage 에 넣고, 스냅샷이 다 온 뒤 꺼내며 지운다.
보드를 위해 남는 것: 뜰 때의 ``open``(숨은 보드 탭이 듣고 놓는다)과 ``ping`` → ``pong``(path, "이 글의 탭이 이미 있나").
"""

from __future__ import annotations

from tests.web_static import js_fn_body, js_text, module_order


def test_a_starting_tab_asks_who_holds_and_tells_the_hidden_ones_over_the_limit():
    js = js_text("presence")
    assert "const LIMIT = 4;" in js
    assert 'ch.postMessage({ type: "who", nonce: me })' in js
    assert 'd.type === "who" && !released' in js  # 놓은 탭은 답하지 않는다
    assert 'd.type === "release" && d.id === me && hidden' in js
    assert "es.close();" in js
    assert 'released && document.visibilityState === "visible") redraw()' in js


def test_the_board_still_hears_open_and_gets_its_pong():
    js = js_text("presence")
    assert 'ch.postMessage({ type: "open" })' in js
    assert 'd.type === "open"' not in js  # 방 탭은 듣고 놓지 않는다
    assert '"pong"' in js and "location.pathname" in js


def test_a_reopened_stream_redraws_and_drafts_survive_with_their_place():
    js = js_text("redraw")
    sse = js_text("sse")
    onopen = sse[sse.index("es.onopen") : sse.index("es.onerror")]
    assert "if (sseConnected) document.dispatchEvent" in onopen
    assert 'document.addEventListener("agentcli:reopened", redraw)' in js
    body = js_fn_body(js, "redraw")
    assert "channel: ovActiveChannel, text: $input.value, answers: answers" in body
    assert "location.reload()" in body
    assert "sessionStorage.removeItem(DRAFTS_KEY)" in js_fn_body(js, "restoreDrafts")
    assert "restoreDrafts();" in js[js.index('es.addEventListener("snapshot_end"') :]


def test_only_redraw_touches_the_storage():
    for name in module_order():
        assert ("sessionStorage" in js_text(name)) == (name == "redraw"), name
