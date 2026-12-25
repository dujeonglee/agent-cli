"""Unit tests for :mod:`agent_cli.web.server`.

Coverage axes:

1. **Auth** — every authenticated endpoint refuses missing / wrong
   tokens; the health probe is open.
2. **SSE stream** — events emitted by the renderer reach the SSE
   subscriber in order; the persistent buffer is replayed on connect.
3. **Multi-viewer** — every connection is equal (all may input / queue);
   a second connection does not end the first's stream.
4. **POST /api/input** — chat enqueues onto the pending message queue
   (``enqueue`` / ``main_input.wait_to_open`` / cancel); a confirmation
   command is answered at the door (6d).
5. **POST /api/confirms/<c-N>/<action>** — answers one open confirmation.

The tests use FastAPI's ``TestClient`` for synchronous HTTP. The SSE
stream is read as raw bytes with line iteration so we don't need a
full SSE client.
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import threading

import pytest
from fastapi.testclient import TestClient

import agent_cli
from agent_cli.main_input import CLOSED
from agent_cli.render.web import WebRenderer
from agent_cli.web.server import (
    WebServer,
    _IncompleteResponseLogFilter,
    create_app,
    pick_port,
    suppress_incomplete_response_log,
)
from tests.binding_support import make_binding
from tests.web_static import STATIC, js_fn_body, js_text, module_order

# 모듈 스크립트가 허용되는 JS MIME (Python 버전·플랫폼 mimetypes 표에 따라 둘 중 하나).
_JS_MIME = {"text/javascript", "application/javascript"}


@pytest.fixture
def server_and_client():
    """Fresh server + renderer + TestClient per test (no shared state)."""
    renderer = WebRenderer()
    server = WebServer(renderer, token="testtoken")
    app = create_app(server)
    client = TestClient(app, base_url="http://localhost")
    return server, renderer, client


def _qget(conn, timeout=1.0):
    """Next queued (event, data) skipping the cross-cutting ``viewers``
    count broadcast (put on every connection's queue on join/leave)."""
    while True:
        event, data = conn.queue.get(timeout=timeout)
        if event != "viewers":
            return event, data


def _register(renderer, conn_id="ctrl"):
    """Register a connection and return its id (input tests need a live
    connection so push_user_message / can_prompt work)."""
    renderer.hub.register(WebConnection(id=conn_id))
    return conn_id


# SSE streaming is tested at the async-generator level — calling
# ``server.stream_events(conn).__anext__()`` directly. The HTTP wire
# format (``event: …\ndata: …\n\n``) is sse-starlette's responsibility
# (library code, not ours to retest); our contract is "the generator
# yields the right event dicts in the right order". Generator-level
# testing has the same coverage as end-to-end HTTP without the
# in-process test client's streaming quirks.


# ── Slash command dispatch (CLI parity) ───────────


class TestIncompleteResponseLogFilter:
    """The Ctrl+C cosmetic-noise filter for uvicorn's SSE shutdown log."""

    def test_drops_the_incomplete_response_message(self):
        f = _IncompleteResponseLogFilter()
        rec = logging.LogRecord(
            "uvicorn.error",
            logging.ERROR,
            __file__,
            0,
            "ASGI callable returned without completing response.",
            None,
            None,
        )
        assert f.filter(rec) is False

    def test_keeps_other_messages(self):
        f = _IncompleteResponseLogFilter()
        rec = logging.LogRecord(
            "uvicorn.error",
            logging.ERROR,
            __file__,
            0,
            "Some other real error",
            None,
            None,
        )
        assert f.filter(rec) is True

    def test_suppress_is_idempotent(self):
        logger = logging.getLogger("uvicorn.error")
        before = len(
            [f for f in logger.filters if isinstance(f, _IncompleteResponseLogFilter)]
        )
        try:
            suppress_incomplete_response_log()
            suppress_incomplete_response_log()
            count = len(
                [
                    f
                    for f in logger.filters
                    if isinstance(f, _IncompleteResponseLogFilter)
                ]
            )
            assert count == 1  # not stacked
        finally:
            # Clean up so the global logger isn't left mutated for other tests.
            logger.filters = [
                f
                for f in logger.filters
                if not isinstance(f, _IncompleteResponseLogFilter)
            ]
        assert before == 0 or before == 1


class TestHandleSlashCommand:
    """``handle_slash_command`` intercepts CLI-parity shortcuts before
    the worker forwards to ``run_loop``. Currently only ``/sh``."""

    def test_non_slash_message_is_passthrough(self):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        assert handle_slash_command("regular chat message", renderer) is False
        assert renderer.hub.persistent_count == 0

    def test_slash_sh_runs_command_and_emits_observation(self):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)

        handled = handle_slash_command("/sh echo hello-from-shell", renderer)

        assert handled is True
        # ``observation`` event is emitted as a persistent message —
        # frontend renders it as a tool-result card.
        event, data = _qget(conn)
        assert event == "observation"
        assert data["tool_name"] == "sh"
        assert data["success"] is True
        assert "hello-from-shell" in data["content"]

    def test_slash_sh_nonzero_exit_marks_failure(self):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)

        handled = handle_slash_command("/sh exit 7", renderer)

        assert handled is True
        event, data = _qget(conn)
        assert event == "observation"
        assert data["success"] is False
        assert "exit code: 7" in data["content"]

    def test_slash_sh_no_args_shows_usage(self):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)

        assert handle_slash_command("/sh", renderer) is True
        event, data = _qget(conn)
        assert event == "observation"
        assert "Usage:" in data["content"]
        assert data["success"] is False

    def test_slash_sh_non_utf8_output_does_not_crash(self):
        # `/sh git show HEAD` etc. can emit non-UTF-8 bytes; text=True would
        # raise UnicodeDecodeError. Must decode with replacement, not crash.
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)

        assert handle_slash_command(r"/sh printf '\xff\xfe hi'", renderer) is True
        event, data = _qget(conn)
        assert event == "observation"
        assert "hi" in data["content"]

    def test_slash_compact_reports_before_after(self):
        from unittest.mock import MagicMock

        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)
        from agent_cli.context.manager import CompactResult

        ctx = MagicMock()
        ctx.compact_now.return_value = CompactResult(5000, 2000)

        handled = handle_slash_command("/compact", renderer, ctx=ctx)

        assert handled is True
        ctx.compact_now.assert_called_once()
        event, data = _qget(conn)
        assert event == "observation"
        assert data["tool_name"] == "compact"
        assert data["success"] is True
        assert "5,000" in data["content"] and "2,000" in data["content"]

    @staticmethod
    def _compact_ctx(tmp_path, *, compactor, turns=20, enabled=True):
        from agent_cli.context.manager import ContextManager

        ctx = ContextManager(tmp_path / "s", compaction_enabled=enabled)
        ctx.set_compactor(compactor)
        ctx.add({"role": "system", "content": "sys"})
        for i in range(turns):
            ctx.add({"role": "user", "content": f"m{i} " * 10})
        return ctx

    def _slash_compact(self, ctx):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)
        assert handle_slash_command("/compact", renderer, ctx=ctx) is True
        while True:  # 압축 진행 status 이벤트는 건너뛴다
            event, data = _qget(conn)
            if event == "observation":
                return data

    def test_slash_compact_no_change(self, tmp_path):
        # 내보낼 것이 없다(system 앵커뿐) → 진짜 "할 것 없음"
        ctx = self._compact_ctx(tmp_path, compactor=lambda m: "S", turns=0)
        data = self._slash_compact(ctx)
        assert "Nothing to compact" in data["content"]
        assert data["success"] is True

    def test_slash_compact_summariser_failure_is_reported(self, tmp_path):
        """v10.122.2: 요약기 예외(게이트웨이 504 등)는 "Nothing to compact" 가
        아니라 사유를 단 실패다."""

        def boom(_messages):
            raise RuntimeError("504 Server Error: Gateway Timeout")

        data = self._slash_compact(self._compact_ctx(tmp_path, compactor=boom))
        assert data["success"] is False
        assert data["content"].startswith("Compaction failed: ")
        assert "504 Server Error: Gateway Timeout" in data["content"]
        assert "Nothing to compact" not in data["content"]

    def test_slash_compact_when_compaction_off(self, tmp_path):
        ctx = self._compact_ctx(tmp_path, compactor=lambda m: "S", enabled=False)
        data = self._slash_compact(ctx)
        assert data["success"] is False
        assert "Compaction is off" in data["content"]

    def test_slash_compact_without_ctx_reports_unavailable(self):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)

        assert handle_slash_command("/compact", renderer, ctx=None) is True
        _, data = _qget(conn)
        assert data["success"] is False

    def test_slash_help_lists_supported_commands(self):
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)

        assert handle_slash_command("/help", renderer) is True
        event, data = _qget(conn)
        assert event == "observation"
        # Must mention each supported command so the user can discover
        # them without leaving the UI.
        assert "/sh" in data["content"]
        assert "/skills" in data["content"]
        assert data["success"] is True

    def test_handle_slash_command_only_owns_web_specific_commands(self):
        """``handle_slash_command`` is the web's stateless layer — owns
        ``/help`` and ``/sh`` only. Everything else (``@<agent>``,
        ``/<skill>``, listings, not-found) is routed through
        ``try_dispatch_agent_or_skill`` so ``run`` and web share a
        single dispatcher. Test pins the surface boundary so a future
        refactor that re-adds duplicate listing logic here fails loudly.
        """
        from agent_cli.web.slash import handle_slash_command

        renderer = WebRenderer()
        # These belong to ``try_dispatch_agent_or_skill`` now.
        for msg in (
            "/skills",
            "/clear",
            "/mcp",
            "/optimize ./",
            "@",
            "@agents",
            "@explorer find x",
            "/plan some feature",
        ):
            assert handle_slash_command(msg, renderer) is False, (
                f"handle_slash_command should not catch {msg!r}"
            )


# ── Static UI ─────────────────────────────────────


class _FakeInspectorCtx:
    def __init__(self, messages):
        self._messages = messages

    def get_messages(self):
        return self._messages


class TestPromptInspectorDynamic:
    """``GET /api/debug/prompt`` — 모델 시점 틀이 읽는 스코프별 스냅샷
    (시스템·함수 스키마·꼬리·예산·스코프 사실). 대화 섹션은 없다."""

    def test_endpoint_shows_function_schemas_as_tools_sections(self):
        """native_fc (v10.2.1): 프롬프트 대신 요청 ``tools[]`` 로 간 함수 스키마가
        kind=tools 섹션으로 시스템 뒤에 보이고 토큰 합계에 든다. 대화 섹션은
        없다 (v10.7.0 — 대화는 챗이 곧 모델 시점)."""
        renderer = WebRenderer()
        schema = {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                },
            },
        }
        renderer.note_system_prompt(
            [("Role", "you are an agent")], turn=1, tools=[schema]
        )
        ctx = _FakeInspectorCtx([{"role": "user", "content": "[DJ]: hi"}])
        server = WebServer(renderer, token="t", ctx=ctx)
        data = (
            TestClient(create_app(server), base_url="http://localhost")
            .get("/api/debug/prompt?token=t")
            .json()
        )
        kinds = [s["kind"] for s in data["sections"]]
        assert kinds == ["system", "tools"]
        tool_sec = data["sections"][1]
        assert tool_sec["name"] == "function: read_file"
        assert '"description": "Read a file."' in tool_sec["text"]
        # 예산은 서버 실측만 — 아직 실측이 없으니 칸은 비어 있다
        assert data["budget"]["measured"] is False and data["budget"]["tools"] is None
        # 텍스트 방언(tools 없음)은 시스템만.
        renderer.note_system_prompt([("Role", "you are an agent")], turn=2)
        data = (
            TestClient(create_app(server), base_url="http://localhost")
            .get("/api/debug/prompt?token=t")
            .json()
        )
        assert [s["kind"] for s in data["sections"]] == ["system"]

    def test_endpoint_has_no_conversation_and_reports_budget(self, tmp_path):
        """v10.7.0: 드로어는 대화 밖만 — 대화 섹션(kind=dynamic)이 없고, 대신
        ``budget`` 이 온다. 예산은 **서버가 센 값만**(v10.18.0): 실측 전에는 칸이
        None(화면 N/A), 실측이 오면 그 합계와 칸 나눔 그대로."""
        from agent_cli.context.manager import ContextManager
        from agent_cli.providers.capabilities import ModelCapabilities

        renderer = WebRenderer()
        renderer.note_system_prompt(
            [("System Prompt", "you are an agent")],
            turn=2,
            tail=[("Session State (per-turn tail)", "## Session State\nturn 2")],
        )
        ctx = ContextManager(session_dir=tmp_path / "s")
        ctx.add({"role": "user", "content": "hello " * 50})
        caps = ModelCapabilities(
            context_window=32768, max_output_tokens=4096, supports_thinking=False
        )
        server = WebServer(
            renderer, token="t", ctx=ctx, binding=make_binding(capabilities=caps)
        )
        data = (
            TestClient(create_app(server), base_url="http://localhost")
            .get("/api/debug/prompt?token=t")
            .json()
        )
        assert data["ok"]
        kinds = [s["kind"] for s in data["sections"]]
        assert "dynamic" not in kinds
        assert kinds == ["system", "tail"]
        b = data["budget"]
        assert b["measured"] is False and b["turn"] is None
        assert [b[k] for k in ("total", "system", "tools", "tail", "convo")] == [
            None
        ] * 5
        assert b["window"] == 32768 and b["compactions"] == 0
        # 호출이 끝나 실측이 왔다 — 추정이 아니라 그 숫자 그대로
        split = {"system": 900, "tools": 0, "tail": 300, "convo": 800}
        renderer.token_usage(
            {"in": 2000, "out": 40, "context_window": 16000, "split": split}, 2
        )
        b = (
            TestClient(create_app(server), base_url="http://localhost")
            .get("/api/debug/prompt?token=t")
            .json()["budget"]
        )
        assert b["measured"] is True and b["turn"] == 2 and b["total"] == 2000
        assert {k: b[k] for k in split} == split
        assert b["window"] == 16000  # 그 호출의 창
        # split 없는 usage(옛 기록)는 실측으로 치지 않는다 — 칸을 지어내지 않는다
        renderer.token_usage({"in": 2100, "out": 1, "context_window": 16000}, 3)
        b = (
            TestClient(create_app(server), base_url="http://localhost")
            .get("/api/debug/prompt?token=t")
            .json()["budget"]
        )
        assert b["measured"] is False and b["total"] is None
        assert data["scope"] == {
            "kind": "main",
            "label": "main",
            "parent": "",
            "ended": False,
        }

    def test_tail_prev_rotates_per_scope_for_the_diff(self):
        """꼬리 diff 의 재료: 같은 스코프의 직전 스냅샷 꼬리가 ``tail_prev`` 와
        ``prev_turn`` 으로 온다. 첫 스냅샷에는 없다."""
        renderer = WebRenderer()
        renderer.note_system_prompt(
            [("S", "x")],
            turn=1,
            tail=[("Session State (per-turn tail)", "turn 1\n- a")],
        )
        server = WebServer(renderer, token="t", ctx=_FakeInspectorCtx([]))
        client = TestClient(create_app(server), base_url="http://localhost")
        d1 = client.get("/api/debug/prompt?token=t").json()
        assert d1["tail_prev"] == [] and d1["prev_turn"] is None
        renderer.note_system_prompt(
            [("S", "x")],
            turn=2,
            tail=[("Session State (per-turn tail)", "turn 2\n- a\n- b")],
        )
        d2 = client.get("/api/debug/prompt?token=t").json()
        assert d2["prev_turn"] == 1
        assert [s["text"] for s in d2["tail_prev"]] == ["turn 1\n- a"]
        assert [s["text"] for s in d2["sections"] if s["kind"] == "tail"] == [
            "turn 2\n- a\n- b"
        ]

    def test_inline_scope_reports_kind_parent_and_ended(self):
        """인라인 스코프의 드로어 머리(출처 줄)용 사실: kind·parent·종료 여부.
        종료 뒤에도 스냅샷은 남고 ``ended`` 가 참이 된다."""
        renderer = WebRenderer()
        sid = "run-1"
        renderer.begin_scope(task_id=sid, kind="run", label="review", agent="reviewer")
        try:
            renderer.note_system_prompt([("Role", "reviewer")], turn=1)
            server = WebServer(renderer, token="t", ctx=_FakeInspectorCtx([]))
            client = TestClient(create_app(server), base_url="http://localhost")
            live = client.get(f"/api/debug/prompt?token=t&task_id={sid}").json()
        finally:
            renderer.end_scope(task_id=sid)
        assert live["ok"]
        assert live["scope"]["kind"] == "run" and live["scope"]["label"] == "reviewer"
        assert live["scope"]["parent"] == "" and live["scope"]["ended"] is False
        # 종료 — 라이브 ctx 가 없었으므로 final 도 없다 → ended 는 "끝났다" 를 모른다;
        # ctx 를 등록한 스코프만 종료를 안다 (아래 테스트).
        done = client.get(f"/api/debug/prompt?token=t&task_id={sid}").json()
        assert done["ok"] and done["scope"]["kind"] == "run"

    def test_scope_with_ctx_knows_it_ended(self):
        renderer = WebRenderer()
        sid = "run-2"
        renderer.begin_scope(task_id=sid, kind="run", label="t", agent="worker")
        try:
            renderer.note_scope_ctx(
                _FakeInspectorCtx([{"role": "user", "content": "task"}])
            )
            renderer.note_system_prompt([("Role", "worker")], turn=1)
        finally:
            renderer.end_scope(task_id=sid)
        server = WebServer(renderer, token="t", ctx=_FakeInspectorCtx([]))
        data = (
            TestClient(create_app(server), base_url="http://localhost")
            .get(f"/api/debug/prompt?token=t&task_id={sid}")
            .json()
        )
        assert data["scope"]["ended"] is True
        assert data["budget"]["measured"] is False  # 실측 없이 끝난 스코프 — N/A

    def test_no_snapshot_is_not_ok_even_with_messages(self):
        """v10.7.0: 스냅샷(LLM 호출 또는 시작 캡처)이 없으면 ok=False — 대화는
        챗이 보여 주므로 드로어가 대신 그릴 것이 없다."""
        renderer = WebRenderer()
        ctx = _FakeInspectorCtx([{"role": "user", "content": "[DJ]: resumed question"}])
        server = WebServer(renderer, token="t", ctx=ctx)
        data = (
            TestClient(create_app(server), base_url="http://localhost")
            .get("/api/debug/prompt?token=t")
            .json()
        )
        assert data["ok"] is False

    def test_empty_session_no_snapshot_no_messages_is_not_ok(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="t", ctx=_FakeInspectorCtx([]))
        client = TestClient(create_app(server), base_url="http://localhost")
        assert client.get("/api/debug/prompt?token=t").json()["ok"] is False

    def test_startup_capture_populates_system_prompt_before_first_call(self):
        """Part 2: build + capture the system prompt at web startup so the
        inspector shows it before any message (the loop only captures on an
        LLM call)."""
        from agent_cli.dialects import get
        from agent_cli.providers.capabilities import ModelCapabilities
        from agent_cli.web.inspector import capture_startup_system_prompt

        caps = ModelCapabilities(
            context_window=32768,
            max_output_tokens=4096,
            supports_thinking=False,
        )
        renderer = WebRenderer()
        assert renderer.prompt_snapshot() is None  # empty before
        capture_startup_system_prompt(
            renderer,
            capabilities=caps,
            dialect=get("json_fc"),
            session_dir="",
            max_depth=2,
        )
        snap = renderer.prompt_snapshot()
        assert snap is not None and len(snap["sections"]) > 0
        names = " ".join(s["name"] for s in snap["sections"]).lower()
        assert "role" in names or "tool" in names  # real system sections

    def test_subagent_scope_stays_system_only(self):
        renderer = WebRenderer()
        # a delegate sub-agent snapshot under a task_id scope
        import threading

        renderer._thread_to_task[threading.get_ident()] = "t-1"
        renderer.note_system_prompt([("System", "subagent sys")], turn=1)
        renderer._thread_to_task.pop(threading.get_ident(), None)
        ctx = _FakeInspectorCtx([{"role": "user", "content": "should NOT appear"}])
        server = WebServer(renderer, token="t", ctx=ctx)
        client = TestClient(create_app(server), base_url="http://localhost")
        r = client.get("/api/debug/prompt?token=t&task_id=t-1")
        data = r.json()
        assert data["ok"]
        assert all(s.get("kind") == "system" for s in data["sections"])


class TestStaticUI:
    """The frontend is served from ``/`` (HTML) + ``/static/*``
    (JS/CSS). The HTML page reads ``?token=…`` from window.location;
    the static assets contain no secrets so they don't gate on auth.
    The SSE / input endpoints behind them stay token-protected.
    """

    def test_index_html_is_served(self, server_and_client):
        _, _, client = server_and_client
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        body = resp.text
        # Sanity: the page must reference the app script (SSE + input
        # flow). v7.7.0: 입장 게이트(boot.js) 제거 — 직접 로드로 복귀.
        assert "static/app.js" in body
        assert "static/style.css" in body
        # v10.116.0: 진입 파일은 ES 모듈 — 일반 스크립트로 실으면 import 가 문법 오류.
        assert '<script type="module" src="static/app.js"></script>' in body

    def test_flow_view_is_gone(self, server_and_client):
        """흐름 뷰(스윔레인) 전면 제거 — 채널 칩이 대체한다(docs/chat-ui §7).
        '이제 없어야 한다'가 계약이라 가드로 남긴다: 되살아나면 삭제한 1825줄의
        테스트 없이 부활하는 셈이다."""
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        css = client.get("/static/style.css").text
        assert 'id="team-view"' not in html
        assert 'id="vt-flow"' not in html
        assert "team_model.js" not in html and "team_view.js" not in html
        # 탭 라벨 — 주석이 아니라 **보이는 텍스트**만 본다 (설명 주석에
        # "흐름 제거" 라고 쓰면 무딘 매칭은 그걸 잡는다)
        assert ">흐름<" not in html
        for gone in ("TeamView", "showNavMiss", "$flowBtn", "$teamView"):
            assert gone not in js, gone
        assert "#team-view" not in css and ".tv-nav-miss" not in css
        # 정적 파일 자체도 사라졌다
        assert client.get("/static/team_view.js").status_code == 404
        assert client.get("/static/team_model.js").status_code == 404

    def test_queue_delivery_state_wired(self, server_and_client):
        """관측 UI 단계 3 배선: 큐 항목이 조용히 사라지지 않고 전달 상태
        영수증(✓ 주입됨 / ✕ 취소됨)을 보인다. 주입 판정은 user_message 매칭
        (기존 이벤트 추론), 승격은 개요 블록으로 자동."""
        _, _, client = server_and_client
        js = js_text()
        css = client.get("/static/style.css").text
        # leaving-item lifecycle + injected/cancelled classification
        assert "qLeaving" in js
        assert "qOnUserMsg" in js  # user_message → injected 판정
        # 내가 ✕ → 서버가 뺐다고 답한 뒤에만 취소 영수증 (v10.155.0 — 종전엔 누르는 즉시 확정)
        assert "qMyCancel" in js and "qCancelledByMe" not in js
        assert '"injected"' in js and '"cancelled"' in js
        # receipt styling present
        assert ".queue-item.q-injected" in css
        assert ".queue-item.q-cancelled" in css
        assert ".queue-state" in css

    def test_detail_panel_removed(self, server_and_client):
        """Tier-2 상세 패널 폐기(v8.15.0): 개요 응답은 본문이 인라인 렌더돼 패널이
        중복이고, 전문 드로어가 이미 side-by-side 라 '엿보기' 패널도 불필요 →
        전면 제거. 흐름 막대/화살표 클릭은 전문 드로어로 직행한다."""
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        css = client.get("/static/style.css").text
        assert 'id="detail-panel"' not in html
        for gone in ("dpPinCard", "dpPinOverview", "dpFill", "dpClose", ".dp-btn"):
            assert gone not in js, gone
        assert ".detail-panel" not in css

    def test_health_grammar_is_the_knob_state(self, tmp_path):
        """`/api/health.grammar` 는 📐 노브 상태 한 장의 `active` — 종전 별도
        `grammar_state()` 계산(중복)은 v10.45.0 에서 삭제."""
        from agent_cli.context.manager import ContextManager
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.binding_support import make_binding

        renderer = WebRenderer(session_dir=str(tmp_path))
        server = WebServer(
            renderer, token="t", ctx=ContextManager(session_dir=str(tmp_path))
        )
        client = TestClient(create_app(server), base_url="http://localhost")
        assert client.get("/api/health").json()["grammar"] is False  # 능력 미확인
        server.binding = make_binding(
            capabilities=ModelCapabilities(32768, 4096, True, supports_grammar=True)
        )
        assert client.get("/api/health").json()["grammar"] is True
        server.ctx.set_grammar_override(False)
        assert client.get("/api/health").json()["grammar"] is False
        assert not hasattr(server, "grammar_state")

    def test_agent_channel_bar_and_routing_wired(self, server_and_client):
        """대화 채널 칩 바(main/agent)로 채널을 고르고, **타임라인이 그 채널로
        걸러지며**, agent 채널이면 입력이 그 agent inbox 로 라우팅된다.

        v9.4.0 ⑥: 채널이 별도 스트림(구 ``ovChannels``)이 아니라 타임라인의
        필터가 됐다 — `agent_msg` 는 왕래 줄 카드로 그려지고 `data-ch` 가
        귀속을 싣는다. 스트림을 따로 들지 않으므로 리로드하면 replay 버퍼가
        그대로 복원한다(구조상 중복·유실이 생길 자리가 없다)."""
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        css = client.get("/static/style.css").text
        # 채널 칩 바(select 아님)
        assert 'id="ov-channels"' in html
        assert "function ovChanChip(" in js and "function ovSyncChannels(" in js
        # 채널 상태 + 핸들러
        assert 'var ovActiveChannel = "main"' in js
        assert "function ovOnAgentMsg(" in js
        assert "function ovSetChannel(" in js
        # agent_msg → 왕래 줄 렌더
        am = js.split('es.addEventListener("agent_msg"', 1)[1].split("\n  });", 1)[0]
        assert "ovOnAgentMsg(d)" in am
        # v9.23.0 런 블록: 수신은 블록 머리(없으면 ⏳ 대기), 발신은 폴백만, 질문은
        # 트레이 갱신만 — 왕래 줄 렌더러(ovRenderAgentMsg)는 사라졌다.
        om = js_fn_body(js, "ovOnAgentMsg")
        assert "claimIn(" in om and '"대기"' in om
        assert "if (!d.fallback) return;" in om
        assert "ovRenderAskTray()" in om
        assert "ovRenderAgentMsg" not in js
        # 입력 라우팅: agent 채널 + chat 이면 /api/agent/<key>/input
        sc = js_fn_body(js, "submitChatOrPrompt")
        assert 'ovActiveChannel !== "main"' in sc
        assert '"api/agent/" + encodeURIComponent(ovActiveChannel) + "/input"' in sc
        # 채널 전환이 **표시**까지 바꾼다 (⑥ 이전엔 입력 라우팅만 바뀌었다)
        # (필터와 고정 자리는 syncChannelView 한 곳 — 전환과 사라진 채널 되돌리기가 같이 쓴다)
        assert "syncChannelView()" in js_fn_body(js, "ovSetChannel")
        assert "applyChannelFilter()" in js_fn_body(js, "syncChannelView")
        # 필터의 대상은 `#messages` 직계 자식의 `data-ch` 뿐 — `data-ch` 가
        # 없는 노드(생성 중 한 줄)는 어느 채널에서나 보인다.
        f = js_fn_body(js, "applyChannelFilter")
        assert "n.hidden = ch !== ovActiveChannel" in f
        assert "if (ch)" in f  # data-ch 없는 노드는 손대지 않는다
        assert "#ov-channels" in css and ".card-run" in css

    def test_model_view_frame_follows_active_channel(self, server_and_client):
        """모델 시점 틀(v10.17.0)이 🔍 드로어를 대신한다 — 맨 위 "맨 처음 받는 것"
        과 입력창 위 "매 턴 끝에 붙는 것" 이 현재 채널의 스냅샷을 따른다
        (main → main 스코프, agent 채널 → task_id=agent key)."""
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        # 드로어·🔍 버튼은 없다 — 틀이 놓일 자리만 있다
        assert 'id="inspector"' not in html and 'id="insp-main-btn"' not in html
        assert 'id="ctx-tail"' in html and 'id="ctx-budget"' in html
        # 채널의 맨 위 카드는 Context 줄 바로 아래 고정 자리(v10.136.3)
        assert html.index('id="ctx-budget"') < html.index('id="ctx-head"')
        assert html.index('id="ctx-head"') < html.index('id="messages"')
        assert "__openInspector" not in js and "task-inspect" not in js
        # 채널 틀의 스코프: main → "", 그 외 → 채널 key
        assert 'frameMake(key, key === "main" ? "" : key, true)' in js
        assert '"?task_id=" + encodeURIComponent(f.scope)' in js
        # 채널 전환이 띠·예산 줄을 바꾼다
        assert "syncChannelView()" in js_fn_body(js, "ovSetChannel")
        assert "frameShowChannel(ovActiveChannel);" in js_fn_body(js, "syncChannelView")
        # 보던 채널이 사라져 main 으로 되돌릴 때도 같은 함수
        assert "syncChannelView()" in js_fn_body(js, "ovSyncChannels")
        # 인라인 카드(agent/skill)도 같은 틀을 갖는다
        assert "frameForCard(taskId, header, body);" in js

    def test_el_is_text_by_default_elhtml_explicit(self, server_and_client):
        """P0-6②: el() 3번째 인자는 textContent(기본이 안전 — 모델/서버 원문을
        그대로 넘겨도 마크업 실행 불가), HTML 은 elHtml() 로만 명시. 종전
        innerHTML-기본은 콜사이트마다 escapeHtml 규율이 갈려 누락=self-XSS 였다."""
        js = js_text()
        el_body = js_fn_body(js_text("dom"), "el")
        assert "textContent" in el_body and "innerHTML" not in el_body
        elh_body = js_fn_body(js, "elHtml")
        assert "innerHTML" in elh_body
        # elHtml 은 의도가 자명한 HTML 소스에만 — escapeAndFormat(마크다운)/
        # colorizeDiffBody(diff 색)/highlightDangerHtml(위험 강조) 콜사이트 존재.
        assert 'elHtml("div", ["bubble"], escapeAndFormat(' in js
        assert "colorizeDiffBody(" in js and 'elHtml("pre", ["obs-body"]' in js
        assert "highlightDangerHtml(c.command" in js
        # v9.8.0: 거부된 응답 카드(renderFailedEmission)는 제거됐다 — 원문을
        # 화면에 그리는 경로가 없어져 이 지점의 이스케이프 계약도 함께 사라졌다.
        assert "renderFailedEmission" not in js
        assert "card-failed" not in js
        # el() 텍스트 사이트에 escapeHtml 잔재(=화면에 &lt; 노출) 금지 —
        # 대표 지점: 시각 배지 / task-error. v9.4.0 ⑥: 시각은 행이 있으면
        # 줄 안(.row-time), 없으면 코너 배지(.card-time)로 가되(stampCard),
        # 어느 쪽이든 el()=textContent 경로여야 한다.
        assert 'el("span", [row ? "row-time" : "card-time"], fmtCardTime(ts))' in js
        assert 'el("div", ["task-error"], error)' in js

    def test_every_js_class_has_a_css_rule(self, server_and_client):
        """JS 가 붙이는 클래스에 **CSS 규칙이 있는가** — 정적 가드 (v9.8.0).

        감사에서 이 부류가 셋 나왔다: `.tv-nav-hl`(점프 하이라이트가 아예 안
        보였는데 브라우저 TC 는 클래스 부착만 검사해 초록), `.args`(미지 도구
        JSON 이 UA 기본 `<pre>` 로 떨어져 카드를 가로로 뚫음), `.hd-chip[hidden]`
        (가드 누락). **소스만 봐서는 안 보이고 스크린샷으로도 안 잡히는** 부류라
        사람이 아니라 기계가 봐야 한다.

        허용목록은 "규칙이 없어도 맞는" 것들 — 의미 훅이거나 부모에서 상속받는다.
        새로 추가하려면 **왜 스타일이 없어도 되는지**를 여기 적어야 한다."""
        import re

        _, _, client = server_and_client
        js = js_text()
        css = client.get("/static/style.css").text
        html = client.get("/").text

        unstyled_ok = {
            # 의미 훅 — 트레이의 확인 항목(.ask-item 의 스타일을 그대로 쓴다, 6d)
            "ask-confirm",
            "task-empty-note",
            # 마크다운 본문 래퍼 — 안의 h1/ul/pre 가 요소 선택자로 스타일된다
            "md",
            # 생성 중 줄의 라벨 — 부모 `.gen` 의 색/폰트를 그대로 쓴다
            "gen-label",
            # 트리의 자식 컨테이너 — 위치/여백은 부모 `.dl-row` 가 정한다
            "dl-kids",
            # 정규식 산물(문자열 연결로 만들어지는 조각)
            "c",
            "kind",
            "cls",  # 인스펙터 sectionHtml(s, cls, …) 의 `class="insp-sec " + cls`
        }

        used = set()
        for m in re.finditer(
            r"\b(?:el|elHtml|makeRow|sysLine)\s*\([^;]{0,400}?\[([^\]]*)\]",
            js,
            re.DOTALL,
        ):
            used |= {
                x.strip().strip("\"'")
                for x in m.group(1).split(",")
                if x.strip().startswith(('"', "'"))
            }
        for m in re.finditer(r"classList\.(?:add|toggle|remove)\(([^)]*)\)", js):
            used |= {
                x.strip().strip("\"'")
                for x in m.group(1).split(",")
                if x.strip().startswith(('"', "'"))
            }
        for m in re.finditer(r'class="([^"]+)"', js + html):
            used |= set(m.group(1).split())
        used = {c for c in used if c and re.fullmatch(r"[a-z][a-z0-9-]*", c)}

        defined = set(re.findall(r"\.([a-z][a-z0-9-]*)", css))
        missing = sorted(used - defined - unstyled_ok)
        assert not missing, (
            f"JS/HTML 이 쓰는데 CSS 규칙이 없는 클래스: {missing}\n"
            f"규칙을 쓰거나, 스타일이 없어도 되는 이유를 unstyled_ok 에 적으세요."
        )

    def test_every_emitted_event_has_a_listener(self, server_and_client):
        """`_emit` 하는 이벤트에 **프론트 리스너가 있는가** — 정적 가드 (v9.8.0).

        `status` 가 이렇게 죽어 있었다: 리스너 0개인데 호출 10곳이라 "Max turns
        도달"로 런이 멈춰도 웹엔 이유가 없었고 HTTP 재시도가 전부 암전이었다.
        같은 병을 `agent_mail_hint`(v5.18.2)·`stream_stall`(v8.60.0) 이 각각
        일회성으로 막았는데 **일반 경로는 안 닫혀 있었다** — 세 번째가 나온 뒤에야
        이 가드를 만든다.

        `cli_only` 는 "웹이 안 듣는 게 맞다"고 **선언한** 것들. 선언이 없으면
        실패한다 — 조용히 버려지는 것과 일부러 안 듣는 것을 가른다.

        **리스너는 이벤트 이름을 리터럴로 써야 한다.** 표로 접어
        `[[ev, ce]].forEach(p => es.addEventListener(p[0], …))` 같이 쓰면 몇 줄은
        줄지만 이 가드가 그 리스너들을 못 보게 되어 조용히 무력해진다(실제로
        중계 5개를 접었다가 여기서 잡혔다). 20줄보다 가드가 값지다."""
        import re

        js = js_text()
        web_src = (
            pathlib.Path(agent_cli.__file__).parent / "render" / "web.py"
        ).read_text()

        cli_only = {
            # 부트스트랩이 uvicorn 보다 먼저 돌아 브라우저가 붙기 전에 끝난다
            "model_detected": "서버 기동 전에 방출 — 웹에 도달 불가",
            "model_loaded": "서버 기동 전에 방출 — 웹에 도달 불가",
        }

        emitted = set(re.findall(r'_emit\(\s*"([a-z_]+)"', web_src))
        emitted |= set(
            # 슬롯 이름은 f-string 일 수 있다 (`knob:<name>`, v10.43.0)
            re.findall(r'set_sticky\(\s*f?"[^"]*"[^,]*,\s*"([a-z_]+)"', web_src)
        )
        # f-string / 직접 큐 삽입 경로
        emitted |= {
            "stream_tick",
            "thinking_tick",
            "tool_tick",
        }  # _emit(f"{kind}_tick", …)
        emitted |= {
            "snapshot_end"
        }  # register_connection 이 스냅샷 끝에 넣는다 (v10.8.1)
        emitted |= {"transcript_truncated", "identity", "viewers"}  # snapshot 삽입

        # `(?<![A-Za-z$_])` 필수 — 없으면 `$messages.addEventListener("scroll")`
        # 의 "es." 까지 물어 SSE 리스너로 오인한다.
        listened = set(
            re.findall(r'(?<![A-Za-z$_])es\.addEventListener\(\s*"([a-z_]+)"', js)
        )

        dropped = sorted(emitted - listened - set(cli_only))
        assert not dropped, (
            f"방출하는데 프론트가 안 듣는 이벤트: {dropped}\n"
            f"리스너를 붙이거나, 안 들어도 되는 이유를 cli_only 에 선언하세요."
        )
        orphan = sorted(listened - emitted)
        assert not orphan, f"방출되지 않는 이벤트의 리스너: {orphan}"

    def test_append_to_timeline_always_carries_a_scope(self, server_and_client):
        """루트에 카드를 붙이는 호출은 **예외 없이 스코프를 날라야** 한다.

        DESIGN.md §8.5 가 이걸 규율로 적어뒀다 — *"호출부가 task_id 를 안 주면
        소용이 없다"*. 실제로 세 번 새어 나갔다(사용자 입력·거부된 응답·무진전
        줄). 규율을 정적 검사로 바꾼다."""
        import re

        js = js_text()
        bad = [
            m.group(0)
            for m in re.finditer(r"appendToTimeline\(([^)]*)\)", js)
            if "," not in m.group(1) and "function" not in m.group(1)
        ]
        assert not bad, (
            f"스코프 없이 호출된 appendToTimeline: {bad}\n"
            f'main 에 두려면 명시적으로 "" 를 넘기세요.'
        )

    def test_no_markup_passed_to_text_el(self, server_and_client):
        """el() 오용 **자동 탐지** (v8.42.3): 3번째 인자에 HTML 마크업이 섞이면
        textContent 라 화면에 태그가 문자 그대로 노출된다 — 실제로
        ``renderObservation`` 의 ``<span class="icon">✓</span> shell`` 이 그렇게
        새어 화면에 raw 로 찍혔다(v8.36.0 el/elHtml 분리 때 놓친 콜사이트).

        종전엔 콜사이트 전수를 **손으로** 감사해 놓쳤으므로, 이제 소스를 파싱해
        기계적으로 막는다: el( 호출 본문에 마크업 리터럴이나 HTML 생성 함수
        결과가 있으면 실패 → elHtml 을 쓰라는 신호."""
        import re

        js = js_text()

        def _el_call_bodies(src):
            """``el(`` 호출의 인자 본문을 괄호 균형으로 추출 (elHtml 은 제외 —
            \b 경계가 ``elHtml(`` 을 걸러낸다)."""
            for m in re.finditer(r"\bel\(", src):
                i, depth = m.end(), 1
                start = i
                while i < len(src) and depth:
                    if src[i] == "(":
                        depth += 1
                    elif src[i] == ")":
                        depth -= 1
                    i += 1
                yield src[: m.start()].count("\n") + 1, src[start : i - 1]

        markup = re.compile(r"[\"'`]\s*<\s*(span|div|b|i|code|pre|em|strong|a|ul|li)\b")
        html_fns = re.compile(
            r"(escapeAndFormat|colorizeDiffBody|highlightDangerHtml|markdownInline"
            r"|restoreCodeFences|ovUserHtml|ovRespHtml|ovActHtml|ovChanChip)\("
        )
        offenders = [
            (line, " ".join(body.split())[:100])
            for line, body in _el_call_bodies(js)
            if markup.search(body) or html_fns.search(body)
        ]
        assert not offenders, (
            "el() 에 HTML 을 넘긴 콜사이트 — elHtml() 로 바꿀 것:\n"
            + "\n".join(f"  L{ln}: el({b}..." for ln, b in offenders)
        )

    def test_observation_body_uses_elhtml(self, server_and_client):
        """관찰 **본문**은 마크업(diff 색상 span / 마크다운)이라 elHtml 경유여야
        한다 — el() 은 textContent 라 마크업이 문자 그대로 노출된다(v8.42.3
        수리의 회귀 지점).

        v9.4.0 ③: 헤더(obs-head)는 행(.row)으로 바뀌었고, 행의 아이콘·도구명은
        **텍스트**라 el() 이 맞다(마크업이 없으니 elHtml 이면 오히려 주입 표면).
        그래서 핀의 대상이 헤더 → 본문으로 옮겨간다."""
        js = js_text()
        import re

        body = js_fn_body(js, "renderObservation")
        assert re.search(r'elHtml\(\s*"pre",\s*\["obs-body"\]', body), (
            "obs-body 가 elHtml 경유가 아님 — diff 색상 span 이 문자로 노출된다"
        )
        assert re.search(r'elHtml\(\s*"div",\s*\["obs-body", "obs-md"\]', body), (
            "agent 관찰의 마크다운 본문이 elHtml 경유가 아님"
        )
        # 행 자체는 텍스트 — makeRow 가 el() 로 만든다(주입 표면 없음)
        assert "makeRow(" in body

    def test_fetch_failure_head_makes_a_cause_chip(self, server_and_client):
        """v10.118.0: fetch 실패 첫 줄 `Fetch failed (<cause>): <url>` 에서 원인을 뽑아
        머리 행에 `.obs-cause` 칩을 단다 — 레코드 필드가 아니라 문구의 첫 줄이 문법
        (tools/fetch.py `failure_text`). 칩은 텍스트(el)이고 실패 토큰으로 그린다."""
        _, _, client = server_and_client
        js = js_text("cards")
        chip = js_fn_body(js, "fetchCauseChip")
        assert 'tool !== "fetch"' in chip
        assert 'el("span", ["obs-cause"], m[1])' in chip
        assert "const FETCH_FAILED_HEAD = /^Fetch failed \\(([a-z-]+)\\): \\S+$/;" in js
        body = js_fn_body(js, "renderObservation")
        assert "fetchCauseChip(tool, content, d.success)" in body
        assert "step.badges.appendChild(cause)" in body  # 스텝 머리(접힌 채 보임)
        assert "attach ? null : cause" in body  # 단독 카드면 관찰 행의 꼬리 칸
        css = client.get("/static/style.css").text
        block = css.split(".obs-cause {", 1)[1].split("}", 1)[0]
        assert "var(--fail)" in block and "var(--fail-soft-border)" in block

    def test_action_detail_wraps_long_paths(self, server_and_client):
        """긴 절대경로(공백 없음)가 카드 박스를 넘지 않도록 줄바꿈 규칙 —
        read_file/edit_file 액션 상세가 가로로 삐져나가던 것 수리(v8.42.3).
        형제 요소(.obs-body/.action-shell/.card-error)는 이미 규칙 보유."""
        _, _, client = server_and_client
        css = client.get("/static/style.css").text
        block = css.split(".action-detail {", 1)[1].split("}", 1)[0]
        assert "overflow-wrap: anywhere" in block, ".action-detail 줄바꿈 규칙 없음"

    def test_open_row_summary_becomes_body(self, server_and_client):
        """v10.119.2: 펼친 줄은 요약 칸이 본문으로 바뀐다 — 첫 줄이 두 번 보이던
        것. 숨김은 **본문을 가진 줄만**(스텝 머리는 `.open` 을 받아도 본문이 형제라
        요약이 남는다). 화면 단정은 tests/browser/test_card_rendering.py."""
        _, _, client = server_and_client
        css = client.get("/static/style.css").text
        assert ".row.open:has(> .row-body) > .s { display: none; }" in css
        # 첫 행 3열 고정 — 없으면 .x 가 1fr 칸을 먹고 본문이 둘째 행으로 밀린다
        assert (
            ".row.open > .row-body { grid-row: 1; grid-column: 3; margin-top: 0; }"
            in css
        )
        # 최종답 생각만의 옛 숨김(visibility)은 일반 규칙에 흡수됐다
        assert ".row.final-think.open > .s" not in css

    def test_agent_icon_per_key_wired(self, server_and_client):
        """agent 아이콘이 key 별 결정적(ovAgentIcon) — ovAgentLabel 이 고정 🤝 대신
        이를 쓴다. 서버(agent_icon) parity 는 test_app_markdown 이 강제.
        서버 scope_start 도 agent_icon 으로 라벨을 짓는다."""
        js = js_text()
        assert "var OV_AGENT_ICONS" in js and "function ovAgentIcon(" in js
        lbl = js_fn_body(js, "ovAgentLabel")
        assert "ovAgentIcon(key)" in lbl
        assert '"🤝 " +' not in lbl  # 고정 악수 아이콘 제거
        # 서버 스윔레인/주체배지 라벨(scope_start)도 per-key agent_icon
        import inspect

        from agent_cli.render.web import WebRenderer

        assert "agent_icon(key)" in inspect.getsource(WebRenderer.begin_agent_work)

    def test_agent_status_dot_on_channel_chip(self, server_and_client):
        """v8.32.0 개요 ambient 줄 제거(ctx%·뷰어·모델 헤더 중복). v8.33.0:
        에이전트 상태 dot 을 채널 칩(agent 탭)에 직접 — 흐름-탭 dots 통합."""
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        css = client.get("/static/style.css").text
        # 채널 칩 안에 상태 dot (흐름-탭 dots 제거)
        chip = js_fn_body(js, "ovChanChip")
        assert '"ov-dot "' in chip or "ov-dot " in chip
        assert ".ov-dot" in css
        assert 'id="vt-flow-dots"' not in html
        assert "ovRenderTabDots" not in js and ".vt-dots" not in css
        # 구 ambient 완전 제거
        assert "ovAmbient" not in js
        assert ".ov-ambient" not in css and "ovOnCtx" not in js

    def test_channel_states_and_dead_and_kill_resume_wired(self, server_and_client):
        """agent-channels 4단계: 채널 칩 상태(busy·dead) + 죽은 agent
        입력 비활성/사망고지(⑤) + kill/resume 컨트롤(I-1). (🔔 안본회신 배지는
        v8.31.0 에서 제거 — replay inflation 으로 '글 수'처럼 보여 폐기.)"""
        _, _, client = server_and_client
        js = js_text()
        css = client.get("/static/style.css").text
        # 🔔 안본회신 배지·상태는 제거됨
        assert "ovChanUnread" not in js
        assert "ov-ch-n" not in css
        chip = js_fn_body(js, "ovChanChip")
        # v9.8.0: ❓ 배지 제거 — dot 이 이미 상태를 말해 한 칩 안에서 같은
        # 사실을 두 기호로 말했다. dot 은 남는다(상태 — idle/busy/dead).
        assert "ov-ch-q" not in chip
        # waiting dot 은 없앴다 (v9.13 비동기) — 질문 중에도 에이전트는
        # busy 거나 idle 이고, 질문은 dot 이 아니라 ❓ 트레이가 알린다.
        assert '"w"' not in chip
        # 죽은 agent: 입력 비활성 + 사망 고지(⑤)
        aci = js_fn_body(js, "ovApplyChannelInput")
        assert "ovActiveDead()" in aci
        assert "$input.disabled = dead" in aci
        assert "has exited" in aci
        # resume 컨트롤(I-1) — 칩의 ↻ → /api/agent/<key>/resume. ✕(kill)·■(stop)은 v10.142.0 부터
        # 칩이 아니라 채널 머리에 있다(`ovRenderChannelHead` → /api/agent/<key>/{stop,kill}).
        assert '"resume"' in chip and '"kill"' not in chip
        assert '"/" +' in js and 'ctl.getAttribute("data-act")' in js
        head = js_fn_body(js, "ovRenderChannelHead")
        assert 'data-act="stop"' in head and 'data-act="kill"' in head
        # 채널 칩 상태 스타일
        assert ".ov-ch.dead" in css and ".ov-ch-ctl" in css

    def test_global_ask_tray_wired(self, server_and_client):
        """agent-channels 3단계: **주소가 사람인 열린 질문**을 채널 무관
        글로벌 트레이로 노출·답변·닫기. 답은 질문 번호의 길
        (/api/questions/<q-N>/answer|close, 6b), 질문이 닫히면 자동 제거
        (열린 질문 목록 sticky ``open_questions`` 가 진실원)."""
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        css = client.get("/static/style.css").text
        assert 'id="ask-tray"' in html
        # 트레이의 진실원은 열린 질문 목록 하나다(6b) — 명단 행에서 읽지 않는다.
        assert "var ovAskTray" not in js
        assert 'es.addEventListener("open_questions"' in js
        assert "function ovRenderAskTray(" in js and "function ovSubmitAsk(" in js
        rt = js_fn_body(js, "ovRenderAskTray")
        assert "ovQuestions" in rt and "t.open_questions" not in rt
        assert "waiting_ask" not in rt
        # 명단 갱신마다 재렌더(이름표)
        onr = js_fn_body(js, "ovOnRoster")
        assert "ovRenderAskTray()" in onr
        # 답·닫기 라우팅: 질문 번호의 길
        pq = js_fn_body(js, "ovPostQuestion")
        assert '"api/questions/" + encodeURIComponent(qid) + "/" + action' in pq
        assert "answer_id" not in js
        assert ".ask-item" in css and ".ask-answer" in css

    def test_task_group_collapse_from_any_position_wired(self, server_and_client):
        """기능② 배선 (동작 계약은 tests/browser 가 검증): 헤더+본문
        양쪽 토글 + sticky 헤더."""
        _, _, client = server_and_client
        js = js_text()
        css = client.get("/static/style.css").text
        fn = js_fn_body(js, "ensureTaskGroup")
        assert "toggleTaskGroup" in fn
        assert 'header.addEventListener("click", toggleTaskGroup)' in fn
        assert "e.target === body" in fn  # 본문 여백 클릭만 접기
        # sticky 헤더 (긴 카드 스크롤 시 접기 컨트롤 상시 도달)
        head_css = css.split(".card-task-group .task-header {", 1)[1].split("}", 1)[0]
        assert "position: sticky" in head_css
        # ★먹통 회귀 가드 (v7.13.2): sticky 헤더에 smooth scrollIntoView 를
        # 부르면 스트리밍 scrollToBottom 과 스크롤 위치가 진동해 UI 먹통
        # (사용자 보고, run delegate 카드). sticky 가 이미 헤더를 상단에
        # 붙이므로 scrollIntoView 는 불필요·유해 — toggle 에서 제거된 상태여야.
        toggle = fn.split("function toggleTaskGroup(", 1)[1].split(
            "header.addEventListener", 1
        )[0]
        assert "header.scrollIntoView" not in toggle  # 실제 호출(코멘트 제외)

    def test_nested_scope_card_wired_into_parent_body(self, server_and_client):
        """중첩 스코프 카드 계층 배선 (동작 계약은 tests/browser). 자식 카드는
        루트가 아니라 부모 body 로 — 이전엔 ensureTaskGroup 이 무조건
        ``$messages.appendChild`` 라서 skill 안의 skill/run 카드가 형제로 붙어
        계층이 사라졌다."""
        _, _, client = server_and_client
        js = js_text()
        css = client.get("/static/style.css").text
        fn = js_fn_body(js, "ensureTaskGroup")
        # v9.8.0: `finishCard(card, {task_id: parent}, 자기채널)` — 중첩 위치는
        # 부모가, 채널 귀속은 자기가 정한다. 종전엔 append 뒤에 `data-ch` 를
        # 다시 칠했다.
        assert "finishCard(card, { task_id: parent }" in fn
        assert "$messages.appendChild(card)" not in fn  # 루트 직결 회귀 가드
        # scope_start 핸들러가 parent 를 실제로 넘겨야 배선이 산다.
        handler = js.split('es.addEventListener("scope_start"', 1)[1].split(
            'es.addEventListener("scope_status"', 1
        )[0]
        assert "d.parent" in handler
        assert "noteScopeStart(" in handler
        # 접힌 부모가 라이브 자식을 숨기지 않도록 전용 표시 요소 + 스타일.
        assert "task-sub" in js and ".card-task-group .task-sub" in css

    def test_app_js_is_served(self, server_and_client):
        _, _, client = server_and_client
        resp = client.get("/static/app.js")
        assert resp.status_code == 200
        assert resp.headers["content-type"].split(";")[0] in _JS_MIME
        body = js_text()
        # Critical wires must be present.
        assert "EventSource" in body
        assert "api/stream" in body
        assert "api/input" in body
        assert "token" in body
        # The SSE must be released when the page is hidden (navigation / tab
        # close / bfcache) so the server stops counting a departed viewer and
        # idle-reap can fire; bfcache restore reloads for a fresh connection.
        assert "pagehide" in body
        assert "es.close()" in body
        assert "pageshow" in body
        # edit_file is flat-native (one op, no `edits` array) — the action card
        # must NOT count a non-existent `edits` array (that always read 0 →
        # "(0 edits)"); it shows the op/ref instead.
        assert "editCount" not in body

    def test_every_module_is_served_as_javascript(self, server_and_client):
        """v10.116.0: 진입 파일이 import 하는 모듈 전부가 200 + JS MIME 으로 서빙된다.
        브라우저는 모듈 스크립트를 JS MIME 이 아니면 거부한다(일반 스크립트와 달리
        관대하지 않다) — 서빙 쪽 MIME 이 바뀌면 화면 전체가 조용히 안 뜬다."""
        _, _, client = server_and_client
        names = module_order()
        # v10.117.0: 첫 모듈은 boot — 주소창의 ?token= 을 다른 모듈의 fetch 전에 걷는다.
        assert names[0] == "boot"
        for name in names:
            assert (STATIC / "js" / f"{name}.js").is_file(), name
            resp = client.get(f"/static/js/{name}.js")
            assert resp.status_code == 200, name
            assert resp.headers["content-type"].split(";")[0] in _JS_MIME, name
        # 실리지 않는 모듈 파일이 없다 — js/ 에 둔 파일은 전부 적재 순서에 있다.
        on_disk = sorted(p.stem for p in (STATIC / "js").glob("*.js"))
        assert on_disk == sorted(names)
        assert client.get("/static/js/nope.js").status_code == 404

    def test_copy_ui_wired(self, server_and_client):
        """v10.8.0: export(📤·선택 모드·HTML/Jira) 는 사라지고 **복사**가 대신한다 —
        헤더의 ⧉(대화 전체, 마크다운)와 카드마다 ⧉. 프런트↔백 계약: export
        엔드포인트를 더 부르지 않고, 카드 마크다운 레지스트리가 실재한다."""
        _, _, client = server_and_client
        html = client.get("/").text
        assert 'id="copy-all-btn"' in html
        for el_id in ("export-btn", "export-bar", "export-all", "export-jira-form"):
            assert f'id="{el_id}"' not in html, el_id
        js = js_text()
        assert "api/export" not in js
        assert "function cardMarkdown(" in js and "function timelineMarkdown(" in js
        assert "window.__cardMarkdown" in js  # 브라우저 테스트가 읽는 공개면
        assert "attachCopy(cardEl)" in js  # finishCard 한 곳에서 모든 카드에
        assert "function copyToClipboard(" in js  # 클립보드 헬퍼는 하나
        css = client.get("/static/style.css").text
        assert ".card-copy" in css
        assert (
            "#export-bar" not in css and ".exp-" not in css and "export-mode" not in css
        )
        # `hidden` 전역 가드(v9.8.0) — 네 번 재발한 사고의 단일 수리
        assert "[hidden] { display: none !important; }" in css
        assert "__showTimeline" not in js

    def test_export_endpoints_are_gone(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/export/jira/targets?token=testtoken").status_code == 404
        assert (
            client.post("/api/export/html?token=testtoken", json={}).status_code == 404
        )
        assert (
            client.post("/api/export/jira?token=testtoken", json={}).status_code == 404
        )
        import importlib

        import pytest

        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("agent_cli.integrations")

    def test_header_knob_chips_wired(self, server_and_client):
        # 헤더 배선 계약: 토큰 상세(#token-usage)는 헤더에 상시 노출(구 ctx 게이지
        # 칩·팝오버 폐기). 세션 노브 칩은 v10.45.0 부터 마크업이 아니라 app.js 의
        # 렌더러가 GET api/knobs 의 상태로 `#knobs`(칩)·`#knobs-header`(토글)에
        # 그린다 — 손으로 적은 칩 마크업·칩별 IIFE 가 되살아나면 표 밖의 두 번째
        # 정의가 돌아온 것.
        _, _, client = server_and_client
        html = client.get("/static/index.html").text
        assert 'id="token-usage"' in html and 'id="chip-ws"' in html
        # 방 제목 자리 (v10.71.0) — ready.title 이 채우고 탭 제목도 바꾼다
        assert 'id="room-title"' in html
        # 서버 칩 (v10.144.0) — 보드 카드의 🖥 칩과 같은 모양, title 로 무엇인지
        assert 'id="chip-endpoint"' in html
        sse = client.get("/static/js/sse.js").text
        assert '"🖥 " + d.endpoint' in sse and '"Server: " + d.endpoint' in sse
        # v10.74.1: 제목은 자기 줄 — flex-wrap 헤더에서 basis 100% 가 칩·노브·아이콘을
        # 다음 줄로 내린다. 36ch 상한이 돌아오면 제목이 다시 칩 줄에 섞인 것.
        css = client.get("/static/style.css").text
        block = css.split(".hd-title {", 1)[1].split("}", 1)[0]
        assert "flex: 0 0 100%" in block and "max-width: 100%" in block
        assert "36ch" not in block
        assert 'id="chip-ctx"' not in html and 'id="ctx-popover"' not in html
        assert 'id="knobs"' in html and 'id="knobs-header"' in html
        for old in (
            "compaction-wrap",
            "maxagents-wrap",
            "stall-wrap",
            "thinking-wrap",
            "grammar-wrap",
            "auditor-wrap",
            "confirm-mode-btn",
            "think-enable",
            "grammar-mode",
        ):
            assert old not in html, old
        assert 'id="mcp-wrap"' in html  # 🔌 는 노브가 아니다(읽기 전용) — 마크업 유지
        js = js_text()
        assert "knob-btn" in js  # 노브 칩 토글(문서 위임 — 생성된 칩에도 듣는다)
        assert '"knob-" + name + "-wrap"' in js and '"knob-" + d.name' in js
        # v9.8.0: 헤더의 💭 세그먼트 제거 — 생성 중 줄이 같은 숫자를 이미 보여
        # 화면에 두 번 있었다. 되살아나면 그 중복이 돌아온 것이므로 부재를 고정.
        assert "tok-think" not in js
        assert "tok-think" not in html
        # v8.57.1: 보따리 제거 — 좁은 창은 flex-wrap 자동 줄바꿈으로 항상 노출
        assert "pouch" not in html and "pouch" not in js
        css = client.get("/static/style.css").text
        assert ".hd-chip" in css and ".knob-btn" in css
        # v10.47.1: 헤더 모델 박스(#info)는 🤖 노브 칩과 중복이라 삭제; 최종 답
        # 카드에는 "✔ complete" 표식
        assert 'id="info"' not in html and "#info" not in css
        assert '"final-tag"' in js and "✔ complete" in js and ".final-tag" in css
        # 🔔/🧵 보고는 첫 줄이 머리줄 — v10.74.1 부터 모든 관찰이 첫 줄이라 예외 표가 없다
        assert "REPORT_HEAD" not in js and "lines[0].replace(/^Observation:" in js
        # 칩 CSS 도 id 별 규칙이 아니라 공통 — 묶음 그리드·헤더 토글·설명 줄
        assert ".knob-pop.is-group:not([hidden])" in css
        assert ".knob-toggle.on" in css and ".knob-note" in css
        for old in (
            "#stall-pop",
            "#grammar-info",
            "#thinking-wrap",
            "#confirm-mode-btn",
        ):
            assert not re.search(rf"^{re.escape(old)}", css, re.MULTILINE), old

    def test_mail_waits_in_the_input_queue(self, server_and_client):
        """v10.51.0: main 앞 메일은 입력창 위 대기열에 사용자 요청과 같은 줄로
        선다 — 도착 힌트(`agent_mail`)와 깨우기 카드(`agent_wake`)는 없다. 메일
        줄은 취소 버튼이 없고, 유예(놀 때 깜빡임 방지) 뒤에야 그리며, 빠지면
        곧 주입이다."""
        server, renderer, _ = server_and_client
        js = js_text()
        for gone in (
            '"agent_mail"',
            '"agent_wake"',
            "renderAgentMail",
            "renderAgentWake",
        ):
            assert gone not in js, gone
        assert "Q_MAIL_GRACE_MS" in js and "qVisible" in js
        assert "!it.mail && it.conn_id === session.connId" in js  # 메일은 취소 불가

        server.mail_source = lambda: [
            {
                "id": "mail-1",
                "conn_id": "",
                "nickname": "job",
                "text": "🧵 job #1",
                "mail": True,
            }
        ]
        server.enqueue("c1", "user ask")
        snap = server.queue_snapshot()
        assert [it.get("mail", False) for it in snap] == [False, True]
        server.broadcast_queue()
        payload = renderer.hub.sticky_payload("queue")
        assert payload["pending"][-1]["nickname"] == "job"

    def test_agent_work_carries_the_item_id(self, server_and_client):
        """런의 이름표는 그 런을 연 배달의 id 다 (v10.77.0) — 종전 0-based
        ``index`` (v9.7.0 오프바이원 수리)는 순번과 함께 사라졌다."""
        _, renderer, _client = server_and_client
        renderer.begin_agent_work(key="agt-x", item="u-1", profile="p", message="m")
        payload = next(d for e, d in renderer.hub.events if e == "scope_start")
        assert payload["item"] == "u-1" and payload["task_id"] == "agt-x#u-1"
        assert "index" not in payload

    def test_echo_draws_the_users_bubble(self, server_and_client):
        """사람의 말로 연 차례는 말풍선 하나 — 메일이 연 런은 펌프가 ``echo`` 를 부르지 않는다(v10.51.0, 그 런의
        관찰 줄이 메일이다; `tests/test_pump.py` 의 메일 런)."""
        from unittest.mock import MagicMock

        from agent_cli.web.surface import WebSurface

        renderer = MagicMock()
        ctx = MagicMock(next_ordinal=7)
        surface = WebSurface(
            renderer=renderer,
            server=MagicMock(),
            ctx=ctx,
            binding=MagicMock(),
            dispatch=None,
        )
        surface.echo({"text": "hi", "nickname": "dj"})
        renderer.push_user_message.assert_called_once_with(
            "[dj]: hi", author="dj", hidx=7, media=None
        )

    def test_agent_conversation_clear_wired(self, server_and_client):
        """kill=정리 계약: 서버의 ``agent_cleared`` 를 받아 그 key 의 왕래
        줄·트레이를 지운다 — 안 지우면 부활 시 conversation.jsonl 재생이
        같은 대화를 두 번 그린다.

        v9.4.0 ⑥: 왕래가 별도 스트림이 아니라 타임라인의 카드가 됐으므로
        비우는 곳도 DOM 이다."""
        js = js_text()
        assert '"agent_cleared"' in js  # SSE 리스너
        assert "ovOnAgentCleared(" in js  # 채널 정리로 라우팅
        cleared = js_fn_body(js, "ovOnAgentCleared")
        # v9.23.1: `agent_msg` 에서 나온 것만 — 머리 항목·답 없음 회신 줄·대기 줄.
        # 블록은 스코프·턴 이벤트라 서버 버퍼에 남고, resume 재생이 머리를 되돌린다.
        assert ".run-head > .run-item" in cleared and "c.remove()" in cleared
        assert ".run-body > .card-no-reply" in cleared
        assert ".card-queued[data-ch=" in cleared
        assert "delete runBySeq" not in cleared and "delete runBlocks" not in cleared
        assert "ovRenderAskTray()" in cleared  # 트레이 재렌더

    def test_agent_observation_renders_markdown(self, server_and_client):
        # An agent observation is a subagent's prose answer → it must be
        # markdown-rendered (escapeAndFormat → .obs-md div), not the raw <pre>
        # the other (monospace) tool outputs use. Guard the branch + style so
        # it can't silently regress to the unreadable raw blob.
        _, _, client = server_and_client
        js = js_text()
        assert '=== "agent"' in js
        assert "obs-md" in js and "escapeAndFormat" in js
        css = client.get("/static/style.css").text
        assert ".obs-body.obs-md" in css

    def test_style_css_is_served(self, server_and_client):
        _, _, client = server_and_client
        resp = client.get("/static/style.css")
        assert resp.status_code == 200
        assert "text/css" in resp.headers["content-type"]

    def test_theme_tokens_and_picker_wired(self, server_and_client):
        """Multi-theme design-token system + a working theme picker. Guards that
        a future edit can't silently (a) reintroduce raw colors in the body,
        (b) drop a curated theme block, or (c) break the picker / FOUC wiring."""
        import re

        _, _, client = server_and_client
        css = client.get("/static/style.css").text
        html = client.get("/").text
        js = js_text()

        # :root base (= slate) + every curated theme defines tokens
        assert ":root {" in css
        for theme in ("midnight", "terminal", "amber", "light"):
            assert f':root[data-theme="{theme}"]' in css, f"missing theme: {theme}"
        # borders are translucent hairlines in the dark base (the refined look)
        assert "--border: rgba(255,255,255,.07)" in css
        # body is fully tokenized — no raw hex colors after the token block
        body = css[css.index("* { box-sizing") :]
        assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", body), "raw hex leaked into body"
        # no token resolves to another var() (the self-reference bug)
        tok = css[css.index(":root {") : css.index("* { box-sizing")]
        assert not re.findall(r"--[\w-]+:\s*var\(", tok), "token self-reference"
        # FOUC-prevention applies a saved/default theme before paint
        assert "agentcli_theme" in html and "data-theme" in html
        assert '"amber"' in html  # default theme in the inline script
        # picker: button + menu container + JS that builds it from the theme list
        assert 'id="theme-btn"' in html and 'id="theme-menu"' in html
        assert 'getElementById("theme-menu")' in js and "agentcli_theme" in js
        assert 'id: "midnight"' in js and 'id: "terminal"' in js

    def test_pre_code_does_not_let_inline_code_bleed_through(self, server_and_client):
        # ``<pre class="code"><code>...</code></pre>`` is how the markdown
        # pipeline wraps fenced blocks. ``.card code`` styles inline
        # backticks with a LIGHT background — without a reset it plates
        # over the dark slab the parent ``pre.code`` paints, and the
        # ``#e5e7eb`` text inherited from ``pre.code`` becomes nearly
        # invisible (light-on-light). This was the user-reported "gray
        # text on white" leak in markdown fenced blocks.
        _, _, client = server_and_client
        css = client.get("/static/style.css").text
        # The reset rule MUST exist and MUST kill the inline background
        # when the code element is nested in pre.code.
        assert ".card pre.code code" in css, (
            "missing reset rule: .card code would override pre.code's "
            "dark slab and hide the text"
        )
        # And the reset must zero out the background — anything other
        # than transparent / inherit would re-introduce the same bug
        # with a different value.
        idx = css.find(".card pre.code code")
        block = css[idx : idx + 200]
        assert "background: transparent" in block, block

    def test_static_responses_set_no_cache(self, server_and_client):
        # Editable installs ship live source for /static/*; without an
        # explicit Cache-Control header the browser falls back to
        # heuristic caching and stale CSS / JS lingers across edits.
        # All three frontend endpoints must carry no-cache so a server
        # restart is the only revalidation the operator has to perform.
        _, _, client = server_and_client
        for path in ("/", "/static/app.js", "/static/style.css"):
            resp = client.get(path)
            assert resp.status_code == 200, path
            cc = resp.headers.get("cache-control", "")
            assert "no-cache" in cc, f"{path}: missing no-cache (got {cc!r})"


# ── Auth ──────────────────────────────────────────


class TestAuth:
    def test_health_is_open(self, server_and_client):
        _, _, client = server_and_client
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_health_reports_worker_busy(self, server_and_client):
        _, renderer, client = server_and_client
        # idle by default
        assert client.get("/api/health").json()["busy"] is False
        renderer.worker_busy()
        assert client.get("/api/health").json()["busy"] is True
        renderer.worker_idle()
        assert client.get("/api/health").json()["busy"] is False

    def test_health_reports_agents_summary(self, server_and_client):
        """/api/health 도 agents 요약 동봉 — status.json 미작성 구버전
        폴백 경로의 파리티 (board sessions.live_state)."""
        _, renderer, client = server_and_client
        assert client.get("/api/health").json().get("agents") is None
        renderer.agent_roster(
            [{"key": "agt-1", "profile": "coder", "name": "", "state": "busy"}]
        )
        agents = client.get("/api/health").json()["agents"]
        assert agents["alive"] == 1 and agents["working"] == 1

    def test_health_reports_awaiting_input(self, server_and_client):
        _, renderer, client = server_and_client
        assert client.get("/api/health").json()["awaiting_input"] is False
        # 열린 확인(6d)이 있으면 답변 필요
        renderer.open_confirms([{"id": "c-1"}])
        assert client.get("/api/health").json()["awaiting_input"] is True
        renderer.open_confirms([])
        assert client.get("/api/health").json()["awaiting_input"] is False

    def test_health_reports_viewers(self, server_and_client):
        from agent_cli.render.web_hub import WebConnection

        _, renderer, client = server_and_client
        assert client.get("/api/health").json()["viewers"] == 0
        # a live (not-closed) subscriber counts; a closed one does not
        renderer.hub.register(WebConnection(id="live"))
        gone = WebConnection(id="gone")
        renderer.hub.register(gone)
        gone.closed.set()
        assert client.get("/api/health").json()["viewers"] == 1

    def test_stream_without_token_is_401(self, server_and_client):
        _, _, client = server_and_client
        # default-deny: the middleware rejects an unauthenticated /api request
        # before the endpoint runs (was 422 when auth was a per-endpoint param).
        resp = client.get("/api/stream")
        assert resp.status_code == 401

    def test_stream_with_wrong_token_is_401(self, server_and_client):
        _, _, client = server_and_client
        resp = client.get("/api/stream?token=nope")
        assert resp.status_code == 401

    def test_input_with_wrong_token_is_401(self, server_and_client):
        _, _, client = server_and_client
        resp = client.post(
            "/api/input?token=nope",
            json={"kind": "chat", "content": "hi"},
        )
        assert resp.status_code == 401

    def test_confirm_answer_with_wrong_token_is_401(self, server_and_client):
        _, _, client = server_and_client
        resp = client.post("/api/confirms/c-1/approve?token=nope", json={})
        assert resp.status_code == 401


class TestCookieAuth:
    """C-5: the browser authenticates via an HttpOnly ``act`` cookie set from a
    one-time bootstrap ``?token=`` URL, so the token leaves per-request URLs."""

    def _fresh_client(self):
        # A client with NO persisted cookies (TestClient keeps cookies across
        # requests, which is exactly the browser behaviour we exercise).
        renderer = WebRenderer()
        server = WebServer(renderer, token="testtoken")
        return server, TestClient(create_app(server), base_url="http://localhost")

    def test_bootstrap_sets_httponly_samesite_cookie(self):
        _, client = self._fresh_client()
        r = client.get("/?token=testtoken")
        assert r.status_code == 200
        setc = r.headers.get("set-cookie", "")
        assert "act=testtoken" in setc
        assert "HttpOnly" in setc
        assert "SameSite=Strict" in setc
        # plain-HTTP TestClient → cookie must NOT be Secure (else browser drops it)
        assert "Secure" not in setc

    def test_cookie_authenticates_without_query_token(self):
        _, client = self._fresh_client()
        # bootstrap installs the cookie on the TestClient's jar
        client.get("/?token=testtoken")
        # subsequent request carries ONLY the cookie, no ?token= in the URL
        r = client.post("/api/input", json={"kind": "chat", "content": "hi"})
        # 200 (enqueued) proves the cookie authenticated AND the token was
        # injected — a mere !=401 would also pass a 422 "missing token", so a
        # dropped cookie branch (mutation) must fail here.
        assert r.status_code == 200

    def test_wrong_cookie_is_rejected(self):
        _, client = self._fresh_client()
        client.cookies.set("act", "nope")
        r = client.post("/api/input", json={"kind": "chat", "content": "hi"})
        # An invalid cookie grants nothing: the middleware injects no token, so
        # the endpoint rejects it (401 wrong / 422 missing) — never authorises.
        assert r.status_code in (401, 422)

    def test_referrer_policy_header_present(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/health").headers.get("referrer-policy") == "no-referrer"

    def test_no_bootstrap_no_cookie_still_401(self, server_and_client):
        # A bare /api call with neither cookie nor token is unauthenticated.
        _, _, client = server_and_client
        assert client.post("/api/stop").status_code in (401, 422)


class TestShareUrl:
    """The 🔗 share button reads the instance token from /api/share-url (the
    HttpOnly cookie is unreadable by JS) to build a token-bearing invite link."""

    def test_share_url_returns_token_when_authed(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="testtoken")
        client = TestClient(create_app(server), base_url="http://localhost")
        # cookie-authenticated session (what the browser holds after bootstrap)
        client.cookies.set("act", "testtoken")
        r = client.get("/api/share-url")
        assert r.status_code == 200
        assert r.json()["token"] == "testtoken"

    def test_share_url_requires_auth(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="testtoken")
        client = TestClient(create_app(server), base_url="http://localhost")
        # unauthenticated → 401 (middleware default-deny); wrong token → 401.
        # Never leaks the token either way.
        assert client.get("/api/share-url").status_code == 401
        assert client.get("/api/share-url?token=nope").status_code == 401


class TestDefaultDeny:
    """★ The production invariant: auth is fail-closed. The middleware is the
    sole enforcer, so every /api path except the health probe is protected —
    including routes that don't exist yet. Endpoints carry no auth code, so a
    NEW /api endpoint is authenticated automatically (can't forget it)."""

    def test_path_classification(self):
        from agent_cli.web.server import _is_public_path, _needs_auth

        assert _needs_auth("/api/input") is True
        assert _needs_auth("/api/anything/new") is True  # future routes too
        assert _needs_auth("/api/health") is False
        assert _needs_auth("/") is False
        assert _is_public_path("/") is True
        assert _is_public_path("/api/health") is True
        assert _is_public_path("/static/app.js") is True
        assert _is_public_path("/api/input") is False

    def test_unknown_api_path_is_401_not_404_without_auth(self):
        # Fail-closed proof: a path with NO registered route is still rejected by
        # the middleware BEFORE routing — so a newly added /api endpoint is
        # protected by construction. (Reverting _needs_auth makes this 404.)
        renderer = WebRenderer()
        server = WebServer(renderer, token="testtoken")
        client = TestClient(create_app(server), base_url="http://localhost")
        assert client.get("/api/some/brand/new/route").status_code == 401

    def test_public_paths_open_without_auth(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="testtoken")
        client = TestClient(create_app(server), base_url="http://localhost")
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 200


# ── POST /api/input ───────────────────────────────


class TestInputEndpoint:
    def test_chat_message_is_enqueued_not_echoed(self, server_and_client):
        server, renderer, client = server_and_client
        cid = _register(renderer)
        resp = client.post(
            "/api/input?token=testtoken",
            json={"kind": "chat", "content": "hello", "conn_id": cid},
        )
        assert resp.status_code == 200
        # No immediate conversation echo — it sits in the live queue until
        # dequeued (then the worker/loop renders it).
        pending = server.queue_snapshot()
        assert len(pending) == 1
        assert pending[0]["text"] == "hello" and pending[0]["conn_id"] == cid
        # 펌프가 런을 열 것으로 꺼내면 그 항목이다(text + nickname).
        item = server.main_input.wait_to_open(0)["message"]
        assert item["text"] == "hello"

    def test_the_prompt_kind_is_gone(self, server_and_client):
        """6b: 막는 `ask` 가 없어져 ``kind: "prompt"`` 의 답 칸도 없다 — 질문의 답은 질문 길(`/api/questions/…`)로."""
        _, renderer, client = server_and_client
        cid = _register(renderer)
        resp = client.post(
            "/api/input?token=testtoken",
            json={"kind": "prompt", "content": "answer text", "conn_id": cid},
        )
        assert resp.status_code == 400

    def test_the_confirm_kind_is_gone(self, server_and_client):
        """6d: 확인의 답은 그 번호의 길(`/api/confirms/<c-N>/…`)이나 입력창의 확인 명령 — ``kind: "confirm"`` 은 없다."""
        _, renderer, client = server_and_client
        cid = _register(renderer)
        resp = client.post(
            "/api/input?token=testtoken",
            json={"kind": "confirm", "key": "y", "comment": "", "conn_id": cid},
        )
        assert resp.status_code == 400

    def test_unknown_kind_is_400(self, server_and_client):
        _, renderer, client = server_and_client
        cid = _register(renderer)
        resp = client.post(
            "/api/input?token=testtoken",
            json={"kind": "bogus", "content": "x", "conn_id": cid},
        )
        assert resp.status_code == 400

    def test_any_connection_can_send_input(self, server_and_client):
        # No controller gate: every registered connection may send input.
        _, renderer, client = server_and_client
        renderer.hub.register(WebConnection(id="a"))
        renderer.hub.register(WebConnection(id="b"))
        for conn_id in ("a", "b"):
            resp = client.post(
                "/api/input?token=testtoken",
                json={"kind": "chat", "content": "x", "conn_id": conn_id},
            )
            assert resp.status_code == 200, conn_id

    def test_invalid_json_is_400(self, server_and_client):
        _, _, client = server_and_client
        resp = client.post(
            "/api/input?token=testtoken",
            content="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 400


class TestTabPresenceBeacon:
    """같은 origin 대시보드(agent-board)가 "연결 잡고 있는 탭 수"를 셀 수
    있도록 모든 web UI 탭이 BroadcastChannel ping 에 pong 으로 응답
    (v7.7.0: 입장 게이트 제거 후 비콘만 app.js 에 존속 — board 열기
    게이트의 유일한 데이터 소스)."""

    def test_beacon_wired_in_app_js(self, server_and_client):
        js = js_text()
        assert "agentcli_tab_presence" in js
        assert "BroadcastChannel" in js
        assert '"pong"' in js


class TestConfirmRoutes:
    """확인의 답(6d) — 트레이의 길 ``/api/confirms/<c-N>/<action>`` 과 입력창에 친 확인 명령. 둘 다 같은 레지스트리
    함수로 간다. 번호가 기다리는 호출을 정하고, 먼저 닿은 답 하나만 답이다(뒤의 것은 409)."""

    @pytest.fixture
    def waiting(self, server_and_client, tmp_path, monkeypatch):
        import agent_cli.render as render_mod
        from agent_cli import confirm, session_slots
        from tests.test_agents_live import make_registry

        server, renderer, client = server_and_client
        reg = make_registry(tmp_path)
        server.agent_registry = reg
        session_slots.set_agent_registry(reg)
        monkeypatch.setattr(render_mod, "get_renderer", lambda: renderer)
        opened = threading.Event()
        shown = renderer.open_confirms

        def open_confirms(items):
            shown(items)
            if items:
                opened.set()

        renderer.open_confirms = open_confirms
        out: list = []
        t = threading.Thread(
            target=lambda: out.append(
                confirm.ask_person(
                    "Dangerous command detected (`rm`)",
                    "",
                    confirm.safety_choices("once", "always"),
                    owner="main",
                    stopped=None,
                )
            ),
            daemon=True,
        )
        t.start()
        assert opened.wait(5)
        (c,) = reg.open_human_confirms()
        yield server, renderer, client, c, t, out
        session_slots.set_agent_registry(None)
        reg.shutdown_all()

    def test_the_tray_route_answers_that_number(self, waiting):
        _, renderer, client, c, t, out = waiting
        cid = _register(renderer)
        renderer.hub.set_nickname(cid, "dj")
        resp = client.post(
            f"/api/confirms/{c.id}/deny?token=testtoken",
            json={"conn_id": cid, "note": "not now"},
        )
        assert resp.status_code == 200
        t.join(5)
        assert (out[0][1].action, out[0][1].note, out[0][1].by) == (
            "deny",
            "not now",
            "user:dj",
        )
        again = client.post(f"/api/confirms/{c.id}/approve?token=testtoken", json={})
        assert again.status_code == 409

    def test_unknown_action_and_number(self, waiting):
        _, _, client, c, t, _ = waiting
        assert (
            client.post(f"/api/confirms/{c.id}/frobnicate?token=testtoken", json={})
        ).status_code == 404
        assert (
            client.post("/api/confirms/c-999/approve?token=testtoken", json={})
        ).status_code == 409
        client.post(f"/api/confirms/{c.id}/deny?token=testtoken", json={})
        t.join(5)

    def test_a_confirm_command_typed_in_the_chat_is_answered_at_the_door(self, waiting):
        """입력창의 ``/approve c-N`` 은 줄 세우지 않고 그 자리에서 답한다 — 말풍선과 결과 카드는 다른 명령과 같다."""
        server, renderer, client, c, t, out = waiting
        cid = _register(renderer)
        renderer.hub.set_nickname(cid, "dj")
        resp = client.post(
            "/api/input?token=testtoken",
            json={"kind": "chat", "content": f"/approve {c.id} go", "conn_id": cid},
        )
        assert resp.status_code == 200
        t.join(5)
        assert (out[0][1].action, out[0][1].note, out[0][1].by) == (
            "approve",
            "go",
            "user:dj",
        )
        assert server.queue_snapshot() == []
        events = renderer.hub.events
        assert ("user_message", f"[dj]: /approve {c.id} go") in [
            (e, d.get("content")) for e, d in events
        ]
        assert any(
            e == "observation" and d.get("content") == f"approved {c.id}"
            for e, d in events
        )

    def test_the_frontend_posts_the_number_route_and_has_no_abort(
        self, server_and_client
    ):
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        assert '"api/confirms/" + encodeURIComponent(cid) + "/" + action' in js
        assert 'id="abort"' not in html and "api/abort" not in js
        assert "input_required" not in js and "mainAsk" not in js
        # 확인 중에도 Stop 이 보인다 — 그 정지가 기다리는 호출을 깨운다
        assert "return session.workerBusy;" in js_fn_body(js, "isBusyChat")
        # 기본값이 없다 — 말 칸의 Enter 도, 기본 버튼 강조도 없다
        assert "default_key" not in js


class TestWebResumeCli:
    """Integration smoke for the ``agent-cli web --resume <id>`` CLI
    surface. Drives :func:`agent_cli.main.web` directly with all heavy
    deps (uvicorn, AgentLoop) stubbed so we can verify the error path
    for an unknown session without spinning up a server.
    """

    def test_unknown_session_exits_with_code_2(self, tmp_path, monkeypatch):
        """``--resume <bogus>`` aborts before uvicorn is touched."""
        import typer
        from typer.testing import CliRunner

        from agent_cli.main import app

        monkeypatch.chdir(tmp_path)
        runner = CliRunner()
        result = runner.invoke(
            app,
            ["web", "--resume", "DOES-NOT-EXIST", "--no-browser"],
            catch_exceptions=False,
        )
        assert result.exit_code == 2
        assert "not found" in result.stdout.lower()
        # Belt-and-braces — typer.Exit subclass not leaking.
        assert not isinstance(result.exception, typer.Exit) or result.exit_code == 2


class TestMessageQueue:
    """``enqueue`` / ``main_input.wait_to_open`` / cancel +
    the ``shutdown`` that wakes a blocked worker."""

    def test_shutdown_wakes_blocked_worker(self):
        renderer = WebRenderer()
        srv = WebServer(renderer)
        msgs: list = []

        def worker():
            while True:
                m = srv.main_input.wait_to_open(None)
                if m is CLOSED:
                    msgs.append("done")
                    break
                msgs.append(m["message"]["text"])

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        from tests.test_engine_p2 import wait_until

        srv.enqueue("c1", "hello")
        assert wait_until(
            lambda: msgs == ["hello"]
        )  # 꺼낸 뒤에 닫는다 — 닫힘이 줄 선 말을 이긴다
        srv.shutdown()
        t.join(timeout=1.0)
        assert msgs == ["hello", "done"]
        assert not t.is_alive()

    def test_enqueue_assigns_nickname_and_id(self):
        renderer = WebRenderer()
        renderer.hub.register(WebConnection(id="c1"))
        srv = WebServer(renderer)
        item = srv.enqueue("c1", "do the thing")
        assert item["text"] == "do the thing"
        assert item["conn_id"] == "c1"
        assert item["nickname"]  # a fun nickname was attached
        assert item["id"]

    def test_opens_fifo_then_none(self):
        srv = WebServer(WebRenderer())
        srv.enqueue("a", "first")
        srv.enqueue("b", "second")
        assert srv.main_input.wait_to_open(0)["message"]["text"] == "first"
        assert srv.main_input.wait_to_open(0)["message"]["text"] == "second"
        assert srv.main_input.wait_to_open(0) is None  # empty → non-blocking None

    def test_cancel_only_by_owner_and_pending(self):
        srv = WebServer(WebRenderer())
        it = srv.enqueue("owner", "x")
        assert srv.cancel_pending("someone-else", it["id"]) is False  # not owner
        assert len(srv.queue_snapshot()) == 1
        assert srv.cancel_pending("owner", it["id"]) is True
        assert srv.queue_snapshot() == []
        # already gone → cancel is a no-op False
        assert srv.cancel_pending("owner", it["id"]) is False

    def test_enqueue_broadcasts_queue_event(self):
        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)
        srv = WebServer(renderer)
        srv.enqueue("c1", "hello")
        # the `queue` event is broadcast to the live connection
        events = []
        import queue as _q

        while True:
            try:
                ev, data = conn.queue.get_nowait()
            except _q.Empty:
                break
            if ev == "queue":
                events.append(data)
        assert events and events[-1]["pending"][0]["text"] == "hello"

    def test_queue_ui_wired(self, server_and_client):
        _, _, client = server_and_client
        html = client.get("/").text
        for el_id in ("queue-list", "chat-stop"):
            assert f'id="{el_id}"' in html, el_id
        js = js_text()
        assert '"queue"' in js  # SSE handler
        assert "api/queue/cancel" in js


class TestStopEndpoint:
    """POST /api/stop → server.trigger_stop → the turn's stop_event."""

    def test_stop_wrong_token_is_401(self, server_and_client):
        _, _, client = server_and_client
        resp = client.post("/api/stop?token=nope")
        assert resp.status_code == 401

    def test_stop_no_active_turn_returns_false(self, server_and_client):
        _, _, client = server_and_client
        resp = client.post("/api/stop?token=testtoken")
        assert resp.status_code == 200
        assert resp.json()["stopped"] is False

    def test_stop_sets_registered_handle(self, server_and_client):
        server, _, client = server_and_client
        ev = threading.Event()
        server.set_stop_handle(ev)
        resp = client.post("/api/stop?token=testtoken")
        assert resp.status_code == 200
        assert resp.json()["stopped"] is True
        assert ev.is_set()

    def test_set_stop_handle_none_clears(self, server_and_client):
        server, _, client = server_and_client
        ev = threading.Event()
        server.set_stop_handle(ev)
        server.set_stop_handle(None)
        resp = client.post("/api/stop?token=testtoken")
        assert resp.json()["stopped"] is False
        assert not ev.is_set()

    def test_trigger_stop_unit(self, server_and_client):
        server, _, _ = server_and_client
        assert server.trigger_stop() is False  # no handle registered
        ev = threading.Event()
        server.set_stop_handle(ev)
        assert server.trigger_stop() is True
        assert ev.is_set()


# ── pick_port (8080-preferred, OS-fallback) ───────


class TestPickPort:
    """``pick_port`` decides which port the web server binds to.

    Earlier the CLI hard-coded 8080 in the URL printed to the operator
    even though uvicorn might fail to bind it; explicit ``--port`` still
    binds exactly that, but the no-flag default now tries 8080 first
    and falls back to whatever the OS gives us if it's busy.
    """

    def test_returns_preferred_when_free(self):
        # Probe with port 0 to discover *some* port that's currently
        # free, then ask pick_port to prefer it — should hand back the
        # same number unchanged.
        import socket as _s

        with _s.socket(_s.AF_INET, _s.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        assert pick_port("127.0.0.1", free) == free

    def test_falls_back_when_preferred_busy(self):
        # Hold a port for the duration of the call so pick_port's bind
        # probe sees EADDRINUSE and must fall through to (host, 0).
        import socket as _s

        holder = _s.socket(_s.AF_INET, _s.SOCK_STREAM)
        try:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            busy = holder.getsockname()[1]
            picked = pick_port("127.0.0.1", busy)
            assert picked != busy
            # Sanity: an ephemeral port number is positive and bindable.
            assert picked > 0
        finally:
            holder.close()

    def test_falls_back_when_live_server_holds_port_via_wildcard(self):
        """The real bug: another instance listens on ``0.0.0.0:PORT``; a new
        ``--host <ip>`` run must NOT pick the same PORT. ``SO_REUSEADDR`` alone
        false-positives (a specific-IP bind coexists with the wildcard one on
        macOS/BSD), so two servers fight for the port. A connect-based liveness
        check catches the live listener → fall back to an ephemeral port."""
        import socket as _s

        holder = _s.socket(_s.AF_INET, _s.SOCK_STREAM)
        try:
            holder.bind(("0.0.0.0", 0))  # wildcard — covers all local IPs
            holder.listen(1)
            busy = holder.getsockname()[1]
            # Pick for a SPECIFIC host (127.0.0.1) that the wildcard listener
            # already serves — must detect it's taken and fall back.
            picked = pick_port("127.0.0.1", busy)
            assert picked != busy
            assert picked > 0
        finally:
            holder.close()


# ── SSE stream (async, ASGITransport) ─────────────


@pytest.mark.asyncio
class TestStreamGenerator:
    """Drives ``WebServer.stream_events`` directly so cancellation and
    yielding are deterministic.

    Each test instantiates its own renderer + server (no shared state)
    and uses an ``asyncio.wait_for`` deadline on every ``__anext__``
    so a missing event surfaces as a test failure rather than a hang.
    """

    async def _next(self, gen, timeout: float = 1.0) -> dict:
        # ``viewers`` is a cross-cutting count broadcast that can appear in the
        # snapshot or interleave on join/leave — skip it so sequence asserts
        # stay about the events under test.
        # ``snapshot_end`` (v10.8.1) likewise marks the snapshot boundary only.
        while True:
            ev = await asyncio.wait_for(gen.__anext__(), timeout=timeout)
            if ev.get("event") not in ("viewers", "snapshot_end"):
                return ev

    async def test_replay_buffer_on_connect(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="t")
        renderer.final("preconnect answer", turn=1)

        conn = WebConnection(id="c1")
        gen = server.stream_events(conn)
        try:
            # First yielded event is the connection's role (identity).
            assert (await self._next(gen))["event"] == "identity"
            event_dict = await self._next(gen)
            assert event_dict["event"] == "assistant_turn"
            data = json.loads(event_dict["data"])
            assert data["final"] == "preconnect answer"
            assert data["turn"] == 1
        finally:
            await gen.aclose()

    async def test_replay_preserves_order(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="t")
        # Three persistent events queued before connection — order
        # must be preserved on replay.
        renderer.final("first", turn=1)
        renderer.observation("ok", turn=1, tool_name="shell", success=True)
        renderer.final("second", turn=2)

        conn = WebConnection(id="c1")
        gen = server.stream_events(conn)
        try:
            assert (await self._next(gen))["event"] == "identity"  # identity first
            first = await self._next(gen)
            second = await self._next(gen)
            third = await self._next(gen)
            assert json.loads(first["data"])["final"] == "first"
            assert second["event"] == "observation"
            assert json.loads(third["data"])["final"] == "second"
        finally:
            await gen.aclose()

    async def test_live_emit_after_connect_reaches_subscriber(self):
        renderer = WebRenderer()
        server = WebServer(renderer, token="t")

        conn = WebConnection(id="c1")
        gen = server.stream_events(conn)
        try:
            assert (await self._next(gen))["event"] == "identity"  # drain snapshot

            # Emit a moment after starting to consume so the live loop
            # (not the snapshot replay) carries the event.
            async def emit_after():
                await asyncio.sleep(0.05)
                renderer.final("live answer", turn=1)

            emit_task = asyncio.create_task(emit_after())
            try:
                event_dict = await self._next(gen, timeout=2.0)
                assert event_dict["event"] == "assistant_turn"
                assert json.loads(event_dict["data"])["final"] == "live answer"
            finally:
                await emit_task
        finally:
            await gen.aclose()

    async def test_second_connection_does_not_end_first(self):
        # A second connection joins; the first generator keeps running and
        # generator keeps running + receiving events.
        renderer = WebRenderer()
        server = WebServer(renderer, token="t")

        conn = WebConnection(id="c1")
        gen = server.stream_events(conn)
        try:
            ident = await self._next(gen)  # registers c1
            assert ident["event"] == "identity"
            assert json.loads(ident["data"])["conn_id"] == "c1"

            # A fresh connection joins — must NOT end this generator.
            renderer.hub.register(WebConnection(id="c2"))

            # c1 still receives a subsequent live emit.
            renderer.final("still here", turn=1)
            ev = await self._next(gen, timeout=2.0)
            assert ev["event"] == "assistant_turn"
            assert json.loads(ev["data"])["final"] == "still here"
        finally:
            await gen.aclose()

    async def test_close_sentinel_ends_generator_silently(self):
        """``unregister_connection`` pushes the sentinel — generator
        terminates without yielding any extra event to the client."""
        renderer = WebRenderer()
        server = WebServer(renderer, token="t")

        conn = WebConnection(id="c1")
        gen = server.stream_events(conn)
        try:
            assert (await self._next(gen))["event"] == "identity"  # drain snapshot

            # Push a real event AND then immediately unregister so
            # the generator sees one event followed by the sentinel.
            renderer.final("byebye", turn=1)
            renderer.hub.unregister(conn)

            event_dict = await self._next(gen, timeout=2.0)
            assert event_dict["event"] == "assistant_turn"

            with pytest.raises(StopAsyncIteration):
                await self._next(gen, timeout=1.0)
        finally:
            await gen.aclose()


# Imports needed by the async tests — defined here so other test
# classes don't pay the import cost when running selectively.
import asyncio

from agent_cli.render.web_hub import WebConnection

# ── Prompt Inspector (GET /api/debug/prompt) ───────


class TestDebugPromptEndpoint:
    """The Prompt Inspector reads the renderer's latest system-prompt
    snapshot. Flow: loop → render_system_prompt_snapshot → WebRenderer
    (store-only slot) → token-authenticated GET. The payload must carry
    per-section names + size figures so the UI never re-parses the joined
    prompt string (whose section bodies are full of `##` headings)."""

    def test_requires_token(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/debug/prompt").status_code == 401  # default-deny
        r = client.get("/api/debug/prompt?token=wrong")
        assert r.status_code == 401

    def test_before_first_call_reports_unavailable(self, server_and_client):
        _, _, client = server_and_client
        r = client.get("/api/debug/prompt?token=testtoken")
        assert r.status_code == 200
        assert r.json()["ok"] is False

    def test_snapshot_round_trips_with_sizes(self, server_and_client):
        _, renderer, client = server_and_client
        sections = [
            ("Role", "## Role\nYou are an agent."),
            ("Available Tools", "- read_file: ...\n  Input JSON: {...}"),
        ]
        renderer.note_system_prompt(sections, turn=7)
        body = client.get("/api/debug/prompt?token=testtoken").json()
        assert body["ok"] is True
        assert body["turn"] == 7
        names = [s["name"] for s in body["sections"]]
        assert names == ["Role", "Available Tools"]
        for s in body["sections"]:
            assert s["chars"] == len(s["text"])
            assert s["est_tokens"] > 0
        # 합계 칸은 없다 — 프런트가 섹션의 est_tokens 로 센다
        assert "total_chars" not in body and "est_tokens" not in body

    def test_grammar_rides_beside_the_prompt(self, server_and_client):
        """📐 디코딩 문법은 kind=grammar 로 목록 끝에 보인다 — 프롬프트 섹션이 아니다."""
        _, renderer, client = server_and_client
        renderer.note_system_prompt(
            [("Role", "## Role\nYou are an agent.")],
            turn=3,
            grammar=(True, 'root ::= think "</think>" prose'),
        )
        body = client.get("/api/debug/prompt?token=testtoken").json()
        prompt = [s for s in body["sections"] if s.get("kind") != "grammar"]
        (g,) = [s for s in body["sections"] if s.get("kind") == "grammar"]
        assert body["sections"][-1] is g and g["name"] == "Decoding grammar"
        assert g["thinking_open"] is True and g["chars"] == len(g["text"])
        assert [s["name"] for s in prompt] == ["Role"]
        # 문법 없는 콜은 grammar 섹션도 없다
        renderer.note_system_prompt([("Role", "x")], turn=4)
        body = client.get("/api/debug/prompt?token=testtoken").json()
        assert all(s.get("kind") != "grammar" for s in body["sections"])

    def test_latest_snapshot_wins(self, server_and_client):
        _, renderer, client = server_and_client
        renderer.note_system_prompt([("Role", "old")], turn=1)
        renderer.note_system_prompt([("Role", "new")], turn=2)
        body = client.get("/api/debug/prompt?token=testtoken").json()
        assert body["turn"] == 2
        assert body["sections"][0]["text"] == "new"


class TestWorkspaceDownload:
    """Workspace file tree + zip download. Token-auth, read-only. The
    workspace root is overridden to a tmp dir so tests are isolated and
    don't zip the whole repo."""

    @staticmethod
    def _setup(server, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "main.c").write_text("int main(){}\n")
        (tmp_path / "src" / "util.c").write_text("// util\n")
        (tmp_path / "README.md").write_text("# hi\n")
        (tmp_path / ".agent-cli").mkdir()
        (tmp_path / ".agent-cli" / "x.json").write_text("{}")
        server.workspace = tmp_path.resolve()

    def test_tree_requires_token(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/workspace/tree").status_code == 401
        assert client.get("/api/workspace/tree?token=wrong").status_code == 401

    def test_tree_lists_root_dirs_first(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.get("/api/workspace/tree?token=testtoken")
        assert r.status_code == 200
        entries = r.json()["entries"]
        names = [e["name"] for e in entries]
        # dirs first (sorted), then files; .agent-cli IS shown (no exclusions)
        assert names == [".agent-cli", "src", "README.md"]
        src = next(e for e in entries if e["name"] == "src")
        assert src["type"] == "dir" and src["rel"] == "src"
        # directories report a recursive size too (not None)
        assert src["size"] > 0

    def test_tree_lazy_subdir(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.get("/api/workspace/tree?token=testtoken&path=src")
        assert {e["name"] for e in r.json()["entries"]} == {"main.c", "util.c"}

    def test_tree_rejects_traversal(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        assert (
            client.get("/api/workspace/tree?token=testtoken&path=../etc").status_code
            == 400
        )

    # ── 심링크 (v10.113.1): 밖행 링크 하나에 드로어 전체가 500 으로 죽었다 ──

    @staticmethod
    def _ws_with_links(server, tmp_path):
        ws = tmp_path / "ws"
        (ws / "src").mkdir(parents=True)
        (ws / "src" / "main.c").write_text("int main(){}\n")
        (ws / "README.md").write_text("# hi\n")
        out = tmp_path / "outside"
        (out / "d").mkdir(parents=True)
        (out / "f.txt").write_text("secret")
        (ws / "out_dir").symlink_to(out / "d")
        (ws / "out_file").symlink_to(out / "f.txt")
        (ws / "broken").symlink_to(ws / "nope")
        (ws / "inside").symlink_to(ws / "src")
        server.workspace = ws.resolve()
        return ws, out

    def test_outside_links_are_link_entries_not_a_500(
        self, server_and_client, tmp_path
    ):
        server, _, client = server_and_client
        _ws, out = self._ws_with_links(server, tmp_path)
        r = client.get("/api/workspace/tree?token=testtoken")
        assert r.status_code == 200
        by = {e["name"]: e for e in r.json()["entries"]}
        for name, target in (("out_dir", out / "d"), ("out_file", out / "f.txt")):
            assert by[name] == {
                "name": name,
                "rel": name,
                "type": "link",
                "size": 0,
                "target": str(target),
                "broken": False,
            }
        # 나머지는 종전과 같다
        assert by["src"]["type"] == "dir" and by["src"]["rel"] == "src"
        assert by["README.md"]["type"] == "file" and by["README.md"]["size"] == 5

    def test_broken_link_is_marked(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        ws, _ = self._ws_with_links(server, tmp_path)
        entries = client.get("/api/workspace/tree?token=testtoken").json()["entries"]
        b = next(e for e in entries if e["name"] == "broken")
        assert b["type"] == "link" and b["broken"] is True
        assert b["target"] == str(ws / "nope") and b["size"] == 0

    def test_inside_dir_link_keeps_its_own_name_as_rel(
        self, server_and_client, tmp_path
    ):
        """안을 가리키는 링크는 종전처럼 대상 종류로 보이되 rel 은 **링크 이름**이다 —
        종전엔 resolve() 로 대상 이름("src")이 됐다. 그 rel 로 펼치면 대상 내용."""
        server, _, client = server_and_client
        self._ws_with_links(server, tmp_path)
        entries = client.get("/api/workspace/tree?token=testtoken").json()["entries"]
        inside = next(e for e in entries if e["name"] == "inside")
        assert inside["type"] == "dir" and inside["rel"] == "inside"
        sub = client.get("/api/workspace/tree?token=testtoken&path=inside").json()
        assert [e["rel"] for e in sub["entries"]] == ["inside/main.c"]

    def test_subdir_entries_have_lexical_rel(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._ws_with_links(server, tmp_path)
        for path in ("src", "./src", "src/"):
            entries = client.get(
                f"/api/workspace/tree?token=testtoken&path={path}"
            ).json()["entries"]
            assert [e["rel"] for e in entries] == ["src/main.c"], path

    def test_expanding_an_outside_link_is_400(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._ws_with_links(server, tmp_path)
        r = client.get("/api/workspace/tree?token=testtoken&path=out_dir")
        assert r.status_code == 400

    def test_frontend_draws_link_entries(self, server_and_client):
        js = js_text()
        assert 'entry.type === "link"' in js and "🔗" in js
        assert "outside the workspace, not listed" in js
        assert "target does not exist" in js

    def test_download_selected_dir_recursive(self, server_and_client, tmp_path):
        import io
        import zipfile

        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/download?token=testtoken", json={"paths": ["src"]}
        )
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/zip"
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        assert set(zf.namelist()) == {"src/main.c", "src/util.c"}

    def test_download_single_file(self, server_and_client, tmp_path):
        import io
        import zipfile

        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/download?token=testtoken", json={"paths": ["README.md"]}
        )
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        assert zf.namelist() == ["README.md"]

    def test_download_all_includes_everything(self, server_and_client, tmp_path):
        import io
        import zipfile

        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post("/api/workspace/download?token=testtoken", json={"all": True})
        names = set(zipfile.ZipFile(io.BytesIO(r.content)).namelist())
        # "전부 표시" decision: .agent-cli is included on All
        assert "src/main.c" in names and "README.md" in names
        assert ".agent-cli/x.json" in names

    def test_download_empty_selection_400(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        assert (
            client.post(
                "/api/workspace/download?token=testtoken", json={"paths": []}
            ).status_code
            == 400
        )

    def test_download_rejects_traversal(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/download?token=testtoken", json={"paths": ["../secret"]}
        )
        assert r.status_code == 400

    def test_files_ui_wired(self, server_and_client):
        """One 📁 drawer now serves both download (select → zip) and upload
        (drop into the drawer → uploads to the clicked dir)."""
        _, _, client = server_and_client
        html = client.get("/").text
        # single 📁 button replaces the old 📥/📎 pair
        for el_id in (
            "files-btn",
            "download-drawer",
            "dl-tree",
            "dl-download",
            "ul-drop",  # upload dropzone folded into the same drawer
            "ul-target",  # active upload-target indicator
        ):
            assert f'id="{el_id}"' in html, el_id
        assert 'id="download-btn"' not in html and 'id="upload-btn"' not in html
        # directory upload: folder-pick button + recursive drop walk
        assert 'id="ul-pick-dir"' in html
        assert "webkitdirectory" in html
        js = js_text()
        assert "api/workspace/tree" in js
        assert "api/workspace/download" in js
        assert "api/workspace/upload" in js  # upload merged in
        assert "webkitGetAsEntry" in js  # recursive directory drop walk
        # root is a tree row (the upload-target model is uniform: any row,
        # incl. root, is selectable). The old ✕ / re-click toggle are gone.
        assert "makeRootRow" in js
        assert "ul-target-clear" not in js
        assert "uploadDir === entry.rel" not in js
        # "whole workspace" download is now the root row's checkbox, not a
        # separate "All" control.
        assert 'id="dl-all"' not in html
        assert "all-selected" in js  # root-checkbox dims the rest
        # open() must clear a prior whole-workspace dim (root checkbox), or a
        # reopened drawer stays greyed out (regression)
        assert 'classList.remove("all-selected")' in js
        css = client.get("/static/style.css").text
        assert "#download-drawer" in css
        assert ".dl-row.target" in css  # upload-target highlight


class TestWorkspaceDelete:
    """Workspace file/dir deletion (🗑). Token-auth, WRITE + DESTRUCTIVE — so
    the guards are the strictest: under-workspace only, no traversal, and the
    workspace root itself is never deletable."""

    @staticmethod
    def _setup(server, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "main.c").write_text("int main(){}\n")
        (tmp_path / "src" / "nested").mkdir()
        (tmp_path / "src" / "nested" / "deep.c").write_text("// deep\n")
        (tmp_path / "README.md").write_text("# hi\n")
        server.workspace = tmp_path.resolve()

    def test_delete_requires_token(self, server_and_client):
        _, _, client = server_and_client
        assert client.post("/api/workspace/delete").status_code == 401
        assert (
            client.post(
                "/api/workspace/delete?token=wrong", json={"paths": ["README.md"]}
            ).status_code
            == 401
        )

    def test_delete_file(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/delete?token=testtoken", json={"paths": ["README.md"]}
        )
        assert r.status_code == 200
        assert r.json()["deleted"] == ["README.md"]
        assert not (tmp_path / "README.md").exists()

    def test_delete_dir_is_recursive(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/delete?token=testtoken", json={"paths": ["src"]}
        )
        assert r.status_code == 200
        assert not (tmp_path / "src").exists()  # whole subtree gone

    def test_delete_multiple(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/delete?token=testtoken",
            json={"paths": ["README.md", "src/main.c"]},
        )
        assert r.status_code == 200
        assert set(r.json()["deleted"]) == {"README.md", "src/main.c"}
        assert not (tmp_path / "README.md").exists()
        assert not (tmp_path / "src" / "main.c").exists()
        assert (tmp_path / "src").exists()  # only the named file removed

    def test_delete_rejects_traversal(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        outside = tmp_path.parent / "secret.txt"
        outside.write_text("secret")
        r = client.post(
            "/api/workspace/delete?token=testtoken", json={"paths": ["../secret.txt"]}
        )
        assert r.status_code == 400
        assert outside.exists()  # untouched

    def test_delete_refuses_workspace_root(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        for root_rel in ("", ".", "./"):
            r = client.post(
                "/api/workspace/delete?token=testtoken", json={"paths": [root_rel]}
            )
            assert r.status_code == 400, root_rel
        assert tmp_path.exists() and (tmp_path / "src").exists()

    def test_delete_missing_path_reports_error_not_500(
        self, server_and_client, tmp_path
    ):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/workspace/delete?token=testtoken", json={"paths": ["nope.txt"]}
        )
        assert r.status_code == 200
        assert r.json()["deleted"] == []
        assert r.json()["errors"]  # reported, not crashed

    def test_delete_empty_list_400(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        assert (
            client.post(
                "/api/workspace/delete?token=testtoken", json={"paths": []}
            ).status_code
            == 400
        )

    def test_delete_ui_wired(self, server_and_client):
        _, _, client = server_and_client
        html = client.get("/").text
        js = js_text()
        # 🗑 Delete button in the drawer foot + JS posts to the delete endpoint
        assert 'id="dl-delete"' in html
        assert "api/workspace/delete" in js
        # destructive → must confirm before deleting
        assert "confirm(" in js
        # root row shows the total workspace size (sum of top-level entries)
        assert "rootSize" in js or "totalSize" in js


class TestJsonObjectBody:
    """v10.114.1: 본문을 직접 읽는 여섯 핸들러는 가드 하나(``_json_object``)
    를 쓴다 — 잘못된 JSON 과 객체 아닌 JSON 이 500 대신 400."""

    class _Reg:
        def request(self, *a, **k):
            return ""

    _ENDPOINTS = (
        "/api/workspace/download",
        "/api/workspace/delete",
        "/api/agent/agt-1/input",
        "/api/input",
        "/api/queue/cancel",
        "/api/nickname",
    )

    @pytest.mark.parametrize("path", _ENDPOINTS)
    @pytest.mark.parametrize(
        ("body", "detail"),
        [
            ("{not json", "invalid JSON body"),
            ("[]", "JSON body must be an object"),
            ('"x"', "JSON body must be an object"),
            ("1", "JSON body must be an object"),
        ],
    )
    def test_bad_body_is_400(self, server_and_client, tmp_path, path, body, detail):
        server, _, _ = server_and_client
        server.workspace = tmp_path.resolve()
        server.agent_registry = self._Reg()
        client = TestClient(
            create_app(server),
            raise_server_exceptions=False,
            base_url="http://localhost",
        )
        r = client.post(
            f"{path}?token=testtoken",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == detail


class TestWorkspaceUpload:
    """Workspace file upload (📎). Token-auth, WRITE — so the guards are
    stricter than download: filename basename-only, target dir under the
    workspace, a size cap, overwrite reported. Raw request body = file bytes
    (no python-multipart dependency)."""

    @staticmethod
    def _setup(server, tmp_path):
        (tmp_path / "src").mkdir()
        server.workspace = tmp_path.resolve()

    def _post(self, client, body, *, name, path="", token="testtoken"):
        q = f"/api/workspace/upload?token={token}&name={name}"
        if path:
            q += f"&path={path}"
        return client.post(q, content=body)

    def test_requires_token(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        assert self._post(client, b"x", name="a.txt", token="wrong").status_code == 401

    def test_uploads_to_root(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = self._post(client, b"hello\n", name="note.txt")
        assert r.status_code == 200
        body = r.json()
        assert body["name"] == "note.txt"
        assert body["rel"] == "note.txt"
        assert body["overwritten"] is False
        assert (tmp_path / "note.txt").read_bytes() == b"hello\n"

    def test_uploads_to_subdir(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = self._post(client, b"int main(){}\n", name="m.c", path="src")
        assert r.status_code == 200
        assert r.json()["rel"] == "src/m.c"
        assert (tmp_path / "src" / "m.c").exists()

    def test_overwrite_reported(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        (tmp_path / "a.txt").write_text("old")
        r = self._post(client, b"new", name="a.txt")
        assert r.json()["overwritten"] is True
        assert (tmp_path / "a.txt").read_bytes() == b"new"

    def test_rejects_filename_traversal(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        # ``..`` segment in the name escapes — rejected (dir-upload allows "/"
        # but not traversal).
        assert self._post(client, b"x", name="../escape.txt").status_code == 400
        assert not (tmp_path.parent / "escape.txt").exists()

    def test_directory_upload_nested_path(self, server_and_client, tmp_path):
        """Directory upload: ``name`` may be a relative path with ``/`` — the
        nested dirs are created under the (existing) target ``path``."""
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = self._post(client, b"int main(){}\n", name="mydir/sub/a.c", path="src")
        assert r.status_code == 200
        assert r.json()["rel"] == "src/mydir/sub/a.c"
        assert (
            tmp_path / "src" / "mydir" / "sub" / "a.c"
        ).read_bytes() == b"int main(){}\n"

    def test_directory_upload_creates_under_root(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = self._post(client, b"y", name="pkg/mod.py")  # no path → root
        assert r.status_code == 200
        assert (tmp_path / "pkg" / "mod.py").exists()

    def test_rejects_traversal_inside_nested_name(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        # a ``..`` segment anywhere in the relative path must be rejected
        assert self._post(client, b"x", name="a/../../etc/passwd").status_code == 400
        assert not (tmp_path.parent / "etc").exists()
        # absolute path rejected
        assert self._post(client, b"x", name="/etc/passwd").status_code == 400

    def test_rejects_dir_traversal(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        assert self._post(client, b"x", name="a.txt", path="../etc").status_code == 400

    def test_rejects_empty_or_dotted_name(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        assert self._post(client, b"x", name="").status_code in (400, 422)
        assert self._post(client, b"x", name="..").status_code == 400
        assert self._post(client, b"x", name=".").status_code == 400

    def test_no_size_cap_and_bytes_round_trip(self, server_and_client, tmp_path):
        """v9.22.1: 크기 상한 없음(종전 50MB → 413). 본문은 스트리밍으로
        임시 파일에 쓰여 제자리로 옮겨진다 — 옛 상한보다 큰 업로드가 그대로
        통과하고 바이트가 같아야 한다."""
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        big = os.urandom(1024) * (50 * 1024 + 1)  # 50MB + 1KB
        r = self._post(client, big, name="big.bin")
        assert r.status_code == 200, r.text
        assert r.json()["size"] == len(big)
        assert (tmp_path / "big.bin").read_bytes() == big
        # 임시 파일이 남지 않는다
        assert [
            p.name for p in tmp_path.iterdir() if p.name.startswith(".big.bin.")
        ] == []

    def test_rejects_nonexistent_target_dir(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        # target dir must exist (we don't silently mkdir arbitrary trees)
        assert self._post(client, b"x", name="a.txt", path="nope").status_code == 400

    # NOTE: the upload frontend (📁 merged drawer) is asserted in
    # TestWorkspaceDownload::test_files_ui_wired — upload + download share one
    # drawer now, so the asset wiring lives in one place.


class TestViewerCount:
    """Viewer roster (count + fun nicknames) broadcast on join/leave + UI."""

    @staticmethod
    def _viewer_events(conn):
        import queue as _q

        out = []
        while True:
            try:
                ev, data = conn.queue.get_nowait()
            except _q.Empty:
                break
            if ev == "viewers":
                out.append(data)
        return out

    @staticmethod
    def _snap_viewers(snapshot):
        for ev, data in snapshot:
            if ev == "viewers":
                return data
        return None

    def test_broadcast_on_join_and_leave(self):
        from agent_cli.render.web_hub import _NICKNAMES

        r = WebRenderer()
        a = WebConnection(id="a")
        # joining conn learns the roster via its snapshot (not its queue)
        snap_a = r.hub.register(a)
        va = self._snap_viewers(snap_a)
        assert va["count"] == 1
        assert va["viewers"][0]["id"] == "a"
        assert va["viewers"][0]["name"] in _NICKNAMES  # fun default assigned
        assert self._viewer_events(a) == []  # nothing on its own queue

        b = WebConnection(id="b")
        snap_b = r.hub.register(b)
        assert self._snap_viewers(snap_b)["count"] == 2
        evs = self._viewer_events(a)  # existing conn learns via queue
        assert evs[-1]["count"] == 2
        names = {v["name"] for v in evs[-1]["viewers"]}
        assert len(names) == 2  # distinct nicknames while pool not exhausted

        r.hub.unregister(b)
        assert self._viewer_events(a)[-1]["count"] == 1  # decremented on leave

    def test_viewers_ui_wired(self, server_and_client):
        _, _, client = server_and_client
        assert 'id="viewers"' in client.get("/").text
        assert '"viewers"' in js_text()


class TestNickname:
    """User-set nickname (fun default pre-filled, editable on first connect)."""

    def test_set_nickname_updates_roster(self, server_and_client):
        _, renderer, client = server_and_client
        from agent_cli.render.web_hub import WebConnection

        renderer.hub.register(WebConnection(id="c1"))
        resp = client.post(
            "/api/nickname?token=testtoken",
            json={"conn_id": "c1", "name": "  Captain Code  "},
        )
        assert resp.status_code == 200 and resp.json()["ok"] is True
        assert renderer.hub.nickname_for("c1") == "Captain Code"  # trimmed

    def test_empty_name_rejected(self, server_and_client):
        _, renderer, client = server_and_client
        from agent_cli.render.web_hub import WebConnection

        renderer.hub.register(WebConnection(id="c1"))
        before = renderer.hub.nickname_for("c1")
        resp = client.post(
            "/api/nickname?token=testtoken", json={"conn_id": "c1", "name": "   "}
        )
        assert resp.json()["ok"] is False
        assert renderer.hub.nickname_for("c1") == before  # unchanged

    def test_nickname_requires_token(self, server_and_client):
        _, _, client = server_and_client
        assert client.post("/api/nickname?token=nope", json={}).status_code == 401

    def test_nickname_ui_wired(self, server_and_client):
        _, _, client = server_and_client
        html = client.get("/").text
        for el_id in ("name-bar", "nb-input", "nb-set"):
            assert f'id="{el_id}"' in html, el_id
        assert "api/nickname" in js_text()


class TestDirectivesEndpoint:
    def _patch_dir(self, tmp_path, monkeypatch):
        import agent_cli.prompts.system_prompt as sp

        monkeypatch.setattr(
            sp, "_DIRECTIVE_PATHS", [tmp_path / ".agent-cli", tmp_path / "home"]
        )

    def test_get_empty_when_absent(self, server_and_client, tmp_path, monkeypatch):
        self._patch_dir(tmp_path, monkeypatch)
        _, _, client = server_and_client
        r = client.get("/api/directives?token=testtoken")
        assert r.status_code == 200 and r.json()["content"] == ""

    def test_post_writes_marks_dirty_then_get(
        self, server_and_client, tmp_path, monkeypatch
    ):
        self._patch_dir(tmp_path, monkeypatch)
        _, renderer, client = server_and_client
        r = client.post(
            "/api/directives?token=testtoken", json={"content": "always Korean"}
        )
        assert r.status_code == 200 and r.json()["ok"] is True
        assert (tmp_path / ".agent-cli" / "DIRECTIVE.md").read_text(
            encoding="utf-8"
        ) == "always Korean"
        assert renderer.consume_directives_dirty() is True  # loop will rebuild
        got = client.get("/api/directives?token=testtoken").json()
        assert got["content"] == "always Korean"

    def test_requires_token(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/directives?token=bad").status_code != 200
        assert (
            client.post("/api/directives?token=bad", json={"content": "x"}).status_code
            != 200
        )


class _Resp:
    def __init__(self, content):
        self.content = content


class _FakeProvider:
    """Records the (system, messages) of each call. Returns canned content —
    optionally routed per system prompt so a 2-call compose (task + persona) can
    be asserted distinctly."""

    def __init__(self, content="GENERATED", by_system=None):
        self._content = content
        self._by_system = by_system or {}
        self.calls = []

    def call(self, messages, system, model, capabilities, **kwargs):
        self.calls.append({"system": system, "messages": messages, "model": model})
        return _Resp(self._by_system.get(system, self._content))


class TestDirectivesScopeContract:
    """5.4.0 스코프 에디터 계약 — GET 은 scopes 분해 동봉, POST 는 scopes
    를 서버가 조립(파서/직렬화 단일 출처=Python)."""

    def _patch_dir(self, tmp_path, monkeypatch):
        import agent_cli.prompts.system_prompt as sp

        monkeypatch.setattr(
            sp, "_DIRECTIVE_PATHS", [tmp_path / ".agent-cli", tmp_path / "home"]
        )

    def test_get_includes_scopes(self, server_and_client, tmp_path, monkeypatch):
        self._patch_dir(tmp_path, monkeypatch)
        d = tmp_path / ".agent-cli"
        d.mkdir()
        (d / "DIRECTIVE.md").write_text(
            "공통\n\n## @main\n메인\n\n## @agents\n서브", encoding="utf-8"
        )
        _, _, client = server_and_client
        got = client.get("/api/directives?token=testtoken").json()
        assert got["scopes"] == {"common": "공통", "main": "메인", "agents": "서브"}
        assert "공통" in got["content"]

    def test_post_scopes_joins_and_marks_dirty(
        self, server_and_client, tmp_path, monkeypatch
    ):
        self._patch_dir(tmp_path, monkeypatch)
        _, renderer, client = server_and_client
        r = client.post(
            "/api/directives?token=testtoken",
            json={"scopes": {"common": "A", "main": "B", "agents": ""}},
        )
        assert r.status_code == 200
        saved = (tmp_path / ".agent-cli" / "DIRECTIVE.md").read_text(encoding="utf-8")
        assert saved == "A\n\n## @main\nB"
        assert renderer.consume_directives_dirty() is True

    def test_post_content_fallback(self, server_and_client, tmp_path, monkeypatch):
        self._patch_dir(tmp_path, monkeypatch)
        _, _, client = server_and_client
        r = client.post(
            "/api/directives?token=testtoken", json={"content": "raw 그대로"}
        )
        assert r.status_code == 200
        assert (tmp_path / ".agent-cli" / "DIRECTIVE.md").read_text(
            encoding="utf-8"
        ) == "raw 그대로"


class TestDirectivesGenerate:
    """POST /api/directives/generate — 산문 직접 호출 (5.7.0, Qwen3.6
    재실측 16/16 무누출로 사용자 결정). provider fake 로 계약 고정:
    메타-콜 프롬프트 구성·새니타이저·400/502 분리."""

    def test_503_without_runtime(self, server_and_client):
        _, _, client = server_and_client  # 기본 픽스처는 runtime 미배선
        r = client.post(
            "/api/directives/generate?token=testtoken",
            json={"audience": "main", "brief": "결론 먼저"},
        )
        assert r.status_code == 503

    class _FakeProvider:
        def __init__(self, content):
            self._content = content
            self.calls = []

        def call(self, messages, system, model, capabilities, **kw):
            self.calls.append({"messages": messages, "system": system, "model": model})

            class R:
                pass

            r = R()
            r.content = self._content
            return r

    def _client_with(self, provider):
        renderer = WebRenderer()
        server = WebServer(
            renderer,
            token="t",
            binding=make_binding(provider=provider, model="m1", capabilities=object()),
        )
        return server, TestClient(create_app(server), base_url="http://localhost")

    def test_400_on_bad_input(self):
        _, client = self._client_with(self._FakeProvider("x"))
        assert (
            client.post(
                "/api/directives/generate?token=t",
                json={"audience": "nope", "brief": "x"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/directives/generate?token=t",
                json={"audience": "main", "brief": "  "},
            ).status_code
            == 400
        )

    def test_success_prompt_contract(self):
        fake = self._FakeProvider("- 결론 먼저 보고")
        _, client = self._client_with(fake)
        r = client.post(
            "/api/directives/generate?token=t",
            json={"audience": "main", "brief": "보고는 결론 먼저", "current": "- 기존"},
        )
        assert r.status_code == 200
        assert r.json()["content"] == "- 결론 먼저 보고"
        call = fake.calls[0]
        assert "Output ONLY the directive body" in call["system"]
        user = call["messages"][0]["content"]
        assert "MAIN conversation LLM only" in user
        assert "기존" in user  # 기존 내용 병합 지시
        assert call["model"] == "m1"

    def test_sanitizer_strips_think_and_fences(self):
        # 미래 모델 교체로 CoT 누출이 재발해도 조용히 오염되지 않는다.
        fake = self._FakeProvider(
            "<think>사용자는 규칙을 원한다...</think>\n```markdown\n- 규칙 하나\n- 규칙 둘\n```"
        )
        _, client = self._client_with(fake)
        r = client.post(
            "/api/directives/generate?token=t",
            json={"audience": "common", "brief": "규칙"},
        )
        assert r.json()["content"] == "- 규칙 하나\n- 규칙 둘"

    def test_provider_failure_is_502(self):
        class Boom:
            def call(self, *a, **k):
                raise ConnectionError("refused")

        _, client = self._client_with(Boom())
        r = client.post(
            "/api/directives/generate?token=t",
            json={"audience": "agents", "brief": "영어로"},
        )
        assert r.status_code == 502

    def test_empty_result_is_502(self):
        _, client = self._client_with(self._FakeProvider("<think>only</think>"))
        r = client.post(
            "/api/directives/generate?token=t",
            json={"audience": "agents", "brief": "영어로"},
        )
        assert r.status_code == 502


class TestButtonSystem:
    """5.5.0 버튼 체계 — 변형 4종 + UA-기본 차단 안전망 계약.

    회귀 클래스: 스타일 없는 버튼이 UA 밝은 배경 + 테마 밝은 글자로
    '유령'이 되던 것 (#ul-pick-dir 실사례) — 베이스 규칙이 모든 button
    에 투명 배경을 강제해야 한다.
    """

    def _css(self, client):
        return client.get("/static/style.css").text

    def test_base_button_blocks_ua_default(self, server_and_client):
        _, _, client = server_and_client
        css = self._css(client)
        import re

        m = re.search(r"\nbutton \{[^}]*\}", css)
        assert m, "전역 button 베이스 규칙 부재"
        base = m.group(0)
        assert "background: transparent" in base
        assert "color: var(--text-2)" in base

    def test_four_variants_exist(self, server_and_client):
        _, _, client = server_and_client
        css = self._css(client)
        for cls in (".btn-primary", ".btn-ghost", ".btn-danger", ".btn-icon"):
            assert cls + " {" in css or cls + " {".replace(" ", "") in css, cls

    def test_primary_uses_accent_on_accent(self, server_and_client):
        _, _, client = server_and_client
        css = self._css(client)
        seg = css[css.index(".btn-primary {") :]
        seg = seg[: seg.index("}")]
        assert "var(--accent)" in seg and "var(--on-accent)" in seg

    def test_bright_accent_themes_use_dark_ink(self, server_and_client):
        # amber/terminal 의 밝은 accent 위 흰 글자 대비 부족 → 잉크 재정의.
        _, _, client = server_and_client
        css = self._css(client)
        for theme in ("amber", "terminal"):
            block = css[css.index(f':root[data-theme="{theme}"]') :]
            block = block[: block.index("}")]
            assert "--on-accent:" in block, theme

    def test_dropzone_buttons_are_siblings(self, server_and_client):
        # 파일/폴더 — 둘 다 같은 규칙(#ul-pick, #ul-pick-dir 동시 선택).
        _, _, client = server_and_client
        css = self._css(client)
        assert "#ul-pick, #ul-pick-dir" in css
        html = client.get("/").text
        import re

        for bid in ("ul-pick", "ul-pick-dir"):
            m = re.search(f'<button id="{bid}"[^>]*class="([^"]*)"', html)
            assert m and "btn-ghost" in m.group(1), bid

    def test_index_buttons_carry_variant_classes(self, server_and_client):
        _, _, client = server_and_client
        html = client.get("/").text
        assert 'id="send" type="button" class="btn-primary"' in html
        assert 'id="chat-stop" type="button" class="btn-danger"' in html
        assert 'id="dl-delete" type="button" class="btn-danger"' in html


class TestWorkspaceCopyButton:
    """상단 workspace 복사 버튼 (5.2.0) — 클라이언트 배선의 문자열 계약.

    클립보드는 브라우저 API 라 서버 테스트로는 배선 존재만 고정:
    ready 핸들러의 버튼 생성 + insecure-context 폴백(execCommand) —
    board 프록시 LAN(http)에선 navigator.clipboard 가 없어서 폴백이
    없으면 기능이 조용히 죽는다.
    """

    def test_app_js_wires_copy_button(self, server_and_client):
        # v7.1.0: 별도 내부 버튼 → ws 칩 자체가 클릭-복사 (칩 높이보다 큰
        # btn-icon 이 세로 클리핑되던 실사용 피드백의 수리)
        js = js_text()
        assert 'getElementById("chip-ws")' in js
        assert "Copy workspace path" in js
        assert "copyToClipboard(d.workspace)" in js
        # insecure-context 폴백 필수 (LAN http)
        assert 'document.execCommand("copy")' in js
        assert "window.isSecureContext" in js

    def test_style_has_copy_button(self, server_and_client):
        _, _, client = server_and_client
        css = client.get("/static/style.css").text
        assert ".hd-chip-text" in css  # 칩 내부 텍스트 ellipsis 담당


class TestC3ModuleSeparation:
    def test_directives_module_has_no_fastapi_dependency(self):
        # directive 도메인 로직은 순수 — 웹 전송 없이 단독 임포트/사용 가능
        import importlib
        import sys

        mod = importlib.import_module("agent_cli.web.directives")
        with open(mod.__file__) as fh:
            src = fh.read()
        # import 문 기준 검사 (docstring 의 "FastAPI 무의존" 언급은 무관)
        imports = [ln for ln in src.splitlines() if ln.startswith(("import ", "from "))]
        assert not any("fastapi" in ln or "starlette" in ln for ln in imports)
        # server 를 되돌아 import 하지 않음 (단방향: server → directives)
        assert "web.server" not in src
        assert "agent_cli.web.directives" in sys.modules

    def test_inspector_and_slash_do_not_import_server(self):
        for name in ("agent_cli.web.inspector", "agent_cli.web.slash"):
            import importlib

            mod = importlib.import_module(name)
            with open(mod.__file__) as fh:
                assert "web.server" not in fh.read(), name

    def test_directives_generation_task_standalone(self):
        # 생성 태스크 빌더가 server 없이 동작 (5.4.0 스코프 에디터)
        from agent_cli.web.directives import build_generation_task

        task = build_generation_task("main", "보고는 결론 먼저", "- 기존 규칙")
        assert "MAIN conversation LLM only" in task
        assert "보고는 결론 먼저" in task and "기존 규칙" in task


class TestTeammateEndpoints:
    """P4: 대화 창의 인간 개입 — input(닉네임 attribution)/kill."""

    class _FakeRegistry:
        def __init__(self):
            self.requests = []
            self.killed = []

        def request(self, key, message, *, author="main", media=None):
            if key == "agt-missing":
                return f"unknown teammate '{key}'"
            self.requests.append((key, message, author))
            self.media = media
            return ""

        def kill(self, key):
            if key == "agt-missing":
                return f"unknown teammate '{key}'"
            self.killed.append(key)
            return ""

    def test_input_requires_registry(self, server_and_client):
        server, _, client = server_and_client
        r = client.post(
            f"/api/agent/agt-1/input?token={server.token}",
            json={"content": "hi"},
        )
        assert r.status_code == 503

    def test_input_routes_with_nickname_attribution(self, server_and_client):
        server, renderer, client = server_and_client
        reg = self._FakeRegistry()
        server.agent_registry = reg
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)
        renderer.hub.set_nickname("c1", "bob")
        r = client.post(
            f"/api/agent/agt-1/input?token={server.token}",
            json={"content": "do it", "conn_id": "c1"},
        )
        assert r.status_code == 200 and r.json()["accepted"] is True
        assert reg.requests == [("agt-1", "do it", "user:bob")]

    def test_input_unknown_key_404_and_empty_400(self, server_and_client):
        server, _, client = server_and_client
        server.agent_registry = self._FakeRegistry()
        r = client.post(
            f"/api/agent/agt-missing/input?token={server.token}",
            json={"content": "x"},
        )
        assert r.status_code == 404
        r2 = client.post(
            f"/api/agent/agt-1/input?token={server.token}",
            json={"content": "   "},
        )
        assert r2.status_code == 400

    def test_input_rejects_bad_token(self, server_and_client):
        server, _, client = server_and_client
        server.agent_registry = self._FakeRegistry()
        r = client.post("/api/agent/agt-1/input?token=wrong", json={"content": "x"})
        assert r.status_code == 401

    def test_resume_endpoint(self, server_and_client):
        server, _, client = server_and_client

        class _Reg(self._FakeRegistry):
            def resume_teammate(self, key, *, parent_ctx=None):
                if key == "agt-missing":
                    return f"unknown teammate '{key}'"
                if key == "agt-alive":
                    return f"teammate '{key}' is still alive (idle)"
                self.killed.append(("resumed", key))
                return ""

        reg = _Reg()
        server.agent_registry = reg
        r = client.post(f"/api/agent/agt-1/resume?token={server.token}")
        assert r.status_code == 200 and r.json()["ok"] is True
        assert ("resumed", "agt-1") in reg.killed
        assert (
            client.post(
                f"/api/agent/agt-missing/resume?token={server.token}"
            ).status_code
            == 404
        )
        assert (
            client.post(f"/api/agent/agt-alive/resume?token={server.token}").status_code
            == 409
        )

    def test_kill_endpoint(self, server_and_client):
        server, _, client = server_and_client
        reg = self._FakeRegistry()
        server.agent_registry = reg
        r = client.post(f"/api/agent/agt-1/kill?token={server.token}")
        assert r.status_code == 200 and r.json()["ok"] is True
        assert reg.killed == ["agt-1"]
        r2 = client.post(f"/api/agent/agt-missing/kill?token={server.token}")
        assert r2.status_code == 404


class TestRenderCoalescing:
    """렌더 병합 (v8.42.0 — 리뷰 §4.6 효율): 스냅샷 재생/스트리밍의 이벤트
    폭주 구간에서 ovRender(개요 전체 재렌더)와 scrollToBottom(강제 레이아웃)
    을 rAF 당 1회로 병합 — 888이벤트 스냅샷 실측 블로킹 1012ms→277ms.
    이벤트 경로가 직접 호출로 회귀하면 실패한다."""

    def _js(self):
        return js_text()


class TestMcpStatusEndpoint:
    """GET /api/mcp — 🔌 칩 (v9.2.0, docs/mcp-ui §D). 읽기 전용: 쓰기
    엔드포인트는 존재하지 않아야 한다(§E — 등록은 곧 로컬 프로세스 실행)."""

    def _client(self, manager=None):
        renderer = WebRenderer()
        server = WebServer(renderer, token="testtoken")
        server.mcp_manager = manager
        return TestClient(create_app(server), base_url="http://localhost")

    def test_no_manager_is_empty_not_error(self):
        """mcp.json 이 없으면 매니저도 없다 — 칩은 숨겨지고 에러는 아니다."""
        d = self._client(None).get("/api/mcp?token=testtoken").json()
        assert d == {"servers": [], "connected": 0, "total": 0, "tool_count": 0}

    def test_reports_manager_summary(self):
        from unittest.mock import MagicMock

        m = MagicMock()
        m.summary.return_value = {
            "servers": [
                {
                    "name": "gh",
                    "transport": "stdio",
                    "connected": True,
                    "tools": ["a"],
                    "error": None,
                },
                {
                    "name": "figma",
                    "transport": "sse",
                    "connected": False,
                    "tools": [],
                    "error": "연결 거부",
                },
            ],
            "connected": 1,
            "total": 2,
            "tool_count": 1,
        }
        d = self._client(m).get("/api/mcp?token=testtoken").json()
        assert d["connected"] == 1 and d["total"] == 2
        assert d["servers"][1]["error"] == "연결 거부"

    def test_requires_auth(self):
        """미들웨어가 default-deny 라 새 라우트도 구조적으로 보호된다 — 핀."""
        assert self._client(None).get("/api/mcp").status_code == 401

    def test_no_write_endpoint(self):
        """POST /api/mcp 가 생기면 웹에서 로컬 프로세스 실행을 등록하는 길이
        열린다. 405(라우트는 있으나 메서드 없음)여야 한다."""
        r = self._client(None).post("/api/mcp?token=testtoken", json={"name": "x"})
        assert r.status_code == 405

    def test_frontend_wired(self):
        from pathlib import Path

        js = js_text()
        html = Path("agent_cli/web/static/index.html").read_text(encoding="utf-8")
        assert 'fetch("api/mcp")' in js
        assert 'id="mcp-wrap"' in html and 'id="mcp-badge"' in html
        # 칩에 입력 요소가 없다 — 읽기 전용 계약
        i = html.index('id="mcp-pop"')
        pop = html[i : html.index("</span>", i)]
        assert "<input" not in pop and "<select" not in pop


# ── 이미지 첨부 (v10.60.0, docs/vision/DESIGN.md §5·§7) ──────────────


def _png_bytes(size=(40, 20), color=(0, 160, 0)) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class TestImageUpload:
    """``POST /api/media/upload`` — 📎·붙여넣기·끌어놓기의 공통 입구."""

    def _setup(self, server, tmp_path):
        server.workspace = tmp_path.resolve()

    def test_stages_under_uploads_and_returns_a_ref(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/media/upload?token=testtoken&name=shot.png", content=_png_bytes()
        )
        assert r.status_code == 200, r.text
        ref = r.json()
        assert ref["mime"] == "image/png"
        assert (ref["width"], ref["height"]) == (40, 20)
        assert ref["sha256"] and ref["bytes"] > 0
        stored = tmp_path / ".agent-cli" / "tmp" / "uploads"
        files = list(stored.iterdir())
        assert len(files) == 1 and files[0].name.endswith("-shot.png")
        # 돌려준 path 는 그 파일을 가리킨다 — /api/input 과 썸네일이 쓰는 값.
        assert pathlib.Path(ref["path"]).resolve() == files[0].resolve()

    def test_non_image_is_rejected_and_not_kept(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/media/upload?token=testtoken&name=note.png", content=b"hello"
        )
        assert r.status_code == 400
        assert "not a PNG/JPEG/GIF/WebP" in r.json()["detail"]
        uploads = tmp_path / ".agent-cli" / "tmp" / "uploads"
        assert not uploads.exists() or not list(uploads.iterdir())

    def test_name_must_be_one_segment(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        for bad in ("a/b.png", "..", "x\\y.png"):
            r = client.post(
                f"/api/media/upload?token=testtoken&name={bad}", content=_png_bytes()
            )
            assert r.status_code == 400, bad

    def test_requires_token(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        self._setup(server, tmp_path)
        r = client.post(
            "/api/media/upload?token=wrong&name=a.png", content=_png_bytes()
        )
        assert r.status_code == 401


class TestWorkspaceFile:
    """``GET /api/workspace/file`` — 워크스페이스 안 **이미지만** 서빙."""

    def test_serves_an_image_with_its_mime(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "img").mkdir()
        (tmp_path / "img" / "a.png").write_bytes(_png_bytes())
        r = client.get("/api/workspace/file?token=testtoken&path=img/a.png")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/png")
        assert r.content == _png_bytes()
        assert "no-cache" in r.headers.get("cache-control", "")

    def test_text_file_is_not_served(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "secret.txt").write_text("key=1")
        r = client.get("/api/workspace/file?token=testtoken&path=secret.txt")
        assert r.status_code == 400
        assert "key=1" not in r.text

    def test_missing_and_outside(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        ws = tmp_path / "ws"
        ws.mkdir()
        server.workspace = ws.resolve()
        (tmp_path / "out.png").write_bytes(_png_bytes())
        assert (
            client.get("/api/workspace/file?token=testtoken&path=nope.png").status_code
            == 404
        )
        assert (
            client.get(
                "/api/workspace/file?token=testtoken&path=../out.png"
            ).status_code
            == 400
        )


class TestRequestedSpan:
    """``Range`` 머리 → 보낼 구간 (``requested_span``) — None 은 전체 200, 빈 range 는 416."""

    @pytest.mark.parametrize(
        "header,size,want",
        [
            ("bytes=0-0", 10, range(1)),
            ("bytes=9-9", 10, range(9, 10)),  # 마지막 바이트
            ("bytes=9-", 10, range(9, 10)),
            ("bytes=2-", 10, range(2, 10)),
            ("bytes=3-500", 10, range(3, 10)),  # 끝이 크기를 넘으면 자른다
            ("bytes=-3", 10, range(7, 10)),
            ("bytes=-500", 10, range(10)),  # 꼬리가 크기보다 길면 전체
            ("BYTES = 1-2", 10, range(1, 3)),  # 단위는 대소문자 무관, 공백 허용
            ("bytes=10-", 10, range(0)),  # 시작 ≥ 크기 → 416
            ("bytes=10-20", 10, range(0)),
            ("bytes=0-", 0, range(0)),  # 빈 파일
            ("bytes=-5", 0, range(0)),
            ("bytes=-0", 10, range(0)),  # 길이 0 의 꼬리
            (None, 10, None),
            ("", 10, None),
            ("bytes=5-2", 10, None),  # 거꾸로 — 무시
            ("bytes=0-1,4-5", 10, None),  # 여러 구간 — 무시하고 전체
            ("items=0-1", 10, None),  # 바이트가 아닌 단위
            ("bytes=abc", 10, None),
            ("bytes=-", 10, None),
            ("bytes=1-2-3", 10, None),
            ("bytes=+1-2", 10, None),
            ("bytes=１-2", 10, None),  # 전각 숫자는 숫자가 아니다
            ("bytes 0-1", 10, None),
            ("bytes=0-" + "9" * 200, 10, None),  # 너무 긴 머리
        ],
    )
    def test_edges(self, header, size, want):
        from agent_cli.web.server import requested_span

        assert requested_span(header, size) == want


class TestWorkspaceFileVideo:
    """``GET /api/workspace/file`` 와 영상 (영상 입력 5단계) — 서빙·범위 응답(하니스가 직접)·보관본."""

    def _video(self, server, tmp_path):
        from tests.test_media_video import mp4_bytes

        server.workspace = tmp_path.resolve()
        data = mp4_bytes() + bytes(range(256)) * 40
        (tmp_path / "demo.mp4").write_bytes(data)
        return data

    _URL = "/api/workspace/file?token=testtoken&path=demo.mp4"

    def test_video_file_is_served_whole_with_its_mime(
        self, server_and_client, tmp_path
    ):
        server, _, client = server_and_client
        data = self._video(server, tmp_path)
        r = client.get(self._URL)
        assert r.status_code == 200 and r.content == data
        assert r.headers["content-type"].startswith("video/mp4")
        assert r.headers["accept-ranges"] == "bytes"
        assert r.headers["content-length"] == str(len(data))
        assert "content-range" not in r.headers
        assert "no-cache" in r.headers["cache-control"]

    def test_range_request_is_206_with_the_slice(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        data = self._video(server, tmp_path)
        for header, lo, hi in [
            ("bytes=100-199", 100, 200),
            ("bytes=0-0", 0, 1),
            (f"bytes={len(data) - 1}-", len(data) - 1, len(data)),
            ("bytes=-16", len(data) - 16, len(data)),
            (f"bytes=5-{len(data) * 2}", 5, len(data)),
        ]:
            r = client.get(self._URL, headers={"Range": header})
            assert r.status_code == 206, header
            assert r.content == data[lo:hi], header
            assert r.headers["content-range"] == f"bytes {lo}-{hi - 1}/{len(data)}"
            assert r.headers["content-length"] == str(hi - lo)
            assert r.headers["accept-ranges"] == "bytes"

    def test_unsatisfiable_range_is_416(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        data = self._video(server, tmp_path)
        r = client.get(self._URL, headers={"Range": f"bytes={len(data)}-"})
        assert r.status_code == 416 and r.content == b""
        assert r.headers["content-range"] == f"bytes */{len(data)}"

    def test_ignored_ranges_send_the_whole_file(self, server_and_client, tmp_path):
        """여러 구간·다른 단위·틀린 모양은 머리를 무시하고 200 전체 (RFC 9110 이 허용)."""
        server, _, client = server_and_client
        data = self._video(server, tmp_path)
        for header in ("bytes=0-1,4-5", "items=0-1", "bytes=zz", "bytes=9-3"):
            r = client.get(self._URL, headers={"Range": header})
            assert r.status_code == 200 and r.content == data, header

    def test_the_span_is_read_in_chunks(self, server_and_client, tmp_path, monkeypatch):
        """범위 응답도 파일을 통째로 읽지 않는다 — 청크보다 큰 구간이 청크 크기 이하의 읽기로 온다."""
        import builtins

        from agent_cli.web import server as server_mod

        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        from tests.test_media_video import ebml_bytes

        big = ebml_bytes(b"webm") + bytes(range(256)) * 1000  # 약 256 KB
        (tmp_path / "big.webm").write_bytes(big)
        reads: list[int] = []
        real_open = builtins.open

        def spy_open(file, mode="r", *a, **kw):
            f = real_open(file, mode, *a, **kw)
            if str(file).endswith("big.webm") and "b" in mode:
                real_read = f.read

                def read(n=-1):
                    reads.append(n)
                    return real_read(n)

                f.read = read
            return f

        monkeypatch.setattr(builtins, "open", spy_open)
        r = client.get(
            "/api/workspace/file?token=testtoken&path=big.webm",
            headers={"Range": "bytes=10-200009"},
        )
        assert r.status_code == 206 and r.content == big[10:200010]
        # 머리 판정(64 바이트) 한 번 + 구간을 청크로 — 어느 읽기도 청크보다 크지 않다.
        assert len(reads) >= 4 and all(0 < n <= server_mod._MEDIA_CHUNK for n in reads)

    def test_store_copy_plays_what_was_recorded(self, server_and_client, tmp_path):
        """덮어쓴 영상도 ``?v=sha`` 면 그때의 바이트 — 범위 요청도 보관본에서."""
        from agent_cli import media

        server, _, client = server_and_client
        old = self._video(server, tmp_path)
        ref = media.make_ref(tmp_path / "demo.mp4")
        (tmp_path / "demo.mp4").write_bytes(old[:200])
        url = f"{self._URL}&v={ref.sha256}"
        r = client.get(url)
        assert r.status_code == 200 and r.content == old
        r = client.get(url, headers={"Range": "bytes=0-9"})
        assert r.status_code == 206 and r.content == old[:10]
        r = client.get(url, headers={"Range": f"bytes={len(old)}-"})
        assert r.status_code == 416

    def test_images_take_the_same_path(self, server_and_client, tmp_path):
        """그림도 같은 응답 — 전체는 바이트 그대로 200, 범위 요청은 206."""
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        png = _png_bytes()
        (tmp_path / "a.png").write_bytes(png)
        r = client.get("/api/workspace/file?token=testtoken&path=a.png")
        assert r.status_code == 200 and r.content == png
        assert r.headers["content-type"].startswith("image/png")
        r = client.get(
            "/api/workspace/file?token=testtoken&path=a.png",
            headers={"Range": "bytes=0-7"},
        )
        assert r.status_code == 206 and r.content == png[:8]

    def test_text_file_names_both_kinds(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "t.txt").write_text("x")
        r = client.get("/api/workspace/file?token=testtoken&path=t.txt")
        assert r.status_code == 400
        assert r.json()["detail"] == (
            "not a PNG/JPEG/GIF/WebP image or MP4/MOV/WebM/MKV video"
        )


class TestWorkspaceFileVersion:
    """``?v=<sha256>`` (v10.101.0) — 그 내용의 보관본, 없으면 해시가 맞는 원본만."""

    def test_overwritten_file_serves_the_recorded_copy(
        self, server_and_client, tmp_path
    ):
        from agent_cli import media

        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        shot = tmp_path / "shot.png"
        shot.write_bytes(_png_bytes(size=(64, 32)))
        old = shot.read_bytes()
        ref = media.make_ref(shot)
        shot.write_bytes(_png_bytes(size=(40, 20)))
        url = f"/api/workspace/file?token=testtoken&path=shot.png&v={ref.sha256}"
        r = client.get(url)
        assert r.status_code == 200 and r.content == old
        assert r.headers["content-type"].startswith("image/png")
        # ``v`` 없이는 지금 파일
        r = client.get("/api/workspace/file?token=testtoken&path=shot.png")
        assert r.content == shot.read_bytes()

    def test_changed_without_a_copy_is_404(self, server_and_client, tmp_path):
        from agent_cli import media

        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        shot = tmp_path / "shot.png"
        shot.write_bytes(_png_bytes(size=(64, 32)))
        ref = media.make_ref(shot)
        media.stored_path(ref.sha256, ref.mime).unlink()
        url = f"/api/workspace/file?token=testtoken&path=shot.png&v={ref.sha256}"
        assert client.get(url).status_code == 200  # 해시가 맞는 원본
        shot.write_bytes(_png_bytes(size=(40, 20)))
        r = client.get(url)
        assert r.status_code == 404 and "changed" in r.text

    def test_bad_version_and_outside_path(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        ws = tmp_path / "ws"
        ws.mkdir()
        server.workspace = ws.resolve()
        (ws / "a.png").write_bytes(_png_bytes())
        base = "/api/workspace/file?token=testtoken"
        assert client.get(f"{base}&path=a.png&v=abc").status_code == 400
        assert client.get(f"{base}&path=../a.png&v={'0' * 64}").status_code == 400


class TestMediaETag:
    """내용이 정해진 주소(``v=<sha256>``)의 재확인 (v10.194.0)."""

    @staticmethod
    def _shot(server, tmp_path):
        from agent_cli import media

        server.workspace = tmp_path.resolve()
        shot = tmp_path / "shot.png"
        shot.write_bytes(_png_bytes(size=(64, 32)))
        sha = media.make_ref(shot).sha256
        return shot, sha, "/api/workspace/file?token=testtoken&path=shot.png"

    @pytest.mark.parametrize("form", ['"{}"', 'W/"{}"', '"other", "{}"'])
    def test_a_known_version_is_304_without_opening_the_file(
        self, server_and_client, tmp_path, monkeypatch, form
    ):
        from agent_cli import media

        server, _, client = server_and_client
        _shot, sha, url = self._shot(server, tmp_path)
        first = client.get(f"{url}&v={sha}")
        assert first.status_code == 200 and first.headers["etag"] == f'"{sha}"'

        def opened(*_a):
            raise AssertionError("the file was looked up")

        monkeypatch.setattr(media, "resolve_file", opened)
        monkeypatch.setattr(media, "sniff_file", opened)
        r = client.get(f"{url}&v={sha}", headers={"If-None-Match": form.format(sha)})
        assert r.status_code == 304 and r.content == b""
        assert r.headers["etag"] == f'"{sha}"'
        assert r.headers["cache-control"] == first.headers["cache-control"]

    def test_another_version_is_sent_whole(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        shot, sha, url = self._shot(server, tmp_path)
        r = client.get(f"{url}&v={sha}", headers={"If-None-Match": f'"{"0" * 64}"'})
        assert r.status_code == 200 and r.content == shot.read_bytes()

    def test_a_range_of_a_version_carries_the_tag(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        shot, sha, url = self._shot(server, tmp_path)
        r = client.get(f"{url}&v={sha}", headers={"Range": "bytes=0-3"})
        assert r.status_code == 206 and r.content == shot.read_bytes()[:4]
        assert r.headers["etag"] == f'"{sha}"'

    def test_without_a_version_there_is_no_tag(self, server_and_client, tmp_path):
        """``v`` 없는 주소의 내용은 바뀔 수 있다 — 종전대로 태그 없이 전체."""
        server, _, client = server_and_client
        _shot, sha, url = self._shot(server, tmp_path)
        r = client.get(url, headers={"If-None-Match": f'"{sha}"'})
        assert r.status_code == 200 and "etag" not in r.headers


class TestChatWithImages:
    """``POST /api/input {"kind":"chat","media":[path]}`` → 큐 아이템 ``media``."""

    def test_images_become_refs_on_the_queue_item(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "shot.png").write_bytes(_png_bytes(size=(64, 32)))
        full = str((tmp_path / "shot.png").resolve())
        r = client.post(
            "/api/input?token=testtoken",
            json={"kind": "chat", "content": "what is this?", "media": [full]},
        )
        assert r.status_code == 200, r.text
        item = server.main_input.wait_to_open(0)["message"]
        assert item["text"] == "what is this?"
        assert len(item["media"]) == 1
        ref = item["media"][0]
        assert (ref["width"], ref["height"], ref["mime"]) == (64, 32, "image/png")
        assert "sha256" in ref and "data" not in ref  # 참조뿐, base64 없음

    def test_images_only_message_is_accepted(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "a.png").write_bytes(_png_bytes())
        r = client.post(
            "/api/input?token=testtoken",
            json={"kind": "chat", "content": "", "media": [str(tmp_path / "a.png")]},
        )
        assert r.status_code == 200
        assert (
            server.main_input.wait_to_open(0)["message"]["media"][0]["mime"]
            == "image/png"
        )

    @pytest.mark.parametrize("content", ["", "   "])
    def test_chat_with_no_text_and_no_image_is_400(self, server_and_client, content):
        """글도 이미지도 없는 말 — 에이전트 창과 같은 400, 줄 서지 않는다(전에는 200 accepted)."""
        server, _, client = server_and_client
        r = client.post(
            "/api/input?token=testtoken", json={"kind": "chat", "content": content}
        )
        assert r.status_code == 400
        assert r.json()["detail"] == "content must be a non-empty string"
        assert server.main_input.pending_count() == 0

    def test_bad_images_are_400_and_nothing_is_queued(
        self, server_and_client, tmp_path
    ):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "t.txt").write_text("x")
        cases = [
            ["missing.png"],  # 없음
            ["t.txt"],  # 이미지 아님
            ["../escape.png"],  # 밖
            "shot.png",  # 목록 아님
            [1],  # 문자열 아님
        ]
        for images in cases:
            r = client.post(
                "/api/input?token=testtoken",
                json={"kind": "chat", "content": "hi", "media": images},
            )
            assert r.status_code == 400, images
        assert server.main_input.wait_to_open(0) is None

    def test_no_images_key_is_the_old_shape(self, server_and_client):
        server, _, client = server_and_client
        r = client.post(
            "/api/input?token=testtoken", json={"kind": "chat", "content": "hi"}
        )
        assert r.status_code == 200
        assert server.main_input.wait_to_open(0)["message"]["media"] == []


class TestMediaSupportEndpoint:
    """``GET /api/media/support`` — 종류 표의 키마다 아는 값만, 프로브 없음 (영상 입력 5단계)."""

    def test_no_binding_is_unknown(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/media/support?token=testtoken").json() == {
            "image": None,
            "video": None,
        }

    def test_registered_value_and_memo_without_probing(self, server_and_client):
        from agent_cli.providers import capabilities as caps_mod
        from agent_cli.providers.capabilities import ModelCapabilities

        server, _, client = server_and_client
        server.binding = make_binding(
            capabilities=ModelCapabilities(1, 1, False, supports_vision=False),
            model="m",
        )
        assert client.get("/api/media/support?token=testtoken").json() == {
            "image": False,
            "video": False,
        }
        # 등록값이 없으면 프로세스 메모 — 없으면 None 이고, 프로브는 없다.
        server.binding = make_binding(
            capabilities=ModelCapabilities(1, 1, False), model="m-unknown"
        )
        assert client.get("/api/media/support?token=testtoken").json()["image"] is None
        key = (server.binding.base_url.rstrip("/"), "m-unknown")
        caps_mod._vision_probed[key] = True
        try:
            assert (
                client.get("/api/media/support?token=testtoken").json()["image"] is True
            )
        finally:
            caps_mod._vision_probed.pop(key, None)

    def test_video_follows_video_input_on_openai(self, server_and_client):
        from agent_cli.providers.capabilities import ModelCapabilities

        server, _, client = server_and_client
        caps = ModelCapabilities(1, 1, False, video_input="video_url")
        server.binding = make_binding(capabilities=caps, model="m")
        assert client.get("/api/media/support?token=testtoken").json()["video"] is True
        server.binding = make_binding(
            capabilities=caps, model="m", provider_name="anthropic"
        )
        assert client.get("/api/media/support?token=testtoken").json()["video"] is False

    def test_the_image_only_endpoint_is_gone(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/images/support?token=testtoken").status_code == 404


class TestAgentInputImages:
    """`/api/agent/{key}/input` 의 `images` (v10.61.0) — main 과 같은 검증,
    새 일감에만."""

    def test_images_reach_the_registry_request(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "a.png").write_bytes(_png_bytes())
        reg = TestTeammateEndpoints._FakeRegistry()
        server.agent_registry = reg
        r = client.post(
            f"/api/agent/agt-1/input?token={server.token}",
            json={"content": "", "media": [str(tmp_path / "a.png")]},
        )
        assert r.status_code == 200, r.text
        assert reg.requests[-1][:2] == ("agt-1", "")
        assert reg.media[0]["mime"] == "image/png"

    def test_bad_image_is_400_and_answers_take_none(self, server_and_client, tmp_path):
        server, _, client = server_and_client
        server.workspace = tmp_path.resolve()
        (tmp_path / "a.png").write_bytes(_png_bytes())
        reg = TestTeammateEndpoints._FakeRegistry()
        server.agent_registry = reg
        r = client.post(
            f"/api/agent/agt-1/input?token={server.token}",
            json={"content": "x", "media": ["missing.png"]},
        )
        assert r.status_code == 400
        assert reg.requests == []


class TestChangesEndpoints:
    """Changes 패널 경로 넷 (v10.137.0) — 세션의 스냅샷 저장소를 부르는 얇은 층.
    저장소는 runtime 이 만든다(여기선 만들지 않는다): 없거나 꺼지면 enabled false·409."""

    @pytest.fixture
    def ws(self, tmp_path, server_and_client):
        from agent_cli.snapshot import get_snapshot, git_available, reset_snapshot

        if not git_available()[0]:
            pytest.skip("git not installed")
        server, _, client = server_and_client
        w = tmp_path / "ws"
        w.mkdir()
        (w / "a.py").write_text("one\ntwo\n")
        (w / "b.txt").write_text("keep\n")
        server.workspace = w.resolve()
        reset_snapshot()
        store = get_snapshot(w, create=True, session_id="sess-1")
        assert store.enabled, store.reason
        yield w, client, store
        reset_snapshot()

    def test_requires_auth(self, server_and_client):
        _, _, client = server_and_client
        assert client.get("/api/changes").status_code == 401
        assert client.post("/api/changes/clear").status_code == 401

    def test_no_store_means_off(self, server_and_client):
        from agent_cli.snapshot import reset_snapshot

        reset_snapshot()
        _, _, client = server_and_client
        # 까닭이 남지 않은 채 저장소가 없다 — 이 프로세스가 세운 적이 없다
        assert client.get("/api/changes?token=testtoken").json() == {
            "enabled": False,
            "cause": "init_failed",
            "reason": "could not create the snapshot repository",
            "detail": "no snapshot repository",
        }
        for path in ("/api/changes/clear", "/api/changes/undo"):
            assert client.post(path + "?token=testtoken").status_code == 409
        r = client.get("/api/changes/diff?path=a.py&token=testtoken")
        assert r.status_code == 409

    def test_off_text_covers_exactly_the_closed_causes(self):
        """꺼진 까닭 → 화면 문장 표는 한 곳이고 키가 닫힌 어휘와 같다(v10.144.2)."""
        from agent_cli.snapshot import OFF_CAUSES
        from agent_cli.web.server import CHANGES_OFF_TEXT

        assert set(CHANGES_OFF_TEXT) == set(OFF_CAUSES)
        assert all(t and t.isascii() for t in CHANGES_OFF_TEXT.values())

    @pytest.mark.parametrize(
        "off",
        [
            ("disabled", ""),
            ("git_missing", "git not found"),
            ("git_broken", "git --version failed: [Errno 8] Exec format error"),
            ("init_failed", "git init failed: fatal: could not create work tree"),
        ],
    )
    def test_off_cause_recorded_by_runtime_is_served(self, server_and_client, off):
        from agent_cli.snapshot import reset_snapshot
        from agent_cli.web.server import CHANGES_OFF_TEXT

        reset_snapshot(off=off)
        try:
            _, _, client = server_and_client
            got = client.get("/api/changes?token=testtoken").json()
        finally:
            reset_snapshot()
        assert got == {
            "enabled": False,
            "cause": off[0],
            "reason": CHANGES_OFF_TEXT[off[0]],
            "detail": off[1],
        }

    def test_clear_without_a_count_sends_null(self, ws, monkeypatch):
        """셀 수 없었던 Clear 는 ``cleared: null``(토스트는 수 없이)."""
        _, client, store = ws
        orig = store.clear

        def no_count():
            base, _, rep = orig()
            return base, None, rep

        monkeypatch.setattr(store, "clear", no_count)
        got = client.post("/api/changes/clear?token=testtoken").json()
        assert got["cleared"] is None and got["baseline"]["kind"] == "cleared"

    def test_store_that_cannot_count_is_unreadable(self, ws, monkeypatch):
        """저장소는 있으나 기준점·목록을 못 센다 → ``unreadable``(웹이 정한다)."""
        _, client, store = ws
        q = "/api/changes?token=testtoken"
        monkeypatch.setattr(store, "recount", lambda: None)
        store.stats.failure = "fatal: index file corrupt"
        got = client.get(q).json()
        assert got == {
            "enabled": False,
            "cause": "unreadable",
            "reason": "could not read the workspace",
            "detail": "fatal: index file corrupt",
        }
        monkeypatch.setattr(store, "baseline", lambda: None)
        assert client.get(q).json()["detail"] == "no baseline commit"

    def test_list_diff_clear_undo_round_trip(self, ws):
        w, client, store = ws
        q = "?token=testtoken"
        first = client.get("/api/changes" + q).json()
        assert first["enabled"] is True and first["files"] == []
        assert first["baseline"]["kind"] == "session"
        assert isinstance(first["baseline"]["when"], int)
        assert set(first["baseline"]) == {"kind", "when"}  # 프런트가 읽는 둘만
        (w / "a.py").write_text("one\nTWO\n")
        (w / "new.md").write_text("x\n")
        got = client.get("/api/changes" + q).json()["files"]
        assert [(f["path"], f["status"], f["added"], f["deleted"]) for f in got] == [
            ("a.py", "M", 1, 1),
            ("new.md", "A", 1, 0),
        ]
        d = client.get("/api/changes/diff?path=a.py&token=testtoken").json()
        assert d["path"] == "a.py" and "-two" in d["diff"] and "+TWO" in d["diff"]
        bad = client.get("/api/changes/diff?path=../x&token=testtoken")
        assert bad.status_code == 400
        head = store.head()
        cleared = client.post("/api/changes/clear" + q).json()
        assert cleared["files"] == [] and cleared["baseline"]["kind"] == "cleared"
        assert cleared["cleared"] == 2  # Clear 가 센 수(a.py·new.md)
        assert (w / "a.py").read_text() == "one\nTWO\n"  # 파일은 그대로
        assert store.head() == head
        undo = client.post("/api/changes/undo" + q).json()
        assert undo["undone"] is True and undo["baseline"]["kind"] == "session"
        assert [f["path"] for f in undo["files"]] == ["a.py", "new.md"]
        again = client.post("/api/changes/undo" + q).json()
        assert again["undone"] is False and len(again["files"]) == 2

    def test_one_disk_tree_per_request(self, ws, monkeypatch):
        """디스크 트리(가장 비싼 일 — 임시 색인 ``add``)를 요청마다 몇 번 만드는가."""
        w, client, store = ws
        q = "?token=testtoken"
        orig = store._disk_tree
        calls = []

        def counted():
            calls.append(1)
            return orig()

        monkeypatch.setattr(store, "_disk_tree", counted)
        (w / "a.py").write_text("one\nTWO\n")
        for method, path in (
            ("get", "/api/changes"),
            ("post", "/api/changes/clear"),
            ("post", "/api/changes/undo"),
        ):
            calls.clear()
            assert getattr(client, method)(path + q).status_code == 200
            assert len(calls) == 1, path

    def test_git_runs_off_the_event_loop(self):
        """git 을 부르는 경로는 실행기에서 — 큰 워크스페이스가 SSE 를 막지 않게."""
        import inspect

        from agent_cli.web import server as srv

        src = inspect.getsource(srv.create_app)
        body = src[
            src.index('@app.get("/api/changes")') : src.index('@app.get("/api/stream")')
        ]
        for call in (
            "store.change_diff",
            "store.clear",
            "store.undo_clear",
            "_changes_payload",
        ):
            assert f"_in_executor({call}" in body, call

    # ── 하위 git 저장소 (v10.139.0, docs/snapshot/DESIGN.md §8) ──

    @pytest.fixture
    def nested(self, tmp_path, server_and_client):
        """워크스페이스 안에 하위 저장소 ``git-proj`` 가 있는 방 — 저장소는 그 뒤에 선다."""
        from agent_cli.snapshot import get_snapshot, git_available, reset_snapshot
        from tests.test_snapshot_nested import make_repo

        if not git_available()[0]:
            pytest.skip("git not installed")
        server, _, client = server_and_client
        w = tmp_path / "ws"
        w.mkdir()
        (w / "README.md").write_text("Run make.\n")
        make_repo(w / "git-proj", {"src/a.py": "one\ntwo\n", "util.py": "u\n"})
        server.workspace = w.resolve()
        reset_snapshot()
        store = get_snapshot(w, create=True, session_id="sess-n")
        assert store.enabled, store.reason
        yield w, client, store
        reset_snapshot()

    def test_nested_files_carry_their_repo(self, nested):
        w, client, _ = nested
        q = "?token=testtoken"
        first = client.get("/api/changes" + q).json()
        assert first["files"] == [] and first["notices"] == []
        assert [r["path"] for r in first["repos"]] == ["git-proj"]
        assert set(first["repos"][0]) == {
            "path",
            "state",
            "head_from",
            "head_to",
            "commits",
            "since",
        }
        (w / "README.md").write_text("Run make build.\n")
        (w / "git-proj/src/a.py").write_text("one\nTWO\n")
        got = client.get("/api/changes" + q).json()
        assert [(f["path"], f["status"], f["repo"]) for f in got["files"]] == [
            ("README.md", "M", None),
            ("git-proj/src/a.py", "M", "git-proj"),
        ]
        assert all("summary" not in f for f in got["files"])
        d = client.get(
            "/api/changes/diff?path=git-proj/src/a.py&token=testtoken"
        ).json()
        assert "+++ b/git-proj/src/a.py" in d["diff"] and "+TWO" in d["diff"]
        bad = client.get("/api/changes/diff?path=../git-proj/x&token=testtoken")
        assert bad.status_code == 400

    def test_summary_line_and_its_text(self, nested):
        import shutil

        w, client, _ = nested
        shutil.rmtree(w / "git-proj")
        got = client.get("/api/changes?token=testtoken").json()
        assert got["files"] == [
            {
                "path": "git-proj",
                "status": "D",
                "added": None,
                "deleted": None,
                "repo": "git-proj",
                "summary": True,
            }
        ]
        assert got["repos"][0]["state"] == "removed"
        d = client.get("/api/changes/diff?path=git-proj&token=testtoken").json()
        assert d["diff"].startswith("git-proj/ was removed from disk.")

    def test_notice_dismiss(self, nested):
        import shutil

        w, client, _ = nested
        q = "?token=testtoken"
        shutil.rmtree(w / "git-proj/.git")
        got = client.get("/api/changes" + q).json()
        (n,) = got["notices"]
        assert set(n) == {"repo", "cause", "text", "when"} and n["cause"] == "degit"
        url = "/api/changes/notices/dismiss"
        assert client.post(url + q, json={}).status_code == 400
        assert client.post(url + q, json={"repo": "nope"}).status_code == 404
        after = client.post(url + q, json={"repo": "git-proj"}).json()
        assert after["notices"] == [] and after["enabled"] is True
        assert client.get("/api/changes" + q).json()["notices"] == []
        assert client.post(url + q, json={"repo": "git-proj"}).status_code == 404

    def test_unborn_repo_and_failing_snapshots(self, ws):
        """v10.139.1 — 커밋 없는 하위 저장소는 안내 줄(닫을 수 없음), ``add`` 가 실패하면
        "꺼짐" 이 아니라 실패 안내 + 마지막 스냅샷까지의 목록."""
        import os
        import subprocess

        if os.geteuid() == 0:
            pytest.skip("root reads unreadable files")
        w, client, store = ws
        q = "?token=testtoken"
        subprocess.run(["git", "init", "-q", str(w / "empty")], check=True)
        (w / "empty/x").write_text("x\n")
        (w / "a.py").write_text("one\nTWO\n")
        got = client.get("/api/changes" + q).json()
        assert got["enabled"] is True
        assert [f["path"] for f in got["files"]] == ["a.py"]
        (n,) = got["notices"]
        assert n["repo"] == "empty" and n["cause"] == "unborn"
        assert n["dismissable"] is False
        url = "/api/changes/notices/dismiss"
        assert client.post(url + q, json={"repo": "empty"}).status_code == 404
        assert store.checkpoint("before shell (turn 1)", force=True)
        bad = w / "zz.bin"
        bad.write_text("s\n")
        os.chmod(bad, 0)
        try:
            assert store.checkpoint("before shell (turn 2)", force=True) is None
            (w / "b.txt").write_text("after the failure\n")
            got = client.get("/api/changes" + q).json()
            assert got["enabled"] is True  # "Snapshots are off" 가 아니다
            assert [f["path"] for f in got["files"]] == ["a.py"]  # 마지막 스냅샷까지
            fail, unborn = got["notices"]
            assert fail["cause"] == "snapshot_failing" and fail["repo"] is None
            assert fail["dismissable"] is False
            assert fail["text"].startswith("Snapshots have been failing since ")
            assert unborn["cause"] == "unborn"
        finally:
            os.chmod(bad, 0o644)

    def test_dismiss_needs_a_store(self, server_and_client):
        from agent_cli.snapshot import reset_snapshot

        reset_snapshot()
        _, _, client = server_and_client
        url = "/api/changes/notices/dismiss"
        assert (
            client.post(url, json={"repo": "x"}).status_code == 401
        )  # 인증은 기존 미들웨어
        r = client.post(url + "?token=testtoken", json={"repo": "x"})
        assert r.status_code == 409

    def test_dismiss_runs_off_the_event_loop(self):
        import inspect

        from agent_cli.web import server as srv

        src = inspect.getsource(srv.create_app)
        assert "_in_executor(store.dismiss_notice" in src
        payload = src[
            src.index("def _changes_payload") : src.index("async def _in_executor")
        ]
        assert "store.recount()" in payload
