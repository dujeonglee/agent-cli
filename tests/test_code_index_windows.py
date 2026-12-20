"""code_index — Windows 에서 (Windows 3단계 차례 3-9c).

- 색인에 저장되고 보이는 상대 경로는 ``/`` — 종전엔 ``sub\\b.py`` 로 저장돼 ``normalize_file_path("sub/b.py")`` 가 None
  이었고 출력도 ``\\`` 였다.
- 같은 프로세스에서 조회 → 파일 수정(셸·``edit_file``·``write_file``) → 조회 가 예외 없이 된다 — 종전엔 앞 조회가 연
  연결이 순환 수거 전까지 남아 바꿔 넣기가 ``PermissionError`` 였다(VM ``v25_reindex.py``).
- 증분 빌드가 새 색인을 바꿔 넣는다 — 종전엔 옛 색인을 읽던 이 프로세스의 연결이 열린 채라
  ``PermissionError [WinError 5]`` 였다.
- ``path`` 를 받는 모드(``list``·``fetch``·``file``)는 이 OS 가 파일 이름으로 쓸 수 없는 조각을 열기 전에 거절한다 —
  다른 도구와 같은 판정·같은 문장(여는 자리에 덫을 놓아 거절이 먼저임을 본다).

POSIX 의 지금 값은 ``test_code_index_win_now.py``.
"""

from __future__ import annotations

import sys
import time

import pytest

from agent_cli.code_index import build, load_index
from agent_cli.tools import code_index as code_index_tool
from agent_cli.tools.read_file import compute_line_hash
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


def _trap(*args, **kwargs):
    raise AssertionError("the index was touched before the name was refused")


@pytest.mark.parametrize("mode", ["list", "fetch", "file"])
def test_a_device_name_is_refused_before_anything(ws, monkeypatch, mode):
    monkeypatch.setattr(code_index_tool, "_ensure_index", _trap)
    args = {"mode": mode, "path": "CON"}
    if mode == "fetch":
        args["name"] = "x"
    r = TOOLS["code_index"].run(args)
    assert not r.success
    assert r.error == (
        'code_index: "CON" cannot be used — the name "CON" is a reserved device '
        "name on this system."
    )


def test_query_edit_query_three_times(ws):
    # 수정 전에 세 번 — 둘째·셋째는 바뀐 것이 없어 build() 가 일찍 돌아가는 길(실제 도구 길에서 가장 흔한 경우)
    for _ in range(3):
        assert TOOLS["code_index"].run({"mode": "lookup", "name": "alpha"}).success
    for i in range(3):
        time.sleep(1.1)
        with (ws / "a.py").open("a", encoding="utf-8", newline="\n") as f:
            f.write(f"def bar{i}():\n    pass\n")
        r = TOOLS["code_index"].run({"mode": "lookup", "name": f"bar{i}"})
        assert r.success and f"bar{i}" in r.output


def test_edit_and_write_refresh_the_index_then_query(ws):
    assert TOOLS["code_index"].run({"mode": "lookup", "name": "alpha"}).success
    first = (ws / "a.py").read_text(encoding="utf-8").split("\n")[0]
    r = TOOLS["edit_file"].run(
        {
            "path": "a.py",
            "op": "replace",
            "pos": f"1#{compute_line_hash(1, first)}",
            "lines": ["def gamma():"],
        }
    )
    assert r.success, r.error
    out = TOOLS["code_index"].run({"mode": "lookup", "name": "gamma"})
    assert out.success and "a.py" in out.output
    r = TOOLS["write_file"].run({"path": "c.py", "content": "def delta():\n    pass\n"})
    assert r.success, r.error
    out = TOOLS["code_index"].run({"mode": "lookup", "name": "delta"})
    assert out.success and "c.py" in out.output
