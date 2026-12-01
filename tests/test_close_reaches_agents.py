"""세션 종료(main 상자의 닫힘)와 일하던 에이전트의 정지 — 실제 조립(오라클 `Session`, web), 모델 없이.

main 상자를 닫는 것(`stop_pump` — `WebServer.shutdown`·`run` 의 SIGTERM 처리기와 같은 `MainInput.close`)과 정리
(`teardown_session` — 레지스트리의 `shutdown_all`)를 떼어 본다. 상주 aa 는 전경 `shell` 을 돌리고 있다. 동기 지점은
제품이 판정에 쓰는 값이다(명령이 만든 표지 파일, 에이전트 런의 정지 `run_stop`, aa 의 history).
"""

from __future__ import annotations

import json

import pytest

from agent_cli.render import get_renderer, set_renderer
from tests.oracle.driver import Provider, Session, call, complete_all, until


@pytest.fixture(autouse=True)
def _keep_renderer():
    """오라클 `Session` 은 세션의 렌더러를 전역에 건다 — 테스트 뒤 되돌린다."""
    before = get_renderer()
    yield
    set_renderer(before)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGENT_CLI_SNAPSHOT", "0")
    return tmp_path


STOPPED_RESULT = "Observation: This run was stopped, so the command was ended after"


def _agent_in_a_shell(home, mode: str, *, queued: bool = False):
    """main 이 에이전트에게 회신을 기다리는 일을 맡기고 제자리 대기, 그 에이전트는 전경 `shell` "sleep 30" 도중.
    ``mode`` "spawn" 은 상주 aa(`message` 로 맡김), "run" 은 일회용(`agent` `mode` "run"). ``queued`` 면 명령이 도는
    동안 aa 에게 둘째 요청(main 이 보낸 것 — 회신을 기다린다)을 더 넣는다 — 받은편지함에 줄 선다. 돌려주는 것:
    ``(세션, 펌프 스레드, 에이전트 키)``."""
    flag = home / "agent-shell.flag"
    hand_over = (
        [
            call("agent", mode="spawn", name="aa"),
            call("message", to="aa", text="TASK-S run the slow command"),
        ]
        if mode == "spawn"
        else [call("agent", mode="run", task="TASK-S run the slow command")]
    )
    p = Provider(
        {
            "MAIN": hand_over + [call("wait")] + [complete_all("main after")] * 6,
            "TASK-S": [call("shell", command=f"touch {flag}; sleep 30")]
            + [complete_all("agent after")] * 4,
        }
    )
    s = Session(home, p, path="web")
    s.say("MAIN go", nickname="dj")
    pump = s.pump_in_thread()
    until(flag.exists, "the agent's foreground shell running")
    (key,) = s.agent_keys()
    if queued:
        s.reg.request(key, "TASK-Q2 the next one")
        assert s.reg.queued_for(f"agent:{key}")
    return s, pump, key


def _roster_file(s) -> list[dict]:
    """저장된 명단(`agents.json`)의 에이전트 칸 — 시각·키처럼 판마다 다른 값은 뺀다."""
    doc = json.loads((s.sdir / "agents.json").read_text(encoding="utf-8"))
    drop = {"key", "created_at", "home", "updated_at"}
    return [{k: v for k, v in a.items() if k not in drop} for a in doc["agents"]]


def _agent_records(s, key: str) -> list[dict]:
    path = s.sdir / "agents" / key / "history.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def _turn_is_recorded(s, key: str) -> bool:
    return any(
        r.get("tool") == "shell" and str(r.get("content")).startswith(STOPPED_RESULT)
        for r in _agent_records(s, key)
    )


@pytest.mark.parametrize("mode", ["spawn", "run"])
def test_closing_the_main_box_stops_a_working_agent_and_records_its_turn(home, mode):
    """main 상자가 닫히면(정리 전) 일하던 에이전트의 런 정지가 곧 선다 — 전경 `shell` 이 그 정지를 보고 자기 그룹을
    끝내고, 그 턴이 호출 + 정지 결과로 history 에 남는다."""
    s, pump, key = _agent_in_a_shell(home, mode)
    s.stop_pump()
    tm = s.reg.get(key)
    assert tm.run_stop.is_set()  # 정리(`teardown`) 전 — 상자의 닫힘만으로
    until(lambda: _turn_is_recorded(s, key), "the stopped shell recorded")
    records = _agent_records(s, key)
    call_at = next(
        i
        for i, r in enumerate(records)
        if r.get("role") == "assistant"
        and any(op.get("action") == "shell" for op in r.get("ops") or [])
    )
    assert records[call_at + 1]["tool"] == "shell"
    s.teardown()
    until(lambda: not pump.is_alive(), "closed")


def test_an_agent_stopped_by_the_session_end_sends_nothing(home):
    """세션 종료로 끝난 에이전트 런은 회신도 "답하지 않았다" 회신도 보내지 않는다(5e1 — 빚은 세션과 함께 사라진다)."""
    s, pump, aa = _agent_in_a_shell(home, "spawn")
    s.stop_pump()
    until(lambda: _turn_is_recorded(s, aa), "the stopped shell recorded")
    until(lambda: s.agent_state(aa) != "busy", "aa's run ended")
    assert s.reg.pending_mail() == []
    s.teardown()
    until(lambda: not pump.is_alive(), "closed")
    assert not any("no reply" in str(r.get("content")) for r in _agent_records(s, aa))


def test_stopping_only_main_does_not_stop_a_working_agent(home):
    """사람의 ■ 는 main 만 멈춘다(상자는 열린 채) — 일하던 에이전트의 런 정지는 서지 않는다(v10.142.0 그대로)."""
    s, pump, aa = _agent_in_a_shell(home, "spawn")
    until(lambda: s.surface.stop is not None, "main's run is bound")
    s.surface.stop.set()
    assert not s.main_input.closed()
    assert not s.reg.get(aa).run_stop.is_set()
    s.close()
    until(lambda: not pump.is_alive(), "closed")


def test_an_agent_that_comes_down_before_the_teardown_answers_nothing_and_saves_as_before(
    home,
):
    """세션 종료로 정리보다 먼저 내려온 워커(`AgentActor.ended` 가 그 자리에서 평생 정지를 세운다) — 줄 선 요청에 "끝내고
    사라졌다"·"답하지 않았다" 회신이 가지 않는다. 뒤에 온 정리(`shutdown_all`)는 같은 일을 다시 하지 않는다. 저장된 명단은
    정리만으로 닫은 세션(종전의 세션 종료 — 정리가 평생 정지를 세운다)과 같고, 다시 열면 같은 에이전트가 되살아난다."""
    early_home, late_home = home / "early", home / "late"
    early_home.mkdir()
    late_home.mkdir()

    s, pump, aa = _agent_in_a_shell(early_home, "spawn", queued=True)
    s.stop_pump()
    until(lambda: s.agent_state(aa) == "dead", "aa came down before the teardown")
    assert s.reg.pending_mail() == []
    s.teardown()
    until(lambda: not pump.is_alive(), "closed")
    assert s.reg.pending_mail() == []
    early = _roster_file(s)

    t, t_pump, _ = _agent_in_a_shell(late_home, "spawn", queued=True)
    t.teardown()  # 정리만 — 평생 정지가 정리에서 선다(종전의 세션 종료와 같은 순서)
    late = _roster_file(t)
    t.stop_pump()  # 제자리에서 기다리던 main 을 내보낸다 — 명단은 이미 떴다
    until(lambda: not t_pump.is_alive(), "closed")

    assert early == late
    revived = []
    for root in (early_home, late_home):
        r = Session(root, Provider({}), path="web", resume=True)
        revived.append(r.wired.revived)
        r.teardown()
    assert revived[0] == revived[1] == 1
