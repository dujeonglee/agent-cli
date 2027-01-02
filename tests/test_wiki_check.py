"""`agent-cli wiki check` — 모델 없는 점검 (agent_cli/wiki_check.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_cli import wiki, wiki_check
from agent_cli.fsio import atomic_write_text
from agent_cli.main import app
from agent_cli.prompts.system_prompt import wiki_section


@pytest.fixture
def write(monkeypatch, tmp_path):
    """wiki `x` 를 쓴다 — 목차를 주지 않으면 문서마다 한 줄인 목차."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")

    def write(pages: dict[str, str], index: str | None = None) -> Path:
        folder = wiki.folder_of("x")
        for name, text in pages.items():
            atomic_write_text(folder / name, text)
        if index is None:
            index = "".join(f"- `{p}` — {p}\n" for p in pages)
        atomic_write_text(folder / "index.md", index)
        return folder

    return write


def _check(*args: str) -> tuple[int, list[str]]:
    r = CliRunner().invoke(app, ["wiki", "check", *(args or ("x",))])
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception
    return r.exit_code, r.output.splitlines()


class TestCommand:
    def test_nothing(self, write):
        write({"a.md": "[b](b.md)", "b.md": "[a](a.md)"})
        assert _check() == (0, ["Nothing to fix."])
        assert _check("x", "--json") == (0, ['{"problems": [], "notes": []}'])

    def test_all_in_order(self, write, monkeypatch):
        monkeypatch.setattr(wiki, "INDEX_MAX", 30)
        pages = {
            "a.md": "[c](c.md) [gone](gone.md) [again](gone.md#part)",
            "c.md": "c",
            "hip.md": " \n",
            "sub/d.md": "d",
        }
        write(pages, "- `a.md` — read a\n\n- `b.md` — read b\n- `hip.md` — h\n")
        problems = [
            (
                "index.md is 51 characters. A session reads the first 30, so its last "
                "2 lines are not seen."
            ),
            "sub/d.md is in a subfolder.",
            "index.md has no line for c.md.",
            "index.md names b.md, which is not a page.",
            "index.md names hip.md, which is not a page.",
            "a.md links to gone.md, which is not a page.",
            "hip.md is empty.",
        ]
        notes = ["No other page links to a.md."]
        assert _check() == (1, problems + notes)
        code, [line] = _check("x", "--json")
        assert code == 1
        assert json.loads(line) == {"problems": problems, "notes": notes}

    def test_notes_alone_are_not_a_failure(self, write):
        write({"tdls.md": "[me](tdls.md)", "ba.md": "b"})
        assert _check() == (0, ["No other page links to ba.md, tdls.md."])

    def test_a_single_page_needs_no_link(self, write):
        write({"a.md": "a"})
        assert _check() == (0, ["Nothing to fix."])

    @pytest.mark.parametrize("args", [(), ("--json",)])
    def test_unknown_name(self, write, args):
        assert _check("nope", *args) == (2, ["There is no wiki named 'nope'."])


class TestIndexLimit:
    def test_same_lines_as_the_session(self, write):
        """점검이 말하는 안 보이는 줄 수가 `## Wiki` 절의 것과 같다."""
        pages = {f"p{i:03}.md": "p" for i in range(200)}
        index = "".join(f"- `{p}` — {'x' * 90}\n" for p in pages)
        folder = write(pages, index)
        problem = wiki_check.check(folder)[0][0]
        hidden = 200 - wiki_section(folder, ["read_file"]).count("\n- ")
        assert 1 < hidden < 200
        assert problem == (
            f"index.md is {len(index):,} characters. A session reads the first "
            f"{wiki.INDEX_MAX:,}, so its last {hidden} lines are not seen."
        )

    def test_one_line(self, write, monkeypatch):
        folder = write({"a.md": "[b](b.md)", "b.md": "[a](a.md)"})
        size = len((folder / "index.md").read_text(encoding="utf-8"))
        monkeypatch.setattr(wiki, "INDEX_MAX", size)
        assert wiki_check.check(folder) == ([], [])
        monkeypatch.setattr(wiki, "INDEX_MAX", size - 1)
        [problem] = wiki_check.check(folder)[0]
        assert problem.endswith("so its last line is not seen.")


@pytest.mark.parametrize(
    "text,broken",
    [
        ("[x](gone.md)", ["gone.md"]),
        ("[`x[0]`](gone.md#part) and [y](b.md#part)", ["gone.md"]),
        ('[x](gone.md "title")', ["gone.md"]),
        ("[x](two.md) [y](one.md) [z](two.md)", ["two.md", "one.md"]),
        ("[x](index.md) [y](log.md)", ["index.md", "log.md"]),
        ("[x](a.md)", []),
        ("[x](https://x.org/gone.md) [y](sub/gone.md) [z](gone.py) [w](#gone)", []),
        ("gone.md `gone.md` (gone.md)", []),
        ("```md\n[x](gone.md)\n```\n[y](after.md)", ["after.md"]),
        ("- item\n  ```\n  [x](gone.md)\n  ```", []),
        ("```[x](gone.md)```\n[y](after.md)", ["after.md"]),
        ("write `[x](gone.md)`, as in [y](b.md)", []),
        ("`` a ` [x](gone.md) `` and `b` [y](after.md) `c`", ["after.md"]),
        ("a stray ` and [x](gone.md)", ["gone.md"]),
    ],
)
def test_what_is_a_broken_link(text, broken):
    texts = {"a.md": text, "b.md": "b", "index.md": "[i](nowhere.md)"}
    assert list(wiki_check.broken_links(texts)) == [("a.md", t) for t in broken]


_BAD = "flowchart TD\n  A --> B\n  end"
_WHY = (
    "a diagram that cannot be drawn: line {}, column {}: unexpected `end`: there is no "
    "open subgraph to close"
)


class TestDiagrams:
    def test_a_problem_names_the_line_of_the_page(self, write):
        write(
            {
                "a.md": f"# A\n\n```mermaid\nflowchart TD\nA-->B\n```\n\n```mermaid\n{_BAD}\n```\n"
            }
        )
        assert _check() == (1, [f"a.md has {_WHY.format(11, 3)}."])

    def test_a_kind_that_is_not_checked_is_a_note(self, write):
        pie = '```mermaid\npie\n "a": 1\n```\n'
        write({"a.md": pie + pie})
        assert _check() == (0, ["a.md has a pie diagram, which is not checked."])

    @pytest.mark.parametrize(
        ("text", "where"),
        [
            (
                f"- x\n  ```mermaid\n  {_BAD.replace(chr(10), chr(10) + '  ')}\n  ```",
                (5, 3),
            ),
            (f"```mermaid title\r\n{_BAD}\r\n```\r\n", (4, 3)),
            (f"```mermaid\n{_BAD}", (4, 3)),
            (f"````md\n```mermaid\n{_BAD}\n```\n````", None),
            (f"```\n{_BAD}\n```", None),
            (f"~~~mermaid\n{_BAD}\n~~~", (4, 3)),
            (f"> ```mermaid\n> {_BAD.replace(chr(10), chr(10) + '> ')}\n> ```", (4, 3)),
            (f"a\n> > ```mermaid\n>> {_BAD.replace(chr(10), chr(10) + '>> ')}", (5, 3)),
            (f"- ```mermaid\n  {_BAD.replace(chr(10), chr(10) + '  ')}\n  ```", (4, 3)),
            (
                f"10. a\n\n    ```mermaid\n    {_BAD.replace(chr(10), chr(10) + '    ')}\n    ```",
                (6, 3),
            ),
            (f"```mermaidx\n{_BAD}\n```", None),
            (f"{_BAD}", None),
        ],
    )
    def test_what_is_a_diagram(self, text, where):
        found = list(wiki_check.undrawable({"a.md": text}).values())
        assert found == ([f"a.md has {_WHY.format(*where)}"] if where else [])

    def test_the_index_is_not_looked_at(self):
        assert wiki_check.undrawable({"index.md": f"```mermaid\n{_BAD}\n```"}) == {}


class TestUnclosedCodeBlock:
    @pytest.mark.parametrize(
        ("text", "closed"),
        [
            ("```\nx\n```", True),
            ("```\nx", False),
            ("~~~\nx\n~~~", True),
            ("~~~\nx\n```", False),
            ("```\nx\n~~~", False),
            # 더 길어도 닫히고, 짧거나 뒤에 글이 있으면 안 닫힌다.
            ("```\nx\n`````  \r\n", True),
            ("````\n```\nx\n```\n", False),
            ("````\n```\nx\n````", True),
            ("```\nx\n``` js", False),
            ("   ```\nx\n  ```", True),
            ("```\nx\n    ```", True),
            ("10. a\n\n    ```\n    x", False),
            # 목록 표시와 같은 줄에서도 열린다 — 닫는 줄에는 표시가 없다.
            ("- ```js\n  x\n  ```", True),
            ("* ```\n  x\n  ```\n+ ~~~\n  x\n  ~~~", True),
            ("1. ```\n   x\n   ```\n2) ```\n   x\n   ```", True),
            ("- - ```\n    x\n    ```", True),
            ("- ```\n  x", False),
            ("```\n- ```\n```", True),
            ("-```\nx", True),
            # 인용문 안 — 표시를 단 줄에서 닫히고, 인용문이 끝나도 닫힌다.
            ("> ```c\n> x\n> ```", True),
            ("> ```\n> x\n", False),
            ("> ```\n> x\n\ntext", True),
            ("> ```\n> x\ntext", True),
            ("> > ```\n> > x\n> y", True),
            ("> ```\n> > ```\n", False),
            ("> - ```\n>   x\n>   ```", True),
            ("- > ```\n  > x\n  > ```", True),
            ("```\n> ```", False),
            ("10. a\n\n    ```\n    x\n    ```", True),
            ("``` a`b\nx", True),
            ("~~~ a`b\nx", False),
            ("``\nx", True),
        ],
    )
    def test_what_closes(self, text, closed):
        found = wiki_check.unclosed({"a.md": text}).values()
        line = "a.md has a code block that is not closed"
        assert list(found) == ([] if closed else [line])

    def test_one_line_for_a_page_and_its_links_are_code(self, write):
        write({"a.md": "```\nx\n```\n\n```\n[it](gone.md)\n"})
        assert _check() == (1, ["a.md has a code block that is not closed."])

    @pytest.mark.parametrize(
        "text",
        [
            "~~~\n[it](gone.md)\n~~~",
            "10. a\n\n    ```\n    [it](gone.md)\n    ```",
            "> ```\n> [it](gone.md)\n> ```",
        ],
    )
    def test_a_link_in_a_block_is_code(self, text):
        assert wiki_check.broken_links({"a.md": text}) == {}

    def test_a_link_after_the_quote_is_not_code(self):
        found = wiki_check.broken_links({"a.md": "> ```\n> x\n[it](gone.md)"})
        assert list(found) == [("a.md", "gone.md")]

    def test_the_index_is_not_looked_at(self):
        assert wiki_check.unclosed({"index.md": "```\nx"}) == {}
