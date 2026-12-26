"""노브 `ask` (v10.195.0) — 꺼지면 사람에게 묻는 도구를 어느 루프에도 붙이지 않는다.

질문 포트는 언제나 있다: `reply`·갚을 회신·기다리는 회신도 그 포트로 읽는다. 빠지는 것은 도구가 보는 자원
(`LoopPorts.handler_resources`) 하나다."""

from __future__ import annotations

import io
import json

import pytest
from rich.console import Console

import agent_cli.render as render_mod
from agent_cli.context.manager import ContextManager
from agent_cli.knobs import KNOB_BY_NAME
from agent_cli.loop.core import AgentLoop
from agent_cli.loop.kind import Start
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.render.minimal import MinimalRenderer
from agent_cli.runtime import MainLoop
from agent_cli.skills.executor import SkillLoop
from agent_cli.subagent.agents_live import AgentInstance, AgentRegistry
from agent_cli.subagent.resident_loop import ResidentLoop
from tests.binding_support import make_binding
from tests.loopkit import make_loop
from tests.test_agent_questions import _run_scripted, spawn_idle
from tests.test_agents_live import make_registry
from tests.test_answer_paths import _observations

KINDS = ("main", "resident", "run", "skill")
SENTENCE = "To ask the person, use `ask`."


@pytest.fixture
def reg(tmp_path):
    r = make_registry(tmp_path)
    yield r
    r.shutdown_all()


@pytest.fixture
def can_answer(monkeypatch):
    """사람의 답이 올 수 있는 표면."""
    r = MinimalRenderer(Console(file=io.StringIO(), width=200))
    monkeypatch.setattr(type(r), "can_prompt", lambda self: True)
    monkeypatch.setattr(render_mod, "get_renderer", lambda: r)


def _binding():
    return make_binding(model="m", capabilities=ModelCapabilities(32768, 4096, False))


def _ports(kind: str, reg: AgentRegistry):
    if kind == "main":
        return MainLoop.make_ports(
            agent_registry=reg,
            mcp_manager=None,
            enqueue_user_message=lambda text, nickname: {},
            route_message=lambda t, i: False,
        )
    return SkillLoop.make_ports(agent_registry=reg, owner="main", address="skill:s-1")


def _agent_loop(reg, tmp_path, *, once: bool, tools=None) -> AgentLoop:
    """상주(spawn)·일회용(run) 에이전트의 루프 — 같은 종류(`ResidentLoop`), 다른 것은 ``ends_after_task``."""
    tm = AgentInstance(
        "agt-t",
        profile_name="",
        role_prompt="You help.",
        allowed_tools=tools,
        model="",
        hooks_config=None,
        context_mode="none",
        home_dir=tmp_path / "agents" / "agt-t",
        ends_after_task=once,
    )
    reg.runtime["binding"] = _binding()
    kind = ResidentLoop(tm, reg, disp="t")
    ctx = ContextManager(tmp_path / "agent-ctx")
    return AgentLoop(kind, Start(query="q"), ctx)


def _loop(kind: str, reg, tmp_path, tools=None) -> AgentLoop:
    """그 종류의 제품 포트로 세운 엔진 — 도구 목록은 엔진이 정한 것이다."""
    if kind in ("resident", "run"):
        return _agent_loop(reg, tmp_path, once=kind == "run", tools=tools)
    return make_loop(
        query="q",
        binding=_binding(),
        ports=_ports(kind, reg),
        ctx=ContextManager(tmp_path / "ctx"),
        active_tools=tools,
    )


def _prompt(loop: AgentLoop) -> str:
    loop._prompt.rebuild()
    return loop.system


def _ask(text: str = "which name?") -> str:
    return "t\n\n" + json.dumps([{"action": "ask", "question": text}])


# ── 지금 값 ──────────────────────────────────────────────────


@pytest.mark.parametrize("kind", KINDS)
def test_every_loop_that_talks_to_the_person_offers_ask(kind, reg, tmp_path):
    loop = _loop(kind, reg, tmp_path)
    assert "ask" in loop._config.tools_list
    assert "- ask: Ask the person one question" in _prompt(loop)


def test_there_is_no_ask_knob():
    assert "ask" not in KNOB_BY_NAME


def test_an_ask_outside_the_tool_list_still_opens_a_question(reg, tmp_path, can_answer):
    """도구 목록을 보기 전에 가로챈다 — 광고하지 않은 `ask` 도 질문을 올린다."""
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(
        ctx, [_ask()], questions=reg.question_port(None), active_tools=["shell"]
    )
    (obs,) = _observations(ctx)
    assert obs["success"] is True and "sent" in obs["content"]
    assert len(reg.open_human_questions()) == 1


def test_the_reply_discipline_names_ask_even_without_the_tool(reg, tmp_path):
    loop = _loop("resident", reg, tmp_path, tools=["read_file", "message"])
    assert "ask" not in loop._config.tools_list
    assert SENTENCE in _prompt(loop)


def test_an_idle_agent_can_open_a_question(reg):
    qid, err = reg.question_port(spawn_idle(reg)).ask("which name?")
    assert not err and [q.id for q in reg.open_human_questions()] == [qid]
