"""SIGTERM 의 종료 모양 — 지금 값 고정 (osdep 1단계 이음매 4, 조사 N4-1).

밖에서 보낸 SIGTERM 은 처리기가 받아 정리 경로를 타고, 정리가 끝나면 `SigTerm.die` 로 신호 15 로 죽는다(부모가
보는 반환 ``-15``). 신호가 막혀 있으면 `die` 는 ``SystemExit(143)`` 으로 끝난다(반환 ``143``).
(안전망이 메인 스레드를 깨우는 길의 ``-15`` 는 ``test_terminate.py::TestRunClose::
test_the_net_wakes_a_blocked_main_thread_then_dies_with_15`` 가 본다.)
"""

from __future__ import annotations

import signal
import subprocess
import sys
import textwrap


def _spawn(code: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_an_outside_sigterm_runs_the_cleanup_then_dies_with_15():
    proc = _spawn(
        """
        import threading
        import agent_cli.terminate as T
        closed = threading.Event()
        t = T.SigTerm()
        t.install_close(closed.set)  # run 의 main 상자 닫기 자리
        print("ready", flush=True)
        closed.wait(30)  # 펌프가 돌아오기를 기다리는 자리
        t.cancel_safety_net()
        T.SigTerm.default()
        print("cleanup", flush=True)
        if t.received:
            T.SigTerm.die()
        print("not reached", flush=True)
        """
    )
    try:
        assert proc.stdout.readline().strip() == "ready"
        proc.send_signal(signal.SIGTERM)
        out, _err = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == -signal.SIGTERM
    assert out.split() == ["cleanup"]


def test_die_with_the_signal_blocked_exits_143():
    proc = _spawn(
        """
        import signal
        import agent_cli.terminate as T
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        T.SigTerm.die()
        """
    )
    try:
        proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 143


def _keep_handler(check):
    """``check()`` 를 돌리고 SIGTERM 처리기를 원래대로 되돌린다 — 다른 테스트에 새지 않게."""
    orig = signal.getsignal(signal.SIGTERM)
    try:
        check()
    finally:
        signal.signal(signal.SIGTERM, orig)


def test_default_puts_back_the_default_action():
    from agent_cli.terminate import SigTerm

    def check():
        signal.signal(signal.SIGTERM, lambda s, f: None)
        SigTerm.default()
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL

    _keep_handler(check)


def test_restore_of_none_puts_back_the_default_action():
    from agent_cli.terminate import SigTerm

    def check():
        signal.signal(signal.SIGTERM, lambda s, f: None)
        SigTerm.restore(None)
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL

    _keep_handler(check)


def test_restore_puts_back_the_handler_it_is_given():
    from agent_cli.terminate import SigTerm

    def mine(signum, frame):
        pass

    def check():
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        SigTerm.restore(mine)
        assert signal.getsignal(signal.SIGTERM) is mine

    _keep_handler(check)
