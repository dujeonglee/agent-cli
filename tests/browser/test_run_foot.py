"""웹 런 블록 꼬리 — 라이브·재접속·세션 다시 열기가 같은 꼬리를 그린다 (v10.177.18).

꼬리의 재료는 ``scope_end`` 하나다(`success`·`stopped`·`error`·`duration_s`). 라이브는 SSE, 재접속은 렌더러 버퍼,
다시 연 세션은 스코프 사이드카(`scopes.jsonl`) 재생으로 같은 페이로드를 받는다. 옛 세션의 사이드카(사유 없는 실패
`scope_end`)는 "the run failed" 로 그린다 — 호환층은 없다.
"""

from __future__ import annotations

import json
import time

AGT = "agt-rev"

#: (항목, end_agent_work 인자, 꼬리 (아이콘, 낱말, 글), 블록 클래스)
RUNS = [
    ("u-1", {"success": False, "duration_s": 3.2, "stopped": True},
     ("■", "Stopped", "the run was stopped (3.2s)"), "run-stopped"),
    ("u-2", {"success": False, "duration_s": 1.5, "error": "Max turns (30) reached."},
     ("✗", "Failed", "Max turns (30) reached. (1.5s)"), "run-fail"),
    ("u-3", {"success": False, "duration_s": 0.4},
     ("✗", "Failed", "the run failed (0.4s)"), "run-fail"),
]  # fmt: skip


def _wait(cond, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _feet(page):
    """항목 → (꼬리 (아이콘, 낱말, 글), 블록 클래스)."""
    out = {}
    for item, _kw, _foot, _cls in RUNS:
        blk = page.locator(f'.card-run[data-task-id="{AGT}#{item}"]')
        foot = blk.locator(".row.run-foot")
        if blk.count() != 1 or foot.count() != 1:
            return None
        cls = (blk.get_attribute("class") or "").split()
        mark = next((c for c in cls if c in ("run-ok", "run-stopped", "run-fail")), "")
        out[item] = (
            tuple(foot.locator(s).text_content() for s in (".ic", ".k", ".s")),
            mark,
        )
    return out


EXPECTED = {item: (foot, cls) for item, _kw, foot, cls in RUNS}


def _open(stack, page):
    stack.emit_ready()
    stack.renderer.agent_roster(
        [{"key": AGT, "name": AGT, "profile": "reviewer", "state": "idle"}]
    )
    page.goto(stack.url)


def _run_all(stack):
    for item, kw, _foot, _cls in RUNS:
        stack.renderer.begin_agent_work(
            key=AGT, item=item, profile="reviewer", message="일감"
        )
        stack.renderer.end_agent_work(key=AGT, item=item, **kw)


def test_live_then_reconnect(stack, page):
    _open(stack, page)
    _run_all(stack)
    assert _wait(lambda: _feet(page) == EXPECTED), _feet(page)
    page.reload()
    assert _wait(lambda: _feet(page) == EXPECTED), _feet(page)


def test_resume_replays_the_same_feet(stack, page, monkeypatch, tmp_path):
    from tests.browser.conftest import WebStack

    scopes = tmp_path / "scopes.jsonl"
    stack.renderer._scope_log_path = scopes
    _open(stack, page)
    _run_all(stack)
    assert _wait(lambda: _feet(page) == EXPECTED), _feet(page)

    again = WebStack()
    again.renderer._scope_log_path = scopes
    again.start()
    try:
        again.emit_ready()
        again.renderer.replay_session(again.ctx)
        page.goto(again.url)
        assert _wait(lambda: _feet(page) == EXPECTED), _feet(page)
    finally:
        again.stop()


def test_old_session_sidecar_without_a_cause(stack, page, tmp_path):
    """v10.177.18 이전의 사이드카: 실패한 런의 `scope_end` 에 사유가 없었다(`output[:200]` — 보통 ""), v10.142.0
    이전에는 멈춘 런도 `stopped` 없이 같은 모양이다. 둘 다 "the run failed" — 글로 추정하지 않는다."""
    scopes = tmp_path / "scopes.jsonl"
    rows = [
        {"event": "scope_start", "task_id": f"{AGT}#u-9", "kind": "run", "label": "x",
         "item": "u-9", "agent": "🐺 reviewer", "parent": "", "channel": AGT,
         "ctx_dir": f"agents/{AGT}", "items": ["u-9"], "ts": 1.0},
        {"event": "scope_end", "ts": 2.0, "task_id": f"{AGT}#u-9", "kind": "run",
         "success": False, "duration_s": 0.7},
    ]  # fmt: skip
    scopes.write_text("".join(json.dumps(r) + "\n" for r in rows))
    stack.renderer._scope_log_path = scopes
    stack.emit_ready()
    stack.renderer.replay_session(stack.ctx)
    page.goto(stack.url)
    foot = page.locator(f'.card-run[data-task-id="{AGT}#u-9"] .row.run-foot')
    assert _wait(lambda: foot.count() == 1)
    got = tuple(foot.locator(s).text_content() for s in (".ic", ".k", ".s"))
    assert got == ("✗", "Failed", "the run failed (0.7s)")
