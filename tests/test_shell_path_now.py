"""셸 명령에서 경로를 뽑는 자리 — 지금 값 고정 (Windows 3단계 차례 3-4).

`_confine._path_candidate` 는 ``/``·``~/`` 로 시작하는 토큰, ``~``, ``..`` 로 벗어나는 토큰만 경로 후보로 잡는다.
드라이브 모양(``C:/x``)은 POSIX 에서 상대 경로라 후보가 아니다. 셸 쪽 판정은 적힌 글자 그대로 푼다(POSIX 는 번역이
없다).
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.tools import _confine

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


@pytest.mark.parametrize(
    ("token", "candidate"),
    [
        ("/etc/x", "/etc/x"),
        ("~/x", "~/x"),
        ("~", "~"),
        ("../x", "../x"),
        ("a/../../x", "a/../../x"),
        ("x", None),
        ("src/a.c", None),
        ("C:/x", None),
        ("C:\\x", None),
        ("c:x", None),
        ("2>/tmp/err", "/tmp/err"),
        ("--out=/opt/x", "/opt/x"),
        ("-I/usr/include", "/usr/include"),
        ("//server/share", "//server/share"),
        ("// note", None),
    ],
)
def test_path_candidate(token, candidate):
    assert _confine._path_candidate(token) == candidate


def test_shell_paths_are_the_written_words():
    assert _confine.extract_shell_paths("cp a /c/Users/x /tmp/y C:/z") == [
        "/c/Users/x",
        "/tmp/y",
    ]
