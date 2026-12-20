"""Windows: MCP 서버의 실행 파일이 없을 때의 문구.

Windows 의 ``FileNotFoundError`` 는 ``[WinError 2]`` 에 현지어 문장이 붙는다 — 글자로는 POSIX 의 ``No such file`` 과
같은 것인지 알 수 없다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli.mcp.client import McpClientManager
from agent_cli.mcp.config import McpServerConfig

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows wording")


def test_a_missing_executable():
    m = McpClientManager()
    try:
        m.connect_all(
            {"x": McpServerConfig(name="x", command="no-such-program-39")}, warn=False
        )
        assert m.summary()["servers"][0]["error"].startswith("[WinError 2]")
    finally:
        m.disconnect_all()
