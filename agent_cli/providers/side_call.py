"""본 대화 밖의 모델 호출 한 길 — 압축 요약·매체 설명·지시문 초안 (docs/ARCHITECTURE.md §7.1).

본 대화는 `loop/llm.py` 의 `LLMCaller._call_llm` 이 부른다. 그 밖에 모델을 한 번 부르는 곳은 전부 여기를 지난다.
"""

from __future__ import annotations

from agent_cli.constants import STOP_INCOMPLETE_TOOL_CALL, STOP_SERVER_ERROR
from agent_cli.providers.base import CallSettings, LLMResponse

#: 글이 도중에 끊긴 끝 — 부분 글만 남는다. "length" 와 None(finish_reason 을 안 보내는 서버)은 들지 않는다.
_ABNORMAL_STOPS = frozenset({STOP_SERVER_ERROR, STOP_INCOMPLETE_TOOL_CALL, "runaway"})


def side_call(
    binding,
    messages: list[dict],
    *,
    system: str = "",
    max_tokens: int | None = None,
    shared: dict | None = None,
    interrupt_check=None,
) -> LLMResponse:
    """옆 호출 하나 — 사고는 끄고(명시: 빼면 서버 기본값이 되고 Qwen 은 켠다), 문법 없음, 스트리밍.

    스트리밍인 까닭: 비스트리밍은 생성이 끝날 때까지 바이트가 안 흘러 게이트웨이가 504 로 끊는다. 공급자는
    ``on_chunk`` 가 있을 때만 스트리밍하므로 버리는 콜백을 준다 — 글은 응답에서 읽는다.

    ``max_tokens`` 가 None 이면 모델 등록값. ``shared`` 는 `CallSettings` 의 나머지 칸 — 보통
    `session_settings(ctx)`, 경계 요약은 본 호출의 요청 머리(`LLMCaller._request_head`)."""
    return binding.provider.call(
        messages=messages,
        system=system,
        model=binding.model,
        capabilities=binding.capabilities,
        on_chunk=_discard_chunk,
        interrupt_check=interrupt_check,
        settings=CallSettings(
            thinking=False, max_output_tokens=max_tokens, **(shared or {})
        ),
    )


def side_text(response: LLMResponse) -> str:
    """응답의 본문 — 도중에 끊긴 응답이면 `RuntimeError`(사유 포함). 스트림은 오류를 예외가 아니라 응답의 칸으로
    돌려주므로, 여기서 가르지 않으면 부분 글이 온전한 글처럼 쓰인다. ``tool_calls`` 는 버린다."""
    stop = response.stop_reason
    if stop in _ABNORMAL_STOPS:
        detail = f": {response.stop_detail}" if response.stop_detail else ""
        raise RuntimeError(f"stream ended abnormally ({stop}{detail})")
    return response.content


def _discard_chunk(_text: str) -> None:
    """요청을 스트리밍으로 만들 뿐 그리지 않는다."""
