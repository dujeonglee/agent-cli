"""이미지 입력 (vision, v10.59.0 — docs/vision/DESIGN.md) — 그림 종류에 고유한 것.

참조·보관소·올리기·공급자 경계 펼치기는 종류와 무관한 공용 코드라 :mod:`agent_cli.media` 에
있고, 그림 줄(``media.KINDS["image"]``)이 여기의 함수를 가리킨다 — 형식 판정(매직 바이트),
헤더에서 크기 읽기, 자리표시 ``[image: path (W×H)]``, 픽셀 기준 토큰, 보내기 전 축소
(Pillow 선택), 손상본 판정, 공급자 조각 모양, 능력 프로브 그림.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

#: 토큰 추정 — 픽셀 수 / 이 값. Qwen3.6(omlx) 실측 ≈ 1K px/token
#: (480×240 ≈ 130, 1280×720 ≈ 890, 1920×1080 ≈ 2,050). Anthropic 공식은
#: ≈ 750 — 차이는 서버 실측 재조정(``reconcile_actual_tokens``)이 흡수한다.
IMAGE_PX_PER_TOKEN = 1000
#: 보내기 전 긴 변 상한 기본값 — 넘으면 Pillow 로 축소 (Anthropic 권장 ≤1568,
#: OpenAI 고해상도 2048). 실측(§1: 1280×720 에서 60px 글자 오독) 뒤 조정.
IMAGE_MAX_EDGE_DEFAULT = 2048
#: 인코딩 뒤 바이트 상한 (Anthropic 한도 5MB) — 넘으면 JPEG 로 다시 인코딩.
IMAGE_MAX_BYTES = 5_000_000
#: browser `screenshot` 모드가 PNG 를 두는 자리 (v10.61.0).
SCREENSHOT_DIR = ".agent-cli/tmp/screenshots"
#: MCP 도구가 돌려준 이미지 조각을 파일로 두는 자리 (v10.61.0).
MCP_IMAGE_DIR = ".agent-cli/tmp/mcp"
#: mime → 파일 확장자 (저장 이름용).
IMAGE_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}

_PLACEHOLDER_PREFIX = "[image: "
#: 도구 결과 하나의 상한을 그림이 넘을 때의 줄 (``media.KINDS["image"].over_cap_line``) — ``{n}``·``{cap}``.
OVER_CAP_LINE = (
    "[image not attached: ~{n:,} tokens exceeds the {cap:,}-token per-result cap — "
    "downscale it (e.g. with a script) and view the smaller file]"
)
#: 설명 지침 (영상 입력 4단계, 측정 `exp.py` 의 그림 지침 그대로) — 그림 하나만 실은 따로 호출의 끝 메시지.
DESCRIBE_INSTRUCTION = (
    "Write a description of the image above for later reference: it will be replaced "
    "by this description in later turns. Copy every visible text, number and name "
    "exactly. Up to 200 words."
)
#: 그림을 못 보는 모델에 남기는 줄 (그림 종류의 ``unseen_line``) — 한 메시지에 한 번.
NOT_SHOWN_TEXT_MODEL = (
    "(image not shown: this model cannot view images — describe it another way, "
    "e.g. run a script that reads the file)"
)


def image_max_edge() -> int:
    """``AGENT_CLI_IMAGE_MAX_EDGE`` — 보내기 전 긴 변 상한 (0 = 축소 없음)."""
    return _env_int("AGENT_CLI_IMAGE_MAX_EDGE", IMAGE_MAX_EDGE_DEFAULT)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def sniff_image(head: bytes) -> str | None:
    """앞 바이트로 이미지 형식 판정 — 공급자가 받는 넷만. 아니면 None."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def sniff_file(path: Path) -> str | None:
    """파일의 이미지 형식 — 못 읽거나 이미지가 아니면 None."""
    try:
        with open(path, "rb") as f:
            return sniff_image(f.read(16))
    except OSError:
        return None


def placeholder_line(path: str, width: int, height: int) -> str:
    """``content`` 에 남는 자리표시 한 줄 (그림 종류의 ``placeholder``)."""
    return f"{_PLACEHOLDER_PREFIX}{path} ({width}×{height})]"


def pixel_tokens(width: int, height: int) -> int:
    """픽셀 기준 추정 토큰 (``IMAGE_PX_PER_TOKEN``)."""
    return max(1, (width * height) // IMAGE_PX_PER_TOKEN)


def measure(data: bytes) -> tuple[int, int]:
    """참조에 적을 ``(가로, 세로)`` (그림 종류의 ``measure``) — 헤더가 깨졌으면 ``ValueError``."""
    size = image_size(data)
    if size is None:
        raise ValueError("image header is damaged (no size)")
    return size


def is_placeholder_line(line: str) -> bool:
    return line.startswith(_PLACEHOLDER_PREFIX)


def mentions_image(messages: list[dict]) -> bool:
    """메시지 글 어딘가에 자리표시가 있나 — 요약기 입력처럼 레코드가 한 줄
    글(``[view_image] → [image: …]``)로 풀린 뒤에도 판정한다."""
    return any(
        _PLACEHOLDER_PREFIX in m.get("content", "")
        for m in messages
        if isinstance(m.get("content"), str)
    )


def image_size(data: bytes) -> tuple[int, int] | None:
    """헤더만 읽어 ``(가로, 세로)`` — PNG·GIF·JPEG·WebP, 표준 라이브러리만 (v10.61.1).

    Pillow 를 필수에서 뺀 자리: 사내 미러에 Pillow 가 없는 배포가 있었다. 크기는
    토큰 추정·자리표시·썸네일 표시의 재료라 **의존성 0** 으로 둔다. 알 수 없으면
    None(호출자가 손상 파일로 처리).
    """
    import struct

    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return (w, h) if w and h else None
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        w, h = struct.unpack("<HH", data[6:10])
        return (w, h) if w and h else None
    if data[:2] == b"\xff\xd8":
        # SOFn 마커(C0..CF, DHT C4·JPG C8·DAC CC 제외)까지 세그먼트를 건너뛴다.
        i = 2
        n = len(data)
        while i + 4 <= n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xFF, 0x01) or 0xD0 <= marker <= 0xD8:
                i += 1 if marker == 0xFF else 2
                continue
            seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                if i + 9 <= n:
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return (w, h) if w and h else None
                return None
            if marker == 0xD9 or marker == 0xDA:  # EOI / SOS — SOF 가 없었다
                return None
            i += 2 + seg_len
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8 ":
            w, h = struct.unpack("<HH", data[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
        if chunk == b"VP8L" and len(data) >= 25:
            b = data[21:25]
            w = ((b[1] & 0x3F) << 8 | b[0]) + 1
            h = ((b[3] & 0x0F) << 10 | b[2] << 2 | (b[1] & 0xC0) >> 6) + 1
            return (w, h)
        if chunk == b"VP8X":
            w = int.from_bytes(data[24:27], "little") + 1
            h = int.from_bytes(data[27:30], "little") + 1
            return (w, h)
        return None
    return None


def has_pillow() -> bool:
    """축소·재인코딩에 쓰는 선택 의존성 Pillow 가 있는가 (``agent-cli[image]``)."""
    import importlib.util

    return importlib.util.find_spec("PIL") is not None


# ── 디코딩 불가 이미지 (v10.113.0, docs/vision/DESIGN.md §13) ─────────────
#
# 모델이 손수 만든 PNG(zlib·struct 로 직접 씀)가 헤더는 멀쩡하고 본문(IDAT)만
# 잘린 채 오면, 매직 바이트·헤더 크기만 보는 검사는 통과하고 서버가 400 "image_url
# does not contain a decodable image" 로 요청 전체를 거절해 런이 죽었다(벤치 40회 중
# 3회). Pillow 의 ``verify()`` 는 그 두 실물을 통과시켰다 — 본문까지 푸는 것은
# ``load()`` 뿐이다.

#: 손상 이미지 사유 뒤에 붙는 고칠 길 — 모델이 다시 만들 수 있다.
UNDECODABLE_HINT = "the file is damaged or incomplete; regenerate it"
#: 서버가 디코딩하지 못해 막은 그림의 사유 (F3 — 어느 그림인지 서버는 말하지 않는다;
#: 마지막 성공 요청에 없던 그림을 막는다).
SERVER_UNDECODABLE = f"the server could not decode it — {UNDECODABLE_HINT}"


def decode_check(data: bytes) -> str | None:
    """이미지 본문을 실제로 풀어 본다 — 못 풀면 Pillow 오류 한 줄, 풀리면 None.

    Pillow 가 없으면 None(검사 못 함 — 헤더 검사만 한 종전과 같다). ``verify()`` 가
    아니라 ``load()`` 다: 헤더가 정상이고 IDAT 가 잘린 PNG 는 ``verify()`` 를
    통과한다(§13 실측)."""
    if not has_pillow():
        return None
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
    except Exception as e:  # 손상·잘림·모르는 압축 — 무엇이든 "못 푼다"
        return (str(e).strip().splitlines() or [type(e).__name__])[0]
    return None


def is_undecodable_image_error(exc: Exception) -> bool:
    """서버가 그림을 디코딩하지 못해 요청을 거절했는가 (OpenAI 호환 경로, omlx 실측).

    ``context.overflow.classify_overflow`` 와 같은 꼴 — **HTTP 400 상태 코드가 게이트**
    이고 그 위에서 본문에 ``image_url`` 과 ``decodable`` 이 함께 있을 때만 참. 문구만
    보고 판정하지 않는다(다른 오류를 그림 탓으로 돌려 그림을 막으면 안 된다).
    Anthropic 공급자의 같은 오류 문구는 모른다 — 지어내지 않는다."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status != 400:
        return False
    text = str(exc).lower()
    return "image_url" in text and "decodable" in text


# ── 살아 있는 수 상한 — 삭제 ─────────────────────────────────────
#
# 살아 있는 이미지 수 상한(v10.59.0 ``keep_recent``·``AGENT_CLI_IMAGE_KEEP``)은
# v10.77.0 에서 지웠다 — 대화 중간의 참조를 떼면 그 뒤 전체를 다시 prefill
# 하고(KV 캐시), 말없이 빠진 그림을 모델이 다시 읽는 고리를 만들었다(GLM
# financial: 11장 → 같은 그림 다시 읽기 25회). 이미지는 붙은 레코드와 함께
# 압축이 내보낼 때만 사라지고, 그때 요약기도 그 그림을 본다
# (``strip_images`` 도 v10.77.0 에서 삭제; docs/vision/DESIGN.md §12).


#: Pillow 없이 바이트 상한을 넘었을 때 공급자 경계가 적는 사유 (v10.61.1).
_TOO_LARGE_NO_PILLOW = (
    "too large ({size:,} bytes > {cap:,}) — downscale it first; "
    "`pip install pillow` (agent-cli[image]) enables automatic downscaling"
)


class ImageTooLarge(ValueError):
    """Pillow 가 없어 축소하지 못한 채 바이트 상한을 넘은 이미지."""


def _encode_bytes(data: bytes, mime: str) -> tuple[str, bytes]:
    """긴 변 상한·바이트 상한에 맞춘 ``(mime, bytes)``.

    Pillow 가 있으면 축소·재인코딩한다. 없으면(선택 의존성, v10.61.1) 원본을 그대로
    돌려준다 — 실측(§8.1)에서 축소는 정확도를 올리지 않고 토큰만 아끼므로 기능은
    온전하다. 다만 바이트 상한(5MB)은 공급자 한도라 넘으면 :class:`ImageTooLarge`.
    """
    max_edge = image_max_edge()
    if not has_pillow():
        if len(data) > IMAGE_MAX_BYTES:
            raise ImageTooLarge(
                _TOO_LARGE_NO_PILLOW.format(size=len(data), cap=IMAGE_MAX_BYTES)
            )
        return mime, data
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        # 크기와 무관하게 언제나 본문을 푼다 (v10.113.0) — 종전엔 축소할 때만 load()
        # 해서, 작은 손상 PNG 가 원본 그대로 조각이 되어 서버가 요청을 400 으로
        # 거절했다. 실패는 `encode` 가 사유 줄로 바꾼다. 비용은 파일당 한 번
        # (`_encode_cache`).
        im.load()
        w, h = im.size
        if (max_edge and max(w, h) > max_edge) or len(data) > IMAGE_MAX_BYTES:
            if max_edge and max(w, h) > max_edge:
                im.thumbnail((max_edge, max_edge))
            out_mime = "image/jpeg" if mime == "image/jpeg" else "image/png"
            buf = io.BytesIO()
            if out_mime == "image/jpeg":
                im.convert("RGB").save(buf, format="JPEG", quality=90)
            else:
                im.save(buf, format="PNG")
            data, mime = buf.getvalue(), out_mime
            if len(data) > IMAGE_MAX_BYTES and mime != "image/jpeg":
                buf = io.BytesIO()
                im.convert("RGB").save(buf, format="JPEG", quality=85)
                data, mime = buf.getvalue(), "image/jpeg"
    return mime, data


def prepare_for_sending(data: bytes, mime: str) -> tuple[str, bytes]:
    """보내기 전 바이트 (그림 종류의 ``prepare``) — :func:`_encode_bytes` 의 실패를
    모델에게 갈 사유 문장의 ``ValueError`` 로: 바이트 상한(:class:`ImageTooLarge` 그대로),
    Pillow 가 못 여는·못 푸는 손상본(``cannot encode (…) — …``, v10.113.0)."""
    try:
        return _encode_bytes(data, mime)
    except ImageTooLarge:
        raise
    except Exception as e:
        why = (str(e).strip().splitlines() or [type(e).__name__])[0]
        raise ValueError(f"cannot encode ({why}) — {UNDECODABLE_HINT}") from None


def openai_part(mime: str, b64: str) -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}


def anthropic_part(mime: str, b64: str) -> dict:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": mime, "data": b64},
    }


# ── 능력 프로브용 이미지 ───────────────────────────────────────────

PROBE_LEFT, PROBE_RIGHT = "green", "blue"
PROBE_QUESTION = (
    "This image has two solid colored halves. Which color is on the left and "
    "which on the right? Answer with the two color words only."
)


#: 왼쪽 green(0,160,0)·오른쪽 blue(0,0,255) 128×64 PNG (174 바이트) — Pillow 로 한 번
#: 만들어 박아 둔 상수 (v10.61.1, 프로브에 의존성이 없도록). 테스트가 색을 검증한다.
_PROBE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAIAAAABACAIAAABdtOgoAAAAdUlEQVR42u3RAQ0AMAgEsWdKkYZTpoOkp+CS"
    "Via36z29/yIAAAQAgAAAEAAAAgBAAAAIAAABACAAAAQAgAAAEAAAAgBAAAAIAAABACAAAAQAgAAAEAAAAgBA"
    "AAAIAAABACAAAAQAgAAAEAAAAgBAAAAIAADlA5BcAn/CldiJAAAAAElFTkSuQmCC"
)


def probe_image() -> tuple[str, str]:
    """``(mime, base64)`` — 왼쪽 green·오른쪽 blue 128×64 PNG.

    "이미지를 받는가" 가 아니라 "실제로 보는가" 를 묻는다: omlx 처럼 조각을
    조용히 버리는 서버에서 1×1 프로브는 거짓 양성이다(§9.5). 두 색을 순서대로
    맞혀야 하므로 텍스트 모델의 추측으로는 통과하기 어렵다.
    """
    return "image/png", _PROBE_PNG_B64


def probe_answer_ok(answer: str) -> bool:
    """프로브 답이 두 색을 **그 순서로** 담는가."""
    a = (answer or "").lower()
    i, j = a.find(PROBE_LEFT), a.find(PROBE_RIGHT)
    return i >= 0 and j >= 0 and i < j
