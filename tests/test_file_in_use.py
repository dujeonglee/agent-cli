"""파일 도구가 OSError 를 문장으로 만들 때 (세 OS 공통).

Windows 에서 다른 프로그램이 공유 없이 연 파일은 ``PermissionError``(WinError 32 공유 위반·33 잠금)로 온다.
Linux·macOS 의 잠금은 권고라 이런 실패가 없다 — 같은 모양의 예외가 와도 문구는 지금 그대로다.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_cli import osdep
from agent_cli.tools import TOOLS


def _held(winerror: int) -> PermissionError:
    e = PermissionError(13, "Permission denied", "held.txt")
    e.winerror = winerror
    return e


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(tmp_path))
    (tmp_path / "held.txt").write_text("one\n", encoding="utf-8")
    return tmp_path


@pytest.mark.skipif(os.name == "nt", reason="Linux·macOS wording")
def test_posix_wording_is_unchanged(ws, monkeypatch):
    def boom(*a, **k):
        raise _held(32)

    monkeypatch.setattr(Path, "read_text", boom)
    monkeypatch.setattr(Path, "write_text", boom)
    r = TOOLS["read_file"].run({"path": "held.txt"})
    assert r.error == "read_file failed: [Errno 13] Permission denied: 'held.txt'"
    r = TOOLS["write_file"].run({"path": "held.txt", "content": "x\n"})
    assert r.error == "write_file failed: [Errno 13] Permission denied: 'held.txt'"


@pytest.mark.parametrize(
    ("exc", "on_windows"),
    [
        (_held(32), True),  # 공유 위반
        (_held(33), True),  # 잠금
        (_held(5), False),  # 접근 거부 — 다른 프로그램이 쥔 것이 아니다
        (
            PermissionError(13, "Permission denied"),
            False,
        ),  # winerror 없음(POSIX 의 모양)
        (FileNotFoundError(2, "No such file"), False),
    ],
)
def test_in_use_by_another(exc, on_windows):
    assert osdep.in_use_by_another(exc) is (on_windows and os.name == "nt")
