"""경로를 받는 도구의 입구 열 개 — 받은 값을 그대로 ``_run`` 에 넘긴다, 지금 값 고정 (Windows 3단계 차례 3-4b).

모든 도구 호출은 `Tool.run` 을 지난다(`strip_prefix` → `validate` → `_run`). POSIX 에서는 경로 인자가 적힌 글자
그대로 도구 본문에 닿는다. 도구 본문은 돌리지 않는다(``_run`` 을 바꿔 끼워 받은 인자만 본다).
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.tools.registry import TOOLS
from agent_cli.tools.result import ToolResult

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 동작")

CASES = [
    ("read_file", {"path": "/tmp/a"}, "path"),
    (
        "edit_file",
        {"path": "/tmp/a", "op": "replace", "pos": "1#AA", "lines": ["b"]},
        "path",
    ),
    ("write_file", {"path": "/tmp/a", "content": "c"}, "path"),
    ("view_image", {"path": "/tmp/a.png"}, "path"),
    ("view_video", {"path": "/tmp/a.mp4"}, "path"),
    ("fetch", {"url": "https://example.com", "download_to": "/tmp/a"}, "download_to"),
    ("browser", {"mode": "open", "url": "/tmp/a.html"}, "url"),
    ("monitor", {"mode": "add", "file": "/tmp/a.log", "pattern": "x"}, "file"),
    ("snapshot", {"mode": "list", "path": "/tmp/a"}, "path"),
    ("code_index", {"mode": "file", "path": "/tmp/a"}, "path"),
]


@pytest.mark.parametrize(("name", "args", "key"), CASES, ids=[c[0] for c in CASES])
def test_the_path_reaches_the_tool_as_written(monkeypatch, name, args, key):
    seen: list[dict] = []

    def spy(std, *, ctx=None):
        seen.append(std)
        return ToolResult(True)

    monkeypatch.setattr(TOOLS[name], "_run", spy)
    assert TOOLS[name].run(dict(args)).success
    assert seen == [args]
    assert seen[0][key] == args[key]
