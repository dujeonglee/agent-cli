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


class TestLines:
    """설명이 있는 참조의 줄 (W8·W8a·W8b, 사용자 승인 문구). 종전: 참조의 ``description`` 은 줄에 오르지 않았다."""

    @staticmethod
    def _refs(tmp_path):
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        vid = media.make_ref(write(tmp_path / "v.mp4", mp4_bytes())).to_dict()
        return {**img, "description": "D1"}, {**vid, "description": "D2"}

    def test_pushed_out_with_and_without_the_viewer(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img, vid = self._refs(tmp_path)

        def lines(viewers):
            out = media.expand(
                [
                    {"role": "user", "content": "a", "media": [img]},
                    {"role": "user", "content": "b", "media": [vid]},
                ],
                seen=lambda _k: True,
                parts={"image": lambda m, b: {}, "video": lambda m, b: {}},
                one_kind=True,
                viewers=viewers,
            )
            return out[0]["content"]

        assert lines(frozenset({"image"})) == (
            "a\n(image a.png not shown: this model takes video and images in separate "
            "requests, and video came later — description: D1 — call `view_image` to "
            "see it again)"
        )
        assert lines(frozenset()) == (
            "a\n(image a.png not shown: this model takes video and images in separate "
            "requests, and video came later — description: D1)"
        )

    def test_a_blind_model_uses_the_description(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img, vid = self._refs(tmp_path)
        plain = media.make_ref(png(tmp_path / "b.png", color=(9, 9, 9))).to_dict()
        (m,) = media.expand(
            [{"role": "user", "content": "q", "media": [img, plain, vid]}],
            seen=lambda _k: False,
            parts={},
            viewers=frozenset({"image", "video"}),  # 못 보는 종류엔 안내가 없다
        )
        assert m["content"] == (
            "q\n(image a.png not shown: this model cannot view images — description: D1)\n"
            "(image not shown: this model cannot view images — describe it another way, "
            "e.g. run a script that reads the file)\n"
            "(video v.mp4 not shown: this model takes no video input — description: D2)"
        )

    def test_blocked_keeps_its_reason_and_no_viewer_hint(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _img, vid = self._refs(tmp_path)
        (m,) = media.expand(
            [{"role": "user", "content": "q", "media": [{**vid, "blocked": "R"}]}],
            seen=lambda _k: True,
            parts={"video": lambda m, b: {}},
            viewers=frozenset({"video"}),
        )
        assert m["content"] == "q\n(video v.mp4 not shown: R — description: D2)"

    def test_round_trip_and_shape(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img, _vid = self._refs(tmp_path)
        ref = media.MediaRef.from_dict(img)
        assert ref.description == "D1" and ref.to_dict() == img
        assert "description" not in media.make_ref(tmp_path / "a.png").to_dict()

    def test_media_alone_has_no_empty_text_part(self, tmp_path, monkeypatch):
        """설명 요청 — 매체만 든 메시지는 글 조각 없이(매체 다음에 지침 메시지)."""
        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        (m,) = media.expand(
            [{"role": "user", "content": "", "media": [img]}],
            seen=lambda _k: True,
            parts={"image": lambda mime, b: {"img": mime}},
        )
        assert m["content"] == [{"img": "image/png"}]


@pytest.fixture(autouse=True)
def _no_cache():
    media._encode_cache.clear()
    yield
    media._encode_cache.clear()
