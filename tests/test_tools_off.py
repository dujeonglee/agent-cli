"""노브 `tools_off` (v10.197.0) — 꺼진 도구 목록 하나를 main·상주·일회용 에이전트·스킬이 함께 따른다.

꺼지면 (1) 도구 목록에서 빠지고, (2) 이 루프에서 실제로 뺀 것이 있으면 시스템 프롬프트의 절이 알리고, (3) 그래도 부르면
까닭과 함께 거절한다. 질문·메일함 포트는 도구와 상관없이 언제나 있다."""

from __future__ import annotations

import io
import json
import re

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

import agent_cli.render as render_mod
from agent_cli import main as main_mod
from agent_cli.context.manager import ContextManager
from agent_cli.dialects import get as get_dialect
from agent_cli.instance_file import read_status_file
from agent_cli.knobs import KNOB_BY_NAME, KnobSession, apply_all, knob_options
from agent_cli.loop.core import AgentLoop
from agent_cli.loop.dispatch import NO_PROGRESS_LIMIT
from agent_cli.loop.kind import Caller, Start
from agent_cli.loop.ledger import Ledger
from agent_cli.prompts.system_prompt import function_schemas_for
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.render.minimal import MinimalRenderer
from agent_cli.runtime import MainLoop
from agent_cli.skills.executor import SkillLoop
from agent_cli.skills.models import Skill
from agent_cli.subagent.agents_live import AgentInstance, AgentRegistry
from agent_cli.subagent.resident_loop import ResidentLoop
from agent_cli.tools import TOOLS
from tests.binding_support import make_binding
from tests.loop_kinds import make_caller
from tests.loopkit import make_loop
from tests.test_agent_questions import _run_scripted, spawn_idle
from tests.test_agents_live import make_registry
from tests.test_answer_paths import _observations
from tests.test_knobs_web import _full, _post

KNOB = KNOB_BY_NAME["tools_off"]
KINDS = ("main", "resident", "run", "skill")
SENTENCE = "To ask the person, use `ask`."
SWITCHABLE = [n for n, t in TOOLS.items() if t.can_switch_off]
#: 부모가 있는 루프면 언제나 붙는 회신 도구 등 — 끌 수 없는 다섯
ALWAYS_ON = {"complete", "reply", "message", "wait", "tool_help"}
#: 모델이 읽는 글자 그대로
HEAD = (
    "## Tools switched off\n"
    "These tools are switched off for this session. Text here may still tell you to "
    "use them."
)
GO_ON = "Go on without it and say in your result what you could not do."
DEFAULT = (
    "Choose a reasonable default, do the work, and say what you assumed in your result."
)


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


def _ops(*ops: dict) -> str:
    return "t\n\n" + json.dumps(list(ops))


def _ask(text: str = "which name?") -> str:
    return _ops({"action": "ask", "question": text})


def _tool_obs(ctx) -> list[tuple[str, bool, str]]:
    return [
        (m["tool"], m["success"], m["content"])
        for m in ctx.get_raw_messages()
        if m.get("tool")
    ]


def _refused(name: str) -> tuple[str, bool, str]:
    text = f"`{name}` refused — it is switched off for this session. "
    return (name, False, f"Observation: {text}{TOOLS[name].when_off}")


# ── 도구 목록 ────────────────────────────────────────────────


def test_exactly_five_tools_cannot_be_switched_off():
    assert {n for n, t in TOOLS.items() if not t.can_switch_off} == ALWAYS_ON


def test_every_switchable_tool_has_a_heading():
    """새 도구는 화면의 묶음을 스스로 적는다 — 기본값은 MCP 도 내장도 아닌 이름이다."""
    assert not [n for n in SWITCHABLE if TOOLS[n].group == "Other"]


@pytest.mark.parametrize("kind", KINDS)
def test_every_loop_that_talks_to_the_person_offers_ask(kind, reg, tmp_path):
    loop = _loop(kind, reg, tmp_path)
    assert "ask" in loop._config.tools_list
    assert "- ask: Ask the person one question" in _prompt(loop)


@pytest.mark.parametrize("kind", KINDS)
def test_off_the_tools_leave_the_loop_and_a_section_says_so(kind, reg, tmp_path):
    """목록·설명·함수 스키마에서 빠지고, 절이 `Environment` 바로 앞에 선다 — 이름은 등록 순서, 같은 문장은 한 줄."""
    reg.tools_off = ("ask", "agent", "schedule")
    loop = _loop(kind, reg, tmp_path)
    tools = loop._config.tools_list
    assert not {"ask", "agent", "schedule"} & set(tools)
    prompt = _prompt(loop)
    assert not re.search(r"^- (ask|agent|schedule):", prompt, re.MULTILINE)
    # 상주·일회용 에이전트와 스킬이 원래 갖지 않은 것은 절에도 없다
    gone = [n for n in ("schedule", "agent") if n in loop._config.tools_off]
    lines = [
        *([f"- {', '.join(f'`{n}`' for n in gone)} — {GO_ON}"] if gone else []),
        f"- `ask` — {DEFAULT}",
    ]
    section = "\n".join([HEAD, *lines])
    assert f"\n\n{section}\n\n## Environment\n" in prompt
    schemas = function_schemas_for(
        tools, get_dialect("native_fc"), ask_guide=loop._config.kind.ports.ask_guide()
    )
    assert not {"ask", "agent", "schedule"} & {f["function"]["name"] for f in schemas}


@pytest.mark.parametrize("kind", KINDS)
def test_on_again_is_what_it_was(kind, reg, tmp_path):
    before = _loop(kind, reg, tmp_path)
    prompt = _prompt(before)
    assert "switched off" not in prompt
    KNOB.set(KnobSession(registry=reg), "ask,shell")
    assert _prompt(_loop(kind, reg, tmp_path)) != prompt
    KNOB.set(KnobSession(registry=reg), "")
    after = _loop(kind, reg, tmp_path)
    assert after._config.tools_list == before._config.tools_list
    assert _prompt(after) == prompt


@pytest.mark.parametrize("kind", KINDS)
def test_a_tool_the_loop_never_had_is_not_in_the_section(kind, reg, tmp_path):
    """프로파일이 뺀 도구는 이 세션에서 꺼졌어도 말하지 않는다 — 프롬프트가 끄기 전과 같다."""
    narrow = ["read_file", "message"]
    before = _prompt(_loop(kind, reg, tmp_path, tools=narrow))
    reg.tools_off = ("shell", "ask")
    assert _prompt(_loop(kind, reg, tmp_path, tools=narrow)) == before


@pytest.mark.parametrize("kind", KINDS)
def test_everything_off_leaves_what_cannot_be_switched_off(kind, reg, tmp_path):
    """빈 목록이 "전부" 로 읽히지 않는다."""
    reg.tools_off = tuple(SWITCHABLE)
    assert set(_loop(kind, reg, tmp_path)._config.tools_list) <= ALWAYS_ON
    narrow = _loop(kind, reg, tmp_path, tools=["shell"])
    assert narrow._config.tools_off == ["shell"]
    assert set(narrow._config.tools_list) <= ALWAYS_ON


@pytest.mark.parametrize("door", ["command", "run_skill"])
@pytest.mark.parametrize("declared", [[], ["shell", "read_file"], ["shell"]])
def test_a_skill_follows_the_same_list(door, declared, reg, tmp_path):
    """`/skill`(호출자의 목록 없음)과 `run_skill`(부르는 루프의 목록) — 어느 문으로 열어도 스킬이 꺼진 것을 스스로 빼고
    자기 프롬프트에 적는다. 꺼진 도구만 선언한 스킬도 열린다."""
    reg.tools_off = ("shell",)
    parent = _loop("main", reg, tmp_path)
    caller = (
        make_caller(
            agent_registry=reg, binding=_binding(), ctx=ContextManager(tmp_path / "p")
        )
        if door == "command"
        else Caller.from_loop(parent._config, parent._state, parent.ctx)
    )
    skill = Skill(
        name="s", description="d", prompt_template="do it", allowed_tools=declared
    )
    kind = SkillLoop(skill, "", caller)
    start = Start(query="do it")
    loop = AgentLoop(kind, start, kind.make_ctx(start))
    assert "shell" not in loop._config.tools_list
    assert "read_file" in loop._config.tools_list or declared == ["shell"]
    assert "- `shell` — Go on without it" in _prompt(loop)


def test_off_the_reply_and_the_open_items_still_work(reg):
    """질문 포트는 그대로다 — 갚을 회신·기다리는 회신이 보이고 `reply` 가 배달된다."""
    reg.tools_off = ("ask",)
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
    KNOB.set(KnobSession(registry=reg), "ask")
    assert [q.id for q in reg.open_human_questions()] == [qid]
    assert reg.answer_question(qid, "alpha", by="user:dj") == ""
    assert reg.open_human_questions() == []


# ── 노브 ─────────────────────────────────────────────────────


def test_nothing_is_off_unless_told_otherwise(monkeypatch):
    monkeypatch.delenv("AGENT_CLI_TOOLS_OFF", raising=False)
    assert AgentRegistry(None).tools_off == () and KNOB.resolve() == ""
    monkeypatch.setenv("AGENT_CLI_TOOLS_OFF", "ask")
    assert KNOB.resolve() == "ask"
    assert KNOB.resolve("agent") == "agent"  # 플래그가 앞선다
    assert KNOB.resolve("") == ""  # 빈 글도 값이다 — 꺼진 것 없음


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("", ""),
        (" , ", ""),
        ("ask, agent ,ask", "ask,agent"),
        # 이 컴퓨터·모델에 지금 없을 수 있는 도구와 붙지 못한 MCP 도구
        ("browser,view_video", "browser,view_video"),
        ("mcp__gh__search", "mcp__gh__search"),
    ],
)
def test_values_it_takes(text, value):
    assert KNOB.kind.parse(text) == value


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("ask,shel", "unknown tool `shel`."),
        *[(n, f"`{n}` cannot be switched off.") for n in sorted(ALWAYS_ON)],
    ],
)
def test_values_it_refuses(text, why):
    with pytest.raises(ValueError) as e:
        KNOB.kind.parse(text)
    assert str(e.value) == why


def test_the_flag_reaches_the_registry_at_boot(reg):
    seen: dict = {}
    app = typer.Typer()

    @app.command()
    @knob_options
    def go(knob_args=None):
        seen.update(knob_args)

    assert CliRunner().invoke(app, ["--tools-off", "shel"]).exit_code == 2
    assert CliRunner().invoke(app, ["--tools-off", "ask, agent"]).exit_code == 0
    assert seen == {"tools_off": "ask,agent"}
    apply_all(KnobSession(registry=reg), seen)
    assert reg.tools_off == ("ask", "agent")


def test_the_table_lists_what_can_be_switched_off_and_its_headings():
    """보드가 읽는 두 칸 — `choices` 는 끌 수 있는 도구, `choice_groups` 는 묶음 제목. 끌 수 없는 것은 마지막 묶음에만."""
    assert list(KNOB.kind.choices()) == SWITCHABLE
    groups = KNOB.kind.choice_groups()
    assert set(groups.pop("Always on")) == ALWAYS_ON
    assert sorted(n for names in groups.values() for n in names) == sorted(SWITCHABLE)


def test_the_web_chip_and_the_status_file_carry_it(tmp_path):
    server, _renderer, client = _full(tmp_path)
    server.broadcast_knobs()
    assert read_status_file(tmp_path)["knobs"]["tools_off"] == ""
    state = _post(client, "tools_off", "ask,agent")
    assert state["ok"] is True and state["value"] == "ask,agent"
    assert (state["badge"], state["on"]) == ("2 off", True)
    assert server.agent_registry.tools_off == ("ask", "agent")
    assert read_status_file(tmp_path)["knobs"]["tools_off"] == "ask,agent"
    refused = _post(client, "tools_off", "complete")
    assert refused["ok"] is False
    assert refused["error"] == "tools_off: `complete` cannot be switched off."
    assert server.agent_registry.tools_off == ("ask", "agent")
    state = _post(client, "tools_off", "")
    assert (state["value"], state["badge"], state["on"]) == ("", "all on", False)


def test_a_missing_mcp_tool_is_a_note_not_a_refusal(monkeypatch, capsys):
    monkeypatch.delenv("AGENT_CLI_TOOLS_OFF", raising=False)
    main_mod._note_missing_mcp_tools({"tools_off": "ask,mcp__gh__serch"})
    out = capsys.readouterr()
    assert (out.out + out.err).strip() == (
        "`mcp__gh__serch` is in --tools-off, but no connected MCP server has it."
    )
    main_mod._note_missing_mcp_tools({})
    out = capsys.readouterr()
    assert out.out + out.err == ""


# ── 꺼졌는데 부른다 ──────────────────────────────────────────


@pytest.mark.parametrize("batch", [False, True], ids=["alone", "batch"])
@pytest.mark.parametrize("name", SWITCHABLE)
def test_a_call_is_refused_before_anything_else(name, batch, reg, tmp_path):
    """이름으로 가로채는 도구(`ask`·`say`·`run_skill`·`agent`)도, 빈 인자도 — 거절이 먼저다. 묶음의 다음 호출은 실행된다."""
    reg.tools_off = (name,)
    f = tmp_path / "a.txt"
    f.write_text("hello\n", encoding="utf-8")
    other = "shell" if name == "read_file" else "read_file"
    after = {"action": other, "path": str(f), "command": f"cat {f}"}
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(
        ctx,
        [_ops({"action": name}, after) if batch else _ops({"action": name})],
        questions=reg.question_port(None),
        agent_registry=reg,
    )
    (obs,) = _tool_obs(ctx)
    if not batch:
        assert obs == _refused(name)
        return
    refused = _refused(name)[2].removeprefix("Observation: ")
    head = f"Observation: [1/2] {name} — FAILED\n{refused}\n\n[2/2] {other} — "
    assert obs[2].startswith(head) and "FAILED" not in obs[2][len(head) :]
    assert "hello" in obs[2]


def test_the_two_refusals_letter_by_letter():
    said = "Observation: `{}` refused — it is switched off for this session. {}"
    assert _refused("agent")[2] == said.format("agent", GO_ON)
    assert _refused("ask")[2] == said.format("ask", DEFAULT)


def test_a_batch_of_edits_is_refused_and_the_file_stays(reg, tmp_path):
    """같은 파일의 `edit_file` 여럿은 한 번에 적용하는 길로 간다 — 그 길도 꺼짐을 지난다."""
    f = tmp_path / "a.txt"
    f.write_text("one\ntwo\n", encoding="utf-8")
    seen = TOOLS["read_file"].run({"path": str(f)}).output
    refs = re.findall(r"^(\d+#[A-Z]{2}):[a-z]", seen, re.MULTILINE)
    edits = [
        {"action": "edit_file", "path": str(f), "op": "replace", "pos": r, "lines": [x]}
        for r, x in zip(refs, ("ONE", "TWO"), strict=True)
    ]
    reg.tools_off = ("edit_file",)
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(ctx, [_ops(*edits)], agent_registry=reg)
    (obs,) = _tool_obs(ctx)
    refused = _refused("edit_file")[2].removeprefix("Observation: ")
    assert obs[1] is False and obs[2].count(refused) == 2
    assert f.read_text(encoding="utf-8") == "one\ntwo\n"
    reg.tools_off = ()
    ctx = ContextManager(tmp_path / "s2")
    _run_scripted(ctx, [_ops(*edits)], agent_registry=reg)
    assert f.read_text(encoding="utf-8") == "ONE\nTWO\n"


def test_switching_off_reaches_the_run_in_progress(
    reg, tmp_path, can_answer, monkeypatch
):
    """런 도중에 끄면 그 런의 다음 `ask` 부터 거절한다 — 도구 목록은 그 런이 끝날 때까지 그대로다."""
    register = reg.register_question

    def register_then_off(*a, **kw):
        out = register(*a, **kw)
        reg.tools_off = ("ask",)
        return out

    monkeypatch.setattr(reg, "register_question", register_then_off)
    ctx = ContextManager(tmp_path / "s")
    port = reg.question_port(None)
    asks = [_ask("first?"), _ask("second?")]
    _run_scripted(ctx, asks, questions=port, agent_registry=reg)
    first, second = _observations(ctx)
    assert first["success"] is True and "sent" in first["content"]
    assert second["content"] == _refused("ask")[2] and second["success"] is False
    assert [q.text for q in reg.open_human_questions()] == ["first?"]


def test_a_run_that_only_calls_switched_off_tools_ends(reg, tmp_path):
    """거절은 진전이 아니다 — 같은 상한이 런을 끝낸다."""
    reg.tools_off = ("shell",)
    ctx = ContextManager(tmp_path / "s")
    calls = [_ops({"action": "shell", "command": f"echo {i}"}) for i in range(30)]
    result, provider = _run_scripted(ctx, calls, agent_registry=reg)
    assert result.success is False
    assert provider.call.call_count == NO_PROGRESS_LIMIT


def test_an_ask_outside_the_tool_list_still_opens_a_question(reg, tmp_path, can_answer):
    """켜진 `ask` 의 가로채기는 도구 목록을 보지 않는다 — `ask` 가 없는 프로파일의 `ask` 도 질문을 올린다."""
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(
        ctx, [_ask()], questions=reg.question_port(None), active_tools=["shell"]
    )
    (obs,) = _observations(ctx)
    assert obs["success"] is True and "sent" in obs["content"]
    assert len(reg.open_human_questions()) == 1


@pytest.mark.parametrize("kind", ["resident", "run"])
def test_the_reply_discipline_names_ask_only_with_the_tool(kind, reg, tmp_path):
    """없는 도구를 쓰라고 하지 않는다 — 껐을 때도, 프로파일의 도구 목록에 `ask` 가 없을 때도."""
    line = "   becomes a request they owe you a `reply` for."
    assert f"{line} {SENTENCE}\n4. If" in _prompt(_loop(kind, reg, tmp_path))
    narrow = _loop(kind, reg, tmp_path, tools=["read_file", "message"])
    assert f"{line}\n4. If" in _prompt(narrow)
    reg.tools_off = ("ask",)
    assert f"{line}\n4. If" in _prompt(_loop(kind, reg, tmp_path))
