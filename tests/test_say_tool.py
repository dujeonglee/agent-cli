"""`say` 도구 — `complete` 와 같고 런이 끝나지 않는다 (BRIEF-6).

고정하는 계약:
- 사람이 있는 루프(main — 입력 큐 포트 ``enqueue_user_message``)에만 광고된다. 에이전트·스킬·하니스 작업에는 없다.
- 경우 다섯: ``answers`` 없음(글만) · 열린 ``u-``/``n-``(그 항목만 닫음, 예산 그대로) · ``r-``(거절, 글 없음) ·
  모르는 id(`complete` 처럼 말없이 지나감) · 모두 닫음(런은 이어짐).
- 닫는 길은 `complete` 와 같은 장부 함수 — `say` 뒤 `complete` 의 정산은 남은 것만 본다.
- 기록은 보통의 op + 관찰. 웹 재생이 라이브와 같은 카드를 그린다(받아들인 `say` 는 글 카드, 관찰 카드 없음).
- 터미널은 💬 Markdown 과 ``↳ answers`` 줄, 호출 줄·관찰 줄 없음.
"""

from __future__ import annotations

import json
from io import StringIO
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from agent_cli.dialects import get as get_dialect
from agent_cli.dialects.base import Op
from agent_cli.loop import dispatch as dispatch_mod
from agent_cli.loop.ledger import NAG_BUDGET
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.render.minimal import MinimalRenderer
from agent_cli.render.web import WebRenderer
from agent_cli.tools.registry import _BUILTIN_ORDER, TOOLS
from agent_cli.tools.virtual import SAY_SHOWN, SayTool, say_refusal
from tests.loop_ports import TEST_PORTS, make_ports, queue_inbox
from tests.loopkit import make_loop
from tests.test_format_nudge_record import _dispatcher

#: main 모양의 포트 — 사람의 말을 입력 큐에 넣는 포트(`enqueue_user_message`)와 main 상자가 있다.
MAIN = make_ports(
    inbox=queue_inbox(lambda: None), enqueue_user_message=lambda text, nick: None
)


def _provider(*replies: dict):
    p = MagicMock()
    p.call.side_effect = [LLMResponse(content=json.dumps(r)) for r in replies]
    return p


def _loop(ports=MAIN, provider=None):
    return make_loop(
        ports=ports,
        query="Q",
        query_request_id="u-1",
        provider=provider or MagicMock(),
        capabilities=ModelCapabilities(
            context_window=32768, max_output_tokens=4096, supports_thinking=False
        ),
        model="m",
        dialect=get_dialect("json_fc"),
    )


@pytest.fixture
def steps(monkeypatch):
    """디스패처가 그린 것 ``[(종류, 글, kwargs)]``."""
    seen: list = []
    monkeypatch.setattr(
        dispatch_mod,
        "render_step",
        lambda kind, content, turn, **kw: seen.append((kind, content, kw)),
    )
    return seen


def _say(tmp_path, action_input: dict, *, dialect="json_fc", requests=("u-1", "u-2")):
    """장부에 ``requests`` 를 연 디스패처에서 `say` 호출 하나를 디스패치한다 → ``(장부, 기록들, 결과)``."""
    d, ctx, st = _dispatcher(tmp_path, dialect)
    for rid in requests:
        st.ledger.add_request(rid, "Ann", f"ask {rid}")
    if dialect == "native_fc":
        out = d._handle_text_path(
            "", server_ops=[Op(action="say", action_input=action_input)]
        )
    else:
        out = d._handle_text_path(json.dumps({"action": "say", **action_input}))
    recs = [json.loads(ln) for ln in ctx.history_path.read_text().splitlines()]
    return st.ledger, recs, out


def _obs(recs) -> dict:
    return [r for r in recs if r.get("role") == "user" and r.get("tool") == "say"][-1]


# ── 붙는 곳 ──


class TestAdvertised:
    def test_registered_before_wait(self):
        assert isinstance(TOOLS["say"], SayTool) and not TOOLS["say"].terminal
        order = list(_BUILTIN_ORDER)
        assert order.index("say") == order.index("wait") - 1

    def test_only_the_loop_with_a_person(self):
        """main(입력 큐 포트가 있다)에만 — 포트가 없는 루프(에이전트·스킬·하니스 작업)엔 없다."""
        assert "say" in _loop()._config.tools_list
        assert "say" not in _loop(TEST_PORTS)._config.tools_list
        agent = make_ports(owner="agent:agt-1", inbox=queue_inbox(lambda: None))
        assert "say" not in _loop(agent)._config.tools_list

    def test_the_kinds_that_are_not_main_have_no_input_queue(self):
        """조건의 근거 — 입력 큐 포트는 main 종류만 단다(스킬·상주·private 은 None)."""
        import inspect

        from agent_cli.loop import kind
        from agent_cli.skills import executor
        from agent_cli.subagent import resident_loop

        for mod in (kind, executor, resident_loop):
            assert "enqueue_user_message=None" in inspect.getsource(mod)

    def test_description_is_the_drafted_sentence(self):
        d = TOOLS["say"].description
        assert d.startswith("Show `text` to the user now and keep working")
        assert "the final answer still goes through `complete`" in d
        assert "An agent's request is answered only with `reply`." in d
        assert TOOLS["say"].parameters["required"] == ["text"]


# ── 경우 다섯 ──


class TestCases:
    def test_without_answers_it_only_shows(self, tmp_path, steps):
        ledger, recs, out = _say(tmp_path, {"text": "7 of 12 fixed"})
        assert out is dispatch_mod._CONTINUE
        assert steps == [("say", "7 of 12 fixed", {"requests": [], "hidx": 0})]
        assert ledger.request_ids() == ["u-1", "u-2"]
        assert ledger.budget == NAG_BUDGET
        obs = _obs(recs)
        assert (obs["content"], obs["success"]) == (f"Observation: {SAY_SHOWN}", True)

    def test_an_open_item_closes_now_without_spending_the_budget(self, tmp_path, steps):
        ledger, recs, out = _say(tmp_path, {"text": "7 of 12", "answers": ["u-2"]})
        assert out is dispatch_mod._CONTINUE
        kind, text, kw = steps[0]
        assert (kind, text) == ("say", "7 of 12")
        assert kw["requests"] == [{"id": "u-2", "author": "Ann", "text": "ask u-2"}]
        assert ledger.request_ids() == ["u-1"]
        assert ledger.budget == NAG_BUDGET
        assert _obs(recs)["content"] == "Observation: Shown to the user. Closed: u-2."

    def test_mail_closes_too(self, tmp_path, steps):
        ledger, recs, _ = _say(
            tmp_path, {"text": "noted", "answers": ["n-5"]}, requests=("u-1", "n-5")
        )
        assert ledger.request_ids() == ["u-1"]
        assert _obs(recs)["content"].endswith("Closed: n-5.")

    def test_an_agents_request_is_refused_and_nothing_is_shown(self, tmp_path, steps):
        ledger, recs, out = _say(tmp_path, {"text": "done", "answers": ["u-2", "r-3"]})
        assert out is dispatch_mod._CONTINUE
        assert [s[0] for s in steps] != [] and "say" not in [s[0] for s in steps]
        assert steps[0][0] == "action" and steps[0][2]["tool_name"] == "say"
        assert ledger.request_ids() == [
            "u-1",
            "u-2",
        ]  # u-2 도 닫히지 않는다 — 호출 전체가 거절
        obs = _obs(recs)
        assert obs["success"] is False
        assert obs["content"] == (
            "Observation: say refused — r-3: an agent's request is answered only "
            "with `reply`. Nothing was shown."
        )

    def test_empty_text_is_refused(self, tmp_path, steps):
        ledger, recs, _ = _say(tmp_path, {"text": "  ", "answers": ["u-2"]})
        assert "say" not in [s[0] for s in steps]
        assert ledger.request_ids() == ["u-1", "u-2"]
        assert _obs(recs)["content"] == (
            "Observation: say refused — `text` is empty: write what the user should see."
        )

    def test_an_unknown_id_passes_silently_like_complete(self, tmp_path, steps):
        """`complete` 도 장부에 없는 id 는 닫지 않고 말하지 않는다 — `say` 도 같다."""
        ledger, recs, _ = _say(tmp_path, {"text": "hi", "answers": ["u-9"]})
        assert steps[0][2]["requests"] == []
        assert ledger.request_ids() == ["u-1", "u-2"]
        assert _obs(recs)["content"] == f"Observation: {SAY_SHOWN}"

    def test_closing_every_item_keeps_the_run(self):
        """`say` 로 다 닫아도 런은 이어진다 — 끝내는 것은 여전히 `complete`. 그 `complete` 는 되돌려지지 않는다."""
        p = _provider(
            {"action": "say", "text": "here it is", "answers": ["u-1"]},
            {"action": "complete", "result": "all done"},
        )
        loop = _loop(provider=p)
        res = loop.run()
        assert (res.success, res.output) == (True, "all done")
        assert p.call.call_count == 2  # 되돌림 없음 — 닫을 것이 남지 않았다

    def test_complete_after_say_settles_only_what_is_left(self, monkeypatch):
        p = _provider(
            {"action": "say", "text": "progress", "answers": ["u-1"]},
            {"action": "complete", "result": "final", "answers": ["u-1"]},
        )
        loop = _loop(provider=p)
        seen: list = []
        monkeypatch.setattr(
            dispatch_mod,
            "render_step",
            lambda kind, content, turn, **kw: seen.append((kind, kw.get("requests"))),
        )
        res = loop.run()
        assert res.output == "final"
        # say 가 u-1 을 닫았다 — complete 가 같은 id 를 적어도 정산할 것이 없다
        assert [k for k, _ in seen if k in ("say", "final")] == ["say", "final"]
        assert dict(seen)["final"] == []
        assert loop._state.ledger.request_ids() == []


# ── 방언 ──


@pytest.mark.parametrize("dialect", ["json_fc", "native_fc"])
def test_parsed_and_recorded_in_both_dialects(tmp_path, steps, dialect):
    ledger, recs, _ = _say(
        tmp_path, {"text": "status", "answers": ["u-2"]}, dialect=dialect
    )
    assistant = [r for r in recs if r.get("role") == "assistant"][-1]
    assert assistant["ops"] == [
        {"action": "say", "action_input": {"text": "status", "answers": ["u-2"]}}
    ]
    assert ledger.request_ids() == ["u-1"]
    assert _obs(recs)["tool"] == "say"


# ── 화면: 터미널 ──


def _minimal():
    buf = StringIO()
    return MinimalRenderer(Console(file=buf, width=100)), buf


class TestTerminal:
    def test_say_draws_the_text_and_what_it_answers(self):
        r, buf = _minimal()
        r.say(
            "**7** of 12 fixed",
            3,
            requests=[{"id": "u-2", "author": "Ann", "text": "progress?"}],
        )
        out = buf.getvalue()
        assert "💬 7 of 12 fixed" in out
        assert "↳ answers [u-2] (Ann) progress?" in out
        assert "⚡" not in out and "✅" not in out

    def test_final_keeps_its_shape(self):
        r, buf = _minimal()
        r.final("done", 3, requests=[{"id": "u-1", "author": "", "text": "do it"}])
        out = buf.getvalue()
        assert "✅ done" in out and "↳ answers [u-1] do it" in out


# ── 화면: 웹 (라이브와 재생이 같은 카드) ──


def _web():
    r = WebRenderer.__new__(WebRenderer)
    events: list = []
    r._pending_thoughts = {}
    r._emit = lambda name, payload, persistent=False: events.append((name, payload))
    return r, events


def _replayed(recs, requests=None) -> list:
    """기록을 재생하면 그려지는 카드 ``[(종류, …)]`` — 재생이 부르는 렌더러 메서드를 적는다."""
    r = WebRenderer.__new__(WebRenderer)
    r._replay_requests = dict(requests or {})
    cards: list = []
    r.note_record = lambda hidx: None
    r.thought = lambda *a, **k: None
    r.say = lambda text, turn=0, requests=None: cards.append(("say", text, requests))
    r.final = lambda text, turn=0, requests=None: cards.append(("final", text))
    r.action = lambda tool, tool_input, turn=0: cards.append(("action", tool))
    r.observation = lambda content, **k: cards.append(("observation", k["tool_name"]))
    for rec in recs:
        r._replay_record(rec)
    return cards


class TestWeb:
    def test_live_say_is_an_answer_card_keyed_say(self):
        r, events = _web()
        r.say(
            "7 of 12", 2, requests=[{"id": "u-2", "author": "Ann", "text": "progress?"}]
        )
        ((name, payload),) = events
        assert name == "assistant_turn" and payload["say"] == "7 of 12"
        assert "final" not in payload
        assert payload["requests"] == [
            {"id": "u-2", "author": "Ann", "text": "progress?"}
        ]

    def test_replay_draws_the_same_cards(self, tmp_path, steps):
        """기록(보통의 op + 관찰)을 재생하면 글 카드 하나 — 관찰 카드는 없다(라이브도 그리지 않는다)."""
        _ledger, recs, _ = _say(tmp_path, {"text": "7 of 12", "answers": ["u-2"]})
        req = {"id": "u-2", "author": "Ann", "text": "ask u-2"}
        assert _replayed(recs, {"u-2": req}) == [("say", "7 of 12", [req])]

    def test_replay_of_a_refused_say_is_an_ordinary_call(self, tmp_path, steps):
        _ledger, recs, _ = _say(tmp_path, {"text": "x", "answers": ["r-3"]})
        assert _replayed(recs) == [("action", "say"), ("observation", "say")]


def test_refusal_is_one_judgement():
    assert say_refusal({"text": "ok"}) is None
    assert say_refusal({"text": "ok", "answers": "u-1"}) is None
    assert say_refusal({"text": ""})
    assert say_refusal({"text": "ok", "answers": "r-1"})
