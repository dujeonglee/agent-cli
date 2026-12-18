"""`say` 도구 — `complete` 와 같고 런이 끝나지 않는다 (BRIEF-6).

지금 값 고정: `say` 는 아직 없다 — 등록되지 않고, 사람이 있는 루프(main)에도 광고되지 않는다.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from agent_cli.dialects import get as get_dialect
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.tools.registry import TOOLS
from tests.loop_ports import make_ports, queue_inbox
from tests.loopkit import make_loop

#: main 모양의 포트 — 사람의 말을 입력 큐에 넣는 포트(`enqueue_user_message`)와 main 상자가 있다.
MAIN = make_ports(
    inbox=queue_inbox(lambda: None), enqueue_user_message=lambda text, nick: None
)


def _loop(ports=MAIN):
    return make_loop(
        ports=ports,
        query="Q",
        query_request_id="u-1",
        provider=MagicMock(),
        capabilities=ModelCapabilities(
            context_window=32768, max_output_tokens=4096, supports_thinking=False
        ),
        model="m",
        dialect=get_dialect("json_fc"),
    )


class TestNotYet:
    def test_say_is_not_a_tool_today(self):
        assert "say" not in TOOLS
        assert "say" not in _loop()._config.tools_list
