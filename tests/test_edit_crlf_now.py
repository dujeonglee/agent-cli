"""`edit_file` 은 CRLF 파일을 LF 로 바꿔 쓴다 — 지금 값 고정 (osdep 1단계, 조사 N8-1).

읽기는 universal newline(`read_text`)이라 ``\\r\\n`` 이 ``\\n`` 으로 들어오고, 쓰기는 POSIX 의
글 모드라 ``\\n`` 그대로 나간다 — 바꾸지 않은 줄의 줄 끝까지 LF 가 된다. 이 사실이 2단계
(줄바꿈을 적는다)의 결정 조건이라 먼저 바이트로 고정한다. 의도된 계약이 아니라 지금의 값이다.
"""

from __future__ import annotations

from agent_cli.tools.edit_file import tool_edit_file
from agent_cli.tools.read_file import compute_line_hash


def test_an_edit_rewrites_every_crlf_line_ending_as_lf(tmp_path):
    p = tmp_path / "crlf.txt"
    p.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    r = tool_edit_file(
        {
            "path": str(p),
            "op": "replace",
            "pos": f"2#{compute_line_hash(2, 'two')}",
            "lines": ["TWO"],
        }
    )
    assert r.success, r.error
    assert p.read_bytes() == b"one\nTWO\nthree\n"
