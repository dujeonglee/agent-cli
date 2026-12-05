"""TurnRecord — per-turn observability data for the robust-harness.

Each record captures the *outcome* of one LLM turn: what stage the parser
landed at, whether a failure was detected, and which recovery primitives
were composed for the retry. The records accumulate across sessions to
enable empirical playbook tuning (Step 4 of the roadmap).

Storage: append-only JSONL at ``{session_dir}/turns.jsonl``. No schema
versioning — any reader should ignore unknown fields. No log rotation —
session-scoped files are bounded by the session length.

Privacy: the schema deliberately excludes any LLM-generated text or user
prompt content. Only structural metadata (parse_stage, failure_signal,
primitive names, timing, token counts) is recorded.

Token usage (v8.49.0): each row also carries the provider-reported
``TokenUsage`` counts for that turn — the only on-disk record of what a
session cost. Session totals / cost / cache-hit ratio are derived by
summing rows (KPI, board stats, benchmark harnesses, ``agent-cli stats``);
the loop itself keeps only an in-memory running output total for the live
readout.

Timing and identity (v10.129.0): every row also carries ``harness_version``
and ``dialect`` (per row, not session meta — sessions resume across
versions), and the turn's client-measured times and sizes (``llm_ms``,
``ttft_ms``, ``tool_ms``, ``tools``, ``output_chars``, ``thinking_chars``,
``reasoning_tokens``). A value that was not measured is an ABSENT key, never
0 — readers count ``n`` per field. Full table: docs/ARCHITECTURE.md
"turns.jsonl".

See ``docs/robust-harness/DESIGN.md`` §3.3.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from agent_cli import __version__
from agent_cli.fsio import append_line

if TYPE_CHECKING:
    from agent_cli.providers.base import TokenUsage

# Failure signal labels — kept as bare strings for forward compatibility.
# New signal types are mapping-table additions, not new code branches
# (DESIGN.md §4 anti-patchwork invariants).
FAILURE_NO_JSON = "NO_JSON"  # A1a: parse stage 0 with non-empty content (format drift)
FAILURE_NO_OUTPUT = (
    "NO_OUTPUT"  # A1b: parse stage 0 but content is empty/whitespace-only
)
FAILURE_NO_ACTION = "NO_ACTION"  # A3: JSON parsed but action field missing
# v10.1.7: 서버가 출력 토큰을 셌는데 content·사고·tool_calls 가 전부 비었다 — 서버측
# 파서가 블록을 삼킨 것(실측: 게이트웨이가 xml_fc 의 <tool_call> 을 content 에서 지움).
FAILURE_OUTPUT_SWALLOWED = "OUTPUT_SWALLOWED"
FAILURE_UNKNOWN_TOOL = "UNKNOWN_TOOL"  # A4: action references a tool not in registry
FAILURE_SCHEMA_MISMATCH = "SCHEMA_MISMATCH"  # A5: action_input violates tool schema
FAILURE_NESTED_ENVELOPE = (
    "NESTED_ENVELOPE"  # A6: complete result wraps another envelope
)
FAILURE_ACTION_LOOP = "ACTION_LOOP"  # B1: same (action, args) repeated
# 제자리 고리 (v10.120.0, StaleGuard): 새 결과 없는 턴이 3번 연달아 — failures.jsonl 에만
# 남는다(turns.jsonl 의 턴 판정이 아니다 — 생성은 정상이었고 그 턴들의 묶음이 문제다).
FAILURE_STALE_LOOP = "stale_loop"
FAILURE_DEGENERATE = "DEGENERATE"  # A8: emission repeated the wire shape (e.g. multiple ## Thought/## Action blocks in one response) — format runaway. Observed (labelled); the dispatch still proceeds on the parsed action.
# v10.10.0: cut generations are rows too — before, a call that hit the output
# cap was never written (dispatch never ran), so "which limit?" needed the
# server log. ``stop_detail`` says which: model_cap / context_clamp /
# server_cap for a "length" stop, the detector's reason for "runaway".
FAILURE_OUTPUT_TRUNCATED = "OUTPUT_TRUNCATED"
FAILURE_RUNAWAY = "RUNAWAY"
FAILURE_FOREIGN_FORMAT = "FOREIGN_FORMAT"  # A9 (Phase 3): 바인딩 포맷이 0-op 로 읽은 emission 을 타 등록 포맷 파서가 구제 — 실행은 진행(라벨만), 구제 소스는 primitives 의 "foreign_parse:<name>" 로 기록. 실측: 35B xml_fc 스트림의 md_array 회귀 (PHASE2.md §8)


@dataclass(frozen=True)
class TurnRecord:
    """One row in the per-turn observability log.

    Rows are ordered by append (file order) and carry a ``timestamp`` — the
    natural ordering for walking records. (A per-row ``seq`` was removed: it
    counted per TurnRecorder instance, and web spawns a fresh recorder per
    run_loop call, so seq reset mid-session and collided.) ``failure_signal``
    is None on a successful turn; ``primitives_applied`` is empty when no
    recovery happened.

    Recovery rate is *not* stored on the record — it's derived at analysis
    time by walking forward from a failed turn until the next non-failed
    turn (or session end). Keeping that as a query rather than a stored
    field avoids retrospective writes.
    """

    model: str
    timestamp: str  # ISO 8601 UTC
    parse_stage: int  # 0=fail, 1=json.loads, 2=json_repair, 3=regex
    failure_signal: str | None = None
    primitives_applied: list[str] = field(default_factory=list)
    # Provider-reported usage for this turn, copied verbatim from
    # ``TokenUsage`` (same field names, same semantics): ``input_tokens``
    # EXCLUDES the two cache fields, so billable/context input is the sum
    # of the three. All 0 when the provider reports no usage (mocks,
    # servers without a usage block) — readers must not treat 0 as "unknown".
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    # v10.10.0: set only on rows the loop did NOT dispatch (a "length" or
    # "runaway" stop). None on a dispatched turn — it means "normal", not
    # "unknown".
    stop_reason: str | None = None
    stop_detail: str | None = None


@dataclass(frozen=True)
class CallMetrics:
    """One provider call as the client saw it (v10.129.0) — ``LLMCaller``
    measures, the recorder writes. ``llm_ms`` is the wall clock around
    ``provider.call`` (the provider's own retries and stream reconnects
    included, request assembly before it excluded). ``output_chars`` /
    ``thinking_chars`` are the lengths of the content and thinking text the
    provider returned (a cut generation's partial text included)."""

    llm_ms: int
    output_chars: int
    thinking_chars: int
    #: 이 본 호출 앞에서 한 설명 호출들 (영상 입력 4단계, §18) — ``[종류, sha256 앞 16자, 결과, ms, 입력 토큰,
    #: 출력 토큰]``, 결과는 "ok"·"failed"·"stopped". 경로·글은 싣지 않는다.
    describes: tuple = ()


#: ``classify_output_cap`` 이 내는 값 전부 — ``agent-cli stats`` 의 ``stop_detail``
#: 어휘(v10.130.0).
OUTPUT_CAP_KINDS = ("model_cap", "context_clamp", "server_cap", "unknown")


def classify_output_cap(
    output_tokens: int | None, requested: int | None, clamped: bool
) -> str:
    """Which limit ended a ``length`` stop (v10.10.0).

    ``requested`` is the ``max_tokens`` the loop sent, ``clamped`` whether the
    loop shrank it to fit the context window (``LLMCaller._call_llm``).

    - ``model_cap``: the model's own output cap was reached.
    - ``context_clamp``: the loop's window-fit clamp was reached — the only
      way the context ends a generation, since the server never gets a
      request whose prompt + output exceed the window.
    - ``server_cap``: the server stopped short of what was asked (omlx
      clamps on its own; its log prints max_tokens vs request_max_tokens).
    - ``unknown``: no usage or no request size to compare.
    """
    if output_tokens is None or not requested:
        return "unknown"
    if output_tokens >= requested:
        return "context_clamp" if clamped else "model_cap"
    return "server_cap"


class TurnRecorder:
    """Append-only writer for ``turns.jsonl``.

    Disabled (no-op) when:
      - ``session_dir`` is None (headless / subagent / no session)
      - ``enabled`` is False (user passed ``--no-record-turns``)

    The writer is intentionally simple — open/close per record, no buffer.
    Cost is dominated by one ``write()`` per turn (microseconds), not
    file-handle overhead. Crash safety: each line is fully written before
    the call returns; partial lines on crash are easy to tolerate at
    analysis time (drop the last line if it doesn't parse).
    """

    def __init__(
        self,
        session_dir: Path | None,
        enabled: bool = True,
        *,
        dialect: str,
    ):
        #: 이 루프의 방언 이름 — 줄마다 적는다(v10.129.0).
        self._dialect = dialect
        self._path: Path | None
        if session_dir is None or not enabled:
            self._path = None
        else:
            self._path = Path(session_dir) / "turns.jsonl"

    @property
    def enabled(self) -> bool:
        return self._path is not None

    def _identity(self) -> dict:
        """줄마다 붙는 두 필드 — 기록을 버전·방언별로 나눠 읽게 한다."""
        return {"harness_version": __version__, "dialect": self._dialect}

    def record(
        self,
        *,
        model: str,
        parse_stage: int,
        failure_signal: str | None = None,
        primitives_applied: list[str] | None = None,
        usage: TokenUsage | None = None,
        stop_reason: str | None = None,
        stop_detail: str | None = None,
        call: CallMetrics | None = None,
        tool_ms: int | None = None,
        tools: list[list] | None = None,
    ) -> None:
        """Append one record to ``turns.jsonl``. No-op when disabled.

        ``usage`` is the turn's ``LLMResponse.usage`` (None when the
        provider reported nothing → zero counts). ``stop_reason`` /
        ``stop_detail`` (v10.10.0) are given only for a cut generation.

        v10.129.0 — ``call`` is the provider call's :class:`CallMetrics`;
        ``tool_ms`` the dispatch wall clock (None = nothing was dispatched);
        ``tools`` the executions as ``[name, ok, ms]`` (names only — never
        arguments, results or paths). Absent values are left out of the row."""
        if self._path is None:
            return

        ts = datetime.now(timezone.utc).isoformat()
        rec = TurnRecord(
            model=model,
            timestamp=ts,
            parse_stage=parse_stage,
            failure_signal=failure_signal,
            primitives_applied=list(primitives_applied) if primitives_applied else [],
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            cache_read_input_tokens=usage.cache_read_input_tokens if usage else 0,
            cache_creation_input_tokens=(
                usage.cache_creation_input_tokens if usage else 0
            ),
            stop_reason=stop_reason,
            stop_detail=stop_detail,
        )
        row = asdict(rec)
        row.update(self._identity())
        if usage is not None:
            row["reasoning_tokens"] = usage.reasoning_tokens
            if usage.ttft_ns > 0:
                row["ttft_ms"] = round(usage.ttft_ns / 1e6)
        if call is not None:
            row["llm_ms"] = call.llm_ms
            row["output_chars"] = call.output_chars
            row["thinking_chars"] = call.thinking_chars
            if call.describes:
                row["describes"] = [list(d) for d in call.describes]
        if tool_ms is not None:
            row["tool_ms"] = tool_ms
        if tools:
            row["tools"] = [[str(n), bool(ok), int(ms)] for n, ok, ms in tools]
        line = json.dumps(row, ensure_ascii=False)
        # Parent dir is normally created by ContextManager. Recreate
        # defensively in case it got removed between construction and
        # the first write (external cleanup, parallel `rm -rf` of
        # `.agent-cli/sessions/`, etc.). Without this guard parallel
        # delegate workers crash on the first recorded turn — see the
        # matching defensive mkdir in
        # ``ContextManager._append_to_history``.
        append_line(self._path, line)

    def record_compaction(
        self,
        *,
        tokens_before: int,
        tokens_after: int,
        evicted_count: int,
        fallback_used: bool,
        failure_signal: str | None = None,
        duration_ms: float = 0.0,
        summary_shape: str | None = None,
        shape_fallback: str | None = None,
    ) -> None:
        """Append a compaction event to ``turns.jsonl`` (NFR-CC-6).

        Recorded as ``event: "compaction"`` so analysis scripts can
        filter cleanly from the per-turn ``TurnRecord`` rows (which
        don't carry an ``event`` key). No-op when the recorder is
        disabled.

        ``fallback_used`` flags belt-and-braces FIFO activation —
        either because ``_compact()`` raised (``failure_signal`` set)
        OR because the rebuilt cache was still over budget
        (``failure_signal`` None, ``fallback_used`` True). Both cases
        share the same downstream signal so threshold / cap tuning
        can sweep them together.

        ``summary_shape`` (v10.123.0) — which request shape produced the
        summary: ``"boundary"`` (the main request cut at the last evicted
        message + instruction) or ``"transcript"`` (summarisation prompt +
        excerpt transcript); None when summarisation failed.
        ``shape_fallback`` — why the boundary shape was skipped or rejected
        (``too_large: …``, ``error: …``, ``empty``, ``not_summary``,
        ``no_prefix``); None when it was not tried or succeeded.
        """
        if self._path is None:
            return

        rec = {
            "event": "compaction",
            **self._identity(),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "evicted_count": evicted_count,
            "fallback_used": fallback_used,
            "failure_signal": failure_signal,
            "duration_ms": duration_ms,
            "summary_shape": summary_shape,
            "shape_fallback": shape_fallback,
        }
        append_line(self._path, json.dumps(rec, ensure_ascii=False))
