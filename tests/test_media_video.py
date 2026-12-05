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
