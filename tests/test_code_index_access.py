"""code_index 의 색인 DB 접근 — 도구 호출이 연 연결은 그 호출이 끝나면 닫혀 있다 (세 OS 공통, 3-9c).

sqlite3 연결은 자기 구문 캐시와 순환 참조를 이뤄, 쓰는 쪽이 놓아도 순환 수거(gc) 전까지 파일을 쥔다 — Windows 는 그
파일 위로 새 색인을 바꿔 넣지 못했다(3-9c VM: 조회 → 파일 수정 → 조회 에서 ``PermissionError``). gc 에 기대지 않고
연결의 닫힘을 직접 본다(``gc.disable()`` 안에서). 계약: 도구의 색인 조회는 ``with _ensure_index() as (store, root):`` 블록
안에서만 — 블록을 나오면 닫힌다. 가드가 DB 를 여는 자리를 소스에서 센다.
"""

from __future__ import annotations

import ast
import gc
import time
from pathlib import Path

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


def test_a_tool_call_closes_its_connection(ws, opened):
    assert TOOLS["code_index"].run({"mode": "lookup", "name": "foo"}).success
    assert len(opened) == 1 and not _is_open(opened[0])


def test_query_edit_query_leaves_no_connection_open(ws, opened):
    for i in range(3):
        if i:
            time.sleep(0.01)
            with (ws / "a.py").open("a", encoding="utf-8") as f:
                f.write(f"def bar{i}():\n    pass\n")
        assert TOOLS["code_index"].run({"mode": "lookup", "name": "foo"}).success
    assert len(opened) == 3 and not any(_is_open(s) for s in opened)


def test_an_error_inside_the_block_still_closes(ws, opened):
    with pytest.raises(RuntimeError), code_index_tool._ensure_index() as (store, _):
        raise RuntimeError("boom")
    assert opened == [store] and not _is_open(store)


#: 색인 DB 를 여는 호출이 있어도 되는 자리 — ``(파일, 둘러싼 함수, 부르는 이름)``. 도구 쪽은 ``_ensure_index`` 하나,
#: 빌더는 증분 판정의 옛 색인(``build``)과 새 색인 쓰기(``write_sqlite_index``). ``history`` 의 연결은 메모리 DB 라
#: 색인과 무관하다.
ALLOWED = {
    ("agent_cli/tools/code_index.py", "_ensure_index", "load_index"),
    ("agent_cli/code_index/builder.py", "build", "load_index"),
    ("agent_cli/code_index/builder.py", "write_sqlite_index", "sqlite3.connect"),
    ("agent_cli/code_index/store.py", "load_index", "IndexStore"),
    ("agent_cli/code_index/store.py", "IndexStore.__init__", "sqlite3.connect"),
    ("agent_cli/tools/history.py", "_build_db", "sqlite3.connect"),
}


def _db_openers() -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    repo = Path(__file__).resolve().parent.parent
    for f in sorted((repo / "agent_cli").rglob("*.py")):
        rel = f.relative_to(repo).as_posix()

        def visit(node, where: tuple[str, ...], rel=rel):
            for child in ast.iter_child_nodes(node):
                if isinstance(
                    child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                ):
                    visit(child, (*where, child.name))
                    continue
                if isinstance(child, ast.Call):
                    fn = child.func
                    if isinstance(fn, ast.Name) and fn.id in (
                        "load_index",
                        "IndexStore",
                    ):
                        found.add((rel, ".".join(where), fn.id))
                    elif isinstance(fn, ast.Attribute) and fn.attr in (
                        "load_index",
                        "IndexStore",
                    ):
                        found.add((rel, ".".join(where), fn.attr))
                    elif (
                        isinstance(fn, ast.Attribute)
                        and fn.attr == "connect"
                        and isinstance(fn.value, ast.Name)
                        and fn.value.id == "sqlite3"
                    ):
                        found.add((rel, ".".join(where), "sqlite3.connect"))
                visit(child, where)

        visit(ast.parse(f.read_text(encoding="utf-8")), ())
    return found


def test_the_index_is_opened_only_at_the_agreed_places():
    assert _db_openers() == ALLOWED
