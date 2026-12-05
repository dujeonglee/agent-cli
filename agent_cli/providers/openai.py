"""OpenAI-compatible API provider adapter with streaming support.

Covers: OpenAI, vLLM, LM Studio, mlx-lm, and any /v1/chat/completions endpoint.
"""

from __future__ import annotations

import functools
import json

import requests

from agent_cli import images as _images
from agent_cli import media as _media
from agent_cli import video as _video
from agent_cli.constants import (
    LLM_API_TIMEOUT,
    STOP_INCOMPLETE_TOOL_CALL,
    STOP_SERVER_ERROR,
)
from agent_cli.providers.base import (
    CallSettings,
    LLMResponse,
    TokenUsage,
    resolve_sampling,
    strip_think_blocks,
    thinking_switch,
)
from agent_cli.providers.capabilities import ModelCapabilities, kind_seen
from agent_cli.providers.credentials import Credentials
from agent_cli.providers.http import (
    StreamEvent,
    post_with_retry,
    raise_for_status_with_body,
    run_sse_stream,
    stream_with_reconnect,
)


class OpenAIProvider:
    """Adapter for OpenAI-compatible /v1/chat/completions API."""

    @staticmethod
    def capability_transport(base_url: str, model: str, credentials: Credentials):
        """capability 프로브 transport — 프로바이더 클래스 소유 (v8.41.0
        self-register: 종전 capabilities 쪽 provider-이름 분기 흡수)."""
        from agent_cli.providers.capabilities import _OpenAITransport

        return _OpenAITransport(base_url, model, credentials)

    def __init__(self, base_url: str, credentials: Credentials):
        self.base_url = base_url.rstrip("/")
        self.credentials = credentials

    def call(
        self,
        messages: list[dict],
        system: str,
        model: str,
        capabilities: ModelCapabilities,
        **kwargs,
    ) -> LLMResponse:
        on_chunk = kwargs.get("on_chunk")
        # v10.1.4: 방언의 첫 구조 토큰 — 미닫힘 <think> 격리가 여기서 멈춘다
        thinking_stop = kwargs.get("thinking_stop")
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            **self.credentials.headers("openai"),
        }

        # 매체 (v10.59.0 그림): 레코드의 참조를 여기서만 공급자 조각으로 펼친다 —
        # 방언·컨텍스트는 공급자 모양을 모른다. 모델이 그 종류를 못 보면(등록값·
        # 프로브) 조각 없이 그 사실을 글로 남긴다. 판정은 그 종류가 실렸을 때만.
        messages = _media.expand(
            messages,
            seen=functools.cache(
                lambda kind: kind_seen(
                    kind,
                    capabilities,
                    self.capability_transport,
                    self.base_url,
                    model,
                    self.credentials,
                )
            ),
            parts={
                "image": _images.openai_part,
                **(
                    {"video": _video.VIDEO_PARTS[capabilities.video_input]}
                    if capabilities.video_input
                    else {}
                ),
            },
            one_kind=capabilities.separate_media,
            viewers=(kwargs.get("settings") or CallSettings()).media_viewers,
        )
        # 빈 시스템은 보내지 않는다 — 설명 호출(영상 입력 4단계)은 시스템 프롬프트 없이 그 매체와 지침만(측정과 같다)
        msgs = ([{"role": "system", "content": system}] if system else []) + messages

        body: dict = {
            "model": model,
            "max_tokens": capabilities.max_output_tokens,
            "messages": msgs,
        }

        # 사고 스위치 (v10.72.0): 지원 모델이면 세션 값(on/off)을 OpenAI-호환 서버의
        # 스위치 ``chat_template_kwargs.enable_thinking`` 으로 **항상 명시**한다 —
        # Qwen 계열 템플릿은 스위치가 없으면 사고를 켜고(v9.24.8), 문법 제약(v9.24.0)은
        # `<think>` 가 열려 있는지를 가정하므로 서버 기본값에 맡기면 출력이 사고
        # 채널에 갇힌다(실측). ``reasoning_effort`` 는 보내지 않는다 — 모델마다
        # 어휘가 달라 하니스의 기본값이 조용히 다른 뜻으로 읽혔다(GLM: medium→Max).
        # 세션-런타임 노브 (v8.55.0, base.CallSettings): 사고 스위치·스트림 무진전
        # 한도·요청-시 클램프 max_tokens 가 한 컨테이너로 온다.
        settings = kwargs.get("settings") or CallSettings()
        if settings.max_output_tokens is not None:
            body["max_tokens"] = settings.max_output_tokens
        switch = thinking_switch(capabilities, settings.thinking)
        if switch is not None:
            body["chat_template_kwargs"] = {"enable_thinking": switch}
        if settings.grammar:
            body["guided_grammar"] = settings.grammar
        if settings.tools:
            body["tools"] = settings.tools
            body["tool_choice"] = "auto"
        # 🎲 샘플링 (v10.69.0): 세션 노브 > models.json 엔트리 > 미주입(서버 기본).
        # 정해진 키만 싣는다 — 같은 이름이라 번역이 없다.
        body.update(resolve_sampling(capabilities, settings.sampling))

        if on_chunk:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
            # 스트리밍 POST + idle 재연결 — 골격은 http.stream_with_reconnect
            # 공용 (v8.41.0; timeout/patient-socket/재전송 의미는 그 docstring).
            return stream_with_reconnect(
                url,
                headers=headers,
                body=body,
                handle_stream=lambda r, attempt, attempts: self._handle_stream(
                    r,
                    on_chunk,
                    kwargs.get("degeneration_check"),
                    kwargs.get("interrupt_check"),
                    thinking_stop=thinking_stop,
                    degeneration_trigger=kwargs.get("degeneration_trigger", "#"),
                    idle_timeout_s=settings.stream_idle_timeout_s,
                    on_thinking=kwargs.get("on_thinking"),
                    on_tool_call=kwargs.get("on_tool_call"),
                    attempt=attempt,
                    attempts=attempts,
                ),
                max_attempts=settings.stream_max_attempts,
                interrupt_check=kwargs.get("interrupt_check"),
            )

        r = post_with_retry(
            requests.post, url, headers=headers, json=body, timeout=LLM_API_TIMEOUT
        )
        raise_for_status_with_body(r)
        return self._parse_response(r.json(), thinking_stop=thinking_stop)

    def _handle_stream(
        self,
        r,
        on_chunk,
        degeneration_check=None,
        interrupt_check=None,
        degeneration_trigger="#",
        idle_timeout_s=None,
        on_thinking=None,
        on_tool_call=None,
        attempt: int = 1,
        attempts: int = 1,
        thinking_stop=None,
    ) -> LLMResponse:
        """OpenAI-호환 SSE 스트림 — 골격(idle/파싱/누산/조기종료/interrupt)은
        ``http.run_sse_stream`` 공용, 여기는 이벤트 shape 해석과 usage 조립만
        (C6, v4.48.0). ``degeneration_check``/``interrupt_check`` 의미는 골격
        docstring 참조."""
        acc = run_sse_stream(
            r,
            on_chunk,
            map_payload=_map_openai_payload,
            degeneration_check=degeneration_check,
            degeneration_trigger=degeneration_trigger,
            interrupt_check=interrupt_check,
            idle_timeout_s=idle_timeout_s,
            attempt=attempt,
            attempts=attempts,
            on_thinking=on_thinking,
            on_tool_call=on_tool_call,
        )
        usage = None
        if acc.usage_fields:
            usage = TokenUsage(
                **acc.usage_fields,
                prompt_eval_ns=acc.ttft_ns,
                eval_ns=acc.decode_ns,
                ttft_ns=acc.ttft_ns,
            )
        content, inline_think = strip_think_blocks(acc.content, stop=thinking_stop)
        thinking = "\n\n".join(x for x in (acc.thinking, inline_think) if x)
        tool_calls = None
        if acc.tool_calls:
            tool_calls = []
            for _idx, slot in sorted(acc.tool_calls.items()):
                tool_calls.append(
                    {
                        "id": slot["id"],
                        "name": slot["name"],
                        **_tool_call_input(slot["arguments"]),
                    }
                )
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            stop_reason=acc.stop_reason,
            stop_detail=acc.stop_detail,
            thinking=thinking,
        )

    def _parse_response(self, data: dict, *, thinking_stop=None) -> LLMResponse:
        """Parse non-streaming response. ``thinking_stop`` (v10.1.4): 미닫힘
        <think> 격리의 정지점(방언의 첫 구조 토큰) — 없으면 EOF 까지."""
        choice = data["choices"][0]
        message = choice["message"]
        # 인라인 <think> 류 태그 격리 (MiMo 등 — 5.10.0) + vLLM 관례
        # reasoning_content 필드. 둘 다 thinking 으로 합류.
        content, inline_think = strip_think_blocks(
            message.get("content") or "", stop=thinking_stop
        )
        thinking = "\n\n".join(
            x for x in (message.get("reasoning_content") or "", inline_think) if x
        )

        # Parse tool calls if present
        tool_calls = None
        raw_tool_calls = message.get("tool_calls")
        if raw_tool_calls:
            tool_calls = []
            for tc in raw_tool_calls:
                fn = tc.get("function") or {}
                tool_calls.append(
                    {
                        "id": tc.get("id", ""),
                        "name": fn.get("name") or "",
                        **_tool_call_input(fn.get("arguments") or ""),
                    }
                )

        usage = None
        usage_data = data.get("usage")
        if usage_data:
            usage = TokenUsage(**_usage_counts(usage_data))

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            stop_reason=choice.get("finish_reason"),
            thinking=thinking,
        )


def _tool_call_input(arguments: str) -> dict:
    """서버가 준 호출 인자 문자열 → ``{"input": dict}`` 또는, JSON 이 아니면
    ``{"input": None, "arguments": <원문>}`` (v10.20.0). 종전엔 깨진 인자를
    빈 dict 로 바꿔 그대로 호출했다 — 모델은 "필수 인자 없음" 이라는 엉뚱한
    안내를 받고, `complete` 면 런이 답 없이 끝났다(실측 재현). 원문을 살려
    루프가 어디서 깨졌는지 말해 주게 한다. 빈 문자열은 인자 없는 호출."""
    if not arguments:
        return {"input": {}}
    try:
        parsed = json.loads(arguments)
    except (json.JSONDecodeError, ValueError):
        return {"input": None, "arguments": arguments}
    if not isinstance(parsed, dict):
        return {"input": None, "arguments": arguments}
    return {"input": parsed}


def _count(value) -> int:
    """usage 의 토큰 수 하나 — 음 아닌 정수만 믿고, 없음·``null``·엉뚱한 타입·음수는 0."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _usage_counts(usage_data: dict) -> dict:
    """OpenAI 모양 ``usage`` 블록 → :class:`TokenUsage` 의 토큰 필드 (v10.128.0).

    스트리밍·비스트리밍 두 경로가 이 한 함수로 읽는다. ``prompt_tokens`` 는 캐시
    적중분을 **포함**하고(``prompt_tokens_details.cached_tokens``),
    ``completion_tokens`` 는 추론분을 **포함**한다
    (``completion_tokens_details.reasoning_tokens``) — omlx·vLLM·LiteLLM 이 같은
    모양이고, 둘 다 없거나 ``null`` 일 수 있다. ``TokenUsage`` 의 뜻에 맞춰 캐시분을
    ``input_tokens`` 에서 빼 ``cache_read_input_tokens`` 로 옮긴다 — 그래서
    ``total_input_tokens`` 는 이전과 같은 ``prompt_tokens`` 이고(예산 재조정·ctx%·
    압축 트리거 불변), ``in_speed`` 는 캐시 아닌 토큰 기준의 참값이 된다. 추론분은
    ``output_tokens`` 안에 그대로 두고 따로 센다. 상세 값은 각자의 합계로 자른다.
    """
    prompt = _count(usage_data.get("prompt_tokens"))
    completion = _count(usage_data.get("completion_tokens"))
    prompt_details = usage_data.get("prompt_tokens_details")
    completion_details = usage_data.get("completion_tokens_details")
    cached = (
        _count(prompt_details.get("cached_tokens"))
        if isinstance(prompt_details, dict)
        else 0
    )
    reasoning = (
        _count(completion_details.get("reasoning_tokens"))
        if isinstance(completion_details, dict)
        else 0
    )
    cached = min(cached, prompt)
    return {
        "input_tokens": prompt - cached,
        "output_tokens": completion,
        "cache_read_input_tokens": cached,
        "reasoning_tokens": min(reasoning, completion),
    }


def _map_openai_payload(data: dict) -> StreamEvent | None:
    """OpenAI-호환 chunk 하나 → 정규화 StreamEvent (provider 고유 부분 전부).

    - 최종 chunk 의 ``usage``(stream_options.include_usage) → usage_fields
      (:func:`_usage_counts` — 캐시·추론 상세 포함)
    - ``choices[0].delta.content`` → text
    - ``delta.reasoning_content`` → thinking (vLLM 관례 — qwen3/R1 계열;
      OpenAI 호스티드는 미노출이라 자연 무시)
    - ``finish_reason`` → stop_reason
    - 스트림 안의 ``error`` → stop_reason (v10.19.1 / v10.20.0). omlx 는 출력이
      도구 호출 **도중에** 끝나면 finish_reason·usage 없이 오류
      ``incomplete_tool_call`` 하나만 보낸다; 다른 오류도 같은 모양으로 온다.
      종전엔 choices 가 없어 버려졌고, 루프에는 빈 응답(NO_OUTPUT)으로 보여
      모델이 "아무것도 안 냈다" 는 안내만 받고 같은 호출을 되풀이했다(실측:
      10런에서 124번). 도구 호출 중 끊김은 자기 코드를, 그 밖의 오류는
      ``server_error`` 를 stop_reason 으로, 서버의 문구를 stop_detail 로 올린다.
    """
    ev = StreamEvent()
    err = data.get("error")
    if isinstance(err, dict):
        code = str(err.get("code") or err.get("type") or "")
        if code == STOP_INCOMPLETE_TOOL_CALL:
            ev.stop_reason = STOP_INCOMPLETE_TOOL_CALL
        else:
            ev.stop_reason = STOP_SERVER_ERROR
            ev.stop_detail = ": ".join(
                x for x in (code, str(err.get("message") or "")) if x
            )
        return ev
    usage_data = data.get("usage")
    if usage_data:
        ev.usage_fields = _usage_counts(usage_data)
    choices = data.get("choices", [])
    if choices:
        delta = choices[0].get("delta", {})
        ev.thinking = delta.get("reasoning_content", "") or ""
        ev.text = delta.get("content", "") or ""
        raw_tcs = delta.get("tool_calls")
        if isinstance(raw_tcs, list) and raw_tcs:
            ev.tool_call_deltas = [
                {
                    "index": tc.get("index", i),
                    "id": tc.get("id") or "",
                    "name": (tc.get("function") or {}).get("name") or "",
                    "arguments": (tc.get("function") or {}).get("arguments") or "",
                }
                for i, tc in enumerate(raw_tcs)
                if isinstance(tc, dict)
            ]
        finish = choices[0].get("finish_reason")
        if finish:
            ev.stop_reason = finish
    if not (
        ev.text
        or ev.thinking
        or ev.stop_reason
        or ev.usage_fields
        or ev.tool_call_deltas
    ):
        return None
    return ev


# self-register (v8.41.0) — 프로바이더 추가 = 모듈 1개 + 내장 목록 1줄.
from agent_cli.providers import register_provider as _register_provider

_register_provider("openai", OpenAIProvider)
