"""code_index — Windows 에서 (Windows 3단계 차례 3-9c).

- 색인에 저장되고 보이는 상대 경로는 ``/`` — 종전엔 ``sub\\b.py`` 로 저장돼 ``normalize_file_path("sub/b.py")`` 가 None
  이었고 출력도 ``\\`` 였다.
- 증분 빌드가 새 색인을 바꿔 넣는다 — 종전엔 옛 색인을 읽던 이 프로세스의 연결이 열린 채라
  ``PermissionError [WinError 5]`` 였다.

POSIX 의 지금 값은 ``test_code_index_win_now.py``.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.code_index import build, load_index
from agent_cli.tools.registry import TOOLS

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("def alpha():\n    pass\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("def beta():\n    pass\n", encoding="utf-8")
    return tmp_path


class TestSlashPaths:
    def test_stored_paths_use_slashes(self, ws):
        build(ws, ws / ".db", verbose=False, defs_path=None)
        idx = load_index(ws / ".db")
        assert {f["path"] for f in idx.files} == {"a.py", "sub/b.py"}
        assert idx.normalize_file_path("sub/b.py") == "sub/b.py"
        assert idx.normalize_file_path(str(ws / "sub" / "b.py")) == "sub/b.py"

    def test_the_tool_shows_slashes(self, ws):
        r = TOOLS["code_index"].run({"mode": "file", "path": "sub/b.py"})
        assert r.success and r.output == "beta (function) sub/b.py:1-2"
        r = TOOLS["code_index"].run({"mode": "file", "path": "sub\\b.py"})
        assert r.success and r.output == "beta (function) sub/b.py:1-2"


def test_an_incremental_build_replaces_the_index(ws):
    build(ws, ws / ".db", verbose=False, defs_path=None)
    (ws / "a.py").write_text("def alpha2():\n    pass\n", encoding="utf-8")
    stats = build(ws, ws / ".db", verbose=False, defs_path=None)
    assert stats["reused"] == 1 and stats["changed"] == 1
    names = {s["name"] for s in load_index(ws / ".db").all_symbols()}
    assert names == {"alpha2", "beta"}
