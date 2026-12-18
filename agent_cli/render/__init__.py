"""Pluggable rendering system.

Exposes the same API as the old render.py module for backward compatibility.
All rendering goes through the active Renderer instance.
"""

from __future__ import annotations

import threading

from rich.console import Console

from agent_cli.render.base import Renderer
from agent_cli.render.minimal import MinimalRenderer

__all__ = ["MinimalRenderer", "Renderer", "get_renderer"]

# ── Global state ──────────────────────────────────
console = Console()

# Active renderer — swap this to change output style
_renderer: Renderer = MinimalRenderer(console)

# Color/icon constants (kept for backward compat with direct imports)
C = {
    "thought": "cyan",
    "action": "green",
    "observation": "medium_purple",
    "final": "yellow",
    "error": "red",
    "raw": "grey50",
    "muted": "grey46",
    "accent": "bright_cyan",
    "warn": "yellow",
    "ok": "green",
}


# ── Deferred thought (v9.24.11) ─────────────────────
# A turn's thought is held until the turn's fate is known. A format-rejected
# attempt is not stored — the retry replaces it — so its thought must not be
# drawn either: live board, the thought of a `complete` bounced for missing
# `answers` stayed on screen joined to the retry's answer, and vanished on
# reload (history never had it). Held per thread: resident agents render
# from their own worker threads. Any other output flushes it first, so the
# order on screen is unchanged — including direct ``get_renderer()`` users
# such as the shell confirm prompt.
_pending = threading.local()


def _flush_thought() -> None:
    p = getattr(_pending, "thought", None)
    if p is None:
        return
    _pending.thought = None
    _draw_thought(*p)


def flush_pending_thought() -> None:
    """Draw the held thought now (the turn it belongs to went through)."""
    _flush_thought()


def drop_pending_thought() -> None:
    """Discard the held thought — its attempt was rejected and not stored."""
    _pending.thought = None


def set_renderer(renderer: Renderer) -> None:
    """Swap the active renderer."""
    global _renderer
    _renderer = renderer


def get_renderer() -> Renderer:
    """Get the active renderer (drawing any held thought first — the caller
    is about to output something that must come after it)."""
    _flush_thought()
    return _renderer


# ── Delegating functions (backward-compatible API) ──


def render_header(
    provider: str,
    model: str,
    max_turns: int,
    skill_name: str = "",
    skill_args: str = "",
) -> None:
    _flush_thought()
    _renderer.header(
        provider, model, max_turns, skill_name=skill_name, skill_args=skill_args
    )


def render_step(
    step_type: str,
    content: str,
    turn: int,
    tool_name: str | None = None,
    tool_input: str | None = None,
    success: bool = True,
    stopped: bool = False,
    requests: list | None = None,
    hidx: int | None = None,
    media: list[dict] | None = None,
    item: str = "",
) -> None:
    # ``item`` (v10.165.0): 작업 구간 도중 흡수된 배달의 id — web 이 그 관찰 카드에 달아 블록 머리 줄에서 찾아간다.
    # ``hidx`` (v10.6.0): 이 카드가 그리는 history 레코드의 서수 — 챗의 모델 시점
    # 경계 판정용. 레코드보다 먼저 그리는 카드는 ``ctx.next_ordinal``, 뒤에 그리는
    # 카드는 ``ctx.last_ordinal`` 을 넘긴다. CLI 는 무시한다.
    # ``media`` (v10.60.0): 관찰에 딸린 이미지 참조 — web 썸네일.
    if hidx is not None:
        _renderer.note_record(hidx)
    if step_type == "thought":
        _flush_thought()  # an earlier held thought keeps its place
        _pending.thought = (content, turn)
        return
    _flush_thought()
    try:
        if step_type == "action":
            _renderer.action(tool_name or "", tool_input or "", turn)
        elif step_type == "observation":
            _renderer.observation(
                content,
                turn,
                tool_name,
                success=success,
                stopped=stopped,
                media=media,
                item=item,
            )
        elif step_type == "final":
            _renderer.final(content, turn, requests=requests)
        elif step_type == "say":
            _renderer.say(content, turn, requests=requests)
        elif step_type == "error":
            _renderer.error(content, turn)
        else:
            _renderer.status("info", content, turn)
    except Exception:
        # Fallback: print without markup to avoid Rich parsing crashes
        try:
            console.print(
                f"  [{step_type}] {tool_name or ''}: {content[:200]}",
                highlight=False,
                markup=False,
            )
        except Exception:
            import sys

            print(f"  [{step_type}] (render failed)", file=sys.stderr)


def _draw_thought(content: str, turn: int) -> None:
    try:
        _renderer.thought(content, turn)
    except Exception:
        try:
            console.print(f"  [thought] {content[:200]}", highlight=False, markup=False)
        except Exception:
            import sys

            print("  [thought] (render failed)", file=sys.stderr)


def render_turn_sep(turn: int) -> None:
    _flush_thought()
    _renderer.turn_sep(turn)


def render_status(state: str, message: str, turn: int = 0) -> None:
    _flush_thought()
    _renderer.status(state, message, turn)


def render_run_ended(reason: str, turn: int = 0, *, failed: bool = True) -> None:
    """런이 **왜 끝났는지** 한 줄 (max turns 도달·action loop 실패·기다릴 것 없음) — ``failed`` 면 오류로 그린다
    (기본; 거짓이면 중립 줄 — CLI ``●``, 웹 중립 줄).

    ``status`` 가 아니라 ``error`` 로 가는 이유: status 는 턴 사이의 휘발성
    진행 해설이라 리로드하면 사라진다. 런 종료 사유는 **대화 기록의 마지막
    줄**이고 "여기서 왜 멈췄나"를 설명하는 유일한 근거라 영속이어야 한다.
    (웹에선 종전에 status 리스너가 없어 아예 안 보였다 — 런이 이유 없이
    멈추는 것처럼 보였다.)"""
    _flush_thought()
    _renderer.error(reason, turn, failed=failed)


def render_stream_reset() -> None:
    """재전송 전 부분 출력 폐기 — 의미는 ``Renderer.stream_reset`` 참조."""
    _flush_thought()
    _renderer.stream_reset()


def render_stream_stall(
    *,
    kind: str,
    elapsed_s: float = 0.0,
    limit_s: float = 0.0,
    attempt: int = 1,
    attempts: int = 1,
) -> None:
    """스트림 무진전 상태 — 의미는 ``Renderer.stream_stall`` 참조 (v8.60.0)."""
    _flush_thought()
    _renderer.stream_stall(
        kind=kind,
        elapsed_s=elapsed_s,
        limit_s=limit_s,
        attempt=attempt,
        attempts=attempts,
    )


def render_recovery(
    raw_emission: str, intervention_message: str, reason: str, turn: int
) -> None:
    """A parse/validate failure: the model's emission was rejected and the
    loop is feeding ``intervention_message`` back before retrying. Each
    renderer decides how to delimit the failed emission, the intervention,
    and the retry (web finalizes the stream card; CLI marks + shows them)."""
    _flush_thought()
    _renderer.recovery(raw_emission, intervention_message, reason, turn)


def render_token_usage(stats: dict, turn: int, verbose: bool = False) -> None:
    _flush_thought()
    _renderer.token_usage(stats, turn, verbose)


def render_usage_totals(totals) -> None:
    """main 런이 끝났다 — 그 런의 호출 합(``loop.llm.UsageTotals``). 의미는
    ``Renderer.usage_totals`` 참조."""
    _flush_thought()
    _renderer.usage_totals(totals)


def render_context_view(view: dict) -> None:
    """컨텍스트 캐시가 바뀐 뒤(압축·FIFO·fold·복원) ContextManager 가 부른다 —
    챗이 "모델 시점" 을 그리는 사실(docs/inspector-model-view §3.1). CLI 는 no-op,
    web 은 스코프별 sticky ``ctx_view`` 이벤트."""
    _renderer.context_view(view)


def render_media_mark(field: str, values: dict[str, str]) -> None:
    """매체 참조에 기록 칸(``blocked``·``description``)이 적혔다 — ``ContextManager.record_on_media`` 가
    부른다. CLI 는 no-op, web 은 ``media_mark`` 이벤트 (영상 입력 5단계)."""
    _renderer.media_mark(field, values)


def render_media_view(left_out: dict[str, str]) -> None:
    """이번 호출에서 다른 종류가 나중이라 빠진 매체(sha256 → 나중 종류) — ``separate_media`` 모델에서
    본 호출마다 루프가 부른다. CLI 는 no-op, web 은 스코프별 sticky ``media_view`` (영상 입력 5단계)."""
    _renderer.media_view(left_out)


def render_compaction_progress(
    *,
    phase: str,
    old_tokens: int = 0,
    new_tokens: int = 0,
    evicted_count: int = 0,
    reason: str = "",
) -> None:
    """Single entry point for surfacing context-compaction lifecycle.

    ContextManager (and any future caller) routes ALL compaction-
    related user-facing output through this helper rather than
    calling ``render_status`` (or ``console.print`` / SSE emit)
    directly. Keeping the text + presentation logic in one place
    means a future upgrade (progress bar, dedicated SSE event, web
    toast) is a single-file edit — callers stay unchanged.

    ``phase`` is one of:
      - ``"start"``  — just before LLM summarisation begins.
      - ``"done"``   — after the cache has been rebuilt with the
        new summary and retained tail.
      - ``"warning"`` — LLM summarisation failed; the belt-and-braces
        FIFO fallback handled the over-budget case instead.

    The function intentionally accepts only the data needed to render the
    _flush_thought()
    notice and leaves CLI-vs-web routing to ``_renderer.compaction`` — the
    base renderer's default formats a one-line ``status``, the web renderer
    overrides it to emit a dedicated structured ``compaction`` SSE event
    the frontend renders as an inline conversation line.
    """
    _renderer.compaction(
        phase=phase,
        old_tokens=old_tokens,
        new_tokens=new_tokens,
        evicted_count=evicted_count,
        reason=reason,
    )


def render_model_detected(
    model: str, capabilities, provider: str, saved_path: str | None
) -> None:
    _flush_thought()
    _renderer.model_detected(model, capabilities, provider, saved_path)


def render_model_loaded(model: str, capabilities) -> None:
    _flush_thought()
    _renderer.model_loaded(model, capabilities)


def render_system_prompt_snapshot(
    sections: list[tuple[str, str]],
    turn: int,
    *,
    grammar: tuple[bool, str] | None = None,
    tools: list[dict] | None = None,
    tail: list[tuple[str, str]] | None = None,
    open_items: list[str] | None = None,
) -> None:
    """Hand the per-turn system prompt (named sections) to the renderer.

    ``tail`` (v10.7.0): 이 호출의 마지막 메시지 끝에 붙은 매턴 꼬리(standing
    rules·session state) — 드로어가 직전 턴과 diff 로 보여 준다.

    No-op for CLI renderers; the web renderer stores the latest snapshot
    for the Prompt Inspector (``GET /api/debug/prompt``). Routed through the
    renderer — not the server directly — so non-web renderers need no
    special-casing and the loop stays UI-agnostic. ``grammar`` is the
    decoding grammar the server enforces on this call, ``(thinking_open,
    ebnf)`` — shown beside the prompt but never counted as prompt tokens.
    ``tools`` is the function-schema list a server-parsed dialect (native_fc)
    sends as the request's ``tools[]`` instead of an ``## Available Tools``
    section — the server's chat template renders it into the prompt, so the
    inspector shows it as prompt content (v10.2.1).

    ``open_items`` (v10.63.0): 이 호출의 꼬리 Open Items 에 실린 id — 런이 끝날 때
    :func:`render_items_closed_after` 가 이것과 비교해 "이 호출 뒤에 닫힌 것" 을 낸다."""
    _flush_thought()
    _renderer.note_system_prompt(
        sections, turn, grammar=grammar, tools=tools, tail=tail, open_items=open_items
    )


def render_items_closed_after(open_now: list[str]) -> None:
    """런이 끝났다 — 아직 열린 항목 id 를 렌더러에 넘긴다 (v10.63.0).

    틀의 Tail 은 마지막 모델 호출에 **실제로 실린** 꼬리다. `complete` 로 닫힌
    요청은 그 뒤 호출이 없어 Tail 에 열린 채 남는다 — 꼬리를 새로 지어 보이면
    모델이 본 적 없는 입력이 되므로, 지어내지 않고 "이 호출 뒤에 닫힌 id" 만
    덧붙인다. 런이 어떻게 끝나든(complete·턴 상한·취소·예외) 같은 자리에서."""
    _flush_thought()
    _renderer.note_items_closed_after(open_now)


def consume_directives_reload() -> bool:
    """Whether DIRECTIVE.md was edited (web Prompt Inspector) since the last
    check — the loop rebuilds its system prompt when True. Routed through the
    renderer so the loop stays UI-agnostic (False for CLI renderers)."""
    _flush_thought()
    return _renderer.consume_directives_dirty()


def notify_directives_applied() -> None:
    """The loop just rebuilt the system prompt from an edited DIRECTIVE.md →
    tell open Prompt Inspectors to re-fetch so the prompt view reflects the
    now-applied directive (update-when-applied, not on save)."""
    _flush_thought()
    _renderer.broadcast_directives_changed()


def notify_memory_applied() -> None:
    """The loop just rebuilt the system prompt after a `memory` op → tell open
    Prompt Inspectors to re-fetch the prompt view so the ``## Session Memory``
    index reflects the change at the moment it takes effect."""
    _flush_thought()
    _renderer.broadcast_memory_changed()


def render_spinner_start(message: str = "") -> None:
    _flush_thought()
    _renderer.spinner_start(message)


def render_spinner_stop() -> None:
    _flush_thought()
    _renderer.spinner_stop()


def render_push_depth() -> None:
    _flush_thought()
    _renderer.push_depth()


def render_pop_depth() -> None:
    _flush_thought()
    _renderer.pop_depth()


def render_begin_scope(
    task_id: str,
    kind: str = "run",
    label: str = "",
    agent: str = "",
    ctx_dir: str | None = None,
) -> None:
    """Enter a nested scope — single path for skill subloops and harness jobs.
    See ``Renderer.begin_scope``."""
    _flush_thought()
    _renderer.begin_scope(
        task_id=task_id,
        kind=kind,
        label=label,
        agent=agent,
        ctx_dir=ctx_dir,
    )


def render_end_scope(
    task_id: str,
    kind: str = "run",
    success: bool = True,
    duration_s: float = 0.0,
    error: str = "",
) -> None:
    _flush_thought()
    _renderer.end_scope(
        task_id=task_id,
        kind=kind,
        success=success,
        duration_s=duration_s,
        error=error,
    )


def render_stream_chunk(text: str) -> None:
    _flush_thought()
    _renderer.stream_chunk(text)


def render_thinking_chunk(text: str) -> None:
    """스트리밍 사고(reasoning_content) 델타 — 본문과 분리 채널 (P5, v8.56.0).

    러너웨이 가시화: content 없이 사고만 수 분 이어질 수 있는데(35B 벤치
    실측 — 631s/46K 토큰 단일 생성, 화면·로그 완전 무음 → hang 오진),
    이 이벤트가 사고 진행을 스피너/상단바 카운터로 보이게 한다. transcript
    에는 싣지 않는다(본문 오염 방지). 기본 구현 no-op — 커스텀 렌더러 안전."""
    _flush_thought()
    _renderer.thinking_chunk(text)


def render_tool_call_chunk(text: str) -> None:
    """서버가 구조로 보내는 도구 호출 조각(native_fc 의 ``delta.tool_calls``) —
    본문·사고와 분리된 셋째 진행 채널 (v10.70.0). 호출 인자를 쓰는 동안 content 가
    0 이라 마르퀴·생성 줄이 무진전처럼 보이던 것을 메운다. transcript 에는 싣지
    않는다. 기본 구현 no-op."""
    _flush_thought()
    _renderer.tool_call_chunk(text)


def render_stream_end() -> None:
    _flush_thought()
    _renderer.stream_end()


def load_renderer_by_name(name: str) -> None:
    """Load and activate a renderer by filename (without .py).

    Looks for agent_cli/render/{name}.py with a class that subclasses Renderer.
    Example: load_renderer_by_name("minimal") → loads MinimalRenderer from minimal.py.
    Drop a custom `mystyle.py` with a Renderer subclass into this directory and
    `--style mystyle` will pick it up.
    """
    import importlib

    try:
        module = importlib.import_module(f"agent_cli.render.{name}")
    except ImportError:
        raise ValueError(
            f"Renderer '{name}' not found. "
            f"Expected module at agent_cli/render/{name}.py"
        )

    renderer_cls = None
    for attr_name in dir(module):
        attr = getattr(module, attr_name)
        if (
            isinstance(attr, type)
            and issubclass(attr, Renderer)
            and attr is not Renderer
        ):
            renderer_cls = attr
            break

    if renderer_cls is None:
        raise ValueError(f"No Renderer subclass found in agent_cli/render/{name}.py")

    set_renderer(renderer_cls(console))
