"""웹 `--resume` 재생의 최종 답 카드 — 라이브가 그린 만큼 (v10.177.28)."""

from __future__ import annotations

import time

import pytest

from tests.final_records_support import SCENES


def _wait(cond, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


class _Ctx:
    def __init__(self, msgs):
        self._msgs = msgs

    def get_raw_messages(self):
        return self._msgs


@pytest.mark.parametrize(
    ("scene", "cards"),
    [("batch-accepted", 2), ("batch-held", 2), ("single", 1), ("single-nagged", 2)],
)
def test_resume_final_cards(stack, page, scene, cards):
    records, _live = SCENES[scene]
    stack.emit_ready()
    stack.renderer.replay_from_history(_Ctx(records))
    page.goto(stack.url)
    assert stack.wait_connected()
    # 마지막 레코드는 언제나 종결 레코드라 카드가 하나는 선다 — 그 뒤에 센다
    finals = page.locator("#messages .card-assistant .final")
    assert _wait(lambda: finals.count() >= 1)
    assert finals.count() == cards
