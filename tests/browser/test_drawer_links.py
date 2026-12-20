"""📁 서랍의 🔗 항목 — 밖을 가리키는 링크·깨진 링크 (실브라우저, POSIX 심볼릭 링크).

🔗 는 펼칠 수 없지만 선택할 수 있다(v10.190.34). 선택해 지우면 링크만 지워진다(서버, v10.190.32). 다운로드에 섞이면
서버가 지금 규칙대로 거절한다(``path outside workspace``) — 서랍은 그 문구를 보인다.
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symbolic links")


@pytest.fixture
def link_ws(tmp_path, stack):
    w = (tmp_path / "ws").resolve()
    out = (tmp_path / "outside").resolve()
    w.mkdir()
    out.mkdir()
    (w / "a.txt").write_text("a\n")
    (out / "o.txt").write_text("o\n")
    os.symlink(out, w / "out_link")
    os.symlink(tmp_path / "nowhere", w / "broken_link")
    stack.server.workspace = w
    return w, out


def _open_drawer(page, stack):
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#ctx-head > .ctx-top", timeout=8000)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector('#dl-tree .dl-row[data-rel="out_link"]', timeout=8000)
    return errors


def _checkbox(rel):
    return f'#dl-tree .dl-row[data-rel="{rel}"] > input[type=checkbox]'


def test_link_rows_can_be_selected_and_deleted_as_links(stack, page, link_ws):
    w, out = link_ws
    errors = _open_drawer(page, stack)
    toggle = '#dl-tree .dl-row[data-rel="out_link"] > .dl-toggle'
    assert page.locator(toggle).inner_text() == ""  # 펼칠 수 없다
    page.check(_checkbox("out_link"))
    page.check(_checkbox("broken_link"))
    assert page.inner_text("#dl-count").startswith("2 ")
    page.once("dialog", lambda d: d.accept())
    page.click("#dl-delete")
    page.wait_for_function(
        "() => document.querySelector('#dl-msg').textContent.startsWith('✓')",
        timeout=8000,
    )
    assert page.inner_text("#dl-msg") == "✓ 2 deleted"
    assert not os.path.lexists(w / "out_link") and not os.path.lexists(
        w / "broken_link"
    )
    assert (out / "o.txt").exists() and (w / "a.txt").exists()
    assert errors == []


def test_download_with_a_link_selected_shows_the_refusal(stack, page, link_ws):
    errors = _open_drawer(page, stack)
    page.check(_checkbox("a.txt"))
    page.check(_checkbox("out_link"))
    page.click("#dl-download")
    page.wait_for_function(
        "() => document.querySelector('#dl-msg').textContent.startsWith('Failed')",
        timeout=8000,
    )
    assert page.inner_text("#dl-msg") == "Failed: path outside workspace"
    assert errors == []
