"""Virtual tools — schema-only entries the loop intercepts before
dispatch.

``complete`` / ``ask`` / ``run_skill`` never reach ``execute_tool``: the
loop's ``_dispatch_text_path`` handles each by name and returns early.
Their :meth:`run` is a placeholder mirroring the old
``__init__`` lambdas (returns the salient field) so direct callers and
tests still get a sane ToolResult, but the real behaviour lives in the
loop. They carry full schemas so the registry, system prompt, and input
validation treat them uniformly with executable tools.
"""

from __future__ import annotations

from typing import ClassVar

from agent_cli.item_ids import REPLY, prefix_of
from agent_cli.tools.base import Tool
from agent_cli.tools.result import ToolResult


class CompleteTool(Tool):
    name = "complete"
    can_switch_off = False
    terminal = True  # 턴 종결 (T3 선언화 — dispatch 가 이 속성으로 flush/종료)
    # result 가 답으로 전달되는 유일한 글이다 — 호출 밖에 쓴 산문은 화면에 접혀
    # 보일 뿐 답이 아니고, 서브에이전트의 호출자는 result 만 받는다. 그래서 결과와
    # 그것이 기대는 근거를 함께 쓰게 한다 — 추론 과정 전체는 아니다(사용자 결정
    # 2026-10-26). 근거는 고정 틀 두 줄(Checked / Not checked): 원칙 문장 판은
    # GLM·35B 40런에서 "확인 안 한 것" 을 한 번도 쓰지 않았다(35B 는 원칙보다
    # 형식을 따른다 — monitor 평평한 인자 A/B 와 같은 교훈).
    # v10.96.1: 사용자에게는 마크다운으로 그려진다(CLI rich·웹 final 카드) — 표·목록을
    # 써도 된다는 것을 알린다(사용자 요청 2026-11-01). 호출한 에이전트는 원문을 받는다.
    description = (
        "Call this tool when the task is done — always the last call. `result` "
        "is your final answer for the person who asked you here, or for the "
        "caller that ran you inline (a skill or a harness job); what you wrote "
        "outside it is not. An agent that sent you a request gets only your "
        "`reply` — `result` does not reach it. The user "
        "sees it rendered as Markdown. Put the answer first. When it rests on "
        "work you did, end with two lines:\n"
        "Checked: <what you ran or inspected, and what it showed>\n"
        "Not checked: <what you inferred from reading rather than running, or "
        "did not test — 'nothing' if so>\n"
        "A reply with nothing to check has neither line. "
        "When `## Open Items` lists items closed by "
        "`complete`, `answers` is required: list the ids your result covers. "
        "Ids you leave out stay open. Not for waiting — to pause until a job, "
        "monitor or agent reports back, call `wait`."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "result": {
                "type": "string",
                "description": "The answer, then the Checked / Not checked lines",
            },
            "answers": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Ids from `## Open Items` (`u-…` user requests, `n-…` mail) "
                    "that this result covers."
                ),
            },
        },
        "required": ["result"],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        return ToolResult(
            True,
            output=args.get(
                "result",
                "(Completed without result — model may lack capability for this task)",
            ),
        )


class SayTool(Tool):
    """``say`` (BRIEF-6) — ``complete`` 와 같다. 다른 점은 하나, 런이 끝나지 않는다.

    사용자에게 글을 보이고, ``answers`` 에 적힌 열린 항목(``u-``·``n-``)을 그 자리에서 닫고, 관찰 한 줄을 남기고
    계속한다. 닫는 길은 ``complete`` 와 같은 장부 함수다(`dispatch._op_say`). ``r-`` 는 닫지 못한다 — 에이전트의
    요청은 ``reply`` 로만 답한다. 디스패치가 가로챈다 — ``_run`` 은 안 불린다."""

    name = "say"
    group = "People and agents"
    #: 사람이 있는 루프(main)에만 — 사람의 말을 입력 큐에 넣는 포트(``LoopPorts.enqueue_user_message``)가 있는 루프.
    #: 그 포트는 main 종류에만 있고 일회용·상주 에이전트, 스킬·하니스 작업 런에는 없다.
    requires_handler = "enqueue_user_message"
    description = (
        "Show `text` to the user now and keep working — for a progress update the "
        "user asked for, or something they need to know before you finish. The user "
        "sees it rendered as Markdown. It does not end the run: the final answer "
        "still goes through `complete`. When `text` answers an item in "
        "`## Open Items`, list its id in `answers` and that item closes now; ids "
        "you leave out stay open. An agent's request is answered only with `reply`."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "minLength": 1,
                "description": "What the user sees now (Markdown)",
            },
            "answers": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Ids from `## Open Items` (`u-…` user requests, `n-…` mail) "
                    "that this text answers."
                ),
            },
        },
        "required": ["text"],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        return ToolResult(True, output=SAY_SHOWN)


#: `say` 의 관찰 — 보였다는 사실 한 줄. 닫은 것이 있으면 ``Closed: u-2.`` 를 잇는다(`dispatch._op_say`).
SAY_SHOWN = "Shown to the user."


def say_refusal(args) -> str | None:
    """`say` 가 거절되는 까닭 한 문장, 아니면 None — 디스패치(라이브)와 웹 재생이 같은 판정으로 카드를 고른다:
    거절된 `say` 는 글을 보이지 않고 보통의 도구 호출처럼 그린다.

    글이 비었거나, ``answers`` 에 에이전트의 요청(``r-``)이 있다."""
    args = args if isinstance(args, dict) else {}
    if not str(args.get("text") or "").strip():
        return "say refused — `text` is empty: write what the user should see."
    answers = args.get("answers")
    ids = answers if isinstance(answers, list) else [answers]
    owed = [str(i) for i in ids if prefix_of(str(i or "")) == REPLY]
    if owed:
        return (
            f"say refused — {', '.join(owed)}: an agent's request is answered only "
            "with `reply`. Nothing was shown."
        )
    return None


class WaitTool(Tool):
    """``wait`` (v10.65.0, docs/wait/DESIGN.md) — "지금은 더 할 게 없다, 깨워 달라".

    종전엔 작업·모니터·에이전트 회신을 기다릴 때도 ``complete`` 를 쓰라고 했다
    (v10.47.1·에이전트 status 힌트). 그런데 장부(P3)는 ``complete`` 를 "열린 항목을
    닫는 행위" 로 보고 ``answers`` 없는 complete 를 8번까지 되돌린다 — 벤치 실측
    (video, 2026-10-22): 설치 작업을 기다리는 같은 complete 를 9번 보내고 예산이
    끝나서야 런이 끝났다. 동사 하나에 뜻이 둘이었다. ``wait`` 는 아무것도 닫지
    않고 런을 끝낸다; 열린 항목은 다음 깨우기 런으로 넘어간다. 깨울 것이 없으면
    거부한다(막히면 wait 로 도피하는 길을 막는다). 디스패치가 가로챈다
    (`dispatch._op_wait`) — ``_run`` 은 안 불린다."""

    name = "wait"
    can_switch_off = False
    terminal = True
    #: 깨울 길이 있는 루프에만 (`LoopPorts.wakeable`) — 스킬 런은 결과가
    #: 호출자에게 돌아가므로 "기다린다" 가 성립하지 않는다.
    requires_handler = "wake"
    #: 깨울 길이 있는 루프면 프로파일 allowed-tools 와 무관하게 붙는다 (v10.141.0) — `message`
    #: (강제 탑재)로 요청을 보내면 기다리는 회신이 장부에 서고 `complete` 가 되돌아온다. 그
    #: 자리의 대안(`wait`)이 없는 루프가 생기면 안 된다(docs/agent-engine/DESIGN.md §3).
    force_mount = True
    #: 중간 깨우기 (v10.79.0, docs/wait/DESIGN.md §6)는 한 문장 — 간격(5분부터 두
    #: 배씩)은 받아들일 때의 결과에 적는다(`dispatch._op_wait`), 설명엔 숫자가 없다.
    description = (
        "Nothing more to do until something you started reports back — a "
        "background job, a monitor, an agent you asked. Ends this turn without "
        "closing any open item; the report wakes you with the items still "
        "open. If nothing reports for a while, you are woken with what is still "
        "running. When nothing will wake you: refused while a `reply` you owe or a "
        "person's request is still open; with nothing owed, the run ends."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "description": "One line: what you are waiting for (shown to the user)",
            },
        },
        "required": [],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        return ToolResult(True, output=str(args.get("reason") or "waiting"))


class AskTool(Tool):
    name = "ask"
    group = "People and agents"
    when_off = (
        "Choose a reasonable default, do the work, and say what you assumed in your "
        "result."
    )
    # 질문 포트가 있는 루프에만 — main·에이전트·스킬 런(6b). 묻고 나서 `wait` 로 기다릴 수 있는 루프와 같다
    requires_handler = "questions"
    # 누가 묻든 한 설명 — 질문을 올리고 바로 돌아온다. 묻고 나서 어디로 가나는 질문이 열린 동안 꼬리가 말한다(6a).
    description = (
        "Ask the person one question and keep working — you are not blocked. It "
        "goes to their question tray; the answer arrives later as a new message "
        "and you continue from there. Carry on with anything that does not depend "
        "on it. Use it only when you need specific input from the person; a closing "
        "remark or a pleasantry is not a question — end with `complete` instead. To "
        "get something from an agent, send it a `message` — its `reply` comes back "
        "to you."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "minLength": 1,
                "description": "The question to ask the user.",
            },
        },
        "required": ["question"],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        # Placeholder for direct/test callers — the loop intercepts `ask`
        # before dispatch. ``question`` is the flat single-question field; the
        # legacy ``questions`` list is still tolerated (loop's _extract_questions
        # accepts both) so older emissions don't break.
        q = args.get("question") or args.get("questions") or []
        if isinstance(q, str):
            q = [q]
        return ToolResult(True, output="\n".join(str(x) for x in q) or "(ask)")


class MessageTool(Tool):
    name = "message"
    can_switch_off = False
    #: 지연 (v10.110.0, docs/tool-help/DESIGN.md D1) — 프롬프트엔 이 한 줄과 인자 뼈대,
    #: 전문은 `tool_help`.
    deferred = True
    summary = 'Send a request or a notice to another running agent, or to "main".'
    # main 과 모든 에이전트(run·spawn)에 붙는다 (v10.141.0, docs/agent-engine/DESIGN.md §1) —
    # 루프가 ``message_handler``(`AgentRegistry.message_handler`)를 꽂고 이 도구를 강제
    # 탑재한다. 레지스트리가 없는 루프(스킬·하니스 작업)엔 없다. 이 정책은 아래 두 선언에서
    # 파생된다 (T3 선언화). 종전 main 의 `agent` ``mode`` "request" 가 이 도구로 왔다.
    requires_handler = "message_handler"
    force_mount = True
    description = (
        'Message another running agent (by its key or name), or "main". By default it is a request:'
        " you need something from them — a decision, an answer, their next move. The "
        "result names its id (e.g. r-17); they owe you a `reply` for it, which comes "
        "back to you as a new message marked with that id, and you are not blocked. "
        "With `expects_reply` false it is a notice: a status update, a hand-off note, "
        "a goodbye — nothing is owed back and the receiver must not acknowledge it. "
        "To answer a request you received, use `reply` — it is the only way an answer "
        "reaches an agent; `complete` does not. See `## Live Agents` for who is running. Never send thanks or "
        "acknowledgements."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "to": {
                "type": "string",
                "minLength": 1,
                "description": 'Target agent: its key or name (from `## Live Agents`), or "main".',
            },
            "text": {
                "type": "string",
                "minLength": 1,
                "description": "The message to send.",
            },
            "expects_reply": {
                "type": "boolean",
                "description": (
                    "true (default): a request — the receiver owes you a reply. "
                    "false: a notice — nothing owed, no acknowledgement wanted."
                ),
            },
        },
        "required": ["to", "text"],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        # Placeholder — the loop intercepts `message` before dispatch and
        # routes it through the injected ``message_handler``. Direct/test
        # callers get a benign echo.
        to = args.get("to", "")
        return ToolResult(True, output=f"(message to {to}: intercepted by loop)")


class ReplyTool(Tool):
    """빚진 회신을 갚는다 (v9.21.0) — `message` 와 짝이다. `message` 는 상대에게
    회신을 **빚지우고**, `reply` 는 내 빚을 **갚는다**(돌려받을 것 없음 — 갚는 것은 `reply` 하나,
    `message` 는 내 빚을 갚지 않는다 v10.145.1). id 가
    전역에서 유일해 그것만으로 상대가 정해진다 — v10.77.0 에서 `to` 를 지웠다.
    빚진 게 없는 런(회신·통지·답으로 시작)에서 부르면 거부 — "확인했습니다"
    류의 ack 가 정확히 거기서 새어 나온다(사용자 결정)."""

    name = "reply"
    can_switch_off = False

    #: 지연 (v10.110.0, docs/tool-help/DESIGN.md D1) — 프롬프트엔 이 한 줄과 인자 뼈대,

    #: 전문은 `tool_help`.

    deferred = True

    summary = (
        "Answer a request someone is waiting on — an `r-…` item in `## Open Items`."
    )
    # v10.56.0 (장부 P3 §11.3): main 에도 붙는다 — 빚을 갚는 도구는 루프와 무관하게
    # 하나다. 종전엔 상주 전용(``message_handler``)이었고 main 은 `agent` 의 옛 요청 모드
    # 로 "가장 오래된 빚" 을 갚았다. 6b: `message` 와 짝 — 메시지를 주고받는 루프(main·에이전트)에 붙는다.
    # 질문 포트로 정하면 스킬 런(이제 자기 주소로 묻는다)에도 붙는데, 스킬에는 갚을 빚이 없다.
    requires_handler = "message_handler"
    force_mount = True
    description = (
        "Reply to a request someone is waiting on — an `r-…` item in `## Open Items`, "
        "such as a `message` that expects an answer or a task another agent gave you. "
        "`id` is that `r-…`; it alone says where the reply goes, and each request gets "
        "its own reply. Nothing is expected back, so this ends that exchange cleanly. "
        "Use `message` instead when you need something from them. `complete` does not "
        "reach the requester: reply before you complete. A request left without a "
        "`reply` is closed with a note that you did not answer. Refused when nothing "
        "is owed."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "minLength": 1,
                "description": 'The request id from `## Open Items`, e.g. "r-12".',
            },
            "text": {"type": "string", "minLength": 1, "description": "Your reply."},
        },
        "required": ["id", "text"],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        # Placeholder — the loop intercepts `reply` before dispatch.
        return ToolResult(True, output=str(args.get("text", "")) or "(reply)")


class RunSkillTool(Tool):
    name = "run_skill"
    group = "People and agents"
    terminal = True  # 턴 종결 (complete 와 동형 — flush 후 디스패치)
    depth_gated = True  # 결합 깊이 상한에서 제거 (스킬도 depth 계수)
    requires_handler = "skills"  # 모델이 부를 수 있는 스킬이 없으면 광고하지 않는다
    oversized_retry_hint = (
        "run the skill against a smaller target, or ask it (via arguments) for "
        "a summary instead of full output."
    )
    description = (
        "Run a registered skill by name — a prompt-based workflow listed under "
        "Available Skills."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "minLength": 1,
                "description": "Skill name, exactly as listed under Available Skills",
            },
            "arguments": {
                "type": "string",
                "description": "Arguments to pass to the skill (e.g. a file path)",
            },
        },
        "required": ["name"],
    }

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        return ToolResult(True, output="(run_skill: intercepted by loop)")
