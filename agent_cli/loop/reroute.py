"""도구를 바꾸는 층 (v10.77.0, docs/vision/DESIGN.md §12.2).

모델이 부른 도구를 결과가 **똑같다고 보장될 때만** 다른 도구의 호출로 바꾼다.
바뀐 호출이 history 레코드와 컨텍스트에 그대로 남고(모델이 이후 턴에 보는 자기
기록이 곧 올바른 도구의 예시가 된다), 원래 호출은 ``Op.rewritten_from`` 에만
남는다 — 레코드의 ``rewritten_from`` 은 모델에게 그리지 않는다. 결과에 알림 줄은
붙이지 않는다.

도구에서 도구로 바꾸는 것만 다룬다. 인자 모양 구제는 각 도구 안에 둔다 —
섞으면 이 층이 무엇이든 받아 주는 곳이 된다.
"""

from __future__ import annotations

from agent_cli import media as _media
from agent_cli.tools.base import file_name_refusal


def _read_file_media(op, tools: frozenset[str]) -> str | None:
    """read_file(매체 파일) → 그 종류의 보는 도구(`view_image`·`view_video`) — 종류 표(`media.KINDS`)를 한 번 돈다
    (영상 입력 3단계 — 종전엔 그림 규칙 하나). 판정은 파일 머리(`media.sniff`). 그 도구가 그 루프에 없으면(못 보는
    모델) 바꾸지 않는다 — read_file 이 텍스트 아님 한 줄로 끝난다. 줄 범위·search·stat 은 매체에 뜻이 없어 버린다 —
    바뀐 호출이 그 도구의 스키마에 맞아야 한다(원래 인자는 rewritten_from 에). 적용한 규칙 이름을 돌려준다."""
    if op.action != "read_file":
        return None
    ai = op.action_input
    path = ai.get("path") if isinstance(ai, dict) else None
    if not isinstance(path, str) or not path:
        return None
    # read_file 이 거절할 이름(Windows 의 ``CON`` 등)은 열지 않는다 — 열면 콘솔 입력을 기다려 도구에 닿기 전에 런이
    # 멈춘다(3-9 VM). 거절은 도구가 같은 판정(`file_name_refusal`)으로 한다.
    if file_name_refusal("read_file", path):
        return None
    try:
        with open(path, "rb") as f:
            mime = _media.sniff(f.read(_media.SNIFF_HEAD))
    except OSError:
        return None
    if mime is None:
        return None
    viewer = f"view_{mime.split('/', 1)[0]}"
    if viewer not in tools:
        return None
    op.rewritten_from = {"action": op.action, "action_input": dict(ai)}
    op.action = viewer
    op.action_input = {"path": path}
    return f"read_file>{viewer}"


def reroute(ops, tools) -> list[str]:
    """``ops`` 를 제자리에서 바꾸고 적용한 규칙 이름을 op 마다 돌려준다
    (``turns.jsonl`` 의 primitives — "설명이 먹히는가" 의 계수)."""
    available = frozenset(tools)
    applied: list[str] = []
    for op in ops:
        name = _read_file_media(op, available)
        if name:
            applied.append(f"reroute:{name}")
    return applied
