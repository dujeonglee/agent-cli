"""최종 답은 어느 기록에서 그리나 — history 의 ``kind`` 분류와 웹 resume 재생 (v10.177.28).

규칙 하나(`session.records.is_final_record`): ops 가 `complete` 하나인 레코드(종결 레코드)에서만. 재생이 그리는 final 수가
라이브가 그린 수와 같다 — 종전엔 묶음 끝의 `complete` 이 응답 레코드와 종결 레코드에서 두 번, D1 로 미룬 `complete` 이 한 번
더 그려졌다."""

from __future__ import annotations

import pytest

from agent_cli.render.web import WebRenderer
from agent_cli.render.web_hub import WebConnection
from agent_cli.session.records import _classify_record
from tests.final_records_support import SCENES


class _Ctx:
    def __init__(self, msgs):
        self._msgs = msgs

    def get_raw_messages(self):
        return self._msgs


def _replayed_finals(records) -> int:
    r = WebRenderer()
    conn = WebConnection(id="c1")
    r.hub.register(conn)
    r.replay_from_history(_Ctx(records))
    return sum(
        1
        for e, d in r.hub.events
        if e == "assistant_turn" and d.get("final") is not None
    )


@pytest.mark.parametrize("scene", sorted(SCENES))
def test_replay_draws_what_live_drew(scene):
    records, live = SCENES[scene]
    assert _replayed_finals(records) == live


@pytest.mark.parametrize(
    ("ops", "kind"),
    [(["shell", "complete"], "action"), (["complete"], "final"), (["shell"], "action")],
)
def test_history_kind(ops, kind):
    rec = {"role": "assistant", "ops": [{"action": a, "action_input": {}} for a in ops]}
    assert _classify_record(rec)[0] == kind
