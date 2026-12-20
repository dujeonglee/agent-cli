"""표준 입출력의 인코딩과 글자 입출력의 인코딩 값 (Windows 3단계 차례 3-1).

프로그램의 진입점(`main.main` — 콘솔 스크립트와 ``python -m agent_cli``)이 앱보다 먼저 `osdep.utf8_stdio()` 를 부른다
(v10.190.36 — 종전엔 앱 콜백이라 맨 위 ``--help`` 가 그 전에 그려졌다). Windows 는 stdin·stdout·stderr 를
``reconfigure(encoding="utf-8")`` 하고(그 메서드가 있는 것만), POSIX 는 아무것도 하지 않는다. Windows 의
`TEXT_ENCODING` 은 ``"utf-8"`` 이다. 테스트는 OS 를 물어 그 OS 의 값을 본다.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli import main as main_mod
from agent_cli import osdep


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


def test_the_entry_point_calls_utf8_stdio_before_the_app(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(osdep, "utf8_stdio", lambda: calls.append("utf8_stdio"))
    monkeypatch.setattr(main_mod, "app", lambda: calls.append("app"))
    main_mod.main()
    assert calls == ["utf8_stdio", "app"]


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
