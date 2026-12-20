"""Windows: 다른 프로그램이 공유 없이 연 파일을 읽거나 쓸 때의 문장.

Windows 는 공유 없이 연 핸들이 있으면 다른 열기를 공유 위반(WinError 32)으로 막는다 — 같은 프로세스의 핸들이어도
같다. Python 의 ``open`` 은 이것을 ``PermissionError: [Errno 13] Permission denied``(``winerror`` 없음)로 올리는데,
파일 도구는 그 경로를 Win32 로 열어 보아 공유 위반이면 "다른 프로그램이 열고 있다" 는 한 문장으로 알린다(v10.190.31).
읽기 전용 파일에 쓰기·권한 없는 파일 읽기(접근 거부)는 지금 문구 그대로다.
"""

from __future__ import annotations

import ctypes
import os
import stat
import subprocess
from ctypes import wintypes

import pytest

from agent_cli import osdep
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


def test_the_probe_sees_the_holder(held):
    assert osdep.in_use_by_another(PermissionError(13, "Permission denied"), held)


def test_writing_a_read_only_file_keeps_the_old_wording(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(tmp_path))
    f = tmp_path / "ro.txt"
    f.write_text("one\n", encoding="utf-8")
    os.chmod(f, stat.S_IREAD)
    try:
        r = TOOLS["write_file"].run({"path": "ro.txt", "content": "x\n"})
        assert r.error == "write_file failed: [Errno 13] Permission denied: 'ro.txt'"
    finally:
        os.chmod(f, stat.S_IREAD | stat.S_IWRITE)


def test_reading_a_file_without_permission_keeps_the_old_wording(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(tmp_path))
    f = tmp_path / "secret.txt"
    f.write_text("one\n", encoding="utf-8")
    user = os.environ.get("USERNAME", "")
    deny = subprocess.run(
        ["icacls", str(f), "/deny", f"{user}:(R)"], capture_output=True, check=False
    )
    if deny.returncode != 0:
        pytest.skip("icacls could not deny read here")
    try:
        r = TOOLS["read_file"].run({"path": "secret.txt"})
        assert r.error == "read_file failed: [Errno 13] Permission denied: 'secret.txt'"
    finally:
        subprocess.run(["icacls", str(f), "/reset"], capture_output=True, check=False)
