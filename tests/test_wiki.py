"""LLM wiki 의 폴더 — 이름, 메모, 문서·목차의 사실 (agent_cli/wiki.py)."""

from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_cli import wiki
from agent_cli.paths import wikis_dir


@pytest.fixture
def home(monkeypatch, tmp_path):
    """시험의 홈 — 진짜 ``~/.agent-cli`` 를 읽지도 쓰지도 않는다."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return tmp_path / "home"


class TestName:
    @pytest.mark.parametrize("name", ["a", "7", "agent-cli", "a" * 40, "0-"])
    def test_accepted(self, name):
        assert wiki.check_name(name) == name

    @pytest.mark.parametrize(
        "name",
        ["My Wiki", "Agent", "-a", "a" * 41, "", "a/b", "..", "a.b", "위키", "a\n"],
    )
    def test_refused(self, name):
        with pytest.raises(ValueError) as e:
            wiki.check_name(name)
        assert str(e.value) == (
            'use 1-40 lowercase letters, digits or "-", starting with a letter or '
            f"digit; got {name!r}"
        )

    def test_a_name_this_os_reserves_is_refused(self, monkeypatch):
        monkeypatch.setattr(
            wiki.osdep, "file_name_problem", lambda n: "is a reserved device name"
        )
        with pytest.raises(ValueError):
            wiki.check_name("con")


class TestFolder:
    def test_home_is_read_when_asked(self, home):
        assert wikis_dir() == home / ".agent-cli" / "wikis"
        assert wiki.folder_of("x") == wikis_dir() / "x"

    def test_nothing_there(self, home):
        f = wiki.folder_of("x")
        assert wiki.names() == []
        assert (wiki.pages(f), wiki.notes(f), wiki.index_lines(f)) == ([], [], [])
        assert not home.exists()

    def test_what_counts_as_a_page(self, home):
        f = wiki.folder_of("x")
        (f / "inbox").mkdir(parents=True)
        for n in ("index.md", "log.md", "b.md", "a.md", ".a.md-x.tmp", "wiki.json"):
            (f / n).write_text("- one\n\n- two  \n", encoding="utf-8")
        (wikis_dir() / "Not A Name").mkdir()
        assert [p.name for p in wiki.pages(f)] == ["a.md", "b.md"]
        assert wiki.index_lines(f) == ["- one", "- two"]
        assert wiki.names() == ["x"]


class TestLeaveNote:
    def test_file(self, home, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        f = wiki.folder_of("x")
        assert wiki.leave_note(f, "  tests need `-n 4`\n", session="1791") is True
        [note] = wiki.notes(f)
        assert re.fullmatch(r"\d{4}-\d\d-\d\d-[0-9a-f]{8}\.md", note.name)
        assert re.fullmatch(
            r"---\nat: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d\nsession: 1791\n"
            + re.escape(f"folder: {Path.cwd()}\n---\ntests need `-n 4`\n"),
            note.read_text(encoding="utf-8"),
        )

    def test_same_text_is_one_file_whatever_the_day(self, home):
        f = wiki.folder_of("x")
        wiki.leave_note(f, "same", session="a")
        [first] = wiki.notes(f)
        old = first.rename(first.with_name("2026-01-01-" + first.name[11:]))
        assert wiki.leave_note(f, " same ", session="b") is False
        assert wiki.notes(f) == [old]

    def test_many_rooms_at_once(self, home):
        f = wiki.folder_of("x")
        ts = [
            threading.Thread(
                target=wiki.leave_note,
                args=(f, f"note {i % 5}"),
                kwargs={"session": ""},
            )
            for i in range(20)
        ]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert len(wiki.notes(f)) == 5
        assert len(list((f / "inbox").iterdir())) == 5


class TestBundle:
    """흐름의 건 하나의 메모 — 사람의 결정(`decisions.md`)이 생겨야 다음 정리에 들어간다."""

    @pytest.fixture
    def bundle(self, home, monkeypatch):
        monkeypatch.setenv("AGENT_CLI_WIKI_BUNDLE", "flow-3-20261227-091500")
        return wiki.folder_of("x") / "inbox" / "flow-3-20261227-091500"

    def test_notes_wait_for_the_decisions(self, bundle, monkeypatch):
        f = wiki.folder_of("x")
        assert wiki.leave_note(f, "same", session="") is True
        assert wiki.leave_note(f, "same", session="") is False
        [note] = bundle.iterdir()
        assert wiki.notes(f) == []
        # 다른 자리의 같은 글은 결정이 다를 수 있다 — 따로 남는다
        monkeypatch.setenv("AGENT_CLI_WIKI_BUNDLE", "")
        assert wiki.leave_note(f, "same", session="") is True
        [loose] = wiki.notes(f)
        (bundle / "decisions.md").write_text("d", encoding="utf-8")
        assert sorted(wiki.notes(f)) == sorted([loose, note])

    def test_a_late_note_keeps_the_decisions(self, bundle):
        f = wiki.folder_of("x")
        wiki.leave_note(f, "one", session="")
        (bundle / "decisions.md").write_text("d", encoding="utf-8")
        [first] = wiki.notes(f)
        wiki.leave_note(f, "late", session="")
        wiki.delete_note(first)
        [late] = wiki.notes(f)
        assert late.parent == bundle
        wiki.delete_note(late)
        assert list((f / "inbox").iterdir()) == []


class TestList:
    def _list(self):
        from agent_cli.main import app

        r = CliRunner().invoke(app, ["wiki", "list"])
        assert r.exit_code == 0
        return [line.split() for line in r.output.splitlines()]

    def test_none(self, home):
        assert self._list()[0][:3] == ["No", "wikis", "yet."]

    def test_rows(self, home):
        wiki.leave_note(wiki.folder_of("a"), "one", session="")
        b = wiki.folder_of("b")
        b.mkdir()
        (b / "p.md").write_text("p", encoding="utf-8")
        (b / "log.md").write_text(
            "## 2026-12-26 09:00 · 1 note · m · 3 s\n\n## 2026-12-27 10:42 · 5 notes · m · 48 s\n",
            encoding="utf-8",
        )
        assert self._list()[1:] == [
            ["a", "0", "1", "never"],
            ["b", "1", "0", "2026-12-27", "10:42"],
        ]
