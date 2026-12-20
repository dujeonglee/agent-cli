"""UTF-8 로 못 읽는 파일의 거절 문장 — `read_file`·`edit_file` (세 OS 공통, 3-9b).

판정 하나: 머리 8000 바이트에 NUL 이 있으면 바이너리, 없으면 UTF-8 이 아닌 글(git 의 바이너리 판정과 같은 방식) — 글이면
처음으로 UTF-8 이 아닌 바이트가 든 줄을 적는다. 종전엔 `read_file` 은 셋 다 `is not a text file`, `edit_file` 은 코덱 오류
글(`cannot read "x": 'utf-8' codec can't decode …`)이었다(사용자 승인 2026-12-20).
"""

from __future__ import annotations

import pytest

from agent_cli.tools.registry import TOOLS

CP949_TEXT = "첫 줄\n둘째 줄\n".encode("cp949")
BINARY = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
CUT_UTF8 = "ok\n한".encode()[:-1]


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "kr.txt").write_bytes(CP949_TEXT)
    (tmp_path / "x.bin").write_bytes(BINARY)
    (tmp_path / "cut.txt").write_bytes(CUT_UTF8)
    return tmp_path


WANT = {
    "kr.txt": "is not UTF-8 text (first invalid byte on line 1). "
    "Only UTF-8 files can be read or edited.",
    "x.bin": "is a binary file.",
    "cut.txt": "is not UTF-8 text (first invalid byte on line 2). "
    "Only UTF-8 files can be read or edited.",
}


@pytest.mark.parametrize("tool", ["read_file", "edit_file"])
@pytest.mark.parametrize("name", sorted(WANT))
def test_the_refusal_names_the_kind(ws, tool, name):
    args = {"path": name}
    if tool == "edit_file":
        args |= {"op": "append", "lines": ["x"]}
    assert TOOLS[tool].run(args).error == f"{tool}: {name} {WANT[name]}"


def test_the_line_is_the_first_one_holding_a_bad_byte(ws):
    (ws / "late.txt").write_bytes(b"one\ntwo\n" + "셋".encode("cp949") + b"\n")
    r = TOOLS["read_file"].run({"path": "late.txt"})
    assert "(first invalid byte on line 3)" in r.error


def test_a_nul_after_the_first_8000_bytes_is_not_binary(ws):
    (ws / "big.txt").write_bytes(b"a" * 8000 + b"\x00" + b"\xff")
    r = TOOLS["read_file"].run({"path": "big.txt"})
    assert r.error.startswith("read_file: big.txt is not UTF-8 text (first invalid")
