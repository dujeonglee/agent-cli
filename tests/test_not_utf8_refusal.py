"""UTF-8 로 못 읽는 파일의 거절 문장 — `read_file`·`edit_file` (세 OS 공통, 3-9b).

판정 하나: 머리 8000 바이트에 NUL 이 있으면 바이너리, 없으면 UTF-8 이 아닌 글(git 의 바이너리 판정과 같은 방식).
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


@pytest.mark.parametrize("name", ["kr.txt", "x.bin", "cut.txt"])
def test_read_file_says_not_a_text_file(ws, name):
    r = TOOLS["read_file"].run({"path": name})
    assert r.error == f"read_file: {name} is not a text file"


@pytest.mark.parametrize("name", ["kr.txt", "x.bin", "cut.txt"])
def test_edit_file_says_the_codec_error(ws, name):
    r = TOOLS["edit_file"].run({"path": name, "op": "append", "lines": ["x"]})
    try:
        (ws / name).read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        codec = str(e)
    assert r.error == f'edit_file: cannot read "{name}": {codec}'
