"""Edit file tool — hashline-verified edits, one apply core (v10.48.0).

A single ``edit_file`` op and a run of same-file ops go through the SAME core
(:func:`apply_edits_batch_parts`): resolve every ref against one read, reject
overlaps, apply bottom-up, write once. A lone op is a batch of one — there is
no second implementation of the op semantics to drift. Fuzzy ref matching was
removed in v10.48.0: its acceptance condition (the NORMALIZED current line
hashing to the ORIGINAL line's tag) almost never holds, and it fired 0 times in
460 recorded edits; a stale ref is a hash mismatch, and since v10.50.0 the
error shows the current lines around it with fresh refs (no re-read turn).
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from agent_cli.tools._change_echo import render_change_echo
from agent_cli.tools.base import (
    Tool,
    file_name_refusal,
    in_use_refusal,
    not_utf8_refusal,
)
from agent_cli.tools.read_file import _verify_ref, format_hashlines_range
from agent_cli.tools.result import ToolResult

#: Edit operations — single source for the schema ``enum`` and the checks.
EDIT_OPS = ("replace", "append", "prepend", "delete")


#: Lines shown on each side of a mismatched ref (v10.50.0). Session replay
#: (5 recorded mismatches × 10, Qwen3.6-35B-A3B): the old "re-read the file"
#: hint was followed 50/50 times — every slip cost a whole read turn; a ±3
#: window with fresh refs got 41/50 straight retries and 0 edits on a wrong
#: line. ±2 missed the intended line once (the model edited a neighbour), and a
#: "did you mean <tag's line>" hint misled: models usually get the line NUMBER
#: right and the tag wrong.
_MISMATCH_WINDOW = 3


def _mismatch_window(lines: list[str], line_num: int) -> str:
    """The current lines around *line_num* with fresh refs — read from disk at
    the failed apply, so never staler than anything in the model's context."""
    lo = max(1, line_num - _MISMATCH_WINDOW)
    hi = min(len(lines), line_num + _MISMATCH_WINDOW)
    return (
        f"Current lines {lo}–{hi} (fresh refs — retry from these, no re-read "
        f"needed):\n" + format_hashlines_range(lines, lo - 1, hi)
    )


#: 해시 불일치는 실패가 아니라 가드레일이다 (v10.112.0 — 인라인 안내에서 트리거 직후로
#: 옮김: 교정은 그 순간의 오류 문구가 맡는다).
GUARDRAIL_NOTE = (
    "This is a guardrail, not a failure: the ref does not match that line as it is now."
)
#: `lines` 가 맨 문자열 (v10.112.0) — 종전엔 ``split("\n")`` 으로 조용히 받아, 모델이
#: 들여쓰기 없이 쓴 한 줄 문자열이 들여쓰기 없는 줄로 들어갔다(측정: edit3 후보 6/6 런이
#: 문자열로 보냈고 한 런은 `return` 이 0 칸인 채 완료). 넣는 op 에서만 — "delete" 는
#: `lines` 를 쓰지 않는다.
LINES_NOT_ARRAY = (
    "`lines` must be a JSON array of strings, one per line with its indentation "
    "— not a single string."
)
_INSERTING_OPS = ("replace", "append", "prepend")


def _resolve_ref(lines: list[str], ref: str) -> int:
    """Exact ref → 0-based index. A hash mismatch says which ref failed and
    shows the current lines around it (:func:`_mismatch_window`) — first line
    the verdict, the rest the window; parse and range errors pass through from
    ``_verify_ref`` unchanged."""
    try:
        return _verify_ref(lines, ref)
    except RuntimeError as exc:
        if not str(exc).startswith("Hash mismatch"):
            raise
        line_num = int(str(exc).split("line ", 1)[1].split(":", 1)[0])
        raise RuntimeError(
            f'Hash mismatch at line {line_num}: ref "{ref}" does not match '
            f"current content. {GUARDRAIL_NOTE}\n{_mismatch_window(lines, line_num)}"
        ) from None


def _is_bare_line(v) -> bool:
    """줄 번호만 온 ref — ``27``·``"27"`` (35B 최근 런 편집의 18%)."""
    if isinstance(v, bool):
        return False
    return isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit())


def _bare_ref_error(ed: dict, file_lines: list[str], path: str) -> str | None:
    """줄 번호만 온 ``pos``/``end`` 에 그 줄의 지금 ref 를 보여 준다 (v10.77.0).

    구제가 아니다 — 줄 번호만으로는 편집하지 않는다(해시가 "읽었을 때와 같은
    줄인가" 를 지킨다). 해시 불일치 창(v10.50.0, 다시 읽기 50→5/50)과 같은
    방식으로, 다시 보낼 ref 를 그 자리에서 준다."""
    bare = [(f, str(ed[f]).strip()) for f in ("pos", "end") if _is_bare_line(ed.get(f))]
    if not bare:
        return None
    names = " and ".join(f'`{f}` "{v}"' for f, v in bare)
    verb = "is a bare line number" if len(bare) == 1 else "are bare line numbers"
    shown, past = [], []
    for _, v in bare:
        n = int(v)
        if 1 <= n <= len(file_lines):
            shown.append(format_hashlines_range(file_lines, n - 1, n))
        else:
            past.append(n)
    total = len(file_lines)
    if not shown:
        return f'{names} {verb} — a ref is LINE#HASH, and "{path}" has {total} lines.'
    msg = f"{names} {verb} — a ref is LINE#HASH. " + (
        "That line is now:" if len(shown) == 1 else "Those lines are now:"
    )
    refs = " and ".join(f'"{ln.split(":", 1)[0]}"' for ln in shown)
    msg += "\n" + "\n".join(shown) + f"\nUse {refs}."
    if past:
        msg += f'\nLine {", ".join(map(str, past))} is past the end — "{path}" has {total} lines.'
    return msg


def _op_label(ed: dict) -> str:
    """``op 3 (replace 8#ZZ..9#QQ)`` — what the model sent, so it can find the op."""
    parts = [str(ed.get("op", "?"))]
    if ed.get("pos"):
        parts.append(str(ed["pos"]) + (f"..{ed['end']}" if ed.get("end") else ""))
    return " ".join(parts)


def _op_to_span(
    ed: dict, file_lines: list[str], path: str = ""
) -> tuple[int, int, list]:
    """Map one edit op to the half-open ORIGINAL-line span it replaces:
    ``(lo, hi, repl)`` where ``file_lines[lo:hi] = repl``. ``lo == hi`` is a pure
    insertion. Refs are resolved against ``file_lines`` (the single original
    read) with ``_verify_ref``. Raises ``RuntimeError`` on a bad op / ref (the
    caller turns it into a clean Observation)."""
    op = ed.get("op", "")
    pos = ed.get("pos")
    end = ed.get("end")
    lines = ed.get("lines")
    if isinstance(lines, str):
        if op in _INSERTING_OPS:
            raise RuntimeError(LINES_NOT_ARRAY)
        lines = []  # "delete"·모르는 op — `lines` 를 쓰지 않는다
    if lines is None:
        lines = []

    # 모르는 op 이 먼저다 — 그 op 에선 ref 를 고쳐도 소용없다.
    bare = _bare_ref_error(ed, file_lines, path) if op in EDIT_OPS else None
    if bare:
        raise RuntimeError(bare)

    def resolve(ref):
        return _resolve_ref(file_lines, ref)

    if op in ("replace", "delete"):
        if not pos:
            raise RuntimeError(f"{op} requires `pos`.")
        repl = [] if op == "delete" else lines
        lo = resolve(pos)
        if not end:
            return lo, lo + 1, repl
        last = resolve(end)
        if last < lo:
            # 뒤집힌 범위는 언제나 거절한다 (v10.188.0) — 종전엔 슬라이스 대입이 삽입이 되어
            # 넣을 줄이 있으면 `pos` 앞에 끼워 넣고 성공이라 했고, 없으면 "변화 없음" 이었다.
            raise RuntimeError(
                f"`end` (line {last + 1}) comes before `pos` (line {lo + 1})."
            )
        return lo, last + 1, repl
    if op == "append":
        if pos:
            i = resolve(pos)
            return i + 1, i + 1, lines
        return len(file_lines), len(file_lines), lines
    if op == "prepend":
        if pos:
            i = resolve(pos)
            return i, i, lines
        return 0, 0, lines
    raise RuntimeError(f'Unknown edit op: "{op}". Use {"|".join(EDIT_OPS)}.')


def _find_overlap(spans: list[tuple]) -> str | None:
    """Return a human description of the first overlapping pair, or None.

    Each span is ``(lo, hi, repl, emit_idx)``; ``[lo, hi)`` is half-open so
    ADJACENT ranges (``[2,4)`` and ``[4,5)``) do NOT overlap (decision: reject
    only on true overlap). A pure insert (``lo == hi``) conflicts only when it
    lands STRICTLY inside a replace/delete range (its anchor line is removed);
    inserts sharing a position with each other are fine."""
    for a in range(len(spans)):
        lo1, hi1, _, e1 = spans[a]
        for b in range(a + 1, len(spans)):
            lo2, hi2, _, e2 = spans[b]
            ins1, ins2 = lo1 == hi1, lo2 == hi2
            conflict = False
            if not ins1 and not ins2:  # range vs range
                conflict = lo1 < hi2 and lo2 < hi1
            elif ins1 and not ins2:  # insert inside range?
                conflict = lo2 < lo1 < hi2
            elif ins2 and not ins1:
                conflict = lo1 < lo2 < hi1
            # insert vs insert: never a conflict
            if conflict:
                return f"edit #{e1 + 1} (lines {lo1 + 1}-{hi1}) and edit #{e2 + 1} (lines {lo2 + 1}-{hi2})"
    return None


_EDIT_PART_DIFF_LINES = 6  # op 별 조각에 보이는 -/+ 줄 수 상한 (한쪽당)


def _edit_part(ed: dict, lo: int, hi: int, repl: list[str], original: list[str]) -> str:
    """편집 하나의 결과 조각 (v10.23.0) — 원본 기준 줄 범위와 그 자리의 -/+."""
    label = _op_label(ed)
    if lo == hi:
        head = f"{label}: inserted {len(repl)} line(s) after original line {lo}"
    elif not repl:
        head = f"{label}: deleted original lines {lo + 1}–{hi} ({hi - lo} line(s))"
    else:
        head = (
            f"{label}: replaced original lines {lo + 1}–{hi} "
            f"({hi - lo} → {len(repl)} line(s))"
        )
    body: list[str] = []
    for sign, lines in (("-", original[lo:hi]), ("+", repl)):
        shown = lines[:_EDIT_PART_DIFF_LINES]
        body += [f"{sign} {line}" for line in shown]
        if len(lines) > len(shown):
            body.append(f"  … {len(lines) - len(shown)} more {sign} line(s)")
    return head + ("\n" + "\n".join(body) if body else "")


def apply_edits_batch_parts(
    path: str, edits: list[dict], *, owner: str = "main", stopped=None
) -> tuple[ToolResult, list[dict]]:
    """Apply SEVERAL edits to ONE file against a single original read.

    Returns the combined ``ToolResult`` **and** one part per edit, in emit
    order — ``{"success", "content"}`` (v10.23.0). The harness knows every
    edit's span, so each call gets its own result instead of one merged
    message: the per-edit parts carry the op's original-line range and its
    -/+ lines; the LAST part also carries the file-level summary and the
    fresh-hashline echo (the state after all edits, nearest to the next
    turn). On rejection every part says what happened to ITS op — the bad
    ref's reason, or "valid as sent, not applied" — and the last part carries
    the re-send instruction. Text dialects render the parts with ``[i/N]``
    headers; native_fc sends each as the ``tool`` message of its call.

    All refs resolve against the same original content, so a later edit's
    hashline ref stays valid even if an earlier edit shifts lines; bottom-up
    application (highest line first) keeps indices from drifting. ALL-OR-NOTHING:
    any bad ref or overlapping pair → nothing is written and the model re-emits
    the whole group (a partial write would re-introduce the drift it avoids).

    Reuses ``_verify_ref`` / ``format_diff`` / ``post_hook``; pure function
    (path + edits → ToolResult), no loop/ctx/renderer coupling."""
    from agent_cli.tools import _confine

    def _all(err: str) -> tuple[ToolResult, list[dict]]:
        return ToolResult(False, error=err), [
            {"success": False, "content": err} for _ in edits
        ]

    refusal = file_name_refusal("edit_file", path)
    if refusal:
        return _all(refusal)
    denial = _confine.guard([path], "edit_file", owner=owner, stopped=stopped)
    if denial is not None:
        # 거절(또는 확인 대기 중 정지)은 편집마다 같은 결과 — 정지면 조각도 ``stopped``
        mark = {"stopped": True} if denial.stopped else {}
        return denial, [
            {"success": False, "content": denial.error, **mark} for _ in edits
        ]
    try:
        original_text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return _all(not_utf8_refusal("edit_file", path))
    except Exception as e:
        return _all(
            in_use_refusal("edit_file", path, e)
            or f'edit_file: cannot read "{path}": {e}'
        )
    file_lines = original_text.split("\n")

    # 1. Resolve EVERY op against the original (all-or-nothing on a bad ref).
    #    Keep going past a bad one (v9.26.3): the model used to learn about
    #    rejected refs ONE per retry, and the message never said that the other
    #    refs were fine and the file untouched — so it re-read and re-emitted
    #    the whole batch each time.
    spans: list[tuple] = []
    bad: dict[int, str] = {}  # verdict line per rejected op
    window: dict[int, str] = {}  # its current-lines window (hash mismatch only)
    raw: dict[int, str] = {}
    for i, ed in enumerate(edits):
        try:
            lo, hi, repl = _op_to_span(ed, file_lines, path)
            spans.append((lo, hi, repl, i))
        except RuntimeError as e:
            raw[i] = str(e)
            head, _, win = str(e).partition("\n")
            bad[i] = f"op {i + 1} ({_op_label(ed)}): {head}"
            if win:
                window[i] = win
    if bad and len(edits) == 1:
        # A lone op keeps the single-edit wording it always had (v10.48.0 —
        # same core, same model-facing text): op errors bare, ref errors
        # prefixed. No "batch" vocabulary for a model that sent one edit.
        err = raw[0]
        if not err.endswith("requires `pos`."):
            err = f"edit_file apply failed: {err}"
        return ToolResult(False, error=err), [{"success": False, "content": err}]
    if bad:
        ok = len(edits) - len(bad)
        fix = (
            "Correct the rejected refs from the current lines shown (no re-read "
            "needed), then"
            if len(window) == len(bad)
            else "Re-read the file for fresh tags of the rejected lines only, then"
        )
        resend = (
            f"{fix} resend ALL the ops in one turn — the valid ones unchanged, "
            "the rejected ones with corrected refs."
        )
        combined = ToolResult(
            False,
            error=(
                f"edit_file batch: {len(bad)} of {len(edits)} edits rejected — nothing "
                f'written, "{path}" is unchanged.\n'
                + "\n".join(
                    f"  {line}"
                    + ("\n" + window[i] if i in window else "").replace("\n", "\n    ")
                    for i, line in bad.items()
                )
                + "\n"
                + (
                    f"The other {ok} ref{'s are' if ok != 1 else ' is'} valid as sent. "
                    if ok
                    else ""
                )
                + resend
            ),
        )
        parts = []
        for i, ed in enumerate(edits):
            if i in bad:
                text = f'{bad[i]} — nothing written, "{path}" is unchanged.'
                if i in window:
                    text += "\n" + window[i]
            else:
                text = (
                    f"{_op_label(ed)}: ref valid as sent — not applied, the batch "
                    f'is all-or-nothing and "{path}" is unchanged.'
                )
            parts.append({"success": False, "content": text})
        parts[-1]["content"] += "\n" + resend
        return combined, parts

    # 2. Reject overlaps before mutating anything.
    overlap = _find_overlap(spans)
    if overlap:
        text = (
            f"edit_file batch: overlapping edits — {overlap}. Split them across "
            f"turns (re-read between). No changes written."
        )
        return ToolResult(False, error=text), [
            {"success": False, "content": f"{_op_label(ed)}: not applied — {text}"}
            for ed in edits
        ]

    # op 별 조각은 원본 기준 — 적용(아래)으로 줄이 밀리기 전에 만든다.
    parts = [
        {"success": True, "content": _edit_part(edits[i], lo, hi, repl, file_lines)}
        for lo, hi, repl, i in sorted(spans, key=lambda s: s[3])
    ]

    # 바뀌지 않는 편집 (v10.77.1) — 새 `lines` 가 그 자리의 줄과 같다. 적용 전에 센다.
    unchanged = [
        (lo, hi)
        for lo, hi, repl, _ in sorted(spans)
        if hi > lo and repl == file_lines[lo:hi]
    ]
    # 아무것도 하지 않는 편집의 까닭 — 넣을 줄 없음
    empty_insert = any(hi == lo and not repl for lo, hi, repl, _ in spans)

    # 3. Bottom-up apply: highest line first so lower indices don't shift.
    #    Tie-break by emit index (descending) so same-position inserts keep
    #    their emitted order in the result.
    for lo, hi, repl, _ in sorted(spans, key=lambda s: (s[0], s[3]), reverse=True):
        file_lines[lo:hi] = repl

    # 4. One write.
    result_text = "\n".join(file_lines)
    if result_text == original_text:
        # 아무것도 바뀌지 않았다 — 쓰지 않고 그렇다고 말한다. 종전엔 diff 없는
        # "Edit complete" 라 모델이 바뀐 줄 알고 다시 읽고 같은 편집을 되보냈다
        # (라이브 GLM v10.77.0 S4: 편집 2번 + 읽기 2번).
        msg = _no_change_message(
            path,
            unchanged,
            original_text.split("\n"),
            empty_insert=empty_insert,
        )
        for part in parts:
            part["content"] += "\n\n" + msg
        return ToolResult(True, output=msg), parts
    try:
        Path(path).write_text(result_text, encoding="utf-8", newline="\n")
    except Exception as e:
        return _all(
            in_use_refusal("edit_file", path, e)
            or f'edit_file: cannot write "{path}": {e}'
        )

    n = len(edits)
    msg = (
        f"Edit complete: {path} ({len(file_lines)} lines)"
        if n == 1
        else f"Edit complete: {path} ({n} edits, {len(file_lines)} lines)"
    )
    echo = render_change_echo(original_text, result_text, path)
    if echo:
        msg += "\n\n" + echo
    from agent_cli.tools.code_index import post_hook

    post_hook(path)
    parts[-1]["content"] += "\n\n" + msg
    return ToolResult(True, output=msg), parts


def _no_change_message(
    path: str,
    unchanged: list[tuple[int, int]],
    lines: list[str],
    *,
    empty_insert: bool = False,
) -> str:
    """변화 없는 편집의 관찰 (v10.77.1) — 파일은 그대로이고, 왜 그런지(이미 같은 줄 /
    넣을 줄 없음), 같은 줄 옆에 같은 내용의 줄이 있으면 그것도.
    줄 해시는 내용만으로 정해져 같은 내용의 줄은 태그도 같다 — ref 의 줄 번호가
    그중 하나를 고른다."""

    def span(lo, hi):
        return f"line {lo + 1}" if hi - lo == 1 else f"lines {lo + 1}–{hi}"

    why = []
    if unchanged:
        where = ", ".join(span(lo, hi) for lo, hi in unchanged)
        why.append(f"the new `lines` are the same as {where} already there")
    if empty_insert:
        why.append("there were no `lines` to insert")
    if not why:  # 빈 파일의 유일한 빈 줄을 지운 것처럼 — 결과 글이 그대로다
        why.append("the result is the same text as before")
    out = f'No change: "{path}" is unchanged — {"; ".join(why)}. Nothing was written.'
    twins = []
    for lo, hi in unchanged:
        for i in range(lo, hi):
            for j in (i - 1, i + 1):
                if 0 <= j < len(lines) and not (lo <= j < hi) and lines[j] == lines[i]:
                    twins.append((i + 1, j + 1))
    if twins:
        a, b = twins[0]
        out += (
            f" Lines {min(a, b)} and {max(a, b)} have the same content, so they share "
            f"a tag; the number in the ref picks one of them."
        )
    if unchanged:
        out += ' To remove a line, use `op` "delete"; to replace several lines, give `end`.'
    return out


def _validate_semantics(args: dict) -> str | None:
    """op enum + pos/end 하시라인-문자열 형식 (C7) — None=통과, str=오류.

    ``pos``/``end`` 가 bare int/null 로 오면 예전엔 ``_parse_ref`` 의
    ``re.match`` 에서 raw TypeError 가 워커 스레드를 죽였다 — 실행 전에
    잡아 재시도 가능한 문구로. A5 경로(EditFileTool.validate)와 직접
    호출자(tool_edit_file)가 같은 구현을 소비. ``op`` 기본값 ""(누락=
    오류)은 기존 tool_edit_file 과 바이트 동일 의미론."""
    op = args.get("op", "")
    if op not in EDIT_OPS:
        return f'Unknown edit op: "{op}". Use {"|".join(EDIT_OPS)}.'
    if op in _INSERTING_OPS and isinstance(args.get("lines"), str):
        return LINES_NOT_ARRAY
    for field in ("pos", "end"):
        v = args.get(field)
        # 줄 번호만(정수)은 통과시켜 적용 단계가 그 줄의 지금 ref 를 보여 준다
        # (`_bare_ref_error`, v10.77.0) — 파일 없이는 그 줄을 알 수 없다.
        if v is not None and not isinstance(v, str) and not _is_bare_line(v):
            return (
                f'`{field}` must be a hashline string like "5#VR", got '
                f"{type(v).__name__} ({v!r}). Re-read the file with "
                f"`read_file` to get fresh hashline tags, then retry."
            )
    return None


def tool_edit_file(args: dict, *, owner: str = "main", stopped=None) -> ToolResult:
    """Apply ONE hashline edit — a batch of one through the shared core.

    Flat-native (consolidation roadmap Step 3): one op = one edit. Several
    edits to one file are several edit_file ops in a turn; the loop groups a
    consecutive same-path run into one :func:`apply_edits_batch_parts` call.
    """
    semantic_err = _validate_semantics(args)
    if semantic_err:
        return ToolResult(False, error=semantic_err)
    result, _parts = apply_edits_batch_parts(
        args.get("path", ""), [args], owner=owner, stopped=stopped
    )
    return result


class EditFileTool(Tool):
    name = "edit_file"
    group = "Files"
    path_args = ("path",)
    # v10.77.0: op 이 `op` 인자의 값이라는 것과 인자 이름을 백틱으로 밝힌다,
    # ref 출처는 여기 한 곳, legacy(lines=[] 로 삭제) 광고는 지움.
    description = (
        "Change part of an existing file — the default way to modify one. Lines "
        "are addressed by their LINE#HASH refs, taken from the latest output that "
        'showed them: `read_file`, `code_index` "fetch", `write_file`, or an earlier '
        '`edit_file`. `op` says what to do at `pos`: "replace" swaps the lines '
        "from `pos` through `end` (inclusive; just `pos` without `end`) for "
        '`lines`; "append" inserts `lines` after `pos`; "prepend" inserts '
        '`lines` before `pos`; "delete" removes `pos` through `end` and takes '
        "no `lines`. Several edits to one file can go in one turn as adjacent "
        "`edit_file` calls, every ref from the same read; they are applied together, "
        "so do not shift line numbers for each other. If any is rejected nothing is "
        "written and the result names the bad ones; overlapping ranges are rejected."
    )
    # Flat-native (consolidation roadmap Step 3): the schema is the plain
    # single-edit shape — no `edit_file_` wire-key prefix and no `edits` batch
    # array. One op applies one edit; several edits to one file are several
    # edit_file ops in a turn (hashline refs are content-addressed, so they
    # survive line shifts from earlier ops).
    # `key_prefix` is left at its default so strip_prefix is a no-op on these
    # flat keys and `claims` returns False for a flat `{path}`.
    mounted_with = "write_file"
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1, "description": "File to change"},
            "op": {
                "type": "string",
                "enum": list(EDIT_OPS),
                "description": (
                    '"replace" | "append" | "prepend" | "delete" — what to do at `pos` '
                    "(see the description)"
                ),
            },
            # pos 에는 minLength 를 두지 않는다 — append/prepend 가 빈 pos 를
            # 파일 끝/처음으로 받는 분기가 실제로 돈다(문서화되진 않았지만).
            "pos": {
                "type": "string",
                "description": 'Ref of the target line, LINE#HASH like "5#VR" — not a bare number',
            },
            "end": {
                "type": "string",
                "description": (
                    'Ref of the last line of an inclusive range ("replace"/"delete"), '
                    'like "9#KT"'
                ),
            },
            "lines": {
                "type": "array",
                "items": {"type": "string"},
                # v10.112.0: 배열·한 줄에 하나·들여쓰기 포함 — 지운 안내의 호출 예시가 가르치던
                # 세 가지(측정: 안내를 지우자 맨 문자열·들여쓰기 없는 줄이 늘었다).
                "description": (
                    "The new lines as a JSON array of strings, one per line, each "
                    'complete with its leading indentation — like ["    return x"]; '
                    "without LINE#HASH: tags."
                ),
            },
        },
        "required": ["path", "op", "pos"],
    }

    def touched_paths(self, action_input: dict) -> list[str]:
        p = self.strip_prefix(action_input).get("path")
        return [p] if isinstance(p, str) and p else []

    def summary_arg(self, action_input: dict) -> str:
        return self.strip_prefix(action_input).get("path", "")

    # NOTE: no ``render_action_input_for_context`` override — see WriteFileTool
    # (action-body re-feed elision caused marker mimicry; reverted in v3.16.1).

    def validate(self, args: dict) -> str | None:
        """C7: op enum·pos/end 형식 — _validate_semantics 단일 구현 위임."""
        return _validate_semantics(args)

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        return tool_edit_file(
            args,
            owner=getattr(ctx, "owner", None) or "main",
            stopped=getattr(ctx, "stopped", None),
        )
