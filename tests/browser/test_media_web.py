"""영상 입력 5단계 — 웹 화면의 매체 (PROP-media-stage5) — 실브라우저.

첨부 칩(영상·브라우저가 못 푸는 영상), 영상을 못 받는 방의 거절, 카드·``view_video`` 행의 플레이어,
파일 서빙의 범위 응답과 보관본, 표시 줄(막힘·못 봄·빠짐)의 라이브 반영과 재생, ``Description``, 휴대폰 폭.
모델 서버는 쓰지 않는다 — 이벤트는 렌더러를 직접 부른다.
"""

from __future__ import annotations

import io
import time

import pytest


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


def _video_ref(**extra):
    ref = {"path": "demo.webm", "mime": "video/webm", "bytes": 3059, "sha256": "b" * 64}
    ref.update(extra)
    return ref


def test_video_file_is_not_attached(stack, page, ws):
    """지금: 고르는 창이 영상을 걸러 칩이 생기지 않는다."""
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#attach", timeout=8000)
    page.set_input_files(
        "#attach-input",
        {"name": "demo.webm", "mimeType": "video/webm", "buffer": b"\x1a\x45\xdf\xa3"},
    )
    time.sleep(0.5)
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
