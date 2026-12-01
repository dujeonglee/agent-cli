"""Multi-op execution path (DESIGN §6, step 3b).

Covers the loop's N-op dispatch: ops run sequentially in array order, regular
  tool ops accumulate into ONE combined observation (per-op OK/FAIL headers,
  any-fail ⇒ turn failed), turn-ending ops flush accumulated work first,
  and a `complete` op finishes the loop (a thought-only/0-op turn is a
  NO_ACTION nudge, not a completion — DESIGN Exp 8).

Single-action formats are guarded elsewhere (full suite + prompt snapshots);
here a mock multi-op format drives the new path directly.
"""

from __future__ import annotations

import json
from typing import ClassVar
from unittest.mock import MagicMock

from agent_cli.dialects.base import (
    DialectBase,
    Op,
    ParsedTurn,
    _terminal_input,
)
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.render import get_renderer
from agent_cli.tools.registry import TOOLS
from tests.loop_ports import TEST_PORTS, make_ports


def _answerable(monkeypatch):
    """답이 올 수 있는 표면 — 아니면 `ask` 가 거절된다(6c). 테스트에는 터미널이 없다."""
    monkeypatch.setattr(type(get_renderer()), "can_prompt", lambda self: True)


# ─── Mock multi-op dialect ──────────────────────


class _MultiOpFormat(DialectBase):
    """Test format: the LLM 'emission' is a JSON object
    ``{"thought": ..., "ops": [{"action": ..., ...params}], "terminal": bool}``
    that parse_turn maps straight onto ParsedTurn — bypassing real wire
    syntax so the tests drive the LOOP, not a parser."""

    name = "_multi_op_test"
    # Completion is an explicit `complete` op (json_fc's model), not a
    # terminal flag — parse_turn never sets terminal.

    def parse_turn(self, llm_text: str) -> ParsedTurn:
        try:
            obj = json.loads(llm_text)
        except json.JSONDecodeError:
            return ParsedTurn(raw=llm_text, parse_stage=0)
        ops = [
            Op(
                action=o.get("action"),
                action_input={k: v for k, v in o.items() if k != "action"},
            )
            for o in obj.get("ops", [])
        ]
        return ParsedTurn(
            thought=obj.get("thought"),
            ops=ops,
            raw=llm_text,
            parse_stage=1,
        )

    def render_full_example(self, *, thought, action, action_input) -> str:
        return json.dumps(
            {"thought": thought or "", "ops": [{"action": action}]},
            ensure_ascii=False,
        )

    def format_rules(self) -> str:
        # v8.41.0 ABC: format_rules 가 추상 (anchor/field_specific 훅과
        # 사문 빌더는 제거됨 — 섹션은 포맷이 통째로 소유).
        return "Mock multi-op rules."

    def constraint_reminder_call(self) -> str:
        return ""

    def constraint_reminder_action_required(self) -> str:
        return ""

    def failure_framing_parse_fail(self) -> str:
        return "Bad format."

    def no_action_detail(self) -> str:
        return "No ops."

    def static_retry_hint_no_json(self) -> str:
        return "Emit thought+ops JSON."

    def static_retry_hint_no_action(self) -> str:
        return "Add ops."

    def system_user_prefixes(self) -> tuple[str, ...]:
        return ("Bad format.", "No ops.")

    # v10.115.1: history 직렬화 셋은 추상 — engine.Dialect 와 같은 ops shape.
    def serialize_assistant_for_history(self, raw_text: str) -> dict:
        turn = self.parse_turn(raw_text)
        if turn.ops:
            return {
                "role": "assistant",
                "thought": turn.thought or "",
                "ops": [
                    {"action": op.action, "action_input": op.action_input or {}}
                    for op in turn.ops
                ],
            }
        return {"role": "assistant", "content": self.sanitize_thought(raw_text) or ""}

    def serialize_terminal_for_history(
        self, thought, result, answers=None, *, open_requests=None
    ) -> dict:
        return {
            "role": "assistant",
            "thought": thought or "",
            "ops": [
                {"action": "complete", "action_input": _terminal_input(result, answers)}
            ],
        }

    def render_observation_from_history(self, record, *, index, assistant_index):
        return None


def _caps():
    return ModelCapabilities(
        context_window=32768,
        max_output_tokens=4096,
        supports_thinking=False,
    )


def _turn(thought="t", ops=None) -> str:
    return json.dumps({"thought": thought, "ops": ops or []})


def _finish(thought="done"):
    """Completion = a single `complete` op carrying the result (json_fc's
    model since DESIGN Exp 8 — no thought-only terminal, no review gate)."""
    return [_turn(thought=thought, ops=[{"action": "complete", "result": thought}])]


class _Questions:
    """질문 포트 대역 — 올린 질문을 적고 번호를 차례로 준다(6b: `ask` 는 올리고 돌아온다)."""

    key = None

    def __init__(self):
        self.asked: list[str] = []

    def ask(self, text):
        self.asked.append(text)
        return f"q-{len(self.asked)}", ""


def _run(responses, tmp_path, max_turns=5, dialect=None, questions=None):
    from agent_cli.context.manager import ContextManager
    from tests.loopkit import make_loop

    provider = MagicMock()
    provider.call.side_effect = [LLMResponse(content=r) for r in responses]
    ctx = ContextManager(session_dir=tmp_path)
    loop = make_loop(
        ports=make_ports(questions=questions) if questions is not None else TEST_PORTS,
        query="Q",
        provider=provider,
        capabilities=_caps(),
        model="m",
        ctx=ctx,
        max_turns=max_turns,
        dialect=dialect or _MultiOpFormat(),
    )
    return loop.run(), ctx, provider


# ─── N-op dispatch ──────────────────────────────────


class TestMultiOpDispatch:
    def test_two_ops_one_combined_observation(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        f2 = tmp_path / "b.txt"
        f2.write_text("beta")
        result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(f1)},
                        {"action": "read_file", "path": str(f2)},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and m.get("tool")
        ]
        # ONE combined observation for the 2-op turn (terminal adds none)
        combined = [m for m in obs if "[1/2]" in m.get("content", "")]
        assert len(combined) == 1
        content = combined[0]["content"]
        assert "[1/2] read_file — OK" in content
        assert "[2/2] read_file — OK" in content
        assert "alpha" in content and "beta" in content
        assert combined[0]["success"] is True
        # run-length compressed (was "read_file+read_file")
        assert combined[0]["tool"] == "read_file×2"

    def test_any_fail_marks_turn_failed(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(f1)},
                        {"action": "read_file", "path": str(tmp_path / "missing.txt")},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success  # the LOOP finishes; the turn obs is failed
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2]" in m.get("content", "")
        ]
        assert len(obs) == 1
        assert "[1/2] read_file — OK" in obs[0]["content"]
        assert "[2/2] read_file — FAILED" in obs[0]["content"]
        assert obs[0]["success"] is False  # any-fail ⇒ combined failure

    def test_flat_op_executes(self, tmp_path):
        # The op carries flat {"path": ...} — the flat-native read_file input.
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        result, ctx, _ = _run(
            [
                _turn(ops=[{"action": "read_file", "path": str(f1)}]),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and m.get("tool") == "read_file"
        ]
        assert obs and "alpha" in obs[0]["content"]

    def test_unwired_parallel_safe_tool_runs_sequentially(self, tmp_path):
        """parallel_safe=True 지만 배치 엔진 미배선(_PARALLEL_BATCH_ENGINES
        밖) 도구의 연속 op 는 배치로 묶이지 않고 **순차 per-op** 로 실행된다 —
        종전엔 수집이 플래그만 보고 묶은 뒤 디스패치의 NotImplementedError 로
        런이 죽는 크래시 트랩(리뷰 §4.1 수리)."""
        from agent_cli.tools.base import Tool
        from agent_cli.tools.result import ToolResult

        calls: list[dict] = []

        class _ParTool(Tool):
            name = "partool"
            description = "synthetic parallel_safe tool without a batch engine"
            parallel_safe = True
            parameters: ClassVar[dict] = {
                "type": "object",
                "properties": {"item": {"type": "string"}},
                "required": [],
            }

            def parallel_batchable(self, args):
                return True

            def _run(self, args, *, ctx=None):
                calls.append(dict(args))
                return ToolResult(True, output=f"ran {args.get('item')}")

        TOOLS["partool"] = _ParTool()
        try:
            result, ctx, _ = _run(
                [
                    _turn(
                        ops=[
                            {"action": "partool", "item": "a"},
                            {"action": "partool", "item": "b"},
                        ]
                    ),
                    *_finish(),
                ],
                tmp_path,
            )
        finally:
            del TOOLS["partool"]
        assert result.success  # NotImplementedError 로 죽지 않는다
        assert calls == [{"item": "a"}, {"item": "b"}]  # 순차 실행, 순서 보존
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2]" in m.get("content", "")
        ]
        assert len(obs) == 1  # 순차 per-op 도 하나의 combined 관찰로 합류
        assert "[1/2] partool — OK" in obs[0]["content"]
        assert "[2/2] partool — OK" in obs[0]["content"]

    def test_terminal_attribute_flushes_and_ends_turn(self, tmp_path):
        """턴-종결 flush 분기가 Tool.terminal **속성 파생**임을 실루프로 고정
        (T3 선언화 — 종전 ("complete","run_skill") 튜플 하드코딩): terminal=
        True 합성 도구의 op 을 만나면 ① 그때까지의 누적 결과를 먼저 flush
        하고 ② 그 op 을 디스패치한 뒤 ③ 턴을 끝낸다 — 배열 뒤의 op 은
        실행되지 않는다."""
        from agent_cli.tools.base import Tool
        from agent_cli.tools.result import ToolResult

        ran: list[str] = []

        class _TermTool(Tool):
            name = "termtool"
            description = "synthetic terminal tool"
            terminal = True
            parameters: ClassVar[dict] = {
                "type": "object",
                "properties": {"tag": {"type": "string"}},
                "required": [],
            }

            def _run(self, args, *, ctx=None):
                ran.append(args.get("tag", ""))
                return ToolResult(True, output="term ran")

        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        never = tmp_path / "never-read.txt"
        never.write_text("should not appear")

        TOOLS["termtool"] = _TermTool()
        try:
            result, ctx, _ = _run(
                [
                    _turn(
                        ops=[
                            {"action": "read_file", "path": str(f1)},
                            {"action": "termtool", "tag": "t1"},
                            {"action": "read_file", "path": str(never)},
                        ]
                    ),
                    *_finish(),
                ],
                tmp_path,
            )
        finally:
            del TOOLS["termtool"]
        assert result.success
        assert ran == ["t1"]  # terminal op 은 디스패치됨
        msgs = [m.get("content", "") for m in ctx.get_raw_messages()]
        # ① 누적 read 결과가 flush 됨 — 버린 op 의 알림과 한 관찰로
        assert any("[1/2] read_file — OK" in c and "alpha" in c for c in msgs)
        # ③ terminal 뒤의 op 은 실행되지 않음
        assert not any("should not appear" in c for c in msgs)
        # ④ 그 사실을 알린다 (감사 2-4 — 종전엔 말없이 버려졌다)
        assert any(
            "[2/2] batch — FAILED\nNot executed — `termtool` ends the turn, so the "
            "calls after it did not run: [3/3] read_file. Send them in a later turn "
            "if you still need them." in c
            for c in msgs
        )

    def test_complete_first_still_notes_the_dropped_ops(self, tmp_path):
        """`complete` 가 맨 앞이어도 같은 알림이 기록에 남는다 — 런은 그 답으로 끝난다."""
        f = tmp_path / "a.txt"
        f.write_text("alpha")
        result, ctx, provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "complete", "result": "fin"},
                        {"action": "read_file", "path": str(f)},
                    ]
                )
            ],
            tmp_path,
        )
        assert result.success and result.output == "fin"
        assert provider.call.call_count == 1
        msgs = [m.get("content", "") for m in ctx.get_raw_messages()]
        assert any(
            "Not executed — `complete` ends the turn, so the calls after it did not "
            "run: [2/2] read_file." in c
            for c in msgs
        )
        assert not any("alpha" in c for c in msgs)

    def test_complete_op_ends_with_result(self, tmp_path):
        # Completion is an explicit `complete` op (DESIGN Exp 8): one turn,
        # result is the output, no review gate, no second turn.
        result, _ctx, provider = _run(
            _finish(thought="모든 작업 완료했습니다"), tmp_path
        )
        assert result.success
        assert result.output == "모든 작업 완료했습니다"
        assert provider.call.call_count == 1  # single complete turn ends it

    def test_thought_only_turn_does_not_finish(self, tmp_path):
        # A thought-only (0-op) turn is NOT a completion — it gets a NO_ACTION
        # nudge; only a `complete` op actually ends the run.
        result, _ctx, provider = _run(
            [_turn(thought="I think I'm done", ops=[]), *_finish(thought="real done")],
            tmp_path,
        )
        assert result.success
        assert result.output == "real done"
        assert provider.call.call_count == 2  # nudge turn, then complete

    def test_turn_ending_op_flushes_accumulated_first(self, tmp_path):
        # [read op, complete op]: the read executes and must be flushed as an
        # observation BEFORE the terminal `complete` ends the turn.
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        _result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(f1)},
                        {"action": "complete", "result": "done"},
                    ]
                ),
            ],
            tmp_path,
            max_turns=1,
        )
        raw = ctx.get_raw_messages()
        flushed = [
            m
            for m in raw
            if m.get("role") == "user"
            and "[1/1] read_file — OK" in m.get("content", "")
        ]
        assert len(flushed) == 1
        assert "alpha" in flushed[0]["content"]

    def test_ask_is_not_turn_ending_accumulates(self, tmp_path, monkeypatch):
        # ask is NOT terminal — [read, ask] both accumulate into ONE combined
        # observation (read=[1/2], ask=[2/2]), like a normal tool batch. 6b: `ask` 는 질문을 올리고 돌아온다.
        _answerable(monkeypatch)
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        _result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(f1)},
                        {"action": "ask", "question": "continue?"},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
            questions=_Questions(),
        )
        combined = [
            m["content"]
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[2/2] ask — OK" in m.get("content", "")
        ]
        assert len(combined) == 1
        assert "[1/2] read_file — OK" in combined[0] and "alpha" in combined[0]
        assert 'question "q-1" sent — "continue?"' in combined[0]

    def test_multiple_ask_ops_batch_sequentially(self, tmp_path, monkeypatch):
        # several ask ops in one turn each post their question in order → ONE combined obs
        port = _Questions()
        _answerable(monkeypatch)
        _result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {"action": "ask", "question": "q1?"},
                        {"action": "ask", "question": "q2?"},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
            questions=port,
        )
        assert port.asked == ["q1?", "q2?"]  # one question per op, in order
        combined = [
            m["content"]
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2] ask — OK" in m.get("content", "")
        ]
        assert len(combined) == 1
        assert 'question "q-2" sent — "q2?"' in combined[0]


class TestMultiOpDelegateParallel:
    """agent run is flat-native: one op = one task. v10.141.0: a run returns at
    once (its agent works on its own thread and replies later), so the loop no
    longer batches consecutive run ops — each op is its own `agent` call, in
    order, through the same host (`agents_live.tool_agent`)."""

    def _patch(self, monkeypatch):
        # 브리지가 tool_agent 를 함수-내부 import 하므로 소유 모듈을 patch 한다.
        import agent_cli.subagent.agent_modes as agents_live_mod
        from agent_cli.tools.result import ToolResult

        calls = []

        def fake_tool_agent(args, *, registry, caller, runtime=None):
            calls.append(dict(args))
            return ToolResult(True, output='started agent "agt-1" on request "r-1"')

        monkeypatch.setattr(agents_live_mod, "tool_agent", fake_tool_agent)
        return calls

    def test_two_run_ops_are_two_calls_in_order(self, tmp_path, monkeypatch):
        calls = self._patch(monkeypatch)
        result, _, _ = _run(
            [
                _turn(
                    ops=[
                        {
                            "action": "agent",
                            "mode": "run",
                            "task": "Analyze A",
                            "context": "fork",
                        },
                        {
                            "action": "agent",
                            "mode": "run",
                            "task": "Analyze B",
                            "context": "fork",
                        },
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        assert [c["task"] for c in calls] == ["Analyze A", "Analyze B"]
        assert all(c["mode"] == "run" for c in calls)

    def test_single_delegate_op_runs_one_task_and_keeps_agent(
        self, tmp_path, monkeypatch
    ):
        # A lone run op keeps every field incl. its profile (the flat-native
        # normalization fix).
        calls = self._patch(monkeypatch)
        result, _, _ = _run(
            [
                _turn(
                    ops=[
                        {
                            "action": "agent",
                            "mode": "run",
                            "task": "solo",
                            "profile": "explorer",
                        }
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        assert len(calls) == 1
        assert calls[0]["task"] == "solo"
        assert calls[0]["profile"] == "explorer"

    def test_no_ops_goes_to_recovery(self, tmp_path):
        # A turn with zero usable ops (unparseable) = the model said nothing
        # usable → recovery hint, then a `complete` op finishes the run.
        result, _ctx, provider = _run(
            ["{not json at all", *_finish()],
            tmp_path,
        )
        assert result.success
        # bad turn → recovery, then complete → end
        assert provider.call.call_count == 2


# ─── Same-file edit batching (consecutive edit_file ops → one apply) ──


class TestEditBatchGrouping:
    """A run of >=2 consecutive edit_file ops on the SAME path is grouped and
    applied via apply_edits_batch_parts (one read, all refs against original,
    bottom-up, all-or-nothing). Non-consecutive / different-path edits and lone
    edits keep the normal per-op path."""

    @staticmethod
    def _ref(n, line):
        from agent_cli.tools.read_file import compute_line_hash

        return f"{n}#{compute_line_hash(n, line)}"

    def test_edits_without_path_are_not_grouped(self, tmp_path):
        """v10.49.0: 경로 없는 edit_file 끼리(`None == None`) 묶여 스키마 검사를
        건너뛰고 "cannot read 'None'"(지금 표기로는 `cannot read "None"`) 이 op 수만큼 나왔다(편집 A/B base-t4-3).
        묶지 않으면 op 마다 A5 가 빠진 필드를 짚는다."""
        ops = [
            {"action": "edit_file", "op": "replace", "pos": "1#ZZ", "lines": ["x"]},
            {"action": "edit_file", "op": "replace", "pos": "2#ZZ", "lines": ["y"]},
        ]
        result, ctx, _ = _run([_turn(ops=ops), *_finish()], tmp_path)
        assert result.success
        body = "\n".join(
            str(m.get("content"))
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and m.get("tool")
        )
        assert "cannot read" not in body
        assert body.count("Missing required field(s) for `edit_file`: `path`") == 2

    def test_line_shifting_edits_grouped(self, tmp_path):
        # The case grouping is FOR: edit #1 inserts a line (shifting everything
        # down), so edit #2's ref (line 5) would go stale under sequential apply
        # — but grouped, both resolve against the ORIGINAL and land correctly.
        f = tmp_path / "f.txt"
        f.write_text("a\nb\nc\nd\ne\n")
        result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {
                            "action": "edit_file",
                            "path": str(f),
                            "op": "append",
                            "pos": self._ref(1, "a"),
                            "lines": ["a2"],
                        },  # shifts down
                        {
                            "action": "edit_file",
                            "path": str(f),
                            "op": "replace",
                            "pos": self._ref(5, "e"),
                            "lines": ["E"],
                        },  # would go stale
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        assert f.read_text().splitlines() == ["a", "a2", "b", "c", "d", "E"]
        # one combined observation, the batch unit succeeded
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and m.get("tool")
        ]
        combined = [m for m in obs if "edit" in (m.get("tool") or "")]
        assert combined and combined[0]["success"] is True

    def test_overlap_batch_fails_file_untouched(self, tmp_path):
        f = tmp_path / "f.txt"
        f.write_text("a\nb\nc\nd\ne\n")
        before = f.read_text()
        _result, ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {
                            "action": "edit_file",
                            "path": str(f),
                            "op": "replace",
                            "pos": self._ref(2, "b"),
                            "end": self._ref(4, "d"),
                            "lines": ["X"],
                        },
                        {
                            "action": "edit_file",
                            "path": str(f),
                            "op": "replace",
                            "pos": self._ref(3, "c"),
                            "lines": ["Y"],
                        },
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        # batch rejected → file untouched (all-or-nothing)
        assert f.read_text() == before
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "overlap" in (m.get("content") or "")
        ]
        assert obs

    def test_different_files_not_grouped(self, tmp_path):
        f1 = tmp_path / "f1.txt"
        f1.write_text("a\nb\n")
        f2 = tmp_path / "f2.txt"
        f2.write_text("x\ny\n")
        result, _ctx, _ = _run(
            [
                _turn(
                    ops=[
                        {
                            "action": "edit_file",
                            "path": str(f1),
                            "op": "replace",
                            "pos": self._ref(1, "a"),
                            "lines": ["A"],
                        },
                        {
                            "action": "edit_file",
                            "path": str(f2),
                            "op": "replace",
                            "pos": self._ref(1, "x"),
                            "lines": ["X"],
                        },
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        # both applied (separate files, separate per-op edits)
        assert f1.read_text().splitlines() == ["A", "b"]
        assert f2.read_text().splitlines() == ["X", "y"]


class TestProseRequiresExplicitComplete:
    """v8.4.0 — prose_completion 제거: action-less 산문 턴은 절대 암묵 완료되지
    않고 NO_ACTION 넛지를 받는다. 근거=프로덕션 반례(plan 스킬이 "Now let me
    write the plan document:" 35자를 결과로 조기 종료 — 2026-07-23 bakeoff 가
    0건으로 측정한 '중간 서술' 부류의 실사례). 완료는 도구-입력 의미론이고
    의미론은 엄격(v8.0.0 선) — 넛지 문구가 산문 답변의 재방출 경로를 직접
    가리켜 한 턴 안에 수렴시킨다."""

    def _get(self, name):
        from agent_cli.dialects import get

        return get(name)

    def test_json_fc_prose_final_answer_nudges_then_completes(self, tmp_path):
        # 순수 산문 최종답변 → 넛지 1회 → 명시적 complete 로 종결 (2 콜).
        result, _ctx, provider = _run(
            [
                "The src/ directory contains 2 files: auth.py and app.py.",
                (
                    '[{"action": "complete", "result": '
                    '"The src/ directory contains 2 files: auth.py and app.py."}]'
                ),
            ],
            tmp_path,
            dialect=self._get("json_fc"),
        )
        assert result.success
        assert "auth.py" in result.output
        assert provider.call.call_count == 2  # 암묵 완료 없음 — 넛지 왕복

    def test_xml_fc_parity_prose_nudges_then_completes(self, tmp_path):
        result, _ctx, provider = _run(
            [
                "Here is the listing: auth.py and app.py.",
                (
                    "<tool_call><function=complete><parameter=result>"
                    "auth.py and app.py</parameter></function></tool_call>"
                ),
            ],
            tmp_path,
            dialect=self._get("xml_fc"),
        )
        assert result.success
        assert "auth.py" in result.output
        assert provider.call.call_count == 2

    def test_transitional_prose_is_never_a_result(self, tmp_path):
        # 회귀 사례 원문: 전환 서술만 방출하고 생성이 끊긴 턴. 이 문장이
        # complete result 로 삼켜지면 안 된다 — 넛지 후 모델이 마저 작업.
        result, _ctx, provider = _run(
            [
                "Now let me write the plan document:",
                '[{"action": "complete", "result": "plan written"}]',
            ],
            tmp_path,
            dialect=self._get("json_fc"),
        )
        assert result.success
        assert result.output == "plan written"
        assert "Now let me" not in result.output
        assert provider.call.call_count == 2

    def test_nudge_points_at_prose_reemission(self):
        # 넛지 문구가 '산문이 답이었으면 result 로 재방출'을 직접 안내해야
        # 수렴이 1턴에 끝난다 (양 포맷 의미 parity).
        for fmt in ("json_fc", "xml_fc"):
            reminder = self._get(fmt).constraint_reminder_action_required()
            assert "re-emit that answer" in reminder, fmt
            assert "complete" in reminder, fmt

    def test_broken_action_residue_also_nudges(self, tmp_path):
        # 깨진 액션 잔해도 종전대로 넛지 (제거 전에는 산문/잔해 분기가
        # 있었지만 이제 action-less 는 전부 같은 경로).
        result, _ctx, provider = _run(
            [
                '[{"action": "read_file", "path>/foo</parameter>',
                (
                    "<tool_call><function=complete><parameter=result>"
                    "done</parameter></function></tool_call>"
                ),
            ],
            tmp_path,
            dialect=self._get("xml_fc"),
        )
        assert result.success
        assert provider.call.call_count == 2

    def test_no_synthetic_complete_in_history(self, tmp_path):
        # history 에 합성 complete 이 없어야 한다: 산문 턴은 산문 레코드로,
        # 종결은 모델의 명시적 complete 레코드로만.
        import json as _json

        result, _ctx, _provider = _run(
            [
                "The task is complete: both files were scanned.",
                '[{"action": "complete", "result": "both files were scanned"}]',
            ],
            tmp_path,
            dialect=self._get("json_fc"),
        )
        assert result.success
        recs = [
            _json.loads(ln)
            for ln in (tmp_path / "history.jsonl").read_text().splitlines()
            if ln.strip()
        ]
        finals = [
            r
            for r in recs
            if r.get("role") == "assistant"
            and any(o.get("action") == "complete" for o in r.get("ops", []))
        ]
        assert len(finals) == 1  # 명시적 complete 하나뿐 (산문 턴의 합성분 없음)
        assert finals[0]["ops"][0]["action_input"]["result"] == (
            "both files were scanned"
        )


# ─── 배치 중간의 입력 검증 실패 (v9.21.0) ───────────────


class TestMidBatchValidationFailure:
    """실측(kdsd0j): 오케스트레이터가 [shell, memory, memory(mode="note" ✗),
    message] 네 op 를 한 턴에 냈다. 세 번째가 스키마 검증에 걸리자 턴 수준
    형식 개입이 배치를 **중단**했고, 네 번째 `message` 는 아무 말 없이
    버려졌다 — 관찰은 "[1/2] shell — OK / [2/2] memory — OK" 뿐이라 배치가
    넷이었다는 흔적조차 없었다. 모델은 "player-1 에게 물었다" 고 믿고
    complete 했다. 런타임 실패는 이미 `[k/N] — FAILED` 로 적고 다음 op 로
    가므로, 검증 실패도 같은 모양이어야 한다: 그 op 만 실패로, 나머지는
    실행, 분모는 배치 크기.
    """

    def test_bad_op_fails_alone_and_the_rest_still_run(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        f2 = tmp_path / "c.txt"
        f2.write_text("charlie")
        result, ctx, provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(f1)},
                        {"action": "memory", "mode": "note", "summary": "x"},  # ✗
                        {"action": "read_file", "path": str(f2)},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        assert result.success
        obs = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/3]" in m.get("content", "")
        ]
        assert len(obs) == 1, "배치가 중단됐다 — 세 op 가 한 관찰로 안 나왔다"
        body = obs[0]["content"]
        assert "[1/3] read_file — OK" in body
        assert "[2/3] memory — FAILED" in body and "did not run" in body
        assert "[3/3] read_file — OK" in body and "charlie" in body, (
            "잘못된 op 뒤의 op 가 실행되지 않았다"
        )
        # 턴 수준 형식 재시도가 아니다 — LLM 호출은 정확히 두 번(배치 + 완료).
        assert provider.call.call_count == 2

    def test_all_failed_batch_does_not_claim_others_ran(self, tmp_path):
        """v9.24.2 실측(1zfgc2 gameplay): memory 두 개가 둘 다 mode 를 빠뜨렸는데
        안내는 "the other ops in this batch already ran" 이었다. 공용 문구는
        실행 여부를 단정하지 않고, 원인 문장과 **다른 줄**에 선다.
        (v10.81.0: `summary` 가 있으면 mode 없는 호출은 "add" 로 구제되므로, 여기선
        `summary` 도 뺀 모양으로 빠진 필드를 만든다.)"""
        _result, ctx, _provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "memory", "type": "decision", "detail": "a"},
                        {"action": "memory", "type": "decision", "detail": "b"},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        body = next(
            m["content"]
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2]" in m.get("content", "")
        )
        assert body.count("— FAILED") == 2
        assert "already ran" not in body
        assert 'Missing required field(s) for `memory`: `mode` (string — "add"' in body
        # v10.37.0: 배치 안의 거부 op 도 같은 한 줄 요약 — 원인 문장과 메모 사이.
        assert (
            '\nYou sent: `memory` with `type` "decision", `detail` "a" — missing: `mode`. '
            "Re-emit the whole call with every required field.\n"
            "This op did not run. The other ops in this batch were still attempted"
            in body
        )
        assert '`detail` "b" — missing: `mode`.' in body
        assert "Expected: {" not in body
        # v10.110.0: `memory` 는 지연 도구 — 이 런의 첫 거절에만 전문이 "이 op 는 안
        # 돌았다" 뒤에 한 번 붙는다(두 번째 op 에는 없다). 거절 글 자체는 여전히 짧다.
        from agent_cli.loop.dispatch import FULL_GUIDE_HEAD

        assert body.count(FULL_GUIDE_HEAD) == 1
        first, rest = body.split(FULL_GUIDE_HEAD)
        assert first.rstrip().endswith("Fix this op and re-send only it.")
        assert "[2/2] memory — FAILED" in rest
        rejection = first + rest[rest.index("[2/2]") :]
        assert len(rejection) < 1500

    def test_action_loop_mid_batch_note(self, tmp_path):
        """묶음 안에서 B1(같은 호출 반복)이 나면 넛지 뒤의 꼬리말은 "다시 보내라" 를 말하지
        않는다 — 넛지는 다른 행동을 권한다(감사 3-a: 종전엔 "… re-send only it.")."""
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        f2 = tmp_path / "b.txt"
        f2.write_text("bravo")
        same = {"action": "read_file", "path": str(f1)}
        _, ctx, _ = _run(
            [
                _turn(ops=[same]),
                _turn(ops=[same]),
                _turn(ops=[same, {"action": "read_file", "path": str(f2)}]),
                *_finish(),
            ],
            tmp_path,
        )
        body = next(
            m["content"]
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2]" in m.get("content", "")
        )
        assert "[1/2] read_file — FAILED" in body
        assert "Take a different action based on that result." in body
        assert (
            "This op did not run. The other ops in this batch were still attempted — "
            "see their own results.\n" in body
        )
        assert "re-send" not in body
        assert "[2/2] read_file — OK" in body and "bravo" in body

    def test_unknown_tool_mid_batch_is_the_same_shape(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        _, ctx, provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "no_such_tool", "x": 1},
                        {"action": "read_file", "path": str(f1)},
                    ]
                ),
                *_finish(),
            ],
            tmp_path,
        )
        (obs,) = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2]" in m.get("content", "")
        ]
        assert "[1/2] no_such_tool — FAILED" in obs["content"]
        assert "[2/2] read_file — OK" in obs["content"]
        assert provider.call.call_count == 2

    def test_a_real_abort_names_the_ops_it_skipped(self, tmp_path):
        """진짜 중단(가드가 개입으로 배치를 끊는 경우)이 남아 있다면, 안 돌린
        op 를 **이름으로** 말해야 한다 — 침묵이 이 사고의 본질이었다."""
        from agent_cli.loop import dispatch as D

        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        real = D.TurnDispatcher._dispatch_op
        calls = {"n": 0}

        def abort_on_second(self, llm_text, turn, op, outcome, accumulate=None):
            calls["n"] += 1
            if calls["n"] == 2:
                # 가드가 개입 관찰을 붙이고 센티널을 돌려준 것처럼
                return self._intervene(
                    llm_text,
                    "Observation: guard fired",
                    "guard",
                    outcome,
                    record=turn.record,
                )
            return real(self, llm_text, turn, op, outcome, accumulate)

        D.TurnDispatcher._dispatch_op = abort_on_second
        try:
            _, ctx, _ = _run(
                [
                    _turn(
                        ops=[
                            {"action": "read_file", "path": str(f1)},
                            {"action": "read_file", "path": str(f1)},
                            {"action": "shell", "command": "echo never"},
                            {"action": "read_file", "path": str(f1)},
                        ]
                    ),
                    *_finish(),
                ],
                tmp_path,
            )
        finally:
            D.TurnDispatcher._dispatch_op = real
        blob = "\n".join(
            m.get("content", "")
            for m in ctx.get_raw_messages()
            if m.get("role") == "user"
        )
        assert "Not executed" in blob, "버려진 op 에 대해 침묵했다"
        assert "[3/4] shell" in blob and "[4/4] read_file" in blob
        assert "never" not in blob.replace("echo never", ""), "버려졌다던 op 가 돌았다"


class TestStoppedMidBatch:
    """런의 정지로 끊긴 묶음 (v10.177.19) — 끝내지 못한 op 이 모두 정지로 끊겼으면 합친 관찰은 ``stopped``(■),
    실패가 하나라도 있으면 실패(✗). ``success`` 는 어느 쪽이든 거짓 — 일을 끝내지 않았다."""

    def _run_stopping_after_first(self, tmp_path, first_path):
        from agent_cli.loop import dispatch as D

        real = D.TurnDispatcher._dispatch_op

        def stop_after_first(self, llm_text, turn, op, outcome, accumulate=None):
            out = real(self, llm_text, turn, op, outcome, accumulate)
            self.state.stop_event.set()  # 첫 op 이 끝난 뒤 사람이 ■
            return out

        D.TurnDispatcher._dispatch_op = stop_after_first
        try:
            _, ctx, _ = _run(
                [
                    _turn(
                        ops=[
                            {"action": "read_file", "path": first_path},
                            {"action": "shell", "command": "echo never"},
                        ]
                    ),
                    *_finish(),
                ],
                tmp_path,
            )
        finally:
            D.TurnDispatcher._dispatch_op = real
        (rec,) = [
            m
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/2]" in m.get("content", "")
        ]
        return rec

    def test_ops_cut_off_by_the_stop_make_a_stopped_observation(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f1.write_text("alpha")
        rec = self._run_stopping_after_first(tmp_path, str(f1))
        assert "Not executed — the user stopped the run: [2/2] shell." in rec["content"]
        assert (rec["success"], rec.get("stopped")) == (False, True)
        assert [(p["tool"], p["success"], p.get("stopped")) for p in rec["parts"]] == [
            ("read_file", True, None),
            ("batch", False, True),
        ]

    def test_a_real_failure_in_the_batch_keeps_it_failed(self, tmp_path):
        rec = self._run_stopping_after_first(tmp_path, str(tmp_path / "missing.txt"))
        assert (rec["success"], "stopped" in rec) == (False, False)
        assert [p.get("stopped") for p in rec["parts"]] == [None, True]


class TestFailureHoldsTheTerminalCall:
    """한 응답의 호출을 차례로 실행하다 끝내는 호출(`Tool.terminal`)에 닿았을 때, 앞서 실패한 호출이 있으면 끝내는 호출은
    실행하지 않고 한 줄을 남긴 뒤 다음 턴으로 (v10.177.27). 실패 = 결과의 ``success`` 거짓이고 ``stopped`` 가 아닌 것."""

    @staticmethod
    def _spy(monkeypatch):
        """`complete` 의 정산·되돌림 예산·종결 레코드가 몇 번 불렸나."""
        from agent_cli.loop import dispatch as D
        from agent_cli.loop.ledger import Ledger

        calls = {"settle": 0, "spend": 0, "terminal_record": 0}
        for name, owner in (("settle", Ledger), ("spend", Ledger)):
            real = getattr(owner, name)

            def wrap(self, *a, _real=real, _n=name, **kw):
                calls[_n] += 1
                return _real(self, *a, **kw)

            monkeypatch.setattr(owner, name, wrap)
        real_tr = D.TurnDispatcher._terminal_record

        def tr(self, *a, **kw):
            calls["terminal_record"] += 1
            return real_tr(self, *a, **kw)

        monkeypatch.setattr(D.TurnDispatcher, "_terminal_record", tr)
        return calls

    def test_a_complete_after_a_failed_call(self, tmp_path, monkeypatch):
        calls = self._spy(monkeypatch)
        f = tmp_path / "a.txt"
        f.write_text("alpha")
        result, ctx, provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(tmp_path / "missing.txt")},
                        {"action": "read_file", "path": str(f)},
                        {"action": "complete", "result": "fin"},
                    ]
                ),
                *_finish("later"),
            ],
            tmp_path,
        )
        # 미뤘다 (v10.177.27) — 종전 ("fin", 1): 실패를 보지 못한 완료가 받아들여졌다
        assert (result.output, provider.call.call_count) == ("later", 2)
        held = (
            "[3/3] batch — FAILED\n"
            "Not executed — `complete` came after a call that failed in this turn "
            "([1/3] read_file), so it did not run: [3/3] complete. Read the results "
            "above, then send `complete` again if it still holds."
        )
        (obs,) = [
            m["content"]
            for m in ctx.get_raw_messages()
            if m.get("role") == "user" and "[1/3]" in m.get("content", "")
        ]
        assert "[1/3] read_file — FAILED" in obs and "[2/3] read_file — OK" in obs
        assert obs.endswith(held)
        # 다음 모델 요청이 그 실패와 미룬 줄을 본다
        assert any(
            held in str(m.get("content", ""))
            for m in provider.call.call_args_list[1].kwargs["messages"]
        )
        # 장부에 흔적 없음 — 정산·종결 레코드는 다음 턴의 `complete` 한 번뿐, 되돌림 예산은 쓰지 않았다
        assert calls == {"settle": 1, "spend": 0, "terminal_record": 1}

    def test_a_successful_batch_is_unchanged(self, tmp_path, monkeypatch):
        calls = self._spy(monkeypatch)
        f = tmp_path / "a.txt"
        f.write_text("alpha")
        result, _ctx, provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file", "path": str(f)},
                        {"action": "read_file", "path": str(f)},
                        {"action": "complete", "result": "fin"},
                    ]
                ),
                *_finish("later"),
            ],
            tmp_path,
        )
        assert (result.output, provider.call.call_count) == ("fin", 1)
        assert calls == {"settle": 1, "spend": 0, "terminal_record": 1}

    def test_a_complete_after_a_call_refused_before_it_ran(self, tmp_path):
        """실행 전 거절(A5 — 필수 인자 없음)도 실패다 — 모델은 그 호출이 돌았다고 여기고 완료를 썼다."""
        result, ctx, provider = _run(
            [
                _turn(
                    ops=[
                        {"action": "read_file"},
                        {"action": "complete", "result": "fin"},
                    ]
                ),
                *_finish("later"),
            ],
            tmp_path,
        )
        assert (result.output, provider.call.call_count) == (
            "later",
            2,
        )  # 종전 ("fin", 1)
        assert any(
            "came after a call that failed in this turn ([1/2] read_file), so it did not "
            "run: [2/2] complete." in m.get("content", "")
            for m in ctx.get_raw_messages()
        )

    def test_every_terminal_tool_follows_the_rule(self, tmp_path):
        """끝내는 호출은 `Tool.terminal` 하나로 정한다(`complete`·`wait`·`run_skill` — 목록을 따로 두지 않는다)."""
        from agent_cli.tools.base import Tool
        from agent_cli.tools.result import ToolResult

        ran: list[str] = []

        class _TermTool(Tool):
            name = "termtool"
            description = "synthetic terminal tool"
            terminal = True
            parameters: ClassVar[dict] = {"type": "object", "properties": {}}

            def _run(self, args, *, ctx=None):
                ran.append("ran")
                return ToolResult(True, output="term ran")

        TOOLS["termtool"] = _TermTool()
        try:
            _run(
                [
                    _turn(
                        ops=[
                            {"action": "read_file", "path": str(tmp_path / "no.txt")},
                            {"action": "termtool"},
                        ]
                    ),
                    *_finish("later"),
                ],
                tmp_path,
            )
        finally:
            del TOOLS["termtool"]
        assert ran == []  # 미뤘다 — 다음 턴의 `complete` 로 끝났다 (종전 ["ran"])

    def test_a_stopped_call_is_not_a_failure(self, tmp_path):
        """정지로 끊긴 결과(``stopped``)는 실패가 아니다 — 뒤의 `complete` 는 실행된다(이미 쓴 답을 버리지 않는다)."""
        from agent_cli.tools.base import Tool
        from agent_cli.tools.result import ToolResult

        class _Cut(Tool):
            name = "cuttool"
            description = "a call cut off by the run's stop"
            parameters: ClassVar[dict] = {"type": "object", "properties": {}}

            def _run(self, args, *, ctx=None):
                return ToolResult(False, error="This run was stopped.", stopped=True)

        TOOLS["cuttool"] = _Cut()
        try:
            result, _ctx, provider = _run(
                [
                    _turn(
                        ops=[
                            {"action": "cuttool"},
                            {"action": "complete", "result": "fin"},
                        ]
                    ),
                    *_finish("later"),
                ],
                tmp_path,
            )
        finally:
            del TOOLS["cuttool"]
        assert (result.output, provider.call.call_count) == ("fin", 1)

    def test_held_calls_count_as_refused_for_no_progress(self, tmp_path):
        """앞 호출이 모두 실행 전에 거절되고 끝내는 호출이 미뤄지면 응답 전체가 거절 — 진전 없는 응답이다. 같은 응답을
        되풀이하면 지금의 상한(`NO_PROGRESS_LIMIT`)이 런을 끝낸다."""
        from agent_cli.loop.dispatch import NO_PROGRESS_LIMIT

        same = _turn(
            ops=[{"action": "read_file"}, {"action": "complete", "result": "fin"}]
        )
        result, _ctx, provider = _run([same] * NO_PROGRESS_LIMIT, tmp_path, max_turns=0)
        assert not result.success
        assert result.error.startswith(
            f"No progress: the last {NO_PROGRESS_LIMIT} responses produced nothing new"
        )
        assert provider.call.call_count == NO_PROGRESS_LIMIT
