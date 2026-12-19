"""장치 의사파일은 묻지 않는다 — 지금 값 고정 (Windows 3단계 차례 3-4b, 장치 판정을 osdep 으로 옮기기 전).

리다이렉트 대상(`_writes_a_file`)과 경로 판정(`guard`)이 장치 판정을 쓴다. POSIX 는 적힌 글자·``~`` 를 푼 글자·
``resolve()`` 결과 셋 중 하나가 장치 목록(또는 ``/dev/fd/N``)에 맞으면 장치다 — ``/dev/stdin`` 은 심볼릭 링크라
``/dev/fd/0`` 으로 풀린다.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.tools import _confine

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


@pytest.mark.parametrize(
    ("cmd", "writes"),
    [
        ("ls 2>/dev/null", False),
        ("x >/dev/zero", False),
        ("x > /dev/stderr", False),
        ("x > /dev/stdout", False),
        ("x > /dev/tty", False),
        ("x > /dev/fd/3", False),
        ("x > /dev/stdin", False),
        ("x > /dev/urandom", False),
        ("x > /dev//null", False),
        ("x > /dev/disk0", True),
        ("x > /dev/fd/x", True),
        ("x > /dev/nullx", True),
        ("x > out.txt", True),
    ],
)
def test_redirect_targets(cmd, writes):
    assert _confine._writes_a_file(cmd) is writes


@pytest.mark.parametrize("path", ["/dev/null", "/dev/tty", "/dev/fd/1", "/dev/stdin"])
def test_a_device_path_is_not_asked(tmp_path, monkeypatch, path):
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("AGENT_CLI_WORKSPACE_CONFINE", raising=False)
    assert _confine.guard([path], "write_file") is None
