"""색인의 시작 폴더 — cwd 에서 위로 올라가 ``.agent-cli/`` 가 있는 첫 폴더, 없으면 cwd.

홈의 ``~/.agent-cli/`` 는 전역 설정 폴더다(`paths.user_dir`). 프로젝트 표시로 읽으면 홈 전체가 색인 대상이 된다.
"""

from __future__ import annotations

import pytest

from agent_cli.tools.code_index import _resolve_index_root


@pytest.fixture
def home(tmp_path, monkeypatch):
    """전역 설정 폴더가 있는 홈. 진짜 홈은 보지 않는다."""
    h = (tmp_path / "home").resolve()
    (h / ".agent-cli").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


def _root_from(monkeypatch, d):
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(d)
    return _resolve_index_root()


def test_a_folder_under_home_without_a_project_marker_now(home, monkeypatch):
    assert _root_from(monkeypatch, home / "work" / "src") == home


def test_a_project_under_home_is_the_root_from_its_subfolder(home, monkeypatch):
    (home / "proj" / ".agent-cli").mkdir(parents=True)
    assert _root_from(monkeypatch, home / "proj" / "src") == home / "proj"


def test_home_itself_is_the_root_when_it_is_the_cwd(home, monkeypatch):
    (home.parent / ".agent-cli").mkdir()
    assert _root_from(monkeypatch, home) == home
