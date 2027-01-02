"""정리 `agent-cli wiki tidy` — 사본에서 도는 런, 검사, 옮기기 (agent_cli/wiki_tidy.py).

런은 파일을 고치는 작은 스크립트로 대신한다(모델 서버 없음). 못 한 모든 경우에 wiki 폴더가 바이트까지 그대로다."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from itertools import pairwise
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_cli import osdep, wiki, wiki_git, wiki_tidy
from agent_cli.fsio import atomic_write_text
from agent_cli.main import app
from agent_cli.tools import TOOLS

MINUTE = r"\d{4}-\d\d-\d\d \d\d:\d\d"
INDEX = "- `a.md` — read a\n- `b.md` — read b\n"
#: 제대로 한 정리: a 를 고치고 c 를 만들고 b 를 지운다
GOOD = """
w("a.md", "new a\\n"); w("c.md", "c\\n"); w("b.md", "")
w("index.md", "- `a.md` — read a\\n- `c.md` — read c\\n")
done("## Two things.\\nLeft out nothing.")
"""


@pytest.fixture
def box(monkeypatch, tmp_path):
    """시험의 홈·임시 폴더와 wiki `x`(문서 둘, 메모 둘)."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    folder = wiki.folder_of("x")
    atomic_write_text(folder / "index.md", INDEX)
    atomic_write_text(folder / "a.md", "a\n")
    atomic_write_text(folder / "b.md", "b\n")
    wiki.leave_note(folder, "one", session="1")
    wiki.leave_note(folder, "two", session="1")
    return folder


def _fake(monkeypatch, tmp_path, body: str) -> None:
    script = tmp_path / "fake.py"
    script.write_text(
        "import os, sys, time\nfrom pathlib import Path\n"
        "def w(p, t):\n"
        "    Path(p).parent.mkdir(parents=True, exist_ok=True)\n"
        "    Path(p).write_text(t, encoding='utf-8')\n"
        "def done(t): w(sys.argv[1], t)\n"
        "TASK, RESUME = sys.argv[2:]\n"
        "Path(os.environ['AGENT_CLI_SESSIONS_DIR'], '77').mkdir(parents=True, exist_ok=True)\n"
        + body,
        encoding="utf-8",
    )
    monkeypatch.setattr(
        wiki_tidy,
        "_command",
        lambda use, task, answer, resume: [
            *(sys.executable, str(script), str(answer), task, resume)
        ],
    )


def _files(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and p.name != ".tidy.lock" and ".git" not in p.parts
    }


def _tidy(*args: str) -> tuple[int, str]:
    """(종료 코드, 표준 출력의 마지막 줄)"""
    r = CliRunner().invoke(app, ["wiki", "tidy", *(args or ("x",))])
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception
    return r.exit_code, r.output.splitlines()[-1]


def _stopped(box: Path, reason: str) -> str:
    """첫 메모에서 멈춘 결과 줄 — 메모 둘이 모두 남았다."""
    first = wiki.notes(box)[0].name
    return (
        f"Could not tidy x: {reason}. Stopped at note 1 of 2 (`inbox/{first}`): "
        "0 done, 2 kept."
    )


class TestDone:
    def test_pages_index_log_and_notes(self, box, monkeypatch, tmp_path):
        _fake(monkeypatch, tmp_path, GOOD)
        assert _tidy() == (
            0,
            (
                "Tidied x: 2 notes, 1 of them changed no page. "
                "Changed `a.md`. New `c.md`. Deleted `b.md`."
            ),
        )
        assert sorted(_files(box)) == ["a.md", "c.md", "index.md", "log.md"]
        assert (box / "a.md").read_text() == "new a\n"
        # 메모마다 한 항목이다
        _, *entries = re.split("^## ", (box / "log.md").read_text(), flags=re.MULTILINE)
        for entry, what in zip(
            entries,
            ["Changed `a.md`. New `c.md`. Deleted `b.md`.", "No page changed."],
            strict=True,
        ):
            assert re.fullmatch(
                rf"{MINUTE} · note of {MINUTE} · default model · \d+ s\n"
                + re.escape(f"{what}\n\nTwo things.\nLeft out nothing.\n")
                + r"\n?",
                entry,
            )
        assert list((tmp_path / "temp").iterdir()) == []

    def test_the_log_grows_at_the_end(self, box, monkeypatch, tmp_path):
        atomic_write_text(box / "log.md", "## old\n")
        _fake(monkeypatch, tmp_path, GOOD)
        assert _tidy()[0] == 0
        assert (box / "log.md").read_text().startswith("## old\n\n## 20")

    def test_no_page_changed_still_clears_the_notes(self, box, monkeypatch, tmp_path):
        _fake(monkeypatch, tmp_path, 'done("Nothing new.")')
        assert _tidy() == (0, "Tidied x: 2 notes. No page changed.")
        assert wiki.notes(box) == []

    def test_first_tidy_of_a_new_wiki(self, box, monkeypatch, tmp_path):
        wiki.leave_note(wiki.folder_of("new"), "one", session="")
        _fake(
            monkeypatch,
            tmp_path,
            "assert Path('index.md').read_text() == ''\n"
            "w('p.md', 'p'); w('index.md', '- `p.md` — read p'); done('ok')",
        )
        assert _tidy("new") == (0, "Tidied new: 1 note. New `p.md`.")

    def test_a_new_index_line_without_its_hyphen_is_refused(
        self, box, monkeypatch, tmp_path
    ):
        """목차가 아직 없으면 모델이 따라 쓸 줄이 없다 — 줄의 모양은 지시문만 말한다."""
        folder = wiki.folder_of("new")
        wiki.leave_note(folder, "one", session="")
        [note] = wiki.notes(folder)
        _fake(
            monkeypatch,
            tmp_path,
            "w('p.md', 'p'); w('index.md', '`p.md` — read p'); done('ok')",
        )
        assert _tidy("new") == (
            1,
            (
                "Could not tidy new: index.md has no line for p.md. Stopped at note 1 "
                f"of 1 (`inbox/{note.name}`): 0 done, 1 kept."
            ),
        )
        assert wiki.pages(folder) == [] and wiki.notes(folder) == [note]

    def test_the_form_of_an_index_line(self):
        """지시문이 보이는 목차 줄의 틀 — 규칙의 불릿 하나로 두면 모델이 ``- `` 를 줄의 것이 아니라고 읽는다."""
        index = wiki_tidy.query().split("\nIndex\n")[1]
        assert index.startswith(
            "- `index.md` has one line for each page and nothing else. Each line "
            "is a list item that starts with a hyphen, in this form:\n\n"
            "    - `<page>.md` — read before <when a later task needs this page>: "
            "<what the page holds>\n\n"
            "- The line says when to read the page. "
        )

    def test_a_note_that_arrives_meanwhile_stays(self, box, monkeypatch, tmp_path):
        late = box / "inbox" / "2099-01-01-00000000.md"
        _fake(monkeypatch, tmp_path, f"w({str(late)!r}, 'late')\n{GOOD}")
        assert _tidy()[0] == 0
        assert wiki.notes(box) == [late]

    def test_no_notes_no_model(self, box, monkeypatch, tmp_path):
        for note in wiki.notes(box):
            note.unlink()
        monkeypatch.setattr(
            wiki_tidy, "_run", lambda *a: pytest.fail("the model was called")
        )
        assert _tidy() == (0, "Nothing to tidy in x: no notes are waiting.")

    def test_what_the_run_sees(self, box, monkeypatch, tmp_path):
        gone = box / "inbox" / "2026-01-01-11111111.md"
        atomic_write_text(
            gone, "---\nat: 2026-01-01T00:00:00+09:00\nfolder: /no/such\n---\nold\n"
        )
        plain = box / "inbox" / "2026-01-02-by-hand.md"
        atomic_write_text(plain, "by hand")
        for note in wiki.notes(box)[2:]:
            note.unlink()
        _fake(
            monkeypatch,
            tmp_path,
            f"with open({str(tmp_path / 'seen')!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write('' if RESUME else Path('inbox/note.md').read_text(encoding='utf-8'))\n"
            "assert sorted(os.listdir()) == ['a.md', 'b.md', 'inbox', 'index.md']\n"
            "assert os.environ['AGENT_CLI_SNAPSHOT'] == '0'\n"
            "assert os.environ['AGENT_CLI_WORKSPACE_CONFINE'] == '1'\n"
            "assert 'AGENT_CLI_WORKSPACE_ROOT' not in os.environ\n"
            "done('ok')",
        )
        monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", "/")
        assert _tidy()[0] == 0
        assert (tmp_path / "seen").read_text(encoding="utf-8") == (
            "# Note — 2026-01-01 00:00, written in /no/such (no longer there)\n\nold\n"
            "# Note — 2026-01-02-by-hand.md\n\nby hand\n"
        )


class TestTasks:
    """묶음 — 사람의 결정과 함께 정리하고, 닫히지 않은 묶음은 건드리지 않는다."""

    @pytest.fixture
    def bundles(self, box):
        for note in wiki.notes(box):
            note.unlink()
        note = "---\nat: 2026-12-27T14:0{}:22+09:00\nsession: 1\nfolder: /no/such\n---\n{}\n"
        inbox = box / "inbox"
        # 이름이 아니라 남긴 때의 순서다 — 묶음의 것 뒤에 온다
        atomic_write_text(inbox / "2026-12-27-a.md", note.format(3, "loose"))
        for name in ("f-1", "f-2"):
            atomic_write_text(
                inbox / name / "2026-12-27-b.md", note.format(2, f"{name}\n\nmore")
            )
        atomic_write_text(
            inbox / "f-1" / "decisions.md", "Title\n\n## when — accepted\n"
        )
        return inbox

    def test_decisions_come_before_their_notes(
        self, bundles, box, monkeypatch, tmp_path
    ):
        seen, task = tmp_path / "seen", tmp_path / "task"
        _fake(
            monkeypatch,
            tmp_path,
            "from itertools import count\n"
            f"i = next(i for i in count(1) if not Path({str(seen)!r} + str(i)).exists())\n"
            "if not RESUME:\n"
            f"    w({str(seen)!r} + str(i), Path('inbox/note.md').read_text(encoding='utf-8'))\n"
            f"    w({str(task)!r} + str(i), TASK)\n{GOOD}",
        )
        # 묶음의 둘째 메모에도 결정이 앞에 온다
        text = (bundles / "f-1" / "2026-12-27-b.md").read_text(encoding="utf-8")
        atomic_write_text(
            bundles / "f-1" / "2026-12-28-c.md", text.replace("14:02", "14:04")
        )
        assert _tidy()[1].startswith("Tidied x: 3 notes, 2 of them changed no page. ")

        def read(path: Path, i: int) -> str:
            return Path(f"{path}{i}").read_text(encoding="utf-8")

        assert read(seen, 1) == (
            "# Task f-1 — what a person decided\n\nTitle\n\n## when — accepted\n\n"
            "# Note — 2026-12-27 14:02, task f-1, written in /no/such (no longer there)"
            "\n\nWhat a room of task f-1 wrote before the person's decisions above. It is "
            "that room's account of its own work, not a fact about the code:\n\n"
            "> f-1\n> \n> more\n"
        )
        assert read(seen, 2) == (
            "# Note — 2026-12-27 14:03, written in /no/such (no longer there)\n\nloose\n"
        )
        assert read(seen, 3) == read(seen, 1).replace("14:02", "14:04")
        assert [read(task, i) for i in (1, 2, 3)] == [
            wiki_tidy.query(task=t) for t in (True, False, True)
        ]
        assert (
            " · note of 2026-12-27 14:04, task f-1 · " in (box / "log.md").read_text()
        )
        assert [p.name for p in bundles.iterdir()] == ["f-2"]
        assert [p.name for p in (bundles / "f-2").iterdir()] == ["2026-12-27-b.md"]
        # 열린 묶음만 남았다 — 모델을 부르지 않는다
        assert _tidy()[1] == "Nothing to tidy in x: no notes are waiting."

    def test_a_failed_tidy_keeps_the_bundle(self, bundles, box, monkeypatch, tmp_path):
        before = _files(box)
        _fake(monkeypatch, tmp_path, "sys.exit(1)")
        assert _tidy()[0] == 1
        assert _files(box) == before

    def test_the_query_without_a_task_does_not_mention_it(self):
        assert wiki_tidy.TASK in wiki_tidy.query(task=True)
        assert wiki_tidy.query() == wiki_tidy.query(task=True).replace(
            wiki_tidy.TASK, ""
        )


class TestAskedOnceMore:
    """목차와 문서의 어긋남은 같은 세션에 까닭을 알려 한 번만 다시 시킨다."""

    FIX = "w('index.md', '- `a.md` — a\\n- `b.md` — b\\n- `c.md` — c\\n')"

    def _calls(self, monkeypatch, tmp_path, second: str) -> Path:
        calls = tmp_path / "calls"
        _fake(
            monkeypatch,
            tmp_path,
            f"with open({str(calls)!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(f'[{RESUME}] {TASK}\\0')\n"
            "if not RESUME:\n"
            "    w('c.md', 'c'); w('sub/d.md', 'd'); done('What was done.')\n"
            f"else:\n    {second}\n",
        )
        return calls

    def test_fixed(self, box, monkeypatch, tmp_path):
        calls = self._calls(
            monkeypatch, tmp_path, f"{self.FIX}; w('sub/d.md', ''); done('Fixed.')"
        )
        wiki.notes(box)[0].unlink()
        assert _tidy() == (0, "Tidied x: 1 note. New `c.md`.")
        assert (box / "log.md").read_text().endswith("\n\nWhat was done.\n")
        first, second, end = calls.read_text(encoding="utf-8").split("\0")
        assert first == f"[] {wiki_tidy.query()}" and end == ""
        assert second == (
            "[77] The wiki cannot be saved yet: sub/d.md is in "
            "a subfolder; index.md has no line for c.md. Every page in this folder needs "
            "one line in `index.md` that starts with a hyphen and then the page's file "
            "name in backticks, every line has to name a page that exists, and a "
            "page may not be in a subfolder. Fix this and leave the rest as it is. To "
            "remove a file, write it with empty content. Then call `complete` again."
        )

    @pytest.mark.parametrize(
        "second,reason",
        [
            (
                f"{FIX}; done('Fixed.')",
                "sub/d.md is in a subfolder",
            ),
            ("sys.exit(1)", "the model gave no answer (agent-cli exit 1: )"),
        ],
    )
    def test_only_once(self, box, monkeypatch, tmp_path, second, reason):
        before = _files(box)
        calls = self._calls(monkeypatch, tmp_path, second)
        assert _tidy() == (1, _stopped(box, reason))
        assert _files(box) == before
        assert calls.read_text(encoding="utf-8").count("\0") == 2

    def test_a_person_edit_is_not_asked_about(self, box, monkeypatch, tmp_path):
        calls = tmp_path / "calls"
        _fake(
            monkeypatch,
            tmp_path,
            f"open({str(calls)!r}, 'a').write('x')\n"
            f"w({str(box / 'a.md')!r}, 'by hand')\n{GOOD}",
        )
        assert _tidy()[0] == 1
        assert calls.read_text() == "x"


class TestAskedWhenNothingChanged:
    """메모가 문서를 바꾸지 않았으면 같은 세션에 한 번 되묻는다 — 그대로 지우면 메모의 내용이 사라진다."""

    def _calls(self, box, monkeypatch, tmp_path, *steps: str) -> Path:
        """메모 하나에 런이 불릴 때마다 ``steps`` 를 차례로 — 부른 것은 (이은 세션, 글)로 적힌다."""
        wiki.notes(box)[0].unlink()
        calls = tmp_path / "calls"
        body = "".join(f"if n == {i}:\n    {step}\n" for i, step in enumerate(steps, 1))
        _fake(
            monkeypatch,
            tmp_path,
            f"with open({str(calls)!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(f'[{RESUME}] {TASK}\\0')\n"
            f"n = Path({str(calls)!r}).read_text(encoding='utf-8').count('\\0')\n{body}",
        )
        return calls

    def _asked(self, calls: Path) -> list[str]:
        return calls.read_text(encoding="utf-8").split("\0")[1:-1]

    def test_worked_in_the_second_time(self, box, monkeypatch, tmp_path):
        calls = self._calls(
            box,
            monkeypatch,
            tmp_path,
            "done('Left out.')",
            "w('a.md', 'n'); done('In.')",
        )
        lines = CliRunner().invoke(app, ["wiki", "tidy", "x"]).output.splitlines()
        assert lines[1] == "Asking the model once more: no page changed."
        assert lines[-1] == "Tidied x: 1 note. Changed `a.md`."
        assert self._asked(calls) == [f"[77] {wiki_tidy.UNCHANGED}"]
        assert (box / "log.md").read_text().endswith("\n\nIn.\n")

    def test_still_nothing(self, box, monkeypatch, tmp_path):
        """둘째 답이 기록에 남고 메모는 지워진다. 더 묻지 않는다."""
        calls = self._calls(
            box, monkeypatch, tmp_path, "done('Left out.')", "done('`a.md` says it.')"
        )
        assert _tidy() == (0, "Tidied x: 1 note. No page changed.")
        assert len(self._asked(calls)) == 1 and wiki.notes(box) == []
        log = (box / "log.md").read_text()
        assert log.endswith("\n\n`a.md` says it.\n") and "Left out." not in log

    def test_a_mismatch_after_it_fails(self, box, monkeypatch, tmp_path):
        before = _files(box)
        calls = self._calls(
            box,
            monkeypatch,
            tmp_path,
            "done('Left out.')",
            "w('c.md', 'c'); done('In.')",
        )
        [note] = wiki.notes(box)
        assert _tidy() == (
            1,
            (
                f"Could not tidy x: index.md has no line for c.md. Stopped at note 1 of 1 "
                f"(`inbox/{note.name}`): 0 done, 1 kept."
            ),
        )
        assert len(self._asked(calls)) == 1
        assert _files(box).items() <= before.items()

    def test_each_reason_once(self, box, monkeypatch, tmp_path):
        """어긋남을 고치느라 처음으로 돌아갔으면 그다음에 되묻는다. 답 없이 끝난 되묻기에 앞의 답을 쓰지 않는다."""
        calls = self._calls(
            box,
            monkeypatch,
            tmp_path,
            "w('c.md', 'c'); done('New.')",
            "w('c.md', ''); done('Removed.')",
            "pass",
        )
        assert "the model gave no answer (agent-cli exit 0: )" in _tidy()[1]
        first, second = self._asked(calls)
        assert "index.md has no line for c.md" in first
        assert second == f"[77] {wiki_tidy.UNCHANGED}"


class TestBrokenLinks:
    """이번 반영에서 새로 생긴 깨진 링크 — 원래부터 깨져 있던 것은 정리를 막지 않는다."""

    @pytest.fixture(autouse=True)
    def one_note(self, box):
        wiki.notes(box)[0].unlink()

    def test_a_new_one_is_asked_about(self, box, monkeypatch, tmp_path):
        task = tmp_path / "task"
        _fake(
            monkeypatch,
            tmp_path,
            f"if RESUME: w({str(task)!r}, TASK); w('a.md', 'see [it](b.md)')\n"
            "else: w('a.md', 'see [it](gone.md)')\ndone('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")
        assert (box / "a.md").read_text() == "see [it](b.md)"
        assert task.read_text(encoding="utf-8") == wiki_tidy.RETRY.format(
            problems="a.md links to gone.md, which is not a page"
        )

    def test_still_there_and_nothing_is_saved(self, box, monkeypatch, tmp_path):
        before = _files(box)
        _fake(monkeypatch, tmp_path, "w('a.md', 'see [it](gone.md)'); done('ok')")
        code, line = _tidy()
        assert code == 1 and line.startswith(
            "Could not tidy x: a.md links to gone.md, which is not a page. Stopped at"
        )
        assert _files(box) == before

    def test_deleting_the_page_a_link_names(self, box, monkeypatch, tmp_path):
        atomic_write_text(box / "a.md", "see [it](b.md)")
        _fake(
            monkeypatch,
            tmp_path,
            "w('b.md', ''); w('index.md', '- `a.md` — a\\n'); done('ok')",
        )
        assert "a.md links to b.md, which is not a page" in _tidy()[1]

    def test_an_old_one_does_not_stop_it(self, box, monkeypatch, tmp_path):
        atomic_write_text(box / "a.md", "see [it](gone.md)")
        _fake(
            monkeypatch,
            tmp_path,
            "assert not RESUME; w('a.md', 'more, see [it](gone.md)'); done('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")

    def test_an_example_of_a_link_does_not_stop_it(self, box, monkeypatch, tmp_path):
        _fake(
            monkeypatch,
            tmp_path,
            "assert not RESUME; w('a.md', 'write `[it](gone.md)`'); done('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")

    def test_the_query_asks_for_links(self):
        pages = wiki_tidy.query().split("\nPages\n")[1].split("\nNote\n")[0]
        assert "such as [the lock order](lock-order.md). The words" in pages


_BAD = "```mermaid\nflowchart TD\n  A -->\n```\n"
_WHY = (
    "a.md has a diagram that cannot be drawn: line {}, column 8: expected a node id, got "
    "the end of the text"
)


class TestDiagrams:
    """그릴 수 없는 그림 — 깨진 링크와 같이 이번에 새로 생긴 것만 막는다."""

    @pytest.fixture(autouse=True)
    def one_note(self, box):
        wiki.notes(box)[0].unlink()

    def test_a_new_one_is_asked_about(self, box, monkeypatch, tmp_path):
        task = tmp_path / "task"
        good = _BAD.replace("-->", "--> B")
        _fake(
            monkeypatch,
            tmp_path,
            f"if RESUME: w({str(task)!r}, TASK); w('a.md', {good!r})\n"
            f"else: w('a.md', {_BAD!r})\ndone('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")
        assert (box / "a.md").read_text() == good
        assert task.read_text(encoding="utf-8") == wiki_tidy.RETRY.format(
            problems=_WHY.format(3)
        )

    def test_still_there_and_nothing_is_saved(self, box, monkeypatch, tmp_path):
        before = _files(box)
        _fake(monkeypatch, tmp_path, f"w('a.md', {_BAD!r}); done('ok')")
        code, line = _tidy()
        assert code == 1 and line.startswith(f"Could not tidy x: {_WHY.format(3)}")
        assert _files(box) == before

    def test_an_old_one_does_not_stop_it(self, box, monkeypatch, tmp_path):
        atomic_write_text(box / "a.md", _BAD)
        _fake(
            monkeypatch,
            tmp_path,
            f"assert not RESUME; w('a.md', {'more' + chr(10) + _BAD!r}); done('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")


class TestUnclosedCodeBlock:
    """닫히지 않은 코드 블록 — 이번에 새로 생긴 것만 막는다."""

    @pytest.fixture(autouse=True)
    def one_note(self, box):
        wiki.notes(box)[0].unlink()

    def test_a_new_one_is_asked_about(self, box, monkeypatch, tmp_path):
        task = tmp_path / "task"
        _fake(
            monkeypatch,
            tmp_path,
            f"if RESUME: w({str(task)!r}, TASK); w('a.md', '```\\nx\\n```')\n"
            "else: w('a.md', '```\\nx')\ndone('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")
        assert task.read_text(encoding="utf-8") == wiki_tidy.RETRY.format(
            problems="a.md has a code block that is not closed"
        )

    def test_still_there_and_nothing_is_saved(self, box, monkeypatch, tmp_path):
        before = _files(box)
        _fake(monkeypatch, tmp_path, "w('a.md', '```\\nx'); done('ok')")
        code, line = _tidy()
        assert code == 1 and line.startswith(
            "Could not tidy x: a.md has a code block that is not closed. Stopped at"
        )
        assert _files(box) == before

    def test_an_old_one_does_not_stop_it(self, box, monkeypatch, tmp_path):
        atomic_write_text(box / "a.md", "```\nx")
        _fake(
            monkeypatch,
            tmp_path,
            "assert not RESUME; w('a.md', '```\\nx and y'); done('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")

    def test_one_that_opens_on_a_list_line_is_not_asked_about(
        self, box, monkeypatch, tmp_path
    ):
        _fake(
            monkeypatch,
            tmp_path,
            "assert not RESUME; w('a.md', '- ```js\\n  x\\n  ```'); done('ok')",
        )
        assert _tidy() == (0, "Tidied x: 1 note. Changed `a.md`.")


class TestNotDone:
    """못 한 정리 — 까닭을 말하고 아무것도 바꾸지 않는다."""

    @pytest.mark.parametrize(
        "body,reason",
        [
            (
                'print("boom")\nw("a.md", "x"); sys.exit(1)',
                "the model gave no answer (agent-cli exit 1: boom)",
            ),
            (
                (
                    "sys.stdout.reconfigure(encoding='utf-8')\n"
                    'print("  ✗ LLM call failed: refused\\nSession 1 saved.")\n'
                    "sys.exit(1)"
                ),
                "the model gave no answer (agent-cli exit 1: LLM call failed: refused)",
            ),
            ('w("a.md", "x")', "the model gave no answer (agent-cli exit 0: )"),
            ('w("c.md", "c"); done("ok")', "index.md has no line for c.md"),
            ('w("b.md", ""); done("ok")', "index.md names b.md, which is not a page"),
            (
                'w("sub/c.md", "c"); done("ok")',
                "sub/c.md is in a subfolder",
            ),
        ],
    )
    def test_checks(self, box, monkeypatch, tmp_path, body, reason):
        before = _files(box)
        _fake(monkeypatch, tmp_path, body)
        assert _tidy() == (1, _stopped(box, reason))
        assert _files(box) == before
        assert list((tmp_path / "temp").iterdir()) == []

    def test_every_mismatch_is_named(self, box, monkeypatch, tmp_path):
        _fake(
            monkeypatch,
            tmp_path,
            'w("c.md", "c"); w("sub/d.md", "d"); w("a.md", ""); done("ok")',
        )
        assert _tidy()[1] == _stopped(
            box,
            "sub/d.md is in a subfolder; index.md has no line for c.md; "
            "index.md names a.md, which is not a page",
        )

    @pytest.mark.parametrize("page", ["a.md", "index.md", "z.md"])
    def test_a_person_edits_meanwhile(self, box, monkeypatch, tmp_path, page):
        _fake(monkeypatch, tmp_path, f"w({str(box / page)!r}, 'by hand')\n{GOOD}")
        before = _files(box)
        assert _tidy() == (
            1,
            _stopped(box, f"{page} changed while the model was working"),
        )
        assert _files(box) == {**before, page: b"by hand"}

    def test_the_first_failure_stops_it(self, box, monkeypatch, tmp_path):
        """앞의 메모는 문서에 있고, 못 한 메모와 뒤의 메모는 남는다."""
        wiki.leave_note(box, "three", session="1")
        first, second, third = wiki.notes(box)
        calls = tmp_path / "calls"
        _fake(
            monkeypatch,
            tmp_path,
            f"open({str(calls)!r}, 'a').write('x')\n"
            f"if len(Path({str(calls)!r}).read_text()) == 2: sys.exit(1)\n{GOOD}",
        )
        assert _tidy() == (
            1,
            (
                "Could not tidy x: the model gave no answer (agent-cli exit 1: ). Stopped at "
                f"note 2 of 3 (`inbox/{second.name}`): 1 done, 2 kept."
            ),
        )
        assert wiki.notes(box) == [second, third] and not first.exists()
        assert (box / "a.md").read_text() == "new a\n"
        assert (box / "log.md").read_text().count("## ") == 1
        assert calls.read_text() == "xx"

    def test_a_person_edits_between_notes(self, box, monkeypatch, tmp_path):
        """다음 메모의 런은 고친 문서를 읽는다."""
        real = wiki_tidy._work_in

        def work_in(note, folder, use, say):
            out = real(note, folder, use, say)
            atomic_write_text(box / "a.md", "by hand\n")
            return out

        monkeypatch.setattr(wiki_tidy, "_work_in", work_in)
        _fake(monkeypatch, tmp_path, 'done("ok")')
        assert _tidy() == (0, "Tidied x: 2 notes. Changed `a.md`.")
        assert (box / "a.md").read_text() == "by hand\n"

    def test_each_note_has_a_line(self, box, monkeypatch, tmp_path):
        _fake(monkeypatch, tmp_path, GOOD)
        lines = CliRunner().invoke(app, ["wiki", "tidy", "x"]).output.splitlines()
        assert lines[0] == "Tidying x: 2 notes."
        assert re.fullmatch(rf"Note 1 of 2 \({MINUTE}\): Changed `a\.md`\..*", lines[1])
        assert re.fullmatch(rf"Note 2 of 2 \({MINUTE}\): No page changed\.", lines[3])

    def test_two_at_once(self, box, monkeypatch, tmp_path):
        fd = os.open(box / ".tidy.lock", os.O_RDWR | os.O_CREAT)
        osdep.try_lock(fd, shared=False)
        try:
            before = _files(box)
            assert _tidy() == (1, "x is being tidied by another process.")
            assert _files(box) == before
        finally:
            os.close(fd)
        _fake(monkeypatch, tmp_path, GOOD)
        assert _tidy()[0] == 0

    def test_save_error_keeps_the_notes(self, box, monkeypatch, tmp_path):
        real = wiki_tidy.atomic_write_text

        def write(path, text):
            if path.parent == box:
                raise OSError("disk full")
            real(path, text)

        monkeypatch.setattr(wiki_tidy, "atomic_write_text", write)
        _fake(monkeypatch, tmp_path, GOOD)
        assert _tidy() == (
            1,
            _stopped(box, "could not save all pages: disk full"),
        )
        assert len(wiki.notes(box)) == 2

    @pytest.mark.parametrize("name", ["nope", "../x", "My Wiki"])
    def test_unknown_name(self, box, name):
        assert _tidy(name) == (2, f"There is no wiki named {name!r}.")

    @pytest.mark.parametrize(
        "text", ["{", "[]", '{"model": 3}', '{"thinking": "maybe"}']
    )
    def test_bad_config(self, box, text):
        atomic_write_text(box / "wiki.json", text)
        code, last = _tidy()
        assert code == 2
        assert last.startswith(f"Could not read {box / 'wiki.json'}: ")
        assert last.endswith(". Fix or delete the file.")


SAVED = {"endpoint": "home", "model": "big", "thinking": "on"}


def _log(folder: Path) -> list[tuple[str, list[str]]]:
    """커밋마다 (제목, 바뀐 파일), 옛것부터."""
    out = _git(folder, "log", "--reverse", "--format=%x00%s", "--name-only")
    commits = [c.split("\n") for c in out.split("\0")[1:]]
    return [(c[0], sorted(f for f in c[1:] if f)) for c in commits]


def _git(folder: Path, *args: str) -> str:
    who = ("-c", "user.name=me", "-c", "user.email=me@x")
    return subprocess.run(
        ["git", *who, "-C", str(folder), *args],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


BEFORE = "Pages as they were before the next tidy"


class TestHistory:
    """정리가 남기는 커밋 (v10.199.0) — 옮기기 전에 있던 것, 그리고 메모마다 하나."""

    def test_what_was_there_then_one_for_the_note(self, box, monkeypatch, tmp_path):
        atomic_write_text(box / "wiki.json", "{}")
        _fake(monkeypatch, tmp_path, GOOD)
        assert _tidy()[0] == 0
        first, second = _log(box)  # 둘째 메모는 문서를 바꾸지 않아 커밋이 없다
        assert first == (BEFORE, ["a.md", "b.md", "index.md"])
        assert re.fullmatch(f"Tidy the note of {MINUTE}", second[0])
        assert second[1] == ["a.md", "b.md", "c.md", "index.md"]
        body = _git(box, "log", "-1", "--format=%an <%ae>%n%b")
        assert body.startswith(
            "agent-cli <agent-cli@localhost>\n"
            "Changed `a.md`. New `c.md`. Deleted `b.md`.\n\n## Two things.\n"
        )

    def test_one_for_each_note_that_changed_a_page(self, box, monkeypatch, tmp_path):
        _fake(
            monkeypatch,
            tmp_path,
            "p = Path('a.md'); w(p, p.read_text() + 'more\\n'); done('More.')",
        )
        assert _tidy()[0] == 0
        assert [files for _, files in _log(box)[1:]] == [["a.md"], ["a.md"]]

    def test_the_first_page_of_a_new_wiki(self, box, monkeypatch, tmp_path):
        folder = wiki.folder_of("new")
        wiki.leave_note(folder, "one", session="")
        _fake(
            monkeypatch,
            tmp_path,
            "w('p.md', 'p'); w('index.md', '- `p.md` — read p\\n'); done('New.')",
        )
        assert _tidy("new")[0] == 0
        assert [files for _, files in _log(folder)] == [["index.md", "p.md"]]

    def test_undoing_a_note_keeps_what_a_person_changed(
        self, box, monkeypatch, tmp_path
    ):
        _fake(monkeypatch, tmp_path, GOOD)
        assert _tidy()[0] == 0
        atomic_write_text(box / "c.md", "by hand\n")
        wiki.leave_note(box, "three", session="1")
        _fake(monkeypatch, tmp_path, "w('a.md', 'wrong'); done('Wrong.')")
        assert _tidy()[0] == 0
        assert _log(box)[2] == (BEFORE, ["c.md"])
        _git(box, "revert", "--no-edit", "HEAD")
        assert (box / "a.md").read_text() == "new a\n"
        assert (box / "c.md").read_text() == "by hand\n"

    def test_a_failed_note_makes_no_repository(self, box, monkeypatch, tmp_path):
        _fake(monkeypatch, tmp_path, "w('c.md', 'c'); done('No line.')")
        assert _tidy()[0] == 1
        assert not (box / ".git").exists()

    def test_git_fails(self, box, monkeypatch, tmp_path):
        """옮기기 전에 멈춘다 — 문서도 메모도 그대로이고, 까닭은 한 줄이다."""
        _git(box, "init", "-q")
        (box / ".git" / "index.lock").touch()
        _fake(monkeypatch, tmp_path, GOOD)
        code, line = _tidy()
        assert code == 1
        assert line.startswith("Could not tidy x: could not save all pages: git add ")
        assert "index.lock" in line and line.endswith("0 done, 2 kept.")
        assert (box / "a.md").read_text() == "a\n"
        assert len(wiki.notes(box)) == 2

    def test_without_git(self, box, monkeypatch, tmp_path):
        monkeypatch.setattr(wiki_git, "installed", lambda: False)
        _fake(monkeypatch, tmp_path, GOOD)
        code, line = _tidy()
        assert code == 0
        assert line.endswith(
            "Deleted `b.md`. git is not installed, so no history is kept."
        )
        assert not (box / ".git").exists()


class TestModel:
    @pytest.mark.parametrize(
        "saved,flags,expected",
        [
            (None, {}, ("", "", "off")),
            (SAVED, {}, ("home", "big", "on")),
            (SAVED, {"thinking": "off"}, ("home", "big", "off")),
            (SAVED, {"model": "small"}, ("", "small", "on")),
            (SAVED, {"endpoint": "other"}, ("other", "", "on")),
        ],
    )
    def test_flags_replace_server_and_model_together(
        self, tmp_path, saved, flags, expected
    ):
        path = tmp_path / "wiki.json"
        if saved is not None:
            path.write_text(json.dumps(saved), encoding="utf-8")
        flags = {"endpoint": None, "model": None, "thinking": None, **flags}
        use = wiki_tidy._model(path, **flags)
        assert (use.endpoint, use.model, use.thinking) == expected

    def test_command(self, tmp_path):
        """켜진 도구는 넷(과 끌 수 없는 것)뿐이고, `run` 이 아는 플래그만 쓴다."""
        cmd = wiki_tidy._command(
            wiki_tidy.Model("home", "big", "on"),
            wiki_tidy.query(),
            tmp_path / "s.md",
            "",
        )
        assert cmd[:4] == [sys.executable, "-m", "agent_cli", "run"]
        args = dict(pairwise(cmd))
        assert (args["--endpoint"], args["--model"], args["--thinking"]) == (
            *("home", "big", "on"),
        )
        assert args["--wiki"] == "" and "--resume" not in args
        off = set(args["--tools-off"].split(","))
        assert {n for n, t in TOOLS.items() if t.can_switch_off} - off == {
            *("read_file", "write_file", "edit_file", "code_index"),
        }
        from typer.main import get_command

        run = get_command(app).commands["run"]
        known = {o for p in run.params for o in [*p.opts, *p.secondary_opts]}
        assert {a for a in cmd[4:-1] if a.startswith("--")} <= known
        assert "holds one note that is not in the pages yet" in cmd[-1]

    def test_bad_thinking_flag(self, box):
        r = CliRunner().invoke(app, ["wiki", "tidy", "x", "--thinking", "maybe"])
        assert r.exit_code == 2


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
class TestStopped:
    @pytest.mark.parametrize(
        "sig,code", [(signal.SIGTERM, -signal.SIGTERM), (signal.SIGINT, 130)]
    )
    def test_the_run_and_the_copy_are_gone(self, box, tmp_path, sig, code):
        """런이 끝내라는 신호를 받고 임시 폴더가 지워진 뒤에 끝난다."""
        before = _files(box)
        mark = tmp_path / "mark"
        fake = tmp_path / "slow.py"
        fake.write_text(
            "import os, time\nfrom pathlib import Path\n"
            "Path('a.md').write_text('half')\n"
            f"Path({str(mark)!r}).write_text(str(os.getpid()))\ntime.sleep(60)\n",
            encoding="utf-8",
        )
        driver = (
            "import sys, tempfile\nfrom pathlib import Path\n"
            f"Path.home = lambda: Path({str(tmp_path / 'home')!r})\n"
            f"tempfile.tempdir = {str(tmp_path / 'temp')!r}\n"
            "from agent_cli import wiki_tidy\n"
            f"wiki_tidy._command = lambda *a: [sys.executable, {str(fake)!r}]\n"
            "sys.exit(wiki_tidy.tidy('x', say=print))\n"
        )
        repo = Path(wiki_tidy.__file__).resolve().parent.parent
        p = subprocess.Popen(
            [sys.executable, "-c", driver], cwd=repo, stdout=subprocess.DEVNULL
        )
        try:
            deadline = time.monotonic() + 30
            while not (mark.exists() and mark.read_text()):
                assert time.monotonic() < deadline and p.poll() is None
                time.sleep(0.02)
            p.send_signal(sig)
            assert p.wait(timeout=20) == code
        finally:
            p.kill()
            p.wait()
        with pytest.raises(ProcessLookupError):
            os.kill(int(mark.read_text()), 0)
        assert _files(box) == before
        assert list((tmp_path / "temp").iterdir()) == []
