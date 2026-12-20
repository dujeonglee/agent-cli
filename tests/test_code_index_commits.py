"""code_index 색인을 만들 때 디스크에 확정하는 횟수 (세 OS 공통, v10.190.27).

SQLite 파일 머리의 "파일 변경 수"(24번째 바이트부터 4바이트, 큰 끝)는 파일을 바꾼 트랜잭션이 확정될 때마다 하나씩
는다 — 바꿔 넣기 전의 임시 파일에 몇 번 확정했는지를 시간 없이 센다. 확정 한 번은 디스크 동기화라 Windows 러너에서
13 ms 였다(빌드 한 번 0.38초).
"""

from __future__ import annotations

import struct

from agent_cli.code_index import build
from agent_cli.code_index.builder import SQLITE_SCHEMA


def _commits(db) -> int:
    return struct.unpack(">I", db.read_bytes()[24:28])[0]


def _tree(tmp_path):
    (tmp_path / "a.py").write_text("def alpha():\n    pass\n", encoding="utf-8")
    (tmp_path / "b.py").write_text(
        "def beta():\n    return alpha()\n", encoding="utf-8"
    )


def test_a_full_build_commits_once_per_schema_statement_and_once_for_the_rows(tmp_path):
    _tree(tmp_path)
    build(tmp_path, tmp_path / ".db", verbose=False, defs_path=None, force_full=True)
    assert _commits(tmp_path / ".db") == SQLITE_SCHEMA.count(";") + 1


def test_an_incremental_build_commits_as_many(tmp_path):
    _tree(tmp_path)
    build(tmp_path, tmp_path / ".db", verbose=False, defs_path=None)
    (tmp_path / "a.py").write_text("def alpha2():\n    pass\n", encoding="utf-8")
    stats = build(tmp_path, tmp_path / ".db", verbose=False, defs_path=None)
    assert stats["reused"] == 1
    assert _commits(tmp_path / ".db") == SQLITE_SCHEMA.count(";") + 1
