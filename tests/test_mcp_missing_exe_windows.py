"""Windows: MCP 서버의 실행 파일이 없을 때의 문구.

Windows 의 ``FileNotFoundError`` 는 ``[WinError 2]`` 에 현지어 문장이 붙는다 — 글자로는 POSIX 의 ``No such file`` 과
같은 것인지 알 수 없어, 예외의 종류로 한 모양을 만든다(v10.190.35). 부팅 줄·🔌 칩이 세 OS 에서 같은 문장이다.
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
        assert m.summary()["servers"][0]["error"] == (
            "executable not found: no-such-program-39"
        )
    finally:
        m.disconnect_all()
