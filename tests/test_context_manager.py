"""Tests for ContextManager (FIFO + history.jsonl)."""

import json
from typing import ClassVar

import pytest

from agent_cli.context.manager import ContextManager
from agent_cli.context.render import render_history_message
from agent_cli.session.records import _classify_record, iter_record_ops

# ── Fixtures ──────────────────────────────────────────


@pytest.fixture
def session_dir(tmp_path):
    return tmp_path / "sessions" / "test-session"


@pytest.fixture
def ctx(session_dir):
    return ContextManager(session_dir, max_context_tokens=10000)


def _add(ctx, msg):
    """Add a message, then run flow-1's preventive pass at the budget
    threshold. Mirrors the pre-flow-1 inline trigger: compaction/FIFO now
    fires from the loop's per-call ``ensure_within``, not from ``add``."""
    ctx.add(msg)
    ctx.ensure_within(ctx.max_context_tokens)


class TestCompactionRatio:
    """Live-tunable compaction target ratio (web slider). Default 1.0
    (v10.11.0 — compact when a generation is cut by the window), clamped to
    [0.5, 1.0] on both construction and set."""

    def test_default(self, tmp_path):
        assert ContextManager(tmp_path).compaction_ratio == 1.0

    def test_construction_clamps(self, tmp_path):
        assert ContextManager(tmp_path, compaction_ratio=2.0).compaction_ratio == 1.0
        assert ContextManager(tmp_path, compaction_ratio=0.1).compaction_ratio == 0.5

    def test_set_clamps_and_returns_stored(self, tmp_path):
        ctx = ContextManager(tmp_path)
        assert ctx.set_compaction_ratio(0.6) == 0.6
        assert ctx.compaction_ratio == 0.6
        assert ctx.set_compaction_ratio(1.5) == 1.0  # over-cap → max
        assert ctx.set_compaction_ratio(0.2) == 0.5  # under → min


@pytest.fixture
def wf():
    """json_fc dialect used by the record-render tests.

    ``render_history_message`` takes the dialect as a parameter so the
    assistant branch can delegate to ``render_assistant_from_history``. Tests
    against the plugin's behavior live in ``test_dialects_json_fc``;
    here we only need a real plugin that produces the same string
    shapes the legacy free function used to."""
    from agent_cli.dialects import get as get_dialect

    return get_dialect("json_fc")


# ── FIFO Behavior ─────────────────────────────────────


class TestFIFO:
    def test_add_and_get(self, ctx):
        _add(ctx, {"role": "user", "content": "hello"})
        _add(
            ctx,
            {
                "role": "assistant",
                "thought": "greeting",
                "action": "complete",
                "action_input": {"result": "hi"},
            },
        )
        msgs = ctx.get_messages()
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[1]["role"] == "assistant"

    def test_fifo_eviction(self, session_dir):
        """When cache exceeds token budget, oldest messages are evicted."""
        # Each "msg-N" message is 5 tokens. Budget 25 holds 5, so 7 → 5.
        ctx = ContextManager(session_dir, max_context_tokens=25)
        for i in range(7):
            _add(ctx, {"role": "user", "content": f"msg-{i}"})
        msgs = ctx.get_raw_messages()
        assert len(msgs) == 5
        assert msgs[0]["content"] == "msg-2"
        assert msgs[-1]["content"] == "msg-6"

    def test_fifo_preserves_order(self, session_dir):
        """Eviction preserves chronological order."""
        # Each "u-N" message is 4 tokens. Budget 20 holds 5, so 6 → 5.
        ctx = ContextManager(session_dir, max_context_tokens=20)
        for i in range(6):
            _add(ctx, {"role": "user", "content": f"u{i}"})
        raw = ctx.get_raw_messages()
        assert len(raw) == 5
        assert raw[0]["content"] == "u1"  # u0 evicted

    def test_empty_session(self, ctx):
        assert ctx.get_messages() == []
        assert ctx.get_raw_messages() == []


# ── history.jsonl Persistence ─────────────────────────


class TestHistoryPersistence:
    def test_append_creates_file(self, ctx):
        _add(ctx, {"role": "user", "content": "first"})
        assert ctx.history_path.is_file()

    def test_append_only(self, ctx):
        _add(ctx, {"role": "user", "content": "msg1"})
        _add(ctx, {"role": "user", "content": "msg2"})
        lines = ctx.history_path.read_text().strip().split("\n")
        assert len(lines) == 2
        assert json.loads(lines[0])["content"] == "msg1"
        assert json.loads(lines[1])["content"] == "msg2"

    def test_history_not_truncated_by_fifo(self, session_dir):
        """history.jsonl keeps all messages even when FIFO evicts."""
        # Each "msg-N" is 5 tokens. Budget 25 holds 5.
        ctx = ContextManager(session_dir, max_context_tokens=25)
        for i in range(10):
            _add(ctx, {"role": "user", "content": f"msg-{i}"})
        lines = ctx.history_path.read_text().strip().split("\n")
        assert len(lines) == 10  # All 10 messages persisted
        assert len(ctx.get_raw_messages()) == 5  # Only 5 in cache

    def test_unicode_content(self, ctx):
        _add(ctx, {"role": "user", "content": "한글 테스트 🚀"})
        lines = ctx.history_path.read_text().strip().split("\n")
        restored = json.loads(lines[0])
        assert restored["content"] == "한글 테스트 🚀"

    def test_append_recreates_session_dir_if_removed(self, session_dir):
        """If the session dir is wiped between ctx construction and the
        first write (external `rm -rf .agent-cli/sessions/`, parallel
        cleanup, etc.), ``_append_to_history`` must defensively
        re-mkdir rather than crash with FileNotFoundError. This guards
        the parallel delegate path where 8 worker contexts all share
        the parent session tree and a stale cleanup can race the first
        history flush."""
        import shutil

        ctx = ContextManager(session_dir, max_context_tokens=1000)
        assert session_dir.is_dir()
        # Simulate external rm -rf between ctx init and first write.
        shutil.rmtree(session_dir)
        assert not session_dir.is_dir()
        # First write should resurrect the dir + succeed without
        # raising. Without the defensive mkdir this would raise
        # FileNotFoundError on the open().
        _add(ctx, {"role": "user", "content": "post-rm"})
        assert (session_dir / "history.jsonl").is_file()
        lines = (session_dir / "history.jsonl").read_text().strip().split("\n")
        assert json.loads(lines[0])["content"] == "post-rm"

    def test_append_recreates_dir_wiped_mid_session(self, session_dir):
        """Same guard, mid-session: the dir vanishes AFTER successful writes
        (the mkdir now lives in the failure path, so this proves the retry
        covers later adds too — not just the first)."""
        import shutil

        ctx = ContextManager(session_dir, max_context_tokens=1000)
        _add(ctx, {"role": "user", "content": "before"})
        shutil.rmtree(session_dir)
        _add(ctx, {"role": "user", "content": "after"})
        lines = (session_dir / "history.jsonl").read_text().strip().split("\n")
        # fresh file after the wipe: only the post-wipe record
        assert json.loads(lines[0])["content"] == "after"


# ── Session Resume ────────────────────────────────────


class TestSessionResume:
    def test_resume_restores_cache(self, session_dir):
        # Write session
        ctx1 = ContextManager(session_dir, max_context_tokens=25)
        for i in range(3):
            ctx1.add({"role": "user", "content": f"msg-{i}"})

        # Resume session
        ctx2 = ContextManager(session_dir, max_context_tokens=25, resume=True)
        raw = ctx2.get_raw_messages()
        assert len(raw) == 3
        assert raw[0]["content"] == "msg-0"
        assert raw[2]["content"] == "msg-2"

    def test_resume_does_not_drop_by_its_own_budget(self, session_dir):
        """Resume loads the whole slice even past the budget — the first call's
        ``ensure_within`` decides (F1; 종전: 예산 15 에서 최근 3개만)."""
        ctx1 = ContextManager(session_dir, max_context_tokens=15)
        for i in range(10):
            ctx1.add({"role": "user", "content": f"msg-{i}"})

        ctx2 = ContextManager(session_dir, max_context_tokens=15, resume=True)
        raw = ctx2.get_raw_messages()
        assert [m["content"] for m in raw] == [f"msg-{i}" for i in range(10)]

    def test_resume_continues_append(self, session_dir):
        """After resume, new messages append to existing history."""
        ctx1 = ContextManager(session_dir, max_context_tokens=25)
        ctx1.add({"role": "user", "content": "old"})

        ctx2 = ContextManager(session_dir, max_context_tokens=25, resume=True)
        ctx2.add({"role": "user", "content": "new"})

        lines = ctx2.history_path.read_text().strip().split("\n")
        assert len(lines) == 2
        assert json.loads(lines[0])["content"] == "old"
        assert json.loads(lines[1])["content"] == "new"

    def test_resume_no_file(self, session_dir):
        """Resume with no history file starts empty."""
        ctx = ContextManager(session_dir, max_context_tokens=25, resume=True)
        assert ctx.get_raw_messages() == []

    def test_resume_handles_corrupt_lines(self, session_dir):
        """Corrupt JSON lines are skipped during restore."""
        session_dir.mkdir(parents=True, exist_ok=True)
        history_path = session_dir / "history.jsonl"
        history_path.write_text(
            '{"role":"user","content":"good"}\n'
            "NOT JSON\n"
            '{"role":"user","content":"also good"}\n'
        )
        ctx = ContextManager(session_dir, max_context_tokens=25, resume=True)
        raw = ctx.get_raw_messages()
        assert len(raw) == 2
        assert raw[0]["content"] == "good"
        assert raw[1]["content"] == "also good"


# ── Natural Language Conversion ───────────────────────


def _render_one(msg: dict, dialect) -> dict:
    """A text dialect renders one record as exactly one request message."""
    [rendered] = render_history_message(msg, dialect, index=0, assistant_index=None)
    return rendered


def _parse_json_fc(content: str):
    """json_fc 렌더('thought\n\n[array]')를 (thought, ops-list) 로 분해."""
    if "\n\n" in content:
        thought, body = content.split("\n\n", 1)
    else:
        thought, body = None, content
    return thought, json.loads(body)


class TestNaturalLanguageConversion:
    def test_user_input(self, wf):
        msg = {"role": "user", "content": "인증 시스템을 리팩토링 해줘"}
        result = _render_one(msg, wf)
        assert result["role"] == "user"
        assert result["content"] == "인증 시스템을 리팩토링 해줘"

    def test_assistant_tool_call(self, wf):
        msg = {
            "role": "assistant",
            "thought": "auth.py를 읽어 구조를 파악해야 한다",
            "ops": [{"action": "read_file", "action_input": {"path": "src/auth.py"}}],
        }
        result = _render_one(msg, wf)
        assert result["role"] == "assistant"
        # json_fc 는 ops 레코드를 캐노니컬(산문+배열)로 재방출 — live/resume
        # 어느 경로든 모델이 같은 emission shape 를 본다.
        thought, ops = _parse_json_fc(result["content"])
        assert thought == "auth.py를 읽어 구조를 파악해야 한다"
        assert ops == [{"action": "read_file", "path": "src/auth.py"}]

    def test_assistant_complete(self, wf):
        msg = {
            "role": "assistant",
            "thought": "모든 작업이 완료되었다",
            "ops": [
                {"action": "complete", "action_input": {"result": "JWT 리팩토링 완료"}}
            ],
        }
        result = _render_one(msg, wf)
        assert result["role"] == "assistant"
        # complete 도 같은 wire shape — 특례 없음.
        _, ops = _parse_json_fc(result["content"])
        assert ops == [{"action": "complete", "result": "JWT 리팩토링 완료"}]

    def test_assistant_delegate(self, wf):
        msg = {
            "role": "assistant",
            "thought": "explorer에게 의존성 분석을 위임하겠다",
            "ops": [
                {
                    "action": "delegate",
                    "action_input": {
                        "tasks": [{"task": "auth.py 의존성 조사", "agent": "explorer"}]
                    },
                }
            ],
        }
        result = _render_one(msg, wf)
        _, ops = _parse_json_fc(result["content"])
        assert ops[0]["action"] == "delegate"
        assert ops[0]["tasks"][0]["agent"] == "explorer"

    def test_assistant_shell(self, wf):
        msg = {
            "role": "assistant",
            "thought": "테스트를 실행하겠다",
            "ops": [
                {"action": "shell", "action_input": {"command": "pytest tests/ -v"}}
            ],
        }
        result = _render_one(msg, wf)
        _, ops = _parse_json_fc(result["content"])
        assert ops == [{"action": "shell", "command": "pytest tests/ -v"}]

    def test_assistant_run_skill(self, wf):
        msg = {
            "role": "assistant",
            "thought": "코드를 요약하겠다",
            "ops": [
                {
                    "action": "run_skill",
                    "action_input": {"name": "summarize", "arguments": "src/"},
                }
            ],
        }
        result = _render_one(msg, wf)
        _, ops = _parse_json_fc(result["content"])
        assert ops[0]["action"] == "run_skill"
        assert ops[0]["name"] == "summarize"
        assert ops[0]["arguments"] == "src/"

    def test_observation_read_file(self, wf):
        # Tool-result records carry NO args (history.jsonl stores only
        # {role, tool, success, content}); the header is just ``[tool]`` and
        # the body is the result content. The old ``args: {path}`` here was a
        # shape that never occurs — it masked the wire-key-prefix regression.
        msg = {
            "role": "user",
            "tool": "read_file",
            "content": "import hashlib\nclass AuthManager:\n    pass",
        }
        result = _render_one(msg, wf)
        assert result["role"] == "user"
        assert "[read_file]" in result["content"]
        assert "import hashlib" in result["content"]

    def test_observation_with_artifact(self, wf):
        msg = {
            "role": "user",
            "tool": "delegate",
            "agent": "explorer",
            "content": "auth.py는 3곳에서 import됨",
            "artifact": "delegate_explorer_b7c1_20260405T143045567/",
        }
        result = _render_one(msg, wf)
        assert "[delegate]" in result["content"]
        assert "auth.py는 3곳에서 import됨" in result["content"]
        assert "→ delegate_explorer_b7c1_20260405T143045567/" in result["content"]

    def test_observation_shell(self, wf):
        msg = {
            "role": "user",
            "tool": "shell",
            "content": "12 passed, 1 failed",
        }
        result = _render_one(msg, wf)
        assert "[shell]" in result["content"]
        assert "12 passed, 1 failed" in result["content"]

    def test_assistant_no_thought(self, wf):
        """Assistant record with action but no thought field — the
        re-emit substitutes an empty string for thought so the wire
        shape stays uniform across recoveries (3-field JSON object
        with empty defaults vs full content)."""
        msg = {
            "role": "assistant",
            "ops": [{"action": "read_file", "action_input": {"path": "test.py"}}],
        }
        result = _render_one(msg, wf)
        # thought 없는 레코드 — json_fc 는 배열만 렌더 (산문 슬롯 생략)
        assert json.loads(result["content"]) == [
            {"action": "read_file", "path": "test.py"}
        ]

    def test_assistant_plain_content(self, wf):
        """Fallback: assistant message with only content field."""
        msg = {"role": "assistant", "content": "plain response"}
        result = _render_one(msg, wf)
        assert result["content"] == "plain response"


# ── Fork Support ──────────────────────────────────────


class TestFork:
    def test_fork_copies_history(self, session_dir, tmp_path):
        ctx = ContextManager(session_dir, max_context_tokens=25)
        _add(ctx, {"role": "user", "content": "parent msg 1"})
        _add(
            ctx,
            {
                "role": "assistant",
                "thought": "ok",
                "action": "complete",
                "action_input": {"result": "done"},
            },
        )

        target = tmp_path / "delegate_coder_abc_123"
        copied_path = ctx.fork_context_to(target)

        assert copied_path.is_file()
        lines = copied_path.read_text().strip().split("\n")
        assert len(lines) == 2
        assert json.loads(lines[0])["content"] == "parent msg 1"

    def test_fork_then_resume(self, session_dir, tmp_path):
        """Forked history can be used to create a new ContextManager."""
        ctx = ContextManager(session_dir, max_context_tokens=25)
        _add(ctx, {"role": "user", "content": "parent msg"})

        target = tmp_path / "delegate_test"
        ctx.fork_context_to(target)

        child = ContextManager(target, max_context_tokens=25, resume=True)
        assert len(child.get_raw_messages()) == 1
        assert child.get_raw_messages()[0]["content"] == "parent msg"

        # Child can append
        child.add({"role": "user", "content": "child msg"})
        assert len(child.get_raw_messages()) == 2

        # Parent unaffected
        assert len(ctx.get_raw_messages()) == 1

    def test_fork_empty_history(self, session_dir, tmp_path):
        """Fork with no history creates empty target."""
        ctx = ContextManager(session_dir, max_context_tokens=25)
        target = tmp_path / "delegate_empty"
        copied_path = ctx.fork_context_to(target)
        # File doesn't exist since source doesn't exist
        assert not copied_path.is_file()


# ── get_messages Integration ──────────────────────────


class TestGetMessagesIntegration:
    def test_full_conversation_flow(self, session_dir):
        """Simulate a realistic conversation and verify output."""
        ctx = ContextManager(session_dir, max_context_tokens=10000)
        _add(ctx, {"role": "user", "content": "auth.py를 리팩토링 해줘"})
        _add(
            ctx,
            {
                "role": "assistant",
                "thought": "현재 구조를 파악하기 위해 auth.py를 읽겠다",
                "ops": [
                    {
                        "action": "read_file",
                        "action_input": {"path": "src/auth.py"},
                    }
                ],
            },
        )
        _add(
            ctx,
            {
                "role": "user",
                "tool": "read_file",
                "content": "class AuthManager:\n    pass",
            },
        )
        _add(
            ctx,
            {
                "role": "assistant",
                "thought": "리팩토링이 완료되었다",
                "ops": [
                    {
                        "action": "complete",
                        "action_input": {"result": "AuthManager 리팩토링 완료"},
                    }
                ],
            },
        )

        msgs = ctx.get_messages()
        assert len(msgs) == 4
        assert msgs[0] == {"role": "user", "content": "auth.py를 리팩토링 해줘"}
        # Assistant turns round-trip back to json_fc 캐노니컬 (산문+배열).
        _, ops_call = _parse_json_fc(msgs[1]["content"])
        assert ops_call == [{"action": "read_file", "path": "src/auth.py"}]
        # Observation stays in natural-language ``[tool]`` header form; the
        # tool-result record carries no args, so no path label here.
        assert "[read_file]" in msgs[2]["content"]
        assert "class AuthManager" in msgs[2]["content"]
        # complete 도 같은 wire shape.
        _, ops_done = _parse_json_fc(msgs[3]["content"])
        assert ops_done == [
            {"action": "complete", "result": "AuthManager 리팩토링 완료"}
        ]

    def test_artifact_paths_preserved_in_messages(self, ctx):
        """Artifact paths from observations appear in get_messages output."""
        _add(
            ctx,
            {
                "role": "user",
                "tool": "delegate",
                "agent": "coder",
                "content": "구현 완료",
                "artifact": "delegate_coder_f1a9_20260405T143230456/",
            },
        )
        msgs = ctx.get_messages()
        assert "delegate_coder_f1a9_20260405T143230456/" in msgs[0]["content"]


# ── dialect attachment ────────────────────────────


class TestDialectAttachment:
    """ContextManager owns a dialect plugin per instance.

    H4 attaches a plugin to each ctx so ``get_messages()`` can route the
    history → message conversion through the plugin without the
    surrounding code having to thread the plugin through every call.
    Default fallback covers headless / test paths that don't pass one
    explicitly.
    """

    def test_default_falls_back_to_json_fc(self, session_dir):
        ctx = ContextManager(session_dir, max_context_tokens=1000)
        assert ctx.dialect.name == "json_fc"

    def test_explicit_dialect_is_kept(self, session_dir):
        from agent_cli.dialects import get as get_dialect

        plugin = get_dialect("xml_fc")
        ctx = ContextManager(session_dir, max_context_tokens=1000, dialect=plugin)
        # Identity, not just equality — the same instance the caller
        # passed in must survive on the ctx.
        assert ctx.dialect is plugin

    def test_custom_plugin_instance_attached_unchanged(self, session_dir):
        """A non-registered plugin (e.g. a test stand-in) is accepted.

        Pinning the contract that ContextManager doesn't validate the
        plugin against the registry — it just trusts what's passed and
        falls back only when ``None`` is given. Lets tests pass fakes
        without touching the global registry.
        """

        class _StubFormat:
            name = "_stub"

        stub = _StubFormat()
        ctx = ContextManager(session_dir, max_context_tokens=1000, dialect=stub)
        assert ctx.dialect is stub


# ── history.jsonl retrieval enrich (history JSON query) ──


class TestClassifyRecord:
    """`_classify_record` derives (kind, tools, text) from record shape — the
    single source the write-time enrich AND history's on-read query share."""

    def test_query(self):
        kind, tools, text = _classify_record(
            {"role": "user", "content": "[Alice]: write X", "author": "Alice"}
        )
        assert kind == "query"
        assert tools == []
        assert text == "write X"  # [author]: label stripped

    def test_query_no_author_raw_text(self):
        kind, _t, text = _classify_record({"role": "user", "content": "just do it"})
        assert kind == "query" and text == "just do it"

    def test_observation(self):
        kind, tools, text = _classify_record(
            {"role": "user", "tool": "shell", "content": "Observation: out"}
        )
        assert kind == "observation"
        assert tools == ["shell"]
        assert text == "out"  # "Observation: " prefix stripped

    def test_action(self):
        kind, tools, text = _classify_record(
            {
                "role": "assistant",
                "thought": "read it",
                "ops": [{"action": "read_file", "action_input": {"path": "a.py"}}],
            }
        )
        assert kind == "action"
        assert tools == ["read_file"]
        assert "read it" in text and "read_file" in text and "a.py" in text

    def test_final(self):
        kind, tools, text = _classify_record(
            {
                "role": "assistant",
                "thought": "done",
                "ops": [
                    {"action": "complete", "action_input": {"result": "the answer"}}
                ],
            }
        )
        assert kind == "final"
        assert tools == ["complete"]
        assert "the answer" in text

    def test_raw_assistant(self):
        kind, tools, text = _classify_record(
            {"role": "assistant", "content": "leftover NO_JSON"}
        )
        assert kind == "raw" and tools == [] and text == "leftover NO_JSON"

    def test_system(self):
        kind, _t, _x = _classify_record({"role": "system", "content": "sys"})
        assert kind == "system"


class TestHistoryEnrich:
    """add() persists enriched records (kind/turn/ts/tools/text) to
    history.jsonl while the cache / LLM path stays the round-trip shape."""

    def test_history_line_carries_enrich_keys(self, ctx):
        ctx.set_turn(2)
        ctx.add({"role": "user", "content": "[Bob]: hi", "author": "Bob"})
        line = ctx.history_path.read_text().strip().splitlines()[-1]
        rec = json.loads(line)
        assert rec["kind"] == "query"
        assert rec["turn"] == 2
        assert rec["author"] == "Bob"
        assert rec["text"] == "hi"
        assert rec["tools"] == []
        assert rec.get("ts")  # timestamp present

    def test_set_turn_stamps_subsequent_records(self, ctx):
        ctx.set_turn(0)
        ctx.add({"role": "user", "content": "q"})
        ctx.set_turn(5)
        ctx.add({"role": "assistant", "thought": "t", "ops": [{"action": "shell"}]})
        recs = [json.loads(ln) for ln in ctx.history_path.read_text().splitlines()]
        assert recs[0]["turn"] == 0 and recs[0]["kind"] == "query"
        assert recs[1]["turn"] == 5 and recs[1]["kind"] == "action"

    def test_cache_and_llm_path_unaffected_by_enrich(self, ctx):
        # enrich is file-only — get_messages returns clean {role, content}.
        ctx.add({"role": "user", "content": "[Bob]: hi", "author": "Bob"})
        msgs = ctx.get_messages()
        assert all(set(m.keys()) <= {"role", "content"} for m in msgs)


# ── iter_record_ops: the single reader for both assistant record shapes ──


class TestIterRecordOps:
    def test_multi_op_record(self):
        rec = {
            "role": "assistant",
            "thought": "t",
            "ops": [
                {"action": "read_file", "action_input": {"path": "a.py"}},
                {"action": "shell", "action_input": {"command": "ls"}},
            ],
        }
        assert iter_record_ops(rec) == [
            ("read_file", {"path": "a.py"}),
            ("shell", {"command": "ls"}),
        ]

    def test_singular_legacy_record(self):
        rec = {
            "role": "assistant",
            "thought": "t",
            "action": "shell",
            "action_input": {"command": "pytest"},
        }
        assert iter_record_ops(rec) == [("shell", {"command": "pytest"})]

    def test_bare_content_record_yields_nothing(self):
        # prose drift / NO_JSON fallback — no structured ops
        assert iter_record_ops({"role": "assistant", "content": "hmm"}) == []

    def test_non_assistant_roles_yield_nothing(self):
        assert iter_record_ops({"role": "user", "content": "q"}) == []
        assert iter_record_ops({"role": "system", "content": "s"}) == []
        assert (
            iter_record_ops({"role": "user", "tool": "shell", "content": "out"}) == []
        )

    def test_actionless_op_stubs_skipped(self):
        rec = {
            "role": "assistant",
            "ops": [
                {"action": "", "action_input": {"path": "x"}},
                {"action": "shell", "action_input": {"command": "ls"}},
                "not-a-dict",
            ],
        }
        assert iter_record_ops(rec) == [("shell", {"command": "ls"})]

    def test_missing_action_input_defaults_empty_dict(self):
        assert iter_record_ops({"role": "assistant", "ops": [{"action": "shell"}]}) == [
            ("shell", {})
        ]
        assert iter_record_ops({"role": "assistant", "action": "shell"}) == [
            ("shell", {})
        ]

    def test_sees_actions_classify_record_calls_action_kind(self):
        # For ops-shaped records the two readers of the record shape agree:
        # _classify_record labels them action/final and iter_record_ops
        # yields the same action names. (The singular legacy shape is
        # broader here on purpose — classify is ops-only and files it
        # under "raw", while extraction still needs its action.)
        rec = {
            "role": "assistant",
            "ops": [
                {"action": "shell", "action_input": {}},
                {"action": "complete", "action_input": {"result": "ok"}},
            ],
        }
        kind, tools, _ = _classify_record(rec)
        # 여러 호출 응답 안의 `complete` 은 최종 답의 기록이 아니다 — 종결 레코드(ops 가 `complete` 하나)만 (v10.177.28)
        assert kind == "action"
        assert [a for a, _ in iter_record_ops(rec)] == tools == ["shell", "complete"]


# ── get_messages incremental render cache (B1: kills the per-turn O(n²)) ──


class TestGetMessagesIncrementalCache:
    """``get_messages`` renders each record ONCE (at ``add``) and serves the
    dynamic slice from a mirror list; bulk cache mutations (compaction /
    FIFO pops / resume restore) invalidate the mirror for a one-shot
    re-render. Output must be indistinguishable from a full re-render."""

    def _msgs(self):
        return [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "question one"},
            {
                "role": "assistant",
                "thought": "t",
                "ops": [{"action": "shell", "action_input": {"command": "ls"}}],
            },
            {"role": "user", "tool": "shell", "success": True, "content": "out"},
            {"role": "user", "content": "follow-up"},
        ]

    def _fresh_render(self, ctx):
        """Ground truth: render every dynamic record from scratch."""
        cache = ctx.get_raw_messages()
        rest = cache[1:] if cache and cache[0].get("role") == "system" else cache
        return [_render_one(m, ctx.dialect) for m in rest]

    def test_matches_full_rerender_after_adds(self, ctx):
        for m in self._msgs():
            ctx.add(m)
        out = ctx.get_messages()
        assert out[0] == {"role": "system", "content": "sys"}
        assert out[1:] == self._fresh_render(ctx)

    def test_each_record_rendered_once_across_calls(self, ctx, monkeypatch):
        import agent_cli.context.manager as mgr

        calls = {"n": 0}
        real = mgr.render_history_message  # v10.2.0: 레코드별 렌더 이음새

        def counting(msg, wf, **kw):
            calls["n"] += 1
            return real(msg, wf, **kw)

        monkeypatch.setattr(mgr, "render_history_message", counting)
        msgs = self._msgs()
        for m in msgs:
            ctx.add(m)
        for _ in range(3):
            ctx.get_messages()
        # 4 dynamic records (system excluded), rendered once each at add() —
        # the 3 get_messages calls add ZERO renders.
        assert calls["n"] == 4

    def test_fifo_eviction_invalidates_mirror(self, ctx):
        for m in self._msgs():
            ctx.add(m)
        ctx._evict_fifo(target_tokens=1)  # pops all but one
        out = ctx.get_messages()
        rest = self._fresh_render(ctx)
        # system anchor is cache[0] and never evicted below len>1 guard? —
        # compare exactly against ground truth either way
        head = (
            [{"role": "system", "content": "sys"}]
            if ctx.get_raw_messages()[0].get("role") == "system"
            else []
        )
        assert out == head + rest

    def test_resume_restore_renders_correctly(self, session_dir):
        first = ContextManager(session_dir, max_context_tokens=10000)
        for m in self._msgs():
            first.add(m)
        resumed = ContextManager(session_dir, max_context_tokens=10000, resume=True)
        out = resumed.get_messages()
        cache = resumed.get_raw_messages()
        rest = cache[1:] if cache[0].get("role") == "system" else cache
        expected = [_render_one(m, resumed.dialect) for m in rest]
        assert out[-len(expected) :] == expected

    def test_returned_list_is_independent(self, ctx):
        for m in self._msgs():
            ctx.add(m)
        out1 = ctx.get_messages()
        out1.append({"role": "user", "content": "INJECTED BY CALLER"})
        out2 = ctx.get_messages()
        assert all(m.get("content") != "INJECTED BY CALLER" for m in out2)


class TestObsCompleteNudge:
    """Complete-nudge appended (unconditionally) to the CURRENT observation at
    feed time, never stored. Reminds the model that `complete` is the way to
    finish or to park on a pending sub-agent reply, right where it decides
    whether it is done. Measured harmless on Qwen3.6-27B (no premature
    completion) and never persisted, so there is no flag to gate it."""

    NUDGE = "call `complete`"  # distinctive fragment of _OBS_COMPLETE_NUDGE
    OBS: ClassVar[dict] = {
        "role": "user",
        "tool": "read_file",
        "args": {"path": "a.py"},
        "content": "file body",
    }

    def _last_content(self, ctx):
        return ctx.get_messages()[-1]["content"]

    def test_appended_when_last_is_observation(self, ctx):
        ctx.add(dict(self.OBS))
        assert self.NUDGE in self._last_content(ctx)

    def test_not_appended_when_last_is_user_input(self, ctx):
        ctx.add({"role": "user", "content": "do the thing"})
        assert self.NUDGE not in self._last_content(ctx)

    def test_not_appended_when_last_is_assistant(self, ctx):
        ctx.add(
            {
                "role": "assistant",
                "thought": "t",
                "action": "read_file",
                "action_input": {"path": "a.py"},
            }
        )
        assert self.NUDGE not in self._last_content(ctx)

    def test_not_stored_in_records_or_history(self, ctx):
        ctx.add(dict(self.OBS))
        _ = ctx.get_messages()  # trigger the feed-time append
        # raw records untouched
        raw = ctx.get_raw_messages()
        assert all(self.NUDGE not in str(r.get("content", "")) for r in raw)
        # history.jsonl untouched
        hist = ctx.history_path.read_text() if ctx.history_path.exists() else ""
        assert self.NUDGE not in hist

    def test_only_current_observation_carries_it(self, ctx):
        ctx.add(dict(self.OBS))  # earlier observation
        ctx.add(
            {
                "role": "assistant",
                "thought": "t",
                "action": "shell",
                "action_input": {"cmd": "ls"},
            }
        )
        ctx.add(
            {"role": "user", "tool": "shell", "args": {"cmd": "ls"}, "content": "out"}
        )  # current observation
        msgs = ctx.get_messages()
        # nudge on the last (current) observation only, exactly once total
        joined = "\n".join(m["content"] for m in msgs)
        assert joined.count(self.NUDGE) == 1
        assert self.NUDGE in msgs[-1]["content"]

    def test_no_accumulation_across_repeated_calls(self, ctx):
        ctx.add(dict(self.OBS))
        a = self._last_content(ctx)
        b = self._last_content(ctx)  # second call must not double-append
        assert a == b
        assert a.count(self.NUDGE) == 1


class TestHistoryRecordCarriesScope:
    """history.jsonl 레코드가 자기 scope(task_id)를 실어야 한다 (v7.28.0).

    이게 없으면 resume 재생이 어느 턴이 어느 skill/agent 실행 소속인지 알 수 없어
    모든 턴이 main 타임라인으로 떨어지고, resumed 세션에 scope 카드가 **하나도**
    안 생긴다(스윔레인은 막대를 그리니 존재하지 않는 카드로의 네비를 광고). 기록은
    scope 의 **자기 스레드**에서 일어나므로 렌더러의 현재 스코프가 곧 소유자다.
    """

    @staticmethod
    def _records(session_dir):
        import json

        path = session_dir / "history.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]

    def test_scope_id_is_stamped_and_omitted_at_main(self, tmp_path, monkeypatch):
        from agent_cli.render.web import WebRenderer

        r = WebRenderer()
        monkeypatch.setattr("agent_cli.context.manager.get_renderer", lambda: r)
        ctx = ContextManager(tmp_path, max_context_tokens=10000)

        ctx.add({"role": "user", "content": "main turn"})
        r.begin_scope(task_id="sk1", kind="skill", label="orchestrate")
        ctx.add({"role": "user", "content": "inside skill"})
        r.end_scope(task_id="sk1", kind="skill")
        ctx.add({"role": "user", "content": "back at main"})

        recs = self._records(tmp_path)
        assert [x.get("task_id") for x in recs] == [None, "sk1", None]
        # main 레코드는 키 자체가 없어야 한다 (기존 레코드 모양 불변).
        assert "task_id" not in recs[0] and "task_id" not in recs[2]

    def test_nested_scope_stamps_the_innermost(self, tmp_path, monkeypatch):
        from agent_cli.render.web import WebRenderer

        r = WebRenderer()
        monkeypatch.setattr("agent_cli.context.manager.get_renderer", lambda: r)
        ctx = ContextManager(tmp_path, max_context_tokens=10000)
        r.begin_scope(task_id="outer", kind="skill", label="a")
        r.begin_scope(task_id="inner", kind="skill", label="b")
        ctx.add({"role": "user", "content": "deep"})
        assert self._records(tmp_path)[-1]["task_id"] == "inner"

    def test_per_thread_isolation(self, tmp_path, monkeypatch):
        """병렬 워커의 기록이 서로의 scope 를 훔치지 않아야 한다."""
        import threading

        from agent_cli.render.web import WebRenderer

        r = WebRenderer()
        monkeypatch.setattr("agent_cli.context.manager.get_renderer", lambda: r)
        ctx = ContextManager(tmp_path, max_context_tokens=10000)
        r.begin_scope(task_id="main-skill", kind="skill", label="a")

        def worker():
            r.begin_scope(task_id="w1", kind="run", label="t", parent="main-skill")
            ctx.add({"role": "user", "content": "worker turn"})

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        ctx.add({"role": "user", "content": "caller turn"})
        got = [x.get("task_id") for x in self._records(tmp_path)]
        assert got == ["w1", "main-skill"]

    def test_write_survives_a_broken_renderer(self, tmp_path, monkeypatch):
        """표시 표면 때문에 히스토리 기록이 실패하면 안 된다 (best effort)."""

        class Boom:
            def current_scope(self):
                raise RuntimeError("renderer exploded")

        monkeypatch.setattr("agent_cli.context.manager.get_renderer", lambda: Boom())
        ctx = ContextManager(tmp_path, max_context_tokens=10000)
        ctx.add({"role": "user", "content": "still written"})
        assert self._records(tmp_path)[-1]["content"] == "still written"


# ── 이미지 (v10.59.0) — 레코드 images → 요청 메시지, keep-N, 토큰 ─────────


def _ref(name, w=1000, h=1000):
    from agent_cli import media

    return media.MediaRef(name, "image/png", 1, "", w, h).to_dict()


class TestImagesInContext:
    def test_user_record_images_reach_get_messages(self, ctx):
        ctx.add(
            {
                "role": "user",
                "content": "q\n[image: a.png (1000×1000)]",
                "media": [_ref("a.png")],
            }
        )
        msgs = ctx.get_messages()
        assert msgs[-1]["media"] == [_ref("a.png")]
        assert msgs[-1]["content"].startswith(
            "q\n[image: a.png"
        )  # 꼬리가 붙어도 글은 앞

    def test_text_dialect_observation_carries_images(self, ctx):
        ctx.add({"role": "user", "content": "q"})
        ctx.add(
            {
                "role": "assistant",
                "thought": "t",
                "ops": [{"action": "read_file", "action_input": {"path": "a.png"}}],
            }
        )
        ctx.add(
            {
                "role": "user",
                "tool": "read_file",
                "success": True,
                "content": "Observation: [image: a.png (1000×1000)]",
                "media": [_ref("a.png")],
            }
        )
        last = ctx.get_messages()[-1]
        assert last["role"] == "user" and last["media"] == [_ref("a.png")]

    def test_native_fc_observation_puts_images_on_a_following_user_message(
        self, tmp_path
    ):
        """tool 메시지엔 이미지를 넣지 않는다(omlx 가 버림) — 바로 뒤 user 메시지."""
        from agent_cli.dialects import get as get_dialect

        ctx = ContextManager(
            tmp_path, max_context_tokens=10000, dialect=get_dialect("native_fc")
        )
        ctx.add({"role": "user", "content": "q"})
        ctx.add(
            {
                "role": "assistant",
                "thought": "",
                "ops": [{"action": "read_file", "action_input": {"path": "a.png"}}],
            }
        )
        ctx.add(
            {
                "role": "user",
                "tool": "read_file",
                "success": True,
                "content": "Observation: [image: a.png (1000×1000)]\nimage/png",
                "media": [_ref("a.png")],
            }
        )
        msgs = ctx.get_messages()
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        assert tool_msgs and all("media" not in m for m in tool_msgs)
        follow = msgs[msgs.index(tool_msgs[-1]) + 1]
        assert follow["role"] == "user"
        assert follow["media"] == [_ref("a.png")]
        assert follow["content"].startswith("[image: a.png (1000×1000)]")

    def test_every_live_image_rides_until_compaction(self, ctx, monkeypatch):
        """v10.77.0 — 이미지는 붙은 레코드와 함께 압축이 내보낼 때만 빠진다.
        장수 상한 env 는 더 이상 아무것도 하지 않는다."""
        monkeypatch.setenv("AGENT_CLI_IMAGE_KEEP", "1")
        for name in ("a.png", "b.png"):
            ctx.add(
                {
                    "role": "user",
                    "content": f"[image: {name} (1000×1000)]",
                    "media": [_ref(name)],
                }
            )
        msgs = ctx.get_messages()
        assert msgs[0]["media"] == [_ref("a.png")]
        assert msgs[1]["media"] == [_ref("b.png")]

    def test_image_tokens_count_without_a_byte_ratio(self, ctx):
        before = ctx.get_estimated_tokens()
        ctx.add({"role": "user", "content": "x", "media": [_ref("a.png", 2000, 2000)]})
        assert ctx.get_estimated_tokens() - before >= 4000

    def test_image_tokens_count_with_a_byte_ratio(self, tmp_path):
        ctx = ContextManager(tmp_path, max_context_tokens=100000, token_ratio=0.25)
        before = ctx.get_estimated_tokens()
        ctx.add({"role": "user", "content": "x", "media": [_ref("a.png", 2000, 2000)]})
        assert ctx.get_estimated_tokens() - before >= 4000

    def test_reconcile_subtracts_image_tokens_from_the_ratio(self, ctx):
        ctx.add({"role": "user", "content": "x" * 4000})
        ctx.reconcile_actual_tokens(2000, request_bytes=4000, image_tokens=1000)
        assert ctx.token_ratio == pytest.approx(1000 / 4000)  # 이미지 몫을 뺀 글만
        assert ctx.get_estimated_tokens() == 2000  # 합계는 서버 숫자 그대로
