"""스킬 본문의 명령 주입(``!`cmd```)이 명령의 출력 바이트를 글자로 푸는 법 (Windows 3단계 차례 3-9b).

줄 끝은 text 모드처럼 ``\\n`` 으로 접힌다(세 OS 공통, 지금 값). UTF-8 이 아닌 출력은 지금 주입 자리에 오류 한 줄
(``[error] <cmd>: 'utf-8' codec can't decode …``)을 남긴다 — 3-9b 의 고침이 이것을 다른 프로그램의 출력 규칙
(`osdep.decode_output`)으로 뒤집는다.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.skills.executor import substitute_arguments

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


def test_line_ends_fold_like_text_mode():
    assert substitute_arguments(r"A !`printf 'ok\r\nx\n'` B", "") == "A ok\nx B"


def test_output_that_is_not_utf8_leaves_an_error_line():
    got = substitute_arguments(r"A !`printf 'ok\r\n\307\321\n'` B", "")
    assert got == (
        r"A [error] printf 'ok\r\n\307\321\n': 'utf-8' codec can't decode byte 0xc7 "
        "in position 4: invalid continuation byte B"
    )
