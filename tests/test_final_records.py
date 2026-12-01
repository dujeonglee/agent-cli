"""최종 답은 어느 기록에서 그리나 — history 의 ``kind`` 분류와 웹 resume 재생 (v10.177.28)."""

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


@pytest.mark.parametrize(
    ("scene", "replayed"),
    [("batch-accepted", 2), ("batch-held", 2), ("single", 1), ("single-nagged", 2)],
)
def test_replay_draws_finals(scene, replayed):
    records, _live = SCENES[scene]
    assert _replayed_finals(records) == replayed


@pytest.mark.parametrize(
    ("ops", "kind"),
    [(["shell", "complete"], "final"), (["complete"], "final"), (["shell"], "action")],
)
def test_history_kind(ops, kind):
    rec = {"role": "assistant", "ops": [{"action": a, "action_input": {}} for a in ops]}
    assert _classify_record(rec)[0] == kind
