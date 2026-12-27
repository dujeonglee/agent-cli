"""history tool — query session history with SQL.

Named ``history`` (v10.29.0, was ``read_context``): the thing it reaches is
what has LEFT the model's context — the session record — so a "read context"
name pointed the wrong way, and the SQL the model writes already says ``FROM
history``. Measured on 3 previous-session recall tasks × 3 against
``read_context`` / ``context_recall`` / ``recall``: ``history`` was found at
the first op 9/9 with the fewest ops (2.8 vs 4.1–4.8); ``context_recall``
went to the ``memory`` tool first 3/9 ("recall" reads as the memory notes).

The LLM composes a SQL ``SELECT`` against a ``history`` table built on demand
from history.jsonl. One query primitive instead of a pile of filter params: the
record schema is shown to the model (tool description + the no-query help) and
it writes whatever query it needs (search by kind/tool/files/author/turn, fetch
full text at a loc, list sessions, …).

Table ``history`` — one row per history.jsonl record:

    session  TEXT     session id
    loc      TEXT     '<session>/<rel_path>:<line>' (stable reference)
    seq      INTEGER  line number within the file (ordering)
    kind     TEXT     query | action | observation | final | raw | system
    turn     INTEGER  LLM turn index
    ts       TEXT     ISO timestamp
    tools    TEXT     space-joined tool names      (… LIKE '%read_file%')
    files    TEXT     space-joined touched paths   (… LIKE '%auth.py%')
    author   TEXT     nickname (web multi-user)
    text     TEXT     flat searchable + readable surface

Columns are derived on read (shared ``session.records._classify_record`` /
``tools.registry.extract_file_paths``), so the query works regardless of whether records carry
the persisted enrich keys. Read-only: a SQLite authorizer denies everything but
SELECT/READ, and the in-memory DB is rebuilt per call and thrown away.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

from agent_cli.paths import path_text, sessions_dir
from agent_cli.session.records import _classify_record
from agent_cli.session.store import (
    conversation_history_files,
    get_session_dir,
    list_sessions,
)
from agent_cli.tools.base import Tool
from agent_cli.tools.result import ToolResult

_SESSIONS_DIR = sessions_dir()

# history is a CORE tool (always registered), so this module must import
# even where SQLite is unavailable. Some locked-down / custom CPython builds
# ship without the ``sqlite3`` extension and (on non-x86_64) can't get the
# ``pysqlite3-binary`` fallback either. Resolve SQLite LAZILY via the
# code_index shim and degrade gracefully (a clear "unavailable" message at
# query time) instead of crashing the whole tool registry at import.


def _sqlite():
    """Return the SQLite module (stdlib or pysqlite3 fallback), or None when
    neither is available on this host."""
    try:
        from agent_cli.code_index._sqlite import sqlite3

        return sqlite3
    except ImportError:
        return None


_COLUMNS = (
    "session",
    "loc",
    "seq",
    "kind",
    "turn",
    "ts",
    "tools",
    "files",
    "author",
    "text",
)


# ── Public entry point ────────────────────────────────────────────


def tool_history(
    args: dict,
    *,
    session_dir: Path | None = None,
    extract_paths: Callable[[list[dict]], list[str]],
) -> ToolResult:
    """Run a SQL query over session history.

    ``args``: ``{query: "SELECT …", sessions?: ["all"] | [<id>, …]}``.
    With no ``query``, returns the schema + example queries + session list so
    the model can discover what to ask. ``session_dir`` scopes the default
    (current session) when ``sessions`` is omitted. ``extract_paths`` fills the
    ``files`` column — ``tools.registry.extract_file_paths``, handed in because
    the registry imports this module (required: no default that would leave
    ``files`` silently empty).
    """
    query = (args.get("query") or "").strip()
    sessions = args.get("sessions")

    if not query:
        return _help(session_dir)

    if _sqlite() is None:
        return ToolResult(
            False,
            error=(
                "history needs SQLite, which this Python build lacks "
                "(no _sqlite3 extension and no pysqlite3 fallback). History "
                "query is unavailable on this host."
            ),
        )

    target_dirs, error = _resolve_session_dirs(sessions, session_dir)
    if error:
        return ToolResult(False, error=error)
    if target_dirs is None:
        return ToolResult(
            True,
            output=(
                'No current session resolved; set `sessions` to "all" or specific '
                "session id(s)."
            ),
        )

    rows = _load_rows(target_dirs, extract_paths=extract_paths)
    conn = _build_db(rows)
    try:
        return _run_sql(conn, query)
    finally:
        conn.close()


# ── Session-dir resolution (which sessions populate the table) ─────


def _resolve_session_dirs(
    sessions: Any, current_session_dir: Path | None
) -> tuple[list[Path] | None, str | None]:
    """Resolve the ``sessions`` selector into directories whose history loads
    into the table. (dirs, error); dirs None = unsatisfiable, [] = none on disk.
    """
    if sessions is None:
        if current_session_dir is None:
            return None, None
        return [Path(current_session_dir)], None

    if not isinstance(sessions, list):
        return (
            None,
            f"sessions must be an array of strings, got {type(sessions).__name__}",
        )

    if "all" in sessions:
        if len(sessions) > 1:
            return None, '`sessions` "all" cannot be combined with specific session ids'
        if not _SESSIONS_DIR.is_dir():
            return [], None
        return [d for d in sorted(_SESSIONS_DIR.iterdir()) if d.is_dir()], None

    dirs: list[Path] = []
    missing: list[str] = []
    for sid in sessions:
        if not isinstance(sid, str):
            return None, f"sessions must contain strings, got {type(sid).__name__}"
        d = _SESSIONS_DIR / sid
        if d.is_dir():
            dirs.append(d)
        else:
            missing.append(sid)
    if missing:
        return None, f"session(s) not found: {missing}"
    return dirs, None


# ── Load records → table rows ──────────────────────────────────────


def _load_rows(
    target_dirs: list[Path], *, extract_paths: Callable[[list[dict]], list[str]]
) -> list[tuple]:
    """Read every history.jsonl under the target dirs into table rows.

    Each record's ``kind``/``tools``/``text`` come from the shared
    ``_classify_record`` and ``files`` from ``extract_paths`` (computed on
    read so any record shape works); ``turn``/``ts``/``author`` from the record.
    """
    rows: list[tuple] = []
    for sdir in target_dirs:
        if not sdir.is_dir():
            continue
        session_id = sdir.name
        # 배치는 session.store 가 안다 — 하니스 작업의 기록은 대화가 아니다.
        for hp in conversation_history_files(sdir):
            rel = path_text(hp.relative_to(sdir))
            try:
                with open(hp, encoding="utf-8") as f:
                    for lineno, raw in enumerate(f, 1):
                        line = raw.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        kind, tools, text = _classify_record(rec)
                        files = extract_paths([rec])
                        turn = rec.get("turn")
                        rows.append(
                            (
                                session_id,
                                f"{session_id}/{rel}:{lineno}",
                                lineno,
                                kind,
                                turn if isinstance(turn, int) else None,
                                rec.get("ts"),
                                " ".join(tools),
                                " ".join(files),
                                rec.get("author"),
                                text,
                            )
                        )
            except OSError:
                continue
    return rows


def _build_db(rows: list[tuple]):
    """Build an in-memory, read-only-enforced ``history`` table.

    Caller guarantees SQLite is available (``_sqlite()`` checked upstream)."""
    sqlite3 = _sqlite()
    conn = sqlite3.connect(":memory:")
    cols = ", ".join(
        f"{c} {'INTEGER' if c in ('seq', 'turn') else 'TEXT'}" for c in _COLUMNS
    )
    conn.execute(f"CREATE TABLE history ({cols})")
    conn.executemany(
        f"INSERT INTO history ({', '.join(_COLUMNS)}) "
        f"VALUES ({', '.join('?' * len(_COLUMNS))})",
        rows,
    )
    conn.commit()
    _apply_read_only(conn, sqlite3)
    return conn


def _apply_read_only(conn, sqlite3) -> None:
    """Best-effort authorizer denying everything but SELECT/READ.

    Belt-and-suspenders only: the SELECT/WITH prefix check + single-statement
    ``execute`` + throwaway in-memory DB are the primary guard. Some SQLite
    builds (notably certain ``pysqlite3`` wheels — the fallback used where the
    stdlib ``sqlite3`` extension is absent) don't expose the authorizer
    constants; there we simply skip it rather than crash, since the primary
    guard already makes writes impossible/harmless."""
    try:
        read_ok = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        }
        ok, deny = sqlite3.SQLITE_OK, sqlite3.SQLITE_DENY
    except AttributeError:
        return
    conn.set_authorizer(lambda action, *_a: ok if action in read_ok else deny)


def _run_sql(conn, query: str) -> ToolResult:
    head = query.lstrip("( \t\n").lstrip().upper()
    if not (head.startswith(("SELECT", "WITH"))):
        return ToolResult(
            False,
            error="Only SELECT queries are allowed (start with SELECT or WITH).",
        )
    try:
        cur = conn.execute(query)
    except _sqlite().DatabaseError as e:
        msg = str(e)
        if "not authorized" in msg:
            msg = "query is not read-only (only SELECT/READ allowed)"
        return ToolResult(False, error=f"SQL error: {msg}")
    col_names = [d[0] for d in cur.description] if cur.description else []
    fetched = cur.fetchall()
    return _format_rows(col_names, fetched)


# ── Result rendering ──────────────────────────────────────────────


def _cell(value: Any) -> str:
    """Render one cell value verbatim (no truncation, no whitespace collapse).
    history returns faithful content; an oversized result is caught by the
    loop's oversized-observation cap (a narrow-it nudge), not silently mangled
    here. The model is expected to project/limit large queries (e.g.
    ``SELECT loc, substr(text,1,200) … LIMIT 30`` for a scan)."""
    return "" if value is None else str(value)


def _format_rows(col_names: list[str], rows: list[tuple]) -> ToolResult:
    if not rows:
        return ToolResult(True, output="No rows.")
    header = f"{len(rows)} row(s)"
    header += f"\ncolumns: {', '.join(col_names)}"
    lines = [header, ""]
    for i, row in enumerate(rows, 1):
        cells = " | ".join(f"{c}={_cell(v)}" for c, v in zip(col_names, row))
        lines.append(f"{i}. {cells}")
    return ToolResult(True, output="\n".join(lines))


# ── No-query help (schema discovery) ──────────────────────────────


def _session_title(meta) -> str:
    """First user message of a session — a short title for the help listing."""
    hp = get_session_dir(meta) / "history.jsonl"
    if not hp.exists():
        return "(no history)"
    try:
        # 우리가 UTF-8 로 쓴 파일이다(`context.store.append_record`) — 로캘과 무관하게 UTF-8 로 읽는다
        for line in hp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("role") == "user":
                content = rec.get("content")
                txt = (content if isinstance(content, str) else "").strip()
                txt = txt.replace("\n", " ")
                return (txt[:60] + "…") if len(txt) > 60 else (txt or "(empty)")
    except Exception:
        pass
    return "(no query)"


_HELP_EXAMPLES = (
    # scan first (project a substr preview so many rows stay small)…
    (
        "SELECT loc, turn, substr(text,1,200) FROM history WHERE kind='observation' "
        "AND files LIKE '%auth.py%' LIMIT 30"
    ),
    # …then fetch the full content of the one row you want
    "SELECT text FROM history WHERE loc='<session>/<file>:<line>'",
    "SELECT text FROM history WHERE author='Alice' AND kind='query'",
    "SELECT DISTINCT session FROM history",
)


def _help(session_dir: Path | None) -> ToolResult:
    schema = "\n".join(
        f"  {c} {'INTEGER' if c in ('seq', 'turn') else 'TEXT'}" for c in _COLUMNS
    )
    examples = "\n".join(f"  {q}" for q in _HELP_EXAMPLES)
    parts = [
        "history: query session history with SQL (read-only SELECT over the",
        "`history` table; pass it as `query`).",
        "",
        "Table `history` (one row per record):",
        schema,
        "",
        (
            "  kind: query=user ask · action=tool-call turn · observation=tool result"
            " · final=complete answer · raw=unparsed · system=system prompt"
        ),
        (
            '  Default scope = current session; set `sessions` to "all" or id(s) for others.'
        ),
        "",
        "Examples:",
        examples,
    ]
    sessions = list_sessions()
    if sessions:
        parts.append("")
        parts.append("Sessions:")
        for s in sessions[:20]:
            parts.append(f"  {s.session_id} [{s.updated_at}] {_session_title(s)}")
    return ToolResult(True, output="\n".join(parts))


class HistoryTool(Tool):
    name = "history"
    group = "Memory"
    #: 지연 (v10.110.0, docs/tool-help/DESIGN.md D1) — 프롬프트엔 이 한 줄과 인자 뼈대,
    #: 전문은 `tool_help`.
    deferred = True
    summary = "Read records that have left your context, such as the full text of an old observation or an earlier session."
    description = (
        "Query the session record with SQL — what has left your context is still "
        "here. `query` is a read-only SELECT over the table `history` (one row per "
        "record): session, loc, seq, kind (query/action/observation/final/raw/"
        "system), turn, ts, tools, files, author, text — `text` is the full content. "
        "Rows come back whole, so project and limit (substr of `text`, a LIMIT) and "
        "fetch the one row you need afterwards. Omit "
        "`query` for the schema, examples and the session list. Default scope is the "
        'current session; `sessions` with "all" or session ids reaches others.'
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": (
                    'SQL SELECT over the `history` table (e.g. "SELECT loc, text '
                    "FROM history WHERE kind='observation' AND files LIKE "
                    "'%auth.py%'\"). Omit to get the schema + examples."
                ),
            },
            "sessions": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    'Which sessions populate the table, as an array: "all" for every '
                    "session, or session ids. Default: current session."
                ),
            },
        },
        "required": [],
    }

    oversized_retry_hint = (
        "re-run a narrower SQL query: add or lower LIMIT, project fewer columns, "
        "or scan with substr(text,1,200) first and then SELECT the full text of "
        "the one row you need."
    )

    def __init__(self, *, extract_paths: Callable[[list[dict]], list[str]]):
        self._extract_paths = extract_paths

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        return tool_history(
            args,
            session_dir=ctx.session_dir if ctx else None,
            extract_paths=self._extract_paths,
        )
