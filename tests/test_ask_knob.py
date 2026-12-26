"""노브 `ask` (v10.195.0) — 꺼지면 사람에게 묻는 도구를 어느 루프에도 붙이지 않고, 불러도 까닭과 함께 거절한다.

질문 포트는 언제나 있다: `reply`·갚을 회신·기다리는 회신도 그 포트로 읽는다. 빠지는 것은 도구가 보는 자원
(`LoopPorts.handler_resources`) 하나다."""

from __future__ import annotations

import io
import json

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

import agent_cli.render as render_mod
from agent_cli.context.manager import ContextManager
from agent_cli.dialects import get as get_dialect
from agent_cli.instance_file import read_status_file
from agent_cli.knobs import KNOB_BY_NAME, KnobSession, apply_all, knob_options
from agent_cli.loop.core import AgentLoop
from agent_cli.loop.kind import Start
from agent_cli.loop.ledger import Ledger
from agent_cli.prompts.system_prompt import function_schemas_for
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
from tests.test_knobs_web import _full, _post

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


# ── 켜짐(기본) ──────────────────────────────────────────────────


@pytest.mark.parametrize("kind", KINDS)
def test_every_loop_that_talks_to_the_person_offers_ask(kind, reg, tmp_path):
    loop = _loop(kind, reg, tmp_path)
    assert "ask" in loop._config.tools_list
    assert "- ask: Ask the person one question" in _prompt(loop)


# ── 꺼짐 ─────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", KINDS)
def test_off_no_loop_offers_ask(kind, reg, tmp_path):
    reg.may_ask = False
    loop = _loop(kind, reg, tmp_path)
    tools = loop._config.tools_list
    assert "ask" not in tools
    # 에이전트끼리의 `message`·`reply` 와 `wait` 는 그대로다(스킬 런은 원래 앞의 둘이 없다)
    assert "wait" in tools
    assert ("message" in tools and "reply" in tools) is (kind != "skill")
    # 안내(`_ASK_INLINE`)도 도구를 따라 빠진다 — 프롬프트에도, 서버가 파싱하는 방언의 함수 목록에도
    prompt = _prompt(loop)
    assert "- ask:" not in prompt and "`ask` does not block you" not in prompt
    schemas = function_schemas_for(
        tools, get_dialect("native_fc"), ask_guide=loop._config.kind.ports.ask_guide()
    )
    assert "ask" not in [f["function"]["name"] for f in schemas]


@pytest.mark.parametrize("kind", KINDS)
def test_on_is_what_it_was(kind, reg, tmp_path):
    """켜진 노브의 도구 목록과 프롬프트는 노브를 건드리지 않은 것과 같다 — 껐다 켜도."""
    knob = KNOB_BY_NAME["ask"]
    before = _loop(kind, reg, tmp_path)
    prompt = _prompt(before)
    knob.set(KnobSession(registry=reg), False)
    assert _prompt(_loop(kind, reg, tmp_path)) != prompt
    knob.set(KnobSession(registry=reg), True)
    after = _loop(kind, reg, tmp_path)
    assert after._config.tools_list == before._config.tools_list
    assert _prompt(after) == prompt


NO_QUESTIONS = (
    "## No questions to the person\n"
    "You cannot ask the person in this session. When something you need has not been "
    "decided, choose a reasonable default, do the work, and say what you assumed in "
    "your result."
)


@pytest.mark.parametrize("kind", KINDS)
def test_off_the_prompt_says_to_go_on_with_a_default(kind, reg, tmp_path):
    """끈 세션의 모든 루프 — `Environment` 바로 앞. 도구 목록에서 `ask` 를 뺀 프로파일도 같다(조건은 노브다)."""
    reg.may_ask = False
    for tools in (None, ["read_file", "message"]):
        loop = _loop(kind, reg, tmp_path, tools=tools)
        assert f"\n\n{NO_QUESTIONS}\n\n## Environment\n" in _prompt(loop)
        names = [name for name, _ in loop._prompt.sections]
        assert names[names.index("Environment") - 1] == "No Questions"


@pytest.mark.parametrize("kind", KINDS)
def test_on_the_prompt_does_not_say_so(kind, reg, tmp_path):
    """켜진 세션에는 없다 — `ask` 가 없는 프로파일의 루프에도."""
    for tools in (None, ["read_file", "message"]):
        prompt = _prompt(_loop(kind, reg, tmp_path, tools=tools))
        assert "No questions to the person" not in prompt


def test_off_the_reply_and_the_open_items_still_work(reg):
    """질문 포트는 그대로다 — 갚을 회신·기다리는 회신이 보이고 `reply` 가 배달된다."""
    reg.may_ask = False
    asker, worker = spawn_idle(reg), spawn_idle(reg)
    reg.note_owes(f"agent:{worker}", f"agent:{asker}", "count the files", id="r-900")
    ports = ResidentLoop(reg.get(worker), reg, disp="w").ports
    ledger = Ledger()
    ledger.bind_questions(ports.questions)
    assert [d["id"] for d in ledger.debts()] == ["r-900"]
    assert ports.questions.reply("12 files", id="r-900") == ""
    assert ledger.debts() == []


def test_off_an_open_question_can_still_be_answered(reg):
    """떠 있는 세션에서 꺼도 이미 열린 질문은 남고, 답하면 닫힌다."""
    qid, err = reg.question_port(spawn_idle(reg)).ask("which name?")
    assert not err
    KNOB_BY_NAME["ask"].set(KnobSession(registry=reg), False)
    assert [q.id for q in reg.open_human_questions()] == [qid]
    assert reg.answer_question(qid, "alpha", by="user:dj") == ""
    assert reg.open_human_questions() == []


# ── 노브 ─────────────────────────────────────────────────────


def test_the_knob_is_on_unless_told_otherwise(monkeypatch):
    knob = KNOB_BY_NAME["ask"]
    monkeypatch.delenv("AGENT_CLI_ASK", raising=False)
    assert AgentRegistry(None).may_ask is True and knob.resolve() is True
    monkeypatch.setenv("AGENT_CLI_ASK", "0")
    assert knob.resolve() is False
    assert knob.resolve(True) is True  # 플래그가 앞선다


def test_the_flag_reaches_the_registry_at_boot(reg, tmp_path):
    seen: dict = {}
    app = typer.Typer()

    @app.command()
    @knob_options
    def go(knob_args=None):
        seen.update(knob_args)

    assert CliRunner().invoke(app, ["--no-ask"]).exit_code == 0
    assert seen == {"ask": False}
    apply_all(KnobSession(registry=reg), seen)
    assert reg.may_ask is False


def test_the_web_chip_and_the_status_file_carry_it(tmp_path):
    server, _renderer, client = _full(tmp_path)
    server.broadcast_knobs()
    assert read_status_file(tmp_path)["knobs"]["ask"] is True
    state = _post(client, "ask", "off")
    assert state["ok"] is True and state["value"] is False and state["badge"] == "off"
    assert "No agent can ask you a question." in state["note"]
    assert server.agent_registry.may_ask is False
    assert read_status_file(tmp_path)["knobs"]["ask"] is False


# ── 꺼졌는데 부른다 ──────────────────────────────────────────

REFUSED = (
    "Observation: ask refused — questions are switched off for this session. Go on "
    "with what you have and say what you assumed in your result."
)


def test_off_a_call_is_refused_with_the_reason(reg, tmp_path, can_answer):
    """도구 목록에 없어도 부를 수 있다(지난 대화를 보고) — 질문을 올리지 않고 까닭을 말한다."""
    reg.may_ask = False
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(ctx, [_ask()], questions=reg.question_port(None), agent_registry=reg)
    (obs,) = _observations(ctx)
    assert obs["content"] == REFUSED and obs["success"] is False
    assert reg.open_human_questions() == []


def test_switching_off_reaches_the_run_in_progress(
    reg, tmp_path, can_answer, monkeypatch
):
    """런 도중에 끄면 그 런의 다음 `ask` 부터 거절한다 — 도구 목록은 그 런이 끝날 때까지 그대로다."""
    register = reg.register_question

    def register_then_off(*a, **kw):
        out = register(*a, **kw)
        reg.may_ask = False
        return out

    monkeypatch.setattr(reg, "register_question", register_then_off)
    ctx = ContextManager(tmp_path / "s")
    port = reg.question_port(None)
    asks = [_ask("first?"), _ask("second?")]
    _run_scripted(ctx, asks, questions=port, agent_registry=reg)
    first, second = _observations(ctx)
    assert first["success"] is True and "sent" in first["content"]
    assert second["content"] == REFUSED and second["success"] is False
    assert [q.text for q in reg.open_human_questions()] == ["first?"]


def test_an_ask_outside_the_tool_list_still_opens_a_question(reg, tmp_path, can_answer):
    """켜진 노브의 가로채기는 도구 목록을 보지 않는다 — `ask` 가 없는 프로파일의 `ask` 도 질문을 올린다."""
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(
        ctx, [_ask()], questions=reg.question_port(None), active_tools=["shell"]
    )
    (obs,) = _observations(ctx)
    assert obs["success"] is True and "sent" in obs["content"]
    assert len(reg.open_human_questions()) == 1


@pytest.mark.parametrize("kind", ["resident", "run"])
def test_the_reply_discipline_names_ask_only_with_the_tool(kind, reg, tmp_path):
    """없는 도구를 쓰라고 하지 않는다 — 노브를 껐을 때도, 프로파일의 도구 목록에 `ask` 가 없을 때도."""
    line = "   becomes a request they owe you a `reply` for."
    assert f"{line} {SENTENCE}\n4. If" in _prompt(_loop(kind, reg, tmp_path))
    narrow = _loop(kind, reg, tmp_path, tools=["read_file", "message"])
    assert f"{line}\n4. If" in _prompt(narrow)
    reg.may_ask = False
    assert f"{line}\n4. If" in _prompt(_loop(kind, reg, tmp_path))
