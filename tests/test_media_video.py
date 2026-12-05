"""영상 입력 2단계 (PROP-media-stage2) — 영상 줄·조각 모양·models.json 키·혼합·거절 3단계·CLI.

영상 바이트는 테스트가 짓는 최소 머리(파일 머리 표식만 맞고 내용은 없다)다 — 판정과 참조·조각 모양만 본다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_cli import media


def mp4_bytes(brand: bytes = b"isom") -> bytes:
    """``ftyp`` 상자 하나 + 빈 ``mdat`` — MP4(브랜드 ``qt  `` 면 MOV)."""
    ftyp = b"ftyp" + brand + b"\x00\x00\x02\x00" + brand + b"mp41"
    box = (8 + len(ftyp) - 4).to_bytes(4, "big") + ftyp
    return box + b"\x00\x00\x00\x08mdat" + b"\x00" * 64


def ebml_bytes(doctype: bytes) -> bytes:
    """EBML 머리(DocType 요소 ``42 82``) — WebM·MKV."""
    body = (
        b"\x42\x86\x81\x01\x42\xf7\x81\x01\x42\xf2\x81\x04\x42\xf3\x81\x08"
        + b"\x42\x82"
        + bytes([0x80 | len(doctype)])
        + doctype
        + b"\x42\x87\x81\x04\x42\x85\x81\x02"
    )
    return b"\x1a\x45\xdf\xa3" + bytes([0x80 | len(body)]) + body + b"\x00" * 64


def write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


FORMATS = [
    ("a.mp4", mp4_bytes(), "video/mp4"),
    ("a.mov", mp4_bytes(b"qt  "), "video/quicktime"),
    ("a.webm", ebml_bytes(b"webm"), "video/webm"),
    ("a.mkv", ebml_bytes(b"matroska"), "video/x-matroska"),
]


class TestVideoRow:
    """표의 영상 줄 (종전: 그림 줄 하나 — 영상 파일은 `not a PNG/JPEG/GIF/WebP image` 로 거절)."""

    def test_two_rows(self):
        assert list(media.KINDS) == ["image", "video"]

    @pytest.mark.parametrize("name,data,mime", FORMATS)
    def test_make_ref_takes_a_video(self, tmp_path, monkeypatch, name, data, mime):
        monkeypatch.chdir(tmp_path)
        ref = media.make_ref(write(tmp_path / name, data))
        assert (ref.kind, ref.mime, ref.bytes) == ("video", mime, len(data))
        assert media.stored_path(ref.sha256, ref.mime).name.endswith(
            "." + name.rsplit(".", 1)[1]
        )

    def test_make_ref_does_not_read_the_whole_video(self, tmp_path, monkeypatch):
        """참조를 지을 때 영상 파일을 통째로 읽지 않는다 — 청크로 해시·사본 (5단계). 사본은 원본과 같은 바이트."""
        monkeypatch.chdir(tmp_path)
        whole = []
        real = Path.read_bytes

        def spy(self):
            data = real(self)
            whole.append(self.name)
            return data

        data = mp4_bytes() + bytes(range(256)) * 9000
        with monkeypatch.context() as m:
            m.setattr(Path, "read_bytes", spy)
            ref = media.make_ref(write(tmp_path / "big.mp4", data))
        assert whole == []
        kept = media.stored_path(ref.sha256, ref.mime)
        assert kept.read_bytes() == data and ref.bytes == len(data)
        assert not [p for p in kept.parent.iterdir() if p.name.startswith(".")]

    def test_sniff_keeps_images_and_rejects_the_rest(self):
        assert media.sniff(b"\x89PNG\r\n\x1a\n" + b"\0" * 56) == "image/png"
        assert media.sniff(b"hello world" * 6) is None
        assert media.sniff(ebml_bytes(b"other")[:64]) is None
        assert media.sniff(b"\x00\x00\x00\x18ftyp") is None  # 브랜드 전에 끊긴 머리

    def test_reference_shape_has_no_size_fields(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ref = media.make_ref(write(tmp_path / "demo.mp4", mp4_bytes()))
        assert ref.to_dict() == {
            "path": "demo.mp4",
            "mime": "video/mp4",
            "bytes": ref.bytes,
            "sha256": ref.sha256,
        }
        assert media.MediaRef.from_dict(ref.to_dict()) == ref

    def test_placeholder_carries_the_size(self):
        ref = media.MediaRef("demo.mp4", "video/mp4", 4260297, "x")
        assert ref.placeholder == "[video: demo.mp4 (4.1 MB)]"
        assert [
            media.MediaRef("v.mp4", "video/mp4", n, "x").placeholder
            for n in (512, 5393, 426624)
        ] == [
            "[video: v.mp4 (512 B)]",
            "[video: v.mp4 (5.3 KB)]",
            "[video: v.mp4 (416.6 KB)]",
        ]

    def test_tokens_are_fixed(self):
        assert media.MediaRef("v.mp4", "video/mp4", 1, "x").tokens == 12_000

    def test_not_media_names_both_kinds(self):
        assert media.NOT_MEDIA == (
            "not a PNG/JPEG/GIF/WebP image or MP4/MOV/WebM/MKV video"
        )


class TestVideoEncoding:
    """영상의 base64 는 세션 내내 기억하지 않는다 — 판정(해시)만 (사용자 결정)."""

    def test_unseen_line(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ref = media.make_ref(write(tmp_path / "demo.mp4", mp4_bytes()))
        (m,) = media.expand(
            [{"role": "user", "content": ref.placeholder, "media": [ref.to_dict()]}],
            seen=lambda k: k == "image",
            parts={},
        )
        assert m == {
            "role": "user",
            "content": f"{ref.placeholder}\n(video demo.mp4 not shown: this model takes no video input)",
        }

    def test_video_bytes_are_read_each_call(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        media._encode_cache.clear()
        ref = media.make_ref(write(tmp_path / "demo.mp4", mp4_bytes()))
        reads = []
        real = Path.read_bytes

        def counting(self):
            reads.append(self.name)
            return real(self)

        monkeypatch.setattr(Path, "read_bytes", counting)
        first = media.encode(ref)
        second = media.encode(ref)
        assert first == second and first[0] == "video/mp4"
        assert len(reads) == 2  # 호출마다 읽는다
        ((_sha, _mime, b64),) = media._encode_cache.values()
        assert b64 is None  # 판정만 남는다

    def test_images_keep_their_cache(self, tmp_path, monkeypatch):
        from PIL import Image

        monkeypatch.chdir(tmp_path)
        media._encode_cache.clear()
        Image.new("RGB", (8, 4)).save(tmp_path / "a.png", format="PNG")
        ref = media.make_ref(tmp_path / "a.png")
        media.encode(ref)
        ((_sha, _mime, b64),) = media._encode_cache.values()
        assert b64


class TestModelsJsonKeys:
    def test_two_keys_round_trip(self):
        from agent_cli.providers.capabilities import _build_from_entry, caps_to_entry

        caps = _build_from_entry(
            {
                "context_window": 32768,
                "video_input": "video_url",
                "separate_media": True,
            }
        )
        assert (caps.video_input, caps.separate_media) == ("video_url", True)
        entry = caps_to_entry(caps)
        assert entry["video_input"] == "video_url" and entry["separate_media"] is True
        plain = caps_to_entry(_build_from_entry({"context_window": 32768}))
        assert "video_input" not in plain and "separate_media" not in plain

    def test_unknown_value_is_a_boot_error(self):
        from agent_cli.providers.capabilities import ModelEntryError, _build_from_entry

        with pytest.raises(ModelEntryError) as e:
            _build_from_entry({"context_window": 32768, "video_input": "mp5"})
        assert str(e.value) == (
            'models.json: video_input "mp5" is not one of video_url, file, input_video'
        )

    def test_kind_seen(self):
        from agent_cli.providers.capabilities import ModelCapabilities, kind_seen

        def caps(**kw):
            return ModelCapabilities(32768, 4096, False, **kw)

        assert kind_seen("video", caps(video_input="video_url"), None, "", "m", None)
        assert not kind_seen("video", caps(), None, "", "m", None)


def _video_and_png(tmp_path):
    from PIL import Image

    v = media.make_ref(write(tmp_path / "v.mp4", mp4_bytes()))
    Image.new("RGB", (8, 4)).save(tmp_path / "a.png", format="PNG")
    return v, media.make_ref(tmp_path / "a.png")


class TestProviderParts:
    def _call(self, provider_cls, mod, caps, msgs, monkeypatch):
        from unittest.mock import MagicMock

        from agent_cli.providers.credentials import Credentials

        sent = {}

        def post(url, json=None, **kw):
            sent["body"] = json
            r = MagicMock(status_code=200)
            r.json.return_value = (
                {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
                if mod == "openai"
                else {
                    "content": [{"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                    "stop_reason": "end_turn",
                }
            )
            r.raise_for_status.return_value = None
            return r

        monkeypatch.setattr(f"agent_cli.providers.{mod}.requests.post", post)
        provider_cls("http://x/v1", Credentials(api_key="k")).call(
            messages=msgs, system="s", model="m", capabilities=caps
        )
        return sent["body"]["messages"]

    def test_openai_sends_a_video_url_part(self, tmp_path, monkeypatch):
        from agent_cli.providers.capabilities import ModelCapabilities
        from agent_cli.providers.openai import OpenAIProvider

        monkeypatch.chdir(tmp_path)
        v, _png = _video_and_png(tmp_path)
        caps = ModelCapabilities(32768, 4096, False, video_input="video_url")
        msgs = self._call(
            OpenAIProvider,
            "openai",
            caps,
            [{"role": "user", "content": v.placeholder, "media": [v.to_dict()]}],
            monkeypatch,
        )
        text, part = msgs[1]["content"]
        assert text == {"type": "text", "text": "[video: v.mp4 (96 B)]"}
        assert part["type"] == "video_url"
        assert part["video_url"]["url"].startswith("data:video/mp4;base64,")

    def test_anthropic_never_sends_video(self, tmp_path, monkeypatch):
        from agent_cli.providers.anthropic import AnthropicProvider
        from agent_cli.providers.capabilities import ModelCapabilities

        monkeypatch.chdir(tmp_path)
        v, _png = _video_and_png(tmp_path)
        caps = ModelCapabilities(32768, 4096, False, video_input="video_url")
        msgs = self._call(
            AnthropicProvider,
            "anthropic",
            caps,
            [{"role": "user", "content": v.placeholder, "media": [v.to_dict()]}],
            monkeypatch,
        )
        assert msgs[0]["content"] == (
            "[video: v.mp4 (96 B)]\n(video v.mp4 not shown: this model takes no video input)"
        )


class TestOneKindPerCall:
    """`separate_media` — 호출마다 가장 나중의 종류만 (결정 7)."""

    @staticmethod
    def _expand(msgs, one_kind=True):
        out = media.expand(
            msgs,
            seen=lambda _k: True,
            parts={"image": lambda m, b: {"img": 1}, "video": lambda m, b: {"vid": 1}},
            one_kind=one_kind,
        )
        return [
            (
                [p for p in m["content"][1:]] if isinstance(m["content"], list) else [],
                m["content"][0]["text"]
                if isinstance(m["content"], list)
                else m["content"],
            )
            for m in out
        ]

    def test_video_after_image(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v, img = _video_and_png(tmp_path)
        got = self._expand(
            [
                {"role": "user", "content": "a", "media": [img.to_dict()]},
                {"role": "user", "content": "b", "media": [v.to_dict()]},
            ]
        )
        assert got == [
            (
                [],
                (
                    "a\n(image a.png not shown: this model takes video and images in "
                    "separate requests, and video came later)"
                ),
            ),
            ([{"vid": 1}], "b"),
        ]

    def test_image_after_video_in_one_message(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v, img = _video_and_png(tmp_path)
        got = self._expand(
            [{"role": "user", "content": "x", "media": [v.to_dict(), img.to_dict()]}]
        )
        assert got == [
            (
                [{"img": 1}],
                (
                    "x\n(video v.mp4 not shown: this model takes video and images in "
                    "separate requests, and images came later)"
                ),
            )
        ]

    def test_without_the_key_both_go(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v, img = _video_and_png(tmp_path)
        got = self._expand(
            [{"role": "user", "content": "x", "media": [v.to_dict(), img.to_dict()]}],
            one_kind=False,
        )
        assert got == [([{"vid": 1}, {"img": 1}], "x")]

    def test_a_blocked_video_does_not_push_images_out(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v, img = _video_and_png(tmp_path)
        got = self._expand(
            [
                {"role": "user", "content": "a", "media": [img.to_dict()]},
                {
                    "role": "user",
                    "content": "b",
                    "media": [{**v.to_dict(), "blocked": "the server rejected it — x"}],
                },
            ]
        )
        assert got == [
            ([{"img": 1}], "a"),
            ([], "b\n(video v.mp4 not shown: the server rejected it — x)"),
        ]


# ── 서버 거절 3단계 (결정 10·11) ─────────────────────────────────────────────


def _400(message: str):
    import json as _json

    import requests

    body = _json.dumps({"error": {"message": message, "type": "invalid_request_error"}})
    r = requests.Response()
    r.status_code = 400
    r._content = body.encode()
    return requests.HTTPError(f"400 Error: {body}", response=r)


def _run_video(sdir, replies, *, query_media, resume=False, window=32768):
    """같은 세션에서 런 하나 — 영상을 받는 모델(``video_input: "video_url"``). 돌려주는 것은
    (결과, 호출마다 요청에 실린 막힌 참조의 경로 집합)."""
    import json as _json
    from unittest.mock import MagicMock

    from agent_cli.context.manager import ContextManager
    from agent_cli.providers.base import LLMResponse
    from agent_cli.providers.capabilities import ModelCapabilities
    from tests.loop_ports import TEST_PORTS
    from tests.loopkit import run_loop

    provider = MagicMock()
    provider.call.side_effect = [
        r if isinstance(r, Exception) else LLMResponse(content=_json.dumps(r))
        for r in replies
    ]
    result = run_loop(
        ports=TEST_PORTS,
        query="look",
        provider=provider,
        capabilities=ModelCapabilities(
            window, 4096, False, supports_vision=True, video_input="video_url"
        ),
        model="m",
        ctx=ContextManager(session_dir=sdir, resume=resume),
        max_turns=8,
        query_media=query_media,
    )
    left_out = [
        sorted(
            r["path"]
            for m in c.kwargs["messages"]
            for r in m.get("media") or []
            if r.get("blocked")
        )
        for c in provider.call.call_args_list
    ]
    return result, left_out


def _blocked_in_history(sdir) -> dict[str, str]:
    import json as _json

    out = {}
    for line in (sdir / "history.jsonl").read_text().splitlines():
        for r in _json.loads(line).get("media") or []:
            if r.get("blocked"):
                out[r["path"]] = r["blocked"]
    return out


DECODE = "Could not decode video input."
REASON = f"the server rejected it — {DECODE}"
DONE = {"action": "complete", "result": "done"}


def _two_runs(tmp_path, second_replies):
    """첫 런이 old.mp4 를 보고 성공, 둘째 런의 질의에 new.mp4 — 둘째 런의 (결과, 뺌)."""
    old = media.make_ref(write(tmp_path / "old.mp4", mp4_bytes()))
    new = media.make_ref(write(tmp_path / "new.mp4", mp4_bytes(b"mp42")))
    sdir = tmp_path / "s"
    r1, _ = _run_video(sdir, [DONE], query_media=[old.to_dict()])
    assert r1.success
    return _run_video(sdir, second_replies, query_media=[new.to_dict()], resume=True)


class TestVideoRejection:
    """결정 10·11 — 400·"video" 면 ① 이전 영상을 빼고 ② 새 영상을 빼고, 성공한 단계의 뺌만 기록한다.
    (종전: 바로 `LLM call failed`, 재시도·기록 없음.)"""

    def test_only_a_new_video(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v = media.make_ref(write(tmp_path / "new.mp4", mp4_bytes()))
        result, left_out = _run_video(
            tmp_path / "s", [_400(DECODE), DONE], query_media=[v.to_dict()]
        )
        assert result.success
        assert left_out == [[], ["new.mp4"]]  # ① 은 이전 영상이 없어 건너뛴다
        assert _blocked_in_history(tmp_path / "s") == {"new.mp4": REASON}

    def test_step_one_succeeds(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        result, left_out = _two_runs(tmp_path, [_400(DECODE), DONE])
        assert result.success and left_out == [[], ["old.mp4"]]
        assert _blocked_in_history(tmp_path / "s") == {"old.mp4": REASON}

    def test_step_two_succeeds(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        result, left_out = _two_runs(
            tmp_path, [_400(DECODE), _400("Video payload is empty."), DONE]
        )
        assert result.success and left_out == [[], ["old.mp4"], ["new.mp4"]]
        # 사유는 첫 거절의 문장 하나
        assert _blocked_in_history(tmp_path / "s") == {"new.mp4": REASON}

    def test_both_steps_fail_and_nothing_is_written(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        result, left_out = _two_runs(
            tmp_path, [_400(DECODE), _400(DECODE), _400(DECODE)]
        )
        assert not result.success and "LLM call failed" in result.error
        assert left_out == [[], ["old.mp4"], ["new.mp4"]]
        assert _blocked_in_history(tmp_path / "s") == {}

    def test_a_retry_that_fails_otherwise_stops(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        result, left_out = _two_runs(tmp_path, [_400(DECODE), _400("bad request")])
        assert not result.success and left_out == [[], ["old.mp4"]]
        assert _blocked_in_history(tmp_path / "s") == {}

    def test_a_400_without_video_is_not_retried(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v = media.make_ref(write(tmp_path / "new.mp4", mp4_bytes()))
        result, left_out = _run_video(
            tmp_path / "s", [_400("bad request")], query_media=[v.to_dict()]
        )
        assert not result.success and left_out == [[]]

    def test_the_line_the_model_reads(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        v = media.make_ref(write(tmp_path / "new.mp4", mp4_bytes()))
        (m,) = media.expand(
            [
                {
                    "role": "user",
                    "content": "q",
                    "media": [{**v.to_dict(), "blocked": REASON}],
                }
            ],
            seen=lambda _k: True,
            parts={"video": lambda m, b: {}},
        )
        assert m["content"] == (
            "q\n(video new.mp4 not shown: the server rejected it — "
            "Could not decode video input.)"
        )

    def test_the_mixing_sentence_blocks_the_new_video(self, tmp_path, monkeypatch):
        """§0.1 (Q1 그대로) — `separate_media` 없는 모델에서 그림이 든 대화의 새 영상: ② 가 성공해 새 영상이 막힌다."""
        from PIL import Image

        monkeypatch.chdir(tmp_path)
        Image.new("RGB", (8, 4)).save(tmp_path / "a.png", format="PNG")
        img = media.make_ref(tmp_path / "a.png")
        v = media.make_ref(write(tmp_path / "new.mp4", mp4_bytes()))
        mixed = "Video input cannot be combined with image or audio input in the same request."
        result, left_out = _run_video(
            tmp_path / "s",
            [_400(mixed), DONE],
            query_media=[img.to_dict(), v.to_dict()],
        )
        assert result.success and left_out == [[], ["new.mp4"]]
        assert _blocked_in_history(tmp_path / "s") == {
            "new.mp4": f"the server rejected it — {mixed}"
        }


class TestCompactionMediaList:
    """압축 목록은 매체 — 그림·영상과 그 설명 (v10.182.0 W9a; 2단계에서는 그림만이었다). 볼 수 없는 종류·막힌 것은 빠진다."""

    def test_evicted_media(self, tmp_path, monkeypatch):
        from agent_cli.context.manager import _evicted_media

        monkeypatch.chdir(tmp_path)
        v, img = _video_and_png(tmp_path)
        recs = [{"media": [{**v.to_dict(), "description": "D"}, img.to_dict()]}]
        assert _evicted_media(recs, lambda _k: True) == [
            "v.mp4 (96 B) — D",
            "a.png (8×4)",
        ]
        assert _evicted_media(recs, lambda k: k == "image") == ["a.png (8×4)"]
        blocked = [{"media": [{**img.to_dict(), "blocked": "R"}]}]
        assert _evicted_media(blocked, lambda _k: True) == []


class TestCliVideo:
    def test_stage_and_kind_check(self, tmp_path, monkeypatch, capsys):
        import typer

        from agent_cli.main import _stage_query_media

        monkeypatch.chdir(tmp_path)
        write(tmp_path / "demo.mp4", mp4_bytes())
        (ref,) = _stage_query_media(["demo.mp4"], "video", "--video")
        assert ref["mime"] == "video/mp4" and "width" not in ref
        with pytest.raises(typer.Exit):
            _stage_query_media(["demo.mp4"], "image", "--image")
        assert (
            "--image: demo.mp4: not a PNG/JPEG/GIF/WebP image"
            in capsys.readouterr().out
        )

    def test_require_video(self, capsys):
        import typer

        from agent_cli.main import _require_video
        from agent_cli.providers.capabilities import ModelCapabilities

        class _Binding:
            capabilities = ModelCapabilities(10_000, 100, False)
            provider_name = "openai"
            model = "m"

        with pytest.raises(typer.Exit):
            _require_video(_Binding())
        assert (
            "--video: model 'm' takes no video input (models.json video_input is not set)."
            in capsys.readouterr().out
        )
        _Binding.capabilities = ModelCapabilities(
            10_000, 100, False, video_input="video_url"
        )
        _require_video(_Binding())  # 통과
        _Binding.provider_name = "anthropic"  # 영상 조각이 없는 공급자
        with pytest.raises(typer.Exit):
            _require_video(_Binding())

    def test_echo_lines(self):
        from agent_cli.render.minimal import media_echo_line

        assert media_echo_line(
            {"path": "demo.mp4", "mime": "video/mp4", "bytes": 4260297}
        ) == ("  🎞 demo.mp4 (4.1 MB)")
        assert (
            media_echo_line(
                {"path": "a.png", "mime": "image/png", "width": 8, "height": 4}
            )
            == "  🖼 a.png (8×4)"
        )


class TestPartShapes:
    def test_three_shapes(self):
        from agent_cli import video

        assert {k: f("video/mp4", "QUJD") for k, f in video.VIDEO_PARTS.items()} == {
            "video_url": {
                "type": "video_url",
                "video_url": {"url": "data:video/mp4;base64,QUJD"},
            },
            "file": {
                "type": "file",
                "file": {
                    "file_data": "data:video/mp4;base64,QUJD",
                    "format": "video/mp4",
                },
            },
            "input_video": {"type": "input_video", "input_video": {"data": "QUJD"}},
        }
