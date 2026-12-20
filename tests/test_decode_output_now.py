"""남의 프로그램이 낸 바이트를 글자로 — POSIX 의 지금 값 고정 (Windows 3단계 차례 3-9b).

셸 출력을 푸는 자리들(전경 `shell`·작업 로그·셸 훅·`monitor` 의 명령과 파일)은 지금 UTF-8 로 풀고, UTF-8 이 아닌 바이트는
대체 문자(U+FFFD)로 바꾼다. Windows 는 그 줄을 OS 코드 페이지로 풀게 되지만 POSIX 는 이대로다 — 이 고정은 Windows 판이
들어와도 뒤집히지 않는다. cp949 의 "한글"(``\\xc7\\xd1\\xb1\\xdb``)과 UTF-8 줄을 섞어 본다.
"""

from __future__ import annotations

import sys
import time

import pytest

from agent_cli import osdep
from agent_cli.hooks.shell import HookEntry, _execute_hook_command
from agent_cli.jobs import JobRegistry
from agent_cli.monitor import build
from agent_cli.tools.shell import tool_shell

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")

CP949 = b"\xc7\xd1\xb1\xdb"
#: 셸에서 그 바이트를 내는 printf 인자 — UTF-8 줄 하나 + cp949 줄 하나
PRINTF = r"printf 'ok \355\225\234\352\270\200\n\307\321\261\333\n'"
WANT = "ok 한글\n" + CP949.decode("utf-8", errors="replace")


def test_foreground_shell_replaces_what_is_not_utf8():
    r = tool_shell({"command": PRINTF})
    assert r.output == WANT


def test_a_hook_reads_its_output_the_same_way():
    r = _execute_hook_command(HookEntry(command=PRINTF + " >&2; exit 2"), "{}")
    assert r.stderr == WANT


def test_a_monitor_command_reports_the_same_text():
    cond = build({"type": "command", "command": PRINTF, "every": "1m"})
    match = cond.check({}, now=time.time())
    assert match is not None and match.lines == WANT.splitlines()


RAW = b"ok \xed\x95\x9c\xea\xb8\x80\n" + CP949 + b"\n"


def test_a_job_log_reads_the_same_text(tmp_path):
    jobs = JobRegistry(tmp_path)
    jobs.deliver = lambda *a, **k: ""
    try:
        job = jobs.start("sleep 30", owner="main")
        with (tmp_path / job.log).open("ab") as f:
            f.write(RAW)
        assert jobs._tail(job) == WANT.splitlines()
        assert jobs.log_growth(job, job.header_bytes).splitlines()[1:] == (
            WANT.splitlines()
        )
    finally:
        jobs.stop_all()


def test_a_monitor_file_reads_the_same_text(tmp_path):
    log = tmp_path / "w.log"
    log.write_bytes(b"")
    cond = build({"type": "match", "file": str(log), "pattern": "."})
    st, _ = cond.register(observed_at=time.time())
    assert cond.check(st, now=time.time()) is None  # 첫 관측 — 커서를 EOF 에
    with log.open("ab") as f:
        f.write(RAW)
    match = cond.check(st, now=time.time())
    # 3-9d: monitor 의 파일 조건은 글만 지켜본다 — UTF-8 줄의 적중을 싣고, cp949 줄에서 물러난다(사용자 승인 2026-12-20)
    sentence = (
        f"monitor: {log} is not UTF-8 text (at byte {RAW.index(CP949)}) — it cannot "
        "be watched for a pattern."
    )
    assert match is not None and match.lines == WANT.splitlines()[:1]
    assert match.retire == sentence
    with pytest.raises(ValueError, match="is not UTF-8 text"):
        cond._last_matching_line(log, log.stat().st_size, 4096)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"ascii\n",
        "한글\r\n".encode(),
        CP949,
        b"\xed\x95",
        b"a\x00b",
        b"\xff\xfe\n",
    ],
)
def test_decode_output_is_utf8_with_replacement(data):
    """한 이름(`osdep.decode_output`)의 POSIX 값 — 그 자리들이 쓰던 식과 글자까지 같다."""
    assert osdep.decode_output(data) == data.decode("utf-8", errors="replace")
