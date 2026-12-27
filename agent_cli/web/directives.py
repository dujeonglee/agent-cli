"""Directive 스코프 에디터 도메인 로직 — ✨ 생성.

구 3축(성격/업무/지침) zone 외과수술·프리셋 라이브러리는 폐지됐다 —
에디터의 구조 = 파일의 구조(U-C 청중 스코프: 공통/``## @main``/``## @agents``)
하나뿐이고, 분해/조립은 :mod:`agent_cli.prompts.system_prompt` 의
``split_directive_scopes``/``join_directive_scopes`` 가 단일 출처다.

✨ 생성은 옆 호출 하나다(`providers/side_call`) — 세션의 바인딩과 노브(🎲·⏳)로 부르고, 대화·워커와
무접촉이다. POST 마다 독립 호출이라(전송 계층의 executor 오프로드) 탭별 동시 생성이 된다.
FastAPI import 0 (전송은 server.py) — 테스트 가드 유지.
"""

from __future__ import annotations

from agent_cli.providers.base import session_settings
from agent_cli.providers.side_call import side_call, side_text

VALID_AUDIENCES = ("common", "main", "agents")

# 청중별 프레이밍 — 생성 태스크에 삽입되는 요약. DIRECTIVE 스코프 의미론
# (U-C, docs/agent-unification/DESIGN.md §3.7)과 일치해야 한다.
_AUDIENCE_FRAMING = {
    "common": (
        "Audience: every LLM in the session, the main conversation loop and "
        "all subagents. Write rules that hold everywhere (coding conventions, "
        "verification discipline, project constraints)."
    ),
    "main": (
        "Audience: the main conversation LLM only (subagents never see this). "
        "Good fits: user-facing reporting style/voice/language, when to ask "
        "vs. proceed, how to summarize results for the user."
    ),
    "agents": (
        "Audience: subagents only (one-shot runs and persistent agents — the "
        "main LLM never sees this). Good fits: result format returned to the "
        "caller, scope discipline, citation/verification requirements."
    ),
}

# 산문 메타-콜 시스템 프롬프트 — 실측 프로브(16/16 클린)와 동일 골격.
_WRITER_SYSTEM = (
    "You turn a rough intent into a DIRECTIVE.md section — persistent "
    "operating rules injected into an LLM system prompt.\n"
    "Answer with the directive body and nothing else: short markdown bullets (optionally "
    "under `##` subheadings). No preamble, no explanation, no code fences, "
    "no reasoning text. Do not write scope markers (`## @main`, `## @agents`). "
    "Imperative, specific, testable. Only rules that generalize beyond a "
    "single task. Prefer 3-8 bullets. Write in the language of the user's "
    "intent.\n"
    "When existing directive content is given, write the updated full "
    "body: keep rules that still apply, merge duplicates, integrate the new "
    "intent — your output replaces it."
)


def build_generation_task(audience: str, brief: str, current: str) -> str:
    """✨ 생성 메타-콜의 user 메시지."""
    parts = [
        _AUDIENCE_FRAMING[audience],
        f"The user's intent (rough — turn this into directive rules):\n{brief.strip()}",
    ]
    current = (current or "").strip()
    if current:
        parts.append(
            "Existing directive content for this audience (revise/merge — "
            f"your output replaces it):\n{current}"
        )
    return "\n\n".join(parts)


def strip_fence(text: str) -> str:
    """감싼 코드 펜스를 벗긴다 — 포장만, 내용은 거르지 않는다(문구 기반 필터는 정당한 규칙 본문을 오탐한 실측이 있다)."""
    t = text.strip()
    if t.startswith("```"):
        nl = t.find("\n")
        if nl != -1:
            t = t[nl + 1 :]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()


def generate_directive_section(
    audience: str, brief: str, current: str, *, binding, ctx
) -> str:
    """brief → directive 초안 (활성 스코프용, 미저장 반환).

    옆 호출 1회(블로킹). ``binding`` = 세션의 `ModelBinding`, ``ctx`` = 세션의 `ContextManager`(노브를 읽는다 —
    None 이면 기본값). 입력 오류는 ValueError(→400), 호출 실패·도중에 끊긴 글·빈 글은 RuntimeError(→502).
    """
    if audience not in VALID_AUDIENCES:
        raise ValueError(f"unknown audience: {audience}")
    if not brief.strip():
        raise ValueError("brief is empty")
    if binding is None or binding.provider is None:
        raise ValueError("no LLM is wired")

    task = build_generation_task(audience, brief, current)
    try:
        response = side_call(
            binding,
            [{"role": "user", "content": task}],
            system=_WRITER_SYSTEM,
            shared=session_settings(ctx),
        )
        body = strip_fence(side_text(response))
    except Exception as e:  # provider/network — 전송 계층이 502 로
        raise RuntimeError(f"generation failed: {e}") from e
    if not body:
        raise RuntimeError("generation returned nothing")
    return body
