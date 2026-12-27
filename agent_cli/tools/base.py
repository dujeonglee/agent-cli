"""Tool abstraction surface.

Each tool is a :class:`Tool` subclass that owns its schema, its dispatch,
and its wire-key namespace in one place:

- **schema** (``name`` / ``description`` / ``parameters``) — what used to
  live in a central schema dict,
- **dispatch** (``_run``) — what used to be a free ``tool_*`` function
  referenced from the central ``__init__.TOOLS`` dict,
- **prefix** — the wire surface namespaces ``action_input`` keys as
  ``{name}_{param}`` (e.g. ``read_file_path``). Everything prefix-related
  is derived from ``name`` on this base class: :meth:`strip_prefix`
  (wire → standard keys, applied in :meth:`run`) and :meth:`claims`
  (does this payload's key shape belong to me, for recovering a dropped
  action name). Subclasses never override them — they just set ``name``.

``Tool`` instances are the values of ``registry.TOOLS``: every
schema consumer (system prompt, input validation, MCP adapter) keeps
working unchanged.

Virtual tools (complete/ask/...) keep standard keys, so for them
:meth:`strip_prefix` is a no-op and :meth:`claims` is always False — they
fall through to the normal NO_ACTION recovery rather than being inferred.
"""

from __future__ import annotations

import hashlib
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath

from agent_cli import osdep
from agent_cli.paths import display_path
from agent_cli.tools.result import ToolResult


@dataclass(frozen=True)
class RunContext:
    """Per-invocation LOOP context threaded to a tool's two surfaces.

    The loop knows a handful of values *per tool call* — the session
    directory, the oversized-observation cap, and which tools are callable
    in the current loop. Rather than growing the keyword list on
    :meth:`Tool.run` / :meth:`Tool._run` and :meth:`Tool.render_oversized`
    every time a new such value appears, they take ONE frozen object; a new
    per-call value becomes a field here, not another parameter on 13+7
    signatures. Frozen + shared-safe (the same instance can be handed to
    concurrent parallel-delegate loops), which is why this is per-CALL data,
    never stored on the shared ``TOOLS`` singletons.

    SCOPE DISCIPLINE — keep this from becoming a god-object: only per-call
    LOOP context belongs here. Per-RESULT data (a specific result's body /
    token count) stays an explicit argument on ``render_oversized``;
    unrelated machinery (parser, provider, history) does NOT go here.

    Fields:
        session_dir: current session dir, or None in headless / no-ctx runs.
        oversized_cap: the over-cap threshold (context_window/10), 0 = off.
        tools_available: tool names callable in THIS loop (``delegate`` is
            absent inside a depth-limited subagent), so guidance never names
            a tool the model cannot invoke.
        owner: this loop's address — "main" or "agent:<key>".
    """

    session_dir: Path | None = None
    oversized_cap: int = 0
    tools_available: frozenset[str] = frozenset()
    #: 이 루프의 주소 — ``"main"`` | ``"agent:<key>"``. 모니터가 보고를
    #: **설치한 쪽으로** 보내려면 도구가 자기 주소를 알아야 한다. 루프
    #: 상수라 캐시(위 docstring 의 "per-call-VARYING" 조건)에 안 걸린다.
    owner: str = "main"
    #: 모델이 **마지막 도구 결과를 받은 시각**을 돌려주는 콜러블 (v10.34.0,
    #: None = 아직 없음). 값이 아니라 콜러블인 이유: 호출마다 변하는 값을
    #: 필드로 두면 위 캐시를 버려야 한다 — 콜러블은 루프 상수이고 읽을 때
    #: 브리지의 현재 값을 본다. `monitor` 가 "등록 때 이미 있던 파일이 모델이
    #: 못 본 내용인지" 를 이것과 mtime 으로 가른다.
    observed_at: Callable[[], float | None] | None = None
    #: 지금 턴 번호를 돌려주는 콜러블 (v10.81.0, None = 모름). 같은 이유로 콜러블.
    #: `memory` 가 항목에 `turn` 을 적어 색인 줄 "(turn 12)" 가 `history` 의
    #: `turn = 12` 로 원문에 닿는 손잡이가 되게 한다(docs/session-memory/DESIGN.md §11).
    turn_now: Callable[[], int] | None = None
    #: 도구 이름 → 이 루프의 프롬프트에 실리는 그 도구의 **전문** 블록 (v10.109.0,
    #: docs/tool-help/DESIGN.md). 루프가 자기 방언·설명/스키마 교체·인라인 안내로
    #: 묶어 둔 콜러블 — 모르는 이름이면 None. `tool_help` 와 A5 자동 전문이 같은
    #: 글을 내도록 한 출처. 루프 상수라 위 캐시 조건에 맞는다.
    tool_guide: Callable[[str], str | None] | None = None
    #: 이 루프가 광고하는 도구 이름 — 항상 있는 도구(`complete`)까지. 내장은 프롬프트
    #: 순서, 레지스트리가 모르는 이름(MCP)은 그 뒤에 이름순. `tool_help` 가 모르는
    #: 이름을 받았을 때 이 목록을 그대로 나열한다. 루프가 `tool_guide` 와 함께 묶어
    #: 준다(도구가 레지스트리를 올려다보지 않게). 루프 상수라 위 캐시 조건에 맞는다.
    tool_names: tuple[str, ...] = ()
    #: 이 런의 정지가 섰는가를 돌려주는 콜러블 (v10.146.2, None = 정지 없음). 같은 이유로 콜러블 —
    #: main 은 런마다 새 Event 라 읽을 때 본다. 전경 `shell` 이 기다리는 사이사이 보고, 서면
    #: 명령의 프로세스 그룹을 끝낸다. ``is_set()`` 만 쓴다(`agent_stop.LinkedStop` 의 부모까지 본다).
    stopped: Callable[[], bool] | None = None
    #: 지금 더 띄울 수 있는 에이전트 수를 돌려주는 콜러블 (감사 1-5, None = 모름; 콜러블이
    #: ``None`` 을 돌려주면 상한 없음). 과대 출력 넛지의 갈래 수가 이 수를 넘지 않는다 —
    #: 따를 수 없는 수를 권하지 않는다. 같은 이유로 콜러블.
    agent_slots: Callable[[], int | None] | None = None
    #: 이 런의 wiki 폴더 (`LoopConfig.wiki`), 없으면 None — `wiki_note` 가 메모를 남기는 자리.
    wiki: Path | None = None


# ── Oversized-output policy (ONE policy, every tool) ─────────────
#
# A tool observation over the cap (``context_window / 10``) is never fed to the
# model. Historically each tool answered "what now?" its own way — three nudge
# builders and six ``render_oversized`` overrides — which meant a new tool got
# the *generic* advice ("pipe through head/grep", "tee it to a file") even when
# that advice was nonsense for it (MCP), and two tools (code_index,
# history) dropped their body without saving it anywhere, so a large
# result could never be looked at again.
#
# Now there is exactly one policy, applied by :meth:`Tool.render_oversized`
# for every tool including MCP:
#
#   1. the full body ALWAYS ends up in a file — either one the tool already
#      wrote (``oversized_source_path``: read_file's own path, agent's
#      result.md) or one persisted here,
#   2. the model gets a bounded head+tail EXCERPT so the common cases (a build
#      log whose answer is the last 30 lines) need no extra round trip,
#   3. the model gets the same three recovery routes every time — regex/string
#      match, line range, or a divide-and-conquer agent fan-out,
#   4. plus one tool-specific line on how to avoid the bulk at the source.
#
# A new tool inherits all of it and only sets ``oversized_retry_hint``.

OVERSIZED_DIRNAME = "oversized"

# Excerpt shape. Tail is weighted heavier than head: when a big output has an
# answer in it (build failure, test summary, exit code, stack trace) it is far
# more often at the end than the beginning.
_EXCERPT_HEAD_LINES = 20
_EXCERPT_TAIL_LINES = 30
_EXCERPT_CAP_RATIO = 0.15  # excerpt never exceeds 15% of the cap
_EXCERPT_TAIL_SHARE = 0.6  # of that budget, 60% goes to the tail
_EXCERPT_MIN_CHARS = 400  # floor, so a tiny cap still shows something

# Fan-out sizing. Each section targets ``_FANOUT_FILL`` of the cap so a
# sub-agent reading one section is comfortably under it — the old sizing
# (clamped at 8 sections) handed every sub-agent a still-over-cap slice
# whenever the body was more than ~8 caps, so the fan-out just re-hit the
# same wall one level down.
_FANOUT_FILL = 0.6
_FANOUT_MAX_SECTIONS = 16

#: Fallback retry hint — true for any tool, including MCP servers, whose
#: schema we know nothing about. Tools override with something concrete.
GENERIC_RETRY_HINT = "re-issue the call with a narrower scope so the result is smaller."


def file_name_refusal(tool: str, path: str) -> str | None:
    """모델이 준 경로를 여는 도구(``read_file``·``write_file``·``edit_file``·``view_image``·``view_video``·``fetch`` 의
    ``download_to``·``monitor`` 의 ``file``)의 경로에 이 OS 가 파일 이름으로 쓸 수 없는 조각이 있으면 그
    거절 한 문장, 없으면 None — 업로드와 같은 규칙(``osdep.file_name_problem``)과 같은 사유 글. Windows 의 ``CON`` 을
    열면 콘솔 입력을 기다려 런이 멈추고, 쓰면 화면으로 가서 "저장됨" 이 거짓이 되었다(3-9 실측). 드라이브·뿌리와
    ``..`` 은 조각이 아니다 — ``/dev/null`` 이 바뀐 ``\\\\.\\NUL`` 은 뿌리뿐이라 통과한다. POSIX 에서는 언제나 None."""
    p = PurePath(path)
    for seg in p.parts[1:] if p.anchor else p.parts:
        why = osdep.file_name_problem(seg) if seg != ".." else None
        if why:
            return (
                f'{tool}: "{path}" cannot be used — the name "{seg}" {why} on this '
                "system."
            )
    return None


def in_use_refusal(tool: str, path: str, exc: BaseException) -> str | None:
    """파일 도구가 경로를 열다 난 ``OSError`` 가 "다른 프로그램이 그 파일을 쥐고 있다"(`osdep.in_use_by_another` —
    Windows 의 공유 위반)면 그 한 문장, 아니면 None(부르는 쪽이 지금 문구를 낸다). ``Permission denied`` 로는 무엇을
    해야 할지 알 수 없었다(3-9 실측)."""
    if not osdep.in_use_by_another(exc, path):
        return None
    return (
        f'{tool}: "{path}" is open in another program and cannot be used until that '
        "program closes it."
    )


#: 바이너리 판정에 보는 머리 바이트 수 — 이 안에 NUL 이 있으면 바이너리(git 의 판정과 같은 방식)
_BINARY_SNIFF_BYTES = 8000


def not_utf8_refusal(tool: str, path: str) -> str:
    """UTF-8 로 못 읽은 파일(``read_file``·``edit_file``)의 거절 한 문장 — 머리 ``_BINARY_SNIFF_BYTES`` 에 NUL 이 있으면
    바이너리, 없으면 UTF-8 이 아닌 글이고 처음으로 UTF-8 이 아닌 바이트가 든 줄(1부터)을 적는다. 읽기가 이미 실패한
    뒤에만 부른다 — 성공하는 읽기는 그대로다. 바이너리는 머리만 읽고 끝낸다."""
    with open(path, "rb") as f:
        head = f.read(_BINARY_SNIFF_BYTES)
        if b"\0" in head:
            return f"{tool}: {path} is a binary file."
        data = head + f.read()
    try:
        data.decode("utf-8")
        bad = len(data)
    except UnicodeDecodeError as e:
        bad = e.start
    line = data.count(b"\n", 0, bad) + 1
    return (
        f"{tool}: {path} is not UTF-8 text (first invalid byte on line {line}). "
        "Only UTF-8 files can be read or edited."
    )


def oversized_dir(session_dir: Path | None) -> Path:
    """Directory that holds persisted over-cap bodies. The session dir when
    there is one (the output belongs to that session and is browsable next to
    its history); otherwise a stable temp dir, so "the full output is always in
    a file" holds in headless runs too rather than silently degrading."""
    if session_dir:
        return Path(session_dir) / OVERSIZED_DIRNAME
    return Path(tempfile.gettempdir()) / "agent-cli-oversized"


def persist_oversized(
    tool_name: str, body: str, key: str, session_dir: Path | None
) -> str:
    """Write *body* to ``<oversized_dir>/<tool>-<digest>.txt`` and return the
    path (``""`` if even the temp-dir write failed — the nudge then degrades to
    excerpt + narrowing advice).

    The digest covers ``key`` (the call's identity — command / url / query) and
    the body, so re-running the same call overwrites the same file instead of
    littering the session dir with copies. Called LAZILY, only when a result is
    actually over cap, so ordinary calls never touch disk."""
    digest = hashlib.sha1((key + "\x00" + body).encode("utf-8", "replace")).hexdigest()[
        :8
    ]
    base = oversized_dir(session_dir)
    try:
        base.mkdir(parents=True, exist_ok=True)
        out = base / f"{tool_name}-{digest}.txt"
        out.write_text(body, encoding="utf-8", newline="\n")
    except OSError:
        return ""
    return str(out)


def _take_lines(lines: list[str], budget: int, *, from_end: bool) -> list[str]:
    """As many whole lines as fit in *budget* chars, taken from the head (or
    the tail when ``from_end``). A single line longer than the whole budget is
    hard-sliced so the excerpt is never empty."""
    seq = list(reversed(lines)) if from_end else lines
    out: list[str] = []
    spent = 0
    for line in seq:
        cost = len(line) + 1
        if spent + cost > budget:
            if not out:  # one pathological long line — slice it
                out.append(line[-budget:] if from_end else line[:budget])
            break
        out.append(line)
        spent += cost
    return list(reversed(out)) if from_end else out


def oversized_excerpt(body: str, cap: int) -> str:
    """Bounded head+tail excerpt of an over-cap body, or ``""`` when there is
    no budget for one. Sized in CHARS against a fraction of the cap so the
    excerpt itself can never be what blows the context — a 5-line body of
    enormous lines is clamped the same as a 100k-line log."""
    budget = max(_EXCERPT_MIN_CHARS, int(cap * 4 * _EXCERPT_CAP_RATIO))
    lines = body.split("\n")
    total = len(lines)
    if total <= _EXCERPT_HEAD_LINES + _EXCERPT_TAIL_LINES:
        # Too few lines to take a head and a tail without overlapping — split
        # down the middle instead so nothing is shown twice.
        mid = max(1, total // 2)
        head_src, tail_src = lines[:mid], lines[mid:]
    else:
        head_src = lines[:_EXCERPT_HEAD_LINES]
        tail_src = lines[-_EXCERPT_TAIL_LINES:]

    tail_budget = int(budget * _EXCERPT_TAIL_SHARE)
    tail = _take_lines(tail_src, tail_budget, from_end=True)
    # The tail rarely spends its whole allowance; hand the remainder to the head.
    head_budget = budget - sum(len(x) + 1 for x in tail)
    head = _take_lines(head_src, head_budget, from_end=False)
    if not head and not tail:
        return ""

    omitted = total - len(head) - len(tail)
    parts = []
    if head:
        parts.append(f"--- first {len(head)} line(s) ---\n" + "\n".join(head))
    if omitted > 0:
        parts.append(
            f"… {omitted:,} line(s) omitted — full text is in the file above …"
        )
    if tail:
        parts.append(f"--- last {len(tail)} line(s) ---\n" + "\n".join(tail))
    return "\n".join(parts)


def _fanout_route(
    path: str, nlines: int, tokens: int, cap: int, max_sections: int
) -> str:
    """The divide-and-conquer route: split the file into sections sized to fit
    a sub-agent's context and emit one ``agent(mode="run")`` op per section in
    ONE turn (agent-cli runs same-turn run ops concurrently), each returning a
    short summary. Neither the sub-agents nor the parent ever hold the bulk."""
    per_section = max(1, int(cap * _FANOUT_FILL))
    k = max(2, -(-tokens // per_section))  # ceil
    capped = k > max_sections
    k = min(k, max_sections)
    if nlines <= 1:
        return (
            f'Analyse the whole thing? Divide and conquer: split "{path}" into '
            f"~{k} contiguous line-range sections and make one `agent` call "
            'with mode "run" per section in the same turn (they run '
            "concurrently), each returning a short summary; then merge them."
        )
    step = max(1, -(-nlines // k))
    tail = (
        "\n  Each section is still large — tell each sub-agent to narrow "
        "further (`read_file` with `search`) rather than read its whole range."
        if capped
        else ""
    )
    return (
        f'Analyse the whole thing? Divide and conquer — "{path}" is '
        f"{nlines:,} lines; split it into {k} sections and emit {k} "
        "agent run ops in one turn (same-turn run ops execute concurrently):\n"
        f'    `agent` mode "run", task "read_file \'{path}\' lines 1-{min(step, nlines)} '
        'and report a 3-line summary + anything about <your question>"\n'
        f'    `agent` mode "run", task "… lines {min(step, nlines) + 1}-'
        f'{min(2 * step, nlines)} …"   … (through line {nlines:,})\n'
        f"  Merge the {k} summaries — no context ever holds the whole thing."
        f"{tail}"
    )


def oversized_nudge(
    *,
    tool_name: str,
    path: str,
    body: str,
    tokens: int,
    cap: int,
    retry_hint: str,
    tools_available: frozenset[str],
    reason: str = "",
    saved_note: str = "",
    path_is_source: bool = False,
    agent_slots: int | None = None,
) -> str:
    """The single over-cap observation, identical in shape for every tool.

    ``path`` is where the full body lives (``""`` only if persisting failed).
    ``reason`` overrides the "too large for one context" opening — the turn
    budget guard passes its own so the model is told the truth about WHY its
    output was replaced (the turn's accumulated total, not this one result).
    ``saved_note`` — one sentence on what the saved file IS, after the "saved
    to" line (:attr:`Tool.oversized_saved_note`). ``agent_slots`` — how many more
    agents can be alive now (``None`` = no limit known): the fan-out route never
    asks for more sections than that, and is left out at 0."""
    nlines = body.count("\n") + 1
    why = reason or (
        f"output is ~{tokens:,} tokens — too large for one context (cap {cap:,})"
    )
    head = [f"[{tool_name}: {why}. Not added to context; the call itself succeeded."]
    if path and path_is_source:
        # 도구가 읽은 원본 파일 그 자체(read_file) — 따로 저장한 것이 아니다.
        head.append(f'The file is "{path}" ({nlines:,} lines) — read it in parts.')
    elif path:
        head.append(
            f'Full output saved to "{path}" ({nlines:,} lines, {len(body):,} chars).'
        )
        if saved_note:
            head.append(saved_note)
    else:
        head.append(
            "The full output could not be saved to a file — it is gone; "
            "re-run with a narrower scope to get it back."
        )

    excerpt = oversized_excerpt(body, cap)
    if excerpt:
        head.append("")
        head.append(excerpt)

    routes: list[str] = []
    # read_file 이 없는 루프엔 없는 도구를 가리키지 않는다 (v10.77.0). 빈 집합은
    # "모름"(headless·루프 밖 호출) — 그때는 종전대로 싣는다.
    can_read = not tools_available or "read_file" in tools_available
    if path and can_read:
        routes.append(
            "Match by string/regex (cheapest — start here):\n"
            f'    `read_file` on "{path}" with `search` set to a regex '
            "(5 lines of context by default)"
        )
        routes.append(
            "Know roughly where it is? Read that range:\n"
            f'    `read_file` on "{path}" with `line_start` and `line_end`'
        )
    if path and "agent" in tools_available and agent_slots != 0:
        max_sections = (
            _FANOUT_MAX_SECTIONS
            if agent_slots is None
            else min(_FANOUT_MAX_SECTIONS, agent_slots)
        )
        routes.append(_fanout_route(path, nlines, tokens, cap, max_sections))
    routes.append(f"Next time — {retry_hint or GENERIC_RETRY_HINT}")

    body_lines = ["", "Get what you need from it:"] if path else ["", "What to do:"]
    for i, route in enumerate(routes, 1):
        body_lines.append(f"{i}. {route}")
    return "\n".join(head + body_lines) + "]"


class Tool(ABC):
    """Base class for every dispatchable tool.

    Subclasses set ``name`` / ``description`` / ``parameters`` as class
    attributes and implement :meth:`_run`. ``parameters`` is a JSON Schema
    object identical in shape to what the old ``ToolSchema.parameters``
    held.
    """

    name: str
    description: str
    parameters: dict

    #: Whether the oversized-observation cap applies to THIS tool's
    #: observation. Default True → the cap (context_window/10) is enforced
    #: consistently for every tool: an observation over the cap is replaced
    #: with a narrow-it nudge instead of crowding out the context. A tool
    #: whose large output is genuinely essential can opt out by setting
    #: this False. The loop reads it at the result→observation seam.
    apply_oversized_cap: bool = True

    # ── 루프 정책 선언 (T3 선언화 — 리뷰 §4.1) ──────────────────────
    # 종전엔 아래 정책들이 루프 코드의 도구명 문자열 목록(core.py 의
    # tools_list 구성, dispatch.py 의 턴-종결 분기)에 산재했다 — 새 도구가
    # 루프 여러 파일을 동기 수정해야 했고, 누락은 조용한 오동작. 이제 도구
    # 클래스가 자기 정책을 선언하고 루프는 속성만 읽는다 (단일 소스).
    # 엔진 바인딩(edit_file 같은-path 배치)은 정책이 아니라 루프 쪽 엔진 코드와
    # 함께 산다 — 속성만 세우고 배선이 없으면 v8.37.0 이전 parallel_safe 크래시
    # 트랩의 재판이 되기 때문에 여기 두지 않는다.

    #: 이 도구의 op 은 턴을 종결한다 (complete/run_skill) — 멀티-op 턴에서
    #: 누적 결과를 먼저 flush 한 뒤 이 op 을 디스패치하고 턴을 끝낸다.
    terminal: bool = False

    #: 결합 호출 깊이 상한(depth >= max_depth)에서 tools_list 에서 제거
    #: (run_skill/agent) — LLM 이 거부될 도구를 광고받지 않게. 디스패치-시점
    #: 깊이 가드는 belt-and-suspenders 로 남는다.
    depth_gated: bool = False

    #: 이 루프 자원이 없으면 tools_list 에서 제거. "ctx"(ask — 비대화형
    #: 루프는 질문 불가) / "message_handler"(message — 상주 서브에이전트
    #: 전용). None = 무조건 사용 가능.
    requires_handler: str | None = None

    #: requires_handler 자원이 **있으면** 프로파일 allowed-tools 와 무관하게
    #: 커널이 강제 탑재 (message — 상주 루프의 기본 능력, v5.11 의미).
    #: requires_handler 와 함께일 때만 의미가 있다.
    force_mount: bool = False

    #: 사람이 세션에서 끌 수 있는가 (노브 `tools_off`, docs/knobs/DESIGN.md §9). 끄면 런이 끝나지 못하거나 회신이 닿지 않는
    #: 도구만 거짓이다.
    can_switch_off: bool = True
    #: 꺼진 이 도구 대신 무엇을 할지 — 시스템 프롬프트의 절과 거절이 이 문장을 그대로 싣는다.
    when_off: str = "Go on without it and say in your result what you could not do."
    #: 화면에서 함께 보일 묶음의 제목 — 표시일 뿐이다(값은 도구 이름의 목록).
    group: str = "Other"

    #: 이 도구가 있으면 나도 붙는다 (v10.77.0) — 더 큰 권한의 도구가 이미
    #: 허용됐다면 더 작은 짝을 막을 이유가 없다: edit_file 은 ``"write_file"``
    #: (통째로 덮어쓸 수 있으면 일부도 고칠 수 있다; 막으면 작은 수정도 전체를
    #: 다시 쓰는 비용만 남는다).
    mounted_with: str | None = None

    #: 프롬프트에 전문을 싣지 않는다 (v10.109.0, docs/tool-help/DESIGN.md) — 설명
    #: 자리에 한 줄 ``summary``, 인자는 뼈대(``registry.deferred_schema``, V2),
    #: 인라인 안내는 빠진다. 전문은 `tool_help` 가 관찰로 준다(머리는 런 동안 고정 —
    #: 펼치지 않는다). 프롬프트 절과 native `tools[]` 가 ``registry.tool_view`` 한
    #: 곳에서 같은 판정을 받는다.
    deferred: bool = False
    #: 지연 도구의 한 줄 — "무엇인가" 가 아니라 "언제 쓰는가" (모델이 이 한 줄로 길을
    #: 고른다). 손으로 쓴다(첫 문장 발췌 아님). ``deferred`` 인데 비어 있으면 등록
    #: 시점에 실패한다 — 조용히 전문으로 되돌리지 않는다(``registry.check_deferred``).
    summary: str = ""
    #: 경로를 받는 인자의 이름 — :meth:`run` 이 ``_run`` 에 넘기기 전에 `osdep.native_path` 로 푼다(Windows 에서
    #: ``/`` 로 시작하는 경로는 어디서든 Git Bash 의 뜻; POSIX 는 그대로). 도구 안의 판정과 여는 자리가 같은 값을 본다.
    #: 스키마(모델이 보는 것)는 바꾸지 않는다.
    path_args: tuple[str, ...] = ()

    @property
    def key_prefix(self) -> str:
        """Wire-key namespace for this tool: ``{name}_``."""
        return self.name + "_"

    def strip_prefix(self, args: dict) -> dict:
        """Strip ``key_prefix`` from top-level ``args`` keys (wire →
        standard). Keys without the prefix pass through unchanged — a
        model that emits a bare standard key still works — and nested
        keys inside arrays/objects are never touched.
        """
        if not isinstance(args, dict):
            return args
        p = self.key_prefix
        return {(k.removeprefix(p)): v for k, v in args.items()}

    def add_prefix(self, args: dict) -> dict:
        """Inverse of :meth:`strip_prefix`: namespace top-level ``args``
        keys with ``key_prefix``. Idempotent — keys already carrying the
        prefix are left as-is, and nested keys are untouched. Used to
        render inline-guide examples that are authored in standard keys.
        """
        if not isinstance(args, dict):
            return args
        p = self.key_prefix
        return {(k if k.startswith(p) else p + k): v for k, v in args.items()}

    def claims(self, action_input: dict) -> bool:
        """Whether *action_input* belongs to this tool by key shape — the
        per-tool vote behind ``registry.infer_action`` (dropped-action recovery
        seam, parse_stage 3). True iff any top-level key carries this tool's
        prefix; ``infer_action`` selects a tool only when exactly one claims, so
        the prefix namespace keeps claims mutually exclusive by construction.

        As of consolidation Step 3 every builtin tool is flat-native (no
        prefix), so this is False for all builtin payloads — the seam is latent,
        kept live for a FUTURE wire-key-prefixed tool/format (see
        ``infer_action``). MCP tools are prefix-less by design and never claim.
        """
        if not isinstance(action_input, dict):
            return False
        return any(k.startswith(self.key_prefix) for k in action_input)

    def render_action_input_for_context(self, action_input: dict) -> dict:
        """This tool's ``action_input`` as it should appear when the assistant
        turn is RE-FED to the LLM each subsequent turn (the symmetric
        counterpart to :meth:`render_observation` — action side vs result side).

        Default: identity (the action_input unchanged — same object). A tool
        whose action carries a bulky body (write_file's ``content``,
        edit_file's ``lines``) overrides to replace that value with a short
        marker while KEEPING the op shape (so format self-reinforcement
        survives) — the file is on disk, so re-feeding the body verbatim every
        turn only crowds out context. Must NOT mutate ``action_input`` (the
        caller passes the stored record; history.jsonl stays faithful) — return
        a copy when changing anything.
        """
        return action_input

    def render_observation(self, result: ToolResult, args: dict) -> str:
        """Render this tool's result into the observation body that enters
        the context + the LLM (the text after ``Observation: ``).

        Default reproduces the historical behaviour: the output on success,
        the error on failure. This is the single per-tool seam for "what this
        tool contributes to context" — override to customise (e.g. a tool that
        echoes a large artifact can trim it here, keeping its confirmation but
        pointing back to the file/refs instead of dumping the whole thing).
        ``args`` are the standard (prefix-stripped) action_input keys.
        """
        return result.output if result.success else result.error

    #: One line telling the model how to avoid producing the bulk in the FIRST
    #: place, appended as the last route of the over-cap nudge. The only
    #: per-tool variation left in the oversized policy — everything else
    #: (persist, excerpt, regex/range/fan-out routes) is identical for every
    #: tool, so a new tool sets this string and inherits correct behaviour.
    #: Phrased to complete "Next time — …".
    oversized_retry_hint: str = GENERIC_RETRY_HINT
    #: One sentence on what the persisted file IS, shown right after "Full
    #: output saved to …" — for a tool whose saved body is not what a user
    #: would call "the output" (fetch: converted text, not the response bytes;
    #: v10.58.1, a model copied it as "the JSON" and shipped a broken file).
    oversized_saved_note: str = ""
    #: :meth:`oversized_source_path` 가 도구가 읽은 **원본 파일** 을 가리킨다
    #: (read_file) — 넛지가 "saved to" 대신 "The file is …" 라고 쓴다.
    oversized_path_is_source: bool = False

    def oversized_file_body(self, body: str) -> str:
        """What goes in the persisted file — default the observation body.
        fetch drops its ``[Fetched …]`` header line so the file is the content
        alone (v10.58.1: a copied file kept the header and was invalid JSON)."""
        return body

    def oversized_source_path(
        self, result: ToolResult, args: dict, ctx: RunContext
    ) -> str:
        """Path to an EXISTING file already holding this result's full body, or
        ``""`` to have the seam persist it.

        Two tools already wrote the bulk to disk before we got here — read_file
        (the file it read; its hashline numbers are 1:1 with the real lines, so
        ranges quoted in the nudge stay valid) and agent (the run's
        ``result.md``). They return that path so the nudge points at the
        original instead of littering the session with a byte-identical copy.
        Everything else — shell, fetch, code_index, history, MCP — has
        nothing on disk and returns ``""``.

        A returned path that does not exist is ignored (the seam persists
        instead), so a since-deleted file can never make the nudge point at
        nothing."""
        return ""

    def oversized_key(self, args: dict) -> str:
        """Identity of THIS call, mixed into the persisted filename's digest so
        re-running the same call reuses one file instead of accumulating
        copies. Defaults to :meth:`summary_arg` (command / url / path / query),
        which is exactly the "which call was this" label every tool already
        defines."""
        return self.summary_arg(args)

    def render_oversized(
        self,
        result: ToolResult,
        args: dict,
        *,
        body: str,
        tokens: int,
        ctx: RunContext,
        reason: str = "",
    ) -> str:
        """Observation substituted when THIS tool's output exceeds the oversized
        cap (``context_window / 10``). Fires only when :attr:`apply_oversized_cap`
        is True AND the body is over cap, so it never needs to re-check either.

        This is deliberately NOT a per-tool decision any more: the body is put
        in a file, a bounded head+tail excerpt is shown, and the same recovery
        routes (regex match / line range / agent fan-out) are offered, for every
        tool — see the module-level "Oversized-output policy" note. Tools
        customise through :attr:`oversized_retry_hint` and
        :meth:`oversized_source_path`, not by overriding this.

        ``reason`` lets a caller state a different cause for the replacement;
        the loop's per-TURN budget guard passes its own so the model is told
        the truth (the turn's accumulated total) rather than being told this
        one result was too big when it was not."""
        path = self.oversized_source_path(result, args, ctx)
        if path:
            try:
                if not Path(path).exists():
                    path = ""
            except OSError:
                path = ""
        if not path:
            body = self.oversized_file_body(body)
            path = persist_oversized(
                self.name, body, self.oversized_key(args), ctx.session_dir
            )
        return oversized_nudge(
            tool_name=self.name,
            # shown to the model, so shorten it the same way we ask the model to
            # write paths (see the Environment section's path rule)
            path=display_path(path) if path else "",
            body=body,
            tokens=tokens,
            cap=ctx.oversized_cap,
            retry_hint=self.oversized_retry_hint,
            tools_available=ctx.tools_available,
            reason=reason,
            saved_note=self.oversized_saved_note,
            path_is_source=self.oversized_path_is_source,
            agent_slots=ctx.agent_slots() if ctx.agent_slots else None,
        )

    def validate(self, args: dict) -> str | None:
        """의미론 검증 훅 (C7, v4.49.0) — ``None``=통과, ``str``=오류 문구.

        shape(존재/required/타입/coercion)는 중앙 ``validate_tool_input``
        1~5단계 소유; 여기는 **실행 없이 판정 가능한 의미론**만 — mode별
        조건부 필수, enum, 필드 형식. 파일 내용이 필요한 검사(hashline
        ref 대조 등)는 실행 소관이라 넣지 않는다.

        호출 지점 2곳, 로직은 여기 1곳: ① 중앙 검증 6단계(A5 경로 —
        실패가 ``SCHEMA_MISMATCH`` 로 기록되고 format-error 렌더를 탐;
        관찰 문구는 이 훅이 돌려준 짧은 오류 그대로 — 전체 스키마 전문은
        shape 실패에만 동봉[정밀화 결정]) ② :meth:`run` 초입(직접
        호출자 방어 — loop 경로에선 ①이 먼저라 사실상 no-op 재검사).
        ``args`` 는 표준(strip 후) 키."""
        return None

    def run(self, args: dict, *, ctx: RunContext | None = None) -> ToolResult:
        """Public dispatch: strip the tool-name prefix from ``action_input``
        keys, validate semantics(:meth:`validate` — 직접 호출자 방어), then
        hand standard keys to :meth:`_run`. ``ctx`` carries the per-call loop
        context (:class:`RunContext`); tools that do not need it ignore it."""
        std = self.strip_prefix(args)
        if self.path_args and isinstance(std, dict):
            std = {
                k: osdep.native_path(v)
                if k in self.path_args and isinstance(v, str)
                else v
                for k, v in std.items()
            }
        err = self.validate(std) if isinstance(std, dict) else None
        if err:
            return ToolResult(False, error=err)
        return self._run(std, ctx=ctx)

    def schema_gaps(self, action_input: object) -> tuple[list[str], list[str]]:
        """``(missing required, unknown keys)`` of a call against this tool's
        schema (v10.37.0) — the facts a rejection names after the call.

        One definition, two readers: central validation takes ``missing`` to
        reject the call (``registry.validate_tool_input``), and the recovery
        layer takes both to tell the model what it sent
        (``recovery.primitives.summarize_call``). The tool states facts only;
        the wording stays in the recovery layer, one place for every tool.

        Unknown keys are **not** a validation failure (validation ignores
        them), but a missing field next to an unfamiliar key is usually one
        misnamed argument, so the summary lists both. Order: ``missing`` in
        schema ``required`` order, ``unknown`` in the order sent. A non-object
        input has no keys to compare — ``([], [])``.

        Default reads ``self.parameters``. Override when the keys a caller may
        legitimately send differ from that schema — a per-loop schema
        (``AskTool``: residents may send ``to``).
        """
        if not isinstance(action_input, dict):
            return [], []
        required = self.parameters.get("required", [])
        known = self._known_keys()
        missing = [f for f in required if f not in action_input]
        unknown = [k for k in action_input if k not in known]
        return missing, unknown

    def _known_keys(self) -> frozenset[str]:
        """Keys a call may carry without being reported as unknown by
        :meth:`schema_gaps` — the schema's ``properties``."""
        return frozenset(self.parameters.get("properties", {}))

    def touched_paths(self, action_input: dict) -> list[str]:
        """File-list entries this action contributes during compaction.

        Default: none. Path-handling tools override to pull paths out of
        their OWN action_input shape (prefixed keys, arrays) — keeping that
        schema knowledge in the tool itself, not duplicated in the
        compaction extractor (:func:`tools.registry.extract_file_paths`). Overrides
        should use :meth:`strip_prefix` so they read standard keys.
        """
        return []

    def summary_arg(self, action_input: dict) -> str:
        """Short label for this action in the compaction transcript /
        observation header (e.g. ``write_file(src/x.c)``).

        Default: the first non-empty string value (after ``strip_prefix``),
        in full — no cap (v9.22.3: the label is the summariser's raw material
        and doubles as :meth:`oversized_key`; cutting it lost meaning and
        collided identities). Choosing the salient field is the right kind of
        abbreviation (``write_file`` → path, not body); cutting that field is
        not. Tools with a salient field (path / command / agent) override to
        pick it deterministically. Sibling of :meth:`touched_paths` — both
        read the tool's OWN action_input shape.
        """
        for v in self.strip_prefix(action_input).values():
            if isinstance(v, str) and v:
                return v
        return ""

    @abstractmethod
    def _run(self, args: dict, *, ctx: RunContext | None = None) -> ToolResult:
        """Execute the tool with standard (un-prefixed) keys. ``ctx`` is the
        per-call loop context (:class:`RunContext`), or ``None`` for a
        direct/test caller — consumers that read a field guard for ``None``."""
