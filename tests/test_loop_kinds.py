"""`LoopKind` 기본 틀 (v10.87.0, docs/loop-kinds/DESIGN.md) — 템플릿 순서·엔진 계약·호출자.

종류 다섯의 각자 동작은 각자의 테스트(oneshot·skill·agents_live·harness·pump)가 본다.
여기는 공용 틀만: ``run()`` 이 ⑬ ctx → ⑭ 스코프 → 엔진 → ⑱ 정리 → ⑰ 결과 순서로 돌고,
거절·예외가 어디로 가는지, 엔진 호출 모양이 가짜 러너 계약과 같은지.
"""

from __future__ import annotations

import pytest

from agent_cli.loop.kind import Caller, LoopKind, LoopKindError, PrivateLoop, Start
from agent_cli.tools.result import ToolResult
from tests.loop_kinds import make_caller, make_kind
from tests.loop_ports import make_ports, queue_inbox
from tests.mail_support import absorbed_mail


class _Trace(LoopKind):
    """순서를 기록하는 종류."""

    def __init__(self, *, reject=False, boom=False, engine=None):
        self.owner = "main"
        self.ports = make_ports()
        self.log: list[str] = []
        self._reject, self._boom = reject, boom
        self.engine = engine

    def start(self):
        return Start(query="q")

    def make_ctx(self, start):
        self.log.append("ctx")
        if self._reject:
            raise LoopKindError("no ctx")
        return "CTX"

    def open_scope(self, start):
        self.log.append("open")
        return "H"

    def close_scope(self, handle, finished, secs):
        self.log.append(f"close:{handle}:{finished!r}")

    def finish(self, result, secs, released):
        self.log.append(f"finish:{released}")
        if self._boom:
            raise RuntimeError("boom")
        return ("done", result)

    def release(self):
        self.log.append("release")
        return "R"

    def rejected(self, reason):
        self.log.append(f"rejected:{reason}")
        return ("rejected", reason)

    def crashed(self, exc, secs):
        self.log.append(f"crashed:{exc}")
        return ("crashed", str(exc))


def _engine(kind, start, ctx):
    return ToolResult(True, output=f"{start.query}@{ctx}"), 0.01


class TestTemplateOrder:
    def test_happy_path_runs_in_order_and_closes_with_the_finished_value(self):
        k = _Trace(engine=_engine)
        out = k.run()
        assert out[0] == "done" and out[1].output == "q@CTX"
        assert k.log == ["open", "ctx", "release", "finish:R", f"close:H:{out!r}"]

    def test_rejected_ctx_skips_engine_and_release_but_closes_the_scope(self):
        k = _Trace(reject=True, engine=_engine)
        out = k.run()
        assert out == ("rejected", "no ctx")
        assert k.log == ["open", "ctx", "rejected:no ctx", f"close:H:{out!r}"]

    def test_engine_exception_still_releases_then_goes_to_crashed(self):
        def bad(kind, start, ctx):
            raise ValueError("engine died")

        k = _Trace(engine=bad)
        out = k.run()
        assert out == ("crashed", "engine died")
        assert k.log == [
            "open",
            "ctx",
            "release",
            "crashed:engine died",
            f"close:H:{out!r}",
        ]

    def test_finish_exception_goes_to_crashed(self):
        k = _Trace(boom=True, engine=_engine)
        assert k.run() == ("crashed", "boom")

    def test_defaults_reraise(self):
        class Bare(LoopKind):
            owner = "main"

            def __init__(self):
                self.ports = make_ports()

            def make_ctx(self, start):
                raise LoopKindError("x")

        with pytest.raises(LoopKindError):
            Bare().run(Start(query="q"))


class TestEngineContract:
    def test_default_engine_is_run_loop_read_at_call_time(self, monkeypatch):
        """`patch("agent_cli.loop.run.run_loop")` 하나가 다섯 종류 전부에 닿는다. 엔진은
        종류 자신·시작·ctx 를 받는다 (v10.132.0) — 종전엔 종류가 자기를 키워드로 폈다."""
        seen = {}

        def fake(kind, start, ctx):
            seen.update(kind=kind, start=start, ctx=ctx)
            return ToolResult(True, output="ok")

        monkeypatch.setattr("agent_cli.loop.run.run_loop", fake)
        k = _Trace()
        k.depth, k.max_depth, k.tools, k.agent_name = 1, 3, ["shell"], "explorer"
        stop = object()
        k.stop_event = stop
        k.run()
        assert seen["kind"] is k
        assert seen["start"].query == "q" and seen["ctx"] == "CTX"
        kind = seen["kind"]
        assert kind.depth == 1 and kind.max_depth == 3
        assert kind.tools == ["shell"] and kind.agent_name == "explorer"
        assert kind.stop_event is stop and kind.verbose is False
        assert kind.ports is k.ports

    def test_start_stop_event_wins_over_the_kinds(self):
        """중단 핸들: 런의 것(main — 펌프가 런마다 새로) > 종류의 것 > 새 Event."""
        import threading
        from unittest.mock import MagicMock

        from agent_cli.loop.core import AgentLoop
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.loopkit import static_binding

        run_ev, kind_ev = threading.Event(), threading.Event()
        k = make_kind(
            binding=static_binding(
                provider=MagicMock(),
                capabilities=ModelCapabilities(8192, 1024, False),
                model="m",
            )
        )
        k.stop_event = kind_ev
        loop = AgentLoop(k, Start(query="q", stop_event=run_ev), None)
        assert loop.stop_event is run_ev
        assert AgentLoop(k, Start(query="q"), None).stop_event is kind_ev
        k.stop_event = None
        fresh = AgentLoop(k, Start(query="q"), None).stop_event
        assert isinstance(fresh, threading.Event) and fresh not in (run_ev, kind_ev)

    def test_engine_contract_is_kind_start_ctx(self):
        """종류가 엔진에 넘기는 모양 = `run_loop` 의 서명 = `AgentLoop.__init__` 의 서명 —
        셋 중 하나만 바뀌면 다섯 종류가 첫 런에서 `TypeError` 로 죽는다."""
        import inspect

        from agent_cli.loop.core import AgentLoop
        from agent_cli.loop.run import run_loop

        assert list(inspect.signature(run_loop).parameters) == ["kind", "start", "ctx"]
        assert list(inspect.signature(AgentLoop.__init__).parameters) == [
            "self",
            "kind",
            "start",
            "ctx",
        ]
        inspect.signature(run_loop).bind(_Trace(), Start(query="q"), "CTX")


class TestCaller:
    def test_from_loop_reads_the_running_loops_config(self):
        from agent_cli.loop.state import LoopState
        from tests.loopkit import make_config

        cfg = make_config(owner="agent:k", depth=1, max_depth=4, tools_list=["shell"])
        state = LoopState()
        c = Caller.from_loop(cfg, state, ctx="CTX")
        assert c.owner == "agent:k" and c.depth == 1 and c.max_depth == 4
        assert c.tools == ["shell"] and c.ctx == "CTX"
        assert c.stop_event is state.stop_event

    def test_main_session_is_depth_zero_with_every_tool(self):
        c = Caller.main_session(binding=None, ctx=None, session=None, mcp_manager=None)
        assert c.owner == "main" and c.depth == 0 and c.tools is None

    def test_make_caller_is_a_main_caller(self):
        c = make_caller(depth=2)
        assert c.owner == "main" and c.depth == 2


class TestPrivateLoop:
    def test_private_ports_absorb_their_own_mailbox_and_release_the_owner(
        self, monkeypatch
    ):
        from agent_cli.session_slots import set_agent_registry
        from agent_cli.subagent.agents_live import AgentRegistry

        reg = AgentRegistry(None)
        set_agent_registry(reg)
        try:
            k = PrivateLoop("harness:t9")
            assert k.ports.owner == "harness:t9" and k.ports.wakeable()
            reg.deliver(
                "harness:t9",
                mail={"kind": "job", "output": "job #1 finished", "success": True},
                text="job #1 finished",
                author="harness",
            )
            assert [m["record"]["tool"] for m in k.ports.mailbox.take()] == ["job"]
            reg.deliver(
                "harness:t9",
                mail={"kind": "job", "output": "late", "success": True},
                text="late",
                author="harness",
            )
            k.release()
            assert reg.take_mail("harness:t9") == []  # 메일함이 버려졌다
        finally:
            set_agent_registry(None)


# ── PR 2 (v10.88.0): 엔진이 종류에게 묻는다 ─────────────────────────────────


class TestKindsStateTheirPolicy:
    """다섯 종류의 ⑯ wait 정책·⑮ 흡수·⑨ 윤곽 — 명시된 값. 맨 종류(`make_kind`)는 포트·깊이에서
    같은 답을 유도한다(종전 엔진의 플래그 추측과 같은 규칙, 한 곳에)."""

    def _kinds(self, tmp_path):

        from agent_cli.context.manager import ContextManager
        from agent_cli.harness.jobs import HarnessLoop
        from agent_cli.runtime import MainLoop
        from agent_cli.skills.executor import SkillLoop
        from agent_cli.skills.models import Skill
        from agent_cli.subagent.agents_live import AgentInstance, AgentRegistry
        from agent_cli.subagent.resident_loop import ResidentLoop
        from tests.binding_support import make_binding

        class _Reg:  # 스킬 런은 레지스트리에서 자기 주소의 질문 포트를 받는다(6b)
            def question_port(self, key=None, *, address="", name=""):
                return object()

            def absorb_main(self):  # main 의 턴 경계 흡수
                return []

            def message_handler(self, sender):  # main 의 `message`
                return object()

        reg = _Reg()
        main = MainLoop(
            binding=make_binding(model="m"),
            ctx=None,
            session=None,
            agent_registry=reg,
            mcp_manager=None,
            enqueue_user_message=lambda text, nickname: {},
            route_message=lambda t, i: False,
            max_turns=0,
            max_depth=2,
            verbose=False,
            record_turns=True,
            hooks_config=None,
            graceful_interrupt=False,
        )
        caller = make_caller(binding=make_binding(model="m"), agent_registry=reg)
        skill = SkillLoop(
            Skill(name="s", description="", prompt_template="x"), "", caller
        )
        # run 에이전트 — v10.141.0 부터 상주와 같은 종류(`ResidentLoop`), 값 ends_after_task
        one = ResidentLoop(
            AgentInstance(
                "agt-t",
                profile_name="",
                role_prompt="",
                allowed_tools=None,
                model="",
                hooks_config=None,
                context_mode="none",
                home_dir=tmp_path / "agents" / "agt-t",
                ends_after_task=True,
            ),
            AgentRegistry(tmp_path),
            disp="anon",
        )
        harness = HarnessLoop(
            "auditor",
            "1-2",
            "t",
            "body",
            {},
            runtime={"binding": make_binding(model="m")},
            session_ctx=ContextManager(tmp_path / "s", max_context_tokens=1000),
            stop_event=None,
        )
        return main, skill, one, harness, reg

    def test_who_can_wait(self, tmp_path):
        """`wait` 는 깨울 길(받을 상자)이 있는 루프면 제자리에서 기다리고, 없으면 거부한다(5c-1: 정책 셋 → 이 하나,
        `ports.wakeable`). 6b: 스킬 런도 자기 주소의 상자가 있다 — 자기가 건 질문의 답을 기다린다."""
        main, skill, one, harness, _ = self._kinds(tmp_path)
        assert one.ports.wakeable() and harness.ports.wakeable()
        assert main.ports.wakeable()  # main 상자(레지스트리의 `absorb_main`)
        assert skill.ports.wakeable()  # 자기 주소(`skill:…`)의 상자
        # 맨 종류: 상자가 없으면 거부, 있으면 기다린다
        assert not make_kind().ports.wakeable()
        assert make_kind(
            ports=make_ports(inbox=queue_inbox(lambda: None))
        ).ports.wakeable()

    def test_skill_does_not_absorb_the_callers_mail(self, tmp_path):
        """D1: main 아래 스킬은 main 레지스트리의 회신을 흡수하지 않는다 — 스킬엔 `reply` 가 없고
        빚이 main 이름으로 적혔다. 종전엔 `agent_registry` 만 보고 흡수했다."""

        class _Reg:
            def absorb_main(self):
                return [{"mail": {"key": "agt-1", "output": "late reply"}}]

            def question_port(self, key=None, *, address="", name=""):
                return object()

        caller = make_caller(agent_registry=_Reg())
        from agent_cli.skills.executor import SkillLoop
        from agent_cli.skills.models import Skill

        skill = SkillLoop(
            Skill(name="s", description="", prompt_template="x"), "", caller
        )
        assert skill.intake() == []
        # main 상자를 흡수하는 맨 종류는 받는다
        bare = make_kind(ports=make_ports(agent_registry=_Reg()))
        assert [i["mail"]["output"] for i in bare.intake()] == ["late reply"]

    def test_prompt_profile(self, tmp_path):
        main, skill, one, harness, _ = self._kinds(tmp_path)
        p = main.prompt_profile()
        assert p.role == "" and p.answer_route == "user"
        assert skill.prompt_profile().answer_route == "result"
        assert one.prompt_profile().answer_route == "reply"
        # `ask` 안내는 에이전트만(포트의 술어 하나): run 에이전트는 받고, main·스킬은 받지 않는다
        assert one.ports.ask_guide()
        assert not main.ports.ask_guide() and not skill.ports.ask_guide()
        assert harness.prompt_profile().role == "body"
        assert skill.renders() is False and one.renders() and main.renders()
        assert main.owns_main_view and not skill.owns_main_view


class TestEngineAsksTheKind:
    def test_no_kind_sniffing_left_in_the_engine(self):
        """엔진(`loop/*.py`)에 종류 추측이 남지 않았다 — 종전 여덟 자리의 표현을 소스에서 금지."""
        import pathlib

        banned = [
            "cfg.wakeable",
            "is_private_owner(self.cfg.owner)",
            "is_private_owner(self.cfg.kind.ports.owner)",  # v10.133.0 의 같은 추측
            "dequeue_user_message is None",
            "dequeue_user_message is not None",
            "message_handler is not None",
            ".peer_roster",
            "not self.skill_name",
            "render=not self",
            "questions.nonblocking",
            "questions.key",
            "self.cfg.depth > 0",
            "self.cfg.kind.depth > 0",  # v10.133.0 의 같은 추측
        ]
        hits = []
        for f in pathlib.Path("agent_cli/loop").glob("*.py"):
            if f.name in ("kind.py", "ports.py"):  # 종류와 포트 자신은 자기 상태를 본다
                continue
            src = f.read_text()
            for b in banned:
                if b in src:
                    hits.append(f"{f.name}: {b}")
        assert hits == [], hits

    def test_intake_dispatches_each_item_shape(self, tmp_path):
        """종류가 돌려준 항목을 엔진이 모양대로 넣는다 — message 는 조종 메시지, record 는 관찰,
        user_request 는 장부에."""
        from types import SimpleNamespace

        from agent_cli.loop.core import AgentLoop
        from agent_cli.loop.ledger import Ledger

        class _Kind:
            owns_main_view = False

            def intake(self):
                return [
                    {"message": {"text": "steer", "nickname": "dj", "id": "u-1"}},
                    {
                        "record": {
                            "role": "user",
                            "tool": "job",
                            "content": "job #1 done",
                        }
                    },
                    {"user_request": {"id": "u-2", "author": "user:dj", "text": "do"}},
                ]

        loop = AgentLoop.__new__(AgentLoop)
        loop._state = SimpleNamespace(ledger=Ledger(), turn=0)
        loop._config = SimpleNamespace(kind=_Kind())
        loop.ctx = None
        loop.messages = []
        loop.task_log = []
        loop.route_message = None
        loop.turn = 0
        resets: list[int] = []
        # 사람의 새 말(main 상자의 말·창의 요청)마다 진전 없는 응답의 연속 수를 0 으로 — 메일·기록은 아니다
        loop._dispatch = SimpleNamespace(reset_no_progress=lambda: resets.append(1))
        loop._intake()
        assert len(resets) == 2
        assert [m["content"] for m in loop.messages] == [
            "[dj]: steer",
            "job #1 done",
            "[user:dj]: do",
        ]
        assert sorted(loop._state.ledger.request_ids()) == ["u-1", "u-2"]

    def test_loop_config_without_a_kind_gets_a_bare_one(self):
        from agent_cli.loop.kind import LoopKind
        from tests.loopkit import make_config

        cfg = make_config(owner="agent:q", depth=1, tools_list=["shell"])
        assert isinstance(cfg.kind, LoopKind) and cfg.kind.owner == "agent:q"
        assert cfg.kind.ports.owner == "agent:q" and not cfg.kind.ports.wakeable()
        assert cfg.kind.prompt_profile().answer_route == "result"


# ── PR 3 (v10.89.0): 결과·마감 하나 ─────────────────────────────────────────


class TestOneHarnessRecord:
    def test_main_resident_and_private_share_the_function(self):
        """하니스 통지의 레코드는 `wake.harness_record` 하나 — main 의 `build_reply_record`,
        private 의 `mail_record` 가 같은 사전을 돌려준다(상주의 `absorb_pending` 도 같은 함수)."""
        from agent_cli.subagent.agent_mail import build_reply_record
        from agent_cli.wake import harness_record, mail_record

        mail = {"kind": "monitor", "success": True, "output": "👁 monitor m-1 fired"}
        rec = harness_record(mail)
        assert rec == {
            "role": "user",
            "tool": "monitor",
            "success": True,
            "content": "👁 monitor m-1 fired",
            "source": "harness_mail",
        }
        assert build_reply_record(dict(mail, item_id="n-3")) == rec
        assert mail_record(dict(mail))["record"] == rec
        assert harness_record({"kind": "reply", "output": "x"}) is None  # 봉투 몫


class TestReleaseOwnerIsOneFunction:
    def test_private_and_resident_release_the_same_resources(self, monkeypatch):
        """잡·모니터·메일함(체크인) — 한 함수가 거둔다. 상주의 `_drop_monitors` 는
        같은 함수의 자원 몫(메일함은 죽음의 정본 자리인 워커 finally 가 레지스트리를 넘긴다)."""
        from agent_cli.subagent.agents_live import AgentRegistry
        from agent_cli.wake import release_owner

        dropped: list[tuple[str, str]] = []

        class _Reg:
            def __init__(self, name):
                self.name = name

            def running(self, owner):
                return []

            def drop_owner(self, owner):
                dropped.append((self.name, owner))
                return 1

        out = release_owner("run:q", jobs=_Reg("jobs"), monitors=_Reg("mon"))
        assert out.count == 2 and "monitor" in out.note and "job" not in out.note
        assert sorted(dropped) == [("jobs", "run:q"), ("mon", "run:q")]
        dropped.clear()
        registry = AgentRegistry.__new__(AgentRegistry)
        registry.jobs, registry.monitors = _Reg("jobs"), _Reg("mon")
        assert registry._drop_monitors("k") == 2
        assert {o for _, o in dropped} == {"agent:k"}


class TestResidentFinishIsOnePath:
    def test_crash_still_goes_through_the_post_processing(self, tmp_path):
        """엔진이 죽어도 회신 계약은 돈다 — 단건·묶음·크래시가 `ResidentLoop.finish` 한 벌:
        요청자(main)는 라벨 붙은 런 요약을 받고, 에이전트는 idle 로 돌아온다."""
        from tests.test_agents_live import make_registry, make_runner, wait_until

        reg = make_registry(tmp_path, runner=make_runner(exc=RuntimeError("boom")))
        key, _ = reg.spawn()
        wait_until(lambda: reg.get(key).state == "idle")
        assert reg.request(key, "do it", author="main") == ""
        assert wait_until(
            lambda: reg.arrived_for("main", waking_only=False, words=False)
        )
        (reply,) = absorbed_mail(reg)
        # 원인은 회신 머리 한 줄로(`run_error_line`, 보내는 쪽이 단다 — v10.177.21) — 런의 결과는 요청자에게 가지 않는다
        assert reply["output"].splitlines()[0] == (
            "(the run ended with an error: agent internal error: RuntimeError: boom)"
        )
        assert reply["success"] is False
        assert wait_until(lambda: reg.get(key).state == "idle")
        assert reg.get(key).handled == 1
        reg.shutdown_all()

    def test_human_batch_and_single_end_the_same_way(self, tmp_path):
        """사람 묶음(전부 user:*)과 단건이 같은 `finish` — out 줄 하나, `handled` 는 항목 수."""
        from tests.test_agents_live import make_registry, wait_until

        reg = make_registry(tmp_path)
        key, _ = reg.spawn()
        wait_until(lambda: reg.get(key).state == "idle")
        assert reg.request(key, "one", author="user:dj") == ""
        assert wait_until(lambda: reg.get(key).handled == 1)
        reg.shutdown_all()
