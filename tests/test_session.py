"""Tests for session/store.py — project-local session persistence — and
context/exchanges.py (the last user↔answer pairs read from history)."""

from __future__ import annotations

import json

import pytest

import agent_cli.session.store as session_mod
from agent_cli.context.exchanges import recent_exchanges
from agent_cli.session.store import (
    create_session,
    load_session,
    save_meta,
)


@pytest.fixture(autouse=True)
def _use_tmp_sessions_dir(tmp_path, monkeypatch):
    """Redirect sessions base dir to temp for all tests."""
    monkeypatch.setattr(
        session_mod, "_SESSIONS_DIR", tmp_path / ".agent-cli" / "sessions"
    )


class TestCreateSession:
    def test_creates_with_defaults(self):
        meta = create_session("/tmp/workspace")
        assert meta.workspace == "/tmp/workspace"
        assert meta.session_id
        assert meta.updated_at

    def test_session_id_is_timestamp(self):
        meta = create_session()
        assert meta.session_id.isdigit()

    def test_no_workspace_hash(self):
        """New format: no workspace_hash field."""
        meta = create_session("/tmp/ws")
        assert not hasattr(meta, "workspace_hash") or meta.workspace_hash == ""


class TestSessionIdClaim:
    """v10.127.4: 같은 초에 만든 세션이 한 디렉터리를 쓰지 않는다 — 새 세션은
    디렉터리를 배타적으로 차지하며 태어나고, 이미 있으면 id 를 1 올린다."""

    def test_same_second_gives_two_dirs(self, monkeypatch):
        monkeypatch.setattr(session_mod.time, "time", lambda: 1_800_000_000.5)
        a = create_session("/tmp/ws")
        b = create_session("/tmp/ws")
        assert (a.session_id, b.session_id) == ("1800000000", "1800000001")
        for m in (a, b):
            assert (session_mod._SESSIONS_DIR / m.session_id).is_dir()

    def test_concurrent_callers_all_differ(self, monkeypatch):
        import threading

        monkeypatch.setattr(session_mod.time, "time", lambda: 1_800_000_000.0)
        ids: list[str] = []
        lock = threading.Lock()
        start = threading.Barrier(16)

        def make():
            start.wait()
            sid = create_session("/tmp/ws").session_id
            with lock:
                ids.append(sid)

        threads = [threading.Thread(target=make) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(ids) == 16
        assert len(set(ids)) == 16
        assert all(sid.isdigit() for sid in ids)

    def test_concurrent_processes_all_differ(self, tmp_path):
        """스레드가 아니라 프로세스 — 실제 사고 모양(같은 초에 뜬 ``run`` 여럿)."""
        import os
        import subprocess
        import sys
        from pathlib import Path

        root = tmp_path / "proc-sessions"
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        code = (
            "import sys, agent_cli.session.store as s\n"
            "from pathlib import Path\n"
            "s._SESSIONS_DIR = Path(sys.argv[1])\n"
            "s.time.time = lambda: 1800000000.0\n"
            "print(s.create_session('/tmp/ws').session_id)\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(root)],
                stdout=subprocess.PIPE,
                text=True,
                env=env,
                cwd=tmp_path,
            )
            for _ in range(6)
        ]
        ids = [p.communicate(timeout=60)[0].strip() for p in procs]
        assert all(p.returncode == 0 for p in procs)
        assert len(set(ids)) == 6
        assert sorted(d.name for d in root.iterdir()) == sorted(ids)

    def test_gives_up_after_the_cap(self, monkeypatch):
        monkeypatch.setattr(session_mod.time, "time", lambda: 1_800_000_000.0)
        monkeypatch.setattr(session_mod, "_ID_CLAIM_ATTEMPTS", 3)
        for _ in range(3):
            create_session("/tmp/ws")
        with pytest.raises(RuntimeError, match="no free session id"):
            create_session("/tmp/ws")

    def test_resume_reuses_the_existing_dir(self, monkeypatch):
        """``--resume`` 은 ``load_session`` 길 — 새 id 를 차지하지 않는다."""
        monkeypatch.setattr(session_mod.time, "time", lambda: 1_800_000_000.0)
        meta = create_session("/tmp/ws")
        save_meta(meta)
        before = sorted(p.name for p in session_mod._SESSIONS_DIR.iterdir())
        loaded = load_session(meta.session_id)
        save_meta(loaded)
        assert session_mod.get_session_dir(loaded).name == meta.session_id
        assert sorted(p.name for p in session_mod._SESSIONS_DIR.iterdir()) == before


class TestLoadSession:
    def test_unknown_meta_keys_are_dropped(self, tmp_path):
        """v10.3.0 전 세션은 메타에 ``dialect`` 를 적었다 — 더 이상 읽지
        않으며, 모르는 키가 있어도 로드는 된다."""
        sid = "1700000000"
        d = session_mod._SESSIONS_DIR / sid
        d.mkdir(parents=True, exist_ok=True)
        (d / "session.jsonl").write_text(
            json.dumps(
                {
                    "_meta": {
                        "session_id": sid,
                        "workspace": "/tmp",
                        "updated_at": "2026-01-01 00:00:00",
                        "dialect": "xml_fc",
                    }
                }
            )
            + "\n"
        )
        loaded = load_session(sid)
        assert loaded is not None
        assert not hasattr(loaded, "dialect")

    def test_load_existing(self, tmp_path):
        meta = create_session("/tmp/ws")
        save_meta(meta)
        loaded = load_session(meta.session_id)
        assert loaded is not None
        assert loaded.session_id == meta.session_id

    def test_load_nonexistent(self, tmp_path):
        assert load_session("999999999") is None


class TestRecentExchanges:
    """Resume needs to surface the last N user↔assistant pairs from
    history.jsonl so the user can pick up without scrolling. Tool calls,
    observations, and intermediate thoughts are noise here — only the
    user's actual queries paired with the assistant's final answer
    matter."""

    def _write(self, path, entries):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n",
            encoding="utf-8",
        )

    def test_missing_file_returns_empty(self, tmp_path):
        assert recent_exchanges(tmp_path / "missing.jsonl") == []

    def test_the_recorded_shape_pairs_with_its_last_complete(self, tmp_path):
        """실제 기록 모양 — 방언이 쓰는 ops 레코드(호출 응답·종결 레코드). 되돌려진 `complete`
        (열린 항목 독촉)도 종결 레코드를 남기므로 요청의 답은 그 요청 뒤 **마지막** 종결 레코드다."""
        from agent_cli.dialects.engine import Dialect
        from agent_cli.dialects.specs.json_fc import JSON_FC

        d = Dialect(JSON_FC)
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Run ls"},
                d.serialize_assistant_for_history(
                    'List it.\n[{"action": "shell", "command": "ls"}]'
                ),
                {"role": "user", "tool": "shell", "content": "a\nb"},
                d.serialize_terminal_for_history("", "first try", ["u-1"]),
                {"role": "user", "content": "Observation: u-2 is still open"},
                d.serialize_terminal_for_history("", "Listed 2 files", ["u-1", "u-2"]),
                {"role": "user", "content": "Then?"},
            ],
        )
        assert recent_exchanges(path) == [
            ("Run ls", "(no completion)"),
            ("Then?", "(no completion)"),
        ]

    def test_simple_pair(self, tmp_path):
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Hi"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "Hello!"},
                },
            ],
        )
        assert recent_exchanges(path) == [("Hi", "Hello!")]

    def test_skips_tool_observations(self, tmp_path):
        """Observations look like role=user but they're tool results,
        not real queries. They must not pair with completes."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Run ls"},
                {
                    "role": "assistant",
                    "action": "shell",
                    "action_input": {"command": "ls"},
                },
                {"role": "user", "content": "Observation: file1\nfile2"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "Listed 2 files"},
                },
            ],
        )
        assert recent_exchanges(path) == [("Run ls", "Listed 2 files")]

    def test_skips_structured_tool_results(self, tmp_path):
        """role=user with a `tool` field is a tool result message —
        also not a real user query."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Read foo"},
                {
                    "role": "user",
                    "tool": "read_file",
                    "args": {"path": "foo"},
                    "content": "..file contents..",
                },
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "Done"},
                },
            ],
        )
        assert recent_exchanges(path) == [("Read foo", "Done")]

    def test_interrupted_query_marked(self, tmp_path):
        """A user query with no matching complete (e.g. user pressed
        Ctrl+C, or max_turns hit) closes as '(no completion)' so it's
        still visible on resume."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "First Q"},
                {
                    "role": "assistant",
                    "action": "shell",
                    "action_input": {"command": "ls"},
                },
                {"role": "user", "content": "Second Q"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "Done with second"},
                },
            ],
        )
        assert recent_exchanges(path) == [
            ("First Q", "(no completion)"),
            ("Second Q", "Done with second"),
        ]

    def test_trailing_pending_at_eof(self, tmp_path):
        """A pending query at EOF (no complete after) also surfaces."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Only Q"},
                {
                    "role": "assistant",
                    "action": "shell",
                    "action_input": {"command": "ls"},
                },
            ],
        )
        assert recent_exchanges(path) == [("Only Q", "(no completion)")]

    def test_returns_only_last_n(self, tmp_path):
        path = tmp_path / "history.jsonl"
        entries = []
        for i in range(15):
            entries.append({"role": "user", "content": f"Q{i}"})
            entries.append(
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": f"A{i}"},
                }
            )
        self._write(path, entries)
        result = recent_exchanges(path, n=10)
        assert len(result) == 10
        assert result[0] == ("Q5", "A5")
        assert result[-1] == ("Q14", "A14")

    def test_n_zero_returns_all(self, tmp_path):
        """n<=0 disables truncation — useful for callers that want the
        full pair list (tests, debug dumps)."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Q1"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "A1"},
                },
                {"role": "user", "content": "Q2"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "A2"},
                },
            ],
        )
        assert recent_exchanges(path, n=0) == [("Q1", "A1"), ("Q2", "A2")]

    def test_malformed_lines_skipped(self, tmp_path):
        """A corrupted JSON line in the middle must not abort the scan
        — just drop the bad line and keep going."""
        path = tmp_path / "history.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"role": "user", "content": "Q1"})
            + "\n"
            + "{not valid json\n"
            + "\n"  # blank line should also skip
            + json.dumps(
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "A1"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        assert recent_exchanges(path) == [("Q1", "A1")]

    def test_complete_with_string_action_input(self, tmp_path):
        """Some legacy/edge runs emit action_input as a bare string
        instead of {result: ...}. Render that string as the answer."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": "Q"},
                {"role": "assistant", "action": "complete", "action_input": "bare A"},
            ],
        )
        assert recent_exchanges(path) == [("Q", "bare A")]

    def test_system_user_messages_filtered(self, tmp_path):
        """Loop-emitted role=user messages (retry hints, interrupt
        notice) must NOT pair with completes — they aren't real user
        input. The unified prefix list lives at
        ``agent_cli.dialects.all_system_user_prefixes()``; new
        system-injected prefixes from a dialect plugin extend that
        list automatically."""
        from agent_cli.constants import INTERRUPT_NOTICE
        from agent_cli.dialects.engine import Dialect
        from agent_cli.dialects.specs.json_fc import JSON_FC

        # Use the plugin's static fallback messages directly so the
        # test exercises the actual production retry-hint strings.
        react = Dialect(JSON_FC)
        retry_no_json = react.static_retry_hint_no_json()
        retry_no_action = react.static_retry_hint_no_action()

        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {"role": "user", "content": retry_no_json},
                {"role": "user", "content": "Real question"},
                {"role": "user", "content": retry_no_action},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "Real answer"},
                },
                {"role": "user", "content": INTERRUPT_NOTICE},
            ],
        )
        # Only the real Q/A pair survives — both retry hints and the
        # interrupt notice are filtered out.
        assert recent_exchanges(path) == [("Real question", "Real answer")]

    def test_complete_without_pending_query_skipped(self, tmp_path):
        """A `complete` with no pending user query (e.g. corrupted file
        starting mid-stream) is dropped rather than producing a phantom
        pair."""
        path = tmp_path / "history.jsonl"
        self._write(
            path,
            [
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "phantom"},
                },
                {"role": "user", "content": "real Q"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "real A"},
                },
            ],
        )
        assert recent_exchanges(path) == [("real Q", "real A")]


class TestSessionSummary:
    """``session_summary`` replaces the removed ``query`` meta field — it
    reads the LAST user request + result from the session's history."""

    def _write_history(self, meta, lines):
        d = session_mod._SESSIONS_DIR / meta.session_id
        d.mkdir(parents=True, exist_ok=True)
        (d / "history.jsonl").write_text(
            "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8"
        )

    def test_last_user_and_complete(self):
        from agent_cli.context.exchanges import session_summary

        meta = create_session("/tmp/ws")
        self._write_history(
            meta,
            [
                {"role": "user", "content": "first task"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "first done"},
                },
                {"role": "user", "content": "build the game"},
                {
                    "role": "assistant",
                    "action": "complete",
                    "action_input": {"result": "game built"},
                },
            ],
        )
        # last pair, not first
        assert session_summary(meta) == ("build the game", "game built")

    def test_in_progress_run_marked(self):
        from agent_cli.context.exchanges import session_summary

        meta = create_session("/tmp/ws")
        self._write_history(meta, [{"role": "user", "content": "do X"}])
        user, result = session_summary(meta)
        assert user == "do X"
        assert result == "(no completion)"

    def test_no_history_returns_empty(self):
        from agent_cli.context.exchanges import session_summary

        meta = create_session("/tmp/ws")  # no history.jsonl written
        assert session_summary(meta) == ("", "")


class TestQueryFieldRemoved:
    """The legacy ``query`` meta field is gone — session_summary replaces it.
    Pin its absence so it isn't accidentally reintroduced (and so a stray
    write doesn't silently bloat session.jsonl)."""

    def test_save_meta_writes_no_query_key(self):
        meta = create_session("/tmp/ws")
        save_meta(meta)
        path = session_mod._SESSIONS_DIR / meta.session_id / "session.jsonl"
        data = json.loads(path.read_text())
        assert "query" not in data["_meta"]

    def test_session_meta_has_no_query_field(self):
        import dataclasses

        fields = {f.name for f in dataclasses.fields(create_session("/tmp/ws"))}
        assert "query" not in fields


class TestRoomTitle:
    """v10.71.0: ``--title`` 이 세션 메타에 남는다 — 있을 때만 키를 적고, 없는 옛 메타는
    빈 제목으로 읽히며, resume 에 ``--title`` 이 없으면 저장값을 지키고 있으면 바꾼다."""

    def test_meta_round_trip_and_absent_key(self):
        meta = create_session("/tmp/ws")
        save_meta(meta)
        raw = json.loads(
            (session_mod._SESSIONS_DIR / meta.session_id / "session.jsonl").read_text()
        )
        assert "title" not in raw["_meta"]
        assert load_session(meta.session_id).title == ""
        meta.title = "GLM — bench rerun"
        save_meta(meta)
        raw = json.loads(
            (session_mod._SESSIONS_DIR / meta.session_id / "session.jsonl").read_text()
        )
        assert raw["_meta"]["title"] == "GLM — bench rerun"
        assert load_session(meta.session_id).title == "GLM — bench rerun"

    def test_apply_title_keeps_saved_when_empty(self):
        from agent_cli.main import _apply_title

        meta = create_session("/tmp/ws")
        meta.title = "kept"
        _apply_title(meta, "")
        assert meta.title == "kept"
        _apply_title(meta, "  new title  ")
        assert meta.title == "new title"

    def test_run_and_web_expose_the_flag(self):
        from typer.main import get_command

        from agent_cli.main import app

        cmds = get_command(app).commands
        for name in ("run", "web"):
            opts = {o for p in cmds[name].params for o in getattr(p, "opts", [])}
            assert "--title" in opts, name
