"""`wiki_note` — 뒤에 올 일을 위해 메모 하나를 wiki 의 `inbox/` 에 남긴다 (`agent_cli/wiki.py`).

자리와 이름은 하니스가 정한다 — 모델이 경로를 고르지 않으므로 폴더 밖 쓰기 확인이 없다. 문서를 고치는 것은 정리
(`agent-cli wiki tidy`)와 사람이다.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from agent_cli.tools.base import Tool
from agent_cli.tools.result import ToolResult
from agent_cli.wiki import NOTE_MAX, leave_note

NOTED = "Noted. It joins the wiki at the next tidy."
ALREADY_WAITING = "This note is already waiting for the next tidy."


def _session_id(session_dir: Path | None) -> str:
    """메모를 남긴 세션 — 에이전트의 기록은 그 세션 폴더의 ``agents/<키>`` 아래에 있다."""
    if session_dir is None:
        return ""
    if session_dir.parent.name == "agents":
        session_dir = session_dir.parent.parent
    return session_dir.name


class WikiNoteTool(Tool):
    name = "wiki_note"
    group = "Memory"
    #: 노브 `wiki` 로 wiki 를 가리킨 세션에만 (`LoopConfig.wiki`). 실제로 코드를 읽고 고치는 것이 에이전트일 때가 많아
    #: 프로파일의 allowed-tools 와 무관하게 붙는다.
    requires_handler = "wiki"
    force_mount = True
    when_off = "Go on without leaving notes."
    description = (
        "Leave a note for later tasks on this code. Notes are worked into the wiki's "
        "pages, so a note outlives this session. Note what you had to find out and a "
        "later task would have to find out again: a command that works, a trap and "
        "the way around it, where something is decided. One thing per note, with the "
        "file or command it is about. Leave out what the code or its documents "
        "already say, the progress of this task, and passwords or keys."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "The note, written for someone who has not seen this session."
                ),
            },
        },
        "required": ["text"],
    }

    def validate(self, args: dict) -> str | None:
        text = str(args.get("text") or "").strip()
        if not text:
            return "`text` is empty; write the note in it"
        if len(text) > NOTE_MAX:
            return (
                f"a note is at most {NOTE_MAX} characters; this one has {len(text)}. "
                "Keep the one thing a later task needs"
            )
        return None

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        try:
            new = leave_note(
                ctx.wiki, args["text"], session=_session_id(ctx.session_dir)
            )
        except OSError as e:
            return ToolResult(False, error=f"wiki_note failed: {e}")
        return ToolResult(True, output=NOTED if new else ALREADY_WAITING)
