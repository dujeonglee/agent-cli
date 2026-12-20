"""Linux·macOS 에서 `osdep` 이 내주는 이름은 `osdep.posix` 의 것 그대로다 (Windows 3단계 — 지금 값 고정).

3단계에서 `osdep/__init__.py` 가 OS 에 따라 구현을 고르게 된다. Linux·macOS 의 동작이 바뀌지 않는다는 것의 가장 짧은
근거: 재수출하는 이름 하나하나가 `posix.py` 의 같은 객체다.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli import osdep

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 구현을 본다")


def test_every_name_is_the_posix_object():
    from agent_cli.osdep import posix

    assert len(osdep.__all__) == 39
    assert [
        n for n in osdep.__all__ if getattr(osdep, n) is not getattr(posix, n)
    ] == []
