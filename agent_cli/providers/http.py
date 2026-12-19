"""HTTP helper with bounded retry for LLM API calls.

Why this exists
---------------
On-prem LLM servers (vLLM, LM Studio, omlx) occasionally fail with
transient ``requests.ConnectionError`` (server just restarting) or
``requests.Timeout`` (model load is slow on the first call). Retrying
the request one or two times recovers from both without bubbling up to
the user.

Scope: pre-stream only
----------------------
``post_with_retry`` retries only exceptions raised by ``requests.post()``
itself — errors that fire *before* the server starts streaming. Once
``requests.post(stream=True)`` returns a Response, an error while consuming
chunks is out of this helper's scope.

The streaming path adds ONE deliberate re-send for a different failure: a
stream that goes SILENT (``StreamIdleTimeout`` from :func:`interruptible_lines`
after ~10min of no tokens). There the partial is DISCARDED and the whole
request re-sent (the generation restarts — there is no server-side resume), so
no chunks are duplicated. That reconnect loop lives in the provider, not here.

Retryable exceptions
--------------------
- ``requests.Timeout`` (covers ``ConnectTimeout`` and ``ReadTimeout``)
- ``requests.ConnectionError``

Retryable HTTP statuses
-----------------------
Transient gateway errors — ``502``/``503``/``504`` — ARE retried (bounded, on a
budget SEPARATE from the network-error one). A reverse proxy (nginx/caddy) in
front of an on-prem LLM returns these while the upstream is restarting or
overloaded, so a short re-send usually recovers — exactly like
``ConnectionError`` does when connecting directly. The error response is closed
and the request re-sent from scratch (no partial to resume).

Rate limiting — ``429`` (and Anthropic's ``529`` overloaded) — IS retried too
(v10.25.0), on a third budget with a growing wait: the server is saying "not
now", not "never", so the request is re-sent after ``Retry-After`` when the
response names it, else after an exponential pause (2s, 4s, … 64s). This is the
case a shared gateway (LiteLLM in front of a vendor API) hits under load; before
v10.25.0 a single 429 failed the turn and ended the run.

Other HTTP error responses (4xx, a bare 500) are NOT retried — they are raised
via ``raise_for_status_with_body`` by the caller after this function returns and
represent a server decision that retrying won't change. When the 5xx or 429
retries are exhausted the last error response is returned unchanged, so the
caller still surfaces it (with body) exactly as before.

Budgets (fixed)
---------------
- Network errors (Timeout / ConnectionError): ``_DEFAULT_ATTEMPTS`` (10)
  total attempts including the first.
- Transient gateway 5xx (502/503/504): ``_DEFAULT_STATUS_ATTEMPTS`` (3),
  a budget separate from the network one.
- Rate limit (429/529): ``_RATE_LIMIT_ATTEMPTS`` (8), separate again — sharing
  the 5xx budget would spend it in three seconds and defeat the wait.
- Backoff: fixed ``_DEFAULT_DELAY`` (1s) between network/5xx attempts — a
  restarting server only needs headroom, not politeness. Rate-limit attempts
  wait ``Retry-After`` (capped at ``_RETRY_AFTER_CAP``) or the exponential
  schedule above, because there the pause IS the remedy.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests
from urllib3.exceptions import NewConnectionError  # 1.26·2.x 모두에 있다

from agent_cli import osdep
from agent_cli.context.overflow import (
    ContextOverflowError,
    is_context_overflow,
    parse_overflow_amounts,
)
from agent_cli.net_errors import exception_chain, tls_detail
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.runaway import RunawayDetector
from agent_cli.verbose import debug_log

_DEFAULT_ATTEMPTS = 10
_DEFAULT_STATUS_ATTEMPTS = 3
_DEFAULT_DELAY = 1.0
# v8.61.0 — 스트림 **중간** 조기 종료(서버가 종결 청크 없이 소켓을 닫음):
# urllib3 가 "Response ended prematurely" ProtocolError 를 내고 requests 가
# ChunkedEncodingError 로 감싼다. 원인(서버 재시작·프록시 끊김·OOM kill)은
# 스트림 **시작 전**의 ConnectionError 와 같은 부류인데, 그건 위
# _DEFAULT_ATTEMPTS 로 이미 재시도되고 시작 후만 무방비였다.
#
# 예산을 STREAM_MAX_ATTEMPTS(무진전)와 **분리**하는 이유: 무진전은 한 번에
# 수 분을 태우지만 이건 즉시 실패한다. 공유하면 플래핑하는 서버에서 1초 만에
# 4회를 소진하고 끝난다 — 재시도의 값어치가 사라진다. 사용자 노브로도 빼지
# 않는다: 기다릴 시간의 트레이드오프가 아니라 일시적 장애 복구라서
# post_with_retry 의 고정 예산과 같은 성격이다.
_BROKEN_STREAM_ATTEMPTS = 10

# Poll cadence for interrupt during a no-data stream gap (TTFT, between-token
# stalls). Sub-second so a user interrupt feels immediate; not so tight it
# busy-loops.
_INTERRUPT_POLL_SECONDS = 0.2

# Sentinel marking the reader thread has finished (normally or via error).
_STREAM_DONE = object()


def classify_connection_error(exc: BaseException) -> tuple[str, bool] | None:
    """연결 단계 예외의 한 줄 분류 (v10.126.0) — ``(사유, 서버에 닿지 못함)``, 아니면 None.

    requests 의 예외 문자열은 urllib3 스택과 객체 repr(``<urllib3.connection…
    object at 0x…>``)을 통째로 싣는다. 부트의 ``/v1/models`` 조회(`model_check`)와
    LLM 호출의 최종 실패 줄(`loop.llm`)이 같은 분류를 쓴다.

    판정은 ``isinstance`` + 예외 사슬(``net_errors.exception_chain``)이다. 이름 부분
    문자열로 가르면 **연결된 뒤 끊긴 것**(받고 바로 닫는 서버 — ``ConnectionError`` →
    ProtocolError → ``ConnectionResetError``)까지 "못 닿음" 이 된다 — 서버는 있다.
    순서가 뜻이다: requests 2.x 에서 ``SSLError``·``ConnectTimeout``·``ProxyError`` 는
    ``ConnectionError`` 의 하위 클래스다.

    둘째 값은 "연결 자체가 안 됐다"(TLS·DNS·연결 거부·그 밖의 연결 수립 실패): 서버가
    꺼졌거나 주소가 틀렸다. 타임아웃·프록시·연결 뒤 끊김은 단정하지 않는다(False)."""
    exc_mod = requests.exceptions
    if isinstance(exc, exc_mod.SSLError):
        return f"TLS error: {tls_detail(exc)}", True
    if isinstance(exc, exc_mod.Timeout):
        return "no response (timeout)", False
    if isinstance(exc, exc_mod.ProxyError):
        return "proxy error", False
    if isinstance(exc, exc_mod.ConnectionError):
        chain = list(exception_chain(exc))
        if any(isinstance(e, socket.gaierror) for e in chain):
            return "host not found", True
        if any(isinstance(e, ConnectionRefusedError) for e in chain):
            return "connection refused", True
        if any(isinstance(e, NewConnectionError) for e in chain):
            return "cannot connect", True
        return "connection closed by the server", False
    return None


def raise_for_status_with_body(r: requests.Response, max_body: int = 1000) -> None:
    """Like ``r.raise_for_status()`` but the raised ``HTTPError`` message INCLUDES
    the response body.

    ``requests.raise_for_status()`` produces a body-less message
    (``"400 Client Error: Bad Request for url: ..."``), which drops the very
    text the runtime needs: on a context-overflow 400, omlx/mlx-lm name the
    limit in the BODY (``"...tokens exceeds max context window of N tokens"``).
    The loop's reactive recovery checks ``is_context_overflow(str(error))`` to
    shrink-and-retry — with the body dropped it never recognises the overflow
    and a recoverable 400 hard-fails instead. Including the body restores that
    path.

    Wraps ``raise_for_status()`` (rather than inspecting ``status_code``) so the
    success path is untouched — for a streaming 200 we never read ``r.text``
    (which would consume the stream); ``r.text`` is read ONLY in the error
    branch, where the server has already sent a complete error body, not a
    stream."""
    try:
        r.raise_for_status()
    except requests.HTTPError as e:
        body = (r.text or "").strip()
        if not body:
            raise
        # Provider boundary: this is the ONE place that knows both the HTTP
        # status and the body. Promote a 400 overflow to a typed error so the
        # loop never has to string-match arbitrary exceptions — a false match
        # there destroyed history via force_fit (AUDIT-2026-08-09.md L-1).
        if r.status_code == 400 and is_context_overflow(body):
            actual, limit = parse_overflow_amounts(body)
            raise ContextOverflowError(actual, limit, body[:max_body]) from e
        raise requests.HTTPError(f"{e}: {body[:max_body]}", response=r) from e


def make_stream_patient(r: requests.Response, read_timeout: float) -> None:
    """After a streaming ``post()`` returns (headers received), relax the socket
    read timeout to ``read_timeout`` so BODY reads block patiently.

    The streaming post uses a short read timeout (e.g. 30s) only to bound the
    header wait. A single requests timeout governs both the header read AND
    every body read (verified: a 5s post timeout makes ``iter_lines`` raise at
    5s on a body stall), so without this the 30s would also kill a slow-but-alive
    generation. We reach into the urllib3 socket and re-set its timeout once
    headers are in hand; the poll-loop idle detector then owns body stalls.

    Best-effort: the socket is a urllib3 private attribute, so on any drift we
    leave the timeout as-is (the short post timeout becomes the body backstop —
    stalls then fail fast instead of patiently, never a 20min hang)."""
    try:
        r.raw._connection.sock.settimeout(read_timeout)  # type: ignore[attr-defined]
    except Exception as e:  # pragma: no cover - urllib3 internals drift
        debug_log(
            f"[stream] could not relax socket timeout ({type(e).__name__}); "
            "body reads keep the post read timeout"
        )


class StreamIdleTimeout(Exception):
    """A streaming response went silent for too long (no token for
    ``idle_threshold * max_idle_ticks`` seconds). Raised by
    :func:`interruptible_lines` AFTER closing the response, so the caller can
    reconnect + re-send the request (the generation is restarted — there is no
    server-side resume). Distinct from ``requests.Timeout`` so the caller's
    reconnect loop can tell a stall apart from a connect failure."""

    def __init__(self, idle_seconds: float):
        self.idle_seconds = idle_seconds
        super().__init__(f"stream idle for {idle_seconds:.0f}s")


# Timeout subsumes ConnectTimeout and ReadTimeout. ConnectionError covers
# TCP-level failures (refused, reset) before any HTTP status arrives.
_RETRYABLE: tuple[type[BaseException], ...] = (
    requests.Timeout,
    requests.ConnectionError,
)

# Transient gateway errors from a reverse proxy (nginx/caddy) in front of an
# on-prem LLM server: the upstream is momentarily down/restarting/overloaded, so
# a bounded re-send usually recovers — unlike 4xx (bad request) or a bare 500.
_RETRYABLE_STATUS: frozenset[int] = frozenset({502, 503, 504})

# v10.25.0 — 속도 제한. 429 는 표준, 529 는 Anthropic 의 "overloaded" (같은
# 뜻: 지금은 안 되니 잠시 뒤에). 공유 게이트웨이(LiteLLM) 뒤에서 여러 사용자가
# 한 벤더 키를 나눠 쓰면 부하 때 흔히 맞는데, 종전엔 4xx 라 바로 턴 실패 →
# 런 종료였다. 예산을 5xx 와 **분리**하는 이유는 위 _BROKEN_STREAM_ATTEMPTS
# 와 같다: 1초 간격 3회로는 제한 창(보통 수십 초)을 넘기지 못한다.
_RATE_LIMIT_STATUS: frozenset[int] = frozenset({429, 529})
_RATE_LIMIT_ATTEMPTS = 8
# Retry-After 가 없을 때의 대기: 2·4·8·…·64초 (7번 기다리면 총 ≈3분).
_RATE_LIMIT_BASE_DELAY = 2.0
_RATE_LIMIT_MAX_DELAY = 64.0
# 서버가 준 Retry-After 는 따르되 이 이상은 기다리지 않는다 — 잘못 설정된
# 게이트웨이의 한 시간짜리 값에 런을 묶어 두지 않기 위해.
_RETRY_AFTER_CAP = 120.0


def retry_after_seconds(r: requests.Response) -> float | None:
    """``Retry-After`` 헤더를 초로 읽는다 — 정수 초 또는 HTTP-date 둘 다.
    없거나 읽을 수 없으면 None (호출자가 지수 대기로 넘어간다). 음수(과거
    날짜)는 0, 상한은 ``_RETRY_AFTER_CAP``."""
    try:
        raw = r.headers.get("Retry-After")
    except Exception:  # 헤더 객체가 없는 모의 응답 등
        return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    raw = raw.strip()
    if raw.isdigit():
        seconds = float(raw)
    else:
        try:
            when = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, min(seconds, _RETRY_AFTER_CAP))


def _rate_limit_delay(r: requests.Response, failures: int) -> float:
    """``failures`` 번째 속도 제한 응답 뒤에 기다릴 초: 서버의 Retry-After
    가 있으면 그것, 없으면 2·4·8·… (상한 ``_RATE_LIMIT_MAX_DELAY``)."""
    server = retry_after_seconds(r)
    if server is not None:
        return server
    return min(_RATE_LIMIT_BASE_DELAY * 2 ** (failures - 1), _RATE_LIMIT_MAX_DELAY)


# 스트림 본문이 끝까지 오지 않고 끊긴 경우. requests 는 urllib3 ProtocolError
# (종결 청크 없는 EOF / IncompleteRead)를 ChunkedEncodingError 로, 디코딩
# 중단은 ContentDecodingError 로 감싼다 — 둘 다 RequestException 직계라
# ConnectionError 계열 검사에 걸리지 않는다(그래서 종전엔 런이 죽었다).
_BROKEN_STREAM: tuple[type[BaseException], ...] = (
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ContentDecodingError,
)


def _sleep_unless_stopped(
    seconds: float, interrupt_check: Callable[[], bool] | None
) -> None:
    """Pause ``seconds`` — with ``interrupt_check``, in ``_INTERRUPT_POLL_SECONDS``
    slices that end as soon as it is true. Without it, one plain sleep."""
    if interrupt_check is None:
        time.sleep(seconds)
        return
    deadline = time.monotonic() + seconds
    while not interrupt_check():
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(_INTERRUPT_POLL_SECONDS, left))


def post_with_retry(
    post_fn: Callable[..., requests.Response],
    url: str,
    *,
    retry_statuses: frozenset[int] = _RETRYABLE_STATUS,
    interrupt_check: Callable[[], bool] | None = None,
    **kwargs,
) -> requests.Response | None:
    """Invoke ``post_fn(url, **kwargs)`` with bounded retry on network errors,
    on transient gateway ``5xx`` responses and on rate limiting.

    Three independent budgets: ``_DEFAULT_ATTEMPTS`` (10) for
    ``Timeout``/``ConnectionError`` raised *before* any status arrives,
    ``_DEFAULT_STATUS_ATTEMPTS`` (3) for a response whose status is in
    ``retry_statuses`` (default 502/503/504) — both pausing ``_DEFAULT_DELAY``
    (1s) — and ``_RATE_LIMIT_ATTEMPTS`` (8) for ``_RATE_LIMIT_STATUS``
    (429/529), pausing ``Retry-After`` or an exponential 2s→64s.

    When a status budget is exhausted the last error response is returned
    unchanged — the caller's ``raise_for_status_with_body`` then surfaces it
    (with body). Any other status (2xx, other 4xx, bare 500) returns
    immediately.

    ``post_fn`` is passed in explicitly (not imported from ``requests``
    here) so that existing test patches of
    ``agent_cli.providers.{name}.requests.post`` continue to intercept
    the call — the provider module still owns the ``requests`` name and
    passes its own ``requests.post`` attribute to this helper.

    ``interrupt_check`` (the caller's stop predicate, the same one the stream
    read polls): once it is true nothing more is sent — it is checked before
    every send, and the pauses between attempts end at the next poll — and
    ``None`` is returned. A request already sent is not cut short.
    """
    # Lazy import: keeps this module loadable during test collection
    # even if the render subsystem isn't fully wired.
    from agent_cli.render import render_status

    attempts = _DEFAULT_ATTEMPTS
    status_attempts = _DEFAULT_STATUS_ATTEMPTS
    delay = _DEFAULT_DELAY
    last_exc: BaseException | None = None
    net_failures = 0
    status_failures = 0
    rate_failures = 0

    while True:
        if interrupt_check is not None and interrupt_check():
            debug_log(f"[retry] stop is set; not sending to {url}")
            return None
        try:
            r = post_fn(url, **kwargs)
        except _RETRYABLE as e:
            last_exc = e
            net_failures += 1
            if net_failures >= attempts:
                break
            render_status(
                "running",
                f"LLM request failed ({type(e).__name__}) — "
                f"retrying ({net_failures + 1}/{attempts})",
            )
            debug_log(
                f"[retry] {type(e).__name__} on {url}: "
                f"attempt {net_failures}/{attempts} failed; sleeping {delay}s"
            )
            _sleep_unless_stopped(delay, interrupt_check)
            continue

        # A response arrived. Transient gateway 5xx (502/503/504) is re-sent on
        # its own budget; every other status returns to the caller.
        if retry_statuses and r.status_code in retry_statuses:
            status_failures += 1
            if status_failures >= status_attempts:
                debug_log(
                    f"[retry] HTTP {r.status_code} on {url}: exhausted "
                    f"{status_attempts} attempts; surfacing to caller"
                )
                return r
            r.close()  # discard the error response before re-sending
            render_status(
                "running",
                f"LLM request failed (HTTP {r.status_code}) — "
                f"retrying ({status_failures + 1}/{status_attempts})",
            )
            debug_log(
                f"[retry] HTTP {r.status_code} on {url}: "
                f"attempt {status_failures}/{status_attempts} failed; "
                f"sleeping {delay}s"
            )
            _sleep_unless_stopped(delay, interrupt_check)
            continue

        # Rate limited: wait as long as the server asks (or back off) and
        # re-send — on its own budget, since the wait is the whole point.
        if r.status_code in _RATE_LIMIT_STATUS:
            rate_failures += 1
            if rate_failures >= _RATE_LIMIT_ATTEMPTS:
                debug_log(
                    f"[retry] HTTP {r.status_code} on {url}: exhausted "
                    f"{_RATE_LIMIT_ATTEMPTS} attempts; surfacing to caller"
                )
                return r
            wait = _rate_limit_delay(r, rate_failures)
            r.close()
            render_status(
                "running",
                f"LLM rate limited (HTTP {r.status_code}) — retrying in "
                f"{wait:.0f}s ({rate_failures + 1}/{_RATE_LIMIT_ATTEMPTS})",
            )
            debug_log(
                f"[retry] HTTP {r.status_code} on {url}: attempt "
                f"{rate_failures}/{_RATE_LIMIT_ATTEMPTS} rate limited; "
                f"sleeping {wait:.1f}s"
            )
            _sleep_unless_stopped(wait, interrupt_check)
            continue

        return r

    # Network-error retries exhausted — surface the last exception to the caller.
    render_status(
        "error",
        f"LLM request failed after {attempts} attempts: {type(last_exc).__name__}",
    )
    debug_log(f"[retry] exhausted {attempts} attempts on {url}: {last_exc}")
    assert last_exc is not None
    raise last_exc


class ProgressClock:
    """스트림 '진전'(실제 토큰/종결 이벤트) 시각의 공유 시계 (P3, v8.55.0).

    ``run_sse_stream`` 이 내용 있는 이벤트에서만 ``touch()`` 하고,
    ``interruptible_lines`` 는 ``elapsed()`` 로 유휴를 잰다 — keep-alive
    프레임(빈 delta chunk·SSE 주석·공백 framing)은 줄이지만 진전이 아니므로
    시계를 되감지 못한다. 서버가 생성을 멈춘 채 keep-alive 만 보내는
    hang(omlx 실측 2회, 각 14~15분 손실 + 태스크 0점)이 이것으로 비로소
    감지되어 기존 StreamIdleTimeout → 재전송 경로를 탄다."""

    __slots__ = ("_last",)

    def __init__(self) -> None:
        self._last = time.monotonic()

    def touch(self) -> None:
        self._last = time.monotonic()

    def elapsed(self) -> float:
        return time.monotonic() - self._last


def _abort(r: requests.Response) -> None:
    """흐름을 끊고 응답을 닫는다 — 읽는 스레드의 막힌 소켓 읽기를 먼저 풀고(`osdep.unblock_socket_read`), 그다음 닫는다. 본문이 한 바이트도
    오지 않는 동안(프리필) 읽는 스레드는 소켓 읽기에 막힌 채 응답의 읽기 잠금을 쥐고 있어, 그대로 닫으면 첫 바이트가 올
    때까지 닫기가 그 잠금을 기다린다. 소켓은 urllib3 의 비공개 속성이라(`make_stream_patient` 와 같은 길) 닿지 않거나
    이미 닫혔으면 끊지 않고 닫기만 한다(종전 동작)."""
    try:
        osdep.unblock_socket_read(r.raw._connection.sock)  # type: ignore[attr-defined]
    except Exception:
        pass
    r.close()


def interruptible_lines(
    r: requests.Response,
    interrupt_check: Callable[[], bool] | None = None,
    poll_interval: float = _INTERRUPT_POLL_SECONDS,
    idle_threshold: float | None = None,
    max_idle_ticks: int | None = None,
    on_idle: Callable[[int, float], None] | None = None,
    progress_clock: ProgressClock | None = None,
) -> Iterator[bytes]:
    """Yield SSE lines from a streaming response, but stay interruptible even
    when no data is arriving, and surface / bound a stalled stream.

    ``r.iter_lines()`` blocks waiting for the next byte, so polling a flag
    "per chunk" never fires during a no-data gap — most importantly the TTFT
    window before the first generated token (a large prompt can stall here for
    seconds). Setting a socket read timeout doesn't help: ``requests`` treats a
    read timeout as terminal and the stream can't be resumed.

    So the blocking read runs in a daemon reader thread that pushes lines to a
    queue; this generator polls the queue with ``poll_interval`` and, on each
    empty poll, (1) checks ``interrupt_check`` — on interrupt it shuts the socket
    down and closes ``r`` (`_abort` — unblocking the reader's ``recv`` even when no
    byte has arrived) and stops yielding; the caller detects it
    by re-checking ``interrupt_check()`` after the loop — and (2) measures idle
    time. Because the reader stays blocked (no socket read timeout) the
    connection survives across idle gaps, so we can keep waiting.

    Idle handling (when ``idle_threshold`` is set): every ``idle_threshold``
    seconds of NO data fires ``on_idle(tick, seconds)`` (a UI "still waiting"
    notice); the counter resets the moment a line arrives. After
    ``max_idle_ticks`` consecutive idle intervals the response is closed and
    :class:`StreamIdleTimeout` is raised so the caller can reconnect + re-send.
    Interrupt takes precedence over idle (checked first each poll).

    Without ``interrupt_check`` or ``idle_threshold`` this is a plain
    pass-through over ``iter_lines()`` (no thread). Genuine stream errors raised
    by ``iter_lines`` are propagated; the error caused by our own ``r.close()``
    (interrupt or idle-timeout) is not (we return / raise first).
    """
    if interrupt_check is None and idle_threshold is None:
        yield from r.iter_lines()
        return

    q: queue.Queue = queue.Queue()
    err: list[BaseException] = []

    def _reader() -> None:
        try:
            for line in r.iter_lines():
                q.put(line)
        except BaseException as e:  # incl. the error from our own r.close()
            err.append(e)
        finally:
            q.put(_STREAM_DONE)

    threading.Thread(target=_reader, daemon=True).start()

    last_data = time.monotonic()
    idle_ticks = 0

    def _idle_check() -> None:
        # 유휴 기준 (P3, v8.55.0): ``progress_clock`` 이 주어지면 "마지막
        # **진전** 이후"(keep-alive 무시), 아니면 종전대로 "마지막 줄 수신
        # 이후". 진전이 있으면 시계가 되감기므로 틱을 재무장한다.
        nonlocal idle_ticks
        if idle_threshold is None:
            return
        idle = (
            progress_clock.elapsed()
            if progress_clock is not None
            else time.monotonic() - last_data
        )
        if idle < idle_threshold * idle_ticks:
            idle_ticks = int(idle // idle_threshold)
        if idle >= idle_threshold * (idle_ticks + 1):
            idle_ticks += 1
            if on_idle is not None:
                on_idle(idle_ticks, idle)
            if max_idle_ticks is not None and idle_ticks >= max_idle_ticks:
                _abort(r)
                raise StreamIdleTimeout(idle)

    while True:
        if interrupt_check is not None and interrupt_check():
            _abort(r)  # 읽는 스레드의 막힌 recv 를 풀고 닫는다
            return
        try:
            item = q.get(timeout=poll_interval)
        except queue.Empty:
            _idle_check()
            continue
        # A line arrived → the TRANSPORT is alive; with a progress clock the
        # idle window is about tokens, so keep-alive floods must not skip the
        # check (they can starve the Empty branch entirely).
        last_data = time.monotonic()
        if progress_clock is None:
            idle_ticks = 0
        else:
            _idle_check()
        if item is _STREAM_DONE:
            if err:
                raise err[0]
            return
        yield item


# ── 공용 SSE 스트림 러너 (C6, v4.48.0) ─────────────────────────────
# openai/anthropic 두 provider 가 ~70% 동일한 스트림 골격(라인 순회·idle
# notice/타임아웃·"data:" 파싱·누산·타이밍·degeneration 조기종료·interrupt
# 라벨링)을 복제하고 있었고, idle 처리·JSONDecodeError 관용은 openai/
# anthropic 한쪽에만 있는 비대칭까지 있었다. 골격을 여기(이미
# post_with_retry 를 공유하는 인프라 계층)로 수렴 — provider 는 자기
# 이벤트 shape 해석(map_payload)만 소유한다. dialect self-contained
# 규율과 같은 정신: 독립 진화가 필요한 부분(이벤트 shape)만 provider 에.


@dataclass
class StreamEvent:
    """``map_payload`` 가 payload dict 하나를 정규화해 돌려주는 이벤트.

    text/thinking 은 델타(누산은 골격 소유), usage_fields 는 provider 별
    usage 키 dict(골격이 누적 merge — 나중 값이 이김), stop_reason 은
    발견 시 설정, done=True 는 명시 종료.
    """

    text: str = ""
    thinking: str = ""
    stop_reason: str | None = None
    usage_fields: dict | None = None
    done: bool = False
    #: v10.1.5: 서버 tool parser 가 빼낸 호출 조각(OpenAI 스트리밍 ``delta.tool_calls``)
    #: — ``[{"index", "id", "name", "arguments"}]``, arguments 는 조각 문자열.
    tool_call_deltas: list[dict] | None = None
    #: v10.20.0: 서버가 스트림 안에 보낸 오류의 사유(``stop_reason`` 과 함께)
    stop_detail: str = ""


@dataclass
class StreamAccum:
    """골격의 누산 결과 — provider 가 usage/LLMResponse 로 조립한다."""

    content: str = ""
    thinking: str = ""
    stop_reason: str | None = None
    #: v10.10.0: 합성 stop_reason 의 사유 — "runaway" 면 감지 규칙 이름
    stop_detail: str = ""
    usage_fields: dict = field(default_factory=dict)
    ttft_ns: int = 0
    decode_ns: int = 0
    #: v10.1.5: index → {"id", "name", "arguments"(조각 이어붙임)} — 서버가 빼낸 호출
    tool_calls: dict = field(default_factory=dict)


def stream_with_reconnect(
    url, *, headers, body, handle_stream, max_attempts=None, interrupt_check=None
):
    """스트리밍 POST + idle 재연결 루프 — 양 provider 공용 (v8.41.0,
    리뷰 §4.2: 28행 복붙 2벌의 단일화; 동작은 바이트 동일).

    post ``LLM_STREAM_TIMEOUT``(헤더 바운드) → 소켓 patient 리셋 →
    ``handle_stream(r)``. ``StreamIdleTimeout``(장기 침묵) 시 재연결 알림
    렌더 후 재전송, **총** ``max_attempts`` 회(첫 전송 포함) 소진 후 raise.

    ``max_attempts`` 는 세션 노브(``CallSettings.stream_max_attempts``);
    None 이면 ``STREAM_MAX_ATTEMPTS`` 기본값 (v8.60.0).

    **v8.61.0**: 스트림 중간 조기 종료(``_BROKEN_STREAM`` — 서버가 종결 청크
    없이 소켓을 닫음)도 재전송한다. 예산은 무진전과 **별개**인 고정 상수
    ``_BROKEN_STREAM_ATTEMPTS``(+1초 간격) — 이유는 그 상수 주석 참조.
    재전송 전에는 항상 ``render_stream_reset()`` 으로 부분 출력을 걷는다:
    재전송은 생성을 처음부터 다시 하므로(서버측 resume 없음) 남겨두면 새
    출력이 옛 부분 뒤에 이어붙어 보인다.

    ``interrupt_check``(호출자의 정지 술어 — 스트림 읽기가 보는 것과 같은 것)가 참이면 더 보내지
    않는다: 보내기 전마다 ``post_with_retry`` 가 보고, 재전송 사이 쉼도 그 술어로 끊긴다. 보내지
    않고 나올 때는 스트림 도중 정지와 같은 모양 — ``stop_reason`` "interrupted" 인 빈 응답이다."""
    from agent_cli.constants import (
        LLM_READ_TIMEOUT,
        LLM_STREAM_TIMEOUT,
        STREAM_MAX_ATTEMPTS,
    )

    attempts = (
        STREAM_MAX_ATTEMPTS if max_attempts is None else max(1, int(max_attempts))
    )
    from agent_cli.render import render_stream_reset, render_stream_stall

    # 두 카운터가 **독립**인 이유는 실패의 시간 척도가 두 자릿수 다르기
    # 때문이다: 무진전은 시도당 수 분, 조기 종료는 즉시. 하나로 합치면 한쪽이
    # 다른 쪽의 예산을 순식간에 먹는다. 둘 다 각 except 절에서 증가하므로
    # 총 반복은 attempts + _BROKEN_STREAM_ATTEMPTS 로 유계다.
    stalls = 0
    broken = 0
    while True:
        r = post_with_retry(
            requests.post,
            url,
            headers=headers,
            json=body,
            timeout=LLM_STREAM_TIMEOUT,
            stream=True,
            interrupt_check=interrupt_check,
        )
        if r is None:  # 정지가 섰다 — 보내지 않았다
            render_stream_stall(kind="clear", attempt=stalls + 1, attempts=attempts)
            return LLMResponse(content="", stop_reason="interrupted")
        raise_for_status_with_body(r)
        make_stream_patient(r, LLM_READ_TIMEOUT)
        try:
            # 시도 좌표는 이 루프만 안다 → 대기 줄이 n/N 을 표시할 수 있게
            # handle_stream 으로 내려보낸다.
            result = handle_stream(r, attempt=stalls + 1, attempts=attempts)
        except StreamIdleTimeout:
            stalls += 1
            if stalls >= attempts:
                # 시도 소진 — 제자리 대기 줄을 정리한 뒤 전파한다.
                render_stream_stall(kind="clear", attempt=stalls, attempts=attempts)
                raise
            # 전이(드묾) — 제자리 갱신이 아니라 기록으로 남는다. 카운터는
            # **다음** 시도 번호: 사용자가 보는 건 "이제 몇 번째를 시작하나".
            render_stream_stall(kind="resend", attempt=stalls + 1, attempts=attempts)
            render_stream_reset()
        except _BROKEN_STREAM as e:
            broken += 1
            if broken >= _BROKEN_STREAM_ATTEMPTS:
                render_stream_stall(kind="clear", attempt=stalls + 1, attempts=attempts)
                raise
            render_stream_stall(
                kind="broken", attempt=broken, attempts=_BROKEN_STREAM_ATTEMPTS
            )
            debug_log(f"[stream] broken mid-stream ({type(e).__name__}: {e}) — resend")
            render_stream_reset()
            # 서버가 재시작 중일 수 있으므로 한 박자 쉰다 (post_with_retry 동일).
            _sleep_unless_stopped(_DEFAULT_DELAY, interrupt_check)
        except BaseException:
            # 중단·에러로 빠져나갈 때도 제자리 줄을 남기지 않는다.
            render_stream_stall(kind="clear", attempt=stalls + 1, attempts=attempts)
            raise
        else:
            render_stream_stall(kind="clear", attempt=stalls + 1, attempts=attempts)
            return result


# degeneration 조기종료 검사창 (v8.41.0 — 리뷰 §4.2 효율): 러너웨이는 같은
# 시그니처의 조밀 반복이라 최근 tail 만 봐도 ≥2 히트가 즉시 잡힌다. 종전엔
# 트리거 문자가 있는 청크마다 누적 전체를 재검사해 xml_fc("<" 트리거 —
# 코드 출력에 흔함) 장출력에서 O(n²) 이었다. 턴-종료 후의 전체-텍스트
# 라벨링(dispatch 의 is_degenerate(llm_text))은 종전 그대로 전문 검사.
_DEGEN_WINDOW = 4096


def _tail_text(parts: list[str], window: int) -> str:
    """누적 조각 리스트의 마지막 ``window`` 문자 — 뒤에서부터 필요한
    조각만 join (트리거 청크에서만 호출되는 O(window) 경로)."""
    take: list[str] = []
    size = 0
    for part in reversed(parts):
        take.append(part)
        size += len(part)
        if size >= window:
            break
    return "".join(reversed(take))[-window:]


def run_sse_stream(
    r,
    on_chunk,
    *,
    map_payload,
    degeneration_check=None,
    degeneration_trigger="#",
    interrupt_check=None,
    idle_timeout_s: int | None = None,
    on_thinking=None,
    on_tool_call=None,
    attempt: int = 1,
    attempts: int = 1,
) -> StreamAccum:
    """SSE 스트림 공용 골격 — 양 provider 동형 보장 지점.

    ``idle_timeout_s`` (P3, v8.55.0): 무진전 한도 — None=기본(30s×20틱),
    0=감지 끔, N초=사용자값(CallSettings 경유). 유휴는 ProgressClock 기준
    (마지막 실제 토큰 이후)이라 keep-alive 로는 연명되지 않는다.

    소유: ``interruptible_lines`` 순회(**idle notice + StreamIdleTimeout
    을 양 provider 에 동일 적용** — 이전엔 openai 만), ``data: `` 프리픽스
    파싱, ``[DONE]`` 관용(SSE 관례), **JSONDecodeError 관용(스킵)** —
    이전엔 anthropic 만, content/thinking 누산, t_first/ttft 타이밍,
    degeneration ``'#'`` 게이트 조기종료(``r.close()``), 루프 후
    interrupt 재확인 라벨링.

    ``map_payload(data: dict) -> StreamEvent | None`` 이 provider 몫 —
    None 은 "이 payload 무시".

    ``on_tool_call(text)`` (v10.70.0): 서버가 구조로 보내는 도구 호출 조각(이름·
    인자 문자열)을 렌더러의 진행 카운터로 — native_fc 에서 긴 호출을 쓰는 동안
    content 가 0 이라 무진전처럼 보이던 것을 메운다. transcript 에는 싣지 않는다
    (누산은 종전대로 ``acc.tool_calls``).
    """
    import time as _time

    from agent_cli.constants import STREAM_IDLE_MAX_TICKS, STREAM_IDLE_THRESHOLD

    if idle_timeout_s is None:
        idle_threshold: float | None = STREAM_IDLE_THRESHOLD
        max_ticks: int | None = STREAM_IDLE_MAX_TICKS
    elif idle_timeout_s <= 0:
        idle_threshold = None
        max_ticks = None
    else:
        idle_threshold = STREAM_IDLE_THRESHOLD
        # float-안전 ceil (테스트가 threshold 를 소수로 패치할 수 있음)
        max_ticks = max(1, int(-(-float(idle_timeout_s) // STREAM_IDLE_THRESHOLD)))

    acc = StreamAccum()
    runaway = RunawayDetector()
    # 리스트 누적 + 종료 시 1회 join (v8.41.0 — 리뷰 §4.2 효율): 인스턴스
    # 속성 str += 는 CPython 의 로컬-변수 최적화 밖이라 장출력에서 O(n²).
    content_parts: list[str] = []
    thinking_parts: list[str] = []
    t0 = _time.perf_counter_ns()
    t_first = 0

    def _on_idle(tick: int, seconds: float) -> None:
        """반복 대기 — 렌더러가 제자리 갱신할 수 있게 **구조화**해 넘긴다
        (v8.60.0). 종전엔 여기서 문자열을 조립해 ``status`` 로 보냈고, 웹엔
        그 리스너가 없어 통째로 드롭됐다."""
        from agent_cli.render import render_stream_stall

        render_stream_stall(
            kind="wait",
            elapsed_s=seconds,
            limit_s=(max_ticks or 0) * STREAM_IDLE_THRESHOLD,
            attempt=attempt,
            attempts=attempts,
        )

    clock = ProgressClock()
    # v10.1.6: 원문 스트림 덤프 — ``AGENT_CLI_DUMP_STREAM=<파일>`` 이면 서버가 보낸
    # 줄을 해석 전에 그대로 덧붙인다(호출마다 구분선). verbose 는 해석 결과만 담아
    # "content 가 비었다" 의 원인(서버가 어느 필드로 보냈나)을 못 보여 줬다.
    dump_path = os.environ.get("AGENT_CLI_DUMP_STREAM", "")
    dump = None
    if dump_path:
        try:
            dump = open(dump_path, "a", encoding="utf-8", newline="\n")  # noqa: SIM115 — 루프 내내 열어 둔다
            dump.write(f"\n### stream {datetime.now(timezone.utc).isoformat()}\n")
        except OSError:
            dump = None
    for line in interruptible_lines(
        r,
        interrupt_check,
        idle_threshold=idle_threshold,
        max_idle_ticks=max_ticks,
        on_idle=_on_idle,
        progress_clock=clock,
    ):
        if not line:
            continue
        line_str = line.decode("utf-8") if isinstance(line, bytes) else line
        if dump is not None:
            dump.write(line_str + "\n")
        if not line_str.startswith("data: "):
            continue
        payload = line_str[6:]
        if payload == "[DONE]":  # SSE 관례 종료 (openai 계열)
            break
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            continue  # 깨진 라인 관용 — 스트림 전체를 죽이지 않는다

        ev = map_payload(data)
        if ev is None:
            continue
        if (
            ev.usage_fields
            or ev.thinking
            or ev.text
            or ev.stop_reason
            or ev.done
            or ev.tool_call_deltas
        ):
            # 실제 진전 — keep-alive(빈 delta) 프레임은 여기 도달하지 못한다.
            clock.touch()
        if ev.usage_fields:
            acc.usage_fields.update(ev.usage_fields)
        if ev.tool_call_deltas:
            # 서버가 content 대신 구조화해 보낸 호출 — 조각을 index 별로 모은다.
            # content 가 비어 NO_OUTPUT 이 되던 경로의 스트리밍판 (v10.1.5).
            if not t_first:
                t_first = _time.perf_counter_ns()
            for d in ev.tool_call_deltas:
                slot = acc.tool_calls.setdefault(
                    d.get("index", 0), {"id": "", "name": "", "arguments": ""}
                )
                if d.get("id"):
                    slot["id"] = d["id"]
                if d.get("name"):
                    slot["name"] = d["name"]
                if d.get("arguments"):
                    slot["arguments"] += d["arguments"]
                if on_tool_call is not None:
                    piece = (d.get("name") or "") + (d.get("arguments") or "")
                    if piece:
                        on_tool_call(piece)  # 진행 가시화 (v10.70.0)
        if ev.thinking:
            thinking_parts.append(ev.thinking)
            if on_thinking is not None:
                on_thinking(ev.thinking)  # P5: 사고 진행 가시화 (v8.56.0)
        if ev.text:
            if not t_first:
                t_first = _time.perf_counter_ns()
            content_parts.append(ev.text)
            on_chunk(ev.text)
            # Early-stop format runaway. 게이트 문자는 wire shape 소유
            # (P0-4 — json_fc "#" 헤더 / xml_fc "<" 태그): 러너웨이 시그니처가
            # 가능해진 시점에만 predicate(regex) 실행. 검사 대상은 최근
            # ``_DEGEN_WINDOW`` tail — 러너웨이(조밀 반복)는 tail 로 충분하고
            # 누적-전체 재검사의 O(n²) 를 피한다 (턴-종료 후 라벨링은
            # dispatch 가 전문 검사 — 종전 그대로).
            if (
                degeneration_check is not None
                and degeneration_trigger in ev.text
                and degeneration_check(_tail_text(content_parts, _DEGEN_WINDOW))
            ):
                acc.stop_reason = "degenerate_runaway"
                r.close()
                break
            # v10.10.0: 내용 무관 폭주(공백 행렬·낱말 없는 채움) — 방언 게이트는
            # 트리거 문자가 있는 청크만 보므로 공백 폭주를 32K 토큰까지 못 봤다
            # (67qcmb: 27~40분 × 3). 청크마다 O(1) + 꼬리창 한 번 훑기.
            reason = runaway.feed(ev.text)
            if reason is not None:
                acc.stop_reason = "runaway"
                acc.stop_detail = reason
                r.close()
                break
        if ev.stop_reason:
            acc.stop_reason = ev.stop_reason
            if ev.stop_detail:
                acc.stop_detail = ev.stop_detail
        if ev.done:
            break

    if dump is not None:
        dump.close()
    acc.content = "".join(content_parts)
    acc.thinking = "".join(thinking_parts)
    # Reader stopped early because the user interrupted; flag still set →
    # (폐기될) partial 에 라벨.
    if interrupt_check is not None and interrupt_check():
        acc.stop_reason = "interrupted"

    t_end = _time.perf_counter_ns()
    acc.ttft_ns = (t_first - t0) if t_first else 0
    acc.decode_ns = (t_end - t_first) if t_first else 0
    return acc
