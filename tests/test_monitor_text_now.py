"""monitor 의 `file` + `pattern` 은 글만 지켜본다 (3-9d).

종전엔 새로 읽은 덩어리를 대체 문자로 풀어 패턴을 맞췄다: 덩어리 경계에서 갈린 한글은 `�` 가 되어 한글 패턴을 놓치고
ASCII 패턴은 `�` 가 든 줄로 적중했고, cp949 줄도 같았고, NUL 이 든 줄은 제어 글자째 적중했다. 이제:

- 끝의 덜 끝난 여러 바이트 글자는 그 바이트만 다음 읽기로 넘긴다(줄바꿈 없는 마지막 줄은 지금처럼 바로 본다).
- NUL 이 든 바이트는 바이너리, 글로 풀 수 없는 줄은 UTF-8 아닌 글 — 한 문장으로 알리고 물러난다. 그 줄 앞의 적중은 그
  보고에 실린다.
- 등록 때 꼬리가 이미 글이 아니면 등록을 거절한다(잘라 읽은 첫 줄은 판정 전에 버린다).
- 원문에 실제로 든 U+FFFD(올바른 UTF-8)는 글이다.

cp949 줄은 OS 마다 다르다: POSIX 는 UTF-8 이 아니라 물러나고(여기), Windows 는 OEM 코드 페이지로 풀린다
(`test_monitor_text_windows.py`).
"""

from __future__ import annotations

import sys
import time

import pytest

from agent_cli.monitor import build
from agent_cli.monitor.registry import MonitorRegistry
from agent_cli.tools import monitor_tool
from agent_cli.tools.registry import TOOLS
from tests.monitor_delivery import RecordingDelivery

HANGUL = "오류 한글".encode()


def _watch(tmp_path, pattern):
    log = tmp_path / "w.log"
    log.write_bytes(b"start\n")
    cond = build({"type": "match", "file": str(log), "pattern": pattern})
    st, _ = cond.register(observed_at=None)
    assert cond.check(st, now=time.time()) is None  # 첫 관측 — 커서를 EOF 에
    return log, cond, st


def _append_and_check(log, cond, st, data: bytes):
    with log.open("ab") as f:
        f.write(data)
    return cond.check(st, now=time.time())


def test_a_character_split_across_writes_is_read_whole(tmp_path):
    log, cond, st = _watch(tmp_path, "오류")
    m1 = _append_and_check(log, cond, st, b"x " + HANGUL[:2])
    assert m1 is None
    m2 = _append_and_check(log, cond, st, HANGUL[2:] + b"\n")
    assert m2 is not None and m2.lines == ["오류 한글"] and not m2.retire


def test_a_line_without_its_newline_is_still_seen_now(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, b"ERR " + HANGUL[:2])
    assert m is not None and m.lines == ["ERR "]


def test_nul_bytes_retire_with_the_hits_before_them(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, b"ERR one\nERR \x00\x01 bin\nERR after\n")
    assert m is not None and m.lines == ["ERR one"]
    assert m.retire == (
        f"monitor: {log} is a binary file (at byte 18) — it cannot be watched for a "
        "pattern."
    )


def test_a_real_replacement_character_is_text(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, "ERR � literal\n".encode())
    assert m is not None and m.lines == ["ERR � literal"] and not m.retire


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX — cp949 는 UTF-8 이 아니다")
def test_a_cp949_line_retires(tmp_path):
    log, cond, st = _watch(tmp_path, "오류")
    m = _append_and_check(log, cond, st, "ERR 오류 cp949\n".encode("cp949"))
    assert (
        m is not None
        and m.lines == []
        and m.retire
        == (
            f"monitor: {log} is not UTF-8 text (at byte 10) — it cannot be watched for a "
            "pattern."
        )
    )


def test_the_retire_report_carries_the_hits_and_the_sentence(tmp_path):
    log = tmp_path / "w.log"
    log.write_bytes(b"start\n")
    reg = MonitorRegistry()
    reg.deliver = RecordingDelivery()
    reg.stop()
    cond = build({"type": "match", "file": str(log), "pattern": "ERR"})
    state, _ = cond.register(observed_at=None)
    mon = reg.add(cond, owner="main", deadline_s=3600, once=False, state=state)
    reg.tick(time.time())
    with log.open("ab") as f:
        f.write(b"ERR one\n\x00\n")
    reg.tick(time.time() + 1)
    (report,) = reg.deliver.reports
    assert not mon.alive
    assert "1 hit(s)" in report.splitlines()[0]
    assert report.splitlines()[1:] == [
        "  ERR one",
        (
            f"  monitor: {log} is a binary file (at byte 14) — it cannot be watched "
            "for a pattern."
        ),
    ]


def test_registration_is_refused_when_the_tail_is_binary(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "b.log").write_bytes(b"ok\n\x00\x01\x02\n")
    reg = MonitorRegistry()
    reg.deliver = RecordingDelivery()
    reg.stop()
    monkeypatch.setattr(monitor_tool, "get_monitor_registry", lambda: reg)
    r = TOOLS["monitor"].run({"mode": "add", "file": "b.log", "pattern": "x"})
    assert not r.success
    assert r.error == (
        "monitor: b.log is a binary file (at byte 3) — it cannot be watched for a pattern."
    )
    assert reg.list_all() == []


def test_the_preview_drops_its_cut_first_line_before_judging(tmp_path):
    """꼬리 미리보기는 파일을 잘라 읽는다 — 첫머리에서 잘린 글자는 깨진 것이 아니다."""
    log = tmp_path / "big.log"
    body = ("가" * 3000 + "\n").encode() + b"ERR last\n"
    log.write_bytes(body)
    cond = build({"type": "match", "file": str(log), "pattern": "ERR"})
    tail = len(body) - 1001  # 한글(3바이트) 가운데에서 잘리게
    assert cond._last_matching_line(log, len(body), len(body) - tail) == "ERR last"
