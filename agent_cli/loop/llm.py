"""`AgentLoop` 의 협력자 `LLMCaller` — 모델 호출 (docs/ARCHITECTURE.md §5.1)."""

from __future__ import annotations

import time
from dataclasses import dataclass

from agent_cli import images as _images
from agent_cli import media as _media
from agent_cli import verbose as _verbose
from agent_cli import video as _video
from agent_cli.constants import (
    DEFAULT_STREAM_IDLE_TIMEOUT_S,
    STOP_INCOMPLETE_TOOL_CALL,
    STOP_SERVER_ERROR,
    STREAM_MAX_ATTEMPTS,
)
from agent_cli.context.overflow import classify_overflow
from agent_cli.context.render import request_bytes
from agent_cli.loop.prompt import SystemPromptSvc
from agent_cli.loop.state import _RETRY, LoopConfig, LoopState
from agent_cli.prompts.compaction import SUMMARY_HEADINGS, SUMMARY_IMAGES_LINE
from agent_cli.prompts.session_state import COMPACTION_NOTICE_STEPS
from agent_cli.providers.base import CallSettings, thinking_switch
from agent_cli.providers.capabilities import binding_sees_kind
from agent_cli.recovery.observability import CallMetrics
from agent_cli.render import (
    render_media_view,
    render_spinner_start,
    render_spinner_stop,
    render_status,
    render_step,
    render_stream_chunk,
    render_stream_end,
    render_system_prompt_snapshot,
    render_thinking_chunk,
    render_tool_call_chunk,
)
from agent_cli.session_slots import get_job_registry
from agent_cli.token_estimator import utf8_len
from agent_cli.tools.result import ToolResult
from agent_cli.verbose import debug_log as _debug_log

# Max shrink-and-retry attempts per turn when the server rejects the
# prompt as too long (flow 2 reactive recovery). Each attempt sheds more
# history via ``ContextManager.force_fit``; the bound stops a runaway
# loop when the cache cannot shrink enough or the server keeps rejecting.
_MAX_OVERFLOW_RETRIES = 5
#: 서버가 매체를 거절해 빼고 다시 보낼 때의 상태 줄 (사람용).
IMAGE_RETRY_STATUS = "Server rejected an image as undecodable — retrying without it"
VIDEO_RETRY_EARLIER_STATUS = (
    "Server rejected a video — retrying without the earlier videos"
)
VIDEO_RETRY_NEW_STATUS = "Server rejected a video — retrying without the new videos"
# Compaction ratio: the per-call target is ``context_window × ratio − system −
# session state − minimum output`` (default 1.0 — the window is the trigger)
# and compaction runs the moment the cache EXCEEDS that target — there is no
# separate trigger threshold.
# The value lives on the ContextManager (``self.ctx.compaction_ratio``) so the
# web slider can tune it live; both the preventive (flow 1) and
# overflow-recovery (flow 2) target computations in _call_llm read it from there.


class LLMCaller:
    """LLM 콜 소유자 (C1 PR-3 승격 클러스터) — 스트리밍 호출, 예방 압축
    (ensure_within)·오버플로 재시도 카운터, 압축 요약 콜.

    의존은 명시 주입 5종: cfg/state/ctx/provider/prompt(SystemPromptSvc).
    전유 상태 ``overflow_retries`` 소유. 턴 오케스트레이션(_execute_turn:
    훅 발화·truncation 처리·dispatch 진입)은 AgentLoop 에 남는다 — 이
    객체는 "한 번의 호출"만 안다.
    """

    def __init__(
        self,
        config: LoopConfig,
        state: LoopState,
        ctx,
        provider,
        prompt: SystemPromptSvc,
    ) -> None:
        self.cfg = config
        self.state = state
        self.ctx = ctx
        self.provider = provider
        self.prompt = prompt
        # Reactive context-overflow recovery (flow 2) 카운터 — 현재 턴에서
        # 축소-재시도한 횟수. _MAX_OVERFLOW_RETRIES 로 유계.
        self.overflow_retries = 0
        # 서버가 거절한 매체 (v10.113.0 그림, docs/vision/DESIGN.md §15) — 400 뒤 재시도가
        # 뺄 매체(sha256 → 사유). 재시도 요청에만 얹고(``media.with_marks``), 그 호출이
        # 성공하면 기록에 적고(``ctx.record_on_media``) 비운다. 재시도도 실패하면 아무것도
        # 적지 않고 비운다. 비어 있지 않은 동안은 재시도 중이다.
        self._leave_out: dict[str, str] = {}
        # 그 뒤에 남은 재시도 단계 — ``(뺄 매체, 상태 줄)``. 그림 디코딩 불가는 단계가 하나, 영상 거절은 둘까지
        # (결정 11: 이전 영상을 뺀다 → 새 영상을 뺀다). 재시도가 같은 종류의 거절로 실패하면 다음 단계로.
        self._retry_steps: list[tuple[dict[str, str], str]] = []
        # 설명 (영상 입력 4단계, docs/vision/DESIGN.md §18) — 이 본 호출 앞에서 한 설명 호출의 기록(turns.jsonl 의
        # ``describes``)과, 이 루프에서 설명에 실패한 sha256(같은 루프 안에서는 다시 시도하지 않는다 — 다음 런·resume 에서).
        self._describes: list[tuple] = []
        self._describe_failed: set[str] = set()
        # Size of the last session-state block, reserved from the next turn's
        # compaction budget (see _call_llm).
        self._state_tokens = 0
        self._state_bytes = 0
        # 마지막 호출의 실측 입력을 칸으로 나눈 것 (``_input_split``) — 턴 통계가 싣는다.
        self.last_input_split: dict | None = None
        # 압축 안내 단계 중 아직 안 띄운 것 (v9.26.4) — 넘는 턴에 한 번씩
        self._compaction_armed: set[float] = set(COMPACTION_NOTICE_STEPS)
        # 디코딩 문법 (v9.24.0) — 도구 집합은 루프 수명 동안 불변이라 한 번
        # 만들고, `<think>` 열림/닫힘 두 변형만 든다.
        self._grammar_cache: dict[bool, str | None] | None = None
        # 직전 콜에 문법이 실렸는가 — 턴 통계(📐)가 읽는다.
        self._grammar_used = False
        # 직전 콜이 보낸 max_tokens 와 그것이 창 맞춤 클램프였는지 (v10.10.0) —
        # length 절단이 어느 상한이었는지(classify_output_cap) 코어가 판정.
        self.last_max_tokens_requested: int | None = None
        self.last_max_tokens_clamped = False
        # 직전 성공 호출의 클라이언트 측정 (v10.129.0, ``CallMetrics``) — 턴 기록이
        # 싣는다. 호출마다 먼저 비우므로 실패한 호출 뒤에 앞 값이 남지 않는다.
        self.last_call: CallMetrics | None = None

    # 요청 max_tokens 클램프 (v8.53.0): 예산은 더 이상 max_output 을 선제
    # 예약하지 않으므로(아래 _call_llm), 남은 창을 넘는 max_tokens 요청이
    # 가능해진다. omlx 는 스스로 클램프하지만(server 로그의
    # request_max_tokens vs max_tokens) 엄격한 OpenAI 호환 서버는 400 을
    # 던져 매턴 flow-2 낭비 루프가 되므로 요청 직전에 명시 클램프한다.
    # MARGIN 은 chars/4 추정 오차 여유, FLOOR 는 음수/0 방지 하한 — 하한을
    # 보내 절단되면 기존 length 가드가, 400 이면 flow 2 가 처리한다.
    _MAX_TOKENS_MARGIN = 512
    _MIN_REQUEST_OUTPUT_TOKENS = 1024

    def _tail_sections(self) -> list[tuple[str, str]]:
        """이 호출의 마지막 메시지에 붙은 매턴 꼬리 (v10.7.0 드로어 diff 용)."""
        from agent_cli.prompts.session_state import split_tail

        msgs = self.state.messages
        last = msgs[-1].get("content") if msgs else None
        return split_tail(last)[1] if isinstance(last, str) else []

    def _input_split(self, total: int) -> dict | None:
        """서버가 센 입력 ``total`` 을 시스템·함수 스키마·꼬리·대화로 나눈다.

        서버는 합계만 준다. 캐시 밖 세 칸은 바이트 × 실측 비율로 매기고 대화는
        나머지다 — 네 칸의 합이 실측과 정확히 같다. 화면의 "모델이 지금 보는 양"
        이 이 값을 쓴다(추정 합이 아니라 실측)."""
        ratio = self.ctx.token_ratio if self.ctx else None
        if ratio is None:
            return None
        system = round(utf8_len(self.prompt.system) * ratio)
        tools = round(utf8_len(self._function_schemas_text()) * ratio)
        tail = round(self._state_bytes * ratio)
        return {
            "system": system,
            "tools": tools,
            "tail": tail,
            "convo": max(total - system - tools - tail, 0),
        }

    def _function_schemas_text(self) -> str:
        """요청 ``tools[]`` 의 JSON 본문 — 캐시 밖 고정 몫의 크기를 잴 때 쓴다."""
        tools = self._function_schemas()
        if not tools:
            return ""
        if getattr(self, "_function_schemas_text_cache", None) is None:
            import json

            self._function_schemas_text_cache = json.dumps(tools, ensure_ascii=False)
        return self._function_schemas_text_cache

    def _function_schemas(self) -> list[dict] | None:
        """native_fc (v10.2.0): 요청에 실을 OpenAI 함수 스키마 — 프롬프트의
        `## Available Tools` 와 **같은 소스**(effective_tool_names · 스키마 ·
        인라인 가이드)로 만든다. description = 한 줄 설명 +
        가이드 전문(NATIVE.md N1). 캐시해 두고 재사용한다."""
        if not getattr(self.cfg.dialect, "server_parsed", False):
            return None
        if getattr(self, "_function_schemas_cache", None) is None:
            from agent_cli.prompts.system_prompt import function_schemas_for

            self._function_schemas_cache = function_schemas_for(
                self.cfg.tools_list,
                self.cfg.dialect,
                ask_guide=self.cfg.kind.ports.ask_guide(),
            )
        return self._function_schemas_cache

    def _decoding_grammar(self, thinking: bool) -> tuple[bool, str] | None:
        """이 콜의 디코딩 문법 (v9.24.0) — 서버가 강제하고(capabilities
        ``supports_grammar``) 세션이 끄지 않았을 때만. 도구 집합과 스키마는
        **프롬프트와 같은 함수**에서 나온다(`effective_tool_names` ·
        `flat_param_schemas`) — 문법이 프롬프트가
        가르친 것을 막거나 안 가르친 것을 허용하면 안 된다. `<think>` 블록이
        열린 채 생성이 시작되는지는 thinking 정책에서 읽는다."""
        from agent_cli.context.manager import grammar_active

        caps = self.cfg.capabilities
        override = self.ctx.grammar_override if self.ctx else None
        if getattr(self.cfg.dialect, "server_parsed", False):
            return None  # v10.2.0: 서버가 파싱한다 — 문법 없음
        if not grammar_active(override, caps.supports_grammar):
            return None
        if self._grammar_cache is None:
            from agent_cli.tools.registry import (
                TOOLS,
                allows_extra_keys,
                effective_tool_names,
                flat_param_schemas,
            )

            tools = []
            for name in effective_tool_names(self.cfg.tools_list):
                schema = TOOLS.get(name)
                if schema is None:
                    continue
                params = schema.parameters
                tools.append(
                    (name, flat_param_schemas(name, params), allows_extra_keys(params))
                )
            self._grammar_cache = {
                open_: self.cfg.dialect.grammar(tools, thinking_open=open_)
                for open_ in (False, True)
            }
        thinking_open = bool(thinking_switch(caps, thinking))
        return thinking_open, self._grammar_cache[thinking_open]

    def _build_session_state(self, budget: int) -> str:
        """The volatile state block appended to the last message each turn —
        context pressure, turn budget, the live agent roster and the session
        memory index (see ``prompts/session_state.py`` for why the tail).

        Assembled HERE rather than in ContextManager because this is where the
        inputs live: the turn counter (state), the agent registry (config) and
        the model's budget. Reuses the same section renderers the system prompt
        used before the move, so the model sees identical headings.

        ``budget`` is the live compaction target; it decides only whether the
        one-time ``COMPACTION_NOTICE`` (80%, v10.9.0) rides this turn — early
        enough for the model to save something with ``memory``. The tail
        itself carries no usage figure (v10.9.0: the percentage made models
        stall just under the target, see ``session_state._context_line``)."""
        from agent_cli.memory import render_index
        from agent_cli.prompts.session_state import (
            build_session_state,
            compaction_notice_due,
        )
        from agent_cli.prompts.system_prompt import TASK_GUIDELINES

        # 꼬리 로스터는 종류가 정한다 (v10.88.0): main 은 레지스트리 로스터(`agent` 도구가
        # 있을 때), 상주는 동료 로스터(매 턴 새로 — 런 도중 spawn 된 동료도 다음 턴에 보인다),
        # private·스킬은 각자의 답.
        agents = self.cfg.kind.tail_roster(self.cfg.tools_list)
        memory = ""
        if self.ctx is not None and self.ctx.session_dir:
            memory = render_index(self.ctx.session_dir)
        # **1건에도 싣는다.** 합쳐진 런(실측 10%)에서만 보이면 모델이 id
        # 어휘를 배울 기회가 없다 — 그때 처음 본 필드를 곧바로 채우라는
        # 요구가 된다. 항상 보여주면 습관이 되고, 거부·통지는 여전히
        # 합쳐진 런에서만 걸려 90% 런의 턴·각주는 안 는다.
        # `wait` 는 깨울 길이 있는 루프에만 광고된다(`requires_handler="wake"`) —
        # 그 루프에서만 "못 닫으면 wait" 를 꼬리말에 붙인다 (v10.67.1).
        can_wait = "wait" in self.cfg.tools_list
        items = self.state.ledger.block(can_wait=can_wait)
        # 내가 사람에게 건 열린 질문 (6a) — 질문이 열린 턴에만 선다
        questions = self.state.ledger.questions_block(can_wait=can_wait)
        used = self.ctx.get_estimated_tokens() if self.ctx else 0
        notice, self._compaction_armed = compaction_notice_due(
            used, budget, self._compaction_armed
        )
        job_reg = get_job_registry()
        jobs = (
            job_reg.render_tail(self.cfg.kind.ports.owner)
            if job_reg is not None
            else ""
        )
        # 정보원 목록 (v10.57.0) — fetch 가 없는 루프(감사자 등)엔 쓸 수 없는 주소다.
        # 파일은 턴마다 읽는다: 🌐 드로어에서 바꾸면 다음 턴부터.
        web = ""
        if "fetch" in self.cfg.tools_list:
            from agent_cli.web_sources import render as render_web_sources

            web = render_web_sources()
        return build_session_state(
            compaction_notice=notice,
            notice_memory="memory" in self.cfg.tools_list,
            # 꼬리의 턴 줄은 구간의 턴(5c-1) — 턴 상한이 세는 것과 같다
            turn=self.state.turn - self.state.segment_turn0,
            max_turns=self.cfg.kind.max_turns,
            agents=agents,
            memory=memory,
            web_sources=web,
            items=items,
            jobs=jobs,
            questions=questions,
            guidelines=TASK_GUIDELINES,
            answer_route=self.cfg.kind.prompt_profile().answer_route,
        )

    def _interrupt_check(self) -> bool:
        """Zero-arg predicate the provider polls per chunk to break a
        mid-generation stream (Ctrl+C / web stop)."""
        ev = self.state.stop_event
        return bool(ev and ev.is_set())

    def _call_llm(self):
        """LLM call with overflow retry and streaming. Returns response or sentinel."""
        self._describes = []
        # flow 1 — preventive compaction before the call. The threshold
        # uses the live system-prompt size and the model's window, so it
        # reflects real headroom (not a fixed budget). ``sys_tokens`` is
        # reused below to reconcile the cache against the server's actual
        # input count once the call succeeds.
        # 캐시와 같은 척도로 센다(실측 비율이 있으면 바이트 × 비율). 함수 스키마
        # (native_fc 의 요청 ``tools[]``)도 캐시 밖 고정 몫이다.
        outside_text = self.prompt.system + self._function_schemas_text()
        sys_tokens = self.ctx.estimate_text_tokens(outside_text) if self.ctx else 0
        clamped_max_tokens: int | None = None
        if self.ctx:
            # v8.53.0: cap 은 **총입력(system + 대화 + 세션상태) 기준** —
            # ``context_window × compaction_ratio`` 에서 system 실측과 직전
            # 턴의 세션-상태 블록 크기(메시지 꼬리라 request 에는 포함,
            # ``system`` 에는 미포함; 턴 간 안정적이라 직전 값 예약)를 빼면
            # 동적 캐시의 몫이 나온다. 종전엔 max_output_tokens 까지 선제
            # 예약해 ratio 0.8 이 "창의 42%" 에서 발화하는 비직관을 낳았다
            # (262K 창 + 등록 max_output 131K 실측). 출력은 예약 대신 아래
            # 요청-시 클램프 + 기존 length 가드 / flow 2 가 담당한다.
            # v10.11.0: 최소 출력 몫(하한+여유)도 뺀다 — 비율 1.0 이면 캐시가 창을
            # 다 채워 아래 클램프가 하한 1024 를 내고도 창을 넘는 요청이 됐다.
            target = max(
                int(self.cfg.capabilities.context_window * self.ctx.compaction_ratio)
                - sys_tokens
                - self._state_tokens
                - (self._MIN_REQUEST_OUTPUT_TOKENS + self._MAX_TOKENS_MARGIN),
                1,
            )
            self.ctx.ensure_within(target)
            state = self._build_session_state(target)
            self._state_tokens = self.ctx.estimate_text_tokens(state)
            self._state_bytes = utf8_len(state)
            self.ctx.set_session_state(state)
            self.state.messages = self.ctx.get_messages()
            if self._describe_pushed_out():
                self.state.messages = (
                    self.ctx.get_messages()
                )  # 줄에 설명이 실린 모양으로
            # 요청 max_tokens 를 남은 창에 맞춰 클램프 (모듈 상수 주석 참조)
            prompt_est = (
                sys_tokens + self._state_tokens + self.ctx.get_estimated_tokens()
            )
            available = (
                self.cfg.capabilities.context_window
                - prompt_est
                - self._MAX_TOKENS_MARGIN
            )
            clamped = max(
                min(self.cfg.capabilities.max_output_tokens, available),
                self._MIN_REQUEST_OUTPUT_TOKENS,
            )
            if clamped != self.cfg.capabilities.max_output_tokens:
                clamped_max_tokens = clamped
        self.last_max_tokens_requested = (
            clamped_max_tokens
            if clamped_max_tokens is not None
            else self.cfg.capabilities.max_output_tokens
        )
        self.last_max_tokens_clamped = clamped_max_tokens is not None

        # --verbose (v9.24.3): what is about to be sent — bounded per-message
        # view into verbose.jsonl (the conversation itself is history.jsonl).
        if _verbose.enabled():
            _verbose.record(
                "context",
                scope=_verbose.scope_of(self.ctx.session_dir if self.ctx else None),
                turn=self.state.turn,
                messages=_verbose.context_entries(self.state.messages),
            )
        _debug_log(
            f"LLM_CALL turn={self.state.turn} skill={self.cfg.kind.skill_name or 'main'} msg_count={len(self.state.messages)}"
        )

        # Build streaming callback: stops spinner on first chunk, then streams
        spinner_active = True

        def on_chunk(text: str) -> None:
            nonlocal spinner_active
            if spinner_active:
                render_spinner_stop()
                spinner_active = False
            render_stream_chunk(text)

        def on_thinking(text: str) -> None:
            # P5 (v8.56.0): 사고 델타도 스피너를 멈추고 진행 카운터로 —
            # content 없이 사고만 수 분 이어지는 러너웨이가 무음이 되지 않게.
            nonlocal spinner_active
            if spinner_active:
                render_spinner_stop()
                spinner_active = False
            render_thinking_chunk(text)

        def on_tool_call(text: str) -> None:
            # v10.70.0: 서버가 구조로 보내는 호출 조각(native_fc)도 진행 카운터로 —
            # 긴 python 호출을 쓰는 동안 ~0 tokens 로 멈춘 듯 보이던 것을 메운다.
            nonlocal spinner_active
            if spinner_active:
                render_spinner_stop()
                spinner_active = False
            render_tool_call_chunk(text)

        if self.cfg.kind.skill_name:
            render_spinner_start(f"skill:{self.cfg.kind.skill_name}")
        else:
            render_spinner_start()
        thinking = bool(self.ctx.thinking) if self.ctx else False
        decoding = self._decoding_grammar(thinking)
        grammar = decoding[1] if decoding else None
        # Prompt Inspector snapshot: what THIS call's system prompt looks
        # like, as named sections. No-op for CLI renderers (store-only on
        # web), so per-turn cost is negligible. 문법은 프롬프트가 아니라
        # 서버가 강제하는 것 — "모델이 받는 것" 이라 같은 창에 보이되,
        # 섹션이 아니라 별도 인자로 넘겨 프롬프트 토큰 합계에 섞이지 않는다.
        render_system_prompt_snapshot(
            self.prompt.sections,
            self.state.turn,
            grammar=decoding,
            tools=self._function_schemas(),
            tail=self._tail_sections(),
            open_items=self.state.ledger.pin_ids(),
        )
        self._grammar_used = bool(grammar)

        system, shared = self._request_head()
        request_messages = _media.with_marks(
            self.state.messages, "blocked", self._leave_out
        )
        self._show_left_out(request_messages)
        self.last_call = None
        started = time.monotonic()
        try:
            response = self.provider.call(
                messages=request_messages,
                system=system,
                model=self.cfg.model,
                capabilities=self.cfg.capabilities,
                on_chunk=on_chunk,
                on_thinking=on_thinking,
                on_tool_call=on_tool_call,
                degeneration_check=self.cfg.dialect.is_degenerate,
                # 게이트 문자는 wire shape 소유(P0-4) — 커스텀 플러그인 폴백 "#".
                degeneration_trigger=getattr(
                    self.cfg.dialect, "degeneration_trigger", "#"
                ),
                # v10.1.4: 미닫힘 <think> 를 프로바이더가 EOF 까지 삼키면 뒤따르는
                # 호출까지 사라져 content 가 비고(NO_OUTPUT), 방언의 정지점
                # (v7.11.4) 은 손도 못 댄다 — 정지점을 프로바이더에 준다.
                thinking_stop=getattr(self.cfg.dialect, "thinking_stop", None),
                interrupt_check=self._interrupt_check,
                # 세션-런타임 노브 스냅샷 (v8.55.0, base.CallSettings):
                # thinking 오버라이드·스트림 무진전 한도·클램프 max_tokens.
                # 공유 ctx 라 web 변경이 이 콜부터 즉시 반영.
                settings=CallSettings(
                    thinking=thinking,
                    grammar=grammar,
                    max_output_tokens=clamped_max_tokens,
                    # 스트림 무진전 노브·tools·🎲 샘플링·막은 그림 — 경계 요약 호출과
                    # 같은 한 곳에서(``_request_head``).
                    **shared,
                ),
            )
            self.last_call = CallMetrics(
                llm_ms=round((time.monotonic() - started) * 1000),
                output_chars=len(response.content or ""),
                thinking_chars=len(response.thinking or ""),
                describes=tuple(self._describes),
            )
            # flow 1 (part B) — re-anchor the cache to the server's actual
            # input count and refresh the tokens-per-byte ratio from it, so an
            # estimate can't compound across turns. usage covers the whole
            # request; everything that is not the cache (system prompt,
            # function schemas, per-turn tail) is subtracted. No-op without
            # usage.
            if self.ctx and response.usage:
                self.ctx.reconcile_actual_tokens(
                    response.usage.total_input_tokens,
                    request_bytes=utf8_len(self.prompt.system)
                    + request_bytes(self.state.messages, self._function_schemas()),
                    outside_bytes=utf8_len(outside_text) + self._state_bytes,
                    image_tokens=_media.messages_media_tokens(
                        _media.with_marks(
                            self.state.messages, "blocked", self._leave_out
                        )
                    ),
                )
                self.last_input_split = self._input_split(
                    response.usage.total_input_tokens
                )
            # A successful call means we're no longer in overflow for this
            # turn — reset the counter so a later turn gets a fresh budget
            # of shrink-and-retry attempts.
            self.overflow_retries = 0
            if self._leave_out and self.ctx:
                # 뺀 재시도가 성공했다 — 이제야 기록에 적는다.
                self.ctx.record_on_media("blocked", self._leave_out)
            self._leave_out = {}
            self._retry_steps = []
            return response
        except Exception as e:
            overflow_amounts = classify_overflow(e)
            if (
                overflow_amounts is not None
                and self.ctx
                and self.overflow_retries < _MAX_OVERFLOW_RETRIES
            ):
                # Reactive recovery (flow 2): the server rejected the
                # prompt as too long. Trust its count over our local
                # estimate, shrink the cache toward the limit, and retry.
                # ``classify_overflow`` gates on HTTP 400/413 so a non-overflow
                # error never reaches force_fit (AUDIT L-1); a None result
                # falls through to the normal failure path below.
                # 서버가 한도를 말하지 않으면 모델의 창 — 한도는 창 하나(v10.185.0).
                actual, limit = overflow_amounts
                window = self.cfg.capabilities.context_window
                target = int((limit or window) * self.ctx.compaction_ratio)
                if self.ctx.force_fit(target, actual_tokens=actual):
                    self.overflow_retries += 1
                    render_status(
                        "running",
                        f"Context overflow — shrinking and retrying "
                        f"({self.overflow_retries}/{_MAX_OVERFLOW_RETRIES})...",
                    )
                    self.state.messages = self.ctx.get_messages()
                    self.state.turn -= 1
                    return _RETRY
                # force_fit could not shrink further (only the anchor
                # remains) — fall through to a clean failure.
            if self.ctx:
                step = self._next_retry_step(e)
                if step is not None:
                    self._leave_out, status = step
                    render_status("running", status)
                    self.state.turn -= 1
                    return _RETRY
            # 뺀 재시도도 실패했으면 아무것도 기록하지 않는다.
            self._leave_out = {}
            self._retry_steps = []
            _debug_log(
                f"LLM call failed: model={self.cfg.model} iter={self.state.turn} skill={self.cfg.kind.skill_name} error={e}"
            )
            # 사람에게 보이는 줄의 연결 오류는 한 줄 분류로 (v10.126.0) — urllib3 객체
            # repr(``<…HTTPConnection object at 0x…>``)를 화면에 내지 않는다. 원문은
            # 위 디버그 로그에. 아래 ToolResult(호출자·모델이 받는 것)는 그대로다.
            from agent_cli.providers.http import classify_connection_error

            kind = classify_connection_error(e)
            shown = f"{type(e).__name__}: {kind[0]}" if kind else str(e)
            render_step(
                "error",
                f"LLM call failed (model={self.cfg.model}, iter={self.state.turn}): "
                f"{shown}",
                self.state.turn,
            )

            return ToolResult(False, error=f"LLM call failed: {e}")
        finally:
            if spinner_active:
                render_spinner_stop()
            else:
                render_stream_end()

    def _next_retry_step(self, e: Exception) -> tuple[dict[str, str], str] | None:
        """서버가 매체를 거절했을 때 다음 재시도 — ``(뺄 매체, 상태 줄)`` 또는 None(재시도 없음, 실패로).

        재시도 중(뺌이 대기 중)이면 같은 판정의 거절일 때만 남은 단계로 간다. 아니면 새로 단계를 짠다:
        - 그림 디코딩 불가(v10.113.0): 마지막 성공 호출 뒤 들어온 그림(``media.new_media``)을 뺀다 — 한 단계.
        - 영상 거절(결정 10·11): 요청에 막히지 않은 영상이 실렸을 때만. ① 이전 영상(새 것이 아닌 영상)을 빼고, 그래도
          거절이면 ② 새 영상을 뺀다 — 없는 쪽의 단계는 건너뛴다. 사유는 첫 거절의 문장 하나.
        기록은 성공한 단계의 뺌만(`_call_llm` 의 성공 갈래)."""
        if self._leave_out:
            if self._retry_steps and _video.is_video_rejection(e):
                return self._retry_steps.pop(0)
            return None
        messages = self.state.messages
        new = _media.new_media(messages)
        if _images.is_undecodable_image_error(e):
            fresh = {
                r.sha256: _images.SERVER_UNDECODABLE for r in new if r.kind == "image"
            }
            steps = [(fresh, IMAGE_RETRY_STATUS)] if fresh else []
        elif _video.is_video_rejection(e):
            reason = _video.REJECTED.format(message=_video.server_message(e))
            new_v = {r.sha256 for r in new if r.kind == "video"}
            earlier = {
                r.sha256: reason
                for r in _media.unblocked_media(messages)
                if r.kind == "video" and r.sha256 not in new_v
            }
            steps = [
                (earlier, VIDEO_RETRY_EARLIER_STATUS),
                ({sha: reason for sha in new_v}, VIDEO_RETRY_NEW_STATUS),
            ]
            steps = [s for s in steps if s[0]]
        else:
            return None
        if not steps:
            return None
        self._retry_steps = steps[1:]
        return steps[0]

    def _request_head(self) -> tuple[str, dict]:
        """본 호출과 경계 요약 호출이 **같이 쓰는** 요청 머리 (v10.123.0) —
        ``system`` 과 ``CallSettings`` 의 공통 필드(tools·샘플링·무진전 노브). 두 요청이 따로 만들면 접두가 어긋나 접두(KV) 캐시가 깨진다.

        - ``tools``: native_fc 의 함수 스키마(요청 ``tools[]``) — 텍스트 방언은 None.
        - ``sampling``: 🎲 (v10.69.0) — 세션이 정한 키만; 나머지는 프로바이더가 모델
          엔트리에서(resolve_sampling).
        """
        ctx = self.ctx
        return self.prompt.system, {
            "stream_idle_timeout_s": (
                ctx.stream_idle_timeout_s if ctx else DEFAULT_STREAM_IDLE_TIMEOUT_S
            ),
            "stream_max_attempts": (
                ctx.stream_max_attempts if ctx else STREAM_MAX_ATTEMPTS
            ),
            "tools": self._function_schemas(),
            "sampling": ctx.sampling if ctx else None,
            # 밀린 매체의 설명 뒤 "다시 보려면" 안내 — 그 루프에 보는 도구가 있는 종류만 (§18)
            "media_viewers": frozenset(
                kind for kind in _media.KINDS if f"view_{kind}" in self.cfg.tools_list
            ),
        }

    def _boundary_room(self) -> int:
        """경계 요약 요청의 messages 가 쓸 수 있는 토큰 (v10.123.0) — 창에서 요청
        머리(system + 함수 스키마)와 요약 출력 상한을 뺀 것. ContextManager 가
        자기 추정(``_scaled_tokens``·``estimate_text_tokens``)으로 잰 경계 messages 가
        이걸 넘으면 경계 모양을 건너뛰고 전사 모양으로 간다."""
        caps = self.cfg.capabilities
        outside = self.prompt.system + self._function_schemas_text()
        fixed = (
            self.ctx.estimate_text_tokens(outside) if self.ctx else len(outside) // 4
        )
        return caps.context_window - fixed - summary_max_output_tokens(caps)

    def _llm_compact_summarize(
        self, messages: list[dict], *, shape: str = "transcript"
    ) -> str:
        """Compactor callback — one entry point, two request shapes; the
        caller (``ContextManager._compact``) picks the shape. Returns the
        response text; raised exceptions become ``CompactionError`` (or a
        fallback) inside ContextManager.

        ``shape="boundary"`` (v10.123.0, DESIGN §8.11): ``messages`` is the
        main call's own request cut after the last evicted message, plus the
        compaction instruction. Sent with the main call's request head
        (``_request_head``: same ``system``, same ``tools[]``, same
        capabilities / sampling) so the server's prefix cache covers it — no
        grammar.

        ``shape="transcript"``: a summarisation system prompt + one user
        message holding the natural-language transcript of the evicted
        records (``ContextManager._transcript_input``).

        Thinking is switched off explicitly (``CallSettings(thinking=False)``
        on the model's real capabilities, v10.122.3): summarisation doesn't
        benefit from a reasoning trace, and the thinking tokens would consume
        the response budget without ending up in the persisted summary. The
        output is capped at :data:`SUMMARY_MAX_OUTPUT_TOKENS`.
        """
        if shape == "boundary":
            return self._summary_text(self._boundary_summary_call(messages))
        if shape != "transcript":
            raise ValueError(f"unknown summary shape: {shape!r}")

        summarisation_prompt = (
            "You are compacting an agent's working transcript so it can "
            "continue the task with this summary in place of the raw "
            "history. Write a plain-text summary under these headings "
            "(omit a heading if it has no content):\n\n"
            + SUMMARY_HEADINGS
            # 이미지 (v10.77.0, docs/vision/DESIGN.md §12.3): 요약기는 그림을 못
            # 받는다 — 그림에서 읽은 것 중 아직 글로 남지 않은 것을 모델의 글에서
            # 끌어내게 한다. 이미지가 없는 압축의 프롬프트는 종전과 바이트 같다.
            + (SUMMARY_IMAGES_LINE if _images.mentions_image(messages) else "")
            + "\n"
            "Rules: use only information present in the transcript — do not "
            "invent or assume. Keep exact identifiers verbatim (paths, "
            "names, numbers, commands). Be concise; stay under 2000 tokens. "
            "Plain text only — no JSON, no code fences except to quote a "
            "short critical snippet."
        )
        # 사고 끔은 **명시**한다 (v10.122.3, docs/context-compaction/DESIGN.md §8.10).
        # 종전엔 ``supports_thinking=False`` 로 capabilities 를 덮어 스위치가 요청에서
        # 빠졌다 → 서버 기본값. 기본이 켬인 모델(Qwen 35B)은 요약마다 사고 ~2,300
        # 토큰을 썼고, 18회 중 3회는 max_tokens 전부를 사고에 쓰고 본문 없이 끝났다.
        # 실제 capabilities + ``thinking=False`` 면 공급자가 지원 모델에 끔을 싣고
        # (OpenAI ``enable_thinking: false``, Anthropic 은 ``thinking`` 블록 없음),
        # 미지원 모델엔 종전대로 아무것도 안 싣는다(``thinking_switch``).
        caps = self.cfg.capabilities
        # 요약기도 그림을 본다 (v10.77.0) — 압축이 내보내는 구간의 그림을
        # ContextManager 가 요약 입력에 붙인다(못 본다고 알려진 모델은 안 붙임).
        # 공급자 경계 ``media.expand`` 가 다른 요청처럼 조각으로 펼친다.
        # 🎲 세션 샘플링은 요약 호출에도 같이 간다 (v10.69.0) — "다음 LLM 요청부터"
        # 라는 칩의 약속에 요약이 예외가 아니게.
        # 스트리밍으로 부른다 (v10.122.1): 공급자는 ``on_chunk`` 가 있을 때만
        # ``stream: true`` 로 보낸다. 종전엔 콜백 없이 불러 비스트리밍 요청이
        # 나갔고, 캐시 0% 인 수만 토큰 prefill + 요약 생성이 끝날 때까지 바이트가
        # 하나도 안 흘러 게이트웨이(LiteLLM)가 504 로 끊었다(5xx 재시도도 같은
        # 결과). 본 호출과 같은 ``stream_with_reconnect`` 경로·같은 무진전 노브를
        # 탄다. 요약 글은 화면에 그리지 않는다 — 콜백은 no-op, 결과는 응답에서.
        response = self._side_call(
            summarisation_prompt, messages, summary_max_output_tokens(caps)
        )
        return self._summary_text(response)

    def _describe_pushed_out(self) -> bool:
        """한 호출에 한 종류만 싣는 모델(``separate_media``)에서 이번 본 호출에 처음 밀려 줄이 될 매체에 설명을
        만든다 (영상 입력 4단계 (a), §18) — 본 호출 **직전**. 밀릴지는 `media.expand` 와 같은 판정
        (`media.pushed_out` — 볼 수 있는 종류는 `binding_sees_kind`). 설명이 있는 것·이 루프에서 실패한 것은
        건너뛴다. 하나라도 적었으면 참(요청을 다시 그린다)."""
        caps = self.cfg.capabilities
        binding = self.cfg.kind.binding
        if not (self.ctx and caps is not None and caps.separate_media and binding):
            return False
        messages = _media.with_marks(self.state.messages, "blocked", self._leave_out)
        refs = _media.pushed_out(messages, lambda k: binding_sees_kind(binding, k))
        return bool(self.describe_media(refs))

    def _show_left_out(self, messages: list[dict]) -> None:
        """한 호출에 한 종류만 싣는 모델(``separate_media``)에서 이번 호출에 빠지는 매체를 화면에 알린다(영상 입력
        5단계) — `media.expand` 와 같은 판정(`media.left_out`). 다른 모델은 아무것도 보내지 않는다."""
        caps = self.cfg.capabilities
        binding = self.cfg.kind.binding
        if caps is None or not caps.separate_media or binding is None:
            return
        render_media_view(
            _media.left_out(messages, lambda k: binding_sees_kind(binding, k))
        )

    def describe_media(self, refs: list) -> dict[str, str]:
        """매체마다 설명 호출 하나 — 그 매체 하나와 종류의 지침만(결정 16, `media.describe_request`), 시스템
        프롬프트 없이, 사고 끔, 출력 :data:`DESCRIBE_MAX_OUTPUT_TOKENS`, 정지를 본다. 성공한 것은 기록에
        적는다(`ctx.record_on_media("description", …)` — 같은 sha256 의 참조 모두). 돌려주는 것은 적은 sha256 → 설명.

        건너뛰는 것: 설명이 있는 것, 이 루프에서 이미 실패한 것, 같은 sha256 의 두 번째. 실패·빈 글·비정상 종료(설명
        호출이 영상 400 을 받은 것도)는 아무것도 적지 않고 그 sha256 을 실패로 기억한다 — 막음은 본 호출의 일이다.
        정지가 서면 남은 것을 하지 않는다."""
        written: dict[str, str] = {}
        binding = self.cfg.kind.binding
        for ref in refs:
            if ref.description or ref.sha256 in self._describe_failed:
                continue
            if binding is None or not binding_sees_kind(binding, ref.kind):
                continue  # 못 보는 종류는 설명하지 않는다 (결정 17)
            if ref.sha256 in written:
                continue
            if self._interrupt_check():
                break
            render_status("running", f"Describing {ref.path} for later turns...")
            started = time.monotonic()
            result, text, usage = "failed", "", None
            try:
                response = self._side_call(
                    "",
                    _media.describe_request(ref),
                    DESCRIBE_MAX_OUTPUT_TOKENS,
                    interrupt_check=self._interrupt_check,
                )
                usage = response.usage
                if getattr(response, "stop_reason", None) == "interrupted":
                    result = "stopped"
                else:
                    text = " ".join(self._summary_text(response).split())
                    result = "ok" if text else "failed"
            except Exception as e:  # 설명은 덤이다 — 실패해도 본 호출은 간다
                _debug_log(f"describe failed: {ref.path}: {e}")
            self._describes.append(
                (
                    ref.kind,
                    ref.sha256[:16],
                    result,
                    round((time.monotonic() - started) * 1000),
                    usage.total_input_tokens if usage else 0,
                    usage.output_tokens if usage else 0,
                )
            )
            if result == "stopped":
                break
            if result == "ok":
                written[ref.sha256] = text
            else:
                self._describe_failed.add(ref.sha256)
        if written and self.ctx:
            self.ctx.record_on_media("description", written)
        return written

    def _side_call(
        self,
        system: str,
        messages: list[dict],
        max_tokens: int,
        *,
        interrupt_check=None,
    ):
        """옆 호출 하나 — 본 호출이 아닌 짧은 요청(전사 모양 요약, 매체 설명). 사고는 끄고(명시), 출력은
        ``max_tokens`` 까지, 도구·문법 없음, 스트리밍(콜백은 버린다 — 글은 응답에서). 세션의 샘플링·무진전
        노브는 본 호출과 같다. 재시도 대기 중인 뺌(`_leave_out`)도 같이 얹는다.

        ``interrupt_check``: 사람의 정지를 볼지 — 요약은 보지 않고(종전 그대로), 설명은 본다."""
        caps = self.cfg.capabilities
        return self.provider.call(
            messages=_media.with_marks(messages, "blocked", self._leave_out),
            system=system,
            model=self.cfg.model,
            capabilities=caps,
            on_chunk=_discard_chunk,
            interrupt_check=interrupt_check,
            settings=CallSettings(
                thinking=False,
                max_output_tokens=max_tokens,
                sampling=self.ctx.sampling if self.ctx else None,
                stream_idle_timeout_s=(
                    self.ctx.stream_idle_timeout_s
                    if self.ctx
                    else DEFAULT_STREAM_IDLE_TIMEOUT_S
                ),
                stream_max_attempts=(
                    self.ctx.stream_max_attempts if self.ctx else STREAM_MAX_ATTEMPTS
                ),
            ),
        )

    def _boundary_summary_call(self, messages: list[dict]):
        """경계 모양 요청 (v10.123.0) — 본 호출과 같은 머리, 사고 끔, 출력 상한.

        본 호출과 다른 것: ``thinking=False``(세션 🧠 이 켜져 있으면 스위치 값이 다르다 —
        템플릿이 그 값을 접두에 그리는지는 실측 대상, DESIGN §8.11), ``max_tokens``,
        문법 없음, 화면 콜백 없음.
        """
        caps = self.cfg.capabilities
        system, shared = self._request_head()
        return self.provider.call(
            messages=_media.with_marks(messages, "blocked", self._leave_out),
            system=system,
            model=self.cfg.model,
            capabilities=caps,
            on_chunk=_discard_chunk,
            settings=CallSettings(
                thinking=False,
                max_output_tokens=summary_max_output_tokens(caps),
                **shared,
            ),
        )

    @staticmethod
    def _summary_text(response) -> str:
        """두 모양이 공유하는 응답 처리 — 비정상 종료는 예외, 아니면 본문.

        native_fc 응답의 ``tool_calls`` 는 버린다 — 본문만 요약이다(본문이 비면
        ContextManager 가 빈 요약으로 판정한다)."""
        # 스트림은 오류를 예외가 아니라 응답 필드로 돌려준다 — 스트림 안 오류
        # 이벤트(LiteLLM 의 mid-stream timeout)·폭주 감지·도구 호출 도중 끊김은
        # 부분 글만 남긴다. 그 글을 요약으로 저장하면 내보낸 구간이 조용히
        # 사라지므로 실패로 올린다(``_summarize_messages`` 가 CompactionError 로).
        # 알려진 비정상 모양만 막는다: finish_reason 을 안 보내는 서버도 있어
        # stop_reason 없음(None)·"length" 는 종전대로 통과.
        stop = getattr(response, "stop_reason", None)
        if stop in _SUMMARY_ABNORMAL_STOPS:
            detail = getattr(response, "stop_detail", "") or ""
            raise RuntimeError(
                "summary stream ended abnormally ("
                + (f"{stop}: {detail}" if detail else stop)
                + ")"
            )
        return response.content if hasattr(response, "content") else str(response)


#: 요약 호출의 출력 상한 (v10.122.3) — ``min(모델 등록값, 이 값)``. 요약 지시는
#: 2000 토큰 이하라 본문은 여기 한참 못 미친다. 사고를 못 끄는 서버(스위치를 모르는
#: 템플릿)에서도 사고 2~3K + 요약이 넉넉히 들어가고, 폭주해도 등록값(예: 65,536)이
#: 아니라 16K 에서 멈춘다 — 실측에서 사고가 상한 전부를 쓰고 본문 없이 끝났다.
SUMMARY_MAX_OUTPUT_TOKENS = 16_384


def summary_max_output_tokens(capabilities) -> int:
    """요약 호출의 ``max_tokens`` — 모델 등록값과 :data:`SUMMARY_MAX_OUTPUT_TOKENS` 중 작은 것."""
    return min(capabilities.max_output_tokens, SUMMARY_MAX_OUTPUT_TOKENS)


#: 요약 호출을 실패로 보는 stop_reason — 부분 글만 남는 스트림 종료들.
_SUMMARY_ABNORMAL_STOPS = frozenset(
    {STOP_SERVER_ERROR, STOP_INCOMPLETE_TOOL_CALL, "runaway"}
)


#: 설명 호출의 출력 상한 (영상 입력 4단계) — 지침이 200 단어 이하라 그 두 배 남짓.
DESCRIBE_MAX_OUTPUT_TOKENS = 1_024


def _discard_chunk(_text: str) -> None:
    """요약 호출의 스트림 콜백 — 요청을 스트리밍으로 만들 뿐 그리지 않는다."""


@dataclass
class UsageTotals:
    """루프(런) 하나의 호출 합 — 화면의 누적 표시(Σin·Σout·런 끝 합계)가 읽는다.

    범위는 ``AgentLoop`` 인스턴스 하나다: main 은 런마다 새 루프라 런 단위, 서브에이전트·
    스킬은 자기 루프의 것. 본 호출(``_execute_turn`` 이 ``usage`` 를 받은 것)만 센다 —
    압축 요약 호출은 들지 않는다. ``input`` 은 ``total_input_tokens``(ctx 분자와 같은
    정의), ``cached`` 는 그중 캐시 적중, ``llm_ns`` 는 ttft+디코드 시간의 합.
    """

    input: int = 0
    cached: int = 0
    output: int = 0
    calls: int = 0
    llm_ns: int = 0

    def add(self, usage) -> None:
        self.input += usage.total_input_tokens
        self.cached += usage.cache_read_input_tokens
        self.output += usage.output_tokens or 0
        self.calls += 1
        self.llm_ns += usage.prompt_eval_ns + usage.eval_ns


def _build_token_stats(usage, context_window: int, totals: UsageTotals) -> dict:
    """Build the render-agnostic token-usage payload for one turn.

    Pure data — the renderer (CLI line / web top-bar) decides how to
    show it. ``"in"`` is ``usage.total_input_tokens`` (non-cached input +
    cache writes + reads) = the whole prompt's context occupancy, so the
    ctx% readout is correct even on an Anthropic prompt-cache hit (where
    bare ``input_tokens`` would exclude the cached portion and under-report).
    ``"in_speed"`` deliberately uses bare ``input_tokens`` — prefill only
    processes the non-cached tokens, so that's the true prefill tok/s (on the
    OpenAI path too since v10.128.0, which reads the server's
    ``cached_tokens``). ``cache_read``/``cache_write`` are surfaced separately
    as a breakdown; ``reasoning`` is the share of ``out`` spent thinking.
    Speeds/ttft are included when the provider reported durations (omlx and
    other OpenAI-compatible servers do; the Anthropic streaming path leaves
    them 0 → omitted by the renderer). ``total_*``/``calls`` are the loop's
    running sums (:class:`UsageTotals`, this call included).
    """
    return {
        "in": usage.total_input_tokens,
        "out": usage.output_tokens,
        "in_speed": (
            usage.input_tokens / (usage.prompt_eval_ns / 1e9)
            if usage.prompt_eval_ns > 0
            else 0
        ),
        "out_speed": (
            usage.output_tokens / (usage.eval_ns / 1e9) if usage.eval_ns > 0 else 0
        ),
        "ttft_ms": usage.ttft_ns / 1e6 if usage.ttft_ns > 0 else 0,
        "cache_read": usage.cache_read_input_tokens,
        "cache_write": usage.cache_creation_input_tokens,
        "reasoning": usage.reasoning_tokens,
        "context_window": context_window,
        "total_out": totals.output,
        "total_in": totals.input,
        "total_cached": totals.cached,
        "calls": totals.calls,
    }
