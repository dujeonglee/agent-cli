"""Agent/skill command dispatch.

Covers ``try_dispatch_agent_or_skill`` and its ``_dispatch_*`` helpers:
deciding whether a user input is an agent/skill command and running it.
Typer command definitions stay in main.py.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from rich.markup import escape

from agent_cli import osdep
from agent_cli.command_table import (
    IMAGES_NOT_TAKEN,
    command_kind,
    command_takes_images,
    looks_like_slash_command,
)
from agent_cli.confirm import answer_command as answer_confirm_command
from agent_cli.main_input import human_addr
from agent_cli.render import C, console
from agent_cli.tools.result import ToolResult


class DispatchOutput:
    """Output adapter for ``try_dispatch_agent_or_skill``.

    All methods are called from the dispatcher — implementors decide
    how to surface each branch (coloured print, SSE event, log line).
    Methods MUST NOT raise; failures should degrade to silence so a
    broken adapter cannot wedge the dispatch loop.
    """

    def list_agents(self, agents: list[tuple[str, str]], live_status: str = "") -> None:
        """``@agents`` — 프로파일 카탈로그 + (있으면) live roster 통합 표시.

        ``agents`` 는 ``(name, description)``, ``live_status`` 는
        레지스트리의 ``format_status()`` 텍스트 (레지스트리 없으면 빈 문자열).
        """
        raise NotImplementedError

    def list_skills(self, skills: dict) -> None:
        """Render user-invocable skills. ``skills`` keyed by name."""
        raise NotImplementedError

    def agent_not_found(self, name: str) -> None:
        """Surface an unknown agent name."""
        raise NotImplementedError

    def agent_result(self, result, *, ok: bool = True, stopped: bool = False) -> None:
        """Final answer string from a delegated agent. ``None`` = silent.
        ``ok`` 는 run 엔진의 실제 성공 여부 — 실패 텍스트를 성공 답변처럼
        기록하지 않기 위한 신호(``--result-file``, 5.6.0). ``stopped`` (v10.177.20): 명령이 정지로 끝났다(그
        에이전트의 ■·✕, 기다리던 main 의 ■) — 성공도 실패도 아니다(``run`` 130)."""
        raise NotImplementedError

    def skill_not_found(self, name: str) -> None:
        """Surface an unknown slash command."""
        raise NotImplementedError

    def skill_result(
        self, name: str, result, *, ok: bool = True, stopped: bool = False
    ) -> None:
        """Final answer (or ``None``) from a ``/<skill>`` invocation.

        ``result is None`` means the skill stopped without producing a
        final answer (e.g. user aborted) — CLI prints a recovery hint
        so the user knows what to try next; other surfaces may ignore.
        ``ok`` 는 스킬 루프의 실제 성공 여부 — 실패하면 ``result`` 는 오류문이지
        답이 아니다(v10.124.0, ``agent_result`` 와 같은 신호). ``stopped`` 는 스킬 런이 정지로 끝났다(v10.177.20).
        """
        raise NotImplementedError

    def agent_dispatch_result(self, text: str, success: bool) -> None:
        """``@agt-<key>``/``@<profile>-spawn`` 의 결과/에러 (기본: 무시)."""


class _ConsoleSurface:
    """``agent-cli run`` 의 펌프 표면 (``pump.PumpSurface``, v10.33.0).

    web 과 다른 것만 여기 있다: 유휴/바쁨 신호는 없고(프런트가 없다), 깨우기는
    따로 찍지 않고(관찰 줄이 말한다), 중단은 Ctrl-C(``graceful_interrupt=False``), 런 예외는 전파,
    런 성공은 ``--result-file``. ``/sh`` 는 run 에 핸들러가 없어 라우팅하지
    않는다(web 은 ``handle_slash_command`` 가 먼저 받는다).

    ``exit_code`` (v10.124.0) — ``run`` 의 종료 코드. 결과 파일을 쓰는 바로 그
    분기에서 정한다(두 판정이 갈라지지 않게): argv 질의의 답 사슬(질의 런 +
    ``_continuing`` 인 동안의 깨우기 런, 또는 질의가 라우팅 명령이면 그 결과)의
    **마지막** 판정이 성공이면 0, 실패면 1, 사람이 멈췄으면 130(v10.177.20 — 멈춘 것은 실패가 아니다). 사슬 밖의 런(예약 발화·사슬이 닫힌
    뒤의 깨우기·런 도중 주입된 명령)은 바꾸지 않는다. 사슬이 아무 판정도 못
    냈으면 1(답이 없다)."""

    graceful_interrupt = False

    def __init__(self, *, result_file: str, dispatch, jobs=None):
        self._result_file = result_file
        self._jobs = jobs
        #: argv 질의의 번호(``u-N``) — `run` 이 질의를 main 앞에 넣고 적는다. 결과 파일·종료 코드는 이 번호를 든
        #: 작업 구간의 답이다(무엇이 그 작업 구간을 열었는지는 보지 않는다).
        self.query_id = ""
        #: argv 질의 런이 백그라운드 작업을 썼다 (v10.47.0/10.47.1) — 그 작업의
        #: 통지로 깨어난 런들의 답이 질의의 나머지 답이므로 파일에 (덮어)쓴다.
        #: 사슬은 깨우기 런이 작업을 새로 띄우지도, 돌리고 있지도 않을 때 닫힌다.
        self._continuing = False
        self.exit_code = 1
        #: 지금 라우팅하는 명령이 argv 질의였는가 — `route` 가 그 호출 동안만 세운다(`routed` 가 읽는다)
        self._routing_query = False
        self._run_started = 0.0
        self._dispatch = dispatch  # (text, stop_event) -> bool
        self._stop: threading.Event | None = None

    def idle(self) -> None:
        pass

    def busy(self) -> None:
        self._run_started = time.time()  # 이 런이 띄운 작업을 가르는 기준

    def echo(self, item: dict) -> None:
        pass  # 그리지 않는다 — 터미널에는 친 줄이 이미 있다

    def bind_stop(self, event: threading.Event | None) -> None:
        self._stop = event

    def bound_stop(self) -> threading.Event | None:
        """지금 런의 stop Event(한가하면 None) — Ctrl+C 처리기가 본다. 읽기만 한다."""
        return self._stop

    def route(self, text: str, *, item: dict | None = None) -> bool:
        if text.startswith("/sh"):
            return False
        # argv 질의였던 명령만 판정·결과 파일이 된다 — 그 말의 번호로 안다. 라우팅은 겹칠 수 있다: 질의였던 스킬이
        # 묻고 기다리는 동안 친 명령이 그 안에서 라우팅된다(6b) — 끝나면 바깥 명령의 판정으로 돌려 놓는다
        outer = self._routing_query
        self._routing_query = (
            bool(self.query_id) and (item or {}).get("id") == self.query_id
        )
        try:
            handled = self._dispatch(text, self._stop, item)
        finally:
            self._routing_query = outer
        if handled and (item or {}).get("media") and not command_takes_images(text):
            console.print(
                IMAGES_NOT_TAKEN, style=C["error"], markup=False
            )  # 판정·결과 파일에는 들지 않는다
        return handled

    def routed(self, answer, ok: bool, stopped: bool = False) -> None:
        """라우팅 명령의 결과 — ``_ConsoleDispatchOutput`` 이 알린다 (v10.124.0).

        argv 질의였던 명령만 판정·결과 파일이 된다(``run_ended`` 와 같은 규칙).
        ``answer`` 는 파일에 쓸 원문(목록·오류는 None). 정지로 끝난 명령은 130(v10.177.20)."""
        if not self._routing_query:
            return
        self.exit_code = 0 if ok else 130 if stopped else 1
        if ok:
            _write_result_file(self._result_file, answer)

    def run_ended(self, result) -> None:
        # 런이 끝난 자리에서 바로 쓴다 — 펌프는 살아 있는 모니터가 있으면 그
        # deadline(기본 2h)까지 돌므로, 펌프 뒤에 쓰면 `complete` 한 답이
        # 파일로는 안 나온다(v10.31.2). **argv 질의의 번호를 든 런의 답만** 쓴다(v10.34.1 —
        # 무엇이 그 런을 열었는지가 아니라 결과가 든 번호 ``human_requests`` 로 안다):
        # 깨우기 런(에이전트 회신·모니터 보고/만료 통지)과 예약 런의 답은 그
        # 통지에 대한 반응이지 사용자 질의의 답이 아니다 — 모니터 만료에 깨어난
        # 런의 "No new action required" 가 진짜 답을 덮어쓴 실측(v10.34.0 스모크).
        # "파일이 없을 때만 깨우기 답을 쓴다" 도 두지 않는다: 질의 런이 max-turns
        # 로 실패한 뒤 그 문장이 성공 답으로 둔갑한다.
        # v10.47.0 예외: 질의 런이 **자기 백그라운드 작업**(`shell background:true`)
        # 이 돌고 있는 채로 끝났으면, 모델은 "끝나면 알려준다" 에 기대어 답을
        # 미룬 것이다(실측 D-fix-1: 결과 파일엔 "still waiting on job #2" 만
        # 남고 진짜 요약은 깨우기 런에 있었다). 그래서 그 뒤 첫 깨우기 런의
        # 답까지 쓴다(덮어씀). 작업 없이 끝난 질의는 종전 규칙 그대로.
        # 종료 코드(v10.124.0)도 같은 분기 — 실패 런도 사슬 안이면 판정에 든다.
        holds_query = bool(self.query_id) and self.query_id in result.human_requests
        # 깨우기 런 = 사람의 요청을 하나도 들지 않은 런(통지에 깨어났다)
        wake_run = not result.human_requests
        if not (holds_query or wake_run and self._continuing):
            return
        self.exit_code = 0 if result.success else 130 if result.stopped else 1
        if not result.success:
            return  # 파일은 안 쓰고, 사슬 상태도 그대로
        _write_result_file(self._result_file, result.output)
        # 받아들여진 `wait` 는 런을 끝내지 않는다(5c-1) — 기다림 뒤의 답은 같은 런의 결과다. 작업을 남긴 채 끝난 런만 사슬을 잇는다.
        self._continuing = self._used_jobs()

    def _used_jobs(self) -> bool:
        """이 런이 작업을 띄웠거나(끝났어도 — 1초짜리 작업의 통지가 런 종료와
        겹치는 경합, 재측정 E-fix-2) 아직 돌고 있는 작업이 있는가."""
        if self._jobs is None:
            return False
        return bool(self._jobs.running() or self._jobs.started_since(self._run_started))

    def run_starting(self, start) -> None:
        pass  # 못 보는 모델의 이미지는 부트가 막았다 (`_require_vision`)

    def run_failed(self, exc: Exception) -> bool:
        return False


def _parse_at_profile(name: str) -> tuple[str, str]:
    """``@<profile>[-run|-spawn]`` 토큰 파싱 → (profile, mode).

    규칙 (설계 §3.5): **전체 토큰이 실존 프로파일이면 그것 우선**, 아니면
    ``-run``/``-spawn`` 접미사 분리 — 하이픈 포함 프로파일명
    (code-writer)과 극단 케이스(foo-run 이라는 프로파일)까지 결정적.
    """
    from agent_cli.subagent.profiles import load_profile

    _body, _, err = load_profile(name) if name else (None, {}, "empty")
    if err is None:
        return name, "run"
    for suffix, mode in (("-run", "run"), ("-spawn", "spawn")):
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)], mode
    return name, "run"


def _try_dispatch_agent_command(
    message: str, output: DispatchOutput, agent_registry, media=(), author="user"
) -> bool:
    """상주 에이전트 방향의 ``@`` 명령 — LLM 을 거치지 않는 직접 표면.

    처리 범위 (처리했으면 True — 호출자는 LLM/run 경로를 건너뜀):

    - ``@agents`` — 프로파일 카탈로그 + live roster 통합 목록.
    - ``@agt-<key> [메시지]`` — 상주 인스턴스 직접 전송 / 상태 (D8:
      회신은 main LLM 컨텍스트에 안 섞이고 🤝 창(웹)/콘솔 라인(CLI)).
    - ``@<profile>-spawn [task]`` — 상주 스폰 (+초기 task 전달).

    ``@<profile>[-run] <task>`` (일회성 run)는 여기서 처리하지 않고
    False 로 폴스루 — ``_dispatch_agent`` 가 run 엔진으로 실행한다.

    ``media``: 그 말에 딸린 매체 참조 — 말이 요청으로 가는 갈래(메시지·초기 task)에 함께 실린다 (v10.149.3).
    ``author``: 그 말을 한 사람의 주소(`main_input.human_addr`) — 요청의 작성자, 에이전트 채널과 같은 규칙 (v10.149.4).
    """
    if not message.startswith("@"):
        return False
    parts = message.split(maxsplit=1)
    name = parts[0][1:]

    if not name or name == "agents":
        live = agent_registry.format_status() if agent_registry is not None else ""
        output.list_agents(_collect_agents(), live)
        return True

    if name.startswith("agt-"):
        if agent_registry is None:
            output.agent_dispatch_result("(no agent registry in this mode)", False)
            return True
        if len(parts) < 2:
            # 메시지 없음 → 그 인스턴스의 상태
            output.agent_dispatch_result(agent_registry.format_status(name), True)
            return True
        error = agent_registry.request(
            name, parts[1], author=author, media=list(media) or None
        )
        if error:
            output.agent_dispatch_result(f"@{name}: {error}", False)
        else:
            output.agent_dispatch_result(
                f"Sent to @{name} — the reply arrives in the 🤝 panel (web) / as a console line (CLI) "
                f"(it is not mixed into the main LLM conversation).",
                True,
            )
        return True

    profile, mode = _parse_at_profile(name)
    if mode == "spawn":
        if agent_registry is None:
            output.agent_dispatch_result(
                "(no agent registry in this mode — cannot spawn)", False
            )
            return True
        key, error = agent_registry.spawn(profile=profile)
        if error:
            output.agent_dispatch_result(f"@{name}: {error}", False)
            return True
        task = parts[1] if len(parts) > 1 else ""
        if task:
            send_error = agent_registry.request(
                key, task, author=author, media=list(media) or None
            )
            if send_error:
                output.agent_dispatch_result(f"@{key}: {send_error}", False)
                return True
        output.agent_dispatch_result(
            f"@{key} ({profile}) is now resident"
            + (" — initial task delivered" if task else "")
            + ". Talk to it directly with @agt-<key> <message>.",
            True,
        )
        return True

    return False


class _ConsoleDispatchOutput(DispatchOutput):
    """CLI-flavoured output — colour, Rich markup, plain ``console.print``.

    ``report(answer, ok)`` (v10.124.0): 분기마다 결과를 표면
    (``_ConsoleSurface.routed``)에 알린다 — 종료 코드와 ``--result-file`` 은 표면이
    한 곳에서 정한다. ``answer`` 는 파일에 쓸 원문(목록·오류·상태는 None).
    종전(v10.33.0~)엔 이 어댑터가 결과 파일을 직접 썼다."""

    def __init__(self, report=None):
        self._report = report or (lambda answer, ok, stopped=False: None)

    def agent_dispatch_result(self, text: str, success: bool) -> None:
        # markup=False — 상태 텍스트의 [code-analyst] 같은 브래킷이 rich
        # 스타일 태그로 삼켜지지 않게 (v4.62.1 교훈과 동일 클래스).
        color = C["final"] if success else C["error"]
        console.print(text, style=color, markup=False)
        self._report(None, success)

    def list_agents(self, agents: list[tuple[str, str]], live_status: str = "") -> None:
        console.print(f"\n[{C['accent']}]Agent profiles:[/]")
        if not agents:
            console.print(f"[{C['muted']}]No profiles found.[/]")
        else:
            for name, desc in agents:
                suffix = f"  — {desc}" if desc else ""
                console.print(f"  @{name}{suffix}", markup=False, highlight=False)
        if live_status:
            console.print(f"\n[{C['accent']}]Live agents:[/]")
            console.print(live_status, markup=False)
        console.print(
            f"\n[{C['muted']}]Usage: @<profile> <task> (one-shot run) · "
            f"@<profile>-spawn <task> (resident) · @agt-<key> <message> (direct send)[/]"
        )
        self._report(None, True)

    def list_skills(self, skills: dict) -> None:
        self._report(None, True)
        user_skills = {k: v for k, v in skills.items() if v.user_invocable}
        if not user_skills:
            console.print(f"[{C['muted']}]No skills found.[/]")
            return
        console.print(f"\n[{C['accent']}]Available skills:[/]")
        for s in user_skills.values():
            hint = f" {s.argument_hint}" if s.argument_hint else ""
            console.print(
                f"  /{s.name}{hint}  — {s.description}", markup=False, highlight=False
            )
        console.print()

    def agent_not_found(self, name: str) -> None:
        console.print(
            f"Agent not found: @{name}",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        console.print(f"[{C['muted']}]Type @ to list available agents[/]")
        self._report(None, False)

    def agent_result(self, result, *, ok: bool = True, stopped: bool = False) -> None:
        # ``_dispatch_agent`` already streams the agent's thoughts /
        # tool calls through the renderer; this is the CLI's
        # trailing "headline" green print so the final answer is
        # also immediately visible above the next prompt.
        if result is not None:
            # 정지로 끝난 명령은 중립 ■ 줄 — 멈춘 것은 실패가 아니다 (v10.177.20). 실패(답 없음·사망·ended 회신)는
            # 오류 색 — `/skill` 의 실패와 같다(v10.177.21; 종전엔 실패도 답 색이었다)
            console.print(
                f"\n■ {result}" if stopped else f"\n{result}",
                style=C["muted"] if stopped else C["final"] if ok else C["error"],
                markup=False,
                highlight=False,
            )
        # 결과 파일엔 회신 본문 그대로(v10.141.0 — 결과 = 회신). 쓸지는 표면이 ok 로 정한다.
        self._report(str(result) if ok and result is not None else None, ok, stopped)

    def skill_not_found(self, name: str) -> None:
        console.print(
            f"Unknown command: /{name}",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        # 둘째 줄은 실제로 되는 것을 가리킨다 (v10.127.1; 종전 "Type /help" 는 run 에서
        # 그 /help 도 Unknown command 였다)
        console.print(
            "Run 'agent-cli run /help' for available commands",
            style=C["muted"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        self._report(None, False)

    def skill_result(
        self, name: str, result, *, ok: bool = True, stopped: bool = False
    ) -> None:
        # `/skill` 의 답도 결과 파일로 (v10.34.1) — `@agent task` 와 같은
        # "run 의 최종 답". 실패한 스킬의 오류문은 답이 아니다(v10.124.0): 종전엔
        # 초록 답으로 찍히고 파일에도 써졌다.
        self._report(result if ok else None, ok, stopped)
        if stopped and result is not None:
            # 정지로 끝난 스킬 런 — 중립 ■ 줄 (v10.177.20)
            console.print(
                f"\n■ {result}", style=C["muted"], markup=False, highlight=False
            )
            return
        if ok and result is not None:
            console.print(
                f"\n{result}", style=C["final"], markup=False, highlight=False
            )
            return
        if result is not None:
            console.print(
                f"\n{result}", style=C["error"], markup=False, highlight=False
            )
            return
        console.print(
            f"\n[{C['accent']}]Skill /{escape(name)} stopped without final answer. "
            f"You can:[/]\n"
            f"  - Retry the skill with different arguments\n"
            f"  - /clear to reset context\n"
            f"  - /quit to exit"
        )


def _collect_agents() -> list[tuple[str, str]]:
    """Sorted ``(name, description)`` for every available agent.

    Uses the same loader as the delegate path (``_agent_loader``) so the
    ``@agents`` listing shows the same agents — now WITH their descriptions,
    matching the ``/`` skill listing. Unlike the model's Agents prompt section,
    this user listing does NOT hide ``disable-model-invocation`` agents (the
    user may still inspect/@-dispatch them).
    """
    from agent_cli.subagent.profiles import _profile_loader

    resources = _profile_loader.load_all()
    return sorted(
        ((name, res.meta.get("description", "")) for name, res in resources.items()),
        key=lambda x: x[0].lower(),
    )


def try_dispatch_agent_or_skill(
    message: str,
    output: DispatchOutput,
    *,
    binding,
    max_turns: int,
    verbose: bool,
    max_depth: int,
    ctx,
    session,
    mcp_manager,
    graceful_interrupt: bool = True,
    stop_event=None,
    agent_registry=None,
    media=(),
    author: str = "user",
) -> bool:
    """Detect and run ``@<name> <task>`` / ``/<skill> <args>`` invocations.

    ``media`` (v10.149.3): 그 말에 딸린 매체 참조 — 말이 가는 곳(에이전트 요청·run 과제·스킬 런의 시작 메시지)으로
    함께 간다. 받지 않는 명령의 알림은 표면이 낸다(`command_table.command_takes_images`).

    ``stop_event`` is threaded into BOTH paths so the web Stop button can
    halt either at a turn boundary, same as a plain conversation turn:
      - ``/skill`` → ``_dispatch_skill`` → ``SkillLoop.run`` → ``run_loop``
      - ``@agent`` → ``_dispatch_agent`` → a run agent (``agent`` ``mode`` "run")
        on its own thread, and the command waits for its reply (the caller's
        Event is the run's stop).

    Returns ``True`` when the message was handled (caller skips its
    LLM path); ``False`` when nothing matched and the caller should
    treat ``message`` as a normal conversation turn.

    Listings (``@``, ``@agents``, ``@<name>`` with no task,
    ``/skills``) and errors (unknown agent, unknown skill) are
    surfaced through ``output`` — same code path as a successful
    invocation, just a different rendering. Unknown commands do NOT
    fall through to the LLM: a typo shouldn't accidentally trigger a
    round-trip with the LLM (the web UI's dispatch contract).
    """
    from agent_cli.session.store import save_meta

    if message.startswith("@"):
        # 상주 방향 명령이 먼저 — ``@agents`` 통합 목록 / ``@agt-<key>``
        # 직접 조작 / ``@<profile>-spawn`` (run 은 폴스루).
        if _try_dispatch_agent_command(message, output, agent_registry, media, author):
            return True
        parts = message.split(maxsplit=1)
        name = parts[0][1:]
        # Any ``@<x>`` with no task — including unknown profile names —
        # triggers a listing rather than an error. Typing ``@`` to
        # discover what's available is a documented UX pattern.
        if len(parts) < 2:
            live = agent_registry.format_status() if agent_registry is not None else ""
            output.list_agents(_collect_agents(), live)
            return True
        result = _dispatch_agent(
            message,
            binding,
            max_turns=max_turns,
            verbose=verbose,
            max_depth=max_depth,
            ctx=ctx,
            session=session,
            mcp_manager=mcp_manager,
            graceful_interrupt=graceful_interrupt,
            stop_event=stop_event,
            agent_registry=agent_registry,
            media=media,
        )
        if result is None:
            output.agent_not_found(name)
            return True
        if session is not None:
            save_meta(session)  # refresh updated_at (query field removed)
        output.agent_result(
            result.output if result.success else result.error,
            ok=result.success,
            stopped=result.stopped,
        )
        return True

    # 빈 글(이미지만 붙인 메시지)·공백만 있는 글은 첫 낱말이 없다 — 명령이 아니다
    if message.split(maxsplit=1)[:1] == ["/stop"]:
        _dispatch_stop(message, output, agent_registry)
        return True
    if command_kind(message) == "question":
        _dispatch_question(message, output, agent_registry, author)
        return True
    if command_kind(message) == "confirm":
        # 확인의 답은 보통 들어오는 문에서 바로 처리된다(`read_terminal_line`·웹 `/api/input`) — 여기 오는 것은 큐를
        # 지난 것(`run` 의 argv 질의)뿐이다. 함수는 같다
        output.agent_dispatch_result(
            *answer_confirm_command(message, agent_registry, author)
        )
        return True

    if message.startswith("/") and looks_like_slash_command(message):
        parts = message.split(maxsplit=1)
        cmd_name = parts[0][1:]
        # ``/skills`` is a synthetic command — it isn't a real skill
        # file, but it serves the listing role symmetric to
        # ``@agents``. Handle it BEFORE ``_dispatch_skill`` because
        # the latter would (correctly) report it as not-found.
        if cmd_name == "skills":
            from agent_cli.skills import load_skills as _load_skills

            output.list_skills(_load_skills())
            return True
        result = _dispatch_skill(
            message,
            binding,
            max_turns=max_turns,
            verbose=verbose,
            max_depth=max_depth,
            ctx=ctx,
            session=session,
            mcp_manager=mcp_manager,
            graceful_interrupt=graceful_interrupt,
            stop_event=stop_event,
            media=media,
        )
        if result is None:
            output.skill_not_found(cmd_name)
            return True
        if session is not None:
            save_meta(session)  # refresh updated_at (query field removed)
        output.skill_result(
            cmd_name,
            result.output if result.success else result.error,
            ok=result.success,
            stopped=result.stopped,
        )
        return True

    return False


STOP_USAGE = "usage: /stop <agent key or name> | /stop all"
STOP_NONE_WORKING = "no agent is working — nothing to stop"


def _dispatch_stop(message: str, output: DispatchOutput, agent_registry) -> None:
    """``/stop <key|name>`` — 그 에이전트의 ■(런 정지; run 에이전트는 내려온다), ``/stop all`` — 일하는 에이전트
    모두 (v10.142.0, docs/agent-engine/DESIGN.md §2.3). main 은 멈추지 않는다(명령을 받은 것이 main 의 표면이다).
    성공은 따로 말하지 않는다 — 멈춘 에이전트마다 레지스트리의 정지가 한 줄(``■ agt-3 │ stopped by user — …``)을
    찍는다. 거부·오류만 ``output`` 으로."""
    parts = message.split()
    if agent_registry is None:
        output.agent_dispatch_result("(no agent registry in this mode)", False)
        return
    if len(parts) != 2:
        output.agent_dispatch_result(STOP_USAGE, False)
        return
    if parts[1] == "all":
        if not agent_registry.stop_all_runs():
            output.agent_dispatch_result(STOP_NONE_WORKING, False)
        return
    key = agent_registry.resolve_key(parts[1]) or parts[1]
    error = agent_registry.stop_run(key)
    if error:
        output.agent_dispatch_result(f"/stop: {error}", False)


ANSWER_USAGE = "usage: /answer <q-N> <text>"
CLOSE_USAGE = "usage: /close <q-N>"
NO_OPEN_QUESTIONS = "no open questions"


def _dispatch_question(
    message: str, output: DispatchOutput, agent_registry, author: str
) -> None:
    """``/questions`` — 열린 질문 목록, ``/answer <q-N> <글>`` — **그 번호의** 질문에 답한다(6c). 답은 웹 트레이와 같은
    함수(`AgentRegistry.answer_question`)로 간다 — 길은 하나, 입구가 둘이다. 번호가 없으면 사용법만 말한다: 질문이
    하나뿐이어도 짐작해 붙이지 않는다(답은 번호를 적은 명령이나 트레이로만 — 사용자 결정). 목록은 트레이와 같은
    출처(레지스트리의 열린 질문)를 읽고, 묻는 쪽은 질문 줄과 같은 이름으로 적는다."""
    if agent_registry is None:
        output.agent_dispatch_result("(no agent registry in this mode)", False)
        return
    parts = message.split(maxsplit=2)
    if parts[0] == "/questions":
        lines = [
            f"{q.id}  {agent_registry.asker_label(q)}  {q.text}"
            for q in agent_registry.open_human_questions()
        ]
        if not lines:
            output.agent_dispatch_result(NO_OPEN_QUESTIONS, True)
            return
        output.agent_dispatch_result("\n".join(["Open questions:", *lines]), True)
        return
    if parts[0] == "/close":
        # 번호 하나만 — 질문이 하나뿐이어도 짐작해 닫지 않는다(답과 같은 규칙)
        if len(parts) != 2:
            output.agent_dispatch_result(CLOSE_USAGE, False)
            return
        error = agent_registry.close_question(parts[1], by=author)
        output.agent_dispatch_result(
            f"/close: {error}" if error else f"closed {parts[1]}", not error
        )
        return
    if len(parts) < 3:
        output.agent_dispatch_result(ANSWER_USAGE, False)
        return
    error = agent_registry.answer_question(parts[1], parts[2], by=author)
    output.agent_dispatch_result(
        f"/answer: {error}" if error else f"answered {parts[1]}", not error
    )


def _command_dispatch(spec, owners, output, *, graceful_interrupt: bool):
    """펌프 표면의 명령 라우팅 — ``(text, stop_event) -> bool`` (run·web 공용, v10.131.0).

    두 호스트가 같은 키워드로 `try_dispatch_agent_or_skill` 을 부른다; 다른 것은 결과를
    받을 표면(``output()`` — 부를 때마다 하나를 돌려주는 콜러블: run 은 표면의 판정에
    잇는 새 `_ConsoleDispatchOutput`, web 은 렌더러의 `WebDispatchOutput` 하나)과 중단
    방식(``graceful_interrupt`` — 표면의 것)뿐이다."""

    def dispatch(text: str, stop_event, item: dict | None = None) -> bool:
        return try_dispatch_agent_or_skill(
            text,
            output(),
            binding=spec.binding,
            max_turns=spec.max_turns,
            verbose=spec.verbose,
            max_depth=spec.max_depth,
            ctx=spec.ctx,
            session=spec.session,
            mcp_manager=spec.mcp_manager,
            graceful_interrupt=graceful_interrupt,
            stop_event=stop_event,
            agent_registry=owners.agent_registry,
            media=(item or {}).get("media") or (),
            author=human_addr((item or {}).get("nickname")),
        )

    return dispatch


#: ``@agent`` 명령을 기다리다 main 이 멈췄다 — run 은 자기 ■ 로만 멈춘다(v10.142.0).
AT_AGENT_STOPPED = (
    "stopped waiting — agent {key} keeps working; its reply [{rid}] arrives as mail"
)


def _dispatch_agent(
    query: str,
    binding,
    max_turns: int = 0,
    verbose: bool = False,
    max_depth: int = 2,
    ctx=None,
    session=None,
    graceful_interrupt: bool = False,
    stop_event=None,
    agent_registry=None,
    media=(),
    *,
    mcp_manager,
) -> ToolResult | None:
    """Dispatch @agent-name query → 명령의 결과(답은 성공이면 ``output``, 아니면 ``error``), 미발견 프로파일은 None.

    run 에이전트 하나를 띄우고(`agent` ``mode`` "run" 과 같은 핸들러 — 호출자는 루프 밖의
    main 세션) 그 **회신**을 기다려 답으로 돌려준다 (v10.141.0 — 결과 = 회신). 회신은 이
    명령의 답이라 main 메일함에서 꺼낸다(`AgentRegistry.take_reply`) — main 의 다음 턴
    관찰로 또 배달되지 않는다. success 는 그 런의 실제 성공 여부(``--result-file`` 이 실패 텍스트를
    성공 답변처럼 기록하지 않기 위한 신호, 5.6.0). ``stopped`` (v10.177.20): 명령이 정지로 끝났다 — 그
    에이전트를 사람(또는 모델)이 ■·✕ 했다(답 자리는 그 정지 회신), 또는 기다리던 main 이 멈췄다.
    """
    from agent_cli.subagent.agent_modes import NO_REGISTRY
    from agent_cli.subagent.run_agent import launch_run

    parts = query.split(maxsplit=1)
    # ``-run`` 접미사 허용 (기본 모드의 명시 표기) — 실존 프로파일 우선.
    agent_name, _ = _parse_at_profile(parts[0][1:])
    task = parts[1] if len(parts) > 1 else ""

    if not task:
        return None  # No task = not a valid agent call

    # Record agent invocation in context
    if ctx:
        ctx.add({"role": "user", "content": f"Delegate to @{agent_name}: {task}"})

    from agent_cli.hooks import load_hooks as _load_hooks
    from agent_cli.loop.kind import Caller
    from agent_cli.render import render_status
    from agent_cli.runtime import AgentRuntime

    _parent_hooks = _load_hooks() or None
    render_status("running", f"Running agent: {agent_name}...")
    # 루프 **밖**의 디스패치 — 감싸는 루프가 없으니 main 세션이 호출자다.
    caller = Caller.main_session(
        binding=binding,
        ctx=ctx,
        session=session,
        mcp_manager=mcp_manager,
        max_turns=max_turns,
        max_depth=max_depth,
        hooks_config=_parent_hooks,
        stop_event=stop_event,
    )
    runtime = AgentRuntime(
        binding=binding,
        max_turns=max_turns,
        depth=0,
        max_depth=max_depth,
        session=session,
        hooks_config=_parent_hooks,
    ).as_dict()
    launched = (
        launch_run(
            agent_registry,
            {"task": task, "profile": agent_name, "context": "fork"},
            caller=caller,
            runtime=runtime,
            media=media,
        )
        if agent_registry is not None
        else None
    )
    stopped = False
    if launched is None:
        answer, ok = NO_REGISTRY, False
    elif launched.error:
        if "not found" in launched.error:
            return None
        answer, ok = launched.error, False
    else:
        try:
            mail = agent_registry.take_reply(launched.rid, stop_event=stop_event)
        except BaseException:
            # 기다리던 이 스레드가 끊겼다 — 이 명령(main 의 런)의 정지를 세운다
            if stop_event is not None:
                stop_event.set()
            raise
        if mail is None and stop_event is not None and stop_event.is_set():
            # 방 ■·Ctrl+C 한 번은 main 만 (v10.142.0) — run 은 계속하고 회신은 main 메일로 온다
            answer, ok = (
                AT_AGENT_STOPPED.format(key=launched.key, rid=launched.rid),
                False,
            )
            stopped = True
        elif mail is None:
            answer, ok = f"agent {agent_name} ended without a reply", False
        else:
            # 답은 `reply` 하나다. `reply` 없이 끝났으면(답 없음·사망·ended) 하니스의 사실 문장이 답 자리에 서고
            # 명령은 실패, 그 에이전트를 멈췄으면(■·✕) 정지 회신이 서고 명령은 멈춤이다 — 하니스가 요청을 닫은 회신은
            # 모두 success 거짓, 정지만 stopped 참이라 판정은 두 칸만 읽는다(v10.177.21)
            answer = str(mail.get("output") or "")
            ok = bool(mail.get("success", True))
            stopped = bool(mail.get("stopped"))

    # Record result in context
    if ctx and answer:
        ctx.add(
            {
                "role": "user",
                "tool": "agent",
                "args": {"agent": agent_name, "task": task[:60]},
                "content": answer,
            }
        )

    if ok:
        return ToolResult(True, output=answer)
    return ToolResult(False, error=answer, stopped=stopped)


def _dispatch_skill(
    query: str,
    binding,
    max_turns: int = 0,
    verbose: bool = False,
    max_depth: int = 2,
    ctx=None,
    session=None,
    graceful_interrupt: bool = False,
    stop_event=None,
    media=(),
    *,
    mcp_manager,
) -> ToolResult | None:
    """Dispatch a /skill-name command → 스킬 런의 결과, 미발견 스킬은 None.

    실패하면 ``error`` 는 스킬 루프의 오류문이다 — 답이 아니므로 ``success`` 로 가린다(v10.124.0,
    ``_dispatch_agent`` 와 같은 모양; 종전엔 오류문만 돌려줘 결과 파일·종료 코드가 실패를 성공으로 봤다).
    정지로 끝난 스킬 런은 ``stopped`` (v10.177.20).
    """
    from agent_cli.skills import load_skills
    from agent_cli.skills.executor import SkillLoop

    skills = load_skills()
    parts = query.split(maxsplit=1)
    cmd_name = parts[0][1:]  # strip leading /

    if cmd_name not in skills:
        return None

    skill = skills[cmd_name]
    arguments = parts[1] if len(parts) > 1 else ""

    # Record skill invocation in context
    if ctx:
        ctx.add(
            {
                "role": "user",
                "content": f"Used skill: {cmd_name}({arguments}) — results follow",
            }
        )

    from agent_cli.hooks import load_hooks as _load_hooks
    from agent_cli.loop.kind import Caller
    from agent_cli.session_slots import get_agent_registry

    # 디스크 훅(~/.agent-cli/hooks.json / .agent-cli/hooks.json)을 스킬 자신의 훅과 병합해
    # 보이게 한다. load_hooks() 는 캐시라 반복 호출이 싸다. 스코프(카드 하나)·들여쓰기·
    # OnSkillStart/End·ctx·result.md 는 종류(`SkillLoop`)의 것 (v10.87.0) — 종전엔 이 함수와
    # 루프의 `_handle_run_skill` 이 같은 래퍼를 두 벌 들고 있었다.
    skill_result = SkillLoop(
        skill,
        arguments,
        # 루프 **밖**의 디스패치 — main 세션이 호출자. 스킬은 main 의 일이라 main 레지스트리를
        # 상속해 spawn 할 수 있다(v7.17.0 배선 통일).
        Caller.main_session(
            binding=binding,
            ctx=ctx,
            session=session,
            mcp_manager=mcp_manager,
            max_turns=max_turns,
            max_depth=max_depth,
            hooks_config=_load_hooks() or None,
            stop_event=stop_event,
            graceful_interrupt=graceful_interrupt,
            verbose=verbose,
            agent_registry=get_agent_registry(),
        ),
        media=media,
    ).run()

    answer = skill_result.output if skill_result.success else skill_result.error

    # Record skill result in context with artifact path
    if ctx and answer:
        ctx.add(
            {
                "role": "user",
                "tool": "run_skill",
                "args": {"name": cmd_name, "arguments": arguments},
                "content": answer,
                "artifact": skill_result.artifact,
            }
        )

    return skill_result


def _write_result_file(path: str, answer) -> None:
    """``--result-file`` — 성공 답변만 원문 기록 (실패/무답/빈 답=파일 미생성).

    원자적으로 쓴다(같은 디렉터리의 temp → ``os.replace``): 파일을 폴링하는
    소비자가 반쪽을 읽지 않게 — ``status.json`` 과 같은 관례(v10.34.1).
    """
    if not path or answer is None or not str(answer):
        return
    target = Path(path)
    try:
        import tempfile

        fd, tmp = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent or ".")
        )
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(str(answer))
        osdep.replace(tmp, target)
    except OSError as e:
        console.print(
            f"--result-file write failed: {e}",
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
