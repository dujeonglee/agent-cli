"""``monitor`` 도구 — 조건 → 보고 감시 (docs/monitor/DESIGN.md §4).

도구 **설명은 이 파일의 산출물**이다. 대상이 로컬 35B 급이라 추상 지시를 구체
행동으로 잘 못 바꾸므로(§3.2), 실행 관용구를 설명에 박고 테스트로 고정한다 —
특히 `2>&1` 은 빠뜨리면 `shell` 도구가 120초 막힌다(실측).

v10.79.0 (docs/monitor/DESIGN.md §13, docs/tool-review/TRACKER.md): 첫 문장이
"작업 종료는 이미 통지된다" 를 말한다 — 평평한 인자 모양이 된 뒤의 벤치 `add` 9번
중 다섯이 작업 로그의 끝 줄이나 `ps -p` 를 지켜봤는데, 그건 `shell` `background`
의 종료 통지가 이미 하는 일이다. 보고 전에 하니스가 돌리던 ``run`` 은 지웠다(보고만
한다; 반응은 모델이 `shell` 로). 모델이 보는 문구는 전부 인자 짝(`file` + `pattern`)
으로 — 내부 조건 이름(`match`·`silence`·`command`)과 중괄호 모양은 모델이 쓰는
어휘가 아니었다.
"""

from __future__ import annotations

from typing import ClassVar

from agent_cli.session_slots import get_monitor_registry
from agent_cli.tools import _confine
from agent_cli.tools.base import Tool, file_name_refusal
from agent_cli.tools.result import ToolResult

MODES = ("add", "list", "delete")


def _registry():
    return get_monitor_registry()


# ── 모델이 보는 문구 (v10.110.0~v10.111.0) — 실행과 inventory 표본
# (`_monitor_result_samples`)이 같은 출처를 쓴다.
#: 모르는 `id` 로 지울 때 (v10.110.0 — 값은 큰따옴표; 종전 repr 작은따옴표).
UNKNOWN_ID = 'monitor: unknown id "{id}" (see `mode` "list")'
BAD_MODE = "monitor: mode must be one of {modes}"
ADD_NEEDS_CONDITION = "monitor: add requires a condition — one of {shapes}"
DELETE_NEEDS_ID = 'monitor: "delete" requires `id` (see `mode` "list")'
NO_REGISTRY = "monitor: not available in this run (no registry)"
NO_MONITORS = "No active monitors."
LIST_HEAD = "Active monitors:"
DELETED = "deleted {id}"
#: 조건 조립·기간 인자의 거절 — ``{why}`` 는 `monitor.conditions` 의 문구.
REJECTED = "monitor: {why}"
BAD_DEADLINE = "monitor: `deadline` — {why}"
NEEDS_SHELL = (
    "monitor: `command` conditions need the `shell` tool, which "
    "this agent does not have — use a `file` + `pattern` or "
    "`file` + `idle` condition"
)
#: 등록 결과 — ``{note}`` 는 조건의 등록 안내(있으면 앞에 공백 하나).
ADDED = (
    "monitor {id} watching {desc} for {left}{repeating}. "
    "It reports to you when it fires; there is nothing to check in the "
    "meantime.{note}"
)


def list_line(mon_id: str, desc: str, left: str, *, once: bool) -> str:
    """`list` 의 한 줄 — 실행과 표본 공용."""
    return f"- [{mon_id}] {desc} · {left} left{'' if once else ' · repeating'}"


def added_text(mon_id: str, desc: str, left: str, *, once: bool, note: str) -> str:
    """등록 결과 — 실행과 표본 공용."""
    return ADDED.format(
        id=mon_id,
        desc=desc,
        left=left,
        repeating="" if once else " (repeating)",
        note=" " + note if note else "",
    )


class MonitorTool(Tool):
    name = "monitor"
    group = "Commands"
    path_args = ("file",)
    #: 지연 (v10.110.0, docs/tool-help/DESIGN.md D1) — 프롬프트엔 이 한 줄과 인자 뼈대,
    #: 전문은 `tool_help`.
    deferred = True
    #: 세 짝을 이름으로 (v10.110.0 측정): 짝 규칙이 설명 산문에만 있어 요약만 본 모델이
    #: `command`+`every`+`pattern` 처럼 섞어 첫 호출이 거절됐다(V1·V2 모두).
    summary = (
        "Get told when a file or log meets a condition — give exactly one pair: "
        "`file` + `pattern`, `file` + `idle`, or `command` + `every`; a `shell` job "
        "with `background` true already reports when it ends."
    )
    #: 설명은 성질만 (v10.74.0, docs/tail/DESIGN.md §11). 종전의 셸 요리법(`nohup … >
    #: /tmp/x.log 2>&1 & echo $!`, `python -u`/PYTHONUNBUFFERED, `( CMD; echo "EXIT:$?" )`)은
    #: 모델이 직접 백그라운드를 띄우던 설계(§4.4 실측)의 산물이다. v10.47.0 부터 `shell`
    #: `background=true` 가 로그·종료 코드·통지를 맡아 낡았고, `/tmp` 는 꼬리의 스크래치
    #: 규칙(`.agent-cli/tmp/`)과 충돌했다. 버퍼링은 로그 파일을 보는 조건(file+pattern·
    #: file+idle)에 지금도 해당하는 성질이라 실행 파일 이름 없이 한 문장으로 남긴다.
    description = (
        "Watch a condition in the background and report to you when it fires. A "
        "`shell` job started with `background` true already reports when it ends; a "
        "monitor is for other conditions — a line appearing in a file, a file going "
        'quiet, a command starting to succeed. `mode` is "add" (one condition, plus '
        'optional `deadline` and `once`), "list" or "delete" (with `id`).\n'
        "A condition is exactly one of these argument pairs:\n"
        "  `command` + `every` — runs the command at that interval; fires when it "
        "exits 0, and its stdout is the report.\n"
        "  `file` + `pattern` — fires on a new line of the file that matches the "
        'regex. If the file stays unchanged for `silent` (default "10m", "0" turns it '
        "off), the monitor retires with a report instead, so a dead writer does not "
        "leave you waiting.\n"
        "  `file` + `idle` — fires when the file has not changed for that long; a "
        "writer that died looks the same as one that finished.\n"
        "A program that buffers its output writes nothing to the file until it exits, "
        "so a healthy job looks silent — run it unbuffered.\n"
        '`deadline` defaults to "2h" (from "60s" to "24h"). `once` defaults to true: '
        "the monitor retires after one report.\n"
        "A monitor is not saved with the session and does not survive a restart; a "
        "`schedule` is and does."
    )
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": list(MODES),
                "description": '"add" | "list" | "delete"',
            },
            "command": {
                "type": "string",
                "description": "The shell command to run, with `every`.",
            },
            "every": {
                "type": "string",
                "description": (
                    'Interval for `command`, such as "60s" or "5m" (at least "60s").'
                ),
            },
            "file": {
                "type": "string",
                "description": "The file to watch, with `pattern` or `idle`.",
            },
            "pattern": {
                "type": "string",
                "description": "Regex matched against new lines of `file`.",
            },
            "idle": {
                "type": "string",
                "description": (
                    'Fire when `file` has not changed for this long, such as "30s" '
                    'or "5m".'
                ),
            },
            "deadline": {
                "type": "string",
                "description": 'How long to watch, such as "30m" or "2h" (default "2h").',
            },
            "once": {
                "type": "boolean",
                "description": (
                    "true retires the monitor after its first report (default true)."
                ),
            },
            "silent": {
                "type": "string",
                "description": (
                    "With `pattern`: retire with a report when `file` has not changed "
                    'for this long (default "10m", "0" turns it off).'
                ),
            },
            "id": {
                "type": "string",
                "description": 'The monitor to delete, as shown by "list".',
            },
        },
        "required": ["mode"],
    }

    def validate(self, args: dict) -> str | None:
        mode = str(args.get("mode", "")).strip()
        if mode not in MODES:
            return BAD_MODE.format(modes=", ".join(MODES))
        if mode == "add" and not any(
            args.get(k) not in (None, "") for k in ("file", "command")
        ):
            from agent_cli.monitor.conditions import SHAPES

            return ADD_NEEDS_CONDITION.format(shapes=SHAPES)
        if mode == "delete" and not str(args.get("id", "")).strip():
            return DELETE_NEEDS_ID
        return None

    def summary_arg(self, action_input: dict) -> str:
        return str(action_input.get("mode", ""))

    def _run(self, args: dict, *, ctx=None) -> ToolResult:
        import time as _t

        from agent_cli.constants import format_duration

        mode = str(args.get("mode", "")).strip()
        reg = _registry()
        if reg is None:
            return ToolResult(False, error=NO_REGISTRY)
        if mode == "list":
            live = reg.list_all()
            if not live:
                return ToolResult(True, output=NO_MONITORS)
            now = _t.time()
            lines = [
                list_line(
                    m.id,
                    m.cond.describe(),
                    format_duration(m.deadline_at - now),
                    once=m.once,
                )
                for m in live
            ]
            return ToolResult(True, output=f"{LIST_HEAD}\n" + "\n".join(lines))
        if mode == "delete":
            mon_id = str(args.get("id", "")).strip()
            ok = reg.delete(mon_id)
            return (
                ToolResult(ok, output=DELETED.format(id=mon_id))
                if ok
                else ToolResult(False, error=UNKNOWN_ID.format(id=mon_id))
            )

        # ── add ──
        # 지켜볼 파일의 이름이 이 OS 가 파일로 쓸 수 없는 것이면 등록하지 않는다 — 등록이 그 파일을 열어 근거를 읽는데,
        # Windows 의 ``CON`` 은 콘솔 입력을 기다려 멈춘다(파일 도구와 같은 판정·문장).
        watched = args.get("file")
        if isinstance(watched, str) and watched:
            refusal = file_name_refusal("monitor", watched)
            if refusal:
                return ToolResult(False, error=refusal)
        from agent_cli.constants import MONITOR_DEADLINE_DEFAULT_S, parse_duration
        from agent_cli.monitor import build

        try:
            cond = build(args)  # 조건 키는 도구 인자에 평평하게 (v10.67.0)
        except ValueError as exc:
            # 문법 오류는 **ToolResult** 로 — 예외는 도구 경계를 못 넘는다
            # (constants.parse_duration 과 같은 분업).
            return ToolResult(False, error=REJECTED.format(why=exc))

        raw_deadline = args.get("deadline")
        if raw_deadline in (None, ""):
            deadline_s = MONITOR_DEADLINE_DEFAULT_S
        else:
            try:
                deadline_s = parse_duration(str(raw_deadline))
            except ValueError as exc:
                return ToolResult(False, error=BAD_DEADLINE.format(why=exc))

        gate = _gate_command(
            cond,
            owner=getattr(ctx, "owner", None) or "main",
            stopped=getattr(ctx, "stopped", None),
        )
        if gate is not None:
            return gate
        # `file` 조건은 그 파일을 읽는다 — 등록은 꼬리에서 패턴에 맞는 마지막 줄을, 발화는 새 줄을 싣는다. 그래서 등록 때
        # 한 번 `read_file` 과 같은 문을 지난다: 민감 경로 사전만(작업 폴더 밖은 열린다), 같은 함수·같은 문장. `idle` 은
        # 내용을 싣지 않지만 규칙은 하나다 — 파일 조건이면 같은 검사.
        if cond.type != "command":
            denied = _confine.guard(
                [cond.file],
                "monitor",
                check_workspace=False,
                owner=getattr(ctx, "owner", None) or "main",
                stopped=getattr(ctx, "stopped", None),
            )
            if denied is not None:
                return denied
        # `command` 는 셸 권한이다 — `shell` 이 없는 루프(감사자처럼 읽기 전용
        # 프로파일)에선 파일 조건만 된다 (v10.42.0). 종전엔 monitor 를 가진
        # 프로파일이 전부 shell 도 가져 가정으로만 지켜졌다.
        if (
            cond.type == "command"
            and ctx is not None
            and ctx.tools_available
            and "shell" not in ctx.tools_available
        ):
            return ToolResult(False, error=NEEDS_SHELL)

        once = args.get("once")
        from agent_cli.monitor.registry import MonitorUnavailable

        # 등록 시점의 파일 상태 → 초기 커서 + 모델에게 줄 근거 (v10.34.0,
        # conditions.MatchCondition.register). `observed_at` 은 모델이 마지막
        # 도구 결과를 받은 시각 — "그 뒤에 수정됐다" 가 "모델이 못 본 내용" 이다.
        observed_at = ctx.observed_at() if ctx is not None and ctx.observed_at else None
        try:
            state, note = cond.register(observed_at=observed_at)
        except ValueError as exc:
            # 지켜볼 파일이 이미 글이 아니다(꼬리 미리보기) — 감시를 만들지 않고 그 문장을 그대로
            return ToolResult(False, error=str(exc))
        try:
            mon = reg.add(
                cond,
                # 보고는 **건 쪽으로** 간다. `ctx` 가 없는 경로(직접 호출)는
                # main 으로 — 그 경우 애초에 상주 루프가 아니다.
                owner=ctx.owner if ctx is not None else "main",
                deadline_s=deadline_s,
                once=True if once is None else bool(once),
                state=state,
            )
        except MonitorUnavailable as exc:
            return ToolResult(False, error=str(exc))

        left = format_duration(mon.deadline_at - _t.time())
        return ToolResult(
            True,
            output=added_text(
                mon.id, mon.cond.describe(), left, once=mon.once, note=note
            ),
        )


def _gate_command(cond, *, owner: str = "main", stopped=None) -> ToolResult | None:
    """`command` 조건은 임의 명령을 돈다 — **등록 시점에** 게이트한다.

    발화 시점이 아닌 이유 둘:

    1. 사람은 에이전트가 monitor 를 거는 순간엔 있지만 새벽 3시 발화 때는 없다.
    2. 확인은 그 도구 호출이 그 자리에서 기다리는 일이다(6d — `c-N`). 폴링 스레드에는
       기다릴 호출도, 멈출 런도 없다 — 등록 시점 확인은 그 호출을 건 루프의 것이다.

    정책은 `shell` 과 **같은 함수를 재사용**한다. 초판 설계는 "shell.py 와
    똑같이 거부"라고 적었지만 실제로는 달랐다 — shell 확인은 위험 키워드
    게이트이고 env 로 우회된다. 모든 명령에 확인을 요구하면 harbor/CI 에서
    `command` 가 아예 못 쓰이는데, **그 headless 환경이 monitor 를 만드는
    근거였다**(§3.1). 시점만 다르고 정책은 동일하게 둔다.

    종전엔 ``run`` 도 같은 게이트를 지났다 — v10.79.0 에 지웠으니 명령은 하나다.
    """
    from agent_cli.monitor.conditions import CommandCondition

    if not isinstance(cond, CommandCondition):
        return None
    from agent_cli.tools.shell import confirm_dangerous

    cmd = cond.command
    denied = confirm_dangerous(cmd, owner=owner, stopped=stopped)
    if denied is not None:
        return denied
    if _confine.enabled():
        paths, unchecked = _confine.shell_command_paths(cmd)
        return _confine.guard(
            paths,
            "monitor",
            command=cmd,
            owner=owner,
            stopped=stopped,
            unchecked=unchecked,
        )
    return None
