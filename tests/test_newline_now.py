"""우리가 쓰는 글자의 줄바꿈은 ``\\n`` 한 바이트다 — 지금 값 고정 (Windows 3단계 차례 3-1).

글자 모드로 쓰면 Windows 는 ``\\n`` 을 ``\\r\\n`` 으로 바꾼다. 규칙은 하나 — 글자 모드로 쓰는 곳은 모두 ``newline="\\n"``
(OS 와 무관한 사실이라 `osdep` 을 거치지 않는다). 여기서는 대표 자리의 바이트를 본다: `write_file` 의 내용, 기록 파일의
덧붙이기(`fsio.append_line`), 원자 쓰기(`fsio.atomic_write_text`). `edit_file` 이 CRLF 파일을 LF 로 바꿔 쓰는 것은
``tests/test_edit_crlf_now.py`` 가 본다.
"""

from __future__ import annotations

from agent_cli.fsio import append_line, atomic_write_text
from agent_cli.tools.write_file import tool_write_file


def test_write_file_writes_lf(tmp_path):
    p = tmp_path / "a.txt"
    r = tool_write_file({"path": str(p), "content": "one\ntwo\n"})
    assert r.success, r.error
    assert p.read_bytes() == b"one\ntwo\n"


def test_write_file_over_a_crlf_file_writes_lf(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes(b"old\r\nlines\r\n")
    assert tool_write_file({"path": str(p), "content": "new\nlines\n"}).success
    assert p.read_bytes() == b"new\nlines\n"


def test_a_record_is_appended_with_lf(tmp_path):
    p = tmp_path / "history.jsonl"
    append_line(p, '{"a": 1}')
    append_line(p, '{"b": "가"}')
    assert p.read_bytes() == '{"a": 1}\n{"b": "가"}\n'.encode()


def test_an_atomic_write_keeps_lf(tmp_path):
    p = tmp_path / "state.json"
    atomic_write_text(p, '{\n  "x": "가"\n}\n')
    assert p.read_bytes() == '{\n  "x": "가"\n}\n'.encode()
