"""노브 `wiki` 를 준 세션 — 값의 길, 도구 `wiki_note`, 시스템 프롬프트의 `## Wiki` 절."""

from __future__ import annotations

from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from agent_cli import wiki
from agent_cli.knobs import (
    KNOB_BY_NAME,
    KnobSession,
    apply_all,
    knob_options,
    table_spec,
    web_state,
)
from agent_cli.prompts.system_prompt import build_system_prompt_sections
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.tools import TOOLS
from agent_cli.tools.base import RunContext
from tests.test_agents_live import make_registry
from tests.test_tools_off import KINDS, _loop, _prompt

KNOB = KNOB_BY_NAME["wiki"]
NOTE_SENTENCE = (
    "Before you finish, leave with `wiki_note` each thing you had to find out that a "
    "later task on this code would have to find out again."
)


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return tmp_path / "home"


@pytest.fixture
def reg(tmp_path, home):
    r = make_registry(tmp_path)
    yield r
    r.shutdown_all()


def _write_index(text: str, name: str = "x") -> Path:
    folder = wiki.folder_of(name)
    folder.mkdir(parents=True)
    (folder / "index.md").write_text(text, encoding="utf-8")
    return folder


class TestKnob:
    def _run(self, *args, env=None):
        app, seen = typer.Typer(), {}

        @app.command()
        @knob_options
        def go(knob_args: dict | None = None):
            seen.update(knob_args)

        return CliRunner().invoke(app, list(args), env=env or {}), seen

    def test_value_reaches_the_registry(self, reg):
        r, seen = self._run("--wiki", "agent-cli")
        assert r.exit_code == 0 and seen == {"wiki": "agent-cli"}
        apply_all(KnobSession(registry=reg), seen)
        assert reg.wiki == "agent-cli"
        st = web_state(KNOB, KnobSession(registry=reg))
        assert (st["badge"], st["on"], st["kind"]) == ("agent-cli", True, "text")
        KNOB.set(KnobSession(registry=reg), KNOB.parse(""))
        st = web_state(KNOB, KnobSession(registry=reg))
        assert (st["badge"], st["on"], st["value"]) == ("none", False, "")

    def test_empty_flag_beats_the_env(self):
        env = {"AGENT_CLI_WIKI": "other"}
        assert KNOB.resolve(None, env) == "other"
        assert KNOB.resolve("", env) == ""

    @pytest.mark.parametrize(
        "args,env", [(["--wiki", "My Wiki"], {}), ([], {"AGENT_CLI_WIKI": "My Wiki"})]
    )
    def test_bad_name_stops_the_start(self, args, env):
        r, seen = self._run(*args, env=env)
        assert r.exit_code == 2 and seen == {}

    @pytest.mark.parametrize("name", ["a/b", "..", "A", "a" * 81])
    def test_bad_bundle_stops_the_start(self, name):
        r, seen = self._run(env={"AGENT_CLI_WIKI_BUNDLE": name})
        assert r.exit_code == 2 and seen == {}
        assert "AGENT_CLI_WIKI_BUNDLE: use 1-80 lowercase" in " ".join(
            r.output.replace("│", " ").split()
        )

    @pytest.mark.parametrize("name", ["", "a" * 80])
    def test_good_bundle_starts(self, name):
        r, _seen = self._run(env={"AGENT_CLI_WIKI_BUNDLE": name})
        assert r.exit_code == 0

    def test_table_carries_the_name_rule(self):
        rows = {k["name"]: k["pattern"] for k in table_spec()}
        assert rows.pop("wiki") == wiki.NAME_PATTERN
        assert set(rows.values()) == {None}

    def test_model_name_still_may_not_be_empty(self):
        with pytest.raises(ValueError):
            KNOB_BY_NAME["model"].parse(" ")


class TestLoops:
    @pytest.mark.parametrize("kind", KINDS)
    def test_every_loop_of_the_session_has_it(self, kind, reg, tmp_path, home):
        """프로파일이 도구를 좁혀도 붙는다. 세우는 것만으로는 폴더가 생기지 않는다."""
        reg.wiki = "x"
        loop = _loop(kind, reg, tmp_path, tools=["read_file"])
        assert "wiki_note" in loop._config.tools_list
        assert loop._tools._run_ctx().wiki == wiki.folder_of("x")
        text = _prompt(loop)
        assert "## Wiki\n" in text and NOTE_SENTENCE in text
        assert not home.exists()

    @pytest.mark.parametrize("kind", KINDS)
    def test_no_wiki_no_trace(self, kind, reg, tmp_path):
        loop = _loop(kind, reg, tmp_path)
        assert loop._config.wiki is None
        assert "wiki_note" not in loop._config.tools_list
        text = _prompt(loop)
        assert "## Wiki" not in text and "wiki_note" not in text

    def test_switched_off(self, reg, tmp_path):
        reg.wiki, reg.tools_off = "x", ("wiki_note",)
        _write_index("- `a.md` — read a\n")
        loop = _loop("main", reg, tmp_path)
        assert "wiki_note" not in loop._config.tools_list
        text = _prompt(loop)
        assert "- `wiki_note` — Go on without leaving notes." in text
        assert "- `a.md` — read a" in text and NOTE_SENTENCE not in text

    def test_a_change_applies_to_the_next_run(self, reg, tmp_path):
        reg.wiki = "x"
        loop = _loop("main", reg, tmp_path)
        reg.wiki = "y"
        assert loop._config.wiki == wiki.folder_of("x")


def _section(folder, tools) -> str | None:
    sections = dict(
        build_system_prompt_sections(
            ModelCapabilities(32768, 4096, False), tools, wiki=folder
        )
    )
    return sections.get("Wiki")


class TestSection:
    BOTH = ("read_file", "wiki_note")

    def test_no_pages_yet(self, home):
        assert _section(wiki.folder_of("x"), self.BOTH) == (
            "## Wiki\nNotes about this code are collected for later tasks. "
            f"There are no pages yet.\n{NOTE_SENTENCE}"
        )
        assert _section(wiki.folder_of("x"), ["read_file"]) is None

    def test_pages(self, home):
        folder = _write_index("- `a.md` — read a\n\n- `b.md` — read b\n")
        head = (
            f"## Wiki\nWhat earlier work on this code had to find out is in `{folder}`, "
            "one page per topic. Before you start, read with `read_file` each page whose "
            "line fits your task. Do not edit the pages yourself unless your task tells you to write them.\n"
            "- `a.md` — read a\n- `b.md` — read b"
        )
        assert _section(folder, self.BOTH) == f"{head}\n{NOTE_SENTENCE}"
        assert _section(folder, ["read_file"]) == head
        assert _section(folder, ["wiki_note"]) == (
            f"## Wiki\nNotes about this code are collected for later tasks.\n{NOTE_SENTENCE}"
        )
        assert _section(folder, ["shell"]) is None

    def test_long_index_stops_at_a_whole_line(self, home):
        lines = [f"- `p{i:03}.md` — " + "x" * 84 for i in range(150)]
        folder = _write_index("\n".join(lines))
        out = _section(folder, self.BOTH).splitlines()
        shown = [ln for ln in out if ln.startswith("- ")]
        assert shown == lines[: len(shown)]
        size = len("\n".join(shown)) + 1
        assert size <= wiki.INDEX_MAX < size + len(lines[0]) + 1
        assert out[-2] == (
            f"{150 - len(shown)} more lines are in `{folder / 'index.md'}`."
        )

    def test_place(self, home, monkeypatch):
        import agent_cli.prompts.system_prompt as sp

        monkeypatch.setattr(sp, "_load_directives", lambda who: "## Directives\nx")
        names = [
            n
            for n, _ in build_system_prompt_sections(
                ModelCapabilities(32768, 4096, False),
                ["history", "wiki_note"],
                session_dir="s",
                wiki=wiki.folder_of("x"),
            )
        ]
        i = names.index("Wiki")
        assert names[i - 1 : i + 2] == ["Context Recovery", "Wiki", "Directives"]


class TestTool:
    TOOL = TOOLS["wiki_note"]

    def _ctx(self, session_dir):
        return RunContext(session_dir=session_dir, wiki=wiki.folder_of("x"))

    def test_note_then_same_note(self, home, tmp_path):
        ctx = self._ctx(tmp_path / "sessions" / "1791" / "agents" / "agt-1")
        r = self.TOOL.run({"text": "a trap"}, ctx=ctx)
        assert (r.success, r.output) == (
            True,
            "Noted. A later tidy works it into the wiki.",
        )
        [note] = wiki.notes(wiki.folder_of("x"))
        assert "\nsession: 1791\n" in note.read_text(encoding="utf-8")
        r = self.TOOL.run({"text": "a trap "}, ctx=self._ctx(tmp_path / "1792"))
        assert (r.success, r.output) == (
            True,
            "This note is already waiting for a tidy.",
        )

    def test_refusals(self):
        v = self.TOOL.validate
        assert v({"text": " \n"}) == "`text` is empty; write the note in it"
        assert v({"text": "x" * 4000}) is None
        assert v({"text": "x" * 4001}) == (
            "a note is at most 4000 characters; this one has 4001. Keep the one thing "
            "a later task needs"
        )

    def test_write_error_is_told(self, home, tmp_path):
        home.write_text("a file where the folder should be", encoding="utf-8")
        r = self.TOOL.run({"text": "a"}, ctx=self._ctx(tmp_path))
        assert not r.success and r.error.startswith("wiki_note failed: ")
