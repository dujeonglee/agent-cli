"""code_index 의 색인과 민감 경로 사전 (세 OS 공통).

색인은 작업 폴더를 걸어 코드 파일을 담고, 이후 `lookup`·`fetch` 가 그 심볼·본문을 내놓는다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli.code_index import build, load_index


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = (tmp_path / "home").resolve()
    (h / ".ssh").mkdir(parents=True)
    (h / ".ssh" / "helper.py").write_text(
        "def secret_fn():\n    pass\n", encoding="utf-8"
    )
    (h / "proj").mkdir()
    (h / "proj" / "a.py").write_text("def plain_fn():\n    pass\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


def _indexed(root, db) -> list[str]:
    build(root, db, verbose=False, defs_path=None)
    store = load_index(db)
    try:
        return sorted(f["path"] for f in store.files)
    finally:
        store.close()


def test_a_home_root_indexes_the_credential_directory(home, tmp_path):
    assert _indexed(home, tmp_path / "i.db") == [".ssh/helper.py", "proj/a.py"]


def test_a_credential_directory_root_is_indexed(home, tmp_path):
    assert _indexed(home / ".ssh", tmp_path / "i.db") == ["helper.py"]


def test_a_link_to_a_credential_file_is_indexed(home, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    try:
        os.symlink(home / ".ssh" / "helper.py", ws / "link.py")
    except OSError:
        pytest.skip("symbolic links cannot be made here")
    assert _indexed(ws, tmp_path / "i.db") == ["link.py"]
