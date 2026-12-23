"""색인의 시작 폴더 — cwd 에서 위로 올라가 ``.agent-cli/`` 가 있는 첫 폴더, 없으면 cwd.

홈의 ``~/.agent-cli/`` 는 전역 설정 폴더다(`paths.user_dir`). 프로젝트 표시가 아니라 지나간다 —
표시로 읽으면 홈 아래 아무 폴더에서나 홈 전체가 색인 대상이 된다.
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


def test_a_folder_under_home_without_a_project_marker_is_its_own_root(
    home, monkeypatch
):
    assert _root_from(monkeypatch, home / "work" / "src") == (home / "work" / "src")


def test_a_project_under_home_is_the_root_from_its_subfolder(home, monkeypatch):
    (home / "proj" / ".agent-cli").mkdir(parents=True)
    assert _root_from(monkeypatch, home / "proj" / "src") == home / "proj"


def test_home_itself_is_the_root_when_it_is_the_cwd(home, monkeypatch):
    (home.parent / ".agent-cli").mkdir()
    assert _root_from(monkeypatch, home) == home


def test_a_home_reached_through_a_link_is_still_passed(tmp_path, home, monkeypatch):
    """``HOME`` 이 링크로 적혀 있어도 같은 자리다."""
    link = tmp_path / "home-link"
    try:
        link.symlink_to(home, target_is_directory=True)
    except OSError:
        pytest.skip("a symlink cannot be made here")
    monkeypatch.setenv("HOME", str(link))
    monkeypatch.setenv("USERPROFILE", str(link))
    assert _root_from(monkeypatch, home / "work") == home / "work"
