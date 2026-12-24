"""code_index 의 새 색인 바꿔 넣기 — 옛 색인을 읽던 연결은 바꿔 넣기 전에 닫혀 있다 (세 OS 공통, 3-9c).

빌더는 증분 빌드에서 옛 색인을 열어 두고(재사용할 파일 목록·id) 새 색인을 옆 파일에 쓴 뒤 ``osdep.replace`` 로 덮는다.
Windows 는 열린 파일 위로 바꿔 넣지 못해 ``PermissionError [WinError 5]`` 가 났다(3-9 VM). 바꿔 넣는 순간 이 프로세스가
그 파일을 쥔 연결이 없는지를 본다 — 옛 색인이 판이 달라 다시 만드는 길도 같다.
"""

from __future__ import annotations

import gc

import pytest

from agent_cli import osdep
from agent_cli.code_index import build
from agent_cli.code_index import builder as builder_mod
from agent_cli.code_index._sqlite import sqlite3
from agent_cli.tools.registry import TOOLS


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "a.py").write_text("def alpha():\n    pass\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def beta():\n    pass\n", encoding="utf-8")
    return tmp_path


def _watch(monkeypatch) -> list:
    """빌더가 연 옛 색인들 — 바꿔 넣을 때 모두 닫혀 있어야 한다."""
    opened: list = []
    real_load, real_replace = builder_mod.load_index, osdep.replace

    def load(path):
        store = real_load(path)
        opened.append(store)
        return store

    def replace(src, dst):
        for store in opened:
            with pytest.raises(sqlite3.ProgrammingError):
                store._conn.execute("SELECT 1")
        real_replace(src, dst)

    monkeypatch.setattr(builder_mod, "load_index", load)
    monkeypatch.setattr(osdep, "replace", replace)
    return opened


def test_an_incremental_build_closes_the_old_index_first(ws, monkeypatch):
    build(ws, ws / ".db", verbose=False, defs_path=None)
    opened = _watch(monkeypatch)
    (ws / "a.py").write_text("def alpha2():\n    pass\n", encoding="utf-8")
    stats = build(ws, ws / ".db", verbose=False, defs_path=None)
    assert opened and stats["reused"] == 1


def test_a_rebuild_of_an_outdated_index_closes_it_first(ws, monkeypatch):
    build(ws, ws / ".db", verbose=False, defs_path=None)
    opened = _watch(monkeypatch)
    monkeypatch.setattr(builder_mod, "SCHEMA_VERSION", -1)
    stats = build(ws, ws / ".db", verbose=False, defs_path=None)
    assert opened and stats["reused"] == 0


@pytest.fixture
def nogc():
    gc.disable()
    yield
    gc.enable()


def _opened_by_build(monkeypatch) -> list:
    """빌더가 연 옛 색인들(바꿔 넣는 순간을 보지 않는다 — 나간 뒤의 상태를 본다)."""
    opened: list = []
    real_load = builder_mod.load_index

    def load(path):
        store = real_load(path)
        opened.append(store)
        return store

    monkeypatch.setattr(builder_mod, "load_index", load)
    return opened


def _open(store) -> bool:
    try:
        store._conn.execute("SELECT 1")
        return True
    except sqlite3.ProgrammingError:
        return False


def test_an_unchanged_build_closes_the_old_index(ws, monkeypatch, nogc):
    """바뀐 것이 없는 빌드는 일찍 돌아간다 — 그 길에서도 연 옛 색인은 닫혀 있다."""
    build(ws, ws / ".db", verbose=False, defs_path=None)
    opened = _opened_by_build(monkeypatch)
    stats = build(ws, ws / ".db", verbose=False, defs_path=None)
    assert stats["unchanged"] is True
    assert len(opened) == 1 and not _open(opened[0])


def test_three_tool_calls_leave_no_index_connection_open(ws, monkeypatch, nogc):
    monkeypatch.chdir(ws)
    opened = _opened_by_build(monkeypatch)
    for _ in range(3):
        assert TOOLS["code_index"].run({"mode": "lookup", "name": "alpha"}).success
    assert len(opened) == 2 and not any(_open(s) for s in opened)


def test_a_build_that_fails_midway_closes_the_old_index(ws, monkeypatch, nogc):
    build(ws, ws / ".db", verbose=False, defs_path=None)
    (ws / "a.py").write_text("def alpha3():\n    pass\n", encoding="utf-8")
    opened = _opened_by_build(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("write failed")

    monkeypatch.setattr(builder_mod, "write_sqlite_index", boom)
    with pytest.raises(RuntimeError):
        build(ws, ws / ".db", verbose=False, defs_path=None)
    assert len(opened) == 1 and not _open(opened[0])


def _empty(db):
    db.write_bytes(b"")


def _not_sqlite(db):
    db.write_bytes(b"not a database" * 100)


def _no_meta_table(db):
    conn = sqlite3.connect(str(db))
    conn.execute("DROP TABLE meta")
    conn.commit()
    conn.close()


@pytest.mark.parametrize("damage", [_empty, _not_sqlite, _no_meta_table])
def test_a_rebuild_over_a_broken_index_closes_it_first(ws, monkeypatch, damage):
    """읽히지 않는 옛 색인 위로 다시 만들 때도 바꿔 넣기 전에 닫는다(v10.191.2 — 종전엔 쥔 채 바꿔 넣어, Windows 에서
    그 파일을 손으로 지울 때까지 ``WinError 5`` 로 실패했다)."""
    db = ws / ".db"
    build(ws, db, verbose=False, defs_path=None)
    damage(db)
    opened = _opened_by_build(monkeypatch)
    real_replace, held = osdep.replace, []

    def replace(src, dst):
        held.extend(_open(store) for store in opened)
        real_replace(src, dst)

    monkeypatch.setattr(osdep, "replace", replace)
    stats = build(ws, db, verbose=False, defs_path=None)
    assert held == [False]
    assert stats["changed"] == 2 and stats["reused"] == 0
