"""monitor 의 `file` + `pattern` 이 글이 아닌 바이트를 만날 때 — POSIX 의 지금 값 고정 (3-9d).

지금은 새로 읽은 덩어리를 대체 문자로 풀어 패턴을 맞춘다: 덩어리 경계에서 갈린 한글은 `�` 가 되어 한글 패턴을 놓치고
ASCII 패턴은 `�` 가 든 줄로 적중한다, cp949 줄도 같다, NUL 이 든 줄은 제어 글자째 적중한다. 원문에 실제로 든 U+FFFD
(올바른 UTF-8)는 글이다.
"""

from __future__ import annotations

import sys
import time

import pytest

from agent_cli.monitor import build

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")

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


@pytest.mark.parametrize(
    ("pattern", "first", "second"),
    [("ERR", ["ERR �"], None), ("오류", None, None)],
)
def test_a_character_split_across_writes(tmp_path, pattern, first, second):
    log, cond, st = _watch(tmp_path, pattern)
    m1 = _append_and_check(log, cond, st, b"ERR " + HANGUL[:2])
    m2 = _append_and_check(log, cond, st, HANGUL[2:] + b"\n")
    assert (m1.lines if m1 else None) == first
    assert (m2.lines if m2 else None) == second


@pytest.mark.parametrize(
    ("pattern", "want"), [("ERR", ["ERR ���� cp949"]), ("오류", None)]
)
def test_a_cp949_line(tmp_path, pattern, want):
    log, cond, st = _watch(tmp_path, pattern)
    m = _append_and_check(log, cond, st, "ERR 오류 cp949\n".encode("cp949"))
    assert (m.lines if m else None) == want


def test_a_line_with_nul_bytes_matches_with_its_control_characters(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, b"ERR \x00\x01\x02 bin\n")
    assert m is not None and m.lines == ["ERR \x00\x01\x02 bin"] and not m.retire


def test_a_real_replacement_character_is_text(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, "ERR � literal\n".encode())
    assert m is not None and m.lines == ["ERR � literal"]
