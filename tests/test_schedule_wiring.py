"""예약 배선 — 발화가 입력 큐로 들어가고, 켜진 예약이 프로세스를 살려 둔다
(docs/schedule/DESIGN.md §6.3). `run` 과 `web` 두 런타임 모두.
"""

from __future__ import annotations

import threading
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from agent_cli import runtime as R
from agent_cli.constants import schedule_addr
from agent_cli.main_input import MainInput
from agent_cli.runtime import build_session_stores
from agent_cli.schedule.registry import ScheduleRegistry
from tests.test_session_assembly import _patch_parts, _spec


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class _Hub:
    def has_live_connections(self):
        return False


class _Renderer:
    hub = _Hub()

    def worker_is_busy(self):
        return False


class _Server:
    def __init__(self):
        self.main_input = MainInput()


@pytest.fixture
def clock():
    return Clock(datetime(2026, 10, 5, 8, 59, 0))


@pytest.fixture
def reg(tmp_path, clock):
    r = ScheduleRegistry(tmp_path, clock=clock)
    yield r
    r.stop()


class TestRunPump:
    def _pump(self, q, reg, calls, waits):
        from tests.pump_support import make_pump, run_pump_in_thread

        return run_pump_in_thread(
            make_pump(
                main_input=q,
                run_main=lambda req: calls.append(req.query),
                schedules=reg,
                on_wait=lambda kind: waits.append(kind),
                poll_secs=0.02,
            )
        )

    def test_pump_ends_when_there_is_no_schedule(self, reg):
        q, calls, waits = MainInput(), [], []
        q.enqueue(None, "task")
        assert self._pump(q, reg, calls, waits).wait(2)
        assert calls == ["task"] and waits == []

    def test_pump_waits_on_an_enabled_schedule_and_runs_its_fire(self, reg, clock):
        """일회성 실행이 예약을 걸고 끝나 버리면 "매시간 확인하겠다" 는 약속이
        조용히 사라진다 — 끝나지 않고 기다리며, 발화는 다음 요청으로 돈다."""
        q, calls, waits = MainInput(), [], []
        reg.enqueue = lambda prompt, nickname, sid: q.enqueue(
            None, prompt, nickname=nickname, src=schedule_addr(sid)
        )
        s = reg.add("0 9 * * *", "hourly check")
        q.enqueue(None, "task")
        done = self._pump(q, reg, calls, waits)

        assert not done.wait(0.3), "켜진 예약이 있는데 펌프가 끝났다"
        assert calls == ["task"]
        assert waits == ["schedules"], "기다리기 시작할 때 한 번만 알린다"

        clock.now += timedelta(minutes=1)  # 09:00
        reg._rearm.set()
        for _ in range(100):
            if len(calls) == 2:
                break
            threading.Event().wait(0.02)
        assert calls == ["task", "hourly check"]

        reg.delete(s.id)
        assert done.wait(2), "예약이 없어졌는데 펌프가 끝나지 않는다"

    def test_disabled_schedule_does_not_hold_the_pump(self, reg):
        q, calls, waits = MainInput(), [], []
        s = reg.add("0 9 * * *", "x")
        reg.set_enabled(s.id, False)
        q.enqueue(None, "task")
        assert self._pump(q, reg, calls, waits).wait(2)


class TestWebIdlePredicate:
    def test_enabled_schedule_keeps_the_instance_up(self, reg):
        """예약이 있으면 뷰어가 없어도 스스로 꺼지지 않는다 ("유지" 와 같은
        효과). 꺼지면 예약은 다음 기동까지 발화하지 못한다."""
        from agent_cli.main import web_instance_is_active

        args = (_Renderer(), _Server(), None, None)
        assert not web_instance_is_active(*args, reg)
        s = reg.add("0 9 * * *", "x")
        assert web_instance_is_active(*args, reg)
        reg.set_enabled(s.id, False)
        assert not web_instance_is_active(*args, reg)


class TestNotices:
    def test_wait_notice_names_count_and_next_fire(self, reg):
        from agent_cli.main import _schedule_wait_notice

        reg.add("0 9 * * *", "x")
        reg.add("30 9 * * *", "y")
        text = _schedule_wait_notice(reg)
        assert (
            "2 schedule(s) pending" in text
            and "10-05 09:00" in text
            and "Ctrl-C" in text
        )

    def test_missed_notice_reports_without_running(self, tmp_path, clock):
        """`run` 기동 시: 꺼져 있던 동안 지난 예약은 알리기만 한다."""
        from agent_cli.main import _missed_schedules_notice

        first = ScheduleRegistry(tmp_path, clock=clock)
        first.start = lambda: None
        first.add("0 9 * * *", "x", label="아침 점검")
        clock.now += timedelta(hours=5)

        sent = []
        again = ScheduleRegistry(tmp_path, clock=clock)
        again.enqueue = lambda p, n, sid: sent.append(p)
        text = _missed_schedules_notice(again)
        assert "1 missed schedule(s)" in text and "아침 점검" in text
        assert sent == []

    def test_no_missed_notice_when_nothing_was_missed(self, reg):
        from agent_cli.main import _missed_schedules_notice

        reg.add("0 9 * * *", "x")
        assert _missed_schedules_notice(reg) == ""


class TestWebServerInjection:
    def test_scheduled_item_carries_the_schedule_nickname(self):
        """web 의 워커는 큐 아이템의 nickname 으로 화자를 표시한다 — 예약
        발화는 사용자 요청처럼 들어가되 이름은 예약의 것이다."""
        from agent_cli.web.server import WebServer

        server = WebServer.__new__(WebServer)
        server.main_input = MainInput()
        # web 호스트의 예약 배선과 같은 모양 (v10.130.8, run 과 글자까지 같다)
        enqueue = lambda prompt, nickname: server.main_input.enqueue(
            None, prompt, nickname=nickname
        )
        item = enqueue("weekly report", "⏰ Scheduler")
        assert item["text"] == "weekly report"
        assert item["nickname"] == "⏰ Scheduler"
        assert [i["id"] for i in server.main_input.snapshot()] == [
            item["id"]
        ]  # 화면의 대기열에도 보인다


class TestScheduleAndAClosedMainBox:
    """호스트는 main 상자를 예약 레지스트리보다 먼저 닫는다(SIGTERM·Ctrl+C·웹 종료 →
    `main_input.close()`, 그 뒤 `teardown_session` 이 `schedules.close()`). 그 사이에
    시각이 된 예약을 실제 배선으로 본다."""

    def test_a_fire_due_after_the_box_closed(self, tmp_path):
        now = [datetime(2026, 10, 5, 8, 0, 0)]  # 월요일
        reg = ScheduleRegistry(tmp_path, clock=lambda: now[0])
        reg.start = lambda: None  # 스레드 없이 — settle() 을 직접 부른다
        main = MainInput()
        with ExitStack() as st:
            _patch_parts(st, [])
            st.enter_context(
                patch.object(R, "build_schedule_registry", lambda _dir: reg)
            )
            build_session_stores(_spec(), main_input=main)
        s = reg.add("0 9 * * *", "clean the desk")
        main.close()  # 호스트의 순서 — 상자가 먼저 닫힌다
        now[0] = datetime(2026, 10, 5, 9, 0, 5)  # 제때인 발화
        reg.settle()
        # 닫힌 상자로는 발화하지 않고 아무것도 적지 않는다 — `close()` 뒤와 같다
        assert main.pending_count() == 0
        after = reg.get(s.id)
        assert (after.last_fired_at, after.missed_at) == (None, None)
        assert reg.run_now(s.id) is False  # 수동 실행도 같은 규칙
        assert main.pending_count() == 0
        # 미정산으로 남았다 — 다음 세션이 같은 발화를 판정한다
        sent: list[str] = []
        nxt = ScheduleRegistry(tmp_path, clock=lambda: now[0])
        nxt.enqueue = lambda prompt, nickname, sid: sent.append(prompt)
        nxt.settle()
        assert sent == ["clean the desk"]
        assert nxt.get(s.id).last_fired_at == "2026-10-05T09:00:05"
