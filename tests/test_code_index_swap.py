"""code_index 의 새 색인 바꿔 넣기 — 옛 색인을 읽던 연결은 바꿔 넣기 전에 닫혀 있다 (세 OS 공통, 3-9c).

빌더는 증분 빌드에서 옛 색인을 열어 두고(재사용할 파일 목록·id) 새 색인을 옆 파일에 쓴 뒤 ``osdep.replace`` 로 덮는다.
Windows 는 열린 파일 위로 바꿔 넣지 못해 ``PermissionError [WinError 5]`` 가 났다(3-9 VM). 바꿔 넣는 순간 이 프로세스가
그 파일을 쥔 연결이 없는지를 본다 — 옛 색인이 판이 달라 다시 만드는 길도 같다.
"""

from __future__ import annotations

import pytest

from agent_cli import osdep
from agent_cli.code_index import build
from agent_cli.code_index import builder as builder_mod
from agent_cli.code_index._sqlite import sqlite3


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
