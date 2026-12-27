"""한 응답의 `edit_file` 여럿과 루프의 도구 목록 — `edit_file` 이 없는 루프(읽기 전용 프로파일)에서 부르면."""

from __future__ import annotations

import json
import re

import pytest

from agent_cli.context.manager import ContextManager
from agent_cli.tools import TOOLS
from tests.test_agent_questions import _run_scripted

BEFORE = "one\ntwo\n"


def _edit(tmp_path, count: int, tools: list[str]):
    """``count`` 줄을 각각 고치는 호출을 한 응답에 담아 돌린다 — ``(파일의 글, 모델이 받은 글 전부)``."""
    f = tmp_path / "a.txt"
    f.write_text(BEFORE, encoding="utf-8")
    seen = TOOLS["read_file"].run({"path": str(f)}).output
    refs = re.findall(r"^(\d+#[A-Z]{2}):[a-z]", seen, re.MULTILINE)
    ops = [
        {"action": "edit_file", "path": str(f), "op": "replace", "pos": r, "lines": [x]}
        for r, x in list(zip(refs, ("ONE", "TWO"), strict=True))[:count]
    ]
    ctx = ContextManager(tmp_path / "s")
    _run_scripted(ctx, ["t\n\n" + json.dumps(ops)], active_tools=tools)
    said = "\n".join(str(m.get("content", "")) for m in ctx.get_raw_messages())
    return f.read_text(encoding="utf-8"), said


def test_one_edit_outside_the_tool_list_is_an_unknown_tool(tmp_path):
    text, _said = _edit(tmp_path, 1, ["read_file"])
    assert text == BEFORE


def test_several_edits_outside_the_tool_list_are_unknown_tools_too(tmp_path):
    """하나씩 부른 것과 같다 — 파일은 그대로고, 호출마다 모르는 도구라고 답한다."""
    text, said = _edit(tmp_path, 2, ["read_file"])
    assert text == BEFORE
    assert re.findall(r"\[\d/2\] (\w+) — FAILED", said) == ["edit_file"] * 2
    assert said.count("Unknown tool `edit_file`.") == 2


@pytest.mark.parametrize(("count", "after"), [(1, "ONE\ntwo\n"), (2, "ONE\nTWO\n")])
def test_edits_in_the_tool_list_are_applied(count, after, tmp_path):
    assert _edit(tmp_path, count, ["read_file", "edit_file"])[0] == after
