"""code_index — POSIX 의 지금 값 고정 (Windows 3단계 차례 3-9c).

Windows 에서만 달라지는 셋: 색인에 저장되는 상대 경로의 구분자(Windows 의 ``str(Path)`` 는 ``\\``), 바꿔 넣기 전에 옛 색인을
읽던 연결, ``path`` 의 장치 이름 판정. POSIX 에서는 지금처럼: 저장·출력되는 경로는 ``/``, ``CON`` 은 보통 이름이다.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.code_index import build, load_index
from agent_cli.tools.registry import TOOLS

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("def alpha():\n    pass\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("def beta():\n    pass\n", encoding="utf-8")
    return tmp_path


def test_stored_paths_use_slashes(ws):
    build(ws, ws / ".db", verbose=False, defs_path=None)
    idx = load_index(ws / ".db")
    assert {f["path"] for f in idx.files} == {"a.py", "sub/b.py"}
    assert idx.normalize_file_path("sub/b.py") == "sub/b.py"
    assert idx.normalize_file_path("b.py") == "sub/b.py"


def test_the_tool_shows_slashes(ws):
    r = TOOLS["code_index"].run({"mode": "file", "path": "sub/b.py"})
    assert r.success and r.output == "beta (function) sub/b.py:1-2"


def test_an_incremental_build_reuses_the_old_index(ws):
    build(ws, ws / ".db", verbose=False, defs_path=None)
    (ws / "a.py").write_text("def alpha2():\n    pass\n", encoding="utf-8")
    stats = build(ws, ws / ".db", verbose=False, defs_path=None)
    assert stats["reused"] == 1 and stats["changed"] == 1
    names = {s["name"] for s in load_index(ws / ".db").all_symbols()}
    assert names == {"alpha2", "beta"}


@pytest.mark.parametrize(
    ("mode", "want"),
    [
        ("list", "file not found: CON"),
        ("fetch", "file not found: CON"),
    ],
)
def test_con_is_an_ordinary_missing_name(ws, mode, want):
    args = {"mode": mode, "path": "CON"}
    if mode == "fetch":
        args["name"] = "x"
    assert TOOLS["code_index"].run(args).error == want


def test_file_mode_with_con_finds_no_symbols(ws):
    r = TOOLS["code_index"].run({"mode": "file", "path": "CON"})
    assert r.success and r.output == "No symbols in CON."
