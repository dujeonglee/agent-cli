"""서버가 디코딩하지 못한 그림을 막는 일 — 런·resume 을 넘어서 (영상 1단계, PROP-media-stage1 §2.3).

모든 시나리오는 같은 세션 디렉터리에서 런을 이어 돌린다(웹 방의 말 하나 = 런 하나, resume 도 같다).
보낸 요청은 공급자 경계(``media.expand``)를 직접 돌려 모델이 받을 모양으로 본다.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import requests
from PIL import Image

from agent_cli import images, media
from agent_cli.context.manager import ContextManager
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from tests.loop_ports import TEST_PORTS
from tests.loopkit import run_loop

UNDECODABLE = (
    '{"error":{"message":"image_url does not contain a decodable image.",'
    '"type":"invalid_request_error","param":"image_url"}}'
)
LINE = (
    "not shown: the server could not decode it — the file is damaged or "
    "incomplete; regenerate it)"
)


def _400() -> requests.HTTPError:
    r = requests.Response()
    r.status_code = 400
    return requests.HTTPError(f"400 Error: {UNDECODABLE}", response=r)


def _png(path, color):
    Image.new("RGB", (40, 20), color).save(path, format="PNG")


def _run(sdir, replies, *, query="look", resume=False, query_media=None):
    """같은 세션에서 런 하나 — 돌려주는 것은 (결과, 보낸 요청들의 펼친 모양)."""
    provider = MagicMock()
    provider.call.side_effect = [
        r if isinstance(r, Exception) else LLMResponse(content=json.dumps(r))
        for r in replies
    ]
    result = run_loop(
        ports=TEST_PORTS,
        query=query,
        provider=provider,
        capabilities=ModelCapabilities(
            context_window=32768,
            max_output_tokens=4096,
            supports_thinking=False,
            supports_vision=True,
        ),
        model="m",
        ctx=ContextManager(session_dir=sdir, resume=resume),
        max_turns=8,
        query_media=query_media,
    )
    sent = [_expanded(c.kwargs) for c in provider.call.call_args_list]
    return result, sent


def _expanded(kwargs) -> str:
    """보낸 요청을 공급자 경계로 펼쳐, 그림 조각은 ``<IMG path>`` 로 적은 한 덩어리 글."""
    blocked = kwargs["settings"].blocked_images
    out = []
    for m in media.expand(
        kwargs["messages"],
        seen=lambda _k: True,
        parts={"image": lambda mime, b64: {"type": "image_url"}},
        blocked=blocked,
    ):
        c = m["content"]
        if isinstance(c, list):
            out.append(c[0]["text"])
            out.extend("<IMG>" for p in c[1:])
        else:
            out.append(c)
    return "\n".join(out)


def test_block_is_forgotten_by_the_next_run(tmp_path, monkeypatch):
    """지금: 막음은 프로세스 기억이라 같은 세션의 다음 런 첫 호출이 그 그림을 다시 보내고
    400 을 다시 받는다."""
    monkeypatch.chdir(tmp_path)
    _png(tmp_path / "bad.png", (0, 0, 255))
    sdir = tmp_path / "s"
    r1, sent1 = _run(
        sdir,
        [
            {"action": "view_image", "path": "bad.png"},
            _400(),
            {"action": "complete", "result": "done"},
        ],
    )
    assert r1.success and f"(image bad.png {LINE}" in sent1[2]
    r2, sent2 = _run(
        sdir,
        [_400(), {"action": "complete", "result": "again"}],
        query="and now?",
        resume=True,
    )
    assert r2.success
    assert len(sent2) == 2  # 400 을 다시 받고 재시도
    assert "<IMG>" in sent2[0] and LINE not in sent2[0]


def test_first_call_of_a_run_blocks_every_image(tmp_path, monkeypatch):
    """지금: 새 런의 첫 호출에서 400 이 나면(그 런의 질의에 붙은 그림), 앞 런에서 이미 잘
    보낸 그림까지 막힌다."""
    monkeypatch.chdir(tmp_path)
    _png(tmp_path / "good.png", (0, 255, 0))
    _png(tmp_path / "bad.png", (0, 0, 255))
    sdir = tmp_path / "s"
    r1, _ = _run(
        sdir,
        [
            {"action": "view_image", "path": "good.png"},
            {"action": "complete", "result": "seen"},
        ],
    )
    assert r1.success
    r2, sent2 = _run(
        sdir,
        [_400(), {"action": "complete", "result": "done"}],
        query="and this one?",
        resume=True,
        query_media=[media.make_ref(tmp_path / "bad.png").to_dict()],
    )
    assert r2.success
    assert f"(image bad.png {LINE}" in sent2[1]
    assert f"(image good.png {LINE}" in sent2[1]


def test_unblocked_wording_is_the_image_constant():
    assert images.SERVER_UNDECODABLE in LINE
