"""One session, one process (docs/schedule/DESIGN.md §4.3).

Before v10.12.0 a session could be opened twice — two ``--resume`` processes
appended to the same history, and with in-process schedules both would fire.
The second process is now refused at startup.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

from agent_cli.session.lock import (
    SessionBusy,
    claim_session,
    release_session,
)

_HOLD = textwrap.dedent(
    """
    import os, sys, time
    from agent_cli.session.lock import claim_session
    claim_session(sys.argv[1])
    print("held", os.getpid(), flush=True)
    time.sleep(60)
    """
)


@pytest.fixture
def holder(tmp_path):
    """A second process that holds the session until killed."""
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    word, pid = proc.stdout.readline().split()
    assert word == "held"
    # 자식이 스스로 알린 pid — Windows venv 의 python.exe 는 실행기라 ``Popen.pid`` 와 다르다
    proc.own_pid = int(pid)
    yield proc
    proc.kill()
    proc.wait()


class TestClaimSession:
    def test_first_claim_succeeds_and_records_pid(self, tmp_path):
        claim_session(tmp_path)
        try:
            assert (tmp_path / "session.lock").read_text(encoding="utf-8") == str(
                os.getpid()
            )
        finally:
            release_session(tmp_path)

    def test_same_process_may_claim_again(self, tmp_path):
        """The invariant is about processes — a resume pre-check followed by
        the real open is one process claiming twice."""
        claim_session(tmp_path)
        try:
            claim_session(tmp_path)
        finally:
            release_session(tmp_path)

    def test_second_process_is_refused_with_the_holders_pid(self, tmp_path, holder):
        with pytest.raises(SessionBusy) as e:
            claim_session(tmp_path)
        assert e.value.pid == holder.own_pid
        assert f"pid {holder.own_pid}" in str(e.value)

    def test_lock_is_free_once_the_holder_dies(self, tmp_path, holder):
        """No stale lock: the kernel drops it with the process, however it
        died (here: SIGKILL)."""
        holder.kill()
        holder.wait()
        claim_session(tmp_path)
        release_session(tmp_path)


class TestCliRefusesABusySession:
    def test_resume_of_a_held_session_exits_before_the_handshake(
        self, tmp_path, monkeypatch, holder
    ):
        """``--resume`` of a session another process holds ends with exit 1
        and names the holder — it never reaches the provider."""
        import typer

        from agent_cli import main
        from agent_cli.session import store as session_mod

        meta = session_mod.SessionMeta(
            session_id="s1", workspace=str(tmp_path), updated_at=""
        )
        monkeypatch.setattr(session_mod, "load_session", lambda sid: meta)
        monkeypatch.setattr(session_mod, "get_session_dir", lambda m: tmp_path)
        with pytest.raises(typer.Exit) as e:
            main._load_resume_session("s1")
        assert e.value.exit_code == 1


class TestUnreadableHolderPid:
    """쥔 쪽의 pid 를 읽지 못하면(빈 파일·숫자가 아닌 글) 거절은 그대로이고 pid 는 없다 —
    문장은 "another process" (osdep 1단계 이음매 3 의 지금 값 고정)."""

    @pytest.mark.parametrize("content", ["", "not-a-pid"])
    def test_busy_without_a_pid_names_another_process(self, tmp_path, holder, content):
        # 잠금은 권고(advisory)라 쥔 채로도 내용을 덮어쓸 수 있다 — 쥔 프로세스는 그대로 살아 있다
        (tmp_path / "session.lock").write_text(content)
        with pytest.raises(SessionBusy) as e:
            claim_session(tmp_path)
        assert e.value.pid is None
        assert str(e.value) == (
            f"session {tmp_path.name} is already open in another process"
        )
