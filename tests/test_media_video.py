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


class TestTodayVideoIsNotMedia:
    """지금: 표에 그림 줄 하나 — 영상 파일은 참조가 되지 못한다."""

    def test_only_the_image_row(self):
        assert list(media.KINDS) == ["image"]

    @pytest.mark.parametrize(
        "name,data",
        [
            ("a.mp4", mp4_bytes()),
            ("a.mov", mp4_bytes(b"qt  ")),
            ("a.webm", ebml_bytes(b"webm")),
            ("a.mkv", ebml_bytes(b"matroska")),
        ],
    )
    def test_make_ref_rejects_a_video(self, tmp_path, monkeypatch, name, data):
        monkeypatch.chdir(tmp_path)
        with pytest.raises(ValueError, match="not a PNG/JPEG/GIF/WebP image"):
            media.make_ref(write(tmp_path / name, data))
