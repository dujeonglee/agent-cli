"""``view_video`` — 영상 파일을 모델에게 보인다 (영상 입력 3단계, docs/vision/DESIGN.md §17).

`view_image` 와 한 바탕(:class:`~agent_cli.tools.view_media.ViewMediaTool`) — 여기는 문구뿐이다. 영상은 원본 그대로
붙고(하니스는 프레임을 뽑지 않는다), 붙은 결과 레코드와 운명을 같이한다(압축이 내보낼 때만 사라진다). 영상을 받는
모델(models.json ``video_input``)에만 광고한다 — 영상에는 "모름" 이 없다(탐지하지 않는다). 모델이 ``read_file`` 로
영상을 열면 도구를 바꾸는 층(``agent_cli/loop/reroute.py``)이 이 도구의 호출로 바꾼다.
"""

from __future__ import annotations

from typing import ClassVar

from agent_cli.tools.view_media import ViewMediaTool

#: 목록 등 문자열이 아닌 ``path`` 의 오류 — 구제하지 않고 다시 낼 방법을 말한다.
PATH_NOT_ONE = (
    "view_video: path must be one file path; to view several videos, "
    "call `view_video` once per video"
)


class ViewVideoTool(ViewMediaTool):
    name = "view_video"
    group = "Files"
    kind = "video"
    description = (
        "Show a video file to you. An MP4, MOV, WebM or MKV file is attached to this "
        "result as a video and stays in your context like any other result; read text "
        "files with `read_file`."
    )
    not_kind = "view_video: {path} is not an MP4, MOV, WebM or MKV video"
    path_not_one = PATH_NOT_ONE
    attached = "the video is attached to this result."
    # 영상을 받는 모델(`video_input` 이 있고 공급자가 영상 조각을 가진다)에만 — `loop/core.py` 의 ``video`` 자원.
    requires_handler = "video"
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "minLength": 1,
                "description": "Video file path.",
            },
        },
        "required": ["path"],
    }
