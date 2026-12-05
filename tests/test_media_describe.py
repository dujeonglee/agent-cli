"""설명 (영상 입력 4단계, PROP-media-stage4) — 매체가 한 줄로 바뀔 때 설명을 싣는다.

설명 호출은 그 매체 하나와 지침만 실은 따로 호출이다(결정 16, 측정 A). 시험은 가짜 공급자로 호출의 모양과 수, 기록의
``description``, 줄의 바이트를 본다.
"""

from __future__ import annotations

import json

import pytest

from agent_cli import media
from agent_cli.providers.base import LLMResponse
from tests.test_media_video import mp4_bytes, write


def png(path, size=(80, 40), color=(0, 0, 255)):
    from PIL import Image

    Image.new("RGB", size, color).save(path, format="PNG")
    return path


class FakeProvider:
    """호출을 적고 차례로 답한다 — ``replies`` 의 dict 는 본 호출의 응답(JSON 으로), 글은 그대로."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def call(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResponse(content=json.dumps(r) if isinstance(r, dict) else r)


def run(
    tmp_path, provider, *, query="look", query_media=None, separate=True, window=262_144
):
    from agent_cli.context.manager import ContextManager
    from agent_cli.providers.capabilities import ModelCapabilities
    from tests.loop_ports import TEST_PORTS
    from tests.loopkit import run_loop

    return run_loop(
        ports=TEST_PORTS,
        query=query,
        provider=provider,
        capabilities=ModelCapabilities(
            window,
            4096,
            False,
            supports_vision=True,
            video_input="video_url",
            separate_media=separate,
        ),
        model="m",
        ctx=ContextManager(session_dir=tmp_path / "s"),
        max_turns=8,
        query_media=query_media,
    )


def history(tmp_path) -> list[dict]:
    return [
        json.loads(line)
        for line in (tmp_path / "s" / "history.jsonl").read_text().splitlines()
    ]


DONE = {"action": "complete", "result": "done"}


class TestToday:
    """지금: 밀린 매체는 줄만 — 설명 호출 없음, 참조의 ``description`` 은 줄에 오르지 않는다."""

    def test_flip_makes_no_extra_call(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        write(tmp_path / "demo.mp4", mp4_bytes())
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, DONE])
        assert run(tmp_path, p, query_media=[img]).success
        assert len(p.calls) == 2

    def test_a_description_on_the_ref_is_not_used(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        vid = media.make_ref(write(tmp_path / "v.mp4", mp4_bytes())).to_dict()
        out = media.expand(
            [
                {
                    "role": "user",
                    "content": "a",
                    "media": [{**img, "description": "D"}],
                },
                {"role": "user", "content": "b", "media": [vid]},
            ],
            seen=lambda _k: True,
            parts={"image": lambda m, b: {}, "video": lambda m, b: {}},
            one_kind=True,
        )
        assert out[0]["content"] == (
            "a\n(image a.png not shown: this model takes video and images in separate "
            "requests, and video came later)"
        )
        (blind,) = media.expand(
            [{"role": "user", "content": "q", "media": [{**img, "description": "D"}]}],
            seen=lambda _k: False,
            parts={},
        )
        assert blind["content"] == (
            "q\n(image not shown: this model cannot view images — describe it another "
            "way, e.g. run a script that reads the file)"
        )


@pytest.fixture(autouse=True)
def _no_cache():
    media._encode_cache.clear()
    yield
    media._encode_cache.clear()
