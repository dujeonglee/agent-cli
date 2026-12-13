"""뒤집힌 범위 — `end` 가 `pos` 보다 앞 줄인 `replace`·`delete`."""

from __future__ import annotations

import pytest

from agent_cli.tools.edit_file import apply_edits_batch_parts, tool_edit_file
from agent_cli.tools.read_file import compute_line_hash

LINES = ["a", "b", "c", "d", "e"]


def _ref(n):
    return f"{n}#{compute_line_hash(n, LINES[n - 1])}"


@pytest.fixture
def f(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "0")
    p = tmp_path / "f.txt"
    p.write_text("\n".join(LINES))
    return p


def test_replace_with_lines_inserts_and_reports_success(f):
    """현재 값: 교체를 청했는데 `pos` 앞에 끼워 넣고 성공이라고 한다 — 옛 줄이 남는다."""
    r = tool_edit_file(
        {
            "path": str(f),
            "op": "replace",
            "pos": _ref(4),
            "end": _ref(2),
            "lines": ["X"],
        }
    )
    assert r.success and r.output.startswith("Edit complete")
    assert f.read_text() == "a\nb\nc\nX\nd\ne"


@pytest.mark.parametrize(
    "edit",
    [{"op": "replace", "lines": []}, {"op": "delete"}],
    ids=["replace-no-lines", "delete"],
)
def test_without_lines_it_is_no_change(f, edit):
    """현재 값: 넣을 줄이 없으면 같은 입력이 "변화 없음" 이다."""
    r = tool_edit_file({"path": str(f), "pos": _ref(4), "end": _ref(2), **edit})
    assert r.success
    assert "`end` comes before `pos`, so the range is empty" in r.output
    assert f.read_text() == "\n".join(LINES)


def test_in_a_batch_the_other_edit_is_applied(f):
    """현재 값: 묶음 안에서는 뒤집힌 편집은 끼워 넣고 나머지도 적용한다."""
    ops = [
        {"path": str(f), "op": "replace", "pos": _ref(1), "lines": ["A"]},
        {
            "path": str(f),
            "op": "replace",
            "pos": _ref(4),
            "end": _ref(3),
            "lines": ["X"],
        },
    ]
    res, _parts = apply_edits_batch_parts(str(f), ops)
    assert res.success
    assert f.read_text() == "A\nb\nc\nX\nd\ne"
