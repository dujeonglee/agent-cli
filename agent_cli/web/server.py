"""FastAPI server backing ``agent-cli web``.

Endpoints (not exhaustive — see the route decorators):
  - ``GET  /api/health`` — liveness probe (no auth)
  - ``GET  /api/stream`` — SSE event stream (auth via ``token`` query)
  - ``POST /api/input``  — submit a chat message (``media: [path]`` — workspace images, v10.60.0);
    a confirmation command (``/approve|/allow|/deny <c-N>``) is answered here, not queued (6d)
  - ``POST /api/media/upload?name=`` — stage one image under
    ``.agent-cli/tmp/uploads/`` and return its ``MediaRef`` (v10.60.0)
  - ``GET  /api/media/support`` — ``{image: true|false|null, video: true|false}`` without probing
  - ``GET  /api/workspace/file?path=`` — serve one workspace **media** file (thumbnails, players; ranges)
  - ``POST /api/stop``   — stop the in-flight chat/skill/agent turn; body ``{"scope"}`` (v10.142.0):
    ``"main"`` (default) · ``"agents"`` (every working agent's run) · ``"all"`` (both)
  - ``POST /api/agent/{key}/stop`` — ■ stop that agent's run (a run agent comes down, v10.142.0)
  - ``POST /api/questions/{qid}/answer`` · ``POST /api/questions/{qid}/close`` — answer or close (without an answer)
    one open question to the person (6b)
  - ``POST /api/confirms/{cid}/approve|allow|deny`` — answer one open confirmation (6d)
  - ``POST /api/jobs/stop`` — a viewer stops one background job (v10.121.0)
  - ``GET  /api/changes`` · ``GET /api/changes/diff?path=`` · ``POST /api/changes/clear``
    · ``POST /api/changes/undo`` · ``POST /api/changes/notices/dismiss`` — the Changes
    panel: files changed on disk since the snapshot baseline (v10.137.0,
    ``snapshot.GitSnapshot.baseline``), nested git repositories included (v10.139.0)

Request origin (checked by the same middleware, BEFORE auth, on every method and
path): the ``Host`` name must be an IP literal, ``localhost``, this machine's name
(or its ``.local`` form), or a name given with ``--allowed-host`` — a DNS-rebound
page reaches the room under the attacker's name, never under an IP. A
state-changing request (not GET/HEAD/OPTIONS) that carries an ``Origin`` must
come from the ``Host`` itself (``Origin: null`` is foreign); a request without
``Origin`` (curl, scripts) passes. A refusal is a 403 naming what did not match.

Auth: the ``_AuthMiddleware`` is the SOLE enforcer, default-deny. Every
``/api/*`` path except ``/api/health`` requires authentication; ``/``, ``/static``
and the health probe are public. A request authenticates via ``--trust-local``
(loopback gateway), a valid ``act`` cookie, or a valid ``?token=`` (the one-time
bootstrap URL / curl). Unauthenticated requests to a protected path get 401 from
the middleware — the endpoint never runs — so a newly added ``/api`` route is
protected BY CONSTRUCTION (endpoints carry no auth code of their own). A
bootstrap ``?token=`` also Sets the ``act`` cookie, so the browser authenticates
by cookie thereafter and the token leaves per-request URLs. Every response
carries ``Referrer-Policy: no-referrer``.

Multi-viewer, all equal: every authenticated SSE connection RECEIVES the
stream AND may send input (no controller/observer split). Each connection
learns its ``conn_id`` from the ``identity`` event for the viewer-roster
"(you)" mark and queued-message ownership.
"""

from __future__ import annotations

import asyncio
import functools
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import tempfile
import threading
import zipfile
from pathlib import Path, PurePath
from queue import Empty, SimpleQueue

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse
from starlette.background import BackgroundTask

from agent_cli import media as _media
from agent_cli import osdep
from agent_cli.command_table import IMAGES_NOT_TAKEN, command_kind, web_input_is_command
from agent_cli.confirm import ACTION_OF, answer_command
from agent_cli.constants import EMPTY_WORDS, is_blank_words
from agent_cli.knobs import web_states
from agent_cli.main_input import EmptyWords, MainInput, human_addr
from agent_cli.paths import path_text
from agent_cli.providers.capabilities import binding_knows_kind
from agent_cli.render.web import WebRenderer
from agent_cli.render.web_hub import WebConnection
from agent_cli.session_slots import get_job_registry, get_schedule_registry
from agent_cli.snapshot import get_snapshot, snapshot_off

# C3: 도메인 로직은 분리 모듈 소유 — server 는 전송(라우팅·SSE·미들웨어) 전용.
from agent_cli.web.directives import generate_directive_section
from agent_cli.web.slash import WebDispatchOutput

_STATIC_DIR = Path(__file__).resolve().parent / "static"


# ``no-cache`` (revalidate-required) rather than ``no-store`` so the
# browser can still take a 304 fast path when nothing changed, but a
# CSS/JS edit lands without forcing the operator to hard-refresh.
# Editable installs serve files straight from the git checkout, so an
# in-session iteration would otherwise be invisible until the operator
# bypassed cache manually.
_NO_CACHE_HEADERS = {"Cache-Control": "no-cache, must-revalidate"}
_SHA256_RE = re.compile(r"[0-9a-f]{64}")

#: 매체 파일 응답의 청크 — 범위 응답도 메모리에 이만큼만 든다.
_MEDIA_CHUNK = 64 * 1024
#: 이보다 긴 ``Range`` 머리는 보지 않는다(파싱은 길이에 비례할 뿐이지만, 상대의 입력을 한도 안에서만 읽는다).
_RANGE_HEADER_MAX = 100
_DIGITS = frozenset("0123456789")


def requested_span(header: str | None, size: int) -> range | None:
    """``Range`` 머리 → 크기 ``size`` 인 파일에서 보낼 바이트 구간 (영상 입력 5단계 — ``<video>`` 의 탐색).

    - ``None`` — 범위 없음: 파일 전체를 200 으로. 머리가 없거나, 바이트 단위가 아니거나, 여러 구간
      (``a-b,c-d``)이거나, 모양이 틀렸거나, 너무 길면 머리를 무시한다 — RFC 9110 §14.2 는 서버가
      ``Range`` 를 무시하고 전체를 200 으로 보내는 것을 허용한다(여러 구간의 multipart 응답은 만들지 않는다).
    - 빈 ``range`` — 만족할 수 없음(시작 ≥ 크기, 빈 파일, 길이 0 의 꼬리): 416.
    - 그 밖 — 보낼 구간 ``range(시작, 끝+1)``: 206. 끝이 크기를 넘으면 마지막 바이트까지로 자르고,
      꼬리(``bytes=-n``)가 크기보다 길면 파일 전체.

    정규식 없이 자르고 숫자만 본다 — 되돌아감이 없다."""
    if not header or len(header) > _RANGE_HEADER_MAX:
        return None
    unit, eq, spec = header.partition("=")
    if not eq or unit.strip().lower() != "bytes" or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    first, last = first.strip(), last.strip()
    if not dash or not set(first) <= _DIGITS or not set(last) <= _DIGITS:
        return None
    if not first:
        if not last:
            return None
        n = int(last)
        return range(max(size - n, 0), size) if n and size else range(0)
    start = int(first)
    if last and int(last) < start:
        return None  # 거꾸로 된 구간 — 틀린 모양
    if start >= size:
        return range(0)
    end = min(int(last), size - 1) if last else size - 1
    return range(start, end + 1)


def _read_span(path: Path, span: range):
    """파일의 ``span`` 을 청크로 — 통째로 메모리에 올리지 않는다. 읽는 사이 파일이 짧아지면 거기서 멈춘다."""
    with open(path, "rb") as f:
        f.seek(span.start)
        left = len(span)
        while left > 0:
            chunk = f.read(min(_MEDIA_CHUNK, left))
            if not chunk:
                return
            left -= len(chunk)
            yield chunk


def _names_etag(header: str | None, etag: str) -> bool:
    """``If-None-Match`` 가 ``etag`` 를 담는가 — 쉼표 목록이고, 압축하는 중계가 붙이는 약한 표시(``W/``)는 뗀다."""
    return etag in [t.strip().removeprefix("W/") for t in (header or "").split(",")]


def media_file_response(
    path: Path, mime: str, range_header: str | None, *, etag: str
) -> Response:
    """매체 파일 하나의 응답 — 범위 요청을 하니스가 직접 처리한다(설치된 Starlette 의 판과 무관하게 같은 동작:
    ``FileResponse`` 는 판에 따라 ``Range`` 를 처리하기도 안 하기도 한다). 200·206 은 디스크에서 청크로 흘리고
    ``Accept-Ranges: bytes``·정확한 ``Content-Length``, 416 은 ``Content-Range: bytes */크기``. 그림도 같은 길.
    ``etag`` 는 내용이 정해진 주소(``v=<sha256>``)의 것, 아니면 빈 문자열 (v10.194.0)."""
    size = path.stat().st_size
    span = requested_span(range_header, size)
    headers = {**_NO_CACHE_HEADERS, "Accept-Ranges": "bytes"}
    if etag:
        headers["ETag"] = etag
    if span is not None and not span:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(status_code=416, headers=headers)
    status = 200
    if span is None:
        span = range(size)
    else:
        status = 206
        headers["Content-Range"] = f"bytes {span.start}-{span.stop - 1}/{size}"
    headers["Content-Length"] = str(len(span))
    return StreamingResponse(
        _read_span(path, span), status_code=status, media_type=mime, headers=headers
    )


#: Changes 입구가 꺼진 방에서 보일 문장 — ``snapshot.OFF_CAUSES`` 와 키가 같다(테스트가
#: 막는다). 원문(git stderr·예외)은 ``detail`` 로 따로 가고 화면은 title 에만 싣는다.
CHANGES_OFF_TEXT: dict[str, str] = {
    "disabled": "turned off (AGENT_CLI_SNAPSHOT=0)",
    "git_missing": "git not found",
    "git_broken": "git is not working",
    "init_failed": "could not create the snapshot repository",
    "unreadable": "could not read the workspace",
}


async def _json_object(request: Request) -> dict:
    """요청 본문을 JSON 객체로 읽는다 — 본문을 직접 읽는 핸들러의 가드 하나.

    잘못된 JSON 도, 객체가 아닌 JSON(``[]``·``"x"``·``1``)도 500 이 아니라 400.
    ``body: dict`` 로 FastAPI 가 파싱하는 핸들러는 쓰지 않는다(422 계약 유지)."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="invalid JSON body")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object")
    return body


async def _stream_body_to(request: Request, dest: Path) -> int:
    """요청 본문을 ``dest`` 에 스트리밍으로 쓴다 — 바이트 수 반환.

    청크마다 ``dest`` 와 같은 디렉토리의 임시 파일에 쓰고(같은 파일시스템이라
    마지막 ``os.replace`` 가 원자적) 쓰기는 executor 에서 돈다 — 느린 디스크가
    SSE 루프를 멈추지 않는다. 메모리엔 청크 하나뿐이라 크기 상한이 없다.
    끊긴 업로드(클라이언트 소실·디스크 풀)는 아무것도 남기지 않는다.
    워크스페이스 업로드와 이미지 업로드(v10.60.0)가 함께 쓴다."""
    loop = asyncio.get_event_loop()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=dest.parent)
    size = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            async for chunk in request.stream():
                if chunk:
                    await loop.run_in_executor(None, fh.write, chunk)
                    size += len(chunk)
        await loop.run_in_executor(None, osdep.replace, tmp_name, dest)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return size


# workspace upload 에 크기 상한은 **없다** (v9.22.1, 사용자 결정 — 종전 50MB).
# 상한을 없애면서 본문을 통째로 메모리에 올리던 `request.body()` 도 버렸다:
# 청크 스트리밍으로 임시 파일에 쓰고 완료 시 제자리로 교체한다(부분 업로드가
# 워크스페이스에 남지 않는다).


class _NoCacheStaticFiles(StaticFiles):
    """``StaticFiles`` that stamps every response with ``no-cache``.

    Mounting plain ``StaticFiles`` leaves caching at Starlette's
    defaults — no ``Cache-Control`` set, so browsers fall back to
    heuristic caching of CSS/JS. Editable-install iteration becomes
    "edit, restart server, hard-refresh browser"; the override drops
    the last step.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = _NO_CACHE_HEADERS["Cache-Control"]
        return response


def _port_has_live_listener(host: str, port: int) -> bool:
    """True if a process is ALREADY listening on ``(host, port)`` — distinct
    from a stale ``TIME_WAIT`` remnant (which is safe to reuse).

    Why a connect probe and not just a bind probe: the bind probe sets
    ``osdep.prepare_listener`` (POSIX ``SO_REUSEADDR`` — so a restart can reclaim its own port out of TIME_WAIT),
    but on macOS/BSD that lets a SPECIFIC-IP bind silently COEXIST with another
    process's ``0.0.0.0:port`` listener — the bind "succeeds" yet two servers
    then fight for the port. Connecting reflects what a real client sees: a live
    listener answers (port genuinely taken); a closed/TIME_WAIT port refuses.
    For a wildcard ``host`` we connect via loopback (you can't connect to
    ``0.0.0.0``)."""
    target = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c:
        c.settimeout(0.25)
        return c.connect_ex((target, port)) == 0


def pick_port(host: str, preferred: int) -> int:
    """Pick a bindable port for the web server.

    Prefer ``preferred`` (the web command passes 0xC0DE) when free; if a live
    server already holds it, fall back to an OS-assigned ephemeral port. The caller passes the
    result straight to ``uvicorn.Config(port=...)``, so the URL printed before
    ``server_obj.run()`` shows whatever the OS actually gave us.

    Liveness is checked with a connect probe FIRST (``_port_has_live_listener``)
    so a second instance (e.g. ``--host <ip>`` while another runs on
    ``0.0.0.0:8080``) doesn't double-bind the same port — the bind probe's
    ``SO_REUSEADDR`` alone false-positives there on macOS/BSD. The bind probe is
    kept (with ``osdep.prepare_listener``) for the genuinely-free / TIME_WAIT cases so a
    restart can still reclaim its own port. The socket is closed before
    returning — a tiny TOCTOU window before uvicorn re-binds remains, but a
    same-host race in that window is rare enough not to handle.
    """
    for candidate in (preferred, 0):
        if candidate and _port_has_live_listener(host, candidate):
            continue  # a live server already answers here — try the next
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            osdep.prepare_listener(s)
            try:
                s.bind((host, candidate))
            except OSError:
                continue
            return s.getsockname()[1]
    # Both candidates failed — preferred busy AND OS refused 0. That's
    # a misconfigured host (no IPv4 stack, etc.); let uvicorn surface
    # the underlying error to the operator instead of silently retrying.
    return preferred


def bind_listener(host: str, port: int) -> socket.socket:
    """방의 듣는 소켓을 **세션을 만들기 전에** 잡는다 — 못 잡으면 ``OSError``.

    uvicorn 에 ``run(sockets=[...])`` 로 넘긴다. 종전엔 uvicorn 이 세션·워커가 다 선 뒤에
    바인드하다 실패해 빈 세션을 남겼다. 바인드 옵션은 `osdep.prepare_listener`(POSIX 는 uvicorn 과 같은
    ``SO_REUSEADDR``, Windows 는 남의 포트를 겹쳐 잡지 않는 ``SO_EXCLUSIVEADDRUSE``), ``:`` 가 든 주소는 IPv6."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family=family)
    osdep.prepare_listener(sock)
    try:
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    return sock


# ── CLI-parity slash commands (web mode) ──────────────────


class WebServer:
    """Owns the renderer + the worker thread that drives AgentLoop.

    The FastAPI app delegates all stateful operations here so the
    request handlers stay thin and unit-testable.
    """

    def __init__(
        self,
        renderer: WebRenderer,
        token: str | None = None,
        ctx=None,
        trust_local: bool = False,
        base_path: str = "",
        binding=None,
        allowed_hosts: tuple[str, ...] = (),
    ) -> None:
        self.renderer = renderer
        #: 세션의 `ModelBinding` (v10.43.0) — 능력(🧠/📐 잠김)·✨ directive 생성의
        #: LLM 호출이 복사본이 아니라 이걸 읽는다. None(테스트/기동 전)이면 생성
        #: 엔드포인트가 503, 능력은 unknown.
        self.binding = binding
        # --trust-local: skip token auth for loopback requests (the gateway in
        # front of a 127.0.0.1-bound instance already authenticated the user).
        self.trust_local = trust_local
        # --base-path: URL prefix when served under a reverse proxy
        # (``/<prefix>/*`` → this instance). Stored without a trailing slash
        # ("" = root). The served index.html gets ``<base href="<prefix>/">``
        # and all frontend URLs are relative, so they resolve under the prefix.
        self.base_path = (base_path or "").rstrip("/")
        # 요청의 ``Host`` 이름으로 받는 것 — IP 리터럴 밖에서 (`_origin_refusal`).
        # ``--allowed-host`` 로 이름을 더한다. 소문자로 비교한다.
        machine = socket.gethostname().lower()
        self.allowed_hosts = frozenset(
            {"localhost", machine, f"{machine}.local"}
            | {h.lower() for h in allowed_hosts}
        )
        # The live ContextManager (shared with the worker's run_loop) — read
        # by the Prompt Inspector to show the DYNAMIC context (conversation +
        # observations), not just the static system prompt. May be None
        # (tests / pre-session).
        self.ctx = ctx
        # teammate P4: 대화 창의 인간 개입(input/kill) 대상 — worker 부트가
        # AgentRegistry 를 꽂는다. None(테스트/기동 전)이면 엔드포인트 503.
        self.agent_registry = None
        # v10.42.0: 🔎 세션 감사자 핸들(`harness.auditor.SessionAuditor`) — worker
        # 부트가 꽂는다. None(테스트/기동 전·세션 없음)이면 칩이 숨는다.
        self.auditor = None
        # v9.2.0: 부팅 시 붙인 McpClientManager (없으면 None — mcp.json 부재).
        # 🔌 칩은 읽기 전용: 등록·수정은 `agent-cli mcp` 로만 (docs/mcp-ui §E —
        # 등록은 곧 로컬 프로세스 실행이라 웹 신뢰 수준을 넘는다).
        self.mcp_manager = None
        # ``secrets.token_urlsafe`` gives a URL-safe random token —
        # ``--token`` override sticks if provided.
        self.token = token or secrets.token_urlsafe(32)
        # main 앞 사람의 말 — 모든 연결이 넣을 수 있다. 펌프가 하나를 꺼내 런을 열고, 도는 런이 턴 경계마다
        # 나머지를 꺼내 주입한다. 창구(`MainInput.post`)는 세션의 것 — 워커 부트가 레지스트리에 같은 창구를 준다.
        # 서버는 닉네임 해석 + 라이브 대기열 브로드캐스트(on_change)만 얹는다.
        # Items: ``{id, conn_id, nickname, text, media}``.
        #: 미배달 메일의 대기열 줄 공급자 — web 부트가 꽂는다 (v10.51.0)
        self.mail_source = None
        # 뜨고 내는 한 걸음들 — 대기열(`broadcast_queue`)과 노브 상태(`broadcast_knobs`)
        self._queue_step = threading.Lock()
        self._knobs_step = threading.Lock()
        self.main_input = MainInput(
            on_change=self.broadcast_queue, is_command=web_input_is_command
        )
        # Stop handle for the in-flight chat turn. The worker registers a
        # fresh ``threading.Event`` per message and passes it to
        # ``run_loop(stop_event=…)``; ``/api/stop`` sets it so the loop
        # exits at the next turn boundary (same path as Ctrl+C in chat).
        # Guarded by a lock — set from the worker thread, read from the
        # request handler thread.
        self._stop_lock = threading.Lock()
        self._stop_handle: threading.Event | None = None
        # Workspace root for the download feature = the dir the server (and
        # agent) runs in. Resolved once at startup; downloads are confined to
        # this subtree (path-traversal guarded in ``_safe_workspace_path``).
        self.workspace = Path.cwd().resolve()

    def knob_session(self):
        """노브의 소유자 묶음 (`knobs.KnobSession`) — 지금 서버가 든 것들로 매번
        만든다(worker 부트가 registry·auditor 를 늦게 꽂는다)."""
        from agent_cli.knobs import KnobSession

        return KnobSession(
            ctx=self.ctx,
            registry=self.agent_registry,
            renderer=self.renderer,
            auditor=self.auditor,
            binding=self.binding,
        )

    def _safe_workspace_path(self, rel: str) -> Path:
        """Resolve ``rel`` under the workspace root, rejecting traversal /
        symlink escapes. ``""`` / ``"."`` → the workspace root itself."""
        p = (self.workspace / (rel or ".")).resolve()
        if p != self.workspace and self.workspace not in p.parents:
            raise HTTPException(status_code=400, detail="path outside workspace")
        return p

    def _workspace_entry(self, rel: str) -> Path:
        """서랍에 보인 그 항목 — 부모는 풀어 작업 폴더 안인지 보고(밖을 가리키는 링크가 부모에 끼면 밖, 400),
        마지막 조각은 풀지 않는다(링크면 링크 자신). 절대 경로·``.``·``..`` 로 끝나는 경로는 `_safe_workspace_path`
        와 같다."""
        p = PurePath(rel or ".")
        if p.is_absolute() or p.name in ("", ".", ".."):
            return self._safe_workspace_path(rel)
        return self._safe_workspace_path(str(p.parent)) / p.name

    # ─── External hooks (used by the CLI ``web`` command) ─────

    def set_stop_handle(self, event: threading.Event | None) -> None:
        """Register (or clear) the stop Event for the current chat turn.

        Called by the worker: a fresh Event before each ``run_loop``,
        then ``None`` once the turn returns.
        """
        with self._stop_lock:
            self._stop_handle = event

    def trigger_stop(self) -> bool:
        """Signal the in-flight turn to stop at the next turn boundary.

        Returns ``True`` if a turn was active (a handle was registered),
        ``False`` otherwise — lets ``/api/stop`` report whether anything
        was actually stopped.
        """
        with self._stop_lock:
            handle = self._stop_handle
        if handle is not None:
            handle.set()
            return True
        return False

    def enqueue(
        self, conn_id: str | None, text: str, *, media: list[dict] | None = None
    ) -> dict:
        """Add a user message to the pending queue (any connection may).
        Returns the queued item ``{id, conn_id, nickname, text, media}``.
        ``media`` (v10.60.0) — ``MediaRef`` dicts from :meth:`media_refs`."""
        nickname = self.renderer.hub.nickname_for(conn_id)
        return self.main_input.enqueue(conn_id, text, nickname=nickname, media=media)

    def answer_confirm_command(
        self, conn_id: str | None, text: str, *, media: list[dict]
    ) -> None:
        """입력창에 친 확인 명령 하나를 이 자리에서 답한다 (6d) — 말풍선을 내고(다른 명령처럼 그 사람의 말로), 결과를
        카드 한 줄로. 함수는 터미널·`run` 의 argv 와 같다(`confirm.answer_command`)."""
        nickname = self.renderer.hub.nickname_for(conn_id)
        self.renderer.push_user_message(f"[{nickname}]: {text}", author=nickname)
        output = WebDispatchOutput(self.renderer)
        output.agent_dispatch_result(
            *answer_command(text, self.agent_registry, human_addr(nickname))
        )
        if media:
            output.agent_dispatch_result(IMAGES_NOT_TAKEN, False)

    def media_refs(self, paths: list) -> list[dict]:
        """``/api/input`` 의 ``media: [path]`` → ``MediaRef`` dict 목록 (v10.60.0).

        경로는 워크스페이스 안이어야 하고(``_safe_workspace_path``), 있어야 하며,
        매직 바이트가 이미지여야 한다 — 아니면 400 (docs/vision/DESIGN.md §5).
        확장자나 클라이언트가 보낸 크기는 믿지 않는다: 참조는 서버가 파일에서
        다시 만든다."""
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise HTTPException(status_code=400, detail="media must be a list of paths")
        refs: list[dict] = []
        for rel in paths:
            p = self._safe_workspace_path(rel)
            if not p.is_file():
                raise HTTPException(status_code=400, detail=f"{rel}: no such file")
            try:
                refs.append(_media.make_ref(p).to_dict())
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from None
        return refs

    def cancel_pending(self, conn_id: str | None, msg_id: str) -> bool:
        """Remove a still-pending message — only its OWNER (matching
        ``conn_id``) may cancel. Returns True if removed."""
        return self.main_input.cancel(conn_id, msg_id)

    def queue_snapshot(self) -> list[dict]:
        """입력창 위 대기열 — 사용자 요청 뒤에 main 앞 미배달 메일(v10.51.0,
        ``mail_source`` = ``AgentRegistry.pending_mail``). 메일 줄은
        ``mail: True`` 이고 ``conn_id`` 가 비어 아무도 취소할 수 없다."""
        items = self.main_input.snapshot()
        src = self.mail_source
        if src is not None:
            items += src()
        return items

    def broadcast_queue(self) -> None:
        """Push the live queue state to all clients — 창구의 락을 놓은 뒤에 불린다(``queue_state`` 는 렌더러 락을
        잡는다; `MainInput` 도 레지스트리도 대기열 변경 알림을 락 밖에서 부른다). 대기열을 뜨고 내는 것이 한 걸음이다
        (``_queue_step``): 입력을 넣는 스레드·펌프·에이전트 워커가 부르므로, 묶지 않으면 먼저 뜬 대기열이 나중에 나가
        이미 꺼낸 말이 입력창 위에 남는다."""
        with self._queue_step:
            self.renderer.queue_state(self.queue_snapshot())

    def broadcast_knobs(self) -> None:
        """세션 노브 전부의 지금 상태를 스티키 ``knob:<name>`` 으로 낸다 — 뜨고(`knobs.web_states`) 내는 것이 한
        걸음이다(``_knobs_step``). 부르는 곳: 부트, `/api/knobs/{name}` 이 값을 바꾼 뒤, 감사 진행 수가 바뀔 때
        (`WebRenderer.note_harness` — 하니스 스레드). 묶지 않으면 먼저 뜬 상태가 나중에 나가, 방금 바꾼 값이 칩과
        status.json 의 ``knobs`` 에서 옛 값으로 되돌아간다."""
        with self._knobs_step:
            self.renderer.broadcast_knobs(web_states(self.knob_session()))

    def shutdown(self) -> None:
        """펌프를 깨워 끝나게 한다 — main 상자를 닫는다(줄 선 사람의 말은 런을 열지 않는다 — 끄는 중이다). 멱등."""
        self.main_input.close()

    # ─── Auth helper ──────────────────────────────────────────

    def token_ok(self, candidate: str | None) -> bool:
        """Constant-time compare against the configured token (avoids a LAN
        timing side-channel). Used by ``_AuthMiddleware`` for cookie/query
        token validation."""
        return candidate is not None and secrets.compare_digest(candidate, self.token)

    def is_trusted_client(self, host: str | None) -> bool:
        """Whether a request from ``host`` may skip token auth — only when
        ``--trust-local`` is on AND the peer is loopback (the trusted gateway).
        """
        return bool(self.trust_local) and host in ("127.0.0.1", "::1")

    # ─── Stream lifecycle ────────────────────────────────────

    async def stream_events(self, conn: WebConnection):
        """Async generator feeding the SSE response.

        Yields the persistent buffer snapshot first (replay) then loops
        on the connection's queue for live events. Heartbeat comments
        keep proxies from closing the connection during idle periods.

        The ``__close__`` sentinel — pushed by
        ``EventHub.unregister`` when the renderer side
        drops this connection — ends the loop promptly without waiting
        for the keep-alive timer.
        """
        snapshot = self.renderer.hub.register(conn)
        for event, data in snapshot:
            # ``_emit`` payloads carry a pre-serialized ``json_str`` (dumped
            # once at the fan-out point); per-connection synthetics (identity /
            # sticky / viewers) are plain dicts — dump those here (a handful
            # per connect, vs. the whole buffer per reconnect before).
            payload = getattr(data, "json_str", None)
            if payload is None:
                payload = json.dumps(data, ensure_ascii=False)
            yield {"event": event, "data": payload}

        loop = asyncio.get_event_loop()
        try:
            while not conn.closed.is_set():
                try:
                    event_and_data = await loop.run_in_executor(
                        None, _queue_get_with_timeout, conn.queue, 15.0
                    )
                except _QueueEmpty:
                    # Heartbeat — sse-starlette emits ``: keep-alive``
                    # for ``None`` payloads but we yield a comment-style
                    # event explicitly so the wire shape is predictable
                    # under inspection.
                    yield {"comment": "keep-alive"}
                    continue
                event, data = event_and_data
                if event == "__close__":
                    # Sentinel from unregister — leave the loop without
                    # serialising to the client.
                    break
                payload = getattr(data, "json_str", None)
                if payload is None:
                    payload = json.dumps(data, ensure_ascii=False)
                yield {"event": event, "data": payload}
        finally:
            self.renderer.hub.unregister(conn)


# Sentinel + helper for SSE queue polling. Using a custom timeout
# exception keeps the executor-bound call signature simple — every
# polling iteration returns either an event tuple or raises.
class _QueueEmpty(Exception):
    pass


def _queue_get_with_timeout(q: SimpleQueue, timeout: float):
    try:
        return q.get(timeout=timeout)
    except Empty as e:
        raise _QueueEmpty() from e


class _IncompleteResponseLogFilter(logging.Filter):
    """Drop uvicorn's "ASGI callable returned without completing response"
    line.

    On Ctrl+C with an SSE client connected, sse-starlette's
    ``EventSourceResponse`` cancels its ``_stream_response`` task (its
    ``_listen_for_exit_signal`` watcher fires and cancels the whole task
    group) *before* it sends the final ``more_body=False`` chunk. uvicorn
    then logs this error for the truncated response. It is cosmetic — the
    session finalises normally — and only ever appears during shutdown,
    never in normal operation (verified live, 2026-05-30). Suppressing
    just this one message keeps real ASGI errors visible.
    """

    _MSG = "ASGI callable returned without completing response"

    def filter(self, record: logging.LogRecord) -> bool:
        return self._MSG not in record.getMessage()


def suppress_incomplete_response_log() -> None:
    """Attach ``_IncompleteResponseLogFilter`` to uvicorn's error logger.

    Idempotent — calling twice won't stack duplicate filters.
    """
    logger = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, _IncompleteResponseLogFilter) for f in logger.filters):
        logger.addFilter(_IncompleteResponseLogFilter())


# ── FastAPI app factory ────────────────────────────────────


_AUTH_COOKIE = "act"  # agent-cli token cookie — set once from the bootstrap URL


def _is_public_path(path: str) -> bool:
    """Paths served WITHOUT authentication: the UI shell, its static assets, and
    the liveness probe. Everything else under ``/api`` is default-deny."""
    return (
        path == "/"
        or path == "/api/health"
        or path == "/static"
        or path.startswith("/static/")
    )


def _needs_auth(path: str) -> bool:
    """Default-deny: any ``/api`` path that is not explicitly public requires
    authentication. A newly added ``/api`` route is protected by construction."""
    return path.startswith("/api") and not _is_public_path(path)


def _query_token(query_string: bytes) -> str | None:
    """Extract the ``token`` value from a raw ASGI query string, or None."""
    from urllib.parse import parse_qsl

    for k, v in parse_qsl(query_string.decode(errors="ignore"), keep_blank_values=True):
        if k == "token":
            return v
    return None


def _cookie_value(scope, name: str) -> str | None:
    """Read cookie ``name`` from the raw ASGI scope headers, or None."""
    from http.cookies import SimpleCookie

    for k, v in scope.get("headers", []):
        if k == b"cookie":
            jar = SimpleCookie()
            try:
                jar.load(v.decode("latin-1"))
            except Exception:
                return None
            m = jar.get(name)
            return m.value if m else None
    return None


def _build_auth_cookie(token: str, base_path: str, *, secure: bool) -> str:
    """``Set-Cookie`` value for the auth cookie.

    Path is scoped to the instance's ``base_path`` so two ``/s/<id>`` instances
    behind one gateway origin never share a cookie. ``HttpOnly`` keeps JS (hence
    XSS) from reading the token; ``SameSite=Strict`` closes CSRF (the cookie is
    never sent on a cross-site request); ``Secure`` is added ONLY on TLS — a
    Secure cookie is silently dropped over the plain-HTTP loopback that
    board-proxy serves."""
    path = (base_path or "") + "/"  # "" → "/", "/s/doom" → "/s/doom/"
    parts = [f"{_AUTH_COOKIE}={token}", f"Path={path}", "HttpOnly", "SameSite=Strict"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


#: 상태를 바꾸지 않는 메서드 — 출처 규칙(``Origin``)을 보지 않는다.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _header(scope, name: bytes) -> str | None:
    """요청 헤더 ``name``(소문자 바이트) 의 값, 없으면 None."""
    for k, v in scope.get("headers", []):
        if k == name:
            return v.decode("latin-1")
    return None


def _host_name(host: str) -> str:
    """``Host`` 값의 호스트 부분 — 포트를 떼고 IPv6 의 대괄호를 벗긴다."""
    if host.startswith("["):
        return host[1:].partition("]")[0]
    return host.rpartition(":")[0] if ":" in host else host


def _origin_refusal(scope, allowed_hosts: frozenset[str]) -> str | None:
    """요청 출처 규칙 둘 — 어긋나면 거절 문장, 맞으면 None.

    1. ``Host`` 의 이름이 IP 리터럴이거나 ``allowed_hosts`` 에 있어야 한다(모든 메서드). rebinding 은
       공격자의 이름을 반드시 거친다 — IP 리터럴로는 그럴 수 없다.
    2. 상태를 바꾸는 메서드에 ``Origin`` 이 붙어 있으면 그 ``host:port`` 가 ``Host`` 와 같아야 한다.
       ``Origin: null`` 은 다르다. ``Origin`` 이 없는 요청(curl·스크립트)은 받는다."""
    host = (_header(scope, b"host") or "").lower()
    name = _host_name(host)
    try:
        ipaddress.ip_address(name)
    except ValueError:
        if name not in allowed_hosts:
            return (
                f"Host name '{name}' is not allowed; start the room with "
                f"--allowed-host {name} to accept it."
            )
    origin = _header(scope, b"origin")
    if scope.get("method") in _SAFE_METHODS or origin is None:
        return None
    if origin.lower().partition("://")[2] != host:
        return f"Origin '{origin}' does not match the host '{host}' of this request."
    return None


async def _send_error(send, status: int, detail: str) -> None:
    """Emit a JSON error straight from the middleware (the endpoint never runs)."""
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"referrer-policy", b"no-referrer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class _AuthMiddleware:
    """Pure-ASGI auth chokepoint — the SOLE enforcer, default-deny.

    Before auth, the request origin rules (:func:`_origin_refusal`) refuse a
    foreign ``Host`` name or a foreign ``Origin`` with 403 — ``--trust-local``,
    a token and ``--base-path`` change nothing about them.

    A request authenticates via a trusted loopback peer (``--trust-local``), a
    valid ``act`` cookie, or a valid ``?token=`` (the one-time bootstrap URL the
    gateway/operator hands out, or a curl/tool call). Any ``/api`` path that is
    not public (:func:`_needs_auth`) and is unauthenticated gets a 401 HERE — the
    endpoint never runs. Endpoints carry NO auth code of their own, so a newly
    added ``/api`` route is protected by construction (fail-closed).

    A valid client ``?token=`` also makes the response Set the ``act`` cookie, so
    the browser's next request — and the SSE stream, which cannot send headers —
    authenticate via the cookie and the token leaves the browser's URLs after one
    hop. The server still accepting ``?token=`` keeps the bootstrap and curl/tools
    working without reintroducing a leak (the browser no longer emits it).

    Every response gets ``Referrer-Policy: no-referrer``."""

    def __init__(self, app, server: WebServer):
        self.app = app
        self.server = server

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        server = self.server
        refusal = _origin_refusal(scope, server.allowed_hosts)
        if refusal is not None:
            await _send_error(send, 403, refusal)
            return
        client = scope.get("client")
        host = client[0] if client else None
        qs = scope.get("query_string", b"")

        valid_cookie = server.token_ok(_cookie_value(scope, _AUTH_COOKIE))
        valid_client = server.token_ok(_query_token(qs))
        authed = server.is_trusted_client(host) or valid_cookie or valid_client

        # Default-deny: reject an unauthenticated request to a protected path
        # before the endpoint runs.
        if _needs_auth(scope.get("path", "")) and not authed:
            await _send_error(send, 401, "invalid or missing token")
            return

        # Bootstrap: a valid ?token= installs the cookie so the browser stops
        # putting the token in per-request URLs.
        set_cookie = valid_client and not valid_cookie
        secure = scope.get("scheme") == "https" or any(
            k == b"x-forwarded-proto" and v == b"https"
            for k, v in scope.get("headers", [])
        )

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                from starlette.datastructures import MutableHeaders

                headers = MutableHeaders(raw=message.setdefault("headers", []))
                headers.append("Referrer-Policy", "no-referrer")
                if set_cookie:
                    headers.append(
                        "Set-Cookie",
                        _build_auth_cookie(
                            server.token, server.base_path, secure=secure
                        ),
                    )
            await send(message)

        await self.app(scope, receive, send_wrapper)


def create_app(server: WebServer) -> FastAPI:
    """Build the FastAPI app over a ``WebServer`` instance.

    Kept as a factory so tests can swap in a mock renderer / server and
    drive ``httpx.AsyncClient`` against an in-process app without
    spinning up uvicorn.
    """
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        # Startup: nothing to do — worker thread / renderer are wired
        # by the CLI caller before uvicorn starts.
        yield
        # Shutdown: uvicorn's SIGINT path cancels live tasks (sse-starlette
        # ping coroutines among them). Closing SSE generators first
        # means those tasks finish quietly instead of bubbling up
        # CancelledError tracebacks to stderr. Idempotent — main.py's
        # finally block calls the same teardown.
        server.renderer.hub.shutdown_all()

    app = FastAPI(title="agent-cli web", lifespan=_lifespan)
    # Single auth chokepoint: trust-local / cookie / bootstrap ?token= → inject
    # token so per-endpoint checks pass; a bootstrap ?token= sets the cookie;
    # Referrer-Policy on every response. Pure-ASGI so the injected token reaches
    # the endpoint context reliably (unlike a BaseHTTPMiddleware contextvar).
    app.add_middleware(_AuthMiddleware, server=server)

    @app.get("/")
    async def index():
        """Serve the static chat UI (no auth gate — the page holds no secrets;
        the API/SSE endpoints are auth-protected).

        When the request carried a valid bootstrap ``?token=``, ``_AuthMiddleware``
        Set the ``act`` cookie on this response, so the JS then authenticates by
        cookie and strips the token from the address bar.

        Injects ``<base href="<prefix>/">`` so the page's RELATIVE asset/API
        URLs resolve under ``--base-path`` (default ``/`` = root, unchanged)."""
        html = (_STATIC_DIR / "index.html").read_text(encoding="utf-8")
        base_href = f"{server.base_path}/"  # "" → "/", "/s/doom" → "/s/doom/"
        html = html.replace("<head>", f'<head>\n  <base href="{base_href}">', 1)
        return HTMLResponse(html, headers=_NO_CACHE_HEADERS)

    if _STATIC_DIR.exists():
        app.mount(
            "/static",
            _NoCacheStaticFiles(directory=_STATIC_DIR),
            name="static",
        )

    @app.get("/api/health")
    async def health():
        """Unauthenticated liveness probe.

        ``busy`` mirrors the worker state (True while the agent is processing a
        turn / generating a response) and ``awaiting_input`` is True while a
        confirm waits for a reply or a question to the person is open (6b) — so a front controller (e.g. a
        board that spawns instances) can show "working" vs "needs your answer"
        vs "idle" without subscribing to the SSE stream. ``viewers`` is the live
        browser-subscriber count, so the controller can tell 'someone is
        watching' from 'nobody here' before disrupting the session."""
        return {
            "status": "ok",
            "busy": server.renderer.worker_is_busy(),
            "awaiting_input": server.renderer.needs_answer(),
            "viewers": server.renderer.hub.viewer_count(),
            # v9.24.0: 문법 제약이 실리는 세션인가 (board 📐 배지, status.json 동형) —
            # 노브 표의 같은 한 장(v10.45.0: 종전 `grammar_state` 중복 계산 삭제)
            "grammar": bool(_knob("grammar").get("active")),
            # v7.10.0: 상주 에이전트 요약 (없으면 None) — status.json 과
            # 같은 소스(renderer.agents_summary), board 폴백 경로 파리티.
            "agents": getattr(server.renderer, "agents_summary", lambda: None)(),
            # v10.42.0: 감사 런 진행 중 (status.json 동형)
            "auditing": server.auditor is not None and server.auditor.in_flight > 0,
            # v10.119.0: 장부 요약 (없으면 None) — status.json 과 같은 소스
            "open_items": server.renderer.open_items_summary(),
            # v10.120.0: 제자리 고리 (없으면 None) — status.json 과 같은 소스
            "stuck": server.renderer.stuck_summary(),
            # v10.121.0: 돌고 있는 백그라운드 작업 (없으면 None) — status.json 과 같은 소스
            "jobs": server.renderer.jobs_summary(),
        }

    @app.get("/api/share-url")
    async def share_url():
        """Return the instance token so the UI can build a token-bearing share
        link (the 🔗 button). Authenticated — only an already-authorised session
        (cookie / trust-local / token) may read it. The token is the instance's
        shared access credential (all viewers are equal), so handing it out is
        the intended way to invite a teammate; the frontend composes the full
        URL from ``<base href>`` (origin + base-path) + ``?token=``."""
        return {"token": server.token}

    @app.get("/api/debug/prompt")
    async def debug_prompt(task_id: str = Query("")):
        """컨텍스트 인스펙터(드로어) 데이터 — **대화 밖에서 모델이 받는 것**
        (v10.7.0, docs/inspector-model-view §2.2·§3.3). 대화는 챗이 곧 모델
        시점이라 여기 없다. ``task_id`` 는 스코프(빈 값 = main). 마지막 LLM
        호출의 스냅샷 기준: 시스템 섹션·함수 스키마(native_fc)·매턴 꼬리(+직전
        턴 꼬리 ``tail_prev`` 로 diff)·디코딩 문법, 예산(``budget``), 스코프
        사실(``scope``). 그 스코프의 첫 LLM 호출 전이면 ``ok=False``.
        ``budget`` 은 서버 실측(v10.18.0) — 실측이 없으면 ``measured=False`` 이고
        칸은 None 이다."""
        renderer = server.renderer
        snapshot = renderer.prompt_snapshot(task_id)
        if snapshot is None:
            reason = "no LLM call yet for this agent" if task_id else "no LLM call yet"
            return {"ok": False, "reason": reason}
        system_sections = [
            {**s, "kind": s.get("kind", "system")} for s in snapshot.get("sections", [])
        ]
        tool_sections = list(snapshot.get("tools") or [])
        tail_sections = list(snapshot.get("tail") or [])
        sections = system_sections + tool_sections + tail_sections
        grammar = snapshot.get("grammar")
        if grammar:
            sections = [
                *sections,
                {"name": "Decoding grammar", "kind": "grammar", **grammar},
            ]
        info = renderer.prompt_scope_info(task_id)
        if not task_id and server.ctx is not None:
            info["compactions"] = getattr(server.ctx, "compaction_count", 0)
        caps = server.binding.capabilities if server.binding is not None else None
        # 모델이 지금 보는 양 — **서버가 센 값만** 쓴다. 그 스코프의 마지막 호출에
        # 실측이 없으면(첫 호출 전·usage 를 안 주는 서버·옛 세션) 칸을 추정으로
        # 채우지 않고 비워 둔다(None → 화면은 N/A, 다음 호출 뒤에 채워진다).
        usage = renderer.scope_usage(task_id) or {}
        split = usage.get("split") if isinstance(usage.get("split"), dict) else None
        measured = int(usage.get("in") or 0) if split else 0
        budget = {
            "measured": bool(measured),
            "turn": usage.get("turn") if measured else None,
            "total": measured or None,
            "system": split.get("system") if measured else None,
            "tools": split.get("tools") if measured else None,
            "tail": split.get("tail") if measured else None,
            "convo": split.get("convo") if measured else None,
            "window": int(
                usage.get("context_window") or getattr(caps, "context_window", 0) or 0
            ),
            "compactions": int(info.pop("compactions", 0) or 0),
        }
        return {
            "ok": True,
            "task_id": task_id,
            "turn": snapshot.get("turn") or 0,
            "sections": sections,
            "tail_prev": snapshot.get("tail_prev") or [],
            "prev_turn": snapshot.get("prev_turn"),
            "closed_after": list(snapshot.get("closed_after") or []),
            "budget": budget,
            "scope": info,
        }

    @app.get("/api/directives")
    async def debug_directives():
        """프로젝트 ``DIRECTIVE.md`` — 스코프 에디터용으로 원문(content)과
        스코프 분해(scopes: common/main/agents)를 함께 반환. 파일이 없어도
        빈 폼으로 항상 표시. 프로젝트 파일 전용(전역 파일은 손편집)."""
        from agent_cli.prompts.system_prompt import (
            project_directive_file,
            read_project_directive,
            split_directive_scopes,
        )

        content = read_project_directive()
        return {
            "content": content,
            "scopes": split_directive_scopes(content),
            "path": str(project_directive_file()),
        }

    @app.post("/api/directives")
    async def debug_directives_save(body: dict):
        """저장 — ``{scopes:{common,main,agents}}``(에디터, 서버가 조립) 또는
        ``{content}``(원문 그대로). 다음 LLM 콜에서 시스템 프롬프트 rebuild
        (KV prefix 리셋), 다른 인스펙터에 브로드캐스트."""
        from agent_cli.prompts.system_prompt import (
            join_directive_scopes,
            write_project_directive,
        )

        if isinstance(body.get("scopes"), dict):
            content = join_directive_scopes(body["scopes"])
        else:
            content = body.get("content") or ""
        write_project_directive(content)
        server.renderer.mark_directives_dirty()
        server.renderer.broadcast_directives_changed()
        return {"ok": True}

    @app.get("/api/web-sources")
    async def get_web_sources():
        """🌐 드로어 (v10.57.0) — 기본 + 추가 항목과 켜짐 여부, 항목별 토큰 수,
        저장 파일 경로. 파일이 없으면 기본 전부 켜짐."""
        from agent_cli import web_sources

        return {
            "entries": web_sources.entries(),
            "path": str(web_sources.overrides_file()),
        }

    @app.post("/api/web-sources")
    async def save_web_sources(body: dict):
        """저장 — ``{disabled: [id], added: [{id, group, text}]}``. 바꾼 것만
        파일에 남는다(기본과 같으면 파일을 지운다). 꼬리는 턴마다 파일을 읽으므로
        다음 턴부터 반영 — 시스템 프롬프트·캐시는 건드리지 않는다."""
        from agent_cli import web_sources

        disabled = body.get("disabled") or []
        added = body.get("added") or []
        if not isinstance(disabled, list) or not isinstance(added, list):
            raise HTTPException(status_code=400, detail="disabled/added must be lists")
        try:
            web_sources.save(disabled, added)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"entries": web_sources.entries()}

    @app.get("/api/mcp")
    async def get_mcp_status():
        """🔌 칩용 — 부팅 시 MCP 서버별 연결 상태·도구 수·실패 이유 (v9.2.0).
        지금까지 이 정보는 stderr 에만 있어 웹 사용자는 볼 방법이 없었다.
        읽기 전용: 쓰기 엔드포인트는 만들지 않는다."""
        mgr = server.mcp_manager
        if mgr is None:
            return {"servers": [], "connected": 0, "total": 0, "tool_count": 0}
        return mgr.summary()

    # ── ⏰ 예약 (docs/schedule/DESIGN.md §6.4) ──────────────────────────
    # 예약은 세션의 것이고 이 프로세스가 발화한다. 화면은 여기 하나다 —
    # 보드는 세션 폴더의 파일을 읽어 배지만 그린다.

    def _schedules():
        reg = get_schedule_registry()
        if reg is None:
            raise HTTPException(status_code=503, detail="no schedule registry")
        return reg

    def _schedule_or_404(reg, sched_id: str):
        if reg.get(sched_id) is None:
            raise HTTPException(status_code=404, detail="no such schedule")

    @app.get("/api/schedules")
    async def list_schedules():
        from agent_cli.schedule.view import schedules_view

        return schedules_view(_schedules())

    @app.post("/api/schedules")
    async def add_schedule(body: dict):
        from agent_cli.schedule.registry import ScheduleError
        from agent_cli.schedule.view import schedules_view

        reg = _schedules()
        try:
            reg.add(
                str(body.get("cron") or ""),
                str(body.get("prompt") or ""),
                label=str(body.get("label") or ""),
                nickname=str(body.get("nickname") or ""),
                source="user",
            )
        except ScheduleError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        return schedules_view(reg)

    @app.delete("/api/schedules/{sched_id}")
    async def delete_schedule(sched_id: str):
        from agent_cli.schedule.view import schedules_view

        reg = _schedules()
        _schedule_or_404(reg, sched_id)
        reg.delete(sched_id)
        return schedules_view(reg)

    @app.post("/api/schedules/{sched_id}/toggle")
    async def toggle_schedule(sched_id: str, body: dict):
        from agent_cli.schedule.view import schedules_view

        reg = _schedules()
        _schedule_or_404(reg, sched_id)
        reg.set_enabled(sched_id, bool(body.get("enabled")))
        return schedules_view(reg)

    @app.post("/api/schedules/{sched_id}/run-now")
    async def run_schedule_now(sched_id: str):
        """즉시 발화 — 놓친 발화의 "지금 실행" 과 수동 실행 버튼 공용."""
        from agent_cli.schedule.view import schedules_view

        reg = _schedules()
        _schedule_or_404(reg, sched_id)
        if not reg.run_now(sched_id):
            raise HTTPException(status_code=409, detail="could not queue the prompt")
        return schedules_view(reg)

    @app.post("/api/schedules/{sched_id}/dismiss")
    async def dismiss_schedule(sched_id: str):
        """놓친 발화 건너뛰기."""
        from agent_cli.schedule.view import schedules_view

        reg = _schedules()
        _schedule_or_404(reg, sched_id)
        reg.dismiss(sched_id)
        return schedules_view(reg)

    def _knob(name: str) -> dict:
        from agent_cli.knobs import KNOB_BY_NAME, web_state

        return web_state(KNOB_BY_NAME[name], server.knob_session())

    @app.get("/api/knobs")
    async def get_knobs():
        """세션 노브 전부 (v10.43.0, docs/knobs/DESIGN.md §5.1) — `knobs.KNOBS` 를
        돌며 상태 한 장씩. 칩·재접속 초기화가 이 한 요청으로 끝난다. 종전
        `/api/thinking`·`/api/grammar`·`/api/max-agents`·`/api/compaction`·
        `/api/stream-idle`·`/api/confirm-mode`·`/api/auditor` 를 대체. v10.45.0:
        상태 한 장에 칩 모양(``ui``)·배지·설명·묶음(``group``)까지 실려 프런트의
        렌더러 하나가 칩을 그린다 (§5.2)."""
        from agent_cli.knobs import web_states

        return {"knobs": web_states(server.knob_session())}

    @app.post("/api/knobs/{name}")
    async def set_knob(name: str, body: dict):
        """``{value}`` → 표의 `parse` → 소유자의 `set` → sticky ``knob:<name>`` 으로
        다른 뷰어 동기화. 다음 LLM 호출(또는 다음 확인·런)부터 실린다. 잘못된
        값·거부(모델 미등록 등)는 ``{ok: false, error}`` 로 — 아무것도 바꾸지 않는다."""
        from agent_cli.knobs import KNOB_BY_NAME, web_state

        knob = KNOB_BY_NAME.get(name)
        if knob is None:
            raise HTTPException(status_code=404, detail=f"unknown knob '{name}'")
        session = server.knob_session()
        if not knob.available(session):
            return {"ok": False, "error": f"{name}: no session owner to apply to"}
        try:
            knob.set(session, knob.parse(body.get("value")))
        except ValueError as exc:
            return {"ok": False, "error": f"{name}: {exc}"}
        state = web_state(knob, session)
        # 한 노브가 다른 노브의 상태를 바꾼다 — 모델은 사고·문법의 잠김을, 묶음
        # 멤버는 묶음 배지를. 전부 다시 계산해 sticky 를 맞춘다 (열 장, 싸다).
        server.broadcast_knobs()
        return {"ok": True, **state}

    @app.post("/api/directives/generate")
    async def directives_generate(body: dict):
        """✨ 생성 — 대략적 의도(brief)를 해당 청중(audience)용 directive
        초안으로. 산문 직접 호출(provider.call + 구조적 새니타이저 — Qwen3.6
        재실측 16/16 무누출, 5.7.0), 결과는 **미저장** 반환(에디터가 활성 탭에
        반영, 사용자 검토 후 저장). Body: ``{audience, brief, current?}``.
        LLM 미배선 503. 수십 초 블로킹 — executor 오프로드."""
        if server.binding is None or server.binding.provider is None:
            raise HTTPException(status_code=503, detail="LLM not available")

        def _run() -> str:
            return generate_directive_section(
                str(body.get("audience") or ""),
                str(body.get("brief") or ""),
                str(body.get("current") or ""),
                binding=server.binding,
            )

        try:
            content = await asyncio.get_event_loop().run_in_executor(None, _run)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:  # provider/network — 502 로 표면화
            raise HTTPException(
                status_code=502, detail=f"generation failed: {e}"
            ) from e
        return {"content": content}

    @app.get("/api/workspace/tree")
    async def workspace_tree(path: str = Query("")):
        """List one directory level of the workspace (lazy tree expansion).
        Returns ``{path, entries:[{name, type, size}]}`` — dirs first, then
        files, name-sorted. Read-only, token-auth."""
        d = server._safe_workspace_path(path)
        if not d.is_dir():
            raise HTTPException(status_code=400, detail="not a directory")

        def _dir_size(p: Path) -> int:
            total = 0
            for f in p.rglob("*"):
                try:
                    if f.is_file():
                        total += f.stat().st_size
                except OSError:
                    pass
            return total

        # 항목의 ``rel`` 은 **어휘적**이다 (v10.113.1): 요청 ``path`` 밑의 이름 — 사용자가
        # 본 트리 위치가 곧 rel. 종전엔 ``child.resolve().relative_to(workspace)`` 라
        # 밖을 가리키는 심링크 하나에 ValueError → 500 으로 드로어 전체가 안 열렸고,
        # 안을 가리키는 링크는 대상 이름으로 바뀌었다. 펼치기·다운로드·삭제는 그 rel 을
        # ``_safe_workspace_path`` 가 resolve 해 판정한다(밖이면 400 — 종전과 같다).
        base = "/".join(
            p for p in path.replace("\\", "/").split("/") if p not in ("", ".")
        )

        def _link_entry(child: Path) -> dict | None:
            """밖을 가리키거나 깨진 심링크면 들어갈 수 없는 🔗 항목, 아니면 None
            (안을 가리키는 링크는 종전처럼 대상 종류로 보인다)."""
            if not child.is_symlink():
                return None
            target = child.resolve()
            broken = not target.exists()
            inside = target == server.workspace or server.workspace in target.parents
            if inside and not broken:
                return None
            try:
                shown = os.readlink(child)
            except OSError:
                shown = ""
            return {"type": "link", "size": 0, "target": shown, "broken": broken}

        def _scan() -> list[dict]:
            entries = []
            for child in sorted(
                d.iterdir(), key=lambda c: (c.is_file(), c.name.lower())
            ):
                rel = f"{base}/{child.name}" if base else child.name
                link = _link_entry(child)
                if link is not None:
                    entries.append({"name": child.name, "rel": rel, **link})
                    continue
                is_dir = child.is_dir()
                try:
                    size = _dir_size(child) if is_dir else child.stat().st_size
                except OSError:
                    size = 0
                entries.append(
                    {
                        "name": child.name,
                        "rel": rel,
                        "type": "dir" if is_dir else "file",
                        "size": size,
                    }
                )
            return entries

        # Recursive dir sizing walks the whole subtree (node_modules/.git …) —
        # run it in the executor so the asyncio thread (and every viewer's SSE
        # delivery) is not stalled for the duration.
        entries = await asyncio.get_event_loop().run_in_executor(None, _scan)
        return JSONResponse({"path": path, "entries": entries})

    @app.post("/api/workspace/download")
    async def workspace_download(request: Request):
        """Zip the selected workspace paths and return the archive, deleting
        the temp file after send. Body: ``{paths:[rel...], all?:bool}``. A dir
        is added recursively; a file individually. Read-only, token-auth."""
        body = await _json_object(request)
        rels = ["."] if body.get("all") else (body.get("paths") or [])
        if not isinstance(rels, list) or not rels:
            raise HTTPException(status_code=400, detail="no paths selected")

        targets = [server._safe_workspace_path(r) for r in rels]
        tmp_fd, tmp_name = tempfile.mkstemp(suffix=".zip")
        os.close(tmp_fd)

        def _build_zip() -> None:
            with zipfile.ZipFile(tmp_name, "w", zipfile.ZIP_DEFLATED) as zf:
                seen: set[Path] = set()
                for p in targets:
                    if not p.exists():
                        continue
                    files = (
                        (f for f in p.rglob("*") if f.is_file()) if p.is_dir() else [p]
                    )
                    for f in files:
                        if f in seen:
                            continue
                        seen.add(f)
                        zf.write(f, f.relative_to(server.workspace))

        try:
            # CPU-bound deflate + recursive walk — keep it off the event loop
            # (a large workspace download must not freeze SSE for all viewers).
            await asyncio.get_event_loop().run_in_executor(None, _build_zip)
        except Exception:
            os.unlink(tmp_name)
            raise
        name = "workspace" if body.get("all") else server.workspace.name
        return FileResponse(
            tmp_name,
            media_type="application/zip",
            filename=f"{name}.zip",
            background=BackgroundTask(os.unlink, tmp_name),
        )

    @app.post("/api/workspace/delete")
    async def workspace_delete(request: Request):
        """Delete selected workspace paths. Body: ``{paths:[rel...]}``. A file
        is unlinked, a directory removed recursively. WRITE + DESTRUCTIVE, so
        the strictest guards: under-workspace only (``_workspace_entry`` — the
        parent must resolve inside), and the workspace ROOT itself is never
        deletable. Per-path errors are reported (not fatal) so one bad path
        doesn't abort the rest. 링크는 링크로 지운다(v10.190.32) — 서랍에 보인 그 항목만, 가리키는 곳(안이든 밖이든
        없든)은 그대로."""
        body = await _json_object(request)
        rels = body.get("paths") or []
        if not rels:
            raise HTTPException(status_code=400, detail="no paths given")
        # Validate ALL paths up front (raises 400 before anything is deleted);
        # the recursive rmtree work then runs in the executor so a big delete
        # doesn't stall the event loop.
        checked: list[tuple[str, Path]] = []
        for rel in rels:
            target = server._workspace_entry(rel)  # raises 400 on traversal
            if target == server.workspace:
                raise HTTPException(
                    status_code=400, detail="refusing to delete the workspace root"
                )
            checked.append((rel, target))

        def _delete() -> tuple[list[str], list[dict]]:
            deleted: list[str] = []
            errors: list[dict] = []
            for rel, target in checked:
                try:
                    if osdep.is_link(target):
                        osdep.remove_file(target)  # 링크만
                    elif target.is_dir():
                        osdep.remove_tree(target)
                    elif target.exists():
                        osdep.remove_file(
                            target
                        )  # Windows 의 진짜 파일 NUL 도(`\\?\` 경로)
                    else:
                        errors.append({"path": rel, "error": "not found"})
                        continue
                    deleted.append(path_text(target.relative_to(server.workspace)))
                except OSError as e:
                    errors.append({"path": rel, "error": str(e)})
            return deleted, errors

        deleted, errors = await asyncio.get_event_loop().run_in_executor(None, _delete)
        return JSONResponse({"deleted": deleted, "errors": errors})

    @app.post("/api/workspace/upload")
    async def workspace_upload(
        request: Request,
        name: str = Query(..., min_length=1),
        path: str = Query(""),
    ):
        """Upload one file into the workspace. Body = raw file bytes (no
        python-multipart dep — the frontend loops one request per file).

        ``name`` is the file's path RELATIVE to the target ``path`` — a bare
        name (``a.txt``) for a single file, or a ``/``-joined path
        (``mydir/sub/a.c``) for directory uploads. The nested dirs are created
        under ``path``; intermediate ``..``/absolute/backslash segments are
        rejected and the final path is re-checked under the workspace.

        Guards (this WRITES, so stricter than download):
        - every ``name`` segment is non-empty and not ``.``/``..``; no leading
          ``/`` (absolute) or ``\\``.
        - ``path`` (where the upload is rooted) resolves under the workspace
          (``_safe_workspace_path``) and must already exist; the resolved final
          destination must also be strictly under the workspace.
        - no size cap; the body is streamed to a temp file next to ``dest``
          and moved into place only when complete.
        Overwrites an existing file (the user's own workspace) but reports it.
        """
        segments = name.split("/")
        if (
            not name
            or name.startswith("/")
            or "\\" in name
            or any(seg in ("", ".", "..") for seg in segments)
            or any(osdep.file_name_problem(seg) for seg in segments)
        ):
            raise HTTPException(status_code=400, detail="invalid filename")
        target_dir = server._safe_workspace_path(path)
        if not target_dir.is_dir():
            raise HTTPException(status_code=400, detail="target dir does not exist")
        dest = server._safe_workspace_path(os.path.join(path, name) if path else name)
        overwritten = dest.exists()
        loop = asyncio.get_event_loop()
        # Create the nested dirs (under the already-validated target). Safe:
        # ``_safe_workspace_path`` confirmed ``dest`` resolves under the
        # workspace, so its parents do too.
        await loop.run_in_executor(
            None, lambda: dest.parent.mkdir(parents=True, exist_ok=True)
        )
        size = await _stream_body_to(request, dest)
        return JSONResponse(
            {
                "name": segments[-1],
                "rel": path_text(dest.resolve().relative_to(server.workspace)),
                "size": size,
                "overwritten": overwritten,
            }
        )

    @app.post("/api/media/upload")
    async def media_upload(request: Request, name: str = Query(..., min_length=1)):
        """매체(그림·영상) 하나를 ``.agent-cli/tmp/uploads/<epoch>-<name>`` 에 들여온다
        (v10.60.0, 영상은 5단계 — docs/vision/DESIGN.md §5) — 붙여넣기·끌어놓기·📎 가 쓰고,
        돌려받은 ``path`` 를 ``POST /api/input`` 의 ``media`` 에 싣는다.

        Body = 파일 바이트(``/api/workspace/upload`` 와 같은 스트리밍 — 크기 상한 없음, 메모리엔
        청크 하나). ``name`` 은 한 조각(디렉토리 없음) — 자리는 서버가 정한다. 파일 머리가 매체 표의
        형식이 아니면 파일을 지우고 400: 확장자는 믿지 않는다. 참조도 청크로 짓는다(``media.make_ref``).
        응답은 ``MediaRef`` dict(경로·mime·크기·바이트·sha256)."""
        if (
            "/" in name
            or "\\" in name
            or name in (".", "..")
            or osdep.file_name_problem(name)
        ):
            raise HTTPException(status_code=400, detail="invalid filename")
        loop = asyncio.get_event_loop()
        dest = await loop.run_in_executor(
            None, _media.fresh_upload_path, server.workspace, name
        )
        await _stream_body_to(request, dest)
        try:
            ref = await loop.run_in_executor(None, _media.make_ref, dest)
        except ValueError as e:
            await loop.run_in_executor(None, dest.unlink)
            raise HTTPException(status_code=400, detail=str(e)) from None
        return JSONResponse(ref.to_dict())

    @app.get("/api/media/support")
    async def media_support():
        """이 방의 모델이 매체 종류마다 보는가 — 종류 표(``media.KINDS``)의 키마다 ``true|false|null``
        (영상 입력 5단계). ``null`` = 아직 모름(그림만 — 등록값 없음·프로브 전). **프로브하지 않는다**:
        그림의 값은 첫 그림 런이 정하고(``vision_support``), 프런트는 런이 끝날 때마다 다시 묻는다.
        📎 는 모든 종류가 ``false`` 일 때만 숨고, 못 보는 종류는 칩 대신 한 줄로 알린다."""
        b = server.binding
        return {
            kind: (binding_knows_kind(b, kind) if b is not None else None)
            for kind in _media.KINDS
        }

    @app.get("/api/workspace/file")
    async def workspace_file(
        request: Request, path: str = Query(..., min_length=1), v: str = ""
    ):
        """워크스페이스 안 **매체**(그림·영상) 하나를 그대로 준다 (v10.60.0, 영상은 5단계) — 사용자·관찰
        카드의 썸네일·플레이어와 원본 보기. 범위는 워크스페이스 전부(사용자 결정) 이되 매체만: 파일 머리가
        알아보는 형식이 아니면 400. 밖이면 400, 없으면 404. ``Range`` 요청은 하니스가 직접 206·416 으로
        답한다(:func:`media_file_response`) — ``<video>`` 의 탐색이 그것으로 일부만 받는다.

        ``v`` (v10.101.0) = 참조의 ``sha256``: 그 내용의 보관본을 주고, 보관본이
        없으면 해시가 맞는 원본만 준다 — 바뀌었으면 404. 카드는 그때의 매체를
        그린다(지금 파일의 새 내용이 옛 카드에 나오지 않는다). ``v`` 가 없으면
        (마크다운 그림 — 참조가 없다) 지금 파일. 해시가 곧 내용이라 ``v`` 는 그대로
        ``ETag`` 이고, 브라우저가 그것을 이미 가졌으면(``If-None-Match``) 파일을 찾지도
        않고 304 다 (v10.194.0 — 방을 다시 그릴 때 썸네일이 다시 내려오지 않는다)."""
        p = server._safe_workspace_path(path)
        etag = f'"{v}"' if v else ""
        if v:
            if not _SHA256_RE.fullmatch(v):
                raise HTTPException(status_code=400, detail="v must be a sha256")
            if _names_etag(request.headers.get("if-none-match"), etag):
                return Response(
                    status_code=304, headers={**_NO_CACHE_HEADERS, "ETag": etag}
                )
            ref = _media.MediaRef(path=str(p), mime="", bytes=0, sha256=v)
            got = _media.resolve_file(ref)
            if isinstance(got, str):
                raise HTTPException(status_code=404, detail=got)
            p = got
        elif not p.is_file():
            raise HTTPException(status_code=404, detail="not found")
        mime = _media.sniff_file(p)
        if mime is None:
            raise HTTPException(status_code=400, detail=_media.NOT_MEDIA)
        return media_file_response(p, mime, request.headers.get("range"), etag=etag)

    # ── Changes 패널 (v10.137.0, docs/snapshot/DESIGN.md §7) ──
    # 얇다: 세션의 스냅샷 저장소(runtime 이 만든 것 — 여기서는 만들지 않는다)의 메서드를
    # 부르고 JSON 으로. git 은 실행기에서 — 큰 워크스페이스의 `add` 가 이벤트 루프(모든
    # 뷰어의 SSE)를 막지 않게. 런 도중에도 부를 수 있다(임시 색인 — snapshot.py 참고).
    def _changes_store():
        store = get_snapshot(server.workspace)
        return store if store is not None and store.enabled else None

    def _changes_off(cause: str, detail: str) -> dict:
        """꺼진 방의 payload — 문장은 ``CHANGES_OFF_TEXT`` 한 곳, 원문은 ``detail``."""
        return {
            "enabled": False,
            "cause": cause,
            "reason": CHANGES_OFF_TEXT[cause],
            "detail": detail,
        }

    def _changes_payload(store) -> dict:
        """다시 센 목록(``store.recount`` — 하위 저장소 기록을 지금과 맞추고 센다).
        저장소가 없으면 runtime 이 남긴 까닭(``snapshot_off``) — 남긴 것이 없으면 이
        프로세스가 저장소를 세운 적이 없는 것이라 ``init_failed``."""
        if store is None:
            off = snapshot_off() or ("init_failed", "no snapshot repository")
            return _changes_off(*off)
        rep = store.recount()
        return _changes_body(store, store.baseline(), rep)

    def _changes_body(store, base, rep) -> dict:
        """기준점과 센 목록으로 응답을 만든다 — 목록을 돌려주는 경로는 모두 이것을 거친다."""
        if base is None:
            return _changes_off("unreadable", "no baseline commit")
        if rep is None:
            return _changes_off("unreadable", store.stats.failure or "git diff failed")
        return {
            "enabled": True,
            "baseline": {"kind": base[1], "when": base[2]},
            # 하위 저장소 안의 항목만 `repo` 를 싣는다 — 워크스페이스 것은 null 로 채운다
            "files": [{"repo": None, **f} for f in rep.files],
            "repos": rep.repos,
            "notices": rep.notices,
        }

    async def _in_executor(fn, *args):
        return await asyncio.get_event_loop().run_in_executor(None, fn, *args)

    @app.get("/api/changes")
    async def changes_list():
        """바뀐 파일 목록과 기준점 — ``{enabled, baseline:{kind, when, commit}, files,
        repos, notices}``. ``files`` 의 하위 저장소 항목은 ``repo``(그 경로)·요약 줄은
        ``summary``, ``repos`` 는 하위 저장소 그룹 머리, ``notices`` 는 기준을 잃은 저장소의
        안내 줄(docs/snapshot/DESIGN.md §8)과 셀 때마다 정하는 안내(커밋 없는 저장소·스냅샷
        실패 — ``dismissable: false``, §9). 스냅샷이 꺼진 방은 ``{enabled: false, cause,
        reason, detail}``(v10.144.2 — ``CHANGES_OFF_TEXT``).
        다시 셀 때 하위 저장소 기록을 지금과 맞춘다(기준 잃음·새 저장소)."""
        return await _in_executor(_changes_payload, _changes_store())

    @app.get("/api/changes/diff")
    async def changes_diff(path: str = Query(..., min_length=1)):
        """기준점 대비 그 파일의 unified diff — ``{path, diff}``. 밖이면 400."""
        store = _changes_store()
        if store is None:
            raise HTTPException(status_code=409, detail="snapshots are off")
        diff, err = await _in_executor(store.change_diff, path)
        if diff is None:
            raise HTTPException(status_code=400, detail=err)
        return {"path": path, "diff": diff}

    @app.post("/api/changes/clear")
    async def changes_clear():
        """지금 디스크를 새 기준점으로 — 목록만 비운다(파일은 그대로). 새 목록과
        ``cleared``(비운 항목 수 — Clear 가 기준으로 찍은 트리로 센 것, 화면 목록이 아니다;
        셀 수 없었으면 null)를 준다. 셈·기준 잡기·새 목록은 ``store.clear`` 한 호출(실행기
        한 번, 디스크 트리 하나) 안이라 다른 뷰어의 Clear·Undo 가 그 사이에 끼지 않는다."""
        store = _changes_store()
        if store is None:
            raise HTTPException(status_code=409, detail="snapshots are off")
        done = await _in_executor(store.clear)
        if done is None:
            raise HTTPException(status_code=500, detail="clear failed")
        base, cleared, rep = done
        return {"cleared": cleared, **_changes_body(store, base, rep)}

    @app.post("/api/changes/notices/dismiss")
    async def changes_dismiss(request: Request):
        """안내 줄 닫기(✕) — 본문 ``{repo}``. 그 안내가 없으면 404. 새 목록을 준다.
        다시 셀 때 하위 저장소 기록을 지금과 맞춘다(기준 잃음·새 저장소)."""
        store = _changes_store()
        if store is None:
            raise HTTPException(status_code=409, detail="snapshots are off")
        body = await _json_object(request)
        repo = body.get("repo")
        if not isinstance(repo, str) or not repo:
            raise HTTPException(
                status_code=400, detail="`repo` must be a non-empty string"
            )
        if not await _in_executor(store.dismiss_notice, repo):
            raise HTTPException(status_code=404, detail="no such notice")
        return await _in_executor(_changes_payload, store)

    @app.post("/api/changes/undo")
    async def changes_undo():
        """마지막 Clear 를 되돌린다(한 단계) — ``{undone, …목록}``.
        다시 셀 때 하위 저장소 기록을 지금과 맞춘다(기준 잃음·새 저장소)."""
        store = _changes_store()
        if store is None:
            raise HTTPException(status_code=409, detail="snapshots are off")
        undone = await _in_executor(store.undo_clear)
        return {"undone": undone, **await _in_executor(_changes_payload, store)}

    @app.get("/api/stream")
    async def stream():
        """SSE event stream. Token-authenticated; multi-viewer (all equal)."""
        conn = WebConnection(id=secrets.token_hex(8))
        return EventSourceResponse(server.stream_events(conn))

    @app.post("/api/agent/{key}/input")
    async def agent_input(key: str, request: Request):
        """teammate 대화 창의 인간 개입 (P4, D8) — 해당 teammate 의 inbox 로
        직접 전송 — 언제나 **새 일감**이다. 열린 질문의 답·닫기는 질문의 길
        (``/api/questions/<q-N>/…``, 6b)로만 들어온다. 이 문답의 회신은 main
        컨텍스트에 배달되지 않는다 (창에만 — 레지스트리의 화자 규칙)."""
        registry = server.agent_registry
        if registry is None:
            raise HTTPException(status_code=503, detail="agent registry not ready")
        body = await _json_object(request)
        content = body.get("content", "")
        if not isinstance(content, str):
            raise HTTPException(status_code=400, detail="content must be a string")
        # ``media`` (v10.61.0): main 과 같은 모양(`media_refs`). 이미지만 있는 일감도 된다(v10.147.2 — 그 전엔 레지스트리가
        # "empty message" 로 거절해 404 였다).
        media = server.media_refs(body.get("media") or [])
        if is_blank_words(content, media):
            raise HTTPException(status_code=400, detail=EMPTY_WORDS)
        author = human_addr(server.renderer.hub.nickname_for(body.get("conn_id")))
        error = registry.request(key, content, author=author, media=media or None)
        if error:
            raise HTTPException(status_code=404, detail=error)
        return JSONResponse({"accepted": True})

    @app.post("/api/questions/{qid}/{action}")
    async def question_action(qid: str, action: str, request: Request):
        """❓ 트레이의 질문 하나 (6b) — ``answer`` (본문 ``content``) 또는 ``close`` (답 없이 닫기). 질문 번호가 묻는 쪽을
        정한다. `user*` 는 하나의 주체라 어느 뷰어든 — 먼저 한 쪽이 닫는다(뒤의 것은 409)."""
        registry = server.agent_registry
        if registry is None:
            raise HTTPException(status_code=503, detail="agent registry not ready")
        body = await _json_object(request)
        author = human_addr(server.renderer.hub.nickname_for(body.get("conn_id")))
        if action == "answer":
            content = body.get("content", "")
            if not isinstance(content, str):
                raise HTTPException(status_code=400, detail="content must be a string")
            if not content.strip():
                raise HTTPException(status_code=400, detail=EMPTY_WORDS)
            error = registry.answer_question(qid, content, by=author)
        elif action == "close":
            error = registry.close_question(qid, by=author)
        else:
            raise HTTPException(status_code=404, detail=f"unknown action '{action}'")
        if error:
            raise HTTPException(status_code=409, detail=error)
        return JSONResponse({"accepted": True})

    @app.post("/api/confirms/{cid}/{action}")
    async def confirm_action(cid: str, action: str, request: Request):
        """❓ 트레이의 확인 하나 (6d) — ``approve``·``allow``·``deny`` (본문 ``note`` 는 남긴 말). 확인 번호가 기다리는
        호출을 정한다. `user*` 는 하나의 주체라 어느 뷰어든 — 먼저 한 쪽이 답한다(뒤의 것은 409)."""
        registry = server.agent_registry
        if registry is None:
            raise HTTPException(status_code=503, detail="agent registry not ready")
        if f"/{action}" not in ACTION_OF:
            raise HTTPException(status_code=404, detail=f"unknown action '{action}'")
        body = await _json_object(request)
        note = body.get("note", "")
        if not isinstance(note, str):
            raise HTTPException(status_code=400, detail="note must be a string")
        author = human_addr(server.renderer.hub.nickname_for(body.get("conn_id")))
        error = registry.answer_confirm(cid, ACTION_OF[f"/{action}"], note, by=author)
        if error:
            raise HTTPException(status_code=409, detail=error)
        return JSONResponse({"accepted": True})

    @app.post("/api/agent/{key}/resume")
    async def agent_resume(key: str):
        """죽은 teammate 를 이전 컨텍스트 그대로 부활 (대화 창의 ↻)."""
        registry = server.agent_registry
        if registry is None:
            raise HTTPException(status_code=503, detail="agent registry not ready")
        error = registry.resume_teammate(key)
        if error:
            code = 409 if "still alive" in error or "limit" in error else 404
            raise HTTPException(status_code=code, detail=error)
        return JSONResponse({"ok": True})

    @app.post("/api/agent/{key}/stop")
    async def agent_stop(key: str):
        """채널 머리의 ■ (v10.142.0) — 그 에이전트의 지금 런만 멈춘다(run 에이전트는 내려온다). 빚진 상대에게
        stopped 회신이 간다. run 은 워커 join(≤2s)을 포함하므로 executor 로."""
        registry = server.agent_registry
        if registry is None:
            raise HTTPException(status_code=503, detail="agent registry not ready")
        loop = asyncio.get_running_loop()
        error = await loop.run_in_executor(None, registry.stop_run, key)
        if error:
            code = 404 if error.startswith("unknown agent") else 409
            raise HTTPException(status_code=code, detail=error)
        return JSONResponse({"ok": True})

    @app.post("/api/agent/{key}/kill")
    async def agent_kill(key: str):
        """teammate 종료 (P4 창의 ✕) — kill 은 worker join(≤2s)을 포함하므로
        이벤트 루프를 막지 않게 executor 로 오프로드."""
        registry = server.agent_registry
        if registry is None:
            raise HTTPException(status_code=503, detail="agent registry not ready")
        loop = asyncio.get_running_loop()
        error = await loop.run_in_executor(None, registry.kill, key)
        if error:
            raise HTTPException(status_code=404, detail=error)
        return JSONResponse({"ok": True})

    @app.post("/api/input")
    async def input_endpoint(request: Request):
        """User chat input → main's box.

        Body shape::

            {"kind": "chat", "content": "...", "media": ["path", ...]}

        Every authenticated connection may send input (no controller gate).
        ``media`` (v10.60.0, optional): workspace paths — normally the ones
        ``/api/media/upload`` returned — re-validated and turned into
        ``MediaRef`` dicts here (:meth:`WebServer.media_refs`); a message may
        be images only (empty ``content``).

        확인 명령(``/approve|/allow|/deny <c-N>``, 6d)은 줄 세우지 않고 이 문에서 바로 답한다 — 기다리는 호출이 막혀
        있어 main 의 차례를 기다리지 않는다. 말풍선과 결과 카드는 다른 명령과 같다.
        """
        body = await _json_object(request)
        kind = body.get("kind")
        if kind != "chat":
            raise HTTPException(status_code=400, detail=f"unknown kind '{kind}'")
        content = body.get("content", "")
        if not isinstance(content, str):
            raise HTTPException(status_code=400, detail="chat content must be a string")
        media = server.media_refs(body.get("media") or [])
        if command_kind(content) == "confirm":
            server.answer_confirm_command(body.get("conn_id"), content, media=media)
            return JSONResponse({"accepted": True})
        # Enqueue (no immediate echo): the message shows in the live queue
        # display until it's dequeued — by the worker to START a run, or by
        # the running loop at a turn boundary to INJECT — at which point it
        # is rendered as a conversation card.
        try:
            server.enqueue(body.get("conn_id"), content, media=media)
        except (
            EmptyWords
        ) as e:  # 글도 이미지도 없다 — 말이 아니다(에이전트 창과 같은 글)
            raise HTTPException(status_code=400, detail=str(e)) from None
        return JSONResponse({"accepted": True})

    @app.post("/api/queue/cancel")
    async def queue_cancel(request: Request):
        """Cancel a still-pending queued message. Body: ``{conn_id, id}`` —
        only the owner (matching ``conn_id``) may cancel; already-dequeued
        messages can't be cancelled. Returns ``{cancelled: bool}``."""
        body = await _json_object(request)
        ok = server.cancel_pending(body.get("conn_id"), str(body.get("id", "")))
        return JSONResponse({"cancelled": ok})

    @app.post("/api/nickname")
    async def set_nickname(request: Request):
        """Set the caller's display nickname. Body: ``{conn_id, name}``. The
        UI pre-fills the assigned fun default; the user edits/confirms."""
        body = await _json_object(request)
        ok = server.renderer.hub.set_nickname(body.get("conn_id"), body.get("name", ""))
        return JSONResponse({"ok": ok})

    @app.post("/api/jobs/stop")
    def stop_job(body: dict):
        """A viewer stops one background job (🧵 chip ■, v10.121.0).

        **Sync ``def`` on purpose**: `JobRegistry.kill` blocks up to
        ``KILL_GRACE_S`` × 2 (TERM, wait, KILL, wait). FastAPI runs a sync handler in
        its thread pool; as ``async def`` it would stall the event loop and every SSE
        stream with it. The stopper's nickname (``conn_id`` → `nickname_for`, unknown →
        "") goes into the owner's job mail: "🧵 job #N stopped by user <name> …" /
        "stopped by a user …".
        Unknown or already finished id → 404; another stop already in progress → 409.
        Returns the updated running-jobs view."""
        reg = get_job_registry()
        if reg is None:
            raise HTTPException(status_code=503, detail="no job registry")
        try:
            job_id = int(body.get("id"))
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400, detail="id must be a job number"
            ) from None
        job = reg.get(job_id)
        if job is None or not job.running:
            raise HTTPException(status_code=404, detail="no such running job")
        name = server.renderer.hub.nickname_for(body.get("conn_id"))
        if not name or name == "?":
            name = ""  # 이름 모름 → "stopped by a user"
        if not reg.kill(job, by=name):
            if not job.running and job.stopped_by is None:
                # 폴링이 먼저 자연 종료를 봤다 — 그 통지가 이미 갔다
                raise HTTPException(status_code=404, detail="the job already finished")
            raise HTTPException(
                status_code=409, detail="the job is already being stopped"
            )
        return {"stopped": True, "id": job_id, "rc": job.rc, "jobs": reg.view()}

    @app.post("/api/stop")
    async def stop(request: Request):
        """Stop the in-flight chat turn at the next turn boundary.

        Sets the worker's ``stop_event`` (same mechanism as Ctrl+C in
        the CLI). ``stopped`` is ``False`` when no turn was active.

        ``scope`` (v10.142.0, 입력창 옆 Stop ▾): ``"main"`` 은 종전 그대로, ``"agents"`` 는 일하는 에이전트
        모두의 런(`AgentRegistry.stop_all_runs` — main 은 계속), ``"all"`` 은 둘 다. 본문이 없으면 ``"main"``.
        ``agents`` 는 멈춘 에이전트 키.
        """
        raw = await request.body()
        scope = (await _json_object(request)).get("scope", "main") if raw else "main"
        if scope not in ("main", "agents", "all"):
            raise HTTPException(
                status_code=400, detail='scope must be "main", "agents" or "all"'
            )
        agents: list[str] = []
        registry = server.agent_registry
        # main 을 먼저 — "all"(Stop everything)의 정지 회신은 main 을 깨우지 않는다(사용자 결정): 쌓였다가
        # 사람의 다음 입력 런에 함께 배달된다. "agents" 의 회신은 계속 도는 main 을 깨운다.
        if scope == "all" and registry is not None:
            registry.main_stop_wakes = (
                False  # main 의 정지 회신도 깨우지 않는다 — 멈추기 앞에
            )
        stopped = server.trigger_stop() if scope != "agents" else False
        if scope != "main" and registry is not None:
            loop = asyncio.get_running_loop()
            agents = await loop.run_in_executor(
                None,
                functools.partial(
                    registry.stop_all_runs, wakes_requesters=scope != "all"
                ),
            )
        return JSONResponse({"stopped": stopped, "agents": agents})

    return app


__all__ = ["WebServer", "create_app"]
