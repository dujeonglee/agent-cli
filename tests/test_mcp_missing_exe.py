"""MCP 서버의 실행 파일이 없을 때의 문구 (Linux·macOS — 글자 그대로)."""

from __future__ import annotations

import os

import pytest

from agent_cli.mcp.client import McpClientManager
from agent_cli.mcp.config import McpServerConfig

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX wording")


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
