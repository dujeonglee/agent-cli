"""Read file tool with hashline formatting.

Hashline system: each line is tagged as LINE#HASH:content for precise editing.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path
from typing import ClassVar

from agent_cli import osdep
from agent_cli.tools.base import (
    RunContext,
    Tool,
    file_name_refusal,
    in_use_refusal,
    not_utf8_refusal,
)
from agent_cli.tools.result import ToolResult

# Hashline constants: 16-char alphabet for CRC32-to-2-char hash encoding
_NIBBLE = "ZPMQVRWSNKTXJBYH"
# Lookup table: maps byte 0-255 to 2-char hash tag (e.g. "VR", "KT")
_DICT = [f"{_NIBBLE[i >> 4]}{_NIBBLE[i & 0x0F]}" for i in range(256)]
_RE_SIGNIFICANT = re.compile(r"[\w\d]", re.UNICODE)


def compute_line_hash(idx: int, line: str) -> str:
    """Return a 2-char hash tag for *line* at 1-based *idx*."""
    line = line.rstrip("\r\n").rstrip()
    seed = 0 if _RE_SIGNIFICANT.search(line) else idx
    data = line.encode("utf-8")
    h = zlib.crc32(data, seed) & 0xFF
    return _DICT[h]


def format_hashlines(text: str) -> str:
    """Format file content with hashline tags: LINE#HASH:content"""
    lines = text.split("\n")
    out = []
    for i, line in enumerate(lines, 1):
        tag = compute_line_hash(i, line)
        out.append(f"{i}#{tag}:{line}")
    return "\n".join(out)


def _parse_ref(ref: str) -> tuple[int, str]:
    """Parse a hashline ref like '5#VR' -> (5, 'VR').

    Contract: always raises ``RuntimeError`` on bad input — never lets
    a ``TypeError`` from ``re.match`` propagate. Callers catch
    ``RuntimeError`` and translate it into a ToolResult error so the
    LLM sees a clean Observation it can retry from. Without this guard
    a malformed payload (e.g. ``pos: 5`` instead of ``pos: "5#VR"``)
    would crash the worker thread inside ``re.py`` instead.
    """
    if not isinstance(ref, str):
        # Contract (see docstring): bad input always surfaces as RuntimeError,
        # which callers catch and translate — not TypeError.
        raise RuntimeError(  # noqa: TRY004
            f'Invalid hashline ref: "{ref}" (expected string, got '
            f"{type(ref).__name__}). Expected format: LINE#HASH "
            f'(e.g. "5#VR"). Re-read the file with `read_file` to get '
            f"fresh hashline tags."
        )
    # ``LINE#HASH:text`` is a whole read_file line pasted as the ref
    # (Qwen3.6-35B, Harbor financial-document-processor: ``pos:
    # "67#YB:def extract_total(text):"`` twice). The tag before the colon
    # is exactly the ref the model meant and the text after it carries no
    # extra meaning, so accept it — rejecting it only cost the model a
    # retry it then gave up on (8/8 edit_file failures → full rewrite).
    # Only a single pasted line qualifies: a multi-line paste is
    # ambiguous about which line the ref points at and still errors.
    m = re.match(r"^(\d+)#([A-Z]{2})(?::[^\n]*)?$", ref)
    if not m:
        raise RuntimeError(
            f'Invalid hashline ref: "{ref}". Expected format: LINE#HASH '
            f'(e.g. "5#VR") — the tag at the start of a `read_file` line.'
        )
    return int(m.group(1)), m.group(2)


def _verify_ref(lines: list[str], ref: str) -> int:
    """Verify a hashline ref against actual content. Return 0-based index."""
    line_num, expected_hash = _parse_ref(ref)
    if line_num < 1 or line_num > len(lines):
        raise RuntimeError(
            f"Line {line_num} out of range (file has {len(lines)} lines)"
        )
    actual_hash = compute_line_hash(line_num, lines[line_num - 1])
    if actual_hash != expected_hash:
        raise RuntimeError(
            f"Hash mismatch at line {line_num}: expected {expected_hash}, "
            f"got {actual_hash}. The file may have changed. "
            f"Re-read the file to get current hashline tags."
        )
    return line_num - 1  # 0-based


_STAT_HEAD_LINES = 20  # lines shown alongside metadata in stat mode
_DEFAULT_SEARCH_CONTEXT = 5  # lines before/after each match


def format_hashlines_range(all_lines: list[str], start_idx: int, end_idx: int) -> str:
    """Format ``all_lines[start_idx:end_idx]`` with hashline tags.

    Companion to the full-text :func:`format_hashlines`; takes a pre-split
    line list and a 0-based half-open range so callers that already have
    line counts (partial reads, search context windows, structural fetches)
    do not pay the cost of re-splitting the file.

    Public API: also imported by :mod:`agent_cli.tools.code_index` so
    that ``code_index`` fetch output uses the same hashline format —
    callers can pipe a fetched body straight into ``edit_file`` without
    re-reading the file. Keep the signature stable.
    """
    out = []
    for i, line in enumerate(all_lines[start_idx:end_idx], start_idx + 1):
        tag = compute_line_hash(i, line)
        out.append(f"{i}#{tag}:{line}")
    return "\n".join(out)


def _full_read_est_tokens(text: str, total: int) -> int:
    """Estimate the token count of a FULL hashline read without building it.

    A full read returns ``format_hashlines(text)`` — each line gains an
    ``N#HH:`` prefix (the 1-based number's digits + ``#`` + 2 hash chars +
    ``:`` = ``len(str(i)) + 4`` chars) and lines are ``\\n``-joined. Rather
    than format the whole (large) file just to size it, approximate with an
    upper bound on the per-line number width (``len(str(total))``), so the
    estimate errs slightly HIGH — the stat hint would rather warn a touch
    early than bait a full read that then gets capped. Mirrors the loop's
    ``estimate_tokens`` (chars / 4)."""
    est_chars = len(text) + total * (4 + len(str(total)))
    return est_chars // 4


def _stat(
    path: str,
    text: str,
    all_lines: list[str],
    *,
    oversized_cap: int = 0,
    tools_available: frozenset[str] = frozenset(),
) -> ToolResult:
    """Return file metadata + first N lines + follow-up guidance.

    stat is a metadata query (like Unix `stat`), not a read — the caller
    is expected to pick one of the real read modes (full /
    line_start+line_end / search) as a follow-up. When ``oversized_cap`` is
    set and a full read would exceed it, the follow-up guidance is
    cap-aware: it drops the "full read" option (which the loop would only
    cap and drop) and leads with a slice / search / delegate fan-out, so the
    model never spends a round trip on a read that cannot land.
    """
    total = len(all_lines)
    size_bytes = len(text.encode("utf-8"))
    size_label = (
        f"{size_bytes:,} bytes"
        if size_bytes < 10_000
        else f"{size_bytes / 1024:.1f} KB"
    )

    head_end = min(_STAT_HEAD_LINES, total)
    head = format_hashlines_range(all_lines, 0, head_end)

    est_tokens = _full_read_est_tokens(text, total)
    if oversized_cap > 0 and est_tokens > oversized_cap:
        fan = ""
        if "agent" in tools_available:
            fan = (
                "\n  To analyse the whole file, split its lines into contiguous "
                'sections and make one `agent` call with mode "run" per section in '
                "the same turn (they run concurrently), each returning a short "
                "summary; then merge them."
            )
        hint = (
            f"\n\n[File has {total:,} lines (~{est_tokens:,} tokens). This is "
            f"metadata and the first {head_end} lines only — the file is not read "
            f"yet. A whole-file read would exceed the context cap "
            f"({oversized_cap:,} tokens) and not be delivered, so read a range with "
            f"line_start and line_end, or find content with search.{fan}]"
        )
    else:
        hint = (
            f"\n\n[File has {total} lines. This is metadata and the first "
            f"{head_end} lines only — the file is not read yet. Read it whole, "
            f"read a range with line_start and line_end, or find content with "
            f"search.]"
        )
    return ToolResult(
        True,
        output=f"[stat] {path}: {total} lines, {size_label}\n{head}{hint}",
    )


def _search(path: str, all_lines: list[str], pattern: str, context: int) -> ToolResult:
    """Return matches for pattern with surrounding context."""
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return ToolResult(False, error=f'Invalid search pattern "{pattern}": {e}')

    matches = [i for i, line in enumerate(all_lines) if regex.search(line)]
    if not matches:
        return ToolResult(
            True,
            output=f'[search] {path}: no matches for "{pattern}" (in {len(all_lines)} lines)',
        )

    # Merge overlapping context ranges
    ranges: list[tuple[int, int]] = []
    for m in matches:
        lo = max(0, m - context)
        hi = min(len(all_lines), m + context + 1)
        if ranges and lo <= ranges[-1][1]:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], hi))
        else:
            ranges.append((lo, hi))

    parts = [f'[search] {path}: {len(matches)} matches for "{pattern}"']
    for lo, hi in ranges:
        parts.append(f"\n─── lines {lo + 1}-{hi} ───")
        parts.append(format_hashlines_range(all_lines, lo, hi))
    return ToolResult(True, output="\n".join(parts))


def _read_one(
    spec: dict,
    *,
    oversized_cap: int = 0,
    tools_available: frozenset[str] = frozenset(),
    owner: str = "main",
    stopped=None,
) -> ToolResult:
    """Read a single file with optional stat, search, or partial read modes.

    Modes (mutually exclusive, picked by keys present):
    - stat=True: metadata + first 20 lines + guidance (metadata query, NOT a read)
    - search="pattern", context=N: grep-style matches with surrounding lines
    - line_start/line_end: partial read (1-based inclusive)
    - no mode: full file

    ``oversized_cap`` / ``tools_available`` are the loop's per-call context
    (the over-cap threshold + callable tools), used ONLY to make the stat-mode
    follow-up guidance cap-aware; they don't affect the actual read bytes.
    """
    if not isinstance(spec, dict):
        return ToolResult(
            False,
            error=f"read_file: each read must be an object, got {type(spec).__name__}",
        )

    path = spec.get("path", "")
    line_start = spec.get("line_start", 0)
    line_end = spec.get("line_end", 0)
    stat = bool(spec.get("stat", False))
    search = spec.get("search", "") or ""
    context = spec.get("context", _DEFAULT_SEARCH_CONTEXT)

    # Coerce to int (LLMs sometimes send strings)
    try:
        line_start = int(line_start) if line_start else 0
        line_end = int(line_end) if line_end else 0
        context = int(context) if context else _DEFAULT_SEARCH_CONTEXT
    except (ValueError, TypeError):
        line_start, line_end, context = 0, 0, _DEFAULT_SEARCH_CONTEXT
    # `line_start` 를 빼면 1 부터다(설명 "Omit to start at line 1.") — `line_end` 만 와도 범위.
    if line_end > 0 and line_start <= 0:
        line_start = 1

    refusal = file_name_refusal("read_file", path)
    if refusal:
        return ToolResult(False, error=refusal)

    # 민감 경로 게이트 (v9.10.0) — read_file 은 **워크스페이스 봉쇄 대상이 아니다**
    # (밖 헤더·툴체인을 대량으로 읽으므로 프롬프트 폭풍이 된다). 하지만
    # 자격증명 사전은 건다: `cat ~/.ssh/id_rsa` 는 묻는데 이 도구로는 무음으로
    # 읽히면 그건 일관성이 아니라 우연이다. 축 하나만 보도록
    # `check_workspace=False`.
    from agent_cli.tools._confine import guard as _path_guard

    denied = _path_guard(
        [path], "read_file", check_workspace=False, owner=owner, stopped=stopped
    )
    if denied is not None:
        return denied

    # 그림·영상은 ``view_image``·``view_video`` 의 일이다 (v10.77.0·v10.181.0) — 모델이 read_file 로
    # 열면 도구를 바꾸는 층(`loop/reroute.py`)이 여기 오기 전에 바꾼다. 그 도구가 없는 루프(못 보는
    # 모델 등)의 매체는 다른 바이너리와 같은 한 줄이다.
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ToolResult(False, error=not_utf8_refusal("read_file", path))
    except Exception as e:
        return ToolResult(
            False,
            error=in_use_refusal("read_file", path, e) or f"read_file failed: {e}",
        )

    try:
        all_lines = text.split("\n")
        total = len(all_lines)

        if stat:
            return _stat(
                path,
                text,
                all_lines,
                oversized_cap=oversized_cap,
                tools_available=tools_available,
            )

        if search:
            return _search(path, all_lines, search, context)

        # 머리줄 (v10.77.0): search·stat 처럼 무엇을 받았는지 — 범위가 끝을
        # 넘었는지, 전체 몇 줄 중 어디까지인지 모델이 알 수 있게.
        if not text:
            return ToolResult(True, output=f"[read] {path}: empty file")
        if line_start > 0:
            if line_start > total:
                return ToolResult(
                    True,
                    output=(
                        f"[read] {path}: no lines — line_start {line_start} is past "
                        f"the end ({total} lines)"
                    ),
                )
            if 0 < line_end < line_start:
                return ToolResult(
                    True,
                    output=(
                        f"[read] {path}: no lines — line_end {line_end} is before "
                        f"line_start {line_start}"
                    ),
                )
            start = line_start - 1
            end = min(total, line_end) if line_end > 0 else total
            body = format_hashlines_range(all_lines, start, end)
            return ToolResult(
                True,
                output=f"[read] {path}: lines {start + 1}–{end} of {total}\n{body}",
            )

        # Bare full read — return the whole file. Reuse the split done above
        # for ``total`` instead of ``format_hashlines(text)`` re-splitting the
        # same text (same output: format_hashlines splits on "\n" identically).
        body = format_hashlines_range(all_lines, 0, total)
        return ToolResult(True, output=f"[read] {path}: all {total} lines\n{body}")
    except Exception as e:
        return ToolResult(
            False,
            error=in_use_refusal("read_file", path, e) or f"read_file failed: {e}",
        )


class ReadFileTool(Tool):
    name = "read_file"
    group = "Files"
    path_args = ("path",)
    # v10.77.0 (docs/vision/DESIGN.md §12 · 개정안 E): 모드는 한 번만 말한다.
    # 사용 안내 블록(번호 목록·호출 예시·방언 문단·code_index Flow)은 16런에서
    # stat 1회만 따랐다 — 지웠다. 이미지는 view_image 의 일.
    description = (
        "Read a text file. Each line comes back tagged LINE#HASH:content; edits address"
        " lines by these tags. With no mode you get the whole file. `line_start` and "
        "`line_end` return that range of lines (1-based, inclusive). `search` returns "
        "the lines matching a regex, each with `context` lines around it. `stat` "
        "returns only the line count, size and first 20 lines — the file is not read "
        "yet. A whole-file read too large for one context is not delivered: you get an "
        "excerpt and how to read the rest in parts."
    )
    oversized_retry_hint = (
        "read less up front: search for a targeted lookup, or line_start and "
        "line_end for a known region."
    )
    oversized_path_is_source = True
    # Flat-native (consolidation roadmap Step 3): the schema is the plain
    # single-file shape — no `read_file_reads` batch array and no
    # `read_file_` wire-key prefix. One op reads one file; to read several
    # files in a turn, a multi-op format emits one read_file op per file.
    # `key_prefix` is left
    # at its default so strip_prefix is a no-op on these flat keys and `claims`
    # correctly returns False for a flat `{path}` (no `read_file_` key).
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "minLength": 1,
                "description": "File path to read",
            },
            "line_start": {
                "type": "integer",
                "description": "First line to return (1-based). Omit to start at line 1.",
            },
            "line_end": {
                "type": "integer",
                "description": "Last line to return (1-based, inclusive). Omit to read to the end.",
            },
            "search": {
                "type": "string",
                "description": "Regex; returns only the matching lines, each with `context` lines around it.",
            },
            "context": {
                "type": "integer",
                "description": "Lines shown before and after each `search` match (default 5).",
            },
            "stat": {
                "type": "boolean",
                "description": "Return only the line count, size and first 20 lines — the file is not read.",
            },
        },
        "required": ["path"],
    }

    def oversized_source_path(self, result, args, ctx: RunContext) -> str:
        """The file itself — an over-cap read needs no copy. Hashline tags carry
        absolute 1-based line numbers, so the line ranges the nudge quotes map
        straight onto this path."""
        path = args.get("path")
        # 루프가 넘기는 것은 적힌 호출이다 — 도구가 연 자리와 같게 푼다(`Tool.run` 과 같은 번역)
        return osdep.native_path(path) if isinstance(path, str) else ""

    def touched_paths(self, action_input: dict) -> list[str]:
        p = self.strip_prefix(action_input).get("path")
        return [p] if isinstance(p, str) and p else []

    def summary_arg(self, action_input: dict) -> str:
        return self.strip_prefix(action_input).get("path", "")

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        # stat mode uses the loop's over-cap threshold (from ctx) to steer a
        # LARGE file toward a slice/fan-out instead of baiting a full read that
        # would blow the cap; 0 (headless / no ctx) keeps the plain hint.
        return _read_one(
            args,
            oversized_cap=ctx.oversized_cap if ctx else 0,
            tools_available=ctx.tools_available if ctx else frozenset(),
            owner=getattr(ctx, "owner", None) or "main",
            stopped=getattr(ctx, "stopped", None),
        )
