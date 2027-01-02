"""CLI entry point: run (single-shot) and web (interactive browser) commands."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape

from agent_cli import osdep
from agent_cli.command_dispatch import (
    _collect_agents,
    _command_dispatch,
    _ConsoleDispatchOutput,
    _ConsoleSurface,
)
from agent_cli.command_table import (
    command_kind,
    run_input_is_command,
)
from agent_cli.config import endpoint_host
from agent_cli.confirm import answer_command as answer_confirm_command
from agent_cli.constants import SHELL_COMMAND_TIMEOUT, is_blank_words
from agent_cli.context.manager import ContextManager
from agent_cli.dialects import (
    DialectUnbound as _DialectUnbound,
)
from agent_cli.dialects import (
    resolve_dialect as _resolve_dialect,
)
from agent_cli.dialects import (
    set_dialect_override as _set_dialect_override,
)
from agent_cli.knobs import knob_options
from agent_cli.model_check import known_listing
from agent_cli.providers import (
    Credentials,
    ModelEntryError,
    UnsupportedModelError,
    create_provider,
    get_capabilities,
)
from agent_cli.providers.capabilities import binding_sees_kind
from agent_cli.render import C, console, get_renderer
from agent_cli.render.base import interactive_lock
from agent_cli.render.minimal import media_echo_line
from agent_cli.session_slots import get_agent_registry
from agent_cli.terminate import CLOSE_WAIT_S, SigTerm, Terminated, wait_left

app = typer.Typer(
    name="agent-cli",
    help="AI agent CLI with ReAct pattern. Supports OpenAI-compatible "
    "(OpenAI, vLLM, omlx, LM Studio) and Anthropic.\n\n"
    "Run 'agent-cli setup' to configure.\n"
    "Run 'agent-cli run <task>' for single-shot execution.\n"
    "Run 'agent-cli web' for the interactive browser UI.\n"
    "Run 'agent-cli sessions' to list previous sessions.\n"
    "Run 'agent-cli stats' to summarize turn records (counts only).\n"
    "Run 'agent-cli mcp' to register and diagnose MCP servers.",
    add_completion=False,
    # 잡히지 않은 예외의 traceback 에 지역 변수를 찍지 않는다 (v10.123.2) — `api_key`·
    # `resolved_key` 가 그대로 화면에 나갔다. 가드: tests/test_traceback_locals.py
    pretty_exceptions_show_locals=False,
)


def main() -> None:
    """프로그램의 진입점 — 콘솔 스크립트 ``agent-cli`` 와 ``python -m agent_cli`` 가 같이 지난다. 어떤 명령·도움말·
    사용법 오류보다 먼저 표준 입출력을 맞춘다(Windows 는 UTF-8, POSIX 는 아무것도 하지 않는다): 맨 위 ``--help``·
    하위 명령 없는 호출·모르는 옵션·모르는 명령은 click 이 앱 콜백 **전에** 그려, 콜백에서 맞추면 늦었다(Windows
    cp949 파이프에서 ``—`` 가 ``UnicodeEncodeError``)."""
    osdep.utf8_stdio()
    app()


def _version_callback(value: bool) -> None:
    if value:
        from agent_cli import __version__

        typer.echo(f"agent-cli {__version__}")
        raise typer.Exit()


@app.callback()
def _main(
    ctx: typer.Context,
    version: bool = typer.Option(
        None,
        "--version",
        "-V",
        help="Show the agent-cli version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """AI agent CLI with ReAct pattern."""
    # 시작할 수 없는 까닭(Windows 에서 Git Bash 를 못 찾음)은 한 문장으로 알리고 설정 문제의 종료 코드 2 로 끝낸다.
    # 하위 명령의 ``--help`` 는 이 콜백 뒤에 읽히므로 명령줄을 보고 지나간다(``--help``·``--version`` 은 그대로 된다)
    problem = osdep.startup_problem()
    if problem and not any(a in ctx.help_option_names for a in sys.argv[1:]):
        typer.echo(problem, err=True)
        raise typer.Exit(2)


# Bind addresses for which auto-opening a browser on THIS machine makes sense:
# loopback (local-only) and the wildcards (default `agent-cli web` on your own
# machine, reachable at localhost). A specific non-loopback IP means a remote
# bind — the operator browses from elsewhere, so don't auto-open there.
_LOCAL_BIND_HOSTS = frozenset({"0.0.0.0", "::", "127.0.0.1", "localhost", "::1"})


def _is_local_bind(host: str) -> bool:
    """Whether `host` is a loopback/wildcard bind (browser auto-open is useful)."""
    return host.strip().lower() in _LOCAL_BIND_HOSTS


def _run_shell_inline(cmd: str) -> int:
    """Run a shell command and print output directly — the command's exit code.

    ``run "/sh <cmd>"`` 의 종료 코드가 이것이다(v10.124.0; 종전 항상 0). 시간 초과는
    ``timeout(1)`` 의 관례대로 124."""
    console.print(f"[{C['action']}]⚡ SHELL:[/] {escape(cmd)}", soft_wrap=True)
    try:
        # Bytes + replace (not ``text=True``) so non-UTF-8 output (git show,
        # binary diffs) doesn't raise UnicodeDecodeError mid-run.
        cmd_args, shell_kw = osdep.shell_args(cmd, None)
        result = subprocess.run(
            cmd_args,
            **shell_kw,
            capture_output=True,
            timeout=SHELL_COMMAND_TIMEOUT,
            check=False,
        )
        if result.stdout:
            console.print(
                osdep.decode_output(result.stdout),
                end="",
                markup=False,
                highlight=False,
            )
        if result.stderr:
            console.print(
                osdep.decode_output(result.stderr),
                end="",
                style=C["error"],
                markup=False,
                highlight=False,
            )
        if result.returncode != 0:
            console.print(f"[{C['muted']}][exit code: {result.returncode}][/]")
        return result.returncode
    except subprocess.TimeoutExpired:
        console.print(f"[{C['error']}]Command timed out (30s)[/]")
        return 124


def _resolve_provider(
    provider: str | None,
    model: str | None,
    base_url: str | None,
    api_key: str | None,
    config: dict,
    source: str,
):
    """Resolve provider settings: CLI args > the chosen server's values > provider defaults.

    ``config`` 는 고른 서버의 값(`config.endpoint_config`) 또는 서버가 골라지지 않은 실행의
    env 값(`config.env_endpoint_config`)이다 — 고르기는 `_select_endpoint` 의 몫. ``source``
    는 오류 문구의 "어디서 온 값" 이다.

    Returns ``(provider, base_url, model, credentials)`` — 키는 `Credentials` 로
    감싸 그 뒤로는 문자열로 흐르지 않는다(요청 헤더는 ``Credentials.headers``).

    ``provider`` is the ``-p`` flag value, or ``None`` when not passed.
    Precedence: explicit flag → the server's provider. A server that names no
    provider is an "openai" (OpenAI-compatible: OpenAI, vLLM, omlx, LM Studio)
    server, so its URL·model·key apply to "openai".
    An unknown provider name exits with code 2 and the available names.
    """
    from agent_cli.providers import available_providers

    # provider 를 안 적은 설정은 openai 의 것이다 (v10.123.1). 종전엔 빈 문자열이라
    # 아래 "같은 provider 일 때만 설정 값" 검사에 늘 떨어져 사용자가 적은
    # base_url·default_model·api_key 를 버리고 공개 엔드포인트로 갔다.
    config_provider = config.get("provider") or "openai"
    effective_provider = provider or config_provider
    names = available_providers()
    if effective_provider not in names:
        which = "--provider" if provider else "config provider"
        console.print(
            f"Unknown {which} {effective_provider!r}. Available: {', '.join(names)}",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(2)

    # Resolve: CLI args > the server's values (only if same provider). 주소는 사용자가 적은
    # 것만 — 프로바이더 공개 주소로 몰래 가지 않는다 (v10.144.0; 종전엔 비어 있으면
    # api.openai.com 등으로 키 없는 요청이 나갔다). 모델 이름은 추측하지 않는다(v9.5.0).
    same = config_provider == effective_provider
    resolved_url = base_url or (config.get("base_url", "") if same else "")
    resolved_model = model or (config.get("default_model", "") if same else "")
    if not resolved_url:
        if not same:
            why = (
                f"--provider {effective_provider} differs from the provider of "
                f"{source}, so its base_url is not used. Pass --base-url."
            )
        elif source.startswith("server "):
            why = (
                f"{source[0].upper()}{source[1:]} has no base_url. Set it with "
                "'agent-cli setup' or in the board admin, or pass --base-url."
            )
        else:
            why = (
                "No server address: pass --base-url or set AGENT_CLI_BASE_URL, or "
                "save a server with 'agent-cli setup' or in the board admin."
            )
        console.print(
            why, style=C["error"], markup=False, highlight=False, soft_wrap=True
        )
        raise typer.Exit(2)

    if api_key is None:
        if same:
            api_key = config.get("api_key", "")
        else:
            api_key = ""
        if not api_key:
            env_map = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
            api_key = os.environ.get(env_map.get(effective_provider, ""), "")

    # 추가 헤더는 키와 같은 범위다 — 설정 파일의 provider 로 갈 때만 그 파일의 것.
    # 규칙 위반은 이름만 말하고(값은 안 쓴다) 설정 오류로 끝낸다.
    from agent_cli.providers.credentials import (
        ExtraHeaderError,
        credentials_from_config,
    )

    if same:
        try:
            credentials = credentials_from_config(config, api_key=api_key)
        except ExtraHeaderError as e:
            console.print(
                f"Invalid extra_headers in {source}: {e}. Fix the entry or remove it.",
                style=C["error"],
                markup=False,
                highlight=False,
                soft_wrap=True,
            )
            raise typer.Exit(2) from None
    else:
        credentials = Credentials(api_key=api_key)
    return effective_provider, resolved_url, resolved_model, credentials


def _flags_complete(base_url: str | None, model: str | None) -> bool:
    """설정 파일 없이 갈 만큼 주어졌나 (v10.125.0) — 판정은 이 한 곳.

    provider 는 늘 해석된다(안 적으면 openai, 모르는 이름은 `_resolve_provider` 가
    Exit(2)). 남는 둘 — base_url 과 모델 — 이 플래그나 환경변수로 정해졌으면 된다.
    ``model`` 은 부트가 넘기는 값이라 이미 ``-m`` > ``AGENT_CLI_MODEL`` 로 해석돼 있다.
    키는 묻지 않는다: 로컬 서버는 키가 없다."""
    url = base_url or os.environ.get("AGENT_CLI_BASE_URL", "")
    return bool(url and model)


def _maybe_setup(
    base_url: str | None = None, model: str | None = None, *, named: bool = False
) -> None:
    """서버가 없으면 마법사 — 단 대화형이고, 플래그·env 로 다 주지 않았을 때만 (v10.125.0).

    ``named`` = ``--endpoint``·``AGENT_CLI_ENDPOINT`` 로 이름을 댄 실행 — 마법사 대신
    `_select_endpoint` 가 "없는 이름" 으로 끝낸다. 서버가 골라지지 않은 실행은 env
    (``AGENT_CLI_BASE_URL`` 등)가 이름 없는 서버라 그 env 가 있으면 지나간다 — 설정 파일
    없는 벤치(harbor) 컨테이너가 이 길이다. 옛 모양 설정은 "서버 없음" 이다(읽지 않는다)."""
    from agent_cli.config import (
        ConfigError,
        config_path,
        env_endpoint_config,
        has_endpoints,
        legacy_config_present,
    )
    from agent_cli.model_check import is_interactive

    try:
        if named or has_endpoints():
            return
    except ConfigError:
        return  # 못 읽는 설정 — `_select_endpoint` 가 경로와 함께 알린다
    if env_endpoint_config() or _flags_complete(base_url, model):
        return
    if not is_interactive():
        legacy = (
            " Settings saved before 10.144.0 are not read; setup keeps them as .v1 files."
            if legacy_config_present()
            else ""
        )
        console.print(
            f"No model server is set up ({config_path()}). Run 'agent-cli setup' in a "
            f"terminal, add a server in the board admin, or pass --base-url and -m.{legacy}",
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,  # 경로를 rich 가 80칸에서 끊지 않게
        )
        raise typer.Exit(2)
    from agent_cli.setup import SetupWizard

    console.print(
        f"[{C['accent']}]No model server is set up. Starting setup wizard...[/]\n"
    )
    SetupWizard().run()


def _select_endpoint(flag: str | None, recorded: str | None):
    """이 실행의 서버를 고르고 이 프로세스에 세운다 — ``(이름 | None, 값, 출처 문구)``.

    순서는 `config.pick_endpoint_name` 하나(``--endpoint`` > ``AGENT_CLI_ENDPOINT`` > 세션
    기록 > config 기본). 없는 이름·못 읽는 설정은 그 자리에서 ``Exit(2)`` — 다른 서버로
    넘어가지 않는다. 저장된 서버가 0개면 env 세 개가 이름 없는 서버다 — 서버가 있는데 고른
    이름이 없으면(기본 없음) 역시 ``Exit(2)``."""
    from agent_cli.config import (
        ConfigError,
        EndpointError,
        check_models_file,
        config_path,
        default_endpoint_name,
        endpoint_config,
        env_endpoint_config,
        list_endpoints,
        pick_endpoint_name,
        use_endpoint,
    )

    try:
        name = pick_endpoint_name(flag, os.environ, recorded, default_endpoint_name())
        saved = sorted(list_endpoints()) if name is None else []
        values = endpoint_config(name) if name else env_endpoint_config()
        # models.json 도 같은 규칙 (v10.186.0) — 못 읽은 표로 가면 바인딩을 잃고 탐지(모델 호출)로
        # 넘어가 엉뚱한 "No dialect" 로 끝났다
        check_models_file()
    except ConfigError as e:
        # 못 읽은 설정으로 계속 가면 기본값(공개 엔드포인트)이 된다 (v10.123.4)
        console.print(
            f"Could not read config {e}. Fix or delete the file, "
            "or run 'agent-cli setup'.",
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,  # 경로를 rich 가 80칸에서 끊지 않게 — 복사해 쓸 수 있도록
        )
        raise typer.Exit(2) from None
    except EndpointError as e:
        console.print(
            str(e), style=C["error"], markup=False, highlight=False, soft_wrap=True
        )
        raise typer.Exit(2) from None
    if saved:
        # 이름 없는 실행(env)은 저장된 서버가 0개일 때만 — 서버가 있는데 기본이 없으면
        # 다른 곳으로 가지 않고 멈춘다(손으로 고친 파일이 이 상태가 될 수 있다).
        console.print(
            f"No default server is set. Saved servers: {', '.join(saved)}. Pick one "
            "with --endpoint, or set the default with 'agent-cli setup' or in the "
            "board admin.",
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(2)
    use_endpoint(name)
    source = (
        f"server '{name}' in {config_path()}" if name else "the AGENT_CLI_* environment"
    )
    return name, values, source


def _apply_endpoint(session, name: str | None) -> None:
    """고른 서버 이름을 세션 기록에 — 기록과 다르면(``--resume`` + 다른 ``--endpoint``) 한 줄.

    이름 없는 실행(서버 0개)은 기록을 건드리지 않는다."""
    if not name or session.endpoint == name:
        return
    if session.endpoint:
        console.print(
            f"Session server changed: {session.endpoint} → {name}",
            style=C["warn"],
            markup=False,
            highlight=False,
        )
    session.endpoint = name


def _setup_mcp():
    """Initialize MCP servers from mcp.json. Returns (manager, mcp_tools) or (None, {})."""
    from agent_cli.mcp.adapter import register_mcp_tools
    from agent_cli.mcp.client import McpClientManager
    from agent_cli.mcp.config import load_mcp_config

    configs = load_mcp_config()
    if not configs:
        return None, {}

    manager = McpClientManager()
    # warn=False: 아래에서 서버당 한 줄을 직접 찍으므로 connect_all 의 stderr
    # [warn] 은 같은 내용의 중복이다. 그리고 그쪽은 날것이라, 전송 방식
    # 불일치 같은 원인이 안 보인다 (v9.3.0 — 사용자 제보로 드러난 화면).
    results = manager.connect_all(configs, warn=False)

    from agent_cli.mcp.client import humanize_error

    for name, status in results.items():
        if status == "connected":
            tool_count = len(manager.list_tools(name))
            console.print(f"  [green]●[/] MCP {escape(name)}: {tool_count} tools")
        else:
            console.print(
                f"  [red]●[/] MCP {escape(name)}: "
                f"{escape(humanize_error(status, configs.get(name)))}"
            )

    mcp_tools = register_mcp_tools(manager)
    return manager, mcp_tools


def _apply_style(style: str | None) -> None:
    """Apply renderer style if specified."""
    if style:
        from agent_cli.render import load_renderer_by_name

        try:
            load_renderer_by_name(style)
        except ValueError as e:
            console.print(str(e), style=C["error"], markup=False, highlight=False)
            raise typer.Exit(2)


# ────────────────────────────────────────────────────────────
# Shared ``@<agent>`` / ``/<skill>`` dispatch (web worker + run)
# ────────────────────────────────────────────────────────────

# Why a Protocol-based dispatcher instead of two parallel branches:
# the prefix semantics (``@agents`` lists, ``@<name>`` invokes,
# ``/skills`` lists, ``/<name>`` invokes, both have not-found
# fallbacks) are identical across surfaces. Only the output format
# differs — CLI wants coloured ``console.print``; web wants
# ``renderer.observation`` events. The Protocol pins the contract so
# adding a new surface (a future TUI, an HTTP API for IDE plugins)
# means writing one ~30-line output adapter, not re-implementing the
# 80-line prefix block.


def _stage_query_media(paths: list[str] | None, kind: str, flag: str) -> list[dict]:
    """`run --image`·`--video` (v10.59.0·v10.180.0): 파일을 확인하고 워크스페이스 밖이면
    ``.agent-cli/tmp/uploads/`` 로 들여온 참조 목록 — 그 플래그의 종류만. 잘못된 경로·다른 종류는 즉시 종료."""
    if not paths:
        return []
    from agent_cli import media as _media

    refs: list[dict] = []
    for p in paths:
        try:
            ref = _media.stage_upload(p)
            if ref.kind != kind:
                raise ValueError(f"{p}: not a {_media.KINDS[kind].noun}")
        except ValueError as e:
            console.print(
                f"{flag}: {e}", style=C["error"], markup=False, highlight=False
            )
            raise typer.Exit(2) from None
        refs.append(ref.to_dict())
    return refs


def _require_vision(binding) -> None:
    """모델이 이미지를 보는지(등록값 또는 프로브) — 못 보면 즉시 종료.
    없는 능력을 약속하지 않는다 (docs/vision/DESIGN.md §2.5). web 은 런을 열어야
    다음 메시지를 받으므로 막지 않고 알린다(`WebSurface.run_starting`)."""
    from agent_cli.providers.capabilities import binding_sees_images

    if not binding_sees_images(binding):
        console.print(
            f"--image: model '{binding.model}' cannot view images "
            f"(supports_vision is false, or the vision probe failed).",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(2)


def _require_video(binding) -> None:
    """모델이 영상을 받는지(models.json ``video_input`` — 탐지 없음) — 못 받으면 즉시 종료 (v10.180.0)."""
    if not binding_sees_kind(binding, "video"):
        console.print(
            f"--video: model '{binding.model}' takes no video input "
            f"(models.json video_input is not set).",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(2)


def _ask_dialect(renderer) -> str:
    """방언 하나를 묻는다 — 묻는 코드는 여기 하나 (v10.127.0; 탐지 실패 뒤의 질문과
    방언 없는 엔트리의 부트 질문이 같이 쓴다). 선택지마다 스펙의 한 줄 설명. 기본값·
    auto 는 없다 (v10.3.0) — 등록된 이름 하나를 받을 때까지 재질문 (D2: 조용한 오타
    폴백 금지). EOF·Ctrl-C 는 호출자에게 그대로."""
    from agent_cli.dialects import summaries

    choices = summaries()
    names = [n for n, _ in choices]
    width = max(len(n) for n in names)
    console.print("  Dialect — how this model writes tool calls:", highlight=False)
    for name, text in choices:
        console.print(
            f"    {name.ljust(width)}  {text}",
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
    prompt = f"  Dialect ({' / '.join(names)}): "
    answer = renderer.prompt_user(prompt).strip().lower()
    while answer not in names:
        console.print(
            f"  Unknown dialect '{answer}'. Available: {', '.join(names)}",
            style=C["muted"],
            markup=False,
            highlight=False,
        )
        answer = renderer.prompt_user(prompt).strip().lower()
    return answer


def _prompt_model_capabilities(model: str):
    """Interactively ask user for model capabilities when detection fails."""
    from agent_cli.config import models_path_label, save_model_entry
    from agent_cli.providers.capabilities import (
        DEFAULT_CAPABILITIES,
        ModelCapabilities,
    )

    console.print(
        f"\nModel '{model}' not found in registry and detection failed.",
        style=C["accent"],
        markup=False,
        highlight=False,
    )
    console.print(
        f"[{C['muted']}]Please provide model info (saved for future use):[/]\n"
    )

    renderer = get_renderer()
    try:
        # 빈 입력의 기본값 = 탐지 실패 때 실제로 쓰이는 값 (v10.126.0; 종전 질문은
        # [4096] 이라 적고 빈 입력도 4096 이었는데, 묻지 않은 길은 256K 였다)
        default_window = DEFAULT_CAPABILITIES.context_window
        ctx_input = renderer.prompt_user(f"  Context window size [{default_window}]: ")
        context_window = int(ctx_input) if ctx_input else default_window

        thinking_input = renderer.prompt_user(
            "  Supports thinking? (y/n) [n]: "
        ).lower()
        supports_thinking = thinking_input in ("y", "yes")

        vision_input = renderer.prompt_user(
            "  Can view images (vision)? (y/n) [n]: "
        ).lower()
        supports_vision = vision_input in ("y", "yes")

        max_output = min(context_window // 4, 4096)

        caps = ModelCapabilities(
            context_window=context_window,
            max_output_tokens=max_output,
            supports_thinking=supports_thinking,
            supports_vision=supports_vision,
        )

        # Dialect 바인딩: 엔트리가 대화형으로 생성되는 바로 이 지점에서
        # 고른다. 기본값·auto 는 없다 (v10.3.0).
        dialect_input = _ask_dialect(renderer)

        from agent_cli.providers.capabilities import caps_to_entry

        entry = caps_to_entry(caps)
        entry["dialect"] = dialect_input
        saved = save_model_entry(model, entry)
        console.print(
            f"Saved to {models_path_label()}\n"
            if saved
            else "Not saved (no server is selected) — applies to this run only\n",
            style=C["muted"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        return caps
    except (EOFError, KeyboardInterrupt, ValueError):
        return None


def _verify_model_or_exit(
    resolved_model: str,
    provider: str,
    base_url: str,
    credentials: Credentials,
    *,
    origin: str,
    quiet: bool,
    source: str,
) -> str:
    """해석된 모델이 서버에 실재하는지 확인하고, 확정된 이름을 돌려준다.

    세 갈래 (docs/model-resolution):

    - **실재** → 그대로. ``quiet`` 가 아니면 한 줄로 무엇으로 도는지 밝힌다
      — 기본값을 남기는 대가로 "지금 무슨 모델인지" 를 보이게 하는 지점이다.
    - **목록에 없음 / 고른 적 없음** → 대화형이면 목록에서 고르게 하고
      저장까지(다음부터 안 묻는다), 아니면 **실패**. 보드가 띄운 인스턴스는
      stdin 이 파이프라 물어보면 멈추므로 절대 묻지 않는다.
    - **조회 불가** (오프라인·``/models`` 미지원·키 거절) → 경고 한 줄 후 진행.
      확인할 수 없는 것을 틀렸다고 단정하면 그게 더 나쁜 회귀다. ``quiet``(web)
      여도 찍는다 — 방의 기동 로그(보드의 ``instance.log``)에 남는다 (v10.194.0).
    """
    from agent_cli.model_check import (
        ModelNotFound,
        NoModelSelected,
        is_interactive,
        verify_model,
    )

    try:
        listing = verify_model(
            resolved_model, base_url, credentials, provider, origin=origin
        )
    except NoModelSelected as e:
        return _choose_model_or_exit(
            e.listing, base_url, None, origin, quiet, interactive=is_interactive()
        )
    except ModelNotFound as e:
        return _choose_model_or_exit(
            e.listing, base_url, e, origin, quiet, interactive=is_interactive()
        )
    if listing.unreachable:
        return _unreachable_or_exit(
            resolved_model, base_url, listing, quiet=quiet, source=source
        )
    if not listing.available:
        console.print(
            f"⚠ Could not read /v1/models, so the model name was not "
            f"verified ({listing.reason}) — continuing with the configured value.",
            style=C["warn"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
    return resolved_model


def _unreachable_or_exit(
    model: str, base_url: str, listing, *, quiet: bool, source: str
) -> str:
    """서버에 닿지 못함 (v10.126.0) — "묻지 못함" 중에서 원인을 그 자리에서 말하는 갈래.

    - **등록된 모델**(models.json·패키지 기본 표에 엔트리) → 계속. 능력은 엔트리에서
      나오고, 서버를 나중에 켜는 상주 방·보드 되살리기가 이 경로에 기댄다 — 막지 않는다.
    - **등록 안 된 모델** → 여기서 ``Exit(2)``(런이 시작되지 못함). 종전엔 프로브 3종 →
      문맥 창 질문 → ``No dialect for model`` 까지 10~20초를 끌고 가 엉뚱한 원인으로 끝났다.
      ``quiet`` 여도 멈춘다(종전 그 길의 끝도 2였다).
    """
    from agent_cli.config import get_model_entry, models_path_label

    if get_model_entry(model) is not None:
        if not quiet:
            console.print(
                f"⚠ Cannot connect to {base_url} ({listing.reason}) — continuing with "
                "the registered settings; calls fail until the server is up.",
                style=C["warn"],
                markup=False,
                highlight=False,
                soft_wrap=True,
            )
        return model
    for line in (
        f"✗ Cannot connect to the server at {base_url} ({listing.reason}).",
        (
            f"  Model '{model}' is not registered in {models_path_label()}, so its "
            "capabilities cannot be known without the server."
        ),
        (f"  Fix: start the server, or check --base-url / the base_url of {source}."),
    ):
        console.print(
            line, style=C["error"], markup=False, highlight=False, soft_wrap=True
        )
    raise typer.Exit(2)


def _choose_model_or_exit(
    listing,
    base_url: str,
    err,
    origin: str,
    quiet: bool,
    *,
    interactive: bool,
) -> str:
    """검증 실패 지점. 대화형이면 고르게 하고 저장, 아니면 깔끔히 실패한다."""
    from agent_cli.config import current_endpoint, set_endpoint_value

    if err is not None:
        console.print(
            f"\n[{C['error']}]✗ The configured model was not found on the server.[/]"
        )
        console.print(f"  [{C['muted']}]model[/]  {escape(err.model)}")
        near = listing.suggest(err.model)
        if near:
            console.print(f"  [{C['muted']}]similar[/]  {escape(near)}")
    else:
        console.print(f"\n[{C['error']}]✗ No model is specified.[/]")
    console.print(f"  [{C['muted']}]server[/]  {escape(base_url)}", soft_wrap=True)
    console.print(f"  [{C['muted']}]source[/]  {escape(origin)}", soft_wrap=True)

    if not listing.available:
        # 고를 목록조차 없다 — 이름을 대라고만 하면 맹목 타이핑을 유도한다.
        console.print(
            f"\n  The model list could not be read either ({listing.reason}). "
            f"Check the server address and that it is running.",
            style=C["muted"],
            markup=False,
            highlight=False,
        )
        console.print(f"  [{C['muted']}]Fix: agent-cli setup  or  --model <id>[/]\n")
        raise typer.Exit(1)

    console.print(f"\n  [{C['muted']}]Available:[/]")
    for i, m in enumerate(listing.models, 1):
        console.print(f"    [{C['accent']}]{i}[/]) {escape(m)}")

    if not interactive or quiet:
        console.print(f"\n  [{C['muted']}]Fix: agent-cli setup  or  --model <id>[/]\n")
        raise typer.Exit(2)

    from rich.prompt import IntPrompt

    try:
        choice = IntPrompt.ask(
            "\n  Pick one",
            choices=[str(i) for i in range(1, len(listing.models) + 1)],
        )
    except (EOFError, KeyboardInterrupt):
        console.print()
        raise typer.Exit(1) from None
    picked = listing.models[choice - 1]
    name = current_endpoint()
    if name and set_endpoint_value(name, "default_model", picked):
        console.print(f"  [{C['ok']}]✓ Saved — this model from now on[/]\n")
    else:
        console.print(
            f"  [{C['warn']}]⚠ Could not save the config — applies to this run only[/]\n"
        )
    return picked


def _setup_provider(
    provider: str,
    model: str | None,
    base_url: str | None,
    api_key: str | None,
    quiet: bool = False,
    explicit: bool = False,
    endpoint: str | None = None,
    recorded_endpoint: str | None = None,
):
    """Pick the server + resolve settings + create provider + get capabilities.

    ``endpoint`` 는 ``--endpoint`` 값, ``recorded_endpoint`` 는 되살리는 세션의 기록.
    Returns ``(llm_provider, capabilities, model, base_url, credentials, provider, 서버 이름)``."""
    _maybe_setup(
        base_url,
        model,
        named=bool(endpoint or os.environ.get("AGENT_CLI_ENDPOINT", "").strip()),
    )
    endpoint_name, endpoint_values, source = _select_endpoint(
        endpoint, recorded_endpoint
    )
    from agent_cli.providers.capabilities import (
        DEFAULT_CAPABILITIES,
        last_detection,
        set_progress_callback,
    )
    from agent_cli.render import (
        render_model_detected,
        render_model_loaded,
        render_status,
    )

    provider, resolved_url, resolved_model, credentials = _resolve_provider(
        provider,
        model,
        base_url,
        api_key,
        endpoint_values,
        source,
    )
    # 이름을 **쓰기 전에** 확인한다 (v9.5.0). 없는 모델은 종전엔 첫 LLM 호출까지
    # 살아남아 404 로 터졌고, 에이전트에선 대화 한복판의 거부 카드로 보였다.
    resolved_model = _verify_model_or_exit(
        resolved_model,
        provider,
        resolved_url,
        credentials,
        # 그 이름이 온 곳 — 실패 문구가 고칠 곳을 가리킨다. 플래그가 아닌데 값이 있으면
        # 부트가 env 에서 읽은 것이다(`_boot_model`: ``-m`` > ``AGENT_CLI_MODEL``).
        origin="--model" if explicit else "AGENT_CLI_MODEL" if model else source,
        quiet=quiet,
        source=source,
    )
    llm_provider = create_provider(provider, resolved_url, credentials)
    # Surface runtime-detection probe steps to the user. Only emits
    # when the model isn't cached in models.json — silent fast path
    # otherwise. Cleared in finally so a later detection doesn't
    # inherit this callback.
    if not quiet:
        set_progress_callback(lambda msg: render_status("running", msg))
    try:
        capabilities = get_capabilities(
            resolved_model, provider, resolved_url, credentials
        )
    except UnsupportedModelError as e:
        # Context window below the agent's minimum — fail fast with a
        # clear message rather than degrading to a 4K default.
        console.print(
            f"Unsupported model: {e}", style=C["error"], markup=False, highlight=False
        )
        raise typer.Exit(2) from e
    except ModelEntryError as e:
        # models.json 에 적은 값을 쓸 수 없다 — 설정 오류(2)
        console.print(str(e), style=C["error"], markup=False, highlight=False)
        raise typer.Exit(2) from e
    finally:
        set_progress_callback(None)

    # Interactive fallback: ask user when detection fails — 터미널일 때만 (v10.126.0;
    # 종전엔 비대화식에서도 묻고 EOF 로 넘어갔다)
    from agent_cli.model_check import is_interactive

    if capabilities == DEFAULT_CAPABILITIES and not quiet and is_interactive():
        user_caps = _prompt_model_capabilities(resolved_model)
        if user_caps:
            capabilities = user_caps

    if not quiet:
        detection = last_detection()
        if detection is None:
            render_model_loaded(resolved_model, capabilities)
        else:
            from agent_cli.config import models_path_label

            # 실제로 쓴 때만 "saved to" — 못 썼으면 경로 없이 (이유는 config 의 [warn] 줄)
            render_model_detected(
                resolved_model,
                capabilities,
                provider,
                models_path_label() if detection else None,
            )

    return (
        llm_provider,
        capabilities,
        resolved_model,
        resolved_url,
        credentials,
        provider,
        endpoint_name,
    )


def _bind_dialect_or_exit(model: str, unbound, *, base_url: str, listing, quiet: bool):
    """방언이 안 묶인 모델 (v10.127.0) — 터미널이면 그 자리에서 묻고 models.json 의 그
    엔트리에 저장한 뒤 진행, 아니면 종전 오류 그대로 ``Exit(2)``.

    "기본값·auto 없음, 사용자가 모델에 방언을 묶는다"(v10.3.0)는 그대로다 — 바뀐 것은
    묶을 기회를 주는 자리뿐. 종전엔 탐지가 **성공**하면 엔트리가 방언 없이 저장되고 곧바로
    ``No dialect for model`` 이라, README 대로 설치한 첫 ``run`` 이 전부 여기서 멈췄다.
    비대화식(보드·파이프·``AGENT_CLI_NO_INPUT``)·``quiet``(web — 탐지 실패 질문과 같은
    규칙)는 묻지 않는다. ``--dialect`` 를 준 실행은 이 길에 오지 않는다.

    답을 쓸 수 없는 질문은 하지 않는다: 그 엔트리가 사용자 파일에 없으면(패키지 기본 표에만
    있거나 탐지 결과 저장이 실패) 묻기 **전에** 종전 오류 2. ``"dialect": ""``·``null`` 은
    "묶이지 않음" 이라 묻고 채운다. 판정·쓰기는 `config.bind_user_dialect` 한 곳.

    끝나는 말은 원인을 말한다 (v10.194.0): 서버가 키를 거절했으면(``listing.denied`` —
    부트의 `verify_model` 이 받은 답) 탐지가 실패한 까닭이 그것이라 방언 대신 키를 말한다.
    주소는 호스트만 — 토큰을 주소에 싣는 게이트웨이가 있다."""
    from agent_cli.config import bind_user_dialect, models_path_label
    from agent_cli.model_check import is_interactive

    def _fail():
        console.print(
            f"Authentication failed at {endpoint_host(base_url)} ({listing.reason}) — "
            "check the API key for this server."
            if listing is not None and listing.denied
            else unbound.args[0],
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        return typer.Exit(2)

    if quiet or not is_interactive() or not bind_user_dialect(model):
        raise _fail() from unbound
    console.print(
        f"\nModel '{model}' has no dialect bound in {models_path_label()}.",
        style=C["accent"],
        markup=False,
        highlight=False,
        soft_wrap=True,
    )
    try:
        name = _ask_dialect(get_renderer())
    except EOFError:
        console.print()
        raise _fail() from unbound
    except KeyboardInterrupt:
        console.print()
        raise typer.Exit(130) from None
    if not bind_user_dialect(model, name):
        # 물은 뒤의 쓰기 실패(디스크·권한) — 이번 런만의 바인딩은 만들지 않는다
        # (``--dialect`` 는 프로세스 전체 강제라 뜻이 다르다).
        console.print(
            f'Could not save the dialect to {models_path_label()}. Set "dialect" '
            f"on the '{model}' entry there, or pass --dialect {name}.",
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(2)
    console.print(
        f"Saved dialect '{name}' to {models_path_label()}",
        style=C["muted"],
        markup=False,
        highlight=False,
        soft_wrap=True,
    )
    return _resolve_dialect(model)


def _bootstrap_provider(
    provider,
    model,
    base_url,
    api_key,
    dialect: str | None,
    *,
    quiet: bool = False,
    explicit_model: bool = False,
    endpoint: str | None = None,
    recorded_endpoint: str | None = None,
):
    """서버 고르기 → provider 셋업 → dialect 해석 fail-fast → 세션의 `ModelBinding` 하나.

    ``endpoint`` 는 ``--endpoint``, ``recorded_endpoint`` 는 되살리는 세션의 기록 —
    고른 서버 이름은 바인딩의 ``endpoint`` 로 돌아온다(호출자가 세션에 기록).

    dialect 해석 체인 (v10.3.0): 명시 ``--dialect`` (프로세스 전체 강제)
    > models.json 모델 바인딩. 둘 다 없거나 unknown 이름이면 세션 생성
    전에 fail-fast (D2) — 기본값 없음, 사용자가 모델에 방언을 묶는다.
    """
    (
        llm_provider,
        capabilities,
        resolved_model,
        resolved_url,
        credentials,
        name,
        endpoint_name,
    ) = _setup_provider(
        provider,
        model,
        base_url,
        api_key,
        quiet=quiet,
        explicit=explicit_model,
        endpoint=endpoint,
        recorded_endpoint=recorded_endpoint,
    )
    _set_dialect_override(dialect)
    try:
        dialect_plugin = _resolve_dialect(resolved_model)
    except _DialectUnbound as exc:
        dialect_plugin = _bind_dialect_or_exit(
            resolved_model,
            exc,
            base_url=resolved_url,
            listing=known_listing(resolved_url, name),
            quiet=quiet,
        )
    except KeyError as exc:
        console.print(
            str(exc.args[0] if exc.args else exc),
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(2) from exc
    if getattr(dialect_plugin, "server_parsed", False) and name != "openai":
        # v10.2.0: native_fc 는 OpenAI 호환 `tools`/`tool_calls` 만 안다 (NATIVE.md N4)
        console.print(
            f"dialect '{dialect_plugin.name}' needs an OpenAI-compatible "
            f"provider (tools/tool_calls); provider is '{name}'.",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(2)
    from agent_cli.providers.binding import ModelBinding

    # 세션이 드는 모델 하나 (v10.43.0) — 루프·ctx·팀원·web 은 이 객체를 참조만
    # 한다. 한도는 모델의 창 하나다(v10.185.0).
    return ModelBinding(
        provider=llm_provider,
        provider_name=name,
        base_url=resolved_url,
        credentials=credentials,
        model=resolved_model,
        capabilities=capabilities,
        dialect=dialect_plugin,
        endpoint=endpoint_name or "",
    )


def _apply_title(session, title: str) -> None:
    """``--title`` 을 세션에 (v10.71.0). 빈 값은 저장된 제목을 그대로 둔다 — resume 이
    제목을 잃지 않게. 보드는 spawn 마다 글의 topic 을 넘기므로 고친 제목이 다음
    재시작에 들어온다."""
    t = (title or "").strip()
    if t:
        session.title = t


def _load_resume_session(resume_id: str):
    """``--resume <id>`` 공용 경로: unknown ID 는 provider 핸드셰이크 전에
    fail-fast, 성공 시 SessionMeta 반환 + 배너. run/web 동형."""
    from agent_cli.session.store import load_session

    session = load_session(resume_id)
    if session is None:
        console.print(
            f"Session '{resume_id}' not found.",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(2)
    _claim_session(session)
    console.print(
        f"Resuming session {resume_id}",
        style=C["accent"],
        markup=False,
        highlight=False,
    )
    return session


def _claim_session(session) -> None:
    """한 세션 = 한 프로세스 (docs/schedule/DESIGN.md §4.3). 다른 프로세스가
    이미 연 세션이면 여기서 끝낸다 — 둘이 같은 history 에 쓰고 같은 예약을
    발화하는 것을 기동 시점에 막는다."""
    from agent_cli.session.lock import SessionBusy, claim_session
    from agent_cli.session.store import get_session_dir

    try:
        claim_session(get_session_dir(session))
    except SessionBusy as e:
        console.print(f"{e}.", style=C["error"], markup=False, highlight=False)
        raise typer.Exit(code=1) from None


def _build_context(session, binding, *, resume: bool = False):
    """세션 + 모델 바인딩으로 ContextManager 조립 (run/web 단일 경로). 방언과
    토큰 예산은 바인딩에서 매번 읽는다. 노브(압축 비율·무진전 한도·사고·문법)는
    여기서 받지 않는다 — 소유자들이 전부 선 뒤 `knobs.apply_all` 이 CLI > env >
    기본값으로 적용한다 (v10.43.0)."""
    from agent_cli.paths import scratch_dir
    from agent_cli.session.store import get_session_dir

    # 모델이 쓰는 임시 디렉토리는 세션과 함께 생긴다 (v10.90.0) — 프롬프트가 가리키는
    # 곳이 실제로 있어야 첫 쓰기가 실패하지 않는다.
    scratch_dir().mkdir(parents=True, exist_ok=True)
    return ContextManager(get_session_dir(session), binding=binding, resume=resume)


def _boot_model(knob_args) -> str | None:
    """부팅 모델: 노브 `model` 의 CLI > env; 없으면 None(config `default_model` →
    프로바이더 기본)."""
    from agent_cli.knobs import KNOB_BY_NAME

    return KNOB_BY_NAME["model"].resolve((knob_args or {}).get("model"))


def _note_missing_mcp_tools(knob_args) -> None:
    """끄라고 적은 MCP 도구가 붙은 서버에 없으면 한 줄로 알린다 — 막지는 않는다(`knobs.List`). MCP 연결 뒤에 부른다."""
    from agent_cli.knobs import KNOB_BY_NAME
    from agent_cli.tools import TOOLS

    knob = KNOB_BY_NAME["tools_off"]
    for name in knob.resolve((knob_args or {}).get(knob.name)).split(","):
        if name and name not in TOOLS:
            console.print(
                f"`{name}` is in {knob.flag}, but no connected MCP server has it.",
                style=C["warn"],
                markup=False,
                highlight=False,
                soft_wrap=True,
            )


def _dialect_help() -> str:
    """``--dialect`` 도움말 (run·web) — 선택지 설명은 방언 스펙의 ``summary`` 에서
    (v10.127.0; 종전엔 넷을 손으로 적어 native_fc 가 빠져 있었다)."""
    from agent_cli.dialects import summaries

    choices = "; ".join(f"{name}: {text}" for name, text in summaries())
    return (
        "Dialect (tool-call wire shape) name — forces it for the whole session (main "
        "and every sub-agent). Unset: each agent uses its model's models.json "
        "'dialect' binding — `run` in a terminal asks for a missing one and saves "
        f"it; otherwise an unbound model is an error. Registered: {choices}."
    )


_DIALECT_HELP = _dialect_help()


def _answers_before_boot(query: str, *, resume: bool) -> bool:
    """``run`` 의 부트 전 명령 (v10.127.1) — 답했으면 True(종료 코드 0).

    ``/help`` 는 늘(세션에 기대는 것이 없다). 목록(``/skills``·``@agents``·``@``)은
    ``--resume`` 이 없을 때만 — 이어 가는 세션에선 살아난 상주 에이전트가 목록에
    들어가야 하므로 종전 경로(펌프 라우팅)로 간다. ``@<name>`` 처럼 이름을 단 것은
    여기서 다루지 않는다(상주 상태·spawn 은 부트 뒤의 일)."""
    head = query.split(maxsplit=1)[0] if query.strip() else ""
    if head == "/help":
        from agent_cli.command_table import RUN, help_text

        console.print(help_text(RUN), markup=False, highlight=False, soft_wrap=True)
        return True
    if resume:
        return False
    out = _ConsoleDispatchOutput()
    if head == "/skills":
        from agent_cli.skills import load_skills

        out.list_skills(load_skills())
        return True
    if head in ("@", "@agents"):
        out.list_agents(_collect_agents())
        return True
    return False


#: `run --image` (v10.59.0) — 모듈 단일체: 가변 타입(list) 인자 기본값의 함수
#: 호출을 ruff B008 이 막는다(다른 옵션은 불변 타입이라 통과).
_TITLE_OPTION = typer.Option(
    "",
    "--title",
    help="Room title — shown in the web header and browser tab, the "
    "startup banner and web.json; saved in the session so --resume keeps it "
    "(giving --title again replaces it). agent-board passes the post's topic.",
)
_ENDPOINT_OPTION = typer.Option(
    None,
    "--endpoint",
    help="Model server to use — a name saved in ~/.agent-cli/config.json (list them "
    "with 'agent-cli endpoints'). Default: AGENT_CLI_ENDPOINT, then the server "
    "recorded in the resumed session, then the selected server. --provider, "
    "--base-url and --api-key still override single fields.",
)
_IMAGE_OPTION = typer.Option(
    None,
    "--image",
    help="Attach an image to QUERY (PNG/JPEG/GIF/WebP, repeatable). Files outside the "
    "workspace are copied to .agent-cli/tmp/uploads/. Fails immediately when the "
    "model cannot view images (models.json supports_vision / probe).",
)
_ALLOWED_HOST_OPTION = typer.Option(
    None,
    "--allowed-host",
    help="Accept requests whose Host header names this host (repeatable). "
    "IP addresses, localhost and this machine's name (and its .local form) "
    "are always accepted; any other name is refused with 403 — a guard "
    "against DNS rebinding. Give the name the browser uses, e.g. a "
    "gateway's name.",
)
# run·web 이 같은 글을 쓴다 — 화면에는 아무것도 보이지 않고 세션 폴더에 기록한다
_VERBOSE_HELP = "Record raw LLM responses to verbose.jsonl in the session folder."
_RECORD_TURNS_HELP = (
    "Append per-turn observability data to {session_dir}/turns.jsonl (recovery "
    "analysis; structural metadata only, no prompts/responses)"
)
_VIDEO_OPTION = typer.Option(
    None,
    "--video",
    help="Attach a video to QUERY (MP4/MOV/WebM/MKV, repeatable), sent as is. Files "
    "outside the workspace are copied to .agent-cli/tmp/uploads/. Fails immediately "
    "when the model takes no video input (models.json video_input).",
)


@app.command()
@knob_options
def run(
    query: str = typer.Argument(..., help="Task to execute"),
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help="LLM provider: openai | anthropic (default: openai)",
    ),
    base_url: str | None = typer.Option(
        None,
        "--base-url",
        help="API base URL (uses provider default if not specified)",
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        help="API key (auto-detects from environment if not specified)",
    ),
    max_turns: int = typer.Option(
        0,
        "--max-turns",
        "-n",
        help="Maximum iterations (0 = unlimited)",
    ),
    max_depth: int = typer.Option(
        2,
        "--max-depth",
        help="Maximum subagent nesting depth",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=_VERBOSE_HELP),
    style: str | None = typer.Option(
        None,
        "--style",
        help="Renderer style: minimal (default) or custom renderer name",
    ),
    record_turns: bool = typer.Option(
        True, "--record-turns/--no-record-turns", help=_RECORD_TURNS_HELP
    ),
    dialect: str | None = typer.Option(
        None,
        "--dialect",
        help=_DIALECT_HELP,
    ),
    resume: str = typer.Option(
        "",
        "--resume",
        help="Continue a previous session by ID — loads the same on-disk session as web "
        "and injects QUERY as a follow-up request on the restored context.",
    ),
    result_file: str = typer.Option(
        "",
        "--result-file",
        help="Write the final answer (raw) to this path — machine-readable, without renderer "
        "decoration (scripting, headless automation). On failure or no answer the "
        "file is not created; use the exit code (0 answered, 1 failed or no answer).",
    ),
    image: list[str] | None = _IMAGE_OPTION,
    video: list[str] | None = _VIDEO_OPTION,
    title: str = _TITLE_OPTION,
    endpoint: str | None = _ENDPOINT_OPTION,
    knob_args: dict | None = None,  # `@knob_options` 가 채운다 (v10.43.0)
):
    """Execute a task in single-shot mode. The agent uses tools (read_file, shell, etc.) to complete the task and returns the result.

    Exit status: 0 the run succeeded, 1 it failed (LLM error, max turns, failed skill, unknown command), 2 configuration or usage error, 130 interrupted. "/sh <cmd>" exits with the command's own status (124 on timeout).
    """
    _apply_style(style)
    # 그림들 다음 영상들 — 두 플래그 사이의 순서는 typer 가 넘기지 않는다
    query_media = _stage_query_media(image, "image", "--image") + _stage_query_media(
        video, "video", "--video"
    )
    if is_blank_words(query, query_media):
        # 글도 이미지도 없는 질의는 말이 아니다 — 세션을 만들기 전에 끝낸다(main 앞의 문 `MainInput.enqueue` 와 같은 판정)
        console.print("query is empty", style=C["error"], markup=False)
        raise typer.Exit(2)
    # /sh prefix: Run shell command directly without LLM
    if query.startswith("/sh ") or query == "/sh":
        cmd = query[3:].strip()
        if not cmd:
            console.print(f"[{C['error']}]No command to execute.[/]")
            raise typer.Exit(2)
        raise typer.Exit(_run_shell_inline(cmd))

    # 목록 명령은 부트 전에 답한다 (v10.127.1) — provider·서버·세션이 필요 없다
    # (종전엔 부트와 세션 생성을 거쳐 `sessions` 에 빈 세션을 남겼다).
    if _answers_before_boot(query, resume=bool(resume)):
        raise typer.Exit(0)

    # C4: run/web 공용 부트스트랩 — provider 6-튜플 + dialect fail-fast +
    # 예산 폴백(70% 통일 공식). resume pre-check 는 핸드셰이크보다 먼저
    # (unknown ID fail-fast).
    session_resumed = _load_resume_session(resume) if resume else None
    binding = _bootstrap_provider(
        provider,
        _boot_model(knob_args),
        base_url,
        api_key,
        dialect,
        explicit_model="model" in (knob_args or {}),
        endpoint=endpoint,
        recorded_endpoint=session_resumed.endpoint if session_resumed else None,
    )
    if image:
        _require_vision(binding)
    if video:
        _require_video(binding)

    # MCP servers
    mcp_manager, mcp_tools = _setup_mcp()
    if mcp_tools:
        from agent_cli.tools import TOOLS

        TOOLS.update(mcp_tools)
    _note_missing_mcp_tools(knob_args)

    from agent_cli.session.store import create_session, save_meta

    session = session_resumed if session_resumed is not None else create_session()
    _apply_title(session, title)
    _apply_endpoint(session, binding.endpoint)
    _claim_session(session)
    save_meta(session)
    if session.title:
        console.print(f"  Title:   {session.title}", markup=False, highlight=False)
    if session.endpoint:
        console.print(f"  Server:  {session.endpoint}", markup=False, highlight=False)
    ctx = _build_context(session, binding, resume=session_resumed is not None)

    from agent_cli.main_input import MainInput
    from agent_cli.pump import QuietPolicy
    from agent_cli.runtime import (
        SessionSpec,
        build_session_owners,
        build_session_stores,
        wire_session,
    )

    # main 앞 사람의 말(과 그 창구)은 저장소보다 먼저 선다 — 예약의 발화 자리를 저장소를 만드는 자리에서
    # 묶는다(web 은 서버가 이미 들고 있다, v10.130.5).
    main_input = MainInput(is_command=run_input_is_command)
    spec = SessionSpec.for_session(
        binding=binding,
        session=session,
        ctx=ctx,
        mcp_manager=mcp_manager,
        knob_args=knob_args,
        max_turns=max_turns,
        max_depth=max_depth,
        verbose=verbose,
        record_turns=record_turns,
    )
    # 종료 시퀀스는 아래 finally 하나로 수렴 (teardown 단일화 — 리뷰 §4.1). 조립도
    # try 안이다(v10.131.0): 저장소·레지스트리·감사자를 만들다 죽어도 MCP 해제·세션
    # 마감이 돈다. ``warn_stuck`` 은 메인 펌프 경로에서만 켠다 (종전 표면 보존).
    stores = owners = None
    warn_stuck = False
    exit_code = 1  # 펌프가 판정을 못 내고 끝나는 길은 없다 — 그래도 "답 없음"
    # SIGTERM (v10.134.1, `terminate`) — 세션 조립 뒤부터 받는다. 받으면 메인 스레드가 풀려
    # 아래 finally 의 같은 정리로 가고, 정리가 끝나면 신호 15 로 죽는다.
    sigterm = SigTerm()
    try:
        # 세션 펌프 (v10.33.0, docs/pump/DESIGN.md): web 과 같은 루프 —
        # 초기 질의를 main 앞 사람의 말로 넣고, 예약 발화도 같은 자리로, 에이전트 회신은
        # 같은 main 상자의 메일로 들어온다. ``/skill``·``@agent``
        # 는 펌프 안의 라우팅(_ConsoleSurface.route)이 web 의 route_one 과
        # 같은 공용 입구(try_dispatch_agent_or_skill)로 처리한다. 정지 =
        # 사람의 말·에이전트·모니터·예약 전부 조용(QuietPolicy).
        # monitor·schedule 은 native — 시간을 재는 것도 발화도 이 프로세스 안에서
        # 일어난다. board 도 env 도 없이 항상 조립된다.
        stores = build_session_stores(spec, main_input=main_input)
        owners = build_session_owners(spec, stores, renderer=get_renderer())
        surface = _ConsoleSurface(
            result_file=result_file,
            jobs=stores.jobs,  # 질의가 작업을 남기고 끝나면 깨우기 답도 결과 파일에
            # 결과는 표면이 판정한다 — 종료 코드·결과 파일 한 곳 (v10.124.0)
            dispatch=_command_dispatch(
                spec,
                owners,
                lambda: _ConsoleDispatchOutput(report=surface.routed),
                graceful_interrupt=_ConsoleSurface.graceful_interrupt,
            ),
        )
        policy = QuietPolicy(
            main_input=main_input,
            agent_registry=owners.agent_registry,
            monitors=stores.monitors,
            schedules=stores.schedules,
            harness=owners.auditor,
            jobs=stores.jobs,
            on_wait=lambda kind: console.print(
                f"[{C['muted']}]"
                + (
                    _jobs_wait_notice(stores.jobs)
                    if kind == "jobs"
                    else _monitor_wait_notice(stores.monitors)
                    if kind == "monitors"
                    else _HARNESS_WAIT_NOTICE
                    if kind == "harness"
                    else _questions_wait_notice(owners.agent_registry)
                    if kind == "questions"
                    else _schedule_wait_notice(stores.schedules)
                )
                + "[/]"
            ),
        )
        wired = wire_session(
            spec,
            stores,
            owners,
            surface=surface,
            policy=policy,
            on_mail_notice=_agent_mail_notice,
            # 대기 중에 친 명령(`/stop` 등)은 그 자리에서 라우팅한다
            on_wait_input=_terminal_steer_input(main_input, surface),
            # 한가한 동안에도 친 줄을 읽는다 — main 이 결과를 낸 뒤에도 `/answer`·새 말을 받는다(6c)
            on_idle_input=lambda t: read_terminal_line(main_input, t),
        )

        agent_registry = owners.agent_registry
        if wired.revived:
            console.print(
                f"[{C['muted']}]🤝 {wired.revived} resident agent(s) revived[/]"
            )
        if _auditor_boot_line(owners.auditor):
            console.print(f"[{C['muted']}]{_auditor_boot_line(owners.auditor)}[/]")
        if wired.auto:
            console.print(
                f"[{C['muted']}]🤝 {wired.auto} auto-spawn specialist(s) now resident[/]"
            )
        _mon_notice = _previous_monitors_notice(spec.session_dir)
        if _mon_notice:
            console.print(_mon_notice, style=C["muted"], markup=False, highlight=False)
        _sched_notice = _missed_schedules_notice(stores.schedules)
        if _sched_notice:
            console.print(
                _sched_notice, style=C["muted"], markup=False, highlight=False
            )

        for ref in query_media:
            console.print(
                media_echo_line(ref),
                style=C["muted"],
                markup=False,
                highlight=False,
                soft_wrap=True,
            )
        surface.query_id = main_input.enqueue(None, query, media=query_media)["id"]
        warn_stuck = True
        # SIGTERM 은 main 상자를 닫는다(6d-3 — 웹의 닫기와 같은 길): main 이 멈추면 펌프가 돌아온다. 시한 안에 멈추지
        # 않으면 안전망이 `Terminated` 로 푼다
        prev_term = sigterm.install_close(main_input.close)
        # 멈출 것이 없는 Ctrl+C 도 닫는다 — 사람이 끝냈다는 표시가 130 을 정한다. 창 밖 Ctrl+C 의 안전망은 예외
        closed_by_ctrl_c = threading.Event()

        def close_for_ctrl_c() -> None:
            closed_by_ctrl_c.set()
            main_input.close()

        prev_int = _install_ctrl_c(surface, agent_registry, close_for_ctrl_c)
        interrupted = False
        try:
            wired.pump.run()
            exit_code = surface.exit_code
            interrupted = closed_by_ctrl_c.is_set()
        except KeyboardInterrupt:
            interrupted = True
        except Terminated:
            pass  # 안전망 — 아래에서 정리한다
        finally:
            sigterm.cancel_safety_net()
            signal.signal(signal.SIGINT, prev_int)
            if sigterm.received:
                SigTerm.default()  # 정리 중 두 번째 SIGTERM 은 즉시 죽음
                console.print(f"\n[{C['accent']}]⚡ Terminated — cleaning up.[/]")
            else:
                SigTerm.restore(
                    prev_term
                )  # 정상·Ctrl-C 경로의 정리는 종전 처리기 그대로
        if interrupted:
            console.print(f"\n[{C['accent']}]⚡ Interrupted.[/]")
            exit_code = 130
    finally:
        _finalize_run(
            spec, stores, owners, warn_stuck=warn_stuck, deadline=sigterm.deadline()
        )
    if sigterm.received:
        SigTerm.die()  # 정리가 끝났다 — 부모는 신호 15 로 본다(종전과 같은 종료 상태)
    # 정리가 끝난 **뒤에** 판정으로 끝낸다 (v10.124.0) — 0 답 · 1 실패/무답 · 130 중단.
    # 잡히지 않은 예외는 여기 오지 않고 전파된다(typer 가 1).
    raise typer.Exit(exit_code)


def wait_for_main_to_stop(worker: threading.Thread, deadline: float | None) -> None:
    """웹 방을 닫을 때 main(``agent-loop`` 스레드)이 멈추기를 기다린다 — 상한 `terminate.CLOSE_WAIT_S`, SIGTERM 의 시한이
    있으면 그 안에서(`wait_left`). 정리(`close_session`)는 이 뒤에 돈다. 기다리는 도중 Ctrl+C 를 한 번 더 누르면
    기다림만 그만둔다 — 정리·세션 저장은 부르는 쪽이 그대로 한다."""
    try:
        worker.join(timeout=wait_left(deadline, CLOSE_WAIT_S))
    except KeyboardInterrupt:
        pass


def web_instance_is_active(
    renderer,
    server,
    agent_registry,
    monitors=None,
    schedules=None,
    harness=None,
    jobs=None,
) -> bool:
    """idle self-reap 의 활동 술어 (--idle-timeout, v7.10.0 에이전트 가드).

    True 조건: 라이브 뷰어 존재 ∨ main worker busy ∨ 상주 에이전트 활동
    (working / 미처리 inbox — main 유휴여도 백그라운드 작업 소실 방지)
    ∨ 열린 사람 질문 ∨ main 앞 깨우는 봉투(사람의 말·깨우는 메일) ∨ **살아 있는 모니터**
    ∨ **켜진 예약** (v10.12.0 — 예약이 있으면 "유지" 처럼 꺼지지 않는다).
    ``agent_registry`` 는 web() 의 worker 부트스트랩이 늦게 채우는 nonlocal
    이라 None 허용. 세션 판정은 run 과 같은 하나(`runtime.session_has_live_work` — 열린 사람 질문도 거기 있다, 6c),
    웹만의 항은 접속한 뷰어·바쁜 main 워커다.

    ``monitors`` (v9.11.0): 설계 초판은 "web 은 무한 대기라 수명 문제는 run
    에만 해당"이라고 봤는데 **틀렸다** — board 가 띄운 인스턴스는 뷰어가 없으면
    여기서 자기를 거두고, 그러면 살아 있는 모니터가 조용히 죽는다. run 펌프의
    수명 정책(`pump.QuietPolicy`)과 같은 술어(`runtime.session_has_live_work`)를
    본다."""
    from agent_cli.runtime import session_has_live_work

    return bool(
        renderer.hub.has_live_connections()
        or renderer.worker_is_busy()
        or session_has_live_work(
            post=server.main_input.post,
            agent_registry=agent_registry,
            monitors=monitors,
            schedules=schedules,
            harness=harness,
            jobs=jobs,
        )
    )


def _jobs_wait_notice(jobs) -> str:
    """`run` 이 돌고 있는 백그라운드 작업 때문에 끝나지 않고 기다릴 때의 한 줄 (v10.47.0)."""
    live = jobs.running()
    names = ", ".join(f"#{j.id} pid {j.pid}" for j in live)
    return (
        f"🧵 Waiting on {len(live)} background job(s) ({names}). The run continues on their notice; "
        f"Ctrl-C quits."
    )


def _monitor_wait_notice(monitors) -> str:
    """`run` 이 살아 있는 모니터 때문에 끝나지 않고 기다릴 때의 한 줄 (v10.34.0)
    — 예약 대기는 알리면서 모니터 대기는 조용하던 비대칭의 수리. 모니터는
    deadline 이 유계라 그 시각을 적는다."""
    live = monitors.list_all()
    latest = max((m.deadline_at for m in live), default=time.time())
    when = time.strftime("%m-%d %H:%M", time.localtime(latest))
    return (
        f"🔔 Waiting on {len(live)} monitor(s) — latest expiry {when}. "
        f"The run continues when a report arrives; Ctrl-C quits."
    )


def _schedule_wait_notice(schedules) -> str:
    """`run` 이 예약 때문에 끝나지 않고 기다릴 때의 한 줄."""
    n = sum(1 for s in schedules.list_all() if s.enabled)
    nxt = schedules.next_wake()
    when = nxt.strftime("%m-%d %H:%M") if nxt else "?"
    return f"⏰ {n} schedule(s) pending — next fire {when}. Ctrl-C quits."


def _missed_schedules_notice(schedules) -> str:
    """꺼져 있던 동안 지난 예약을 **실행하지 않고 알린다** (자동 실행 없음 —
    docs/schedule/DESIGN.md §6.5). `run` 에는 물을 화면이 없어 알리기만 한다."""
    schedules.settle()
    rows = [s for s in schedules.list_all() if s.missed_at]
    if not rows:
        return ""
    listing = "\n".join(f"  {s.label or s.cron} — {s.missed_at} ({s.id})" for s in rows)
    return (
        f"⏰ {len(rows)} missed schedule(s) were not run — choose Run now / Skip "
        f"in the web UI:\n{listing}"
    )


def _previous_monitors_notice(session_dir) -> str:
    """이전 세션의 모니터를 **복원하지 않고 알린다** (docs/monitor/DESIGN.md §8).

    부활을 자른 이유는 `monitor.registry.describe_previous` docstring 에 —
    요약하면 커서가 낡아 되감아도 건너뛰어도 틀리고, `monitors.json` 이
    워크스페이스 안이라 승인받지 않은 명령이 되살아날 수 있다.
    """
    if session_dir is None:
        return ""
    from agent_cli.monitor.registry import describe_previous

    rows = describe_previous(session_dir)
    if not rows:
        return ""
    listing = "\n".join(f"  {r}" for r in rows)
    return (
        f"🔔 {len(rows)} monitor(s) from the previous session were not restored — "
        f"register them again if needed:\n{listing}"
    )


_HARNESS_WAIT_NOTICE = "🔎 Waiting for the audit to finish — its result goes to main, and the process exits when that run ends"


def _questions_wait_notice(registry) -> str:
    """`run` 이 열린 사람 질문 때문에 끝나지 않고 기다릴 때의 한 줄(6c) — 번호·답하는 법·끝내는 법."""
    ids = ", ".join(q.id for q in registry.open_human_questions())
    return f"❓ Waiting for your answer to {ids} — type /answer <q-N> <text> or /close <q-N>, or press Ctrl-C to quit."


def _auditor_boot_line(auditor) -> str:
    """감사자 부팅 상태 한 줄 — run 콘솔·web 상태 공용. 켜져 있을 때만 알린다
    (기본 꺼짐; web 은 🔎 칩으로 세션 도중 켜고 끈다). 빈 문자열 = 알릴 것 없음."""
    if auditor is None or not auditor.enabled:
        return ""
    return "🔎 Session auditor on (--auditor · AGENT_CLI_AUDITOR · 🔎 chip) — every user run is audited from its own records"


def _announce_agent_boot(renderer, revived: int, auto: int, *, auditor=None) -> None:
    """web 부트스트랩의 teammate 재생성/auto-spawn/감사자 알림.

    v4.60.1 사고의 재발 방지 지점: 인라인 status() 오호출(시그니처)이
    worker 스레드를 부트에서 죽여 "큐만 쌓이고 소비 안 됨"으로 보였다 —
    실렌더러(Web/Minimal)로 단위 테스트되는 헬퍼로 추출.
    """
    if revived:
        renderer.status("running", f"🤝 {revived} resident agent(s) revived")
    if auto:
        renderer.status("running", f"🤝 {auto} auto-spawn specialist(s) now resident")
    if _auditor_boot_line(auditor):
        renderer.status("running", _auditor_boot_line(auditor))


def _install_ctrl_c(surface, agent_registry, close):
    """run 의 Ctrl+C 처리기를 건다 (v10.142.0, `agent_cli.ctrl_c`) — 한 번 = main 의 런만, 2초 안에 두 번 =
    전부. 멈출 것이 없으면 ``close()``(6d-3). 종전 처리기를 돌려준다(``finally`` 가 되돌린다)."""
    from agent_cli.ctrl_c import CtrlCPresses, stop_for_ctrl_c

    presses = CtrlCPresses()

    def say(text: str) -> None:
        console.print(f"\n  {text}", style=C["accent"], markup=False, highlight=False)

    def on_sigint(signum, frame):
        stop_for_ctrl_c(
            presses.press(),
            main_stop=surface.bound_stop(),
            registry=agent_registry,
            say=say,
            close=close,
        )

    return signal.signal(signal.SIGINT, on_sigint)


def _terminal_steer_input(main_input, surface):
    """run: 제자리 대기를 깨울 사람 입력 (v10.141.0, docs/agent-engine/DESIGN.md §6) —
    ``(timeout) -> bool``. main 앞에 이미 온 사람의 말(예약 발화 등)은 웹과 같은 규칙(`wait_for_human_words`)으로
    보고, 터미널이면 그 사이 친 한 줄을 같은 판정으로: 명령이 아니면 main 앞에 넣고 참(꺼내는 것은 다음 턴 경계의
    흡수다). 터미널이 아니면 줄 선 말만 본다.

    친 줄은 `read_terminal_line` 하나로 읽는다 — 다른 스레드가 읽고 있으면 이번엔 읽지 않는다, 표준입력이 터미널이
    아니면 줄 선 말만 본다.

    친 줄도 main 앞에 넣는다(들어오는 문 하나 — 명령인가는 거기서 판정한다). 명령(``/stop agt-3`` 등)은 줄 선 것이든
    친 것이든 그 자리에서 ``surface.route`` 하고
    기다림을 깨우지 않는다 — 깨우면 main 이 "사용자가 썼다" 로 깨어 그 말이 없는 관찰을 읽는다(명령은 흡수 때
    소비된다). 멈춘 에이전트의 회신이 따로 깨운다 (v10.148.0: 줄 선 명령도 — 종전엔 친 줄만)."""
    from agent_cli.runtime import wait_for_human_words

    queued = wait_for_human_words(main_input, surface)

    def wait(timeout: float) -> bool:
        if queued(0):
            return True
        took = read_terminal_line(main_input, timeout)
        if took is None:
            return queued(timeout)
        return queued(0) if took else False

    return wait


def read_terminal_line(main_input, timeout: float) -> bool | None:
    """터미널에서 친 한 줄을 main 앞에 넣는다 — 넣었으면 True, 시한 안에 줄이 없거나 넣지 않았으면 False, 읽지
    않았으면 None(6c). 세션 동안 표준입력을 읽는 곳은 여기 하나다.

    읽지 않는 때: 표준입력이 터미널이 아니다("친 줄을 읽을 수 있나" 의 판정은 여기 하나 — 파이프·하니스) · 이 프로세스가 그
    터미널의 전경이 아니다(`osdep.in_terminal_foreground` — 뒤에서 도는 `run`, v10.177.23) · 다른 스레드가
    지금 읽고 있다 — 같은 잠금(`interactive_lock`)을 못 잡으면 읽지 않는다(한 줄은 한 스레드만 읽는다) · 표준입력을 고를
    수 없다. 확인 명령(`/approve`·`/allow`·`/deny`)은 넣지 않고 이 자리에서 답이 된다(6d — 기다리는 호출이 막혀 있다).
    그 밖에 넣은 줄은 들어오는 문(`MainInput.enqueue`)이 명령인가를 판정한다 — 명령이 아닌 말은 언제나 main 의
    요청이다(열린 질문·확인의 답으로 짐작하지 않는다). 부르는 자리: main 의 제자리 대기(`_terminal_steer_input`),
    `run` 이 한가한 동안(`pump.MainActor.take`), 스킬의 대기, 확인을 기다리는 호출(`ConfirmsMixin.ask_confirm`)."""
    if (
        not sys.stdin.isatty()
        or not osdep.in_terminal_foreground()
        or not interactive_lock.acquire(blocking=False)
    ):
        return None
    try:
        try:
            ready = osdep.stdin_ready(timeout)
        except (OSError, ValueError):
            return None
        if not ready:
            return False
        text = sys.stdin.readline().strip()
    finally:
        interactive_lock.release()
    if is_blank_words(text):
        return False
    if command_kind(text) == "confirm":
        # 확인의 답은 들어오는 문에서 바로 — 기다리는 호출이 막혀 있어 줄 세우지 않는다(main 의 차례를 기다리지 않는다)
        _ConsoleDispatchOutput().agent_dispatch_result(
            *answer_confirm_command(text, get_agent_registry(), "user")
        )
        return False
    main_input.enqueue(None, text)
    return True


def _agent_mail_notice(reply: dict, busy: bool) -> None:
    """CLI: main 앞으로 메일이 왔다 (v10.51.0).

    web 이 입력창 위 대기열로 하는 일의 CLI 판 — 터미널은 찍은 줄을 지울 수
    없어서 **main 이 바쁠 때만** 한 줄 찍는다. 유휴면 곧 깨우기 런이 열려
    관찰 줄이 바로 나오므로 따로 알릴 것이 없다. 줄의 글은 곧 들어갈 관찰의
    머리줄(``mail_queue_item``)이라, 종류마다 문구를 손으로 짓지 않는다
    (종전엔 사망 통지가 기본 문구 "회신 도착" 으로 떨어졌다). v10.77.0: 에이전트가
    main 에게 묻는 질문 메일은 없어졌다(질문은 사람에게만)."""
    from agent_cli.render import get_renderer
    from agent_cli.subagent.agent_mail import mail_queue_item

    if not busy:
        return
    kind = reply.get("kind", "reply")
    re_id = str(reply.get("re") or "")
    if re_id:
        # main 이 보낸 요청의 회신 (v10.141.0, 설계 §6) — 제자리 대기 중이면 곧바로 깬다
        body = " ".join(str(reply.get("output") or "").split())[:100]
        if reply.get("mark"):
            body = str(
                reply["mark"]
            )  # 멈춘 에이전트의 회신 — 자세한 것은 ■ 줄과 관찰이 말한다 (v10.142.0)
        line = f"↩ reply {re_id} ← {reply.get('key', '')}  {body}"
    else:
        it = mail_queue_item(reply)
        line = f"⏳ Queued · [{it['nickname']}] {it['text']} — delivered to main when this turn ends"
    try:
        get_renderer().agent_mail_hint(key=reply.get("key", ""), kind=kind, text=line)
    except Exception:
        pass  # 알림은 best-effort


def _finalize_run(spec, stores, owners, *, warn_stuck: bool, deadline=None) -> None:
    """Finalize session after run command — 공용 정리(`runtime.close_session` →
    `teardown_session`: 생산자 정지→registry 종료→스피너→MCP 해제→세션 저장 순서를
    한 곳이 소유) + run 표면의 resume 힌트 출력."""
    from agent_cli.runtime import close_session

    close_session(spec, stores, owners, warn_stuck=warn_stuck, deadline=deadline)
    session = spec.session
    if session is None:
        return
    console.print(
        f"[{C['muted']}]Session {session.session_id} saved. "
        f"Resume with: agent-cli run/web --resume {session.session_id}[/]"
    )


@app.command()
def setup():
    """Add or edit a model server (name, provider, connection, default model). Runs automatically when no server is saved."""
    from agent_cli.setup import SetupWizard

    SetupWizard().run()


# ── agent-cli mcp ─────────────────────────────────────────────
# 서브커맨드 그룹 (v9.1.0, docs/mcp-ui 시안). 인자 없이 `agent-cli mcp` 면
# 목록+진단 — setup 처럼 대화형이라 로직은 mcp/wizard.py 가 소유하고 여기는
# 진입점만. 저장 위치는 .agent-cli/mcp.json 하나 (v9.0.0 스코프 정리).
mcp_app = typer.Typer(
    name="mcp",
    help="Register and diagnose MCP servers. Without arguments, connects to every registered server and shows its status.",
    invoke_without_command=True,
    no_args_is_help=False,
    add_completion=False,
    pretty_exceptions_show_locals=False,  # 위 `app` 과 같은 이유 (v10.123.2)
)
app.add_typer(mcp_app, name="mcp")


@mcp_app.callback(invoke_without_command=True)
def mcp_root(
    ctx: typer.Context,
    no_test: bool = typer.Option(
        False,
        "--no-test",
        help="List the config only, without connecting (for slow servers)",
    ),
):
    """List the registered MCP servers and check that each one connects."""
    if ctx.invoked_subcommand is not None:
        return
    from agent_cli.mcp.wizard import McpWizard

    failures = McpWizard().list(test=not no_test)
    raise typer.Exit(code=1 if failures else 0)


@mcp_app.command("add")
def mcp_add():
    """Add a server interactively; it is connected to before it is saved."""
    from agent_cli.mcp.wizard import McpWizard

    raise typer.Exit(code=0 if McpWizard().add() else 1)


@mcp_app.command("test")
def mcp_test(name: str = typer.Argument(..., help="server name")):
    """Connect to one registered server and list its tools."""
    from agent_cli.mcp.wizard import McpWizard

    raise typer.Exit(code=0 if McpWizard().test(name) else 1)


@mcp_app.command("remove")
def mcp_remove(name: str = typer.Argument(..., help="server name")):
    """Remove a server from .agent-cli/mcp.json."""
    from agent_cli.mcp.wizard import McpWizard

    raise typer.Exit(code=0 if McpWizard().remove(name) else 1)


# ── agent-cli wiki ────────────────────────────────────────────
wiki_app = typer.Typer(
    name="wiki",
    help="Look after the wikis in ~/.agent-cli/wikis (see 'agent-cli run --wiki').",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,  # 위 `app` 과 같은 이유 (v10.123.2)
)
app.add_typer(wiki_app, name="wiki")


@wiki_app.command("list")
def wiki_list():
    """List the wikis: pages, notes waiting for the next tidy, last tidy."""
    from rich.table import Table

    from agent_cli import wiki

    found = wiki.names()
    if not found:
        typer.echo(
            "No wikis yet. The first note of 'agent-cli run --wiki <name>' makes one."
        )
        return
    table = Table(show_header=True, header_style=C["accent"], box=None, pad_edge=False)
    for col in ("wiki", "pages", "notes", "last tidy"):
        table.add_column(col)
    for name in found:
        folder = wiki.folder_of(name)
        table.add_row(
            name,
            str(len(wiki.pages(folder))),
            str(len(wiki.notes(folder))),
            wiki.last_tidy(folder) or "never",
        )
    console.print(table)


@wiki_app.command("tidy")
def wiki_tidy(
    name: str = typer.Argument(..., help="wiki name"),
    endpoint: str | None = typer.Option(
        None, "--endpoint", help="Model server for this tidy, by name"
    ),
    model: str | None = typer.Option(None, "--model", "-m", help="Model for this tidy"),
    thinking: str | None = typer.Option(
        None, "--thinking", help="Thinking for this tidy: on | off (default off)"
    ),
):
    """Work the waiting notes into the pages, oldest first, one model run for each.

    The server, model and thinking come from the wiki's wiki.json unless given here
    (--endpoint or --model replaces both the saved server and the saved model); without
    either, the defaults of 'agent-cli run'. Nothing given here is saved. The last line
    printed is the result.

    Each run works on a copy of the wiki. The first note that fails stops the tidy: the
    notes before it are in the pages, it and the rest are kept.

    Exit status: 0 tidied or no notes were waiting, 1 stopped or not started, 2 no such wiki
    or a bad wiki.json"""
    from agent_cli.knobs import KNOB_BY_NAME
    from agent_cli.wiki_tidy import tidy

    if thinking is not None:
        try:
            thinking = KNOB_BY_NAME["thinking"].parse(thinking)
        except ValueError as e:
            raise typer.BadParameter(f"--thinking: {e}") from None
    raise typer.Exit(
        tidy(name, endpoint=endpoint, model=model, thinking=thinking, say=typer.echo)
    )


@wiki_app.command("check")
def wiki_check(
    name: str = typer.Argument(..., help="wiki name"),
    as_json: bool = typer.Option(
        False, "--json", help='One line: {"problems": [...], "notes": [...]}'
    ),
):
    """Check that the index, the pages and the links between them fit, and that the mermaid
    diagrams in the pages can be drawn. No model is used.

    Prints what to fix, then what is only worth knowing, one per line. Nothing is changed.

    Exit status: 0 nothing to fix, 1 something to fix, 2 no such wiki"""
    from agent_cli.wiki_check import check_wiki

    raise typer.Exit(check_wiki(name, as_json, typer.echo))


@wiki_app.command("commit")
def wiki_commit(
    name: str = typer.Argument(..., help="wiki name"),
    message: str = typer.Option(..., "--message", help="Commit message"),
):
    """Commit the pages you wrote or changed yourself. 'wiki tidy' commits its own.

    A wiki is a git repository of its pages and index.md; the first commit makes it. The
    last line printed is the result. To undo a commit, run 'git revert' in the wiki's folder.

    Exit status: 0 committed, no page changed, or git is not installed, 1 not committed (git
    failed, or the wiki is being tidied), 2 no such wiki"""
    from agent_cli.wiki_git import commit_pages

    raise typer.Exit(commit_pages(name, message, typer.echo))


@app.command()
def endpoints():
    """List the saved model servers (name, provider, host; the default is marked).

    Keys and header values are never shown. Add or edit a server with
    'agent-cli setup' or in the board admin."""
    from agent_cli.config import (
        ConfigError,
        config_path,
        default_endpoint_name,
        endpoint_host,
        legacy_config_present,
        list_endpoints,
    )

    try:
        saved = list_endpoints()
        default = default_endpoint_name()
    except ConfigError as e:
        console.print(
            f"Could not read config {e}. Fix or delete the file, "
            "or run 'agent-cli setup'.",
            style=C["error"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(2) from None
    if not saved:
        legacy = (
            " Settings saved before 10.144.0 are not read; setup keeps them as .v1 files."
            if legacy_config_present()
            else ""
        )
        console.print(
            f"No model server is saved in {config_path()}. Run 'agent-cli setup' "
            f"or add one in the board admin.{legacy}",
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        return
    rows = [
        (
            name,
            str(entry.get("provider") or "openai"),
            endpoint_host(str(entry.get("base_url") or "")) or "(no base_url)",
            "(default)" if name == default else "",
        )
        for name, entry in sorted(saved.items())
    ]
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for r in rows:
        line = "  ".join(c.ljust(w) for c, w in zip(r[:3], widths, strict=True))
        console.print(
            f"{line}  {r[3]}".rstrip(), markup=False, highlight=False, soft_wrap=True
        )


@app.command()
def knobs(
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Print the knob table as JSON (for tools like agent-board).",
    ),
):
    """List the session knobs — one table for run flags, env and the web chips."""
    import json

    from agent_cli.knobs import table_spec

    spec = table_spec()
    if as_json:
        typer.echo(json.dumps(spec, ensure_ascii=False, indent=2))
        return
    from rich.table import Table

    table = Table(show_header=True, header_style=C["accent"], box=None, pad_edge=False)
    for col in ("knob", "flag", "env", "kind", "default", "label"):
        table.add_column(col)
    for k in spec:
        # 이름 목록(도구)은 표의 칸에 다 늘어놓지 않는다 — `--json` 과 웹 칩이 보인다
        listed = k["choices"] and not k["choice_groups"]
        choices = "|".join(k["choices"]) if listed else ""
        table.add_row(
            k["name"],
            k["flag"] + (f" / {k['short']}" if k["short"] else ""),
            k["env"],
            k["kind"] + (f" ({choices})" if choices else ""),
            "" if k["default"] is None else str(k["default"]),
            k["ui"]["icon"] + " " + k["label"] if k["ui"]["icon"] else k["label"],
        )
    console.print(table)


@app.command()
def sessions():
    """List this folder's sessions. Use with 'web --resume <id>' to continue."""
    from agent_cli.session.store import list_sessions as _list_sessions

    ws = os.getcwd()
    session_list = _list_sessions()
    # 경로가 든 줄은 마크업으로 읽지 않고(`[x]` 가 든 경로) 80칸에서 끊지 않는다 — 복사해 쓸 수
    # 있도록 (v10.127.6, 1-A·1-B 의 경로 줄과 같은 방식).
    if not session_list:
        console.print(
            f"No sessions found for {ws}",
            style=C["muted"],
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        return

    console.print(
        f"\nSessions for {ws}:\n",
        style=C["accent"],
        markup=False,
        highlight=False,
        soft_wrap=True,
    )
    for s in session_list:
        _print_session(s)
    console.print()


@app.command()
def stats(
    paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Directories (or turns.jsonl files) to scan recursively. "
            "Default: this project's sessions directory.",
            show_default=False,
        ),
    ] = None,
    since: str | None = typer.Option(
        None, "--since", help="Only count records on or after this day (YYYY-MM-DD)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print one JSON object."),
    out: Annotated[
        Path | None,
        typer.Option(
            "--out", help="Write the output to this file instead of the terminal."
        ),
    ] = None,
):
    """Summarize turn records as counts only — no prompts, responses or paths.

    Reads only files named turns.jsonl (symlinks are not followed) and needs no
    model server or config, so the output can be checked and shared. "sessions"
    counts turns.jsonl files, so an agent's own record counts as one."""
    import json
    from datetime import date
    from typing import NoReturn

    from agent_cli.paths import sessions_dir
    from agent_cli.recovery.stats import collect, format_table

    def fail(msg: str) -> NoReturn:
        console.print(
            msg, style=C["error"], markup=False, highlight=False, soft_wrap=True
        )
        raise typer.Exit(2)

    if since is not None:
        try:
            ok = re.fullmatch(r"\d{4}-\d{2}-\d{2}", since) and date.fromisoformat(since)
        except ValueError:
            ok = False
        if not ok:
            fail(f"--since must be a day as YYYY-MM-DD, got {since!r}")
    roots = list(paths) if paths else [sessions_dir()]
    for root in roots:
        # 직접 준 PATH 가 링크면 조용히 0건이 아니라 사실을 말한다(트리 안의 링크는 조용히 건너뜀).
        if root.is_symlink():
            fail(f"Not following a symbolic link: {root}")
        if not root.exists():
            fail(f"No such path: {root}")
    data = collect(roots, since=since)
    text = (
        json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if as_json
        else format_table(data)
    )
    if out is None:
        typer.echo(text, nl=False)
        return
    try:
        out.write_text(text, encoding="utf-8", newline="\n")
    except OSError as e:
        fail(f"Cannot write {out}: {e.strerror or type(e).__name__}")
    console.print(
        f"Wrote stats to {out}", markup=False, highlight=False, soft_wrap=True
    )


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _print_session(s, indent: str = "  ") -> None:
    """Print one session's summary block — id/time + last user request +
    last result (or 'in progress'). Shared by the ``sessions`` command and
    the resume prompt so both show the same format. ``session_summary`` reads
    the last user↔complete pair from history (the old ``query`` field is gone).

    답이 없는 세션은 쥔 프로세스가 살아 있을 때만 ``(in progress)`` (v10.127.2) —
    `session.lock.session_is_open`. 닫혀 있으면 ``(no answer)``(종전엔 LLM 실패로 끝난
    세션까지 전부 "in progress" 였다).
    """
    from agent_cli.context.exchanges import session_summary
    from agent_cli.session.lock import session_is_open
    from agent_cli.session.store import get_session_dir

    # 서버 이름은 ENDPOINT_NAME_RE([a-z0-9-]) 라 마크업이 될 수 없다
    server = f" · server {s.endpoint}" if s.endpoint else ""
    console.print(
        f"{indent}[{C['accent']}]{s.session_id}[/] [{C['muted']}]{s.updated_at}{server}[/]"
    )
    # 요청·결과는 사용자·모델이 쓴 글이라 마크업으로 읽지 않는다 (v10.127.8) — `[bold]` 가
    # 서식으로 먹히고 `[/x]` 는 MarkupError 로 `sessions`·resume 프롬프트를 죽였다. 80자로
    # 자른 요약이라 soft_wrap 은 켜지 않는다(종전처럼 터미널 폭에서 rich 가 줄을 바꾼다).
    user, result = session_summary(s)
    if user:
        console.print(
            f"{indent}    ↳ {_truncate(user, 80)}",
            style=C["muted"],
            markup=False,
            highlight=False,
        )
    if result == "(no completion)":
        state = "in progress" if session_is_open(get_session_dir(s)) else "no answer"
        console.print(f"{indent}    [{C['muted']}]→ ({state})[/]")
    elif result:
        console.print(
            f"{indent}    → {_truncate(result, 80)}",
            style=C["final"],
            markup=False,
            highlight=False,
        )


def _pick_recent_session(prompt_fn):
    """No ``--resume`` given: offer the most recent session (shown in the same
    format as the ``sessions`` command) and ask [y/N]. 'y' returns it; anything
    else (incl. Enter) returns None — the caller starts a new session.

    ``prompt_fn`` is the y/N reader — ``input`` on a TTY, ``None`` when
    non-interactive (pipes / cron), in which case we never prompt. 세션을 만들지
    않는다 — 부트 전에 묻고, 새 세션은 부트가 끝난 뒤 호출자가 만든다(v10.144.0).
    """
    from agent_cli.session.store import list_sessions, load_session

    if prompt_fn is not None:
        recent = list_sessions()
        if recent:
            last = recent[-1]  # list_sessions sorts by id (timestamp) ascending
            console.print(f"\n[{C['muted']}]Most recent session:[/]")
            _print_session(last)
            if prompt_fn("\nResume it? [y/N] ").strip().lower() == "y":
                return load_session(last.session_id)
    return None


_GH_REPO = "dujeonglee/agent-cli"


def _parse_version(v: str) -> tuple:
    """`v2.3.1` / `2.3.1-dev` → comparable int tuple (pre-release suffix
    dropped). Non-numeric parts coerce to 0 so a malformed tag never crashes
    the comparison."""
    core = v.lstrip("vV").split("-")[0].split("+")[0]
    out = []
    for part in core.split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out)


def _is_editable_install() -> bool:
    """True when running from a source checkout / editable install — pip
    overwriting it would clobber the working tree, so ``update`` refuses
    (unless --force) and points at ``git pull`` instead."""
    try:
        import json as _json
        from importlib.metadata import distribution

        durl = distribution("agent-cli").read_text("direct_url.json")
        if durl:
            return bool(_json.loads(durl).get("dir_info", {}).get("editable"))
    except Exception:
        pass
    import agent_cli

    root = Path(agent_cli.__file__).resolve().parent.parent
    return (root / ".git").exists() and (root / "pyproject.toml").exists()


@app.command()
def update(
    check: bool = typer.Option(
        False, "--check", help="Only check for a newer release; don't install."
    ),
    yes: bool = typer.Option(False, "-y", "--yes", help="Skip the confirmation."),
    force: bool = typer.Option(
        False, "--force", help="Update even a dev / editable install."
    ),
):
    """Check GitHub for a newer release and update (via ``gh`` + ``pip``).

    Uses the GitHub CLI (``gh``) so private-repo auth is handled by your
    ``gh`` login — no token setup. The release's attached wheel is downloaded
    and installed with pip. ``--check`` only reports availability.
    """
    import shutil
    import subprocess
    import sys
    import tempfile

    from agent_cli import __version__ as current

    if shutil.which("gh") is None:
        console.print(
            "[red]gh CLI not found.[/red] Install GitHub CLI: https://cli.github.com"
        )
        raise typer.Exit(1)

    r = subprocess.run(
        [
            "gh",
            "release",
            "view",
            "-R",
            _GH_REPO,
            "--json",
            "tagName",
            "-q",
            ".tagName",
        ],
        capture_output=True,
        text=True,
        encoding=osdep.TEXT_ENCODING,
        check=False,
    )
    if r.returncode != 0:
        console.print(
            f"[red]Could not fetch latest release:[/red] {escape(r.stderr.strip()[:200])}"
        )
        raise typer.Exit(1)
    latest = r.stdout.strip()
    if not latest:
        console.print("No releases found.")
        raise typer.Exit(1)

    console.print(
        f"current: [cyan]v{current}[/cyan]   latest: [cyan]{escape(latest)}[/cyan]"
    )
    if _parse_version(latest) <= _parse_version(current):
        console.print("[green]✓ Already up to date.[/green]")
        raise typer.Exit(0)

    console.print(f"[yellow]Update available: v{current} → {escape(latest)}[/yellow]")
    if check:
        console.print("Run [cyan]agent-cli update[/cyan] to install.")
        raise typer.Exit(0)
    if _is_editable_install() and not force:
        console.print(
            "Dev / editable install detected — update with [cyan]git pull[/cyan] "
            "(or [cyan]--force[/cyan] to pip-overwrite)."
        )
        raise typer.Exit(1)
    if not yes and not typer.confirm(f"Install {latest} now?"):
        raise typer.Exit(0)

    with tempfile.TemporaryDirectory() as d:
        dl = subprocess.run(
            [
                "gh",
                "release",
                "download",
                latest,
                "-R",
                _GH_REPO,
                "-p",
                "*.whl",
                "-D",
                d,
            ],
            capture_output=True,
            text=True,
            encoding=osdep.TEXT_ENCODING,
            check=False,
        )
        wheels = list(Path(d).glob("*.whl"))
        if dl.returncode != 0 or not wheels:
            console.print(
                f"[red]Download failed:[/red] {escape(dl.stderr.strip()[:200])}"
            )
            raise typer.Exit(1)
        pip = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", str(wheels[0])],
            check=False,
        )
        if pip.returncode != 0:
            console.print("[red]pip install failed.[/red]")
            raise typer.Exit(1)
    console.print(
        f"[green]✓ Updated to {escape(latest)}.[/green] Restart agent-cli to use it."
    )


@app.command()
@knob_options
def web(
    knob_args: dict | None = None,  # `@knob_options` 가 채운다 (v10.43.0)
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help="LLM provider: openai | anthropic (default: openai)",
    ),
    base_url: str | None = typer.Option(
        None,
        "--base-url",
        help="API base URL (uses provider default if not specified)",
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        help="API key (auto-detects from environment if not specified)",
    ),
    max_turns: int = typer.Option(
        0, "--max-turns", "-n", help="Max iterations per chat turn (0=unlimited)"
    ),
    max_depth: int = typer.Option(2, "--max-depth", help="Subagent nesting depth"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=_VERBOSE_HELP),
    record_turns: bool = typer.Option(
        True, "--record-turns/--no-record-turns", help=_RECORD_TURNS_HELP
    ),
    dialect: str | None = typer.Option(
        None,
        "--dialect",
        help=_DIALECT_HELP,
    ),
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Bind address (default: 127.0.0.1 — loopback only). Use "
        "--host 0.0.0.0 to expose on the LAN (opt-in; the web UI can drive "
        "the shell, so only do this on a trusted network).",
    ),
    port: int | None = typer.Option(
        None,
        "--port",
        help=(
            "Listen port. Omitted: prefer 0xC0DE (49374), fall back to an "
            "OS-assigned free port if it's busy. Explicit: bind that port "
            "exactly (uvicorn raises if it's in use)."
        ),
    ),
    token: str | None = typer.Option(
        None,
        "--token",
        help="Auth token. Random 32-byte URL-safe string when omitted.",
    ),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Do not open the browser automatically"
    ),
    resume: str | None = typer.Option(
        None,
        "--resume",
        help="Resume a previous session by ID (use 'agent-cli sessions' to list).",
    ),
    idle_timeout: int = typer.Option(
        0,
        "--idle-timeout",
        help="Self-exit after N seconds with no viewers AND no running work "
        "(0 = never; for orchestrators that spawn-on-demand and resume).",
    ),
    trust_local: bool = typer.Option(
        False,
        "--trust-local",
        help="Skip token auth for loopback (127.0.0.1/::1) requests — for a "
        "trusted local gateway/proxy that authenticates users itself. Only "
        "safe when bound to localhost (e.g. --host 127.0.0.1).",
    ),
    base_path: str = typer.Option(
        "",
        "--base-path",
        help="URL path prefix when served behind a reverse proxy that routes "
        "/<prefix>/* to this instance and strips the prefix (e.g. /s/doom). "
        "The UI's relative URLs resolve under it. Default '' = root.",
    ),
    allowed_host: list[str] | None = _ALLOWED_HOST_OPTION,
    title: str = _TITLE_OPTION,
    endpoint: str | None = _ENDPOINT_OPTION,
) -> None:
    """Start a browser room for one agent session.

    Any number of browser viewers share the session, and every viewer can send
    input. It binds to 127.0.0.1 unless --host says otherwise. A token is
    generated at startup unless --token is given, and the URL carrying it is
    printed (and opened in a local browser unless --no-browser).
    """
    # Lazy imports — optional ``web`` extra. Surface a friendlier error
    # when the dependency is missing rather than a raw ImportError out
    # of the network stack.
    try:
        import uvicorn

        from agent_cli.render.web import WebRenderer
        from agent_cli.web.server import (
            WebServer,
            bind_listener,
            create_app,
            pick_port,
            suppress_incomplete_response_log,
        )
    except ImportError as e:
        from agent_cli.extras import install_hint

        # markup=False — 요구 사항의 `uvicorn[standard]` 가 rich 태그로 삼켜지지 않게
        # (v10.123.3; 종전 `agent-cli[web]` 이 그렇게 `agent-cli` 만 보였다).
        # soft_wrap=True — 설치 명령은 80칸을 넘는다; rich 가 줄을 끊으면 복사한 명령이
        # 끊긴 자리에서 실행된다. 접기는 터미널에 맡긴다.
        console.print(
            f"Missing optional dependency for 'web' command: {e}.",
            style="red",
            markup=False,
            soft_wrap=True,
        )
        console.print(
            install_hint("web"), markup=False, highlight=False, soft_wrap=True
        )
        raise typer.Exit(code=1)

    # C4: run/web 공용 부트스트랩. --resume pre-check(fail-fast)가 provider
    # 핸드셰이크보다 먼저 — 로드된 SessionMeta 를 그대로 재사용(재로드 제거).
    # ``--resume`` 이 없을 때 "최근 세션 이어가기" 도 부트 **전에** 묻는다 (v10.144.0) —
    # 이어 가는 세션에 기록된 서버로 부트해야 하므로. 새 세션은 부트가 끝난 뒤 만든다
    # (부트가 실패하면 빈 세션 디렉터리를 남기지 않는다).
    import sys

    from agent_cli.render import set_renderer

    if resume:
        session_resumed = _load_resume_session(resume)
    else:
        prompt_fn = input if sys.stdin.isatty() else None
        session_resumed = _pick_recent_session(prompt_fn)
        if session_resumed is not None:
            _claim_session(session_resumed)
            console.print(
                f"[{C['accent']}]Resuming session {session_resumed.session_id}[/]"
            )
    binding = _bootstrap_provider(
        provider,
        _boot_model(knob_args),
        base_url,
        api_key,
        dialect,
        quiet=True,
        explicit_model="model" in (knob_args or {}),
        endpoint=endpoint,
        recorded_endpoint=session_resumed.endpoint if session_resumed else None,
    )

    # 듣는 포트는 세션·MCP·워커보다 먼저 잡는다 — 못 잡으면 아무것도 남기지 않고 끝난다
    # (종전엔 uvicorn 이 그 뒤에 바인드하다 실패해 빈 세션과 "Session … saved." 를 남겼다).
    # ``--port`` 를 안 주면 0xC0DE(49374, "CODE")를 먼저, 쓰이고 있으면 OS 가 고른 포트.
    resolved_port = port if port is not None else pick_port(host, 0xC0DE)
    try:
        listener = bind_listener(host, resolved_port)
    except OSError as e:
        console.print(
            f"Cannot listen on {host}:{resolved_port}: {e.strerror or e}",
            style=C["error"],
            markup=False,
            highlight=False,
        )
        raise typer.Exit(1) from None

    # MCP servers (v4.46.0: run 과 동형 배선 — 이전엔 web 만 미지원이었음)
    mcp_manager, mcp_tools = _setup_mcp()
    if mcp_tools:
        from agent_cli.tools import TOOLS

        TOOLS.update(mcp_tools)
    _note_missing_mcp_tools(knob_args)

    # 2. Session + ContextManager.
    from agent_cli.session.store import (
        create_session,
        get_session_dir,
        save_meta,
    )

    is_resume = session_resumed is not None
    session = session_resumed if is_resume else create_session()
    _apply_title(session, title)
    _apply_endpoint(session, binding.endpoint)
    _claim_session(session)
    save_meta(session)
    ctx = _build_context(session, binding, resume=is_resume)

    # 3. Renderer + server + worker thread.
    renderer = WebRenderer(
        workspace=session.workspace,
        session_dir=str(get_session_dir(session)),  # writes status.json here
        title=session.title,
        endpoint=session.endpoint,
    )
    set_renderer(renderer)
    # 모델 시점의 첫 뷰 (v10.6.0): resume 로 복원된 캐시(압축 경계·요약)를 첫
    # 뷰어가 바로 본다 — 복원은 렌더러보다 먼저 일어나 통지를 못 받았다.
    renderer.context_view(ctx.context_view())
    # Pass the live ctx so the Prompt Inspector can show the dynamic context
    # (conversation + observations), not just the static system prompt.
    server = WebServer(
        renderer,
        token=token,
        ctx=ctx,
        trust_local=trust_local,
        base_path=base_path,
        allowed_hosts=tuple(allowed_host or ()),
        # 세션의 모델 바인딩 (v10.43.0) — ✨ directive 생성·🧠/📐 칩의 능력 조회가
        # 복사본이 아니라 이걸 읽는다.
        binding=binding,
    )

    # Prime the session-info ``ready`` so a client opening the page
    # before the first chat turn already sees the top-bar populated.
    # AgentLoop calls ``header()`` again on each user message; the
    # WebRenderer slot-replaces, so the buffer doesn't accumulate.
    renderer.header(binding.provider_name, binding.model, max_turns)

    # On resume, fold prior turns back into the persistent event
    # buffer BEFORE any SSE client connects so the snapshot replay
    # carries the conversation history. Replay walks ``ctx``'s raw
    # cache (already populated by ``ContextManager(..., resume=True)``)
    # and re-emits the same event sequence the live loop would have
    # produced — see :meth:`WebRenderer.replay_from_history`.
    if is_resume:
        # ONE interleaved replay: history turns + the scopes.jsonl sidecar in
        # timestamp order. Scope events have no counterpart in ctx's message
        # history (hence the sidecar), and their ORDER relative to the turns is
        # what rebuilds the nesting — a scope's card must be open before its own
        # turns arrive, or they fall back to the main timeline and the resumed
        # session shows no skill/agent cards at all.
        renderer.replay_session(ctx)

    # Populate the Prompt Inspector's system prompt BEFORE the first message
    # (the loop only captures on an LLM call). With ctx already restored, the
    # inspector then shows both the system prompt and the dynamic context the
    # moment the drawer opens — no need to send a message first.
    from agent_cli.web.inspector import capture_startup_system_prompt

    # resume: 파일로 남긴 틀(맨 위 카드·꼬리 띠·서브 스코프의 뷰)을 되살린다.
    # main 을 되살렸으면 캡처를 건너뛴다 — 화면은 "마지막 모델 호출 기준" 이고,
    # 새로 조립한 프롬프트로 덮으면 그 호출의 꼬리가 사라진다.
    if not (is_resume and renderer.restore_prompt_views()):
        capture_startup_system_prompt(
            renderer,
            capabilities=binding.capabilities,
            dialect=binding.dialect,
            session_dir=str(ctx.session_dir),
            max_depth=max_depth,
        )

    from agent_cli.pump import ForeverPolicy
    from agent_cli.runtime import (
        SessionSpec,
        build_session_owners,
        build_session_stores,
        wire_session,
    )
    from agent_cli.web.slash import WebDispatchOutput
    from agent_cli.web.surface import WebSurface

    # 디스크 훅(.agent-cli/hooks.json)은 spec 을 만들 때 읽는다 — run 과 같은 배선
    # (v8.39.0 수리: 종전 web 만 로드하지 않아 채팅 턴·상주 에이전트에서 shell 훅이
    # 조용히 미발화했다).
    spec = SessionSpec.for_session(
        binding=binding,
        session=session,
        ctx=ctx,
        mcp_manager=mcp_manager,
        knob_args=knob_args,
        max_turns=max_turns,
        max_depth=max_depth,
        verbose=verbose,
        record_turns=record_turns,
    )
    # main 앞 사람의 말은 서버가 들고 있다 — 배선은 run 과 같다 (v10.130.8)
    main_input = server.main_input
    # 저장소는 worker 부트스트랩을 기다리지 않고 여기서 조립한다(`--idle-timeout`
    # 술어가 첫 메시지 전에도 모니터·예약을 봐야 한다). 🧵 칩·status.json ``jobs``
    # (v10.121.0)와 예약 칩의 관찰자는 렌더러의 것 — run 은 화면이 없어 꽂지 않는다.
    stores = build_session_stores(
        spec,
        main_input=main_input,
        on_jobs_change=renderer.jobs_changed,
        on_schedules_change=renderer.broadcast_schedules_changed,
    )
    # teammate P1: 세션 소유자(레지스트리·감사자)는 worker 가 만들고(nonlocal) 서버
    # teardown 이 정리한다 — 만들기 전에 죽었으면 None.
    owners = None

    def _worker_loop() -> None:
        """Assemble the session and drive the session pump in a background
        thread (v10.33.1 — the loop itself is ``pump.MainActor``, shared
        with ``run``; what differs is ``WebSurface`` + ``ForeverPolicy``).

        Each ``run_loop`` invocation reuses the same ``ctx``, so history
        accumulates across messages — the web UI is the interactive,
        multi-turn surface. Dispatch order per message (``WebSurface.route``):
          1. ``handle_slash_command`` — web-specific stateless cmds
             (``/help``, ``/sh``, ``/compact``)
          2. ``try_dispatch_agent_or_skill`` — shared with ``run``,
             covers ``@``/``/`` listings + invocations + not-found
          3. Otherwise the message is a conversation turn → ``run_loop``.
        """
        nonlocal owners
        web_output = WebDispatchOutput(renderer)
        # 서버 수명의 레지스트리 — 매 런에 주입되어 teammate 가 런 경계를 넘어
        # 생존한다. 감사 런 진행 중 → status.json `auditing` (board "결과 확인 중").
        owners = build_session_owners(
            spec, stores, renderer=renderer, on_harness_change=renderer.note_harness
        )
        registry = owners.agent_registry

        # 서버 손잡이 — 한 블록 (v10.130.7). 제약은 하나: 에이전트가 살아나기(복원·
        # auto-spawn, 아래 `wire_session`) 전에 서버가 레지스트리를 안다. 그 전까지
        # 핸들러는 None 을 견딘다(에이전트 창 503·🔌 빈 목록·소유자 없는 노브 거절).
        # P4: 대화 창의 인간 개입(input/kill) 엔드포인트에 레지스트리 연결.
        server.agent_registry = registry
        server.mcp_manager = mcp_manager  # 🔌 칩 (읽기 전용, v9.2.0)
        server.auditor = owners.auditor  # 🔎 칩(`/api/knobs/auditor`)이 켜고 끈다
        # 감사 진행 수가 바뀌면 렌더러가 노브 상태를 다시 내게 한다 (v10.45.0)
        renderer.knobs_changed = server.broadcast_knobs
        # 노브 전부의 초기 sticky — 칩·status.json(문법)이 첫 요청 전에도 사실을 본다.
        # 📐 sticky 는 부트 초기값이 이미 나갔으니 적용 뒤 다시 낸다.
        server.broadcast_knobs()
        surface = WebSurface(
            renderer=renderer,
            server=server,
            ctx=ctx,
            binding=binding,
            dispatch=_command_dispatch(
                spec,
                owners,
                lambda: web_output,
                graceful_interrupt=WebSurface.graceful_interrupt,
            ),
        )
        # 세션 펌프 (v10.33.1, docs/pump/DESIGN.md): run 과 같은 루프 —
        # 수명은 ForeverPolicy(서버 종료의 SHUTDOWN 까지), 표면은 WebSurface.
        wired = wire_session(
            spec,
            stores,
            owners,
            surface=surface,
            policy=ForeverPolicy(),
        )
        # 미배달 메일은 입력창 위 대기열에 사용자 요청과 같은 줄로 선다(v10.51.0)
        server.mail_source = registry.pending_mail
        registry.on_pending_change = server.broadcast_queue
        server.broadcast_queue()
        _announce_agent_boot(
            renderer, wired.revived, wired.auto, auditor=owners.auditor
        )
        _mon_notice = _previous_monitors_notice(spec.session_dir)
        if _mon_notice:
            renderer.status("running", _mon_notice)
        wired.pump.run()

    def _worker_loop_guarded() -> None:
        """worker 사망 = 세션 무력화(큐만 쌓이고 소비 불가) — 조용히 죽는
        대신 인스턴스 로그에 traceback 을 남기고 접속 클라이언트에 에러를
        알린다 (v4.60.1 — status 시그니처 오호출로 부트스트랩 사망이
        '큐가 안 빠져요'로만 보였던 사고의 재발 방지)."""
        try:
            _worker_loop()
        except BaseException as exc:
            import traceback

            traceback.print_exc()
            try:
                renderer.error(
                    f"agent worker crashed: {type(exc).__name__}: {exc} — "
                    f"this session needs a restart (see instance.log)",
                    0,
                )
            except Exception:
                pass
            raise

    worker = threading.Thread(
        target=_worker_loop_guarded, daemon=True, name="agent-loop"
    )
    worker.start()

    # 4. Print URL + start uvicorn (on the listener bound above).
    display_host = "localhost" if host in ("0.0.0.0", "::") else host
    ui_url = f"http://{display_host}:{resolved_port}/?token={server.token}"
    console.print(
        f"\n[bright_cyan]agent-cli web[/]  "
        f"({escape(binding.provider_name)} · {escape(binding.model)})"
    )
    if session.title:
        console.print(f"  Title:   {session.title}", markup=False, highlight=False)
    if session.endpoint:
        console.print(f"  Server:  {session.endpoint}", markup=False, highlight=False)
    console.print(f"  UI:      [yellow]{escape(ui_url)}[/]", soft_wrap=True)
    console.print(f"  Token:   [yellow]{server.token}[/]")
    console.print(f"  Session: [{C['muted']}]{session.session_id}[/]\n")

    # Instance file: tell an external orchestrator where this session's web is
    # (host/port/token/pid). Written on start, removed in finally on exit (and
    # self-reaped via --idle-timeout), so the board can spawn-or-attach by
    # reading one file. Lives next to history.jsonl in the session dir.
    from agent_cli.instance_file import (
        remove_instance_file,
        remove_status_file,
        write_instance_file,
        write_status_file,
    )
    from agent_cli.session.store import get_session_dir

    _session_dir = get_session_dir(session)
    write_instance_file(
        _session_dir,
        session_id=session.session_id,
        host=host,
        port=resolved_port,
        token=server.token,
        title=session.title,
        endpoint=session.endpoint,
    )
    # Seed the live status sidecar so the board can read it immediately (before
    # the first viewer). The renderer rewrites it on each viewer/busy/awaiting
    # change; it's removed on exit alongside web.json. Best-effort: a status
    # write must never break instance startup (matches _publish_status).
    try:
        write_status_file(_session_dir, busy=False, awaiting_input=False, viewers=0)
    except OSError:
        pass

    if no_browser:
        pass
    elif _is_local_bind(host):
        # Best-effort browser open. Quiet on failure (headless envs).
        try:
            import webbrowser

            webbrowser.open(ui_url)
        except Exception:
            pass
    else:
        # Remote bind (specific non-loopback IP): opening a browser on the
        # server is useless — the operator browses from elsewhere. Just print
        # the URL (already shown above) and skip the auto-open.
        console.print(
            f"  [{C['muted']}](remote bind — browser not opened automatically; use the URL above)[/]"
        )

    app_obj = create_app(server)
    # ``uvicorn.Server(config).run()`` instead of ``uvicorn.run(...)``
    # so we can wrap it in a try/except that swallows the
    # ``KeyboardInterrupt`` uvicorn re-raises after its own SIGINT
    # handler has done graceful shutdown. The lifespan ``shutdown``
    # hook (server.create_app → @app.on_event("shutdown")) already
    # closed the SSE generators, so the only thing left is to tear
    # down the worker and finalise the session — done in ``finally``.
    config = uvicorn.Config(app_obj, host=host, port=resolved_port, log_level="warning")
    server_obj = uvicorn.Server(config)
    # Silence uvicorn's cosmetic "ASGI callable returned without completing
    # response" line that fires on Ctrl+C while an SSE client is connected
    # (sse-starlette cancels the stream task before the final body chunk).
    # The session still finalises normally; see the filter's docstring.
    suppress_incomplete_response_log()

    # Idle self-reap (--idle-timeout): an orchestrator that spawns instances
    # on demand wants them to exit on their own once nobody is using them, so
    # it never has to track/kill processes (next click re-spawns with --resume).
    # A daemon poll thread checks the idle predicate and trips uvicorn's
    # should_exit → the finally block below does the normal teardown + save.
    idle_thread: threading.Thread | None = None
    if idle_timeout and idle_timeout > 0:
        from agent_cli.web.idle import IdleMonitor

        monitor = IdleMonitor(
            is_active=lambda: web_instance_is_active(
                renderer,
                server,
                owners.agent_registry if owners is not None else None,
                stores.monitors,
                stores.schedules,
                harness=owners.auditor if owners is not None else None,
                jobs=stores.jobs,
            ),
            timeout_s=idle_timeout,
            on_idle=lambda: setattr(server_obj, "should_exit", True),
        )

        def _idle_loop() -> None:
            while not server_obj.should_exit:
                monitor.tick()
                time.sleep(2.0)

        idle_thread = threading.Thread(target=_idle_loop, daemon=True)
        idle_thread.start()

    # SIGTERM (v10.134.1, `terminate`): uvicorn 이 서버를 내리고, 아래 finally 가 같은
    # 정리를 한 뒤 신호 15 로 죽는다.
    sigterm = SigTerm()
    prev_term = sigterm.install_for_server(server_obj)
    try:
        try:
            server_obj.run(sockets=[listener])
        except KeyboardInterrupt:
            # Second Ctrl+C arrives here (the first was caught inside
            # uvicorn's serve loop). Suppress the traceback — finally
            # finishes the teardown.
            pass
    finally:
        if sigterm.received:
            SigTerm.default()  # 정리 중 두 번째 SIGTERM 은 즉시 죽음
        else:
            SigTerm.restore(prev_term)
        deadline = sigterm.deadline()
        remove_instance_file(_session_dir)  # board sees the instance is gone
        remove_status_file(_session_dir)  # drop the live status sidecar too
        renderer.hub.shutdown_all()
        server.shutdown()
        wait_for_main_to_stop(worker, deadline)
        console.print(f"[{C['muted']}]Saving session...[/]")
        # 공용 정리 (v8.39.0 조립기 → v10.131.0 `close_session`): 생산자 정지 →
        # 상주 에이전트 전원 종료 → MCP 해제 → 세션 저장 — run 과 같은 시퀀스 소유자.
        try:
            from agent_cli.runtime import close_session

            close_session(spec, stores, owners, warn_stuck=False, deadline=deadline)
            console.print(f"[{C['muted']}]Session {session.session_id} saved.[/]")
        except Exception as exc:
            console.print(
                f"Failed to save session: {exc}",
                style="red",
                markup=False,
                highlight=False,
            )
    if sigterm.received:
        SigTerm.die()  # 정리가 끝났다 — 부모는 신호 15 로 본다(종전과 같은 종료 상태)
