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

KEY = "media"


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


def test_old_images_key_is_not_read(tmp_path, monkeypatch):
    """호환층 없음 (결정 8) — 옛 세션의 ``images`` 키는 읽지 않는다: 자리표시 줄만 글로 간다."""
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (40, 20), (0, 0, 255)).save(tmp_path / "p.png", format="PNG")
    sdir = tmp_path / "s"
    sdir.mkdir()
    old = {
        "role": "user",
        "content": "look\n[image: p.png (40×20)]",
        "images": [
            {
                "path": "p.png",
                "mime": "image/png",
                "width": 40,
                "height": 20,
                "bytes": 1,
                "sha256": "",
            }
        ],
        "kind": "query",
    }
    (sdir / "history.jsonl").write_text(json.dumps(old) + "\n")
    ctx = ContextManager(session_dir=sdir, resume=True)
    (msg,) = [m for m in ctx.get_messages() if m.get("role") == "user"]
    assert msg["content"].startswith("look\n[image: p.png (40×20)]")
    assert "media" not in msg and "images" not in msg


def test_web_input_ignores_the_old_images_key(tmp_path):
    from fastapi.testclient import TestClient

    from agent_cli.render.web import WebRenderer
    from agent_cli.web.server import WebServer, create_app

    server = WebServer(WebRenderer(), token="t")
    server.workspace = tmp_path.resolve()
    Image.new("RGB", (40, 20), (0, 0, 255)).save(tmp_path / "p.png", format="PNG")
    client = TestClient(create_app(server), base_url="http://localhost")
    r = client.post(
        "/api/input?token=t",
        json={"kind": "chat", "content": "hi", "images": [str(tmp_path / "p.png")]},
    )
    assert r.status_code == 200, r.text
    item = server.main_input.wait_to_open(0)["message"]
    assert item["text"] == "hi" and item["media"] == []
