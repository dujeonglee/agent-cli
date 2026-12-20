"""Windows: 색인의 민감 폴더 건너뛰기 — ``\\\\`` 뿌리(정체로 비교)와 정션.

정션은 심볼릭 링크가 아니라 걸음이 종전처럼 따라 들어간다 — 사전에 걸리는 곳을 가리키면 빠지고, 아니면 그대로
담긴다. 관리 공유(``\\\\localhost\\C$``)를 못 여는 기계에서는 ``\\\\`` 뿌리 시험을 건너뛴다.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent_cli.code_index import build, load_index
from agent_cli.tools import _sensitive

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows junctions and UNC")


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = (tmp_path / "home").resolve()
    (h / ".ssh").mkdir(parents=True)
    (h / ".ssh" / "helper.py").write_text(
        "def secret_fn():\n    pass\n", encoding="utf-8"
    )
    (h / "proj").mkdir()
    (h / "proj" / "a.py").write_text("def plain_fn():\n    pass\n", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("HOME", str(h))
    return h


def _indexed(root, db) -> list[str]:
    build(root, db, verbose=False, defs_path=None, skip=_sensitive.walk_filter(root))
    store = load_index(db)
    try:
        return sorted(f["path"] for f in store.files)
    finally:
        store.close()


def _junction(link, target) -> None:
    r = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    if r.returncode != 0:
        pytest.skip("a junction cannot be made here")


def test_a_junction_to_a_credential_directory_is_left_out(home, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "main.py").write_text("x = 1\n", encoding="utf-8")
    _junction(ws / "keys", home / ".ssh")
    _junction(ws / "lib", home / "proj")
    try:
        assert _indexed(ws, tmp_path / "i.db") == ["lib/a.py", "main.py"]
    finally:
        os.rmdir(ws / "keys")
        os.rmdir(ws / "lib")


def test_an_admin_share_root_leaves_the_credential_directory_out(home, tmp_path):
    drive, rest = os.path.splitdrive(str(home))
    unc = f"\\\\localhost\\{drive[0]}${rest}"
    if not os.path.exists(unc):
        pytest.skip("the admin share \\\\localhost\\C$ is not reachable here")
    assert _indexed(Path(unc), tmp_path / "i.db") == ["proj/a.py"]
