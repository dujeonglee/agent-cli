"""모델이 읽는 매체 문구의 바이트 고정 (영상 1단계, PROP-media-stage1 §3).

자리표시 줄·못 보는 모델 줄·사유 줄·막힌 그림 줄은 공용 매체 코드로 옮긴 뒤에도
글자 하나 바뀌지 않아야 한다. 여기 값은 v10.177.28 의 ``media.expand`` 출력에서 뽑았다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from agent_cli import images, media


def _png(path: Path, size=(64, 32), color=(255, 0, 0)) -> Path:
    Image.new("RGB", size, color).save(path, format="PNG")
    return path


@pytest.fixture(autouse=True)
def _clear_cache():
    media._encode_cache.clear()
    yield
    media._encode_cache.clear()


UNSEEN = (
    "(image not shown: this model cannot view images — describe it another way, "
    "e.g. run a script that reads the file)"
)
UNDECODABLE = (
    "the server could not decode it — the file is damaged or incomplete; regenerate it"
)


def test_placeholder_line(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ref = media.make_ref(_png(tmp_path / "a.png"))
    assert ref.placeholder == "[image: a.png (64×32)]"


def test_upload_folder():
    assert media.UPLOAD_DIR == ".agent-cli/tmp/uploads"


def test_unseen_line_once_per_message(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = media.make_ref(_png(tmp_path / "a.png"))
    b = media.make_ref(_png(tmp_path / "b.png", color=(0, 0, 255)))
    (m,) = media.expand(
        [
            {
                "role": "user",
                "content": "look\n" + a.placeholder + "\n" + b.placeholder,
                "media": [a.to_dict(), b.to_dict()],
            }
        ],
        seen=lambda _k: False,
        parts={"image": images.openai_part},
    )
    assert m == {
        "role": "user",
        "content": "look\n[image: a.png (64×32)]\n[image: b.png (64×32)]\n" + UNSEEN,
    }


def test_reason_lines_in_ref_order(tmp_path, monkeypatch):
    """막힌 그림·없는 파일·정상 그림이 한 메시지에 — 사유 줄은 참조 순서대로 글 끝에."""
    monkeypatch.chdir(tmp_path)
    bad = media.make_ref(_png(tmp_path / "bad.png"))
    gone = media.make_ref(_png(tmp_path / "gone.png", color=(0, 255, 0)))
    media.stored_path(gone.sha256, gone.mime).unlink()
    (tmp_path / "gone.png").unlink()
    good = media.make_ref(_png(tmp_path / "good.png", color=(0, 0, 255)))
    (m,) = media.expand(
        [
            {
                "role": "user",
                "content": "q",
                "media": [
                    {**bad.to_dict(), "blocked": UNDECODABLE},
                    gone.to_dict(),
                    good.to_dict(),
                ],
            }
        ],
        seen=lambda _k: True,
        parts={"image": images.openai_part},
    )
    assert m["content"][0] == {
        "type": "text",
        "text": "q\n"
        f"(image bad.png not shown: {UNDECODABLE})\n"
        "(image gone.png not shown: file missing)",
    }
    assert [p["type"] for p in m["content"]] == ["text", "image_url"]
