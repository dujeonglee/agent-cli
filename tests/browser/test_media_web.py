"""영상 입력 5단계 — 웹 화면의 매체 (PROP-media-stage5) — 실브라우저.

첨부 칩(영상·브라우저가 못 푸는 영상), 영상을 못 받는 방의 거절, 카드·``view_video`` 행의 플레이어,
파일 서빙의 범위 응답과 보관본, 표시 줄(막힘·못 봄·빠짐)의 라이브 반영과 재생, ``Description``, 휴대폰 폭.
모델 서버는 쓰지 않는다 — 이벤트는 렌더러를 직접 부른다.
"""

from __future__ import annotations

import io
import time
from pathlib import Path

import pytest

from tests.test_media_video import mp4_bytes

#: 브라우저가 실제로 푸는 1초짜리 64×48 VP8 WebM(3,059 바이트). 만든 법:
#: ``ffmpeg -f lavfi -i "testsrc=size=64x48:rate=5:duration=1" -c:v libvpx -b:v 40k -an tiny.webm``
TINY_WEBM = (Path(__file__).parent / "fixtures" / "tiny.webm").read_bytes()


def _wait(cond, timeout=8.0, step=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(step)
    return False


def _png_bytes(size=(64, 32)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (0, 160, 0)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def ws(stack, tmp_path, monkeypatch):
    """서버 워크스페이스 = tmp — 업로드와 서빙이 거기서 일어난다."""
    monkeypatch.chdir(tmp_path)
    stack.server.workspace = tmp_path.resolve()
    stack.renderer.workspace = str(tmp_path)
    return tmp_path


def _image_ref(**extra):
    ref = {
        "path": "shot.png",
        "mime": "image/png",
        "width": 64,
        "height": 32,
        "bytes": 1,
        "sha256": "a" * 64,
    }
    ref.update(extra)
    return ref


def _video_room(stack):
    """영상을 받는 방 — models.json ``video_input`` 이 있는 OpenAI 호환 모델."""
    from agent_cli.providers.capabilities import ModelCapabilities

    stack.server.binding.capabilities = ModelCapabilities(
        32768, 4096, True, supports_grammar=True, video_input="video_url"
    )


def _open(stack, page):
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#attach", state="attached", timeout=8000)


def _video_ref(**extra):
    ref = {"path": "demo.webm", "mime": "video/webm", "bytes": 3059, "sha256": "b" * 64}
    ref.update(extra)
    return ref


def test_video_attaches_with_a_first_frame_chip(stack, page, ws):
    """영상 받는 방: 칩은 브라우저가 그린 첫 장면(<video>)과 ``경로 · 길이 · 크기``, 보내면 큐의 참조."""
    _video_room(stack)
    _open(stack, page)
    assert _wait(lambda: "MP4" in (page.get_attribute("#attach", "title") or ""))
    page.set_input_files(
        "#attach-input",
        {"name": "demo.webm", "mimeType": "video/webm", "buffer": TINY_WEBM},
    )
    page.wait_for_selector("#attach-strip .attach-chip:not(.uploading)", timeout=8000)
    assert page.locator("#attach-strip .attach-chip video").count() == 1
    assert _wait(lambda: "· 0:01 · 3.0 KB" in page.inner_text("#attach-strip")), (
        page.inner_text("#attach-strip")
    )
    page.fill("#input", "what happens?")
    page.press("#input", "Enter")
    assert _wait(lambda: stack.server.main_input.pending_count() == 1)
    item = stack.server.main_input.wait_to_open(0)["message"]
    assert item["media"][0]["mime"] == "video/webm"
    assert item["media"][0]["bytes"] == len(TINY_WEBM)


def test_undecodable_video_chip_shows_a_film_box(stack, page, ws):
    """서버는 받지만(파일 머리가 MP4) 브라우저가 못 푸는 영상 — 칩은 🎞 상자와 길이 없는 라벨."""
    _video_room(stack)
    _open(stack, page)
    assert _wait(lambda: "MP4" in (page.get_attribute("#attach", "title") or ""))
    page.set_input_files(
        "#attach-input",
        {"name": "odd.mp4", "mimeType": "video/mp4", "buffer": mp4_bytes()},
    )
    page.wait_for_selector("#attach-strip .attach-chip .film", timeout=8000)
    page.wait_for_selector("#attach-strip .attach-chip:not(.uploading)", timeout=8000)
    text = page.inner_text("#attach-strip")
    assert "odd.mp4 · 96 B" in text, text


def test_room_without_video_refuses_with_a_line(stack, page, ws):
    """영상 못 받는 방: 칩 없이 한 줄."""
    _open(stack, page)
    page.set_input_files(
        "#attach-input",
        {"name": "demo.webm", "mimeType": "video/webm", "buffer": TINY_WEBM},
    )
    assert _wait(
        lambda: "This model takes no video input — describe it in words"
        in page.inner_text("#attach-strip")
    )
    assert page.locator("#attach-strip .attach-chip").count() == 0


def test_video_ref_draws_an_img(stack, page, ws):
    """지금: 영상 참조도 ``<img>`` 썸네일로 그린다(깨진 그림)."""
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#attach", timeout=8000)
    stack.renderer.push_user_message("look", media=[_video_ref()])
    page.wait_for_selector("#messages .card-user .thumbs img", timeout=8000)
    assert page.locator("#messages .card-user video").count() == 0


def test_blocked_image_has_no_mark(stack, page, ws):
    """지금: 서버가 막은 그림도 표시 없이 보통 썸네일."""
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#attach", timeout=8000)
    stack.renderer.push_user_message(
        "look", media=[_image_ref(blocked="the server could not decode it")]
    )
    page.wait_for_selector("#messages .card-user .thumbs img", timeout=8000)
    assert "Blocked" not in page.inner_text("#messages .card-user")
