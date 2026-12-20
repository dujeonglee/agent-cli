"""Windows: 다른 프로그램이 공유 없이 연 파일을 읽거나 쓸 때의 문장.

Windows 는 공유 없이 연 핸들이 있으면 다른 열기를 공유 위반(WinError 32)으로 막는다 — 같은 프로세스의 핸들이어도
같다. Python 은 이것을 ``PermissionError: [Errno 13] Permission denied`` 로 올리는데, 파일 도구는 그것을 "다른
프로그램이 열고 있다" 는 한 문장으로 알린다(v10.190.31).
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

import pytest

from agent_cli.tools import TOOLS

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows sharing violations")


@pytest.fixture
def held(tmp_path, monkeypatch):
    """공유 없이(share 0) 연 핸들을 쥔 파일."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(tmp_path))
    f = tmp_path / "held.txt"
    f.write_text("one\ntwo\n", encoding="utf-8")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    h = k.CreateFileW(str(f), 0xC0000000, 0, None, 3, 0x80, None)
    assert h != wintypes.HANDLE(-1).value
    yield f
    k.CloseHandle(wintypes.HANDLE(h))


def test_reading_a_file_another_program_holds(held):
    r = TOOLS["read_file"].run({"path": "held.txt"})
    assert r.error == (
        'read_file: "held.txt" is open in another program and cannot be used until '
        "that program closes it."
    )


def test_writing_a_file_another_program_holds(held):
    r = TOOLS["write_file"].run({"path": "held.txt", "content": "x\n"})
    assert r.error == (
        'write_file: "held.txt" is open in another program and cannot be used until '
        "that program closes it."
    )


def test_edit_and_view_say_the_same(held):
    r = TOOLS["edit_file"].run(
        {"path": "held.txt", "op": "replace", "pos": "1#ZZ", "lines": ["x"]}
    )
    assert "is open in another program" in r.error
    r = TOOLS["view_image"].run({"path": "held.txt"})
    assert r.error.startswith('view_image: "held.txt" is open in another program')
