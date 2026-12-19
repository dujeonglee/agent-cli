"""Session memory — an LLM-curated, compaction-immune store of salient notes.

The agent records critical failures, important discoveries, decisions, and
plain notes via the ``memory`` tool. Entries persist in
``<session_dir>/memory.jsonl`` (surviving compaction AND ``--resume``) and
surface as a compact **always-on** ``## Session Memory`` index in the
session-state block appended to the LAST message each turn
(``prompts/session_state.py``), with full ``detail`` pulled on demand
(``memory`` with ``mode`` "get"). It lived in the system prompt until v8.46.0; it
moved because it changes on every ``memory add`` and a system-prompt edit
invalidates the provider KV prefix for the entire conversation after it.

v10.81.0 (docs/session-memory/DESIGN.md §11): ``list`` 모드 삭제(사용자 결정 —
벤치 716 trial 에서 0회, 상시 색인과 중복), 항목에 ``turn`` 을 적고 색인 줄에
``(turn N)`` 을 보여 ``history`` 의 ``turn = N`` 으로 원문에 닿게 한다 —
관찰 전문을 ``detail`` 에 복사하는 대신 가리키는 길.

Why a separate store (not the rolling context): memory's whole job is to
survive compaction — the index is re-rendered from the JSONL every turn and
appended at feed time, so it is never subject to compaction, whereas a context
message would be summarized/dropped exactly when the note matters most. Re-feeding LLM-authored text as context
messages also risks mimicry (see docs/session-memory/DESIGN.md §5, and the
``feedback_refeed_own_output_mimicry`` lesson).

The store is stateless — every op reads the JSONL (``add`` only its tail) — so
it is correct across ``--resume`` (the file is the single source of truth) with
no in-memory cache to keep in sync. Mutating ops flip a module-level dirty flag the loop
consumes to rebuild the system-prompt index (mirrors DIRECTIVE.md reload).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from agent_cli.fsio import append_line, atomic_write_text

_MEMORY_FILE = "memory.jsonl"

# type → icon for the always-on index. The enum is the source of truth for
# validation; unknown types are rejected so the index stays scannable and the
# model treats each kind distinctly (failure=avoid-repeat, discovery=reuse, …).
_TYPE_ICONS = {
    "failure": "⚠",
    "discovery": "💡",
    "decision": "🔀",
    "note": "📝",
}
VALID_TYPES = tuple(_TYPE_ICONS)

# How many summaries the always-on index shows before capping (older ones stay
# reachable by id through ``get``). Summaries are one line each; this bounds the
# section so a long-running session's memory can't bloat every system prompt.
_INDEX_CAP = 30

# Every write to the shared JSONL is serialized: main-loop tool dispatch
# is already sequential and delegates use separate session dirs, but a global
# lock is free insurance against any concurrent writer corrupting the file.
_io_lock = threading.Lock()


class MemoryError(ValueError):
    """A recoverable memory-op error (bad type / missing id) — the tool turns
    it into a clean failure Observation the model can act on, not a crash."""


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _path(session_dir) -> Path:
    return Path(session_dir) / _MEMORY_FILE


def load(session_dir) -> list[dict]:
    """All entries for the session in id order, ``[]`` if none / no session.
    A corrupt line is skipped rather than failing the whole load (a partial
    write from a crash must not brick the store)."""
    if session_dir is None:
        return []
    p = _path(session_dir)
    if not p.is_file():
        return []
    out: list[dict] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _write_all(session_dir, entries: list[dict]) -> None:
    p = _path(session_dir)
    # read-modify-write 전체 교체 — 크래시 중간상태가 남지 않도록 원자
    # 교체 (fsio 패턴; _io_lock 이 writer 직렬화, 이건 crash-safety).
    atomic_write_text(
        p, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
    )


_TAIL_WINDOW = 8192  # 끝에서 처음 읽는 크기 — 모자라면 두 배씩 키운다


def _line_id(raw: bytes) -> int | None:
    """한 줄의 id — 빈 줄, JSON 이 아닌 줄, 정수 id 가 없는 줄이면 None."""
    try:
        rec = json.loads(raw)
    except ValueError:  # JSONDecodeError 와 UnicodeDecodeError 둘 다
        return None
    if isinstance(rec, dict) and isinstance(rec.get("id"), int):
        return rec["id"]
    return None


def _tail(session_dir) -> tuple[int, bool]:
    """파일의 끝에서 읽은 두 가지: 마지막으로 읽히는 줄의 id(없으면 0), 그리고 파일이 개행으로 끝나는가.

    이 저장소를 쓰는 것은 `add`(끝에 한 줄)와 `update`·`delete`(순서를 지킨 채 통째로 다시 쓴다)뿐이라 줄은 id 순서로
    놓이고, 마지막으로 읽히는 줄의 id 가 가장 크다. 그래서 파일 전체가 아니라 끝만 읽는다.

    온전한 줄만 본다 — 읽은 창의 첫 토막은 창 앞에서 시작한 줄의 뒷부분일 수 있어 버리고, 읽히는 줄이 창 안에 없으면
    창을 두 배로 키워 다시 읽는다(끝까지 없으면 파일 전체)."""
    p = _path(session_dir)
    try:
        size = p.stat().st_size
    except OSError:
        return 0, True
    window = _TAIL_WINDOW
    with open(p, "rb") as f:
        while True:
            start = max(0, size - window)
            f.seek(start)
            data = f.read(size - start)
            lines = data.split(b"\n")
            if start > 0:
                del lines[0]
            for raw in reversed(lines):
                found = _line_id(raw)
                if found is not None:
                    return found, data.endswith(b"\n")
            if start == 0:
                return 0, not data or data.endswith(b"\n")
            window *= 2


def _clean_tags(tags) -> list[str]:
    if not isinstance(tags, list):
        return []
    return [t.strip() for t in tags if isinstance(t, str) and t.strip()]


def add(
    session_dir, *, type: str, summary: str, detail=None, tags=None, turn=None
) -> dict:
    """Append a new memory entry; returns it (with the assigned id). ``turn`` is the
    loop turn the note was taken on (``None`` when the caller has no loop)."""
    if session_dir is None:
        raise MemoryError("no active session — memory is session-scoped.")
    if type not in VALID_TYPES:
        raise MemoryError(
            f'unknown type "{type}". Use one of: {", ".join(VALID_TYPES)}.'
        )
    if not summary or not summary.strip():
        raise MemoryError("summary is required (a one-line index label).")
    with _io_lock:
        last_id, closed = _tail(session_dir)
        entry = {
            "id": last_id + 1,
            "type": type,
            "summary": summary.strip(),
            "detail": (detail or "").strip(),
            "tags": _clean_tags(tags),
            "ts": _now_iso(),
        }
        if isinstance(turn, int) and not isinstance(turn, bool):
            entry["turn"] = turn
        # 끝에 한 줄만 붙인다 — 저장소가 커져도 `add` 의 비용이 늘지 않는다. 파일이 개행 없이 끝나 있으면
        # (쓰다 끊긴 줄, 손으로 고친 파일) 먼저 개행을 넣는다: 그대로 붙이면 새 항목이 앞 줄과 한 줄이 되어 읽히지 않는다.
        line = json.dumps(entry, ensure_ascii=False)
        append_line(_path(session_dir), line if closed else "\n" + line)
    mark_memory_dirty()
    return entry


def get(session_dir, mem_id: int) -> dict | None:
    for e in load(session_dir):
        if e.get("id") == mem_id:
            return e
    return None


def update(session_dir, mem_id: int, **fields) -> dict:
    """Replace only the provided fields of entry ``mem_id`` (None = keep)."""
    if fields.get("type") is not None and fields["type"] not in VALID_TYPES:
        raise MemoryError(
            f'unknown type "{fields["type"]}". Use one of: {", ".join(VALID_TYPES)}.'
        )
    with _io_lock:
        entries = load(session_dir)
        for e in entries:
            if e.get("id") != mem_id:
                continue
            if fields.get("type") is not None:
                e["type"] = fields["type"]
            for k in ("summary", "detail"):
                if fields.get(k) is not None:
                    e[k] = str(fields[k]).strip()
            if fields.get("tags") is not None:
                e["tags"] = _clean_tags(fields["tags"])
            _write_all(session_dir, entries)
            mark_memory_dirty()
            return e
    raise MemoryError(f"no memory with id {mem_id}.")


def delete(session_dir, mem_id: int) -> bool:
    with _io_lock:
        entries = load(session_dir)
        kept = [e for e in entries if e.get("id") != mem_id]
        if len(kept) == len(entries):
            raise MemoryError(f"no memory with id {mem_id}.")
        _write_all(session_dir, kept)
    mark_memory_dirty()
    return True


def render_index(session_dir) -> str:
    """The always-on ``## Session Memory`` section (summaries only — detail is
    pulled on demand). ``""`` when empty (the section is then omitted, like an
    absent DIRECTIVE)."""
    entries = load(session_dir)
    if not entries:
        return ""
    shown = entries[-_INDEX_CAP:]
    lines = [
        (
            f"## Session Memory ({len(entries)}) — pull full detail with "
            f'`memory` with `mode` "get" and the entry\'s `id`; "(turn N)" is the '
            "turn it was noted on, which `history` can look up"
        )
    ]
    hidden = len(entries) - len(shown)
    if hidden > 0:
        lines.append(
            f"({hidden} older entries not shown — ids below {shown[0].get('id')}; "
            '`memory` with `mode` "get" still reaches them)'
        )
    for e in shown:
        lines.append(_index_line(e))
    return "\n".join(lines)


def _index_line(e: dict) -> str:
    icon = _TYPE_ICONS.get(e.get("type"), "•")
    turn = e.get("turn")
    where = f" (turn {turn})" if isinstance(turn, int) else ""
    return f"{icon} #{e.get('id')} [{e.get('type')}] {e.get('summary', '')}{where}"


def format_entry(entry: dict) -> str:
    """Full-detail rendering for ``memory`` with ``mode`` "get"."""
    parts = [_index_line(entry)]
    if entry.get("tags"):
        parts.append("tags: " + ", ".join(entry["tags"]))
    if entry.get("ts"):
        parts.append(f"recorded: {entry['ts']}")
    if entry.get("detail"):
        parts.append("")
        parts.append(entry["detail"])
    return "\n".join(parts)


# ── dirty flag: mutating ops signal the loop to rebuild the prompt index ──
_dirty_lock = threading.Lock()
_dirty = False


def mark_memory_dirty() -> None:
    global _dirty
    with _dirty_lock:
        _dirty = True


def consume_memory_reload() -> bool:
    """True (once) after a memory mutation — the loop rebuilds the system
    prompt so the ``## Session Memory`` index reflects the change next turn."""
    global _dirty
    with _dirty_lock:
        was = _dirty
        _dirty = False
    return was
