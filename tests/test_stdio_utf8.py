"""표준 입출력의 인코딩과 글자 입출력의 인코딩 값 (Windows 3단계 차례 3-1).

모든 명령이 지나는 자리(`main` 의 앱 콜백)에서 `osdep.utf8_stdio()` 를 부른다. Windows 는 stdin·stdout·stderr 를
``reconfigure(encoding="utf-8")`` 하고(그 메서드가 있는 것만), POSIX 는 아무것도 하지 않는다. Windows 의
`TEXT_ENCODING` 은 ``"utf-8"`` 이다. 테스트는 OS 를 물어 그 OS 의 값을 본다.
"""

from __future__ import annotations

import sys

import pytest
from typer.testing import CliRunner

from agent_cli import osdep
from agent_cli.main import app


class _Stream:
    def __init__(self):
        self.calls: list[dict] = []

    def reconfigure(self, **kw):
        self.calls.append(kw)


def _streams(monkeypatch):
    got = {name: _Stream() for name in ("stdin", "stdout", "stderr")}
    for name, s in got.items():
        monkeypatch.setattr(sys, name, s)
    return got


def test_every_command_passes_through_utf8_stdio(monkeypatch):
    called: list[bool] = []
    monkeypatch.setattr(osdep, "utf8_stdio", lambda: called.append(True))
    res = CliRunner().invoke(app, ["knobs", "--json"])
    assert res.exit_code == 0 and called == [True]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")
def test_posix_leaves_the_streams_alone(monkeypatch):
    got = _streams(monkeypatch)
    osdep.utf8_stdio()
    assert all(s.calls == [] for s in got.values())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")
def test_windows_reconfigures_the_streams_that_can(monkeypatch):
    got = _streams(monkeypatch)
    monkeypatch.setattr(
        sys, "stderr", object()
    )  # reconfigure 가 없는 것(테스트의 캡처 객체)은 건너뛴다
    osdep.utf8_stdio()
    assert got["stdin"].calls == [{"encoding": "utf-8"}]
    assert got["stdout"].calls == [{"encoding": "utf-8"}]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")
def test_windows_reads_text_as_utf8():
    assert osdep.TEXT_ENCODING == "utf-8"
