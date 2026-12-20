"""MCP 서버의 실행 파일이 없을 때의 문구 — Linux·macOS 는 글자 그대로, 예외의 종류로 만드는 문장은 세 OS 공통."""

from __future__ import annotations

import os
import subprocess

import pytest

from agent_cli.mcp.client import McpClientManager, _leaf_error, humanize_error
from agent_cli.mcp.config import McpServerConfig

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX wording")


@posix_only
def test_a_missing_executable(capsys):
    m = McpClientManager()
    try:
        status = m.connect_all(
            {"x": McpServerConfig(name="x", command="no-such-program-39")}
        )
        assert status == {
            "x": "error: [Errno 2] No such file or directory: 'no-such-program-39'"
        }
        assert capsys.readouterr().err == (
            "[warn] MCP server 'x' connection failed: [Errno 2] No such file or "
            "directory: 'no-such-program-39'\n"
        )
        assert m.summary()["servers"][0]["error"] == (
            "executable not found: no-such-program-39"
        )
    finally:
        m.disconnect_all()


@posix_only
def test_the_text_is_the_os_text_on_posix():
    """Linux·macOS 의 실제 ``FileNotFoundError`` 는 만든 문장과 ``str()`` 이 글자까지 같다."""
    try:
        subprocess.Popen(["no-such-program-39"])
    except FileNotFoundError as exc:
        assert _leaf_error(exc) == str(exc)
    else:
        raise AssertionError("the program exists")


class _Group(Exception):
    """``ExceptionGroup``(3.11+)·anyio 그룹의 모양 — 잎을 ``exceptions`` 로 든다(3.10 에도 돈다)."""

    def __init__(self, exceptions):
        super().__init__("unhandled errors in a TaskGroup")
        self.exceptions = exceptions


def test_a_localized_file_not_found_in_a_group():
    """Windows 모양(현지어 strerror, 파일 이름 없음, ``winerror``)이 그룹에 싸여 와도 같은 한 문장으로."""
    leaf = FileNotFoundError(2, "지정된 파일을 찾을 수 없습니다")
    leaf.winerror = 2
    group = _Group([leaf])
    msg = _leaf_error(group)
    assert msg == f"[Errno 2] {os.strerror(2)}"
    cfg = McpServerConfig(name="x", command="no-such-program-39")
    assert humanize_error(f"error: {msg}", cfg) == (
        "executable not found: no-such-program-39"
    )
