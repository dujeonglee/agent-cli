"""mermaid 검사기 — 진짜 mermaid 의 판정을 적어 둔 말뭉치와 견준다."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_cli.mermaid import OtherKind, problem

_CORPUS = Path(__file__).parent / "data" / "mermaid_corpus.json"


def test_every_recorded_verdict_matches_the_real_mermaid():
    cases = json.loads(_CORPUS.read_text(encoding="utf-8"))["cases"]
    wrong = []
    for case in cases:
        got = problem(case["text"])
        if isinstance(got, OtherKind) or (got is None) != case["ok"]:
            wrong.append((case["text"], case["ok"], got))
    assert wrong == []


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (
            "flowchart TD\n  A[a(b)] --> B\n",
            (
                "line 2, column 6: expected label text or `]`, got `(`; to use brackets in a "
                "label, put it in quotes"
            ),
        ),
        (
            "flowchart TD\n  A --> B\n  subgraph S\n  C\n",
            "line 3, column 3: this subgraph has no `end`: add `end` to close it",
        ),
        (
            "flowchart TD\n  A@{ shape: nope }\n",
            "line 2, column 4: there is no shape named `nope`",
        ),
        ("---\ntitle: T\nflowchart TD\nA\n", "line 1, column 1: the front matter is"),
        # 끼운 그림 안의 잘못도 바깥 글의 줄로 말한다.
        (
            "flowchart TD\n  mermaid m {\n    graph LR\n    a--\n  }\n",
            "line 4, column 6: ",
        ),
        (
            "sequenceDiagram\n  A->>B\n",
            "line 2, column 8: expected a message text such as `: Hello`, got a line break",
        ),
        (
            "sequenceDiagram\n  loop x\n  A->>B: y\n",
            "line 2, column 3: this `loop` has no `end`: add `end` to close it",
        ),
        (
            "sequenceDiagram\n  A->>B: x\n  B-->>-A: y\n",
            "line 3, column 4: `B` is not active here",
        ),
        (
            "stateDiagram-v2\n  A -->\n",
            "line 2, column 8: expected a state such as `A` or `[*]`, got a line break",
        ),
        (
            "stateDiagram-v2\n  state two words {\n  }\n",
            "line 2, column 9: a state name must be a single word, got `two words`",
        ),
        (
            "stateDiagram-v2\n  state A {\n    B\n",
            "line 2, column 11: the `{` of the composite state `A` is never closed",
        ),
        ("", "line 1, column 1: the diagram is empty"),
        ("   \n\n", "line 1, column 1: the diagram is empty"),
        ("hello there", "line 1, column 1: `hello` is not a kind of diagram"),
        ("flowchart TD\n" + "%% x\n" * 10_000, "line 1, column 1: the diagram is over"),
    ],
)
def test_the_reason_names_the_line(text, reason):
    assert str(problem(text)).startswith(reason)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("classDiagram\n  A <|-- B\n", "classDiagram"),
        ('---\ntitle: x\n---\npie\n  "a": 1\n', "pie"),
        ("flowchart TD\n  mermaid m {\n    pie\n  }\n", "pie"),
    ],
)
def test_a_kind_that_is_not_checked_is_told_apart(text, kind):
    got = problem(text)
    assert isinstance(got, OtherKind)
    assert got == kind


def test_the_line_can_count_from_the_document():
    text = "flowchart TD\n  A --> B\n  end\n"
    assert problem(text).startswith("line 3, column 3: ")
    assert problem(text, 10).startswith("line 12, column 3: ")


def test_characters_outside_the_basic_plane_survive_in_the_reason():
    assert "`😀`" in problem("flowchart TD\n  A-->😀\n")
