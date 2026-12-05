"""영상 입력 (영상 입력 2단계, docs/vision/DESIGN.md §16) — 영상 종류에 고유한 것.

참조·보관소·올리기·공급자 경계 펼치기는 :mod:`agent_cli.media` 의 공용 코드이고, 영상 줄
(``media.KINDS["video"]``)이 여기의 것을 가리킨다 — 형식 판정(파일 머리 표식), 자리표시, 크기 표기,
못 받는 모델의 줄, 공급자 조각 모양. 하니스는 프레임을 뽑지 않고 원본 그대로 보낸다(의존성 없음).
``agent_cli`` 를 import 하지 않는다(층 0).
"""

from __future__ import annotations

import json

#: 알아보는 형식 — mime → 확장자.
VIDEO_EXT = {
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "video/webm": "webm",
    "video/x-matroska": "mkv",
}
#: 알아보는 형식의 이름 — 사유 문장 ``not a …`` 의 뒤.
VIDEO_NOUN = "MP4/MOV/WebM/MKV video"
#: 추정 토큰 — 영상 하나 고정 (실측 720p 30초·5분 모두 약 12,000). 압축 시점 계산에만 쓴다.
VIDEO_TOKENS = 12_000
#: 도구 결과 하나의 상한을 영상이 넘을 때의 줄 (``media.KINDS["video"].over_cap_line``) — ``{n}``·``{cap}``. 영상은
#: 길이와 무관하게 같은 추정이라 따를 수 없는 안내(줄여 보라) 없이 사실만.
OVER_CAP_LINE = (
    "[video not attached: ~{n:,} tokens exceeds the {cap:,}-token per-result cap — "
    "a video counts as {n:,} tokens whatever its length, so this model's context is "
    "too small to view one]"
)
#: 설명 지침 (설계 §6·측정 그대로) — 영상 하나만 실은 따로 호출의 끝 메시지.
DESCRIBE_INSTRUCTION = (
    "Write a description of the video above for later reference: it will be replaced "
    "by this description in later turns. Cover what happens in order with approximate "
    "times, and copy every visible text, number and name exactly. Up to 200 words."
)
#: 영상을 못 받는 모델(models.json ``video_input`` 없음)에 남기는 줄.
NOT_SHOWN_NO_VIDEO = "(video {path} not shown: this model takes no video input)"


def sniff_video(head: bytes) -> str | None:
    """파일 머리 → 영상 mime, 아니면 None.

    MP4·MOV 는 첫 상자가 ``ftyp`` — 브랜드 ``qt  `` 면 MOV. WebM·MKV 는 EBML 머리 뒤 DocType 요소(``42 82``)의 값
    ``webm``·``matroska`` (머리 앞쪽에 있다 — 판정에 읽는 머리는 64 바이트)."""
    if head[4:8] == b"ftyp" and len(head) >= 12:
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        i = head.find(b"\x42\x82", 4)
        if i < 0 or i + 3 > len(head):
            return None
        size = head[i + 2] & 0x7F  # 한 바이트 길이 (0x80 | n)
        doctype = head[i + 3 : i + 3 + size]
        if doctype == b"webm":
            return "video/webm"
        if doctype == b"matroska":
            return "video/x-matroska"
    return None


def human_size(n: int) -> str:
    """바이트 수 → ``512 B`` · ``5.3 KB`` · ``4.1 MB`` · ``1.2 GB`` (1024 단위, 소수 한 자리)."""
    if n < 1024:
        return f"{n} B"
    units = ("KB", "MB", "GB")
    value, i = n / 1024, 0
    while value >= 1024 and i < len(units) - 1:
        value, i = value / 1024, i + 1
    return f"{value:.1f} {units[i]}"


def placeholder_line(path: str, size: int) -> str:
    """``content`` 에 남는 자리표시 한 줄 — ``[video: demo.mp4 (4.1 MB)]``."""
    return f"[video: {path} ({human_size(size)})]"


def prepare_for_sending(data: bytes, mime: str) -> tuple[str, bytes]:
    """보내기 전 바이트 — 그대로 (자르지도 줄이지도 않는다; 하니스 상한 없음)."""
    return mime, data


def video_url_part(mime: str, b64: str) -> dict:
    """``video_input: "video_url"`` — 데이터 URI (oMLX 실측)."""
    return {"type": "video_url", "video_url": {"url": f"data:{mime};base64,{b64}"}}


#: 서버가 거절한 영상의 사유 — 참조의 ``blocked`` 에 적혀 ``(video {path} not shown: …)`` 가 된다 (결정 10·11).
REJECTED = "the server rejected it — {message}"


def is_video_rejection(exc: Exception) -> bool:
    """영상 탓 거절인가 — HTTP 400 이고 오류 문장에 ``video`` 가 있다(대소문자 무시, 결정 10). 그 요청에 영상이
    실렸는지는 부르는 쪽이 본다. 그 밖의 400 은 지금처럼 오류다."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return status == 400 and "video" in str(exc).lower()


def server_message(exc: Exception) -> str:
    """거절 본문의 문장 한 줄 — OpenAI 모양 ``{"error": {"message": …}}`` 이면 그 값, 아니면 본문(없으면 예외 글)."""
    text = getattr(getattr(exc, "response", None), "text", "") or ""
    message = ""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        message = str(data["error"].get("message") or "")
    return " ".join((message or text or str(exc)).split())


def file_part(mime: str, b64: str) -> dict:
    """``video_input: "file"`` — LiteLLM 의 Gemini·Vertex 경로(문서 — 살아 있는 서버로 확인하지 않았다)."""
    return {
        "type": "file",
        "file": {"file_data": f"data:{mime};base64,{b64}", "format": mime},
    }


def input_video_part(mime: str, b64: str) -> dict:
    """``video_input: "input_video"`` — llama.cpp 서버 README 의 ``input_video.data``(데이터 URI 머리 없는 base64 원문).
    형식 칸의 이름은 확인하지 못해 보내지 않는다(문서 — 살아 있는 서버로 확인하지 않았다)."""
    return {"type": "input_video", "input_video": {"data": b64}}


#: models.json ``video_input`` 의 값 → 공급자 조각 함수.
VIDEO_PARTS = {
    "video_url": video_url_part,
    "file": file_part,
    "input_video": input_video_part,
}
