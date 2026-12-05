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

    capability_transport = (
        None  # 능력은 등록값(supports_vision True) — 프로브하지 않는다
    )

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def call(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, LLMResponse):
            return r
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


def turns(tmp_path) -> list[dict]:
    p = tmp_path / "s" / "turns.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def described(tmp_path) -> dict[str, str]:
    """history.jsonl 에 적힌 설명 — 경로 → 설명."""
    out = {}
    for rec in history(tmp_path):
        for r in rec.get("media") or []:
            if r.get("description"):
                out[r["path"]] = r["description"]
    return out


class TestPushedOut:
    """(a) `separate_media` — 처음 밀릴 매체에 본 호출 직전 설명 호출 하나 (종전: 설명 호출 없이 줄만)."""

    def _setup(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        write(tmp_path / "demo.mp4", mp4_bytes())
        return img

    def test_flip_describes_the_image_first(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider(
            [
                {"action": "view_video", "path": "demo.mp4"},
                "A blue box.\nIt reads   42.",
                DONE,
            ]
        )
        assert run(tmp_path, p, query_media=[img]).success
        assert len(p.calls) == 3
        desc = p.calls[1]
        assert desc["system"] == ""
        assert desc["messages"] == [
            {"role": "user", "content": "", "media": [img]},
            {
                "role": "user",
                "content": (
                    "Write a description of the image above for later reference: it "
                    "will be replaced by this description in later turns. Copy every "
                    "visible text, number and name exactly. Up to 200 words."
                ),
            },
        ]
        assert desc["settings"].thinking is False
        assert desc["settings"].max_output_tokens == 1024
        assert described(tmp_path) == {"a.png": "A blue box. It reads 42."}
        main = p.calls[2]["messages"]
        assert main[0]["media"][0]["description"] == "A blue box. It reads 42."
        (row,) = [t for t in turns(tmp_path) if t.get("describes")]
        (d,) = row["describes"]
        assert d[:3] == ["image", img["sha256"][:16], "ok"]

    def test_the_video_instruction(self, tmp_path, monkeypatch):
        """영상 지침(설계 §6) — 그림 뒤에 영상이 밀리는 장면."""
        monkeypatch.chdir(tmp_path)
        vid = media.make_ref(write(tmp_path / "v.mp4", mp4_bytes())).to_dict()
        png(tmp_path / "a.png")
        p = FakeProvider([{"action": "view_image", "path": "a.png"}, "D", DONE])
        assert run(tmp_path, p, query_media=[vid]).success
        assert p.calls[1]["messages"][1]["content"] == (
            "Write a description of the video above for later reference: it will be "
            "replaced by this description in later turns. Cover what happens in order "
            "with approximate times, and copy every visible text, number and name "
            "exactly. Up to 200 words."
        )
        assert described(tmp_path) == {"v.mp4": "D"}

    def test_a_failure_writes_nothing_and_is_not_retried_in_this_loop(
        self, tmp_path, monkeypatch
    ):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider(
            [
                {"action": "view_video", "path": "demo.mp4"},
                RuntimeError("boom"),
                {"action": "view_video", "path": "demo.mp4"},
                DONE,
            ]
        )
        assert run(tmp_path, p, query_media=[img]).success
        assert len(p.calls) == 4  # 두 번째 밀림에서 다시 부르지 않는다
        assert described(tmp_path) == {}
        (row,) = [t for t in turns(tmp_path) if t.get("describes")]
        assert row["describes"][0][2] == "failed"

    def test_an_empty_reply_is_a_failure(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, "  \n ", DONE])
        assert run(tmp_path, p, query_media=[img]).success
        assert described(tmp_path) == {}

    def test_no_describe_without_separate_media(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, DONE])
        assert run(tmp_path, p, query_media=[img], separate=False).success
        assert len(p.calls) == 2

    def test_an_existing_description_is_not_regenerated(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, DONE])
        assert run(tmp_path, p, query_media=[{**img, "description": "old"}]).success
        assert len(p.calls) == 2
        assert described(tmp_path) == {"a.png": "old"}

    def test_a_blocked_image_is_not_described(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, DONE])
        assert run(tmp_path, p, query_media=[{**img, "blocked": "R"}]).success
        assert len(p.calls) == 2

    def test_same_content_twice_is_described_once(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        p = FakeProvider(
            [
                {"action": "view_image", "path": "a.png"},
                {"action": "view_video", "path": "demo.mp4"},
                "D",
                DONE,
            ]
        )
        assert run(tmp_path, p, query_media=[img]).success
        assert len(p.calls) == 4
        # 같은 sha 의 두 참조(질의·view_image 결과)에 모두 적힌다
        refs = [
            r
            for rec in history(tmp_path)
            for r in rec.get("media") or []
            if r.get("sha256") == img["sha256"]
        ]
        assert len(refs) == 2 and all(r["description"] == "D" for r in refs)

    def test_a_stop_during_the_describe_writes_nothing(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        stopped = LLMResponse(content="", stop_reason="interrupted")
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, stopped, DONE])
        assert run(tmp_path, p, query_media=[img]).success
        assert described(tmp_path) == {}
        (row,) = [t for t in turns(tmp_path) if t.get("describes")]
        assert row["describes"][0][2] == "stopped"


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


class TestEvicted:
    """(b) 압축이 내보낼 매체 — 내보내기 직전 설명, 목록 줄에 설명 (Q4 의 떼어 낼 수 있는 커밋)."""

    @staticmethod
    def _ctx(tmp_path):
        """그림 둘(a.jpg 를 두 번 본다)과 긴 셸 결과 — 압축이 그림 레코드를 내보낸다."""
        from agent_cli.context.manager import ContextManager
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.binding_support import make_binding

        caps = ModelCapabilities(100_000, 4096, False, supports_vision=True)
        ctx = ContextManager(
            tmp_path / "s",
            max_context_tokens=100_000,
            binding=make_binding(capabilities=caps),
        )
        ctx.set_compactor(lambda messages: "SUMMARY")
        ctx.add({"role": "system", "content": "sys"})
        ctx.add({"role": "user", "content": "read the invoices"})
        for n, name in enumerate(["a.jpg", "b.jpg", "a.jpg"], 1):
            ctx.set_turn(n)
            ctx.add(
                {
                    "role": "assistant",
                    "ops": [{"action": "view_image", "action_input": {"path": name}}],
                }
            )
            ref = {
                "path": name,
                "mime": "image/jpeg",
                "width": 1240,
                "height": 1754,
                "bytes": 9,
                "sha256": f"sha-{name}",
            }
            ctx.add(
                {
                    "role": "user",
                    "tool": "view_image",
                    "success": True,
                    "content": f"[image: {name} (1240×1754)]",
                    "media": [ref],
                }
            )
        for n in range(4, 9):
            ctx.set_turn(n)
            ctx.add(
                {"role": "assistant", "ops": [{"action": "shell", "action_input": {}}]}
            )
            ctx.add({"role": "user", "tool": "shell", "content": f"out{n} " * 60})
        return ctx

    def test_compaction_describes_then_lists(self, tmp_path):
        from tests.test_view_image import _block

        ctx = self._ctx(tmp_path)
        asked: list = []

        def describer(refs):
            asked.extend(r.path for r in refs)
            written = {r.sha256: f"desc of {r.path}" for r in refs}
            ctx.record_on_media("description", written)
            return written

        ctx.set_describer(describer)
        ctx.compact_now()
        assert asked == [
            "a.jpg",
            "b.jpg",
        ]  # 내보내는 구간의 매체(같은 sha 한 번은 설명 콜백의 일)
        assert _block(ctx)[0].split("\n\n", 1)[1] == (
            "- a.jpg (1240×1754) — desc of a.jpg\n- b.jpg (1240×1754) — desc of b.jpg"
        )
        refs = [r for rec in history(tmp_path) for r in rec.get("media") or []]
        assert len(refs) == 3 and all(r.get("description") for r in refs)

    def test_describe_media_skips_kinds_the_model_cannot_see(
        self, tmp_path, monkeypatch
    ):
        from agent_cli.dialects import get as get_dialect
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.loop_ports import TEST_PORTS
        from tests.loopkit import make_loop

        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png"))
        vid = media.make_ref(write(tmp_path / "v.mp4", mp4_bytes()))
        p = FakeProvider(["D"])
        loop = make_loop(
            ports=TEST_PORTS,
            query="Q",
            provider=p,
            capabilities=ModelCapabilities(32768, 4096, False, supports_vision=True),
            model="m",
            dialect=get_dialect("json_fc"),
        )
        assert loop._llm.describe_media([vid, img]) == {img.sha256: "D"}
        assert len(p.calls) == 1  # 영상을 못 받는 모델 — 영상은 묻지 않는다
