"""매체를 보는 도구 (영상 입력 3단계, PROP-media-stage3) — `view_image`·`view_video` 의 한 바탕, 바꿔 주기,
결과 하나의 상한 문장.

`view_image` 의 문구는 바이트 그대로여야 한다 — 여기와 `test_view_image.py` 가 고정한다.
"""

from __future__ import annotations

import pytest

from agent_cli.dialects.base import Op
from agent_cli.loop.reroute import reroute
from agent_cli.tools import TOOLS
from agent_cli.tools.result import ToolResult
from tests.test_images import _bridge
from tests.test_media_video import mp4_bytes, write


class TestViewImageWording:
    def test_description_and_schema(self):
        t = TOOLS["view_image"]
        assert t.description == (
            "Show an image file to you. A PNG, JPEG, GIF or WebP file is attached to this "
            "result as an image and stays in your context like any other result; read text "
            "files with `read_file`."
        )
        assert t.parameters == {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Image file path.",
                },
            },
            "required": ["path"],
        }

    def test_path_not_one(self):
        r = TOOLS["view_image"].run({"path": ["a.png", "b.png"]})
        assert r.error == (
            "view_image: path must be one file path; to view several images, "
            "call `view_image` once per image"
        )


def _cap_line(media: list[dict]) -> str:
    bridge = _bridge(120_000)  # 상한 12,000
    body, kept = bridge.observe(
        "view_image", ToolResult(True, output="x", media=media), {}
    )
    assert kept == []
    return body.split("\n", 1)[1]


class TestCapLine:
    def test_image(self):
        ref = {
            "path": "h.png",
            "mime": "image/png",
            "width": 4000,
            "height": 4000,
            "bytes": 1,
            "sha256": "x",
        }
        assert _cap_line([ref]) == (
            "[image not attached: ~16,000 tokens exceeds the 12,000-token per-result cap "
            "— downscale it (e.g. with a script) and view the smaller file]"
        )

    def test_video(self):
        """영상은 영상 문장 — 따를 수 없는 안내 없이 (종전: 그림 문장 — "image"·"downscale" 둘 다 거짓)."""
        ref = {"path": "v.mp4", "mime": "video/mp4", "bytes": 1, "sha256": "x"}
        bridge = _bridge(100_000)  # 상한 10,000 < 영상 12,000
        body, kept = bridge.observe(
            "view_image", ToolResult(True, output="x", media=[ref]), {}
        )
        assert kept == [] and body == (
            "x\n[video not attached: ~12,000 tokens exceeds the 10,000-token per-result cap "
            "— a video counts as 12,000 tokens whatever its length, so this model's context "
            "is too small to view one]"
        )


class TestRerouteVideo:
    """영상 파일의 `read_file` 은 `view_video` 로 바뀐다 — 그 도구가 루프에 있을 때 (종전: 바꾸지 않아
    `read_file: … is not a text file` 로 끝났다)."""

    def test_read_file_of_a_video_becomes_view_video(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        write(tmp_path / "demo.mp4", mp4_bytes() + b"\xff\xfe")
        op = Op(action="read_file", action_input={"path": "demo.mp4", "search": "x"})
        assert reroute([op], ["read_file", "view_image", "view_video"]) == [
            "reroute:read_file>view_video"
        ]
        assert (op.action, op.action_input) == ("view_video", {"path": "demo.mp4"})
        assert op.rewritten_from == {
            "action": "read_file",
            "action_input": {"path": "demo.mp4", "search": "x"},
        }

    def test_without_view_video_it_stays_a_text_read(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        write(tmp_path / "demo.mp4", mp4_bytes() + b"\xff\xfe")
        op = Op(action="read_file", action_input={"path": "demo.mp4"})
        assert reroute([op], ["read_file", "view_image"]) == []
        r = TOOLS["read_file"].run({"path": "demo.mp4"})
        assert r.error == "read_file: demo.mp4 is not a text file"


@pytest.fixture(autouse=True)
def _no_cache():
    from agent_cli import media

    media._encode_cache.clear()
    yield
    media._encode_cache.clear()


# ── view_video ──────────────────────────────────────────────────────


class TestViewVideo:
    @pytest.mark.parametrize("name", ["demo.mp4", "demo.mov", "demo.webm", "demo.mkv"])
    def test_attaches_each_format(self, tmp_path, monkeypatch, name):
        from tests.test_media_video import FORMATS

        monkeypatch.chdir(tmp_path)
        data = {n.rsplit(".", 1)[1]: d for n, d, _m in FORMATS}[name.rsplit(".", 1)[1]]
        write(tmp_path / name, data)
        r = TOOLS["view_video"].run({"path": name})
        assert r.success
        (ref,) = r.media
        assert r.output == (
            f"[video: {name} ({ref['bytes']} B)]\n"
            f"{ref['mime']}, {ref['bytes']:,} bytes — the video is attached to this result."
        )

    def test_wording(self):
        t = TOOLS["view_video"]
        assert t.description == (
            "Show a video file to you. An MP4, MOV, WebM or MKV file is attached to this "
            "result as a video and stays in your context like any other result; read text "
            "files with `read_file`."
        )
        assert t.parameters["properties"]["path"]["description"] == "Video file path."
        assert t.requires_handler == "video"
        order = list(TOOLS)
        assert order.index("view_image") + 1 == order.index("view_video")

    def test_not_a_video(self, tmp_path):
        from agent_cli.tools.base import RunContext

        p = tmp_path / "notes.txt"
        p.write_text("hi")
        tools = frozenset({"read_file", "view_video"})
        r = TOOLS["view_video"].run(
            {"path": str(p)}, ctx=RunContext(tools_available=tools)
        )
        assert r.error == (
            f"view_video: {p} is not an MP4, MOV, WebM or MKV video"
            " — read text files with `read_file`"
        )
        r = TOOLS["view_video"].run(
            {"path": str(p)}, ctx=RunContext(tools_available=frozenset())
        )
        assert r.error == f"view_video: {p} is not an MP4, MOV, WebM or MKV video"

    def test_path_not_one_and_missing(self, tmp_path):
        r = TOOLS["view_video"].run({"path": ["a.mp4", "b.mp4"]})
        assert r.error == (
            "view_video: path must be one file path; to view several videos, "
            "call `view_video` once per video"
        )
        r = TOOLS["view_video"].run({"path": str(tmp_path / "x.mp4")})
        assert r.error.startswith("view_video failed: [Errno 2]")

    def test_an_image_is_not_a_video(self, tmp_path, monkeypatch):
        from PIL import Image

        monkeypatch.chdir(tmp_path)
        Image.new("RGB", (8, 4)).save(tmp_path / "a.png", format="PNG")
        r = TOOLS["view_video"].run({"path": "a.png"})
        assert r.error.startswith(
            "view_video: a.png is not an MP4, MOV, WebM or MKV video"
        )


class TestVideoAdvertised:
    def _tools(self, *, video_input=None, provider_name="openai"):
        from unittest.mock import MagicMock

        from agent_cli.dialects import get as get_dialect
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.loop_ports import TEST_PORTS
        from tests.loopkit import make_loop

        loop = make_loop(
            ports=TEST_PORTS,
            query="Q",
            provider=MagicMock(),
            capabilities=ModelCapabilities(
                32768, 4096, False, supports_vision=True, video_input=video_input
            ),
            model="m",
            dialect=get_dialect("json_fc"),
            provider_name=provider_name,
        )
        return loop._llm.cfg.tools_list

    def test_video_model_gets_it(self):
        tools = self._tools(video_input="video_url")
        assert "view_video" in tools and "view_image" in tools

    def test_others_do_not(self):
        assert "view_video" not in self._tools()
        assert "view_video" not in self._tools(
            video_input="video_url", provider_name="anthropic"
        )
