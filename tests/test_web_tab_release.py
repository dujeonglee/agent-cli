"""방 페이지의 스트림과 탭 — 규칙 하나 (v10.191.0). 동작은 실브라우저 시험(tests/browser/test_tab_release.py)이 본다.

- R1 탭이 열리면 같은 주소의 다른 탭에 ``{type: "open"}`` 을 알리고, 그때 숨어 있던 탭은 스트림을 닫는다. 놓은 탭은
  다시 보일 때 새로 그린다.
- R2 스트림이 다시 열리면 새로 그린다(``redraw`` 하나).
- R3 새로 그리기 전 입력창 글을 sessionStorage 에 넣고, 뜰 때 꺼내며 지운다.
세지 않는다 — 상한·경고·샘플링은 없다. ``ping`` → ``pong``(path)은 보드의 "이 글의 탭이 이미 있나" 를 위해 남는다.
"""

from __future__ import annotations

from tests.web_static import js_fn_body, js_text


def test_a_new_tab_tells_others_and_a_hidden_tab_lets_go():
    js = js_text("presence")
    assert 'ch.postMessage({ type: "open" })' in js
    assert 'd.type === "open" && document.visibilityState === "hidden"' in js
    assert "es.close();" in js
    assert 'released && document.visibilityState === "visible") redraw()' in js
    assert '"pong"' in js and "location.pathname" in js


def test_a_reopened_stream_redraws_and_the_draft_survives():
    js = js_text("sse")
    onopen = js[js.index("es.onopen") : js.index("es.onerror")]
    assert "if (sseConnected) {" in onopen and "redraw();" in onopen
    body = js_fn_body(js, "redraw")
    assert "sessionStorage.setItem(DRAFT_KEY, $input.value)" in body
    assert "location.reload()" in body
    assert "sessionStorage.removeItem(DRAFT_KEY)" in js


def test_nothing_counts_tabs():
    js = js_text("presence")
    for word in ("count", "MAX", "limit", "setTimeout"):
        assert word not in js, word
