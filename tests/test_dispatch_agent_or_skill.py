"""Tests for the shared ``@<agent>`` / ``/<skill>`` dispatcher.

The dispatcher (``agent_cli.command_dispatch.try_dispatch_agent_or_skill``) is
called by BOTH ``run`` and the web worker thread; the only
difference is the ``DispatchOutput`` adapter each surface passes in.
This file pins the contract:

  1. Branch coverage — every (prefix, payload-shape) combination
     dispatches to the right ``DispatchOutput`` method.
  2. Adapter coverage — both ``_ConsoleDispatchOutput`` (CLI) and
     ``WebDispatchOutput`` (web) implement every Protocol method and
     produce surface-appropriate output.
  3. No-fall-through regression — unknown ``@``/`` /`` commands MUST
     NOT reach the LLM. A typo should never accidentally trigger a
     chat round-trip.

These are deliberately strict so a future "I'll just inline this one
small case" change to either ``run`` or the web worker can't drift the
surfaces apart silently.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from agent_cli.command_dispatch import (
    DispatchOutput,
    _ConsoleDispatchOutput,
    try_dispatch_agent_or_skill,
)
from agent_cli.providers.credentials import Credentials
from agent_cli.tools.result import ToolResult
from tests.binding_support import make_binding

# ── Recording adapter ───────────────────────────────────


class _RecordingOutput(DispatchOutput):
    """Captures every ``DispatchOutput`` call so tests can assert
    exactly which branch the dispatcher took, in order."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def list_agents(self, agents, live_status=""):
        # agents = [(name, description), ...] → record just the names
        self.calls.append(("list_agents", tuple(n for n, _ in agents)))

    def list_skills(self, skills):
        self.calls.append(("list_skills", tuple(sorted(skills.keys()))))

    def agent_not_found(self, name):
        self.calls.append(("agent_not_found", name))

    def agent_result(self, result, *, ok=True, stopped=False):
        self.calls.append(("agent_result", result))

    def skill_not_found(self, name):
        self.calls.append(("skill_not_found", name))

    def skill_result(self, name, result, *, ok=True, stopped=False):
        self.calls.append(("skill_result", name, result, ok))


# ── Shared fixtures ─────────────────────────────────────


@pytest.fixture
def base_state(tmp_path):
    """Heavy state ``try_dispatch_agent_or_skill`` needs but doesn't
    inspect. Most tests want to assert on the dispatcher's *decisions*,
    not its parameter wiring — so a single common bag of dummies keeps
    test bodies focused."""
    from agent_cli.context.manager import ContextManager

    return {
        "binding": make_binding(
            provider=MagicMock(),
            capabilities=MagicMock(),
            model="test-model",
            provider_name="openai",
            base_url="http://localhost:11434",
        ),
        "max_turns": 0,
        "verbose": False,
        "max_depth": 2,
        "ctx": ContextManager(session_dir=tmp_path),
        "session": None,
        "mcp_manager": None,
    }


# ── Dispatcher branch coverage ──────────────────────────


class TestDispatcherBranches:
    """Pin the prefix-pattern → ``DispatchOutput`` method mapping.

    Each test names the (prefix, shape) it covers in its docstring so
    a regression failure points directly at the broken branch.
    """

    @pytest.mark.parametrize("message", ["@", "@agents", "@somename"])
    def test_any_at_without_task_lists_agents(self, message, base_state, monkeypatch):
        """``@``, ``@agents``, and ``@<x>`` with no task all trigger
        the agent listing. CLI parity: typing ``@`` to discover what's
        available is a documented UX pattern."""
        monkeypatch.setattr(
            "agent_cli.command_dispatch._collect_agents",
            lambda: [("alpha", "Alpha agent"), ("beta", "Beta agent")],
        )
        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill(message, out, **base_state)
        assert handled is True
        assert out.calls == [("list_agents", ("alpha", "beta"))]

    def test_at_name_with_task_dispatches_agent(self, base_state, monkeypatch):
        """``@<name> <task>`` reaches ``_dispatch_agent`` with the full
        original message and the resolved state."""
        captured = {}

        def fake_dispatch_agent(query, *args, **kwargs):
            captured["query"] = query
            captured["args_count"] = len(args)
            return ToolResult(True, output="agent answer")

        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_agent", fake_dispatch_agent
        )

        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill(
            "@explorer find the bug",
            out,
            **base_state,
        )
        assert handled is True
        assert captured["query"] == "@explorer find the bug"
        assert out.calls == [("agent_result", "agent answer")]

    def test_at_unknown_agent_emits_not_found(self, base_state, monkeypatch):
        """``_dispatch_agent`` returning ``None`` (no such profile) MUST
        surface as ``agent_not_found`` and the message MUST NOT fall
        through to the LLM (returns True)."""
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_agent",
            lambda *_a, **_kw: None,
        )
        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill(
            "@nonexistent do something", out, **base_state
        )
        assert handled is True
        assert out.calls == [("agent_not_found", "nonexistent")]

    def test_slash_skills_lists_skills(self, base_state, monkeypatch):
        """``/skills`` is the listing twin of ``@agents`` — must hit
        ``list_skills`` before ``_dispatch_skill`` (which would return
        None (not found) for the synthetic ``skills`` name)."""
        from agent_cli.skills.models import Skill

        fake = {
            "plan": Skill(name="plan", description="plan it", prompt_template=""),
        }
        monkeypatch.setattr("agent_cli.skills.load_skills", lambda: fake)
        # Wire ``_dispatch_skill`` to fail loudly if ever called for
        # ``/skills`` — that would be a routing bug.
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_skill",
            lambda *_a, **_kw: pytest.fail("/skills must not reach _dispatch_skill"),
        )
        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill("/skills", out, **base_state)
        assert handled is True
        assert out.calls == [("list_skills", ("plan",))]

    def test_slash_known_skill_dispatches(self, base_state, monkeypatch):
        """``/<known-skill> args`` reaches ``_dispatch_skill`` and emits
        ``skill_result`` with the answer."""
        captured = {}

        def fake_dispatch_skill(query, *args, **kwargs):
            captured["query"] = query
            return ToolResult(True, output="skill output")

        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_skill", fake_dispatch_skill
        )

        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill(
            "/plan ship feature X",
            out,
            **base_state,
        )
        assert handled is True
        assert captured["query"] == "/plan ship feature X"
        assert out.calls == [("skill_result", "plan", "skill output", True)]

    def test_failed_skill_is_reported_as_failed(self, base_state, monkeypatch):
        """실패한 스킬의 오류문은 답이 아니다 (v10.124.0) — 종전엔 ``_dispatch_skill``
        이 오류문만 돌려줘 어댑터가 성공 답처럼 찍고 결과 파일에 썼다."""
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_skill",
            lambda *_a, **_kw: ToolResult(False, error="max turns reached"),
        )
        out = _RecordingOutput()
        assert try_dispatch_agent_or_skill("/plan x", out, **base_state) is True
        assert out.calls == [("skill_result", "plan", "max turns reached", False)]

    def test_slash_unknown_command_emits_not_found(self, base_state, monkeypatch):
        """An unknown ``/<x>`` MUST emit ``skill_not_found`` AND return
        True so the message NEVER falls through to the LLM. This is the
        no-typo-to-LLM contract: ``/clera`` (a typo of ``/clear``)
        shouldn't ever become a chat turn."""
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_skill",
            lambda *_a, **_kw: None,
        )
        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill("/clera", out, **base_state)
        assert handled is True
        assert out.calls == [("skill_not_found", "clera")]

    @pytest.mark.parametrize(
        "message",
        ["hello there", "how do I X?", "no prefix at all"],
    )
    def test_non_prefixed_messages_fall_through(self, message, base_state, monkeypatch):
        """Plain chat messages return False so the caller proceeds to
        the LLM. Dispatch helpers MUST NOT be invoked at all."""
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_agent",
            lambda *_a, **_kw: pytest.fail("must not dispatch on chat"),
        )
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_skill",
            lambda *_a, **_kw: pytest.fail("must not dispatch on chat"),
        )
        out = _RecordingOutput()
        handled = try_dispatch_agent_or_skill(message, out, **base_state)
        assert handled is False
        assert out.calls == []


# ── Session save behaviour ──────────────────────────────


class TestSessionPersistence:
    """Successful dispatches must call ``save_meta`` (refresh the session's
    updated_at); failed dispatches must NOT. (The old per-dispatch
    ``session.query`` write was removed — last user intent now comes from
    history via ``session_summary``.)"""

    def test_successful_agent_dispatch_saves_session(
        self, base_state, monkeypatch, tmp_path
    ):
        from agent_cli.session.store import SessionMeta

        session = SessionMeta(session_id="s1", workspace="/tmp", updated_at="now")
        base_state["session"] = session
        save_calls: list = []
        monkeypatch.setattr(
            "agent_cli.session.store.save_meta",
            lambda s: save_calls.append(s.session_id),
        )
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_agent",
            lambda *a, **k: ToolResult(True, output="ok"),
        )
        try_dispatch_agent_or_skill(
            "@explorer find X", _RecordingOutput(), **base_state
        )
        assert save_calls == ["s1"]

    def test_not_found_does_not_save_session(self, base_state, monkeypatch):
        from agent_cli.session.store import SessionMeta

        session = SessionMeta(session_id="s1", workspace="/tmp", updated_at="now")
        base_state["session"] = session
        save_calls: list = []
        monkeypatch.setattr(
            "agent_cli.session.store.save_meta",
            lambda s: save_calls.append(s.session_id),
        )
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_agent",
            lambda *a, **k: None,
        )
        try_dispatch_agent_or_skill("@ghost task", _RecordingOutput(), **base_state)
        assert save_calls == []


# ── _ConsoleDispatchOutput ──────────────────────────────


class TestConsoleDispatchOutput:
    """The CLI (``run``) dispatch is the consumer; behaviour must match
    the pre-refactor output exactly so users notice nothing changed."""

    def _capture(self, fn) -> str:
        """Render ``fn()`` and return the plain text the user would see."""
        from io import StringIO

        from rich.console import Console

        buf = StringIO()
        recording = Console(file=buf, force_terminal=False, width=120)
        # Patch the module-level console for the duration of the call.
        import agent_cli.render as render_mod

        saved = render_mod.console
        render_mod.console = recording
        # Also patch the rebinds — ``from .render import console`` captured a
        # stale reference in main.py and command_dispatch.py.
        import agent_cli.command_dispatch as dispatch_mod
        import agent_cli.main as main_mod

        saved_main = main_mod.console
        main_mod.console = recording
        saved_dispatch = dispatch_mod.console
        dispatch_mod.console = recording
        try:
            fn()
        finally:
            render_mod.console = saved
            main_mod.console = saved_main
            dispatch_mod.console = saved_dispatch
        return buf.getvalue()

    def test_list_agents_live_status_brackets_survive(self):
        # rich markup 이 [researcher] 를 스타일 태그로 삼키지 않아야 한다
        # (markup=False — v4.62.1 과 동일 클래스의 회귀 가드).
        out = _ConsoleDispatchOutput()
        text = self._capture(
            lambda: out.list_agents([("researcher", "")], "- agt-1 [researcher] idle")
        )
        assert "[researcher] idle" in text

    def test_agent_dispatch_result_brackets_survive(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(
            lambda: out.agent_dispatch_result("- agt-1 [coder · ui] busy", True)
        )
        assert "[coder · ui] busy" in text

    def test_list_agents_empty(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.list_agents([]))
        assert "No profiles found." in text
        assert "Usage: @<profile> <task>" in text

    def test_list_agents_with_descriptions(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(
            lambda: out.list_agents([("alpha", "does A"), ("beta", "")])
        )
        assert "Agent profiles:" in text
        assert "@alpha  — does A" in text  # description shown, like /skills
        assert "@beta" in text  # no description → name only

    def test_list_skills_filters_non_user_invocable(self):
        from agent_cli.skills.models import Skill

        skills = {
            "shown": Skill(
                name="shown",
                description="visible",
                prompt_template="",
                argument_hint="<args>",
                user_invocable=True,
            ),
            "hidden": Skill(
                name="hidden",
                description="should not appear",
                prompt_template="",
                user_invocable=False,
            ),
        }
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.list_skills(skills))
        assert "/shown <args>" in text
        assert "hidden" not in text

    def test_list_skills_empty_says_no_skills(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.list_skills({}))
        assert "No skills found." in text

    def test_agent_not_found_prints_hint(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.agent_not_found("ghost"))
        assert "Agent not found: @ghost" in text
        assert "Type @ to list" in text

    def test_agent_result_skips_when_none(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.agent_result(None))
        assert text.strip() == ""

    def test_agent_result_prints_string(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.agent_result("the answer"))
        assert "the answer" in text

    def test_skill_not_found_prints_hint(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.skill_not_found("clera"))
        assert "Unknown command: /clera" in text
        assert "/help" in text

    def test_skill_result_none_shows_recovery_hints(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.skill_result("plan", None))
        assert "/plan stopped without final answer" in text
        assert "/clear" in text
        assert "/quit" in text

    def test_skill_result_prints_string(self):
        out = _ConsoleDispatchOutput()
        text = self._capture(lambda: out.skill_result("plan", "done"))
        assert "done" in text

    def test_failed_skill_prints_the_error_and_reports_failure(self):
        """실패한 스킬 (v10.124.0): 오류문은 보이되, 표면에는 답 없음·실패로 알린다."""
        seen = []
        out = _ConsoleDispatchOutput(
            report=lambda answer, ok, stopped=False: seen.append((answer, ok))
        )
        text = self._capture(lambda: out.skill_result("plan", "[x] boom", ok=False))
        assert "[x] boom" in text  # markup=False — 대괄호가 살아남는다
        assert seen == [(None, False)]

    def test_every_branch_reports_to_the_surface(self):
        """종료 코드는 표면이 정한다 — 어댑터는 분기마다 결과를 한 번 알린다. `@agent` 의
        답은 회신 본문 그대로다(v10.141.0 — 결과 = 회신)."""
        seen = []
        out = _ConsoleDispatchOutput(
            report=lambda answer, ok, stopped=False: seen.append((answer, ok))
        )
        self._capture(lambda: out.list_agents([]))
        self._capture(lambda: out.list_skills({}))
        self._capture(lambda: out.agent_not_found("ghost"))
        self._capture(lambda: out.skill_not_found("clera"))
        self._capture(lambda: out.agent_result("body", ok=True))
        self._capture(lambda: out.agent_result("failed body", ok=False))
        self._capture(lambda: out.skill_result("plan", "done"))
        self._capture(lambda: out.skill_result("plan", None, ok=False))
        self._capture(lambda: out.agent_dispatch_result("sent", True))
        self._capture(lambda: out.agent_dispatch_result("@x: no such agent", False))
        assert seen == [
            (None, True),
            (None, True),
            (None, False),
            (None, False),
            ("body", True),
            (None, False),
            ("done", True),
            (None, False),
            (None, True),
            (None, False),
        ]


# ── WebDispatchOutput ───────────────────────────────────


class TestWebDispatchOutput:
    """Every ``DispatchOutput`` method must produce exactly one
    ``observation`` event on the WebRenderer. The test asserts both
    the event shape (so the frontend's existing observation card
    renderer handles it) and the content (so the user can read it).
    """

    def _make(self):
        from agent_cli.render.web import WebRenderer
        from agent_cli.render.web_hub import WebConnection
        from agent_cli.web.slash import WebDispatchOutput

        renderer = WebRenderer()
        conn = WebConnection(id="t")
        renderer.hub.register(conn)
        return WebDispatchOutput(renderer), conn

    def _pop(self, conn):
        event, data = conn.queue.get(timeout=1.0)
        return event, data

    def test_list_agents_empty(self):
        out, conn = self._make()
        out.list_agents([])
        event, data = self._pop(conn)
        assert event == "observation"
        assert data["tool_name"] == "agents"
        assert data["success"] is True
        assert "(none)" in data["content"]

    def test_list_agents_with_descriptions(self):
        out, conn = self._make()
        out.list_agents([("alpha", "does A"), ("beta", "")])
        event, data = self._pop(conn)
        assert event == "observation"
        assert "@alpha — does A" in data["content"]  # description shown
        assert "@beta" in data["content"]

    def test_list_skills_filters_non_user_invocable(self):
        from agent_cli.skills.models import Skill

        out, conn = self._make()
        out.list_skills(
            {
                "shown": Skill(
                    name="shown",
                    description="visible",
                    prompt_template="",
                    argument_hint="<args>",
                    user_invocable=True,
                ),
                "hidden": Skill(
                    name="hidden",
                    description="x",
                    prompt_template="",
                    user_invocable=False,
                ),
            }
        )
        event, data = self._pop(conn)
        assert event == "observation"
        assert "/shown" in data["content"]
        assert "hidden" not in data["content"]

    def test_list_skills_empty(self):
        out, conn = self._make()
        out.list_skills({})
        event, data = self._pop(conn)
        assert event == "observation"
        assert "No skills available" in data["content"]

    def test_agent_not_found_emits_failure_card(self):
        out, conn = self._make()
        out.agent_not_found("ghost")
        event, data = self._pop(conn)
        assert event == "observation"
        assert data["success"] is False
        assert "@ghost" in data["content"]

    def test_agent_result_is_silent(self):
        """``_dispatch_agent`` already streamed the answer through the
        renderer; emitting again would double-render in the chat."""
        out, conn = self._make()
        out.agent_result("anything")
        assert conn.queue.empty()

    def test_skill_not_found_emits_failure_card(self):
        out, conn = self._make()
        out.skill_not_found("clera")
        event, data = self._pop(conn)
        assert event == "observation"
        assert data["success"] is False
        assert "/clera" in data["content"]

    def test_skill_result_is_silent(self):
        out, conn = self._make()
        out.skill_result("plan", "done")
        out.skill_result("plan", None)
        out.skill_result("plan", "boom", ok=False)
        assert conn.queue.empty()

    def test_failed_skill_through_the_dispatcher_changes_nothing_on_the_web(
        self, base_state, monkeypatch
    ):
        """``(answer, ok)`` 로 바뀐 실패 스킬도 웹에는 종전과 같다 (v10.124.0) —
        처리됨(True), 추가 카드 없음(실패는 스킬 그룹의 group_end 가 이미 보인다)."""
        monkeypatch.setattr(
            "agent_cli.command_dispatch._dispatch_skill",
            lambda *_a, **_kw: ToolResult(False, error="boom"),
        )
        out, conn = self._make()
        assert try_dispatch_agent_or_skill("/plan x", out, **base_state) is True
        assert conn.queue.empty()


# ── Protocol completeness ───────────────────────────────


class TestProtocolCompleteness:
    """Guard against a future ``DispatchOutput`` method addition that
    forgets to update one of the adapters — the surface drift the
    Protocol exists to prevent."""

    @pytest.fixture
    def protocol_methods(self) -> set[str]:
        return {
            name
            for name in dir(DispatchOutput)
            if not name.startswith("_") and callable(getattr(DispatchOutput, name))
        }

    def test_console_implements_every_protocol_method(self, protocol_methods):
        impl_methods = {
            name for name in dir(_ConsoleDispatchOutput) if not name.startswith("_")
        }
        missing = protocol_methods - impl_methods
        assert not missing, f"_ConsoleDispatchOutput missing methods: {missing}"

    def test_web_implements_every_protocol_method(self, protocol_methods):
        from agent_cli.web.slash import WebDispatchOutput

        impl_methods = {
            name for name in dir(WebDispatchOutput) if not name.startswith("_")
        }
        missing = protocol_methods - impl_methods
        assert not missing, f"WebDispatchOutput missing methods: {missing}"


class TestStopEventThreading:
    """stop_event must reach both dispatch paths so the web Stop button
    can halt @agent (via tool_delegate) and /skill (via execute_skill)
    runs at a turn boundary — the plain chat run_loop is wired in the
    worker separately."""

    def test_threaded_to_dispatch_agent(self, base_state, monkeypatch):
        import threading

        captured = {}

        def fake_agent(query, *args, **kwargs):
            captured["stop_event"] = kwargs.get("stop_event")
            return ToolResult(True, output="ok")

        monkeypatch.setattr("agent_cli.command_dispatch._dispatch_agent", fake_agent)
        ev = threading.Event()
        try_dispatch_agent_or_skill(
            "@explorer find it", _RecordingOutput(), stop_event=ev, **base_state
        )
        assert captured["stop_event"] is ev

    def test_threaded_to_dispatch_skill(self, base_state, monkeypatch):
        import threading

        captured = {}

        def fake_skill(query, *args, **kwargs):
            captured["stop_event"] = kwargs.get("stop_event")
            return ToolResult(True, output="ok")

        monkeypatch.setattr("agent_cli.command_dispatch._dispatch_skill", fake_skill)
        ev = threading.Event()
        try_dispatch_agent_or_skill(
            "/plan do it", _RecordingOutput(), stop_event=ev, **base_state
        )
        assert captured["stop_event"] is ev


# ── 경로-선두 메시지 오인 방지 (v4.51.1) ─────────────────────────────


class TestLooksLikeSlashCommand:
    def _f(self):
        from agent_cli.command_table import looks_like_slash_command

        return looks_like_slash_command

    def test_paths_are_not_commands(self, tmp_path):
        f = self._f()
        assert f("/Users/me/proj 를 분석해줘") is False  # 두 번째 슬래시
        assert f("/tmp/report.md 읽어봐") is False
        assert f("/etc 안에 뭐 있어?") is False  # 실존 한-단어 경로
        assert f(str(tmp_path) + " 정리해줘") is False

    def test_commands_still_recognized(self):
        f = self._f()
        assert f("/skills") is True
        assert f("/plan 로그인 기능") is True
        assert f("/create-skill foo") is True  # 하이픈 이름
        assert f("/no-such-skill x") is True  # unknown 도 명령 후보(오타 안전망)

    def test_non_command_shapes_pass_through(self):
        f = self._f()
        assert f("/") is False
        assert f("/?뭐지") is False
        assert f("/한글스킬") is False  # 명령 문법 아님 → chat 으로

    def test_dispatch_lets_path_message_through_to_llm(self):
        # 통합: 경로-선두 메시지는 dispatcher 가 먹지 않고 False(=LLM 경로)
        from agent_cli.command_dispatch import try_dispatch_agent_or_skill

        class _Out:
            def __getattr__(self, name):
                raise AssertionError(f"dispatcher must not handle this ({name})")

        handled = try_dispatch_agent_or_skill(
            "/Users/idujeong/workspace 를 봐줘",
            _Out(),
            binding=make_binding(
                provider=None,
                capabilities=None,
                model="m",
                provider_name="openai",
                base_url="",
                credentials=Credentials(),
            ),
            max_turns=0,
            verbose=False,
            max_depth=2,
            ctx=None,
            session=None,
            mcp_manager=None,
        )
        assert handled is False
