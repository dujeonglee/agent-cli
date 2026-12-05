"""매체 참조가 옮겨 다니는 키 (영상 1단계, PROP-media-stage1 §2.1).

history.jsonl 의 레코드·요청 메시지가 참조 목록을 어떤 키로 싣는지 고정한다.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from PIL import Image

from agent_cli.context.manager import ContextManager
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from tests.loop_ports import TEST_PORTS
from tests.loopkit import run_loop

KEY = "images"


def _run(tmp_path, replies):
    provider = MagicMock()
    provider.call.side_effect = [LLMResponse(content=json.dumps(r)) for r in replies]
    ctx = ContextManager(session_dir=tmp_path / "s")
    run_loop(
        ports=TEST_PORTS,
        query="look at the image",
        provider=provider,
        capabilities=ModelCapabilities(
            context_window=32768,
            max_output_tokens=4096,
            supports_thinking=False,
            supports_vision=True,
        ),
        model="m",
        ctx=ctx,
        max_turns=4,
    )
    return provider, tmp_path / "s" / "history.jsonl"


def test_observation_record_and_request_carry_the_key(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (40, 20), (0, 0, 255)).save(tmp_path / "p.png", format="PNG")
    provider, history = _run(
        tmp_path,
        [
            {"action": "view_image", "path": "p.png"},
            {"action": "complete", "result": "done"},
        ],
    )
    records = [json.loads(line) for line in history.read_text().splitlines()]
    (obs,) = [r for r in records if r.get("tool") == "view_image"]
    (ref,) = obs[KEY]
    assert (ref["path"], ref["width"], ref["height"]) == ("p.png", 40, 20)
    sent = provider.call.call_args_list[1].kwargs["messages"]
    assert any(m.get(KEY) for m in sent)  # 요청 메시지도 같은 키 (경계에서 떼어 낸다)
