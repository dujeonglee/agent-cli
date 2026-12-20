"""monitor 의 `file` + `pattern` 은 글만 지켜본다 — Windows 에서 (3-9d).

글의 규칙은 셸 출력과 같다(`osdep.text_split`·`decode_output`): 줄마다 UTF-8, 아니면 OEM 코드 페이지. 코드 페이지는
cp949 로 끼워(`_oem_codec`) 기계 설정과 무관하게 본다. POSIX 와 같은 경우는 `test_monitor_text_now.py`.
"""

from __future__ import annotations

import sys
import time

import pytest

from agent_cli import osdep
from agent_cli.monitor import build

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")


def _windows():
    """구현 모듈 — Windows 에서만 import 된다(`msvcrt` 등)."""
    return sys.modules["agent_cli.osdep.windows"]


@pytest.fixture(autouse=True)
def cp949(monkeypatch):
    monkeypatch.setattr(_windows(), "_oem_codec", lambda: "cp949")


def _watch(tmp_path, pattern):
    log = tmp_path / "w.log"
    log.write_bytes(b"start\n")
    cond = build({"type": "match", "file": str(log), "pattern": pattern})
    st, _ = cond.register(observed_at=None)
    assert cond.check(st, now=time.time()) is None
    return log, cond, st


def _append_and_check(log, cond, st, data: bytes):
    with log.open("ab") as f:
        f.write(data)
    return cond.check(st, now=time.time())


def test_a_cp949_line_is_text_and_a_korean_pattern_matches(tmp_path):
    log, cond, st = _watch(tmp_path, "오류")
    m = _append_and_check(log, cond, st, "ERR 오류 cp949\n".encode("cp949"))
    assert m is not None and m.lines == ["ERR 오류 cp949"] and not m.retire


def test_a_utf8_character_split_across_writes_is_read_whole(tmp_path):
    hangul = "오류 한글".encode()
    log, cond, st = _watch(tmp_path, "오류")
    assert _append_and_check(log, cond, st, b"x " + hangul[:2]) is None
    m = _append_and_check(log, cond, st, hangul[2:] + b"\n")
    assert m is not None and m.lines == ["오류 한글"]


def test_a_cp949_lead_byte_alone_at_the_end_waits_for_its_pair(tmp_path):
    word = "오류".encode("cp949")  # b"\xbf\xc0\xb7\xf9"
    log, cond, st = _watch(tmp_path, "오류")
    assert _append_and_check(log, cond, st, b"ERR " + word[:1]) is None
    m = _append_and_check(log, cond, st, word[1:] + b"\n")
    assert m is not None and m.lines == ["오류"] and not m.retire


def test_nul_bytes_retire(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, b"ERR \x00 bin\n")
    assert m is not None and m.retire.startswith(f"monitor: {log} is a binary file")


def test_bytes_that_are_neither_utf8_nor_the_code_page_retire(tmp_path):
    log, cond, st = _watch(tmp_path, "ERR")
    m = _append_and_check(log, cond, st, b"ERR ok\n\xff\xff\n")
    assert m is not None and m.lines == ["ERR ok"]
    assert m.retire == (
        f"monitor: {log} is not UTF-8 text (at byte 13) — it cannot be watched for a "
        "pattern."
    )


def test_text_split_shares_the_decode_rule():
    assert osdep.text_split("ERR 오류\n".encode("cp949")) == (9, None)
    assert osdep.text_split(b"ok\n\xff\xff\n") == (3, 3)


def test_every_split_hangul_syllable_waits_for_its_rest():
    """UTF-8 먼저 — 갈린 한글의 앞 바이트가 cp949 로 풀리더라도(EA B0 → 媛) 꼬리로 넘긴다(3-9d VM: 종전 4,992 경우가
    삼켜졌다). 한글 음절 전부 × 자르는 자리 1·2."""
    swallowed = []
    for code in range(0xAC00, 0xD7A4):
        raw = chr(code).encode()
        for cut in (1, 2):
            if osdep.text_split(b"ERR " + raw[:cut]) != (4, None):
                swallowed.append((chr(code), cut))
    assert swallowed == []


@pytest.mark.parametrize("syllable", ["가", "뷁", "힣", "오"])
def test_the_rest_completes_the_syllable(tmp_path, syllable):
    raw = syllable.encode()
    log, cond, st = _watch(tmp_path, syllable)
    assert _append_and_check(log, cond, st, b"ERR " + raw[:2]) is None
    m = _append_and_check(log, cond, st, raw[2:] + b"\n")
    assert m is not None and m.lines == [syllable]


def test_a_cp949_last_line_without_a_newline():
    """진짜 cp949 마지막 줄 — ASCII + cp949 한글, cp949 한글만. 줄 전체가 글이다(UTF-8 로는 처음부터 잘못된 바이트)."""
    for text in ("ERR 오류", "오류 한글"):
        data = text.encode("cp949")
        assert osdep.text_split(data) == (len(data), None)
