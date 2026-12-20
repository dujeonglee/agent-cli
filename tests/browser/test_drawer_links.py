"""📁 서랍의 🔗 항목 — 밖을 가리키는 링크·깨진 링크 (실브라우저, POSIX 심볼릭 링크)."""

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


def test_link_rows_cannot_be_selected(stack, page, link_ws):
    errors = _open_drawer(page, stack)
    assert page.is_disabled(_checkbox("out_link"))
    assert page.is_disabled(_checkbox("broken_link"))
    assert (
        page.locator('#dl-tree .dl-row[data-rel="out_link"] > .dl-toggle').inner_text()
        == ""
    )
    assert errors == []
