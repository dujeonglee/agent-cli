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


@pytest.mark.parametrize(
    "edit",
    [
        {"op": "replace", "lines": ["X"]},
        {"op": "replace", "lines": []},
        {"op": "delete"},
    ],
    ids=["replace-lines", "replace-no-lines", "delete"],
)
def test_it_is_rejected_and_nothing_is_written(f, edit):
    """넣을 줄이 있든 없든 한 규칙이다 — 실패로 거절하고 파일은 그대로다. 종전엔 넣을 줄이
    있으면 `pos` 앞에 끼워 넣고 성공이라 했고, 없으면 "변화 없음" 이었다."""
    before = f.stat().st_mtime_ns
    r = tool_edit_file({"path": str(f), "pos": _ref(4), "end": _ref(2), **edit})
    assert not r.success
    assert (
        r.error == "edit_file apply failed: `end` (line 2) comes before `pos` (line 4)."
    )
    assert f.read_text() == "\n".join(LINES) and f.stat().st_mtime_ns == before


def test_end_on_the_pos_line_is_one_line(f):
    """`end` 가 `pos` 와 같은 줄이면 뒤집힌 것이 아니다 — 그 한 줄이다."""
    r = tool_edit_file(
        {
            "path": str(f),
            "op": "replace",
            "pos": _ref(4),
            "end": _ref(4),
            "lines": ["X"],
        }
    )
    assert r.success and f.read_text() == "a\nb\nc\nX\ne"


def test_in_a_batch_it_rejects_the_whole_batch(f):
    """묶음은 전부 아니면 전무다 — 뒤집힌 편집 하나가 묶음을 거절하고, 어느 편집인지 말한다."""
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
    res, parts = apply_edits_batch_parts(str(f), ops)
    assert not res.success
    assert (
        f"op 2 (replace {_ref(4)}..{_ref(3)}): `end` (line 3) comes before `pos` (line 4)."
        in res.error
    )
    assert [p["success"] for p in parts] == [False, False]
    assert f.read_text() == "\n".join(LINES)
