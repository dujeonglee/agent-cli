"""매체 파일을 모델에게 보이는 도구의 한 바탕 (영상 입력 3단계 — `view_image`·`view_video`).

경로 하나 검사 → 민감 경로 게이트 → 파일 머리로 그 도구의 종류인지(`media.KINDS[kind].sniff`) → 종류의 본문 검사
(그림만 — Pillow) → 참조(`media.make_ref`, 보관소에 사본) → 결과 두 줄(자리표시 + ``mime, N bytes — …``)과 매체.
도구마다 다른 것은 종류와 문구(도구 모듈의 상수 — `prompts.inventory` 의 표기 가드가 읽는다)뿐이다.
"""

from __future__ import annotations

from typing import ClassVar

from agent_cli import media as _media
from agent_cli.tools.base import RunContext, Tool, file_name_refusal, in_use_refusal
from agent_cli.tools.result import ToolResult


class ViewMediaTool(Tool):
    """매체를 보는 도구의 바탕 — 하위 클래스가 종류(:attr:`kind`)와 문구를 준다."""

    path_args = ("path",)
    #: ``media.KINDS`` 의 키.
    kind: ClassVar[str] = ""
    #: 그 종류가 아닌 파일의 오류 — ``{path}``.
    not_kind: ClassVar[str] = ""
    #: 경로 하나가 아닌 ``path`` 의 오류 — 구제하지 않고 다시 낼 방법을 말한다(2026-10-28 사용자 결정).
    path_not_one: ClassVar[str] = ""
    #: 결과 둘째 줄의 끝.
    attached: ClassVar[str] = ""

    def touched_paths(self, action_input: dict) -> list[str]:
        p = self.strip_prefix(action_input).get("path")
        return [p] if isinstance(p, str) and p else []

    def summary_arg(self, action_input: dict) -> str:
        p = self.strip_prefix(action_input).get("path", "")
        return p if isinstance(p, str) else ""

    def validate(self, args: dict) -> str | None:
        if not isinstance(args.get("path"), str):
            return self.path_not_one
        return None

    def check_body(self, path: str, head: bytes) -> ToolResult | None:
        """종류의 본문 검사 — 못 쓰는 파일이면 도구 오류, 괜찮으면 None. 기본은 검사 없음."""
        return None

    def _run(self, args: dict, *, ctx: RunContext | None = None) -> ToolResult:
        path = args["path"]
        refusal = file_name_refusal(self.name, path)
        if refusal:
            return ToolResult(False, error=refusal)
        # 민감 경로 게이트 — read_file 과 같은 축(자격증명 사전)만 건다.
        from agent_cli.tools._confine import guard as _path_guard

        denied = _path_guard(
            [path],
            self.name,
            check_workspace=False,
            owner=getattr(ctx, "owner", None) or "main",
            stopped=getattr(ctx, "stopped", None),
        )
        if denied is not None:
            return denied
        try:
            with open(path, "rb") as f:
                head = f.read(_media.SNIFF_HEAD)
        except OSError as e:
            return ToolResult(
                False,
                error=in_use_refusal(self.name, path, e) or f"{self.name} failed: {e}",
            )
        if _media.KINDS[self.kind].sniff(head) is None:
            hint = ""
            if ctx is None or "read_file" in ctx.tools_available:
                hint = " — read text files with `read_file`"
            return ToolResult(False, error=self.not_kind.format(path=path) + hint)
        # 본문 검사 — 보관소(`make_ref`)에 못 쓰는 파일을 남기지 않도록 그 전에.
        bad = self.check_body(path, head)
        if bad is not None:
            return bad
        try:
            ref = _media.make_ref(path)
        except (ValueError, OSError) as e:
            return ToolResult(
                False,
                error=in_use_refusal(self.name, path, e) or f"{self.name} failed: {e}",
            )
        return ToolResult(
            True,
            output=f"{ref.placeholder}\n{ref.mime}, {ref.bytes:,} bytes — {self.attached}",
            media=[ref.to_dict()],
        )
