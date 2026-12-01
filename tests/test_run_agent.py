"""run 에이전트 — `agent` ``mode`` "run" (docs/agent-engine/DESIGN.md §2·§3, v10.141.0).

run 은 `spawn(ends_after_task=True)` + 과제 요청이다: 바로 돌아오고 결과는 회신으로 온다. 여기는
그 진입(`run_agent.start_run`·`launch_run`)의 단위 — 상한, 앞 거부 판정(올리기 전), 정지(부른 런에
묶이지 않음 — 자기 ■), 훅(띄울 때·내려올 때), ``@agent``, 명단·주소, 숨은 부작용, 화면 줄. 루프를
통째로 도는 흐름(제자리 대기·회신·끼어들기·resume)은 tests/test_engine_p2.py.
"""

from __future__ import annotations

import io
import json
import threading
import time

import pytest
from rich.console import Console

from agent_cli.actor import RunEnd
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.session_slots import get_agent_registry, set_agent_registry
from agent_cli.subagent import run_agent
from agent_cli.subagent.agent_modes import tool_agent
from agent_cli.subagent.agents_live import AgentInstance, AgentRegistry
from agent_cli.subagent.delegation_checks import (
    depth_or_recursion_refusal,
    run_refusal,
)
from agent_cli.tools.result import ToolResult
from tests.binding_support import make_binding
from tests.loop_kinds import make_caller, runtime_of
from tests.mail_support import agent_wake_lines, is_no_reply

CAPS = ModelCapabilities(
    context_window=32768, max_output_tokens=4096, supports_thinking=False
)


@pytest.fixture
def reg(tmp_path):
    prev = get_agent_registry()
    registry = AgentRegistry(tmp_path / "sess")
    set_agent_registry(registry)
    yield registry
    registry.shutdown_all()
    set_agent_registry(prev)


def _caller(tmp_path, **kw):
    from agent_cli.context.manager import ContextManager

    ctx = ContextManager(tmp_path / "sess", max_context_tokens=10_000)
    kw.setdefault("binding", make_binding(provider=object(), capabilities=CAPS))
    kw.setdefault("stop_event", threading.Event())
    return make_caller(ctx=ctx, **kw)


def _run(reg, caller, **args):
    return run_agent.start_run(
        reg, {"task": "go", **args}, caller=caller, runtime=runtime_of(caller)
    )


def _engine(monkeypatch, fn):
    monkeypatch.setattr("agent_cli.loop.run.run_loop", fn)


def _resident(registry, key="agt-res00001", *, state="idle", profile="code-writer"):
    """명단에만 오른 상주 개체(스레드 없음) — 상한·명단 판정용."""
    tm = AgentInstance(
        key,
        profile_name=profile,
        role_prompt="",
        allowed_tools=None,
        model="m",
        hooks_config=None,
        context_mode="none",
        home_dir=registry.session_dir / "agents" / key,
    )
    tm.state = state
    registry._agents[key] = tm
    return tm


def _wait(pred, timeout=5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end and not pred():
        time.sleep(0.02)
    return pred()


class TestLaunch:
    def test_run_returns_at_once_with_the_request_id(self, tmp_path, reg, monkeypatch):
        gate = threading.Event()

        def engine(kind, start, ctx):
            gate.wait(5)
            return ToolResult(True, output="ok")

        _engine(monkeypatch, engine)
        out = _run(reg, _caller(tmp_path), profile="")
        assert out.success
        m = __import__("re").match(
            r'started agent "(agt-[0-9a-f]{8})" on request "(r-\d+)"', out.output
        )
        assert m, out.output
        tm = reg.get(m.group(1))
        assert tm.ends_after_task and tm.task_id == m.group(2)
        assert (
            tm.home_dir == reg.session_dir / "agents" / tm.key
        )  # 다른 에이전트와 같은 집
        assert [r["id"] for r in reg.awaited_replies("main")] == [m.group(2)]
        gate.set()
        assert _wait(lambda: tm.state == "dead")
        assert reg.awaited_replies("main") == []  # 회신(폴백)이 나갔다

    def test_owner_is_the_agent_key(self, tmp_path, reg, monkeypatch):
        seen = {}

        def engine(kind, start, ctx):
            seen["owner"] = kind.ports.owner
            seen["kind"] = type(kind).__name__
            return ToolResult(True, output="ok")

        _engine(monkeypatch, engine)
        _run(reg, _caller(tmp_path))
        assert _wait(lambda: "owner" in seen)
        assert seen["owner"].startswith("agent:agt-") and seen["kind"] == "ResidentLoop"


class TestCap:
    def test_run_over_the_cap_gets_the_spawn_sentence(self, tmp_path, reg):
        reg.set_max_agents(1)
        _resident(reg)
        out = _run(reg, _caller(tmp_path))
        assert out.error == f"Delegation rejected: {reg.agent_limit_refusal()}"
        assert not [t for t in reg._agents.values() if t.ends_after_task]

    def test_spawn_uses_the_same_sentence(self, reg):
        reg.set_max_agents(1)
        _resident(reg)
        _key, err = reg.spawn(profile="", name="x")
        assert err == reg.agent_limit_refusal()


class TestChecks:
    def test_order_empty_provider_recursion_depth(self):
        b = make_binding(provider=object(), capabilities=CAPS)
        kw = {"agent_name": "a", "agent_stack": ["a"], "depth": 9, "max_depth": 2}
        assert (
            run_refusal(task=" ", binding=None, **kw)
            == "Delegation rejected: empty task"
        )
        assert (
            run_refusal(task="t", binding=None, **kw)
            == "Delegation rejected: missing provider/capabilities"
        )
        assert run_refusal(task="t", binding=b, **kw).startswith(
            "Recursive agent call blocked"
        )
        assert run_refusal(
            task="t", binding=b, agent_name="a", agent_stack=[], depth=2, max_depth=2
        ).startswith("Maximum call depth reached")

    def test_refused_runs_never_reach_the_registry(self, tmp_path, reg):
        for caller_kw, args in (
            ({"depth": 2}, {}),
            ({"agent_stack": ["general"]}, {"profile": "general"}),
            ({}, {"task": "  "}),
        ):
            out = _run(reg, _caller(tmp_path, **caller_kw), **args)
            assert not out.success
        assert reg._agents == {}

    def test_spawn_checks_with_the_callers_depth_and_stack(self, reg):
        _key, err = reg.spawn(profile="", runtime={"depth": 2, "max_depth": 2})
        assert err == depth_or_recursion_refusal("", [], 2, 2)
        _key, err = reg.spawn(profile="general", agent_stack=["general"])
        assert err.startswith("Recursive agent call blocked")

    def test_agent_spawned_by_an_agent_is_one_deeper(self, tmp_path, reg, monkeypatch):
        seen = []
        _engine(
            monkeypatch,
            lambda kind, start, ctx: (
                seen.append(kind.depth),
                ToolResult(True, output="o"),
            )[1],
        )
        caller = _caller(tmp_path, depth=1, max_depth=3, owner="agent:agt-p")
        _run(reg, caller)
        assert _wait(lambda: seen) and seen == [2]


class TestStop:
    """v10.142.0: run 은 부른 런의 정지에 묶이지 않는다 — 방 ■·Ctrl+C 한 번은 main 만(사용자 결정).
    run 은 자기 ■(`stop_run`)·✕·"모두 정지" 로 멈추고 요청자에게 stopped 회신이 간다(tests/test_agent_stop.py)."""

    def test_callers_stop_does_not_stop_the_run(self, tmp_path, reg, monkeypatch):
        caller = _caller(tmp_path)
        seen = threading.Event()
        release = threading.Event()

        def engine(kind, start, ctx):
            seen.set()
            release.wait(5)
            return ToolResult(True, output="ok")

        _engine(monkeypatch, engine)
        _run(reg, caller)
        (tm,) = reg._agents.values()
        assert seen.wait(5)
        caller.stop_event.set()  # 방 ■ — main 만
        assert not tm.stop_event.is_set() and not tm.run_stop.is_set()
        release.set()
        assert _wait(lambda: tm.state == "dead")

    def test_run_agent_comes_down_when_its_own_stop_is_pressed(
        self, tmp_path, reg, monkeypatch
    ):
        caller = _caller(tmp_path)
        seen = threading.Event()

        def engine(kind, start, ctx):
            seen.set()
            while not start.stop_event.is_set():
                time.sleep(0.002)
            return ToolResult(False, error="Interrupted by user")

        _engine(monkeypatch, engine)
        _run(reg, caller)
        (tm,) = reg._agents.values()
        assert seen.wait(5)
        assert reg.stop_run(tm.key) == ""
        assert _wait(lambda: tm.state == "dead") and tm.stop_event.is_set()
        # 요청자는 stopped 회신을 받았다 — 기다림이 닫혔다
        assert reg.awaited_replies("main") == []
        assert [m.mark for m in reg.queued_for("main")] == ["stopped by user"]


class TestHooks:
    def test_agent_start_at_launch_and_end_when_it_comes_down(
        self, tmp_path, reg, monkeypatch
    ):
        fired = []

        class Hooks:
            def fire(self, event, **kw):
                fired.append((event, kw))

        gate = threading.Event()

        def engine(kind, start, ctx):
            gate.wait(5)
            return ToolResult(True, output="hook-out")

        _engine(monkeypatch, engine)
        caller = _caller(tmp_path, hook_runner=Hooks(), turn=4)
        _run(reg, caller, profile="")
        assert [e for e, _ in fired] == ["OnAgentStart"]  # 띄울 때 — 아직 안 끝났다
        start = fired[0][1]
        assert start["tool_name"] == "agent" and start["tool_input"]["task"] == "go"
        assert start["turn"] == 4
        gate.set()
        assert _wait(lambda: len(fired) == 2)
        event, end = fired[1]
        assert event == "OnAgentEnd" and end["delegate_result"].output == "hook-out"


class TestAtAgent:
    def test_at_agent_waits_for_the_reply_and_keeps_it_off_mains_mail(
        self, tmp_path, reg, monkeypatch
    ):
        from agent_cli.context.manager import ContextManager
        from agent_cli.main import _dispatch_agent

        _engine(monkeypatch, lambda kind, start, ctx: ToolResult(True, output="hello"))
        ctx = ContextManager(tmp_path / "sess", max_context_tokens=10_000)
        r = _dispatch_agent(
            "@general look around",
            make_binding(provider=object(), capabilities=CAPS),
            ctx=ctx,
            agent_registry=reg,
            mcp_manager=None,
        )
        # 답은 `reply` 하나 — `reply` 없이 끝났으니 답 자리에 하니스의 사실 문장, 명령은 실패(v10.177.8)
        assert (r.success, r.stopped) == (False, False)
        assert is_no_reply(r.error) and "hello" not in r.error
        assert not reg.arrived_for(
            "main", waking_only=False, words=False
        )  # 명령의 답 — main 의 다음 턴 메일이 아니다
        (tm,) = reg._agents.values()
        assert tm.profile_name == "general" and tm.context_mode == "fork"
        assert _wait(lambda: tm.state == "dead")

    @staticmethod
    def _stopped_by_the_user(reg, monkeypatch, how):
        """`@general` 의 에이전트가 일하는 동안 사람이 그 에이전트를 멈춘다(■ 런 정지 또는 ✕ 제거)."""
        working = threading.Event()

        def engine(kind, start, ctx):
            working.set()
            while not start.stop_event.is_set():
                time.sleep(0.005)
            return ToolResult(False, error="Interrupted by user", stopped=True)

        _engine(monkeypatch, engine)

        def stopper():
            working.wait(5)
            (tm,) = reg._agents.values()
            getattr(reg, how)(tm.key)

        threading.Thread(target=stopper, daemon=True).start()

    @pytest.mark.parametrize("how", ["stop_run", "kill"])
    def test_an_agent_the_user_stops_mid_command(self, tmp_path, reg, monkeypatch, how):
        from agent_cli.context.manager import ContextManager
        from agent_cli.main import _dispatch_agent

        self._stopped_by_the_user(reg, monkeypatch, how)
        ctx = ContextManager(tmp_path / "sess", max_context_tokens=10_000)
        r = _dispatch_agent(
            "@general look around",
            make_binding(provider=object(), capabilities=CAPS),
            ctx=ctx,
            agent_registry=reg,
            mcp_manager=None,
            stop_event=threading.Event(),
        )
        (tm,) = reg._agents.values()
        # 답 자리 = 그 정지 회신 본문, 판정 = 멈춤 (v10.177.20 — 종전 "agent general ended without a reply"·실패)
        assert (r.success, r.stopped) == (False, True)
        assert r.error.startswith(
            f'The user stopped {tm.key} while it was working on your request [r-1] ("look around").'
        )
        # 위임 레코드(모델이 읽는 글)도 그 회신 — 제안서 4.1
        (rec,) = [m for m in ctx.get_raw_messages() if m.get("tool") == "agent"]
        assert rec["content"] == r.error
        # 정지 회신은 명령의 답이다 — main 의 메일로 새지 않는다(133)
        assert _wait(lambda: tm.state == "dead")
        assert not reg.arrived_for("main", waking_only=False, words=False)

    def test_main_stopped_while_the_command_waits(self, tmp_path, reg, monkeypatch):
        """main ■(Ctrl+C 한 번) — 명령의 기다림을 멈춘다(K10). 에이전트는 계속한다."""
        from agent_cli.context.manager import ContextManager
        from agent_cli.main import AT_AGENT_STOPPED, _dispatch_agent

        working = threading.Event()
        gate = threading.Event()

        def engine(kind, start, ctx):
            working.set()
            gate.wait(5)
            return ToolResult(True, output="x")

        _engine(monkeypatch, engine)
        stop = threading.Event()
        threading.Thread(
            target=lambda: (working.wait(5), stop.set()), daemon=True
        ).start()
        try:
            r = _dispatch_agent(
                "@general look around",
                make_binding(provider=object(), capabilities=CAPS),
                ctx=ContextManager(tmp_path / "sess", max_context_tokens=10_000),
                agent_registry=reg,
                mcp_manager=None,
                stop_event=stop,
            )
        finally:
            gate.set()
        (tm,) = reg._agents.values()
        # 판정 = 멈춤 (v10.177.20), 글은 그대로
        assert (r.success, r.stopped, r.error) == (
            False,
            True,
            AT_AGENT_STOPPED.format(key=tm.key, rid="r-1"),
        )

    def test_an_agent_whose_worker_dies_mid_command(self, tmp_path, reg, monkeypatch):
        """`@general` 의 워커가 런 도중 죽는다(런 안의 `except Exception` 을 빠져나가는 예외) — 하니스의 사망 회신이 답 자리에 선다."""
        from agent_cli.context.manager import ContextManager
        from agent_cli.main import _dispatch_agent

        class WorkerDies(BaseException):
            pass

        def engine(kind, start, ctx):
            raise WorkerDies("boom")

        _engine(monkeypatch, engine)
        r = _dispatch_agent(
            "@general look around",
            make_binding(provider=object(), capabilities=CAPS),
            ctx=ContextManager(tmp_path / "sess", max_context_tokens=10_000),
            agent_registry=reg,
            mcp_manager=None,
            stop_event=threading.Event(),
        )
        (tm,) = reg._agents.values()
        # 사망 회신은 성공이 아니다 (v10.177.21) — 종전 성공(답 = 사망 문장, run 0·결과 파일)
        assert (r.success, r.stopped) == (False, False)
        assert r.error.startswith(
            f'{tm.key} died while it was working on your request [r-1] ("look around").'
        )

    def test_at_agent_without_a_registry_says_so(self, tmp_path):
        from agent_cli.main import _dispatch_agent
        from agent_cli.subagent.agent_modes import NO_REGISTRY

        r = _dispatch_agent(
            "@general look",
            make_binding(provider=object(), capabilities=CAPS),
            mcp_manager=None,
        )
        assert (r.success, r.stopped, r.error) == (False, False, NO_REGISTRY)


class TestListedAndAddressable:
    def _with_run(self, reg, *, state="busy", profile="code-reviewer"):
        tm = _resident(reg, "agt-run00009", state=state, profile=profile)
        tm.ends_after_task = True
        return tm

    def test_live_run_agent_is_in_the_roster_status_and_addressing(self, reg):
        from agent_cli.prompts.system_prompt import build_live_agents_section

        self._with_run(reg)
        tail = build_live_agents_section(reg, include_state=True)
        assert "`agt-run00009` (code-reviewer · run) [busy]" in tail
        assert "[code-reviewer · run] busy" in reg.format_status("agt-run00009")
        assert reg.resolve_key("agt-run00009") == "agt-run00009"
        assert reg.request("agt-run00009", "hi", author="user:ana") == ""

    def test_finished_run_leaves_the_model_roster_but_stays_on_screen(self, reg):
        from agent_cli.prompts.system_prompt import build_live_agents_section

        self._with_run(reg, state="dead")
        assert "agt-run00009" not in build_live_agents_section(reg, include_state=True)
        (row,) = reg.roster_snapshot()
        assert row["ends_after_task"] is True and row["state"] == "dead"
        assert "resumable" not in reg.format_status("agt-run00009")

    def test_runs_never_block_a_spawn_of_that_profile(self, reg):
        self._with_run(reg, state="dead", profile="")
        assert reg._duplicate_label("", "") == ""
        tm = self._with_run(reg, state="busy", profile="code-reviewer")
        tm.instance_name = "x"
        assert reg._duplicate_label("code-reviewer", "x") == ""

    def test_dead_run_is_not_a_same_profile_hint_on_spawn(self, reg, monkeypatch):
        from agent_cli.subagent.agent_modes import _agent_spawn

        self._with_run(reg, state="dead", profile="code-writer")
        monkeypatch.setattr(reg, "spawn", lambda **kw: ("agt-new00001", ""))
        out = _agent_spawn(
            reg, {"profile": "code-writer"}, caller=make_caller(), runtime={}
        )
        assert "agt-run00009" not in out.output

    def test_parallel_same_profile_runs_are_allowed(self, tmp_path, reg, monkeypatch):
        gate = threading.Event()
        _engine(
            monkeypatch,
            lambda kind, start, ctx: (gate.wait(5), ToolResult(True, output="o"))[1],
        )
        caller = _caller(tmp_path)
        a = _run(reg, caller, profile="general")
        b = _run(reg, caller, profile="general")
        gate.set()
        assert a.success and b.success


class TestNoHiddenSideEffects:
    def test_lookups_do_not_save_or_notify(self, reg, monkeypatch):
        tm = _resident(reg)
        run_tm = _resident(reg, "agt-run00002")
        run_tm.ends_after_task = True
        writes = []
        monkeypatch.setattr(reg, "_save_state", lambda: writes.append("save"))
        monkeypatch.setattr(reg, "_notify_roster", lambda: writes.append("roster"))
        reg.roster_snapshot()
        reg.format_status()
        reg.format_status(tm.key)
        reg.resolve_key(tm.key)
        reg.resolve_key(run_tm.key)
        reg.agent_limit_refusal()
        agent_wake_lines(reg, "main")
        reg.awaited_replies("main")
        RunEnd.of((ToolResult(True, output="x"), 0.0))
        assert writes == []
        assert not tm.stop_event.is_set() and tm.state == "idle"

    def test_checks_and_current_task_id_are_pure(self):
        from agent_cli.render.base import Renderer
        from agent_cli.render.web import WebRenderer

        stack = ["a"]
        depth_or_recursion_refusal("a", stack, 0, 2)
        assert stack == ["a"]
        assert Renderer.current_task_id(object()) == ""
        w = WebRenderer()
        n = len(w.hub.events)
        assert w.current_task_id() == ""
        assert len(w.hub.events) == n

    def test_tool_agent_refreshes_the_registry_runtime_only_for_main(self, reg):
        tool_agent(
            {"mode": "status"}, registry=reg, caller=make_caller(), runtime={"x": 1}
        )
        assert reg.runtime == {"x": 1}
        tool_agent(
            {"mode": "status"},
            registry=reg,
            caller=make_caller(depth=1, owner="agent:a"),
            runtime={"x": 2},
        )
        assert reg.runtime == {"x": 1}  # 에이전트의 호출은 main 의 기본값을 덮지 않는다


class TestCliAgentLines:
    def _r(self):
        from agent_cli.render.minimal import MinimalRenderer

        out = io.StringIO()
        return MinimalRenderer(Console(file=out, width=200, force_terminal=False)), out

    def test_one_line_per_tool_step_and_nothing_else(self):
        r, out = self._r()
        r.begin_agent_work(
            key="agt-3", item="r-1", profile="explorer", message="find\nall"
        )
        r.thought("thinking hard", 1)
        r.action("shell", json.dumps({"command": "rg -n parse src/"}), 1)
        r.observation("lots of output", 1, tool_name="shell", success=True)
        r.action("read_file", json.dumps({"path": "src/a.py"}), 2)
        r.observation("ERROR: nope", 2, tool_name="read_file", success=False)
        r.final("the answer", 3)
        r.end_agent_work(key="agt-3", item="r-1", success=True, duration_s=2.0)
        assert out.getvalue().splitlines() == [
            "  agt-3 │ ▶ explorer · find",
            "  agt-3 │ shell  rg -n parse src/  ✓",
            "  agt-3 │ read_file  src/a.py  ✗",
            "  agt-3 │ ✓ done (2.0s)",
        ]

    def test_main_message_and_wait_lines(self):
        """§6: main 의 `message` 는 ``✉ message → agt-3 (notice) …``, 제자리 대기는 ⏳ 한 줄."""
        r, out = self._r()
        r.action(
            "message",
            json.dumps(
                {
                    "to": "agt-3",
                    "text": "Scope change: ignore tests/",
                    "expects_reply": False,
                }
            ),
            1,
        )
        r.wait_in_place(True, [{"id": "r-21", "from": "agent:agt-3", "text": "t"}])
        r.wait_in_place(False, [])
        lines = out.getvalue().splitlines()
        assert "  ✉ message → agt-3 (notice) Scope change: ignore tests/" in lines
        assert any(
            "⏳ waiting for 1 reply (r-21) — type to steer or give new work" in ln
            for ln in lines
        )
        assert len([ln for ln in lines if "⏳" in ln]) == 1  # 깰 때는 찍지 않는다

    def test_wait_line_names_jobs_and_monitors(self):
        """5c-1 결정 C: 작업·모니터·예약만 기다려도 그린다 — 회신 다음에 짧은 이름. 깨울 것이 없으면 찍지 않는다."""
        r, out = self._r()
        r.wait_in_place(True, [], others=["job #1"])
        r.wait_in_place(
            True,
            [{"id": "r-21", "from": "agent:agt-3", "text": "t"}],
            others=["job #1", "monitor m-2"],
        )
        r.wait_in_place(True, [])
        lines = [ln.strip() for ln in out.getvalue().splitlines() if "⏳" in ln]
        assert lines == [
            "⏳ waiting for job #1 — type to steer or give new work, Enter to send",
            (
                "⏳ waiting for 1 reply (r-21), job #1, monitor m-2 — type to steer or "
                "give new work, Enter to send"
            ),
        ]

    def test_reply_notice_line(self, monkeypatch):
        from agent_cli.main import _agent_mail_notice

        seen = []

        class R:
            def agent_mail_hint(self, *, key, kind, text):
                seen.append(text)

        monkeypatch.setattr("agent_cli.render.get_renderer", lambda: R())
        _agent_mail_notice(
            {
                "kind": "peer_message",
                "key": "agt-3",
                "output": "7 callers under src/",
                "re": "r-21",
            },
            True,
        )
        assert seen == ["↩ reply r-21 ← agt-3  7 callers under src/"]


class TestWebRunScope:
    def test_task_run_payload_names_channel_dir_and_caller(self):
        from agent_cli.render.web import WebRenderer

        w = WebRenderer()
        w.begin_agent_work(
            key="agt-1",
            item="r-4",
            profile="explorer",
            message="go",
            caller_task="agt-9#u-1",
        )
        start = next(dict(d) for e, d in w.hub.events if e == "scope_start")
        assert start["channel"] == "agt-1" and start["ctx_dir"] == "agents/agt-1"
        assert start["run"] is True and start["caller_task"] == "agt-9#u-1"
        assert w.current_task_id() == "agt-1#r-4"
        w.end_agent_work(key="agt-1", item="r-4", success=True, duration_s=0.0)
        assert w.current_task_id() == ""

    def test_other_runs_have_no_caller_card(self):
        from agent_cli.render.web import WebRenderer

        w = WebRenderer()
        w.begin_agent_work(key="agt-2", item="u-1", profile="", message="hi")
        start = next(dict(d) for e, d in w.hub.events if e == "scope_start")
        assert start["ctx_dir"] == "agents/agt-2" and start["channel"] == "agt-2"
        assert "run" not in start and "caller_task" not in start

    def test_wait_in_place_sticky(self):
        from agent_cli.render.web import WebRenderer

        w = WebRenderer()
        w.wait_in_place(True, [{"id": "r-21", "from": "agent:agt-3", "text": "t"}])
        assert w.hub.sticky_payload("waiting_in_place") == {
            "waiting": True,
            "awaited": [{"id": "r-21", "from": "agt-3"}],
        }
        w.wait_in_place(False, [])
        assert w.hub.sticky_payload("waiting_in_place") is None

    def test_wait_in_place_sticky_carries_other_names(self):
        """5c-1 결정 C: 작업만 기다려도 스티키가 선다 — ``others`` 는 있을 때만 실린다."""
        from agent_cli.render.web import WebRenderer

        w = WebRenderer()
        w.wait_in_place(True, [], others=["job #1"])
        assert w.hub.sticky_payload("waiting_in_place") == {
            "waiting": True,
            "awaited": [],
            "others": ["job #1"],
        }
        w.wait_in_place(False, [])
        assert w.hub.sticky_payload("waiting_in_place") is None
