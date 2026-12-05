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
        lambda: (
            "This model takes no video input — describe it in words"
            in page.inner_text("#attach-strip")
        )
    )
    assert page.locator("#attach-strip .attach-chip").count() == 0


def _recorded_webm(ws):
    """작업 폴더의 실제 WebM 과 그 참조(보관본도 생긴다)."""
    from agent_cli import media

    (ws / "demo.webm").write_bytes(TINY_WEBM)
    return media.make_ref(ws / "demo.webm").to_dict()


def _plays(page, selector):
    """``selector`` 의 <video> 가 길이를 알 만큼 실제로 받았는가(readyState ≥ 1)."""
    return _wait(
        lambda: page.evaluate(
            "(s) => { const v = document.querySelector(s);"
            " return !!v && v.readyState >= 1 && Math.round(v.duration) === 1; }",
            selector,
        )
    )


def test_user_card_plays_the_video_in_place(stack, page, ws):
    ref = _recorded_webm(ws)
    _open(stack, page)
    stack.renderer.push_user_message("look\n[video: demo.webm (3.0 KB)]", media=[ref])
    page.wait_for_selector("#messages .card-user .thumbs video", timeout=8000)
    assert _plays(page, "#messages .card-user .thumbs video"), (
        "플레이어가 영상을 받지 못했다"
    )
    info = page.evaluate(
        """() => { const c = document.querySelector('#messages .card-user');
            return { src: c.querySelector('video').getAttribute('src'),
                     controls: c.querySelector('video').controls,
                     cap: c.querySelector('.thumbs .cap').innerText,
                     bubble: c.querySelector('.bubble').innerText }; }"""
    )
    assert info["src"] == f"api/workspace/file?path=demo.webm&v={ref['sha256']}"
    assert info["controls"] is True
    assert info["cap"] == "demo.webm (3.0 KB)"
    assert "[video:" not in info["bubble"]  # 자리표시 줄은 플레이어가 대신한다


def test_view_video_row_plays_after_expanding(stack, page, ws):
    ref = _recorded_webm(ws)
    _open(stack, page)
    stack.renderer.action("view_video", '{"path": "demo.webm"}', 1)
    stack.renderer.observation(
        "[video: demo.webm (3.0 KB)]\nvideo/webm, 3,059 bytes — the video is attached to this result.",
        1,
        "view_video",
        media=[ref],
    )
    page.wait_for_selector(
        "#messages .step-body .thumbs video", state="attached", timeout=8000
    )
    page.click("#messages .card-assistant.step .step-head")
    page.click("#messages .step-body .row.ok")
    assert _plays(page, "#messages .step-body .thumbs video")


def test_unplayable_video_offers_a_download(stack, page, ws):
    """파일 머리는 MP4 지만 브라우저가 못 푸는 영상 — 플레이어 대신 한 줄과 내려받기 링크."""
    from agent_cli import media

    (ws / "odd.mp4").write_bytes(mp4_bytes())
    ref = media.make_ref(ws / "odd.mp4").to_dict()
    _open(stack, page)
    stack.renderer.push_user_message("this one", media=[ref])
    page.wait_for_selector("#messages .card-user .no-play", timeout=8000)
    line = page.inner_text("#messages .card-user .no-play")
    assert line == "This browser cannot play this file — download it"
    assert (
        page.get_attribute("#messages .card-user .no-play a", "download") == "odd.mp4"
    )


def test_waiting_line_shows_a_film_box_for_video(stack, page, ws):
    """접힌 대기 줄은 영상을 디코딩하지 않는다 — 🎞 상자와 제목."""
    ref = _recorded_webm(ws)
    _open(stack, page)
    stack.server.enqueue(None, "watch this", media=[ref])
    stack.server.broadcast_queue()
    page.wait_for_selector("#queue-list .queue-item .mini-thumbs .film", timeout=8000)
    assert page.locator("#queue-list .queue-item .mini-thumbs video").count() == 0
    assert (
        page.get_attribute("#queue-list .queue-item .mini-thumbs .film", "title")
        == "demo.webm (3.0 KB)"
    )


def test_file_endpoint_answers_ranges_and_keeps_the_recorded_copy(stack, page, ws):
    """브라우저 요청 그대로: ``Range`` → 206, 덮어쓴 뒤에도 ``?v=sha`` 는 그때의 바이트."""
    ref = _recorded_webm(ws)
    _open(stack, page)
    base = stack.base + "/api/workspace/file?token=" + stack.token + "&path=demo.webm"
    r = page.request.get(base, headers={"Range": "bytes=0-99"})
    assert r.status == 206
    assert r.headers["content-range"] == f"bytes 0-99/{len(TINY_WEBM)}"
    assert r.body() == TINY_WEBM[:100]
    (ws / "demo.webm").write_bytes(b"\x1a\x45\xdf\xa3" + b"\0" * 60)
    r = page.request.get(
        base + "&v=" + ref["sha256"], headers={"Range": "bytes=100-199"}
    )
    assert r.status == 206 and r.body() == TINY_WEBM[100:200]


def _marks(page, scope="#messages"):
    """카드의 표시 줄 — [(sha 앞 4자, 표시 글, 흐림)]."""
    return page.evaluate(
        """(scope) => [...document.querySelectorAll(scope + ' .thumbs .media-item')].map(i => [
            i.dataset.sha.slice(0, 4),
            [...i.querySelectorAll('.media-mark span')].map(x => x.textContent).join(' '),
            i.classList.contains('media-off')])""",
        scope,
    )


class _Ctx:
    def __init__(self, msgs):
        self._msgs = msgs

    def get_raw_messages(self):
        return self._msgs


def test_resumed_blocked_media_show_the_reason_for_both_kinds(stack, page, ws):
    """resume: 레코드의 참조에 실린 ``blocked`` 가 그림·영상 모두 표시 줄이 된다(흐리게) — 설명은 접힌 줄."""
    _video_room(stack)
    img = _image_ref(
        blocked="the server could not decode it", description="A green box."
    )
    vid = _video_ref(blocked="the server rejected it — Could not decode video")
    stack.emit_ready()
    stack.renderer.replay_from_history(
        _Ctx([{"role": "user", "content": "look", "media": [img, vid]}])
    )
    page.goto(stack.url)
    page.wait_for_selector("#messages .card-user .media-mark", timeout=8000)
    assert _marks(page) == [
        ["aaaa", "⛔ Blocked by the server: the server could not decode it", True],
        [
            "bbbb",
            "⛔ Blocked by the server: the server rejected it — Could not decode video",
            True,
        ],
    ]
    det = page.locator("#messages .card-user .media-desc")
    assert det.count() == 1
    assert det.locator("summary").inner_text() == "Description"
    assert not det.evaluate("d => d.open")
    det.locator("summary").click()
    assert det.inner_text().endswith("A green box.")


def test_room_that_cannot_see_a_kind_marks_it_not_shown(stack, page, ws):
    from agent_cli.providers.capabilities import ModelCapabilities

    stack.server.binding.capabilities = ModelCapabilities(
        32768, 4096, True, supports_grammar=True, supports_vision=False
    )
    _open(stack, page)
    stack.renderer.push_user_message("look", media=[_image_ref(), _video_ref()])
    page.wait_for_selector("#messages .card-user .media-mark", timeout=8000)
    assert _wait(lambda: len([m for m in _marks(page) if m[1]]) == 2), _marks(page)
    assert _marks(page) == [
        ["aaaa", "⊘ Not shown to the model — it cannot view images", True],
        ["bbbb", "⊘ Not shown to the model — it takes no video input", True],
    ]


def test_live_events_update_the_marks_and_survive_a_reload(stack, page, ws):
    """라이브: ``media_view`` 가 빠짐을 달고 떼며, ``media_mark`` 가 막힘·설명을 단다 — 새로고침 뒤에도 같다."""
    _video_room(stack)
    _open(stack, page)
    stack.renderer.push_user_message("look", media=[_image_ref()])
    stack.renderer.action("view_video", '{"path": "demo.webm"}', 1)
    stack.renderer.observation(
        "[video: demo.webm (3.0 KB)]", 1, "view_video", media=[_video_ref()]
    )
    page.wait_for_selector("#messages .card-user .media-item", timeout=8000)
    page.wait_for_selector(
        "#messages .step-body .media-item", state="attached", timeout=8000
    )
    assert [m[1] for m in _marks(page)] == ["", ""]

    stack.renderer.media_view({"a" * 64: "video"})
    assert _wait(
        lambda: (
            _marks(page, "#messages .card-user")
            == [["aaaa", "↷ Left out of the last request — video came later", False]]
        )
    ), _marks(page)
    stack.renderer.media_view({"b" * 64: "images"})
    assert _wait(
        lambda: _marks(page, "#messages .card-user") == [["aaaa", "", False]]
    ), _marks(page)
    assert _wait(
        lambda: (
            _marks(page, "#messages .step-body")
            == [["bbbb", "↷ Left out of the last request — images came later", False]]
        )
    ), _marks(page)

    stack.renderer.media_mark(
        "blocked", {"b" * 64: "the server rejected it — no video"}
    )
    stack.renderer.media_mark("description", {"a" * 64: "A green box."})
    expect = [
        ["aaaa", "", False],
        ["bbbb", "⛔ Blocked by the server: the server rejected it — no video", True],
    ]
    assert _wait(lambda: _marks(page) == expect), _marks(page)
    assert (
        page.locator("#messages .card-user .media-desc summary").inner_text()
        == "Description"
    )

    page.reload()
    page.wait_for_selector("#messages .card-user .media-desc", timeout=8000)
    page.wait_for_selector(
        "#messages .step-body .media-item", state="attached", timeout=8000
    )
    assert _wait(lambda: _marks(page) == expect), _marks(page)


def test_phone_width_has_no_sideways_scroll(stack, browser, ws):
    """휴대폰 폭(390px): 플레이어·칩·표시 줄이 가로를 넘지 않는다."""
    _video_room(stack)
    (ws / "demo.webm").write_bytes(TINY_WEBM)
    from agent_cli import media

    ref = media.make_ref(ws / "demo.webm").to_dict()
    ref["blocked"] = "the server rejected it — " + "a very long reason " * 8
    ctx = browser.new_context(viewport={"width": 390, "height": 800})
    page = ctx.new_page()
    try:
        _open(stack, page)
        stack.renderer.push_user_message("look " * 30, media=[ref, _image_ref()])
        page.set_input_files(
            "#attach-input",
            {
                "name": "a-rather-long-file-name-for-a-phone.webm",
                "mimeType": "video/webm",
                "buffer": TINY_WEBM,
            },
        )
        page.wait_for_selector(
            "#attach-strip .attach-chip:not(.uploading)", timeout=8000
        )
        page.wait_for_selector("#messages .card-user .media-mark", timeout=8000)
        assert _plays(page, "#messages .card-user .thumbs video")
        width = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert width[0] <= width[1], width
        box = page.locator("#messages .card-user .thumbs video").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390, box
    finally:
        ctx.close()
