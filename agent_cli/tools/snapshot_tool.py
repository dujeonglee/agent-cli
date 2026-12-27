"""``snapshot`` tool — restore a file from the workspace git snapshots (docs/snapshot/DESIGN.md).

The snapshots themselves are taken by the built-in hook
(``hooks/builtin/10_snapshot.py``) — at session start and just before every
call of ``snapshot.MUTATING_TOOLS`` (shell / edit_file / write_file).
This tool is the model's way back: one call, no PATH or git knowledge needed.
It is native like ``monitor`` and ``schedule`` (the store lives in this
process — ``snapshot.get_snapshot``).

A CLI (``agent-cli snapshot …``) existed briefly in the same release and was
removed before shipping: telling the model to shell out to our own binary
depended on PATH and duplicated this tool.

Modes:
- ``restore`` — ``path`` (+ optional ``at`` commit). Without ``at`` the most
  recent snapshot whose content differs from what is on disk now — so a damaged
  state that got committed at the next checkpoint does not shadow the good one.
  The result names the last snapshot where the path was still intact and the
  first where it had changed (v10.80.0, docs/snapshot/DESIGN.md §6).
- ``list`` — the snapshots (newest first); with ``path`` only those that
  changed that path (v10.80.0 — the argument used to be accepted and ignored).

Paths may be absolute when inside the working directory (the model copies
``/app/…`` from task text; v10.80.0 — before that every absolute path failed
with "no snapshot holds a different version", 52 of 59 failures in the bench).
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from agent_cli.snapshot import MUTATING_TOOLS_PHRASE
from agent_cli.tools import _confine
from agent_cli.tools.base import Tool
from agent_cli.tools.result import ToolResult

MODES = ("restore", "list")


class SnapshotTool(Tool):
    name = "snapshot"
    group = "Files"
    path_args = ("path",)
    #: 지연 (v10.110.0, docs/tool-help/DESIGN.md D1) — 프롬프트엔 이 한 줄과 인자 뼈대,
    #: 전문은 `tool_help`.
    deferred = True
    summary = "Bring back a file that a `shell`, `edit_file` or `write_file` call damaged or deleted."
    #: 세션 저장소(`loop.ports.snapshot_resource`)가 없으면 — git 없음·`AGENT_CLI_SNAPSHOT=0`·
    #: init 실패 — tools_list 에서 벗겨져 프롬프트에 나오지 않는다 (없는 기능을 약속하지 않는다).
    requires_handler = "snapshot"
    description = (
        "Restore a file from the workspace snapshots the harness takes automatically "
        f"(at session start, and before a {MUTATING_TOOLS_PHRASE} call — at most once "
        "per the interval stated in `## Workspace snapshot`). "
        'Use it when an input file got damaged or disappeared: `mode` "restore" with '
        "the file `path` brings back the most recent snapshot whose content differs "
        "from what is on disk now and tells you which call changed it (optional `at` "
        'picks a specific snapshot). `mode` "list" shows the snapshots, newest first; '
        "with `path`, only the snapshots that changed that path."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": list(MODES),
                "description": '"restore" | "list"',
            },
            "path": {
                "type": "string",
                "minLength": 1,
                "description": (
                    '"restore": file or directory to bring back; "list": show only '
                    "the snapshots that changed it. Relative to the working "
                    "directory, or absolute inside it."
                ),
            },
            "at": {
                "type": "string",
                "description": (
                    '"restore": a snapshot id from "list" (default: most recent '
                    "differing one)"
                ),
            },
        },
        "required": ["mode"],
    }

    def validate(self, args: dict) -> str | None:
        mode = str(args.get("mode", "")).strip()
        if mode not in MODES:
            return f"snapshot: mode must be one of {', '.join(MODES)}"
        if mode == "restore" and not str(args.get("path", "")).strip():
            return "snapshot: restore requires `path`"
        return None

    def summary_arg(self, action_input: dict) -> str:
        mode = str(action_input.get("mode", ""))
        path = str(action_input.get("path", "") or "")
        return f"{mode} {path}".strip()

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        from agent_cli.snapshot import get_snapshot

        store = get_snapshot(Path.cwd())
        if store is None or not store.enabled:
            why = (
                store.reason
                if store is not None
                else "no snapshot store for this workspace"
            )
            return ToolResult(False, error=f"snapshot: not available — {why}")
        mode = str(args.get("mode", "")).strip()
        path = str(args.get("path", "")).strip()
        if path:
            rel, err = store.relative(path)
            if rel is None:
                return ToolResult(False, error=f"snapshot: {err}")
            # 그 파일의 기록을 보이고(list) 되돌려 쓴다(restore) — 읽기는 `read_file`, 쓰기는 `write_file` 과 같은 문.
            # 경로는 위에서 작업 폴더 안으로 정해졌으니 실제로 걸리는 것은 민감 경로 사전이다(같은 함수·같은 문장)
            denied = _confine.guard(
                [path],
                "snapshot",
                check_workspace=mode == "restore",
                owner=getattr(ctx, "owner", None) or "main",
                stopped=getattr(ctx, "stopped", None),
            )
            if denied is not None:
                return denied
        if mode == "list":
            if path:
                rows = store.log(path=rel)
                if not rows:
                    return ToolResult(True, output=f"No snapshot contains {rel!r}.")
                head = f"Snapshots that changed {rel} (newest first):"
            else:
                rows = store.log()  # 시작 커밋은 항상 있다 — 빈 목록은 없다
                head = "Snapshots (newest first):"
            return ToolResult(
                True,
                output=head + "\n" + "\n".join(f"- {sha}  {msg}" for sha, msg in rows),
            )
        at = (str(args.get("at", "")).strip() or None) if args.get("at") else None
        ok, msg = store.restore(path, at=at)
        return (
            ToolResult(ok, output=msg)
            if ok
            else ToolResult(False, error=f"snapshot: {msg}")
        )
