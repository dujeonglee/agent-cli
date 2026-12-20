"""code_index 의 색인 DB 접근 — 도구 호출이 연 연결은 그 호출이 끝나면 닫혀 있다 (세 OS 공통, 3-9c).

sqlite3 연결은 자기 구문 캐시와 순환 참조를 이뤄, 쓰는 쪽이 놓아도 순환 수거(gc) 전까지 파일을 쥔다 — Windows 는 그
파일 위로 새 색인을 바꿔 넣지 못했다(3-9c VM: 조회 → 파일 수정 → 조회 에서 ``PermissionError``). gc 에 기대지 않고
연결의 닫힘을 직접 본다(``gc.disable()`` 안에서).
"""

from __future__ import annotations

import gc
import time

import pytest

from agent_cli.code_index._sqlite import sqlite3
from agent_cli.tools import code_index as code_index_tool
from agent_cli.tools.registry import TOOLS


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("def foo():\n    pass\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def opened(monkeypatch):
    """도구가 연 색인들 — 호출 뒤 그 연결이 열려 있는지 본다."""
    stores: list = []
    real = code_index_tool.load_index

    def load(path):
        store = real(path)
        stores.append(store)
        return store

    monkeypatch.setattr(code_index_tool, "load_index", load)
    gc.disable()
    yield stores
    gc.enable()


def _is_open(store) -> bool:
    try:
        store._conn.execute("SELECT 1")
        return True
    except sqlite3.ProgrammingError:
        return False


def test_a_tool_call_leaves_its_connection_open(ws, opened):
    assert TOOLS["code_index"].run({"mode": "lookup", "name": "foo"}).success
    assert len(opened) == 1 and _is_open(opened[0])


def test_query_edit_query_piles_up_connections(ws, opened):
    for i in range(3):
        if i:
            time.sleep(0.01)
            with (ws / "a.py").open("a", encoding="utf-8") as f:
                f.write(f"def bar{i}():\n    pass\n")
        assert TOOLS["code_index"].run({"mode": "lookup", "name": "foo"}).success
    assert sum(_is_open(s) for s in opened) == 3
