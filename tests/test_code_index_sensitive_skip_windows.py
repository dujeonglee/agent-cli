"""Windows: 색인의 민감 폴더 건너뛰기(``\\\\`` 뿌리 — 정체로 비교)와 정션.

정션은 심볼릭 링크가 아니지만 링크로 친다 — 어디를 가리키든 걸음이 들어가지 않는다. 관리 공유(``\\\\localhost\\C$``)를 못 여는 기계에서는 ``\\\\`` 뿌리 시험을 건너뛴다.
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


def test_a_junction_is_not_entered(home, tmp_path):
    """정션으로는 들어가지 않는다 — 사전에 걸리는 곳을 가리키든 보통 폴더를 가리키든."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "main.py").write_text("x = 1\n", encoding="utf-8")
    _junction(ws / "keys", home / ".ssh")
    _junction(ws / "lib", home / "proj")
    try:
        assert _indexed(ws, tmp_path / "i.db") == ["main.py"]
    finally:
        os.rmdir(ws / "keys")
        os.rmdir(ws / "lib")


def test_a_junction_to_its_own_folder_does_not_loop(home, tmp_path):
    """자기 폴더를 가리키는 정션(``AppData\\Local\\Application Data`` 의 모양)이 있어도 색인이 끝난다."""
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    _junction(ws / "src" / "Application Data", ws / "src")
    try:
        assert _indexed(ws, tmp_path / "i.db") == ["src/a.py"]
    finally:
        os.rmdir(ws / "src" / "Application Data")


def test_an_admin_share_root_leaves_the_credential_directory_out(home, tmp_path):
    drive, rest = os.path.splitdrive(str(home))
    unc = f"\\\\localhost\\{drive[0]}${rest}"
    if not os.path.exists(unc):
        pytest.skip("the admin share \\\\localhost\\C$ is not reachable here")
    assert _indexed(Path(unc), tmp_path / "i.db") == ["proj/a.py"]
