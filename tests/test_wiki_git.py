"""`agent-cli wiki commit` 과 정리가 함께 쓰는 커밋 (agent_cli/wiki_git.py)."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_cli import osdep, wiki, wiki_git
from agent_cli.fsio import atomic_write_text
from agent_cli.main import app


@pytest.fixture
def folder(monkeypatch, tmp_path):
    """wiki `x` — 문서 하나, 목차, 커밋에 담기지 않아야 할 것들."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    folder = wiki.folder_of("x")
    for name in ("a.md", "index.md", "log.md", "wiki.json", "sub/b.md"):
        atomic_write_text(folder / name, f"{name}\n")
    wiki.leave_note(folder, "one", session="1")
    return folder


def _commit(message: str = "why", name: str = "x") -> tuple[int, list[str]]:
    r = CliRunner().invoke(app, ["wiki", "commit", name, "--message", message])
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception
    return r.exit_code, r.output.splitlines()


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), *args],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


def test_only_pages_and_the_index(folder):
    code, (line,) = _commit("why\n\nmore — 한글")
    assert code == 0
    assert re.fullmatch(r"Committed [0-9a-f]{7,} in x: `a\.md`, `index\.md`\.", line)
    assert _git(folder, "log", "--format=%an <%ae>%n%B").strip() == (
        "agent-cli <agent-cli@localhost>\nwhy\n\nmore — 한글"
    )
    assert _git(folder, "ls-files").split() == ["a.md", "index.md"]


def test_changed_new_and_deleted(folder):
    _commit()
    atomic_write_text(folder / "문서.md", "a.md\n")
    (folder / "a.md").unlink()
    _, (line,) = _commit()
    assert line.endswith(" in x: `a.md`, `문서.md`.")


def test_nothing_changed(folder):
    _commit()
    atomic_write_text(folder / "log.md", "more\n")
    assert _commit() == (0, ["Nothing to commit in x: no page changed."])
    assert _git(folder, "rev-list", "--count", "HEAD").strip() == "1"


def test_no_pages(folder):
    for name in ("a.md", "index.md"):
        (folder / name).unlink()
    assert _commit() == (0, ["Nothing to commit in x: no page changed."])


def test_what_someone_staged_is_not_taken(folder):
    _commit()
    _git(folder, "add", "wiki.json")
    atomic_write_text(folder / "a.md", "new\n")
    assert _commit()[1][0].endswith(" in x: `a.md`.")


def test_the_users_git_does_not_matter(folder, monkeypatch, tmp_path):
    """위쪽 저장소·물려받은 `GIT_DIR`·전역 설정(서명 강제, 작성자 없음)."""
    above = tmp_path / "home"
    _git(above, "init", "-q")
    config = tmp_path / "gitconfig"
    config.write_text("[commit]\n\tgpgsign = true\n[user]\n\tuseConfigOnly = true\n")
    with monkeypatch.context() as m:
        m.setenv("GIT_DIR", str(above / ".git"))
        m.setenv("GIT_CONFIG_GLOBAL", str(config))
        assert _commit()[0] == 0
    assert _git(folder, "ls-files").split() == ["a.md", "index.md"]
    assert _git(above, "ls-files") == ""


def test_git_fails(folder):
    _commit()
    atomic_write_text(folder / "a.md", "new\n")
    (folder / ".git" / "index.lock").touch()
    code, (line,) = _commit()  # git 의 여러 줄이 한 줄이다
    assert code == 1
    assert line.startswith("Could not commit x: git add failed: ")


def test_without_git(folder, monkeypatch):
    monkeypatch.setattr(wiki_git, "installed", lambda: False)
    assert _commit() == (0, ["git is not installed, so no history is kept."])


def test_while_it_is_being_tidied(folder):
    fd = os.open(folder / ".tidy.lock", os.O_RDWR | os.O_CREAT)
    osdep.try_lock(fd, shared=False)
    try:
        assert _commit() == (1, ["x is being tidied by another process."])
    finally:
        os.close(fd)
    assert not (folder / ".git").exists()


@pytest.mark.parametrize("name", ["nope", "../x"])
def test_unknown_name(folder, name):
    assert _commit(name=name) == (2, [f"There is no wiki named {name!r}."])


def test_a_message_is_needed(folder):
    assert CliRunner().invoke(app, ["wiki", "commit", "x"]).exit_code == 2
