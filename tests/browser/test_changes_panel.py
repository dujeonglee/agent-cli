"""Δ Changes 패널 (v10.137.0 · 입구 v10.137.1) — 실브라우저 e2e.

입구 둘: 📁(`#files-btn`) 안의 숫자 배지(누르면 패널, 아이콘은 Workspace files 그대로)와
main 채널의 가장 최근 `complete` 카드 안의 한 줄 — v10.144.2 에 셋째, 📁 서랍 머리 아래 늘
서 있는 한 줄(바뀐 것 있음·0·추적 꺼짐). 패널 → 파일 diff → Clear(빈 상태·Undo
토스트, 파일 그대로) → Undo → 복귀, 런 끝(main 은 `worker_state` 바쁨→한가, 그 밖은
`scope_end`) 뒤 갱신, 긴 diff 가 목록을 누르지 않음. v10.138.0: 고른 행을 다시 누르면 접힘(▸/▾),
📁 Workspace files 트리의 변경 표시(파일 M·A, 폴더 ●) — 글자를 누르면 그 파일 diff.
v10.138.2: 🔗 링크 행 글자·하위 저장소 폴더 점. 저장소는 실제 git 스냅샷(runtime 이
세우는 것과 같은 `get_snapshot(create=True)`)이다.
"""

from __future__ import annotations

import os
import subprocess
import threading

import pytest

from agent_cli.snapshot import (
    NESTED_START_PREFIX,
    get_snapshot,
    git_available,
    reset_snapshot,
)

pytestmark = pytest.mark.skipif(not git_available()[0], reason="git not installed")

# 배지에 보이는 숫자 — 숨겨져 있으면 ""
_BADGE_EXPR = (
    "(b => b.hidden ? '' : b.textContent)(document.querySelector('#changes-badge'))"
)
_BADGE = "() => " + _BADGE_EXPR
# 런 끝 줄의 상태 — 몇 개이고 어느 카드(최종답 본문)에 붙었는가
_LINES = """() => [...document.querySelectorAll('#messages .final-changes')].map(l => ({
    text: l.textContent,
    card: l.parentNode.querySelector(':scope > .final').textContent,
    prev: l.previousElementSibling.className,
}))"""


@pytest.fixture
def ws(tmp_path, stack):
    w = tmp_path / "ws"
    w.mkdir()
    (w / "inventory.py").write_text("def restock(item, qty):\n    return qty\n")
    (w / "old_orders.csv").write_text("a,b\n1,2\n")
    reset_snapshot()
    store = get_snapshot(w, create=True, session_id="sess-browser")
    assert store.enabled, store.reason
    stack.server.workspace = w.resolve()
    yield w
    reset_snapshot()


def _open(page, stack):
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#ctx-head > .ctx-top", timeout=8000)
    return errors


def _edit(w):
    (w / "inventory.py").write_text(
        "def restock(item, qty):\n    if qty <= 0:\n        raise ValueError\n    return qty\n"
    )
    (w / "old_orders.csv").unlink()
    (w / "tests").mkdir()
    (w / "tests" / "test_stock.py").write_text("x = 1\n")


def _drawers(page):
    return page.evaluate(
        """() => ({
            changes: document.querySelector('#changes-drawer').classList.contains('open'),
            files: document.querySelector('#download-drawer').classList.contains('open'),
        })"""
    )


def test_badge_panel_diff_clear_undo(stack, page, ws):
    _edit(ws)
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    tip = page.get_attribute("#changes-badge", "title")
    assert tip.startswith("3 files changed on disk since session start · ")
    assert tip.endswith(" — open Changes")
    assert "model" not in tip.lower()
    # 📁 의 원래 툴팁은 그대로
    assert (
        page.get_attribute("#files-btn", "title")
        == "Workspace files — download / upload"
    )
    # 상단 칩은 없다
    assert page.locator("#changes-chip").count() == 0

    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    assert _drawers(page) == {"changes": True, "files": False}
    rows = page.evaluate(
        """() => [...document.querySelectorAll('#changes-list .chg-row')].map(r =>
            [r.querySelector('.chg-st').textContent, r.querySelector('.chg-path').textContent,
             r.querySelector('.chg-n').textContent])"""
    )
    assert rows == [
        ["M", "inventory.py", "+2"],
        ["D", "old_orders.csv", "−2"],
        ["A", "tests/test_stock.py", "+1"],
    ]
    assert page.inner_text("#changes-since").startswith("since session start · ")

    page.click('.chg-row[data-path="inventory.py"]')
    page.wait_for_selector("#changes-diff:not([hidden]) .rich-green", timeout=8000)
    diff = page.inner_text("#changes-diff")
    assert "+    if qty <= 0:" in diff and "--- a/inventory.py" in diff

    before = (ws / "inventory.py").read_text()
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden])", timeout=8000)
    state = page.evaluate(
        """() => ({
            empty: document.querySelector('#changes-list .chg-empty').innerText,
            toast: document.querySelector('#changes-toast').innerText,
            since: document.querySelector('#changes-since').textContent,
            rows: document.querySelectorAll('#changes-list .chg-row').length,
            diffHidden: document.querySelector('#changes-diff').hidden,
            badgeHidden: document.querySelector('#changes-badge').hidden,
        })"""
    )
    assert state["rows"] == 0 and state["diffHidden"] is True
    assert state["empty"].startswith("No changes since ")
    assert (
        "Files on disk were not touched — only this list was reset." in state["empty"]
    )
    assert state["since"].endswith(" · cleared")
    assert "List cleared (3 files)." in state["toast"] and "Undo" in state["toast"]
    assert state["badgeHidden"] is True  # 0 이면 숨김
    assert (ws / "inventory.py").read_text() == before  # 파일은 그대로
    assert not (ws / "old_orders.csv").exists()

    page.click("#changes-toast .chg-undo")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    assert page.locator("#changes-list .chg-row").count() == 3
    assert page.inner_text("#changes-since").startswith("since session start · ")
    assert page.evaluate("() => document.querySelector('#changes-toast').hidden")
    assert errors == []


def test_folder_icon_still_opens_workspace_files(stack, page, ws):
    """배지 밖(아이콘)을 누르면 지금처럼 Workspace files 드로어 — Changes 는 안 열린다."""
    _edit(ws)
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#files-btn", position={"x": 6, "y": 14})  # 배지는 오른쪽 위
    page.wait_for_selector("#download-drawer.open", timeout=8000)
    assert _drawers(page) == {"changes": False, "files": True}
    assert errors == []


def test_badge_recounts_at_run_end(stack, page, ws):
    errors = _open(page, stack)
    # 로드 때의 셈(스냅샷 재생 끝에 한 번 더 — RECOUNT_MS 로 합친다)이 다 지나간 뒤에
    # 디스크를 바꾼다 — 그래야 아래 갱신이 런 끝 신호 덕인지 가린다
    page.wait_for_timeout(1000)
    assert page.evaluate(_BADGE) == ""
    r = stack.renderer
    # main 런: 바쁨 → (디스크가 바뀜) → 한가
    r.worker_busy()
    (ws / "inventory.py").write_text("changed\n")
    r.worker_idle()
    page.wait_for_function(f"() => {_BADGE_EXPR} === '1'", timeout=8000)

    # 에이전트·스킬 런: scope_end
    def body():
        r.begin_scope(task_id="t1", kind="run", agent="tester", label="t")
        (ws / "new.md").write_text("x\n")
        r.end_scope(task_id="t1", kind="run", success=True, duration_s=0.1)

    t = threading.Thread(target=body)
    t.start()
    t.join()
    page.wait_for_function(f"() => {_BADGE_EXPR} === '2'", timeout=8000)
    # 패널의 ↻ 도 센다
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    (ws / "third.txt").write_text("3\n")
    page.click("#changes-refresh")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    assert page.locator("#changes-list .chg-row").count() == 3
    assert errors == []


def test_long_diff_does_not_cover_the_list(stack, page, ws):
    """긴 새 파일의 diff 를 열어도 목록의 모든 행이 목록 상자 안에 보인다 (v10.137.1).

    종전 `.chg-list { flex: 0 1 auto }` 는 긴 diff 가 목록을 최소 높이 0 까지 눌러
    파일 줄이 diff 밑에 반쯤 깔렸다(실제 방, +198줄 새 파일)."""
    (ws / "big_module.py").write_text("".join(f"line_{i} = {i}\n" for i in range(240)))
    (ws / "inventory.py").write_text("changed\n")
    (ws / "notes.md").write_text("n\n")
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    page.click('.chg-row[data-path="big_module.py"]')
    page.wait_for_selector("#changes-diff:not([hidden]) .rich-green", timeout=8000)
    page.wait_for_timeout(350)  # 슬라이드-인이 끝난 뒤의 배치
    geo = page.evaluate(
        """() => {
            const list = document.querySelector('#changes-list').getBoundingClientRect();
            const diff = document.querySelector('#changes-diff');
            const panel = document.querySelector('#changes-drawer');
            return {
                rows: [...document.querySelectorAll('#changes-list .chg-row')].map(r => {
                    const b = r.getBoundingClientRect();
                    return [b.top, b.bottom];
                }),
                list: [list.top, list.bottom],
                diffTop: diff.getBoundingClientRect().top,
                diffScrolls: diff.scrollHeight > diff.clientHeight,
                panel: [panel.scrollHeight, panel.clientHeight],
            };
        }"""
    )
    assert len(geo["rows"]) == 3
    for top, bottom in geo["rows"]:
        assert top >= geo["list"][0] - 0.5 and bottom <= geo["list"][1] + 0.5, geo
    assert geo["list"][1] <= geo["diffTop"] + 0.5, geo
    assert geo["diffScrolls"] is True  # 긴 diff 는 자기 상자 안에서 스크롤
    assert geo["panel"][0] == geo["panel"][1], geo  # 패널 자체는 스크롤하지 않는다
    assert errors == []


def _main_run(stack, ws, answer, fname, requests=None):
    r = stack.renderer
    r.worker_busy()
    (ws / fname).write_text(answer + "\n")
    r.final(answer, 1, requests=requests)
    r.worker_idle()


def test_run_end_line_moves_to_the_latest_main_complete(stack, page, ws):
    errors = _open(page, stack)
    page.wait_for_timeout(1000)  # 로드 때의 셈이 지나간 뒤
    assert page.evaluate(_LINES) == []

    _main_run(stack, ws, "first answer", "a.txt")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '1'", timeout=8000)
    page.wait_for_function(
        "() => document.querySelectorAll('.final-changes').length === 1"
    )
    assert page.evaluate(_LINES) == [
        {
            "text": "Δ 1 file changed · View changes",
            "card": "first answer",
            "prev": "final",
        }
    ]
    tip = page.get_attribute(".final-changes", "title")
    assert tip.startswith("1 file changed on disk since session start · ")

    # 두 번째 런 — 답한 요청 줄이 있으면 그 뒤에, 옛 카드에선 빠진다
    _main_run(
        stack,
        ws,
        "second answer",
        "b.txt",
        requests=[{"id": "u-2", "author": "kim", "text": "do b"}],
    )
    page.wait_for_function(f"() => {_BADGE_EXPR} === '2'", timeout=8000)
    page.wait_for_function(
        "() => document.querySelector('.final-changes').textContent"
        " === 'Δ 2 files changed · View changes'"
    )
    assert page.evaluate(_LINES) == [
        {
            "text": "Δ 2 files changed · View changes",
            "card": "second answer",
            "prev": "final-answers",
        }
    ]

    # 상주 에이전트 채널의 complete 에는 붙지 않는다(런 블록 안의 카드)
    def agent():
        r = stack.renderer
        r.begin_scope(task_id="bot#u-1", kind="run", agent="bot", label="t", parent="")
        r.final("agent answer", turn=1)
        (ws / "c.txt").write_text("c\n")
        r.end_scope(task_id="bot#u-1", kind="run", success=True, duration_s=0.1)

    t = threading.Thread(target=agent)
    t.start()
    t.join()
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.wait_for_function(
        "() => document.querySelector('.final-changes').textContent.startsWith('Δ 3 ')"
    )
    lines = page.evaluate(_LINES)
    assert len(lines) == 1 and lines[0]["card"] == "second answer"

    # 화면 전용 — 대화 복사에 들어가지 않는다
    md = page.evaluate("() => window.__timelineMarkdown()")
    assert "second answer" in md and "View changes" not in md and "Δ" not in md

    # 줄을 누르면 패널
    page.click(".final-changes")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    assert _drawers(page) == {"changes": True, "files": False}

    # Clear → 0 → 줄도 사라진다, Undo 로 돌아온다
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden])", timeout=8000)
    assert page.evaluate(_LINES) == []
    page.click("#changes-toast .chg-undo")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    assert len(page.evaluate(_LINES)) == 1
    assert errors == []


def test_run_end_line_after_reload(stack, page, ws):
    """재접속 — 다시 그린 카드 중 마지막 main complete 에 다시 붙는다."""
    errors = _open(page, stack)
    page.wait_for_timeout(1000)
    _main_run(stack, ws, "first answer", "a.txt")
    _main_run(stack, ws, "second answer", "b.txt")
    page.wait_for_function(
        "() => document.querySelectorAll('.final-changes').length === 1"
    )
    page.reload()
    page.wait_for_function(f"() => {_BADGE_EXPR} === '2'", timeout=8000)
    page.wait_for_function(
        "() => document.querySelectorAll('.final-changes').length === 1"
    )
    lines = page.evaluate(_LINES)
    assert [x["card"] for x in lines] == ["second answer"]
    assert page.locator("#messages > .card-assistant > .final").count() == 2
    assert errors == []


def test_snapshots_off_hides_the_badge(stack, page):
    reset_snapshot()
    errors = _open(page, stack)
    page.wait_for_timeout(300)
    assert page.evaluate("() => document.querySelector('#changes-badge').hidden")
    stack.renderer.final("answer", 1)
    page.wait_for_selector("#messages > .card-assistant > .final", timeout=8000)
    page.wait_for_timeout(300)
    assert page.evaluate(_LINES) == []
    page.evaluate("() => document.querySelector('#changes-badge').click()")
    page.wait_for_selector("#changes-drawer.open", timeout=8000)
    page.wait_for_function(
        "() => /Snapshots are off in this room/.test("
        "document.querySelector('#changes-list').textContent)",
        timeout=8000,
    )
    assert page.evaluate("() => document.querySelector('#changes-clear').disabled")
    assert _drawers(page)["files"] is False
    assert errors == []


def _rows_state(page):
    return page.evaluate(
        """() => ({
            rows: [...document.querySelectorAll('#changes-list .chg-row')].map(r => [
                r.dataset.path, r.querySelector('.chg-caret').textContent,
                r.classList.contains('sel'), r.getAttribute('aria-expanded')]),
            diffHidden: document.querySelector('#changes-diff').hidden,
            diff: document.querySelector('#changes-diff').textContent,
        })"""
    )


def test_selected_row_collapses_on_second_click(stack, page, ws):
    _edit(ws)
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    st = _rows_state(page)
    assert [r[1:] for r in st["rows"]] == [["▸", False, "false"]] * 3
    assert st["diffHidden"] is True

    page.click('.chg-row[data-path="inventory.py"]')
    page.wait_for_selector("#changes-diff:not([hidden]) .rich-green", timeout=8000)
    st = _rows_state(page)
    assert st["rows"][0] == ["inventory.py", "▾", True, "true"]
    assert all(r[1:] == ["▸", False, "false"] for r in st["rows"][1:])

    # 같은 행을 다시 누르면 접힌다 — diff 닫힘·선택 없음
    page.click('.chg-row[data-path="inventory.py"]')
    st = _rows_state(page)
    assert st["diffHidden"] is True and st["diff"] == ""
    assert [r[1:] for r in st["rows"]] == [["▸", False, "false"]] * 3
    # 닫힌 뒤에도 늦게 온 diff 응답이 다시 열지 않는다
    page.wait_for_timeout(400)
    assert _rows_state(page)["diffHidden"] is True

    # 다른 행 → 그 diff
    page.click('.chg-row[data-path="tests/test_stock.py"]')
    page.wait_for_function(
        "() => /\\+\\+\\+ b\\/tests\\/test_stock\\.py/.test("
        "document.querySelector('#changes-diff').textContent)",
        timeout=8000,
    )
    st = _rows_state(page)
    assert [r[1] for r in st["rows"]] == ["▸", "▸", "▾"]
    assert errors == []


@pytest.fixture
def tree_ws(tmp_path, stack):
    """트리 표시용 — src/a.py 수정, src/sub/new.txt 추가, old.csv 삭제(기준점 뒤)."""
    w = tmp_path / "tws"
    (w / "src").mkdir(parents=True)
    (w / "docs").mkdir()
    (w / "src" / "a.py").write_text("a = 1\n")
    (w / "src" / "keep.py").write_text("k = 1\n")
    (w / "docs" / "readme.md").write_text("r\n")
    (w / "old.csv").write_text("x,y\n")
    (w / "top.txt").write_text("t\n")
    reset_snapshot()
    store = get_snapshot(w, create=True, session_id="sess-tree")
    assert store.enabled, store.reason
    stack.server.workspace = w.resolve()
    (w / "src" / "a.py").write_text("a = 2\n")
    (w / "src" / "sub").mkdir()
    (w / "src" / "sub" / "new.txt").write_text("n\n")
    (w / "old.csv").unlink()
    yield w
    reset_snapshot()


# 트리 행마다 [rel, 표시 글자, 툴팁] — 표시가 없으면 글자 ""
_TREE = """() => [...document.querySelectorAll('#dl-tree .dl-row')].map(r => {
    const m = r.querySelector(':scope > .chg-mark');
    return [r.dataset.rel, m ? m.textContent : '', m ? m.title : ''];
})"""


def _tree(page):
    return {rel: (mark, tip) for rel, mark, tip in page.evaluate(_TREE)}


def _expand(page, rel):
    page.click(f'#dl-tree .dl-row[data-rel="{rel}"] > .dl-toggle')


def test_workspace_tree_marks(stack, page, tree_ws):
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector('#dl-tree .dl-row[data-rel="src"]', timeout=8000)
    t = _tree(page)
    dot = ("●", "Contains changed files")
    assert t[""] == dot and t["src"] == dot  # 루트·접힌 src
    assert t["docs"] == ("", "") and t["top.txt"] == ("", "")
    assert "old.csv" not in t  # 삭제된 파일은 트리에 없다 — 루트 점으로만

    _expand(page, "src")
    page.wait_for_selector('#dl-tree .dl-row[data-rel="src/a.py"] > .chg-mark')
    t = _tree(page)
    assert t["src/a.py"][0] == "M"
    assert t["src/a.py"][1].startswith("Modified since session start · ")
    assert t["src/sub"] == dot and t["src/keep.py"] == ("", "")
    _expand(page, "src/sub")
    page.wait_for_selector('#dl-tree .dl-row[data-rel="src/sub/new.txt"] > .chg-mark')
    t = _tree(page)
    assert t["src/sub/new.txt"][0] == "A"
    assert t["src/sub/new.txt"][1].startswith("Added since session start · ")
    marked = sorted(rel for rel, (m, _) in t.items() if m)
    assert marked == ["", "src", "src/a.py", "src/sub", "src/sub/new.txt"]
    # 글자는 패널과 같은 색 클래스
    cls = page.get_attribute('.dl-row[data-rel="src/sub/new.txt"] > .chg-mark', "class")
    assert "chg-st-A" in cls.split()

    # 파일 글자 → 그 파일 diff 를 연 Changes 패널, 행 동작(체크·펼침·업로드 대상)은 그대로
    page.check('.dl-row[data-rel="src/a.py"] > input[type=checkbox]')
    before = page.evaluate(
        """() => ({
            target: document.querySelector('#ul-target').textContent,
            targetRow: document.querySelector('#dl-tree .dl-row.target').dataset.rel,
            count: document.querySelector('#dl-count').textContent,
            checks: [...document.querySelectorAll('#dl-tree .dl-row > input')].map(c => c.checked),
            toggles: [...document.querySelectorAll('#dl-tree .dl-toggle')].map(x => x.textContent),
        })"""
    )
    page.click('.dl-row[data-rel="src/a.py"] > .chg-mark')
    page.wait_for_selector("#changes-drawer.open", timeout=8000)
    page.wait_for_function(
        "() => /\\+\\+\\+ b\\/src\\/a\\.py/.test("
        "document.querySelector('#changes-diff').textContent)",
        timeout=8000,
    )
    st = _rows_state(page)
    assert [r[0] for r in st["rows"] if r[2]] == ["src/a.py"]
    after = page.evaluate(
        """() => ({
            target: document.querySelector('#ul-target').textContent,
            targetRow: document.querySelector('#dl-tree .dl-row.target').dataset.rel,
            count: document.querySelector('#dl-count').textContent,
            checks: [...document.querySelectorAll('#dl-tree .dl-row > input')].map(c => c.checked),
            toggles: [...document.querySelectorAll('#dl-tree .dl-toggle')].map(x => x.textContent),
        })"""
    )
    assert after == before and before["targetRow"] == ""
    # Workspace 드로어는 그대로 — 패널을 닫으면 보던 트리로 돌아온다
    assert _drawers(page) == {"changes": True, "files": True}

    # Clear → 트리 표시 모두 사라짐, Undo → 돌아옴
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden])", timeout=8000)
    assert page.locator("#dl-tree .chg-mark").count() == 0
    page.click("#changes-toast .chg-undo")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    assert sorted(r for r, (m, _) in _tree(page).items() if m) == marked

    # 폴더 점 → 패널만 (선택 없음)
    page.click("#changes-close")
    page.wait_for_function(
        "() => !document.querySelector('#changes-drawer').classList.contains('open')"
    )
    page.wait_for_timeout(300)
    page.click('.dl-row[data-rel="src/sub"] > .chg-mark')
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    page.wait_for_timeout(300)
    st = _rows_state(page)
    assert st["diffHidden"] is True and not any(r[2] for r in st["rows"])
    assert (
        page.evaluate("() => document.querySelector('#ul-target').textContent")
        == (before["target"])
    )
    assert errors == []


def test_workspace_tree_marks_follow_recount(stack, page, tree_ws):
    """목록이 바뀌면(런 끝 갱신) 이미 그려진 트리를 지우고 다시 꾸민다."""
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector('#dl-tree .dl-row[data-rel="docs"]', timeout=8000)
    assert _tree(page)["docs"] == ("", "")
    r = stack.renderer
    r.worker_busy()
    (tree_ws / "docs" / "readme.md").write_text("changed\n")
    r.worker_idle()
    page.wait_for_function(f"() => {_BADGE_EXPR} === '4'", timeout=8000)
    assert _tree(page)["docs"] == ("●", "Contains changed files")
    # 마크는 한 행에 하나 — 다시 꾸밀 때 붙였던 것을 지운다
    assert page.locator('.dl-row[data-rel=""] > .chg-mark').count() == 1
    assert errors == []


def test_snapshots_off_no_tree_marks(stack, page, tmp_path):
    reset_snapshot()
    w = tmp_path / "off"
    (w / "src").mkdir(parents=True)
    (w / "src" / "a.py").write_text("a\n")
    stack.server.workspace = w.resolve()
    errors = _open(page, stack)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector('#dl-tree .dl-row[data-rel="src"]', timeout=8000)
    page.wait_for_timeout(400)
    assert page.locator("#dl-tree .chg-mark").count() == 0
    assert errors == []


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def link_ws(tmp_path, stack):
    """v10.138.2 — symlink 행·하위 저장소 폴더 행. 기준점 뒤: 밖을 가리키는 🔗 링크의 대상,
    안을 가리키는 파일 링크의 대상을 바꾸고, 하위 저장소 sub/ 에서 커밋한다."""
    w = tmp_path / "lws"
    (w / "ext").mkdir(parents=True)
    (w / "keep.txt").write_text("k\n")
    (w / "ext" / "real.txt").write_text("r\n")
    (tmp_path / "out1.txt").write_text("1\n")
    (tmp_path / "out2.txt").write_text("2\n")
    os.symlink("keep.txt", w / "link_file")
    os.symlink(str(tmp_path / "out1.txt"), w / "link_out")
    sub = w / "sub"
    sub.mkdir()
    (sub / "s.txt").write_text("s\n")
    _git(sub, "init", "-q")
    _git(sub, "add", "-A")
    _git(sub, "commit", "-qm", "one")
    reset_snapshot()
    store = get_snapshot(w, create=True, session_id="sess-link")
    assert store.enabled, store.reason
    # 기록 없는 옛 기준(v10.139.0 이전 세션의 resume 등)으로 — 하위 저장소는 gitlink 한 줄,
    # 이 테스트는 그 동작을 지킨다. 기록이 있는 새 동작은 test_nested_repo_* 가 본다
    store._git("update-ref", "-d", NESTED_START_PREFIX + "sess-link")
    stack.server.workspace = w.resolve()
    (w / "link_out").unlink()
    os.symlink(str(tmp_path / "out2.txt"), w / "link_out")
    (w / "link_file").unlink()
    os.symlink("ext/real.txt", w / "link_file")
    (sub / "s.txt").write_text("s2\n")
    _git(sub, "commit", "-qam", "two")
    yield w
    reset_snapshot()


def test_tree_marks_symlinks_and_nested_repo(stack, page, link_ws):
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector('#dl-tree .dl-row[data-rel="sub"]', timeout=8000)
    types = page.evaluate(
        "() => Object.fromEntries([...document.querySelectorAll('#dl-tree .dl-row')]"
        ".map(r => [r.dataset.rel, r.dataset.type]))"
    )
    # 밖을 가리키는 링크는 🔗 행, 안을 가리키는 링크는 대상 종류, 하위 저장소는 폴더
    assert types["link_out"] == "link" and types["link_file"] == "file"
    assert types["sub"] == "dir"
    t = _tree(page)
    assert t["link_out"][0] == "M"
    assert t["link_out"][1].startswith("Modified since session start · ")
    assert t["link_file"][0] == "M"
    assert t["sub"][0] == "●"
    assert t["sub"][1].startswith(
        "Nested repository or symlink changed since session start · "
    )
    assert t[""] == ("●", "Contains changed files")
    marked = sorted(rel for rel, (m, _) in t.items() if m)
    assert marked == ["", "link_file", "link_out", "sub"]

    # 🔗 행 글자 → 그 링크의 diff(대상 문자열)
    page.click('.dl-row[data-rel="link_out"] > .chg-mark')
    page.wait_for_selector("#changes-drawer.open", timeout=8000)
    page.wait_for_function(
        "() => /\\+\\+\\+ b\\/link_out/.test(document.querySelector('#changes-diff').textContent)",
        timeout=8000,
    )
    st = _rows_state(page)
    assert [r[0] for r in st["rows"] if r[2]] == ["link_out"]
    assert "out2.txt" in st["diff"] and "out1.txt" in st["diff"]

    # 하위 저장소 점 → 그 경로 diff (gitlink 두 줄)
    page.click("#changes-close")
    page.wait_for_function(
        "() => !document.querySelector('#changes-drawer').classList.contains('open')"
    )
    page.wait_for_timeout(300)
    page.click('.dl-row[data-rel="sub"] > .chg-mark')
    page.wait_for_selector("#changes-drawer.open", timeout=8000)
    page.wait_for_function(
        "() => /Subproject commit/.test(document.querySelector('#changes-diff').textContent)",
        timeout=8000,
    )
    st = _rows_state(page)
    assert [r[0] for r in st["rows"] if r[2]] == ["sub"]
    assert st["diff"].count("Subproject commit") == 2

    # Clear → 둘 다(그리고 루트 점도) 사라짐
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden])", timeout=8000)
    assert page.locator("#dl-tree .chg-mark").count() == 0
    assert errors == []


# 패널 머리 상자 — [left, top, right, bottom]
_HEAD_BOXES = """() => Object.fromEntries(
    ['.de-title', '#changes-since', '#changes-clear', '#changes-close'].map(s => {
        const b = document.querySelector('#changes-drawer ' + s).getBoundingClientRect();
        return [s, [b.left, b.top, b.right, b.bottom]];
    }))"""


@pytest.mark.parametrize("width", [390, 320, 1100])
def test_close_stays_on_the_title_line(stack, page, ws, width):
    """v10.139.0 — 좁은 폭에서도 닫기 ✕ 는 제목 줄 오른쪽 끝, Clear list 와 떨어져 있다."""
    _edit(ws)
    page.set_viewport_size({"width": width, "height": 844})
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    page.wait_for_timeout(350)  # 미끄러져 들어오는 전환이 끝나도록
    b = page.evaluate(_HEAD_BOXES)
    title, clear, close = b[".de-title"], b["#changes-clear"], b["#changes-close"]
    mid = lambda r: (r[1] + r[3]) / 2
    assert abs(mid(close) - mid(title)) < 4  # 같은 줄
    assert abs(mid(clear) - mid(title)) < 4
    assert close[0] - clear[2] >= 8  # 겹치지도 붙지도 않는다
    drawer = page.evaluate(
        "() => document.querySelector('#changes-drawer').getBoundingClientRect().right"
    )
    assert drawer - close[2] <= 20  # 오른쪽 끝
    assert b["#changes-since"][2] <= clear[0]  # 기준 표시가 줄어든다(말줄임)
    assert errors == []


# ── 하위 git 저장소 안의 변경 (v10.139.0, docs/snapshot/DESIGN.md §8) ──


def _nested_ws(tmp_path, stack, sid, *, second_commit=False):
    from tests.test_snapshot_nested import git, make_repo

    w = tmp_path / sid
    w.mkdir()
    (w / "README.md").write_text("Run make.\n")
    sub = w / "git-proj"
    make_repo(sub, {"src/a.py": "one\ntwo\n", "src/util.py": "u\n", "legacy.py": "x\n"})
    if second_commit:
        (sub / "src/util.py").write_text("u = 2\n")
        git(sub, "commit", "-qam", "second")
    reset_snapshot()
    store = get_snapshot(w, create=True, session_id=sid)
    assert store.enabled, store.reason
    stack.server.workspace = w.resolve()
    return w, sub, git


# 목록의 그룹 머리와 행 — 순서대로 ["grp", 글] / ["row", 상태, 경로, 줄 수] / ["empty", 글]
_LIST = """() => [...document.querySelectorAll('#changes-list > *')].map(n =>
    n.classList.contains('chg-grp') ? ['grp', n.textContent]
    : n.classList.contains('chg-row') ? ['row', n.querySelector('.chg-st').textContent,
        n.querySelector('.chg-path').textContent, n.querySelector('.chg-n').textContent]
    : n.classList.contains('chg-notice') ? ['notice', n.innerText]
    : ['empty', n.textContent])"""


def test_nested_repo_groups_diff_tree_and_clear(stack, page, tmp_path):
    w, sub, git = _nested_ws(tmp_path, stack, "sess-nest")
    (w / "README.md").write_text("Run make build.\n")
    (sub / "src/a.py").write_text("one\nTWO\n")
    git(sub, "commit", "-qam", "edit a")
    (sub / "tests").mkdir()
    (sub / "tests/t.py").write_text("x = 1\n")
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    rows = page.evaluate(_LIST)
    assert rows[0] == ["grp", "Workspace"]
    assert rows[1] == ["row", "M", "README.md", "+1 −1"]
    assert rows[2][0] == "grp" and rows[2][1].startswith("git-proj/HEAD ")
    assert rows[2][1].endswith(" (+1 commit)") and " → " in rows[2][1]
    assert rows[3:] == [
        ["row", "M", "git-proj/src/a.py", "+1 −1"],
        ["row", "A", "git-proj/tests/t.py", "+1"],
    ]
    # 하위 파일 행 → 같은 git unified diff (워크스페이스 기준 경로)
    page.click('.chg-row[data-path="git-proj/src/a.py"]')
    page.wait_for_selector("#changes-diff:not([hidden]) .rich-green", timeout=8000)
    diff = page.inner_text("#changes-diff")
    assert "+++ b/git-proj/src/a.py" in diff and "+TWO" in diff

    # 📁 트리 — 하위 저장소 폴더에 git 배지와 ●, 안의 파일에 M
    page.click("#changes-close")
    page.wait_for_function(
        "() => !document.querySelector('#changes-drawer').classList.contains('open')"
    )
    page.wait_for_timeout(300)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector('#dl-tree .dl-row[data-rel="git-proj"]', timeout=8000)
    assert page.locator('.dl-row[data-rel="git-proj"] > .chg-git').count() == 1
    assert page.locator('.dl-row[data-rel="README.md"] > .chg-git').count() == 0
    assert _tree(page)["git-proj"] == ("●", "Contains changed files")
    _expand(page, "git-proj")
    page.wait_for_selector('#dl-tree .dl-row[data-rel="git-proj/src"] > .chg-mark')
    _expand(page, "git-proj/src")
    page.wait_for_selector('#dl-tree .dl-row[data-rel="git-proj/src/a.py"] > .chg-mark')
    t = _tree(page)
    assert t["git-proj/src/a.py"][0] == "M" and t["git-proj/src/util.py"] == ("", "")

    # Clear → 목록·트리 표시가 비고, Undo → 돌아온다 (배지 git 은 그대로)
    page.click('.dl-row[data-rel="git-proj/src/a.py"] > .chg-mark')
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden])", timeout=8000)
    assert page.locator("#changes-list .chg-row, #changes-list .chg-grp").count() == 0
    assert page.locator("#dl-tree .chg-mark").count() == 0
    assert page.locator('.dl-row[data-rel="git-proj"] > .chg-git').count() == 1
    page.click("#changes-toast .chg-undo")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    assert page.evaluate(_LIST) == rows
    assert errors == []


def test_nested_repo_lost_baseline_notice(stack, page, tmp_path):
    w, sub, git = _nested_ws(tmp_path, stack, "sess-lost", second_commit=True)
    (w / "README.md").write_text("changed\n")
    git(sub, "commit", "-q", "--amend", "-m", "rewritten")
    git(sub, "reflog", "expire", "--expire=now", "--all")
    git(sub, "gc", "-q", "--prune=now")
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '1'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-notice", timeout=8000)
    rows = page.evaluate(_LIST)
    assert rows[0][0] == "notice"
    assert "git-proj: baseline commit " in rows[0][1]
    assert "rebase or reset, then gc" in rows[0][1]
    assert page.inner_text("#changes-list .chg-notice b") == "git-proj"
    assert rows[1:3] == [["grp", "Workspace"], ["row", "M", "README.md", "+1 −1"]]
    assert rows[3][0] == "grp" and rows[3][1].startswith("git-proj/since ")
    assert rows[3][1].endswith(" · baseline reset")
    assert rows[4][0] == "empty" and rows[4][1].startswith(
        "No changes in git-proj since "
    )

    # Clear 하면 안내도 사라지고, Undo 면 돌아온다
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden])", timeout=8000)
    assert page.locator("#changes-list .chg-notice").count() == 0
    page.click("#changes-toast .chg-undo")
    page.wait_for_selector("#changes-list .chg-notice", timeout=8000)
    # ✕ 는 서버 기록에서 닫는다 — 다시 열어도 닫힌 채
    page.click("#changes-list .chg-notice-x")
    page.wait_for_function(
        "() => !document.querySelector('#changes-list .chg-notice')", timeout=8000
    )
    page.reload()
    page.wait_for_function(f"() => {_BADGE_EXPR} === '1'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    page.wait_for_timeout(300)
    assert page.locator("#changes-list .chg-notice").count() == 0
    assert errors == []


def test_nested_repo_summary_lines(stack, page, tmp_path):
    import shutil

    from tests.test_snapshot_nested import make_repo

    w, sub, _ = _nested_ws(tmp_path, stack, "sess-sum")
    shutil.rmtree(sub)  # 탭 5 — 지워진 저장소
    make_repo(w / "lib-x", {"src/core.c": "int f;\n", "README": "x\n"})  # 탭 7
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '2'", timeout=8000)
    (w / "lib-x/src/core.c").write_text("int g;\n")
    page.click("#changes-badge")
    page.wait_for_function(
        "() => document.querySelectorAll('#changes-list .chg-row').length === 3",
        timeout=8000,
    )
    rows = page.evaluate(_LIST)
    assert rows[0][0] == "grp" and rows[0][1] == "git-proj/repository removed"
    assert rows[1] == ["row", "D", "git-proj/", ""]
    assert rows[2][0] == "grp" and rows[2][1].startswith(
        "lib-x/new repository · since "
    )
    assert rows[3:] == [
        ["row", "A", "lib-x/", ""],
        ["row", "M", "lib-x/src/core.c", "+1 −1"],
    ]
    assert page.locator(".chg-row.chg-summary").count() == 2
    page.click('.chg-row[data-path="git-proj"]')
    page.wait_for_function(
        "() => /was removed from disk/.test(document.querySelector('#changes-diff').textContent)",
        timeout=8000,
    )
    assert "It had 3 tracked files at commit " in page.inner_text("#changes-diff")
    page.click('.chg-row[data-path="lib-x"]')
    page.wait_for_function(
        "() => /appeared after the baseline/.test(document.querySelector('#changes-diff').textContent)",
        timeout=8000,
    )
    # 트리 — 새 저장소 폴더 ● (요약), 지워진 것은 없음
    page.click("#changes-close")
    page.wait_for_timeout(350)
    page.click("#files-btn", position={"x": 6, "y": 14})
    page.wait_for_selector(
        '#dl-tree .dl-row[data-rel="lib-x"] > .chg-mark', timeout=8000
    )
    mark, tip = _tree(page)["lib-x"]
    assert mark == "●" and tip.startswith("New repository since session start · ")
    assert "git-proj" not in _tree(page)
    assert errors == []


# ── 스냅샷 빈틈 (v10.139.1, docs/snapshot/DESIGN.md §9) ──


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads unreadable files")
def test_unborn_repo_and_failing_snapshots_notices(stack, page, tmp_path):
    """커밋 없는 하위 저장소 안내(✕ 없음) · 스냅샷 실패 안내(빨강, ✕ 없음) — 패널은
    "Snapshots are off" 가 아니라 안내 + 마지막 스냅샷까지의 목록."""
    w = tmp_path / "ws"
    w.mkdir()
    (w / "a.txt").write_text("1\n")
    scratch = w / "scratch"
    scratch.mkdir()
    subprocess.run(["git", "init", "-q", str(scratch)], check=True)
    (scratch / "x.txt").write_text("x\n")
    reset_snapshot()
    store = get_snapshot(w, create=True, session_id="sess-gaps")
    assert store.enabled and store.head(), store.reason
    stack.server.workspace = w.resolve()
    (w / "a.txt").write_text("2\n")
    assert store.checkpoint("before shell (turn 1)", force=True)
    bad = (
        w / "zz-locked.bin"
    )  # add 는 경로 순 — 커밋 없는 저장소를 먼저 만나 뺀 뒤 실패
    bad.write_text("s\n")
    os.chmod(bad, 0)
    try:
        assert store.checkpoint("before shell (turn 2)", force=True) is None
        errors = _open(page, stack)
        page.wait_for_function(f"() => {_BADGE_EXPR} === '1'", timeout=8000)
        page.click("#changes-badge")
        page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
        rows = page.evaluate(_LIST)
        assert rows[0][0] == "notice"
        assert "Snapshots have been failing since " in rows[0][1]
        assert "cannot be restored." in rows[0][1]
        assert rows[1][0] == "notice"
        assert "scratch is a git repository with no commits yet" in rows[1][1]
        assert rows[2:] == [["row", "M", "a.txt", "+1 −1"]]
        notes = page.locator("#changes-list .chg-notice")
        assert notes.nth(0).evaluate("n => n.classList.contains('chg-notice-err')")
        assert not notes.nth(1).evaluate("n => n.classList.contains('chg-notice-err')")
        assert page.locator("#changes-list .chg-notice-x").count() == 0
        assert page.inner_text("#changes-list .chg-notice b") == "scratch"
        # 색은 실패 토큰 — 경고 줄과 다르다
        bg = notes.nth(0).evaluate("n => getComputedStyle(n).backgroundColor")
        assert bg != notes.nth(1).evaluate("n => getComputedStyle(n).backgroundColor")
        # 실패가 풀리면(다음 체크포인트 성공) 빨간 줄이 사라진다
        os.chmod(bad, 0o644)
        assert store.checkpoint("before shell (turn 3)", force=True)
        page.click("#changes-refresh")
        page.wait_for_function(
            "() => !document.querySelector('#changes-list .chg-notice-err')",
            timeout=8000,
        )
        assert page.locator("#changes-list .chg-notice").count() == 1
        assert errors == []
    finally:
        os.chmod(bad, 0o644)
        reset_snapshot()


# ── 📁 서랍 머리 아래 Changes 입구 한 줄 (v10.144.2) ──


@pytest.fixture(autouse=True)
def _no_off_cause_leaks():
    """꺼진 까닭(`reset_snapshot(off=…)`)은 프로세스 전역 — 다음 테스트로 새지 않게."""
    yield
    reset_snapshot()


_ENTRY = """() => {
    const e = document.querySelector('#changes-entry');
    const t = c => e.querySelector('.chg-entry-' + c).textContent;
    return {
        hidden: e.hidden,
        state: ['has', 'zero', 'off'].filter(c => e.classList.contains(c)),
        what: t('what'), since: t('since'), go: t('go'), title: e.title,
        disabled: e.getAttribute('aria-disabled'), tab: e.tabIndex,
        prev: e.previousElementSibling.className, next: e.nextElementSibling.id,
    };
}"""


def _entry_state(page, state):
    page.wait_for_function(
        "s => document.querySelector('#changes-entry').classList.contains(s)",
        arg=state,
        timeout=8000,
    )
    return page.evaluate(_ENTRY)


def _files_drawer(page):
    page.click("#files-btn", position={"x": 6, "y": 14})  # 배지는 오른쪽 위
    page.wait_for_selector("#download-drawer.open", timeout=8000)
    # 미끄러져 들어오는 전환이 끝날 때까지(상태로 기다린다 — 서랍이 화면 안에 다 들어옴)
    page.wait_for_function(
        """() => { const r = document.querySelector('#download-drawer').getBoundingClientRect();
                   return Math.abs(r.right - innerWidth) < 1; }""",
        timeout=8000,
    )


def test_entry_line_with_changes_opens_the_panel(stack, page, ws):
    _edit(ws)
    errors = _open(page, stack)
    _files_drawer(page)
    e = _entry_state(page, "has")
    assert e["hidden"] is False and e["state"] == ["has"]
    assert e["what"] == "3 files changed" and e["go"] == "View changes ›"
    assert e["since"].startswith("· since session start · ")
    assert e["disabled"] == "false" and e["tab"] == 0
    assert e["prev"] == "dl-head" and e["next"] == "dl-tree"  # 머리와 트리 사이
    assert e["title"].startswith("3 files changed on disk since session start · ")
    page.click("#changes-entry")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    assert page.locator("#changes-list .chg-row").count() == 3
    assert errors == []


def test_entry_line_without_changes_opens_the_empty_panel(stack, page, ws):
    errors = _open(page, stack)
    _files_drawer(page)
    e = _entry_state(page, "zero")
    assert e["what"] == "No changes" and e["go"] == "Open ›"
    assert e["since"].startswith("· since session start · ")
    assert e["disabled"] == "false"
    assert page.evaluate("() => document.querySelector('#changes-badge').hidden")
    page.click("#changes-entry")
    page.wait_for_selector("#changes-drawer.open .chg-empty", timeout=8000)
    assert page.inner_text("#changes-list .chg-empty").startswith(
        "No changes since session start · "
    )
    assert errors == []


def test_opening_the_files_drawer_recounts(stack, page, ws):
    """페이지 로드 뒤 밖에서 디스크가 바뀌었다 — 📁 서랍을 열면 다시 세어 줄이 지금 수를 말한다
    (서랍을 닫았다 다시 열 때도)."""
    errors = _open(page, stack)
    page.wait_for_function(
        "() => !!document.querySelector('#changes-entry.zero')", timeout=8000
    )
    _edit(ws)
    _files_drawer(page)
    page.wait_for_function(
        "() => document.querySelector('#changes-entry .chg-entry-what').textContent"
        " === '3 files changed'",
        timeout=8000,
    )
    page.click("#dl-close")
    page.wait_for_function(
        "() => document.querySelector('#download-drawer').getAttribute('aria-hidden') === 'true'",
        timeout=8000,
    )
    (ws / "more.txt").write_text("4\n")
    _files_drawer(page)
    page.wait_for_function(
        "() => document.querySelector('#changes-entry .chg-entry-what').textContent"
        " === '4 files changed'",
        timeout=8000,
    )
    assert errors == []


def test_clear_counts_the_disk_not_the_stale_list(stack, page, ws):
    """화면은 0 인데 밖에서 디스크가 바뀌었다(↻ 없이) — Clear 는 늘 눌리고, 토스트의 수는
    서버가 Clear 할 때 센 실제 수, 다시 세면 0, Undo 로 이전 기준점이 돌아온다."""
    errors = _open(page, stack)
    _files_drawer(page)
    _entry_state(page, "zero")
    page.click("#changes-entry")
    page.wait_for_selector("#changes-drawer.open .chg-empty", timeout=8000)
    assert page.evaluate("() => !document.querySelector('#changes-clear').disabled")
    _edit(ws)  # 화면 모르게 셋
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden]) .chg-undo", timeout=8000)
    assert "List cleared (3 files)." in page.inner_text("#changes-toast")
    assert page.inner_text("#changes-since").endswith(" · cleared")
    # 다시 세도 0 — 기준점이 지금 디스크. 셈의 응답까지 기다린다(그 응답이 Undo 뒤에
    # 도착해 화면을 덮지 않게)
    with page.expect_response(lambda r: r.url.endswith("/api/changes")):
        page.click("#changes-refresh")
    page.wait_for_function(
        "() => !!document.querySelector('#changes-list .chg-empty')", timeout=8000
    )
    assert page.locator("#changes-list .chg-row").count() == 0
    page.click("#changes-toast .chg-undo")
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    assert page.locator("#changes-list .chg-row").count() == 3
    assert page.inner_text("#changes-since").startswith("since session start · ")
    assert errors == []


def test_clear_toast_without_a_count(stack, page, ws, monkeypatch):
    """서버가 셀 수 없었으면 토스트는 수 없이 "List cleared." — 화면 수를 쓰지 않는다."""
    _edit(ws)
    store = get_snapshot(ws)
    orig = store.clear

    def clear_uncounted():
        base, _, rep = orig()
        return base, None, rep

    monkeypatch.setattr(store, "clear", clear_uncounted)
    errors = _open(page, stack)
    page.wait_for_function(f"() => {_BADGE_EXPR} === '3'", timeout=8000)
    page.click("#changes-badge")
    page.wait_for_selector("#changes-drawer.open .chg-row", timeout=8000)
    page.click("#changes-clear")
    page.wait_for_selector("#changes-toast:not([hidden]) .chg-undo", timeout=8000)
    assert page.inner_text("#changes-toast").startswith("List cleared.")
    assert "file" not in page.inner_text("#changes-toast")
    assert errors == []


@pytest.mark.parametrize(
    "off, reason",
    [
        (("disabled", ""), "turned off (AGENT_CLI_SNAPSHOT=0)"),
        (("git_missing", "git not found"), "git not found"),
        (
            ("init_failed", "git init failed: fatal: <b>cannot</b> mkdir"),
            "could not create the snapshot repository",
        ),
    ],
)
def test_entry_line_when_tracking_is_off(stack, page, off, reason):
    """꺼진 방: 누를 수 없는 점선 줄, 서버의 까닭 문장, 원문은 title 에만(글로만 넣는다)."""
    reset_snapshot(off=off)
    errors = _open(page, stack)
    _files_drawer(page)
    e = _entry_state(page, "off")
    assert e["what"] == "Change tracking is off"
    assert e["since"] == "· " + reason and e["go"] == ""
    assert e["disabled"] == "true" and e["tab"] == -1
    # 원문은 title 에만 — 문장과 같으면 되풀이하지 않는다
    assert e["title"] == (
        reason + " — " + off[1] if off[1] not in ("", reason) else reason
    )
    assert page.locator("#changes-entry b").count() == 0  # 마크업으로 읽지 않는다
    # 사람의 클릭 그대로(playwright 는 aria-disabled 를 누르지 않으려 한다 — force)
    page.click("#changes-entry", force=True)
    assert page.get_attribute("#changes-drawer", "aria-hidden") == "true"
    assert _drawers(page) == {"changes": False, "files": True}
    assert errors == []


@pytest.mark.parametrize("width", [320, 390])
@pytest.mark.parametrize("state", ["has", "off"])
def test_entry_line_stays_one_line_on_narrow_screens(
    stack, page, tmp_path, width, state
):
    if state == "has":
        w = tmp_path / "ws"
        w.mkdir()
        (w / "a.txt").write_text("1\n")
        reset_snapshot()
        assert get_snapshot(w, create=True, session_id="sess-narrow").enabled
        stack.server.workspace = w.resolve()
        (w / "a.txt").write_text("2\n")
    else:
        reset_snapshot(off=("init_failed", "PermissionError: " + "x" * 300))
    page.set_viewport_size({"width": width, "height": 844})
    errors = _open(page, stack)
    _files_drawer(page)
    _entry_state(page, state)
    box = page.evaluate(
        """() => {
            const e = document.querySelector('#changes-entry');
            const r = e.getBoundingClientRect();
            const d = document.querySelector('#download-drawer').getBoundingClientRect();
            const go = e.querySelector('.chg-entry-go').getBoundingClientRect();
            const what = e.querySelector('.chg-entry-what').getBoundingClientRect();
            return {over: e.scrollWidth - e.clientWidth, h: r.height, right: r.right,
                    drawer: d.right, goRight: go.right, whatRight: what.right, entryRight: r.right};
        }"""
    )
    assert box["over"] <= 0 and box["h"] < 40  # 한 줄, 가로로 넘치지 않는다
    assert box["right"] <= box["drawer"]
    assert box["goRight"] <= box["entryRight"] and box["whatRight"] <= box["entryRight"]
    reset_snapshot()
    assert errors == []
