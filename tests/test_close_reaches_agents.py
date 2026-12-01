"""세션 종료(main 상자의 닫힘)와 일하던 에이전트의 정지 — 실제 조립(오라클 `Session`, web), 모델 없이.

main 상자를 닫는 것(`stop_pump` — `WebServer.shutdown`·`run` 의 SIGTERM 처리기와 같은 `MainInput.close`)과 정리
(`teardown_session` — 레지스트리의 `shutdown_all`)를 떼어 본다. 상주 aa 는 전경 `shell` 을 돌리고 있다. 동기 지점은
제품이 판정에 쓰는 값이다(명령이 만든 표지 파일, 에이전트 런의 정지 `run_stop`, aa 의 history).
"""

from __future__ import annotations

import pytest

from agent_cli.render import get_renderer, set_renderer
from tests.oracle.driver import Provider, Session, _agent_key, call, complete_all, until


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


def _resident_in_a_shell(home):
    """main 이 상주 aa 에게 일을 맡기고(회신을 기다리는 요청) 제자리 대기, aa 는 전경 `shell` "sleep 30" 도중.
    돌려주는 것: ``(세션, 펌프 스레드, aa 키)``."""
    flag = home / "aa-shell.flag"
    p = Provider(
        {
            "MAIN": [
                call("agent", mode="spawn", name="aa"),
                call("message", to="aa", text="TASK-S run the slow command"),
                call("wait"),
            ]
            + [complete_all("main after")] * 6,
            "TASK-S": [call("shell", command=f"touch {flag}; sleep 30")]
            + [complete_all("aa after")] * 4,
        }
    )
    s = Session(home, p, path="web")
    s.say("MAIN go", nickname="dj")
    pump = s.pump_in_thread()
    until(flag.exists, "aa's foreground shell running")
    return s, pump, _agent_key(s, "aa")


def test_closing_the_main_box_does_not_stop_a_working_agent(home):
    """지금: main 상자가 닫혀도 에이전트 런의 정지는 서지 않는다 — 정리(`shutdown_all`)가 평생 정지를 세울 때까지."""
    s, pump, aa = _resident_in_a_shell(home)
    s.stop_pump()
    assert not s.reg.get(aa).run_stop.is_set()
    s.teardown()
    until(lambda: not pump.is_alive(), "closed")
