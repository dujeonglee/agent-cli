"""``view_image`` — 이미지 파일을 모델에게 보인다 (v10.77.0, docs/vision/DESIGN.md §12).

v10.59.0 부터 ``read_file`` 의 한 분기였던 것을 도구로 뺐다. 텍스트와 이미지는
결과의 모양(해시라인 대 이미지 조각)도, 컨텍스트 비용도 다르다. 이미지는 붙은
결과 레코드와 운명을 같이한다 — 압축이 그 레코드를 내보낼 때만 사라지고(대화
중간이 바뀌지 않아 KV 캐시가 깨지지 않는다), 하니스가 따로 빼지 않는다.

모델이 습관대로 ``read_file`` 로 이미지를 열면 도구를 바꾸는 층
(``agent_cli/loop/reroute.py``)이 이 도구의 호출로 바꾼다. 흐름은 `view_video` 와 한 바탕
(:class:`~agent_cli.tools.view_media.ViewMediaTool`, 영상 입력 3단계) — 여기는 문구와 그림의 본문 검사뿐이다.
"""

from __future__ import annotations

from typing import ClassVar

from agent_cli import images as _images
from agent_cli.tools.base import in_use_refusal
from agent_cli.tools.result import ToolResult
from agent_cli.tools.view_media import ViewMediaTool

#: 목록 등 문자열이 아닌 ``path`` 의 오류 — 구제하지 않고 다시 낼 방법을 말한다
#: (관측되면 그때 구제, 2026-10-28 사용자 결정).
#: 본문을 풀 수 없는 그림 (v10.113.0, Pillow 가 있을 때만 — docs/vision/DESIGN.md §13).
#: 헤더는 정상인데 본문이 잘린 PNG 가 서버 400 으로 런을 끝냈다.
UNDECODABLE = (
    "view_image: {path} is a {kind} whose image data cannot be decoded ({why}) — "
    f"{_images.UNDECODABLE_HINT}"
)
_KIND = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/gif": "GIF",
    "image/webp": "WebP",
}

PATH_NOT_ONE = (
    "view_image: path must be one file path; to view several images, "
    "call `view_image` once per image"
)


class ViewImageTool(ViewMediaTool):
    name = "view_image"
    group = "Files"
    kind = "image"
    description = (
        "Show an image file to you. A PNG, JPEG, GIF or WebP file is attached to this "
        "result as an image and stays in your context like any other result; read text "
        "files with `read_file`."
    )
    not_kind = "view_image: {path} is not a PNG, JPEG, GIF or WebP image"
    path_not_one = PATH_NOT_ONE
    attached = "the image is attached to this result."
    # 못 보는 모델(`supports_vision: false`)이면 광고하지 않는다 — 판정은
    # 루프가 바인딩의 능력에서 한다(`loop/core.py` 의 ``vision`` 자원).
    requires_handler = "vision"
    parameters: ClassVar[dict] = {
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

    def check_body(self, path: str, head: bytes) -> ToolResult | None:
        """본문까지 풀어 본다(Pillow 가 있을 때만, v10.113.0) — 헤더는 정상인데 본문이 잘린 PNG 가 서버 400 으로
        런을 끝냈다."""
        if not _images.has_pillow():
            return None
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            return ToolResult(
                False,
                error=in_use_refusal("view_image", path, e)
                or f"view_image failed: {e}",
            )
        why = _images.decode_check(data)
        if not why:
            return None
        kind = _KIND.get(_images.sniff_image(head) or "", "image")
        return ToolResult(
            False, error=UNDECODABLE.format(path=path, kind=kind, why=why)
        )
