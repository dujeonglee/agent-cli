"""code_index 의 색인과 민감 경로 사전 (세 OS 공통).

색인은 작업 폴더를 걸어 코드 파일을 담고, 이후 `lookup`·`fetch` 가 그 심볼·본문을 내놓는다. 그래서 사전에 걸리는
폴더·파일은 색인에 넣지 않는다 — 판정은 guard 와 같은 `sensitive_reason`, 묻지 않고 조용히(`_SKIP_DIRS` 처럼).
보통의 프로젝트 폴더에서 판정은 뿌리의 한 번뿐이다(링크인 항목만 더).
"""

from __future__ import annotations

import fnmatch
import os

import pytest

from agent_cli import osdep
from agent_cli.code_index import build
from agent_cli.code_index.languages import get_supported_extensions
from agent_cli.tools import _sensitive
from agent_cli.tools.code_index import _ensure_index, _resolve_db_path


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


def _indexed_from(monkeypatch, cwd) -> list[str]:
    """도구가 쓰는 길(`_ensure_index` — 뿌리는 작업 폴더)로 색인한 파일들."""
    monkeypatch.chdir(cwd)
    with _ensure_index() as (store, _root):
        return sorted(f["path"] for f in store.files)


def test_a_home_root_leaves_the_credential_directory_out(home, monkeypatch):
    assert _indexed_from(monkeypatch, home) == ["proj/a.py"]


def test_a_credential_directory_root_indexes_nothing(home, monkeypatch):
    assert _indexed_from(monkeypatch, home / ".ssh") == []


def test_a_link_to_a_credential_file_is_left_out(home, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "main.py").write_text("x = 1\n", encoding="utf-8")
    try:
        os.symlink(home / ".ssh" / "helper.py", ws / "link.py")
        os.symlink(home / "proj" / "a.py", ws / "plain_link.py")
    except OSError:
        pytest.skip("symbolic links cannot be made here")
    assert _indexed_from(monkeypatch, ws) == ["main.py", "plain_link.py"]


def test_a_link_to_a_folder_is_not_entered(home, tmp_path, monkeypatch):
    """링크인 폴더로는 들어가지 않는다 — 자기 자신을 가리켜도 끝난다."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "main.py").write_text("x = 1\n", encoding="utf-8")
    try:
        os.symlink(home / "proj", ws / "lib", target_is_directory=True)
        os.symlink(ws, ws / "loop", target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links cannot be made here")
    assert _indexed_from(monkeypatch, ws) == ["main.py"]


def test_rows_already_in_the_index_go_at_the_next_update(home, monkeypatch):
    """사전을 보지 않고 만든 색인(이 판 전의 색인)의 행은 다음 갱신에서 없어진 파일처럼 지워진다."""
    monkeypatch.chdir(home)
    build(home, _resolve_db_path(), verbose=False, defs_path=None)
    assert _indexed_from(monkeypatch, home) == ["proj/a.py"]


def test_an_ordinary_root_judges_once(home, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    (ws / "src" / "deep").mkdir(parents=True)
    (ws / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (ws / "src" / "deep" / "b.py").write_text("y = 2\n", encoding="utf-8")
    calls = []
    real = _sensitive.sensitive_reason

    def counting(path):
        calls.append(str(path))
        return real(path)

    monkeypatch.setattr(_sensitive, "sensitive_reason", counting)
    assert _indexed_from(monkeypatch, ws) == ["src/a.py", "src/deep/b.py"]
    assert len(calls) == 1


def test_may_hold_sensitive(home, tmp_path, monkeypatch):
    assert _sensitive.may_hold_sensitive(home)
    assert not _sensitive.may_hold_sensitive(home / "proj")
    assert not _sensitive.may_hold_sensitive(tmp_path / "elsewhere")
    monkeypatch.setattr(osdep, "identity_compared", lambda resolved: True)
    assert _sensitive.may_hold_sensitive(home / "proj")


def test_name_patterns_never_match_an_indexed_extension():
    """가드: 사전의 이름 규칙은 색인하는 확장자와 겹치지 않는다 — 그래서 보통 뿌리에서 파일마다 판정하지 않아도 된다.
    겹치는 이름이 사전에 들어오면 `walk_filter` 의 뿌리 지름길을 다시 봐야 한다."""
    exts = get_supported_extensions()
    names = [*_sensitive._NAMES, *_sensitive._FILES, *_sensitive._WORKSPACE_FILES]
    clash = [
        (n, e)
        for n in names
        for e in exts
        if n.endswith(e) or fnmatch.fnmatch("x" + e, os.path.basename(n))
    ]
    assert clash == []
