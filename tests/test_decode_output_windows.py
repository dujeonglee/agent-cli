"""다른 프로그램이 낸 바이트를 글자로 — Windows 에서 (Windows 3단계 차례 3-9b).

줄마다 UTF-8 로 먼저 풀고, UTF-8 로 올바르지 않은 줄만 OS 의 OEM 코드 페이지로 푼다. 시험은 코드 페이지를 cp949 로
고정해(`_oem_codec` 바꿔 끼우기) 기계의 설정(GitHub 러너는 437)과 무관하게 본다 — cp949 바이트는 바이트 글자로 직접 적고,
실제 `chcp`·`tasklist` 는 부르지 않는다. POSIX 의 지금 값은 `test_decode_output_now.py`.
"""

from __future__ import annotations

import codecs
import sys

import pytest

from agent_cli import osdep
from agent_cli.tools.shell import tool_shell

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")

HANGUL_CP949 = b"\xc7\xd1\xb1\xdb"  # "한글"
HANGUL_UTF8 = "한글".encode()


def _windows():
    """구현 모듈 — Windows 에서만 import 된다(`msvcrt` 등)."""
    return sys.modules["agent_cli.osdep.windows"]


@pytest.fixture
def cp949(monkeypatch):
    monkeypatch.setattr(_windows(), "_oem_codec", lambda: "cp949")


def test_utf8_is_left_as_is(cp949):
    assert osdep.decode_output(b"ok " + HANGUL_UTF8 + b"\n") == "ok 한글\n"


def test_a_code_page_line_is_read_in_that_page(cp949):
    assert osdep.decode_output(HANGUL_CP949 + b"\n") == "한글\n"


def test_mixed_lines_are_each_read_their_own_way(cp949):
    data = b"msys " + HANGUL_UTF8 + b"\r\n" + b"tasklist " + HANGUL_CP949 + b"\r\n"
    assert osdep.decode_output(data) == "msys 한글\r\ntasklist 한글\r\n"


def test_bytes_valid_in_neither_become_replacement_characters(cp949):
    assert (
        osdep.decode_output(b"a\n\xff\xff\n")
        == "a\n" + b"\xff\xff".decode("cp949", errors="replace") + "\n"
    )


def test_the_code_page_is_the_machines_oem_page():
    windows = _windows()
    windows._oem_codec.cache_clear()
    name = windows._oem_codec()
    assert codecs.lookup(name)
    assert name == "utf-8" or name == f"cp{windows._kernel32.GetOEMCP()}"


def test_the_shell_tool_reads_a_code_page_line(cp949):
    r = tool_shell(
        {"command": r"printf 'ok \355\225\234\352\270\200\n\307\321\261\333\n'"}
    )
    assert r.output == "ok 한글\n한글"
