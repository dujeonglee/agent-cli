"""Windows 의 끝내라는 신호 = Ctrl+Break (Windows 3단계 차례 3-6) — Windows 에서만 돈다.

`osdep.TERMINATE` 는 ``SIGBREAK``, 처리기는 메인 스레드가 바이트코드로 돌아올 때 돈다(기다림을 쪼갠 자리에서는 곧바로).
정리 뒤 `die_by_terminate` 의 종료 코드는 Ctrl+Break 로 죽었을 때와 같은 ``0xC000013A``. 안전망의 `thread_signaller` 는
``_thread.interrupt_main`` 으로 메인 스레드에 처리기를 돌린다. 끝으로 실제 `agent-cli run` 을 가짜 모델 서버에 붙여
백그라운드 작업을 띄운 채 Ctrl+Break 로 끝내, 세션이 저장되고 작업이 끝나는지 본다.

Ctrl+Break 는 받는 쪽이 새 프로세스 그룹(``CREATE_NEW_PROCESS_GROUP``)으로 떠 있어야 그 그룹에만 보낼 수 있다.
기다림은 모두 상한 있는 폴링이다.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from agent_cli import osdep

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 구현")

LIMIT_S = 30.0
EXIT_CODE = 0xC000013A


def _until(cond, limit: float = LIMIT_S) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def _alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    ).stdout
    return f'"{pid}"' in out


def _spawn(args: list[str], out: Path, **kw) -> subprocess.Popen:
    return subprocess.Popen(
        args,
        stdout=out.open("w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        **kw,
    )


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


class TestSignal:
    def test_terminate_is_ctrl_break(self):
        assert osdep.TERMINATE == signal.SIGBREAK

    def test_on_terminate_returns_the_previous_handler(self):
        def mine(signum, frame):
            pass

        prev = osdep.on_terminate(mine)
        try:
            assert signal.getsignal(signal.SIGBREAK) is mine
        finally:
            restored = osdep.on_terminate(prev)
        assert restored is mine

    def test_the_handler_runs_while_the_main_thread_waits_in_slices(self, tmp_path):
        code = (
            "import sys, time; from agent_cli import osdep\n"
            "def h(signum, frame):\n"
            "    print('handler', signum, flush=True); sys.exit(7)\n"
            "osdep.on_terminate(h)\n"
            "print('ready', flush=True)\n"
            "end = time.monotonic() + 60\n"
            "while time.monotonic() < end:\n"
            "    time.sleep(0.2)\n"
        )
        out = tmp_path / "child.out"
        p = _spawn([sys.executable, "-c", code], out)
        try:
            assert _until(lambda: "ready" in _text(out))
            t0 = time.monotonic()
            os.kill(p.pid, signal.CTRL_BREAK_EVENT)
            assert p.wait(timeout=LIMIT_S) == 7
            assert time.monotonic() - t0 < 5
            assert f"handler {int(signal.SIGBREAK)}" in _text(out)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()

    def test_dying_by_terminate_exits_like_ctrl_break(self):
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                "from agent_cli import osdep; osdep.die_by_terminate()",
            ],
            capture_output=True,
            timeout=LIMIT_S,
            check=False,
        )
        assert r.returncode == EXIT_CODE

    def test_the_thread_signaller_runs_the_handler_on_the_main_thread(self):
        ran: list[str] = []

        def h(signum, frame):
            ran.append(threading.current_thread().name)

        prev = signal.signal(signal.SIGBREAK, h)
        try:
            signaller = osdep.thread_signaller()
            main = threading.main_thread().ident
            threading.Timer(0.2, signaller, (main, signal.SIGBREAK)).start()
            end = time.monotonic() + 5
            while not ran and time.monotonic() < end:
                time.sleep(0.05)
            assert ran == [threading.main_thread().name]
        finally:
            signal.signal(signal.SIGBREAK, prev)


class _FakeModel(BaseHTTPRequestHandler):
    """가짜 OpenAI 호환 서버 — 창 크기를 실어 넘침 탐지를 건너뛰게 하고, 흐름이 아닌 요청(능력 탐지)에는 짧은 답,
    첫 채팅은 백그라운드 작업(`sleep 300`)을 띄우는 `shell` 호출, 그다음 채팅은 0.5초마다 주석만 흘린다(chunked)."""

    protocol_version = "HTTP/1.1"
    chats: ClassVar[list[float]] = []

    def log_message(self, *a):
        pass

    def _json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._json(
            {"object": "list", "data": [{"id": "fake", "context_length": 65536}]}
        )

    def do_POST(self):
        req = json.loads(
            self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"
        )
        if not req.get("stream"):
            self._json(
                {
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "{}"}}
                    ]
                }
            )
            return
        first = not self.chats
        self.chats.append(time.monotonic())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def chunk(data: bytes):
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            self.wfile.flush()

        try:
            if first:
                call = {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {
                        "name": "shell",
                        "arguments": json.dumps(
                            {"command": "sleep 300", "background": True}
                        ),
                    },
                }
                for delta, finish in (
                    ({"role": "assistant", "tool_calls": [call]}, None),
                    ({}, "tool_calls"),
                ):
                    ev = {
                        "choices": [
                            {"index": 0, "delta": delta, "finish_reason": finish}
                        ]
                    }
                    chunk(b"data: " + json.dumps(ev).encode() + b"\n\n")
                chunk(b"data: [DONE]\n\n")
                chunk(b"")
                return
            while True:
                chunk(b": ping\n\n")
                time.sleep(0.5)
        except OSError:
            pass


def test_ctrl_break_ends_a_real_run_with_cleanup(tmp_path):
    _FakeModel.chats = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ws = tmp_path / "ws"
    ws.mkdir()
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        USERPROFILE=str(tmp_path),
        AGENT_CLI_NO_INPUT="1",
        PYTHONUTF8="1",
    )
    out = tmp_path / "run.out"
    args = [
        sys.executable,
        "-m",
        "agent_cli",
        "run",
        "--base-url",
        f"http://127.0.0.1:{srv.server_address[1]}/v1",
        "-m",
        "fake",
        "--api-key",
        "x",
        "-p",
        "openai",
        "--dialect",
        "native_fc",
        "start the job then keep working",
    ]
    p = _spawn(args, out, cwd=ws, env=env)
    try:
        # 둘째 채팅이 시작되면 작업이 떠 있고 run 은 흐름을 기다린다
        assert _until(lambda: len(_FakeModel.chats) >= 2 or p.poll() is not None, 120)
        assert p.poll() is None, _text(out)[-2000:]
        time.sleep(1.0)
        t0 = time.monotonic()
        os.kill(p.pid, signal.CTRL_BREAK_EVENT)
        assert p.wait(timeout=LIMIT_S) == EXIT_CODE, _text(out)[-2000:]
        assert time.monotonic() - t0 < 15
        text = _text(out)
        assert "Terminated" in text
        m = re.search(r"stopped 1 running background job\(s\) \(#1 pid (\d+)\)", text)
        assert m, text[-2000:]
        assert _until(lambda: not _alive(int(m.group(1))))
        sessions = list((ws / ".agent-cli" / "sessions").glob("*/session.jsonl"))
        assert sessions, text[-2000:]
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        srv.shutdown()
