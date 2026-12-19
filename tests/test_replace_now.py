"""바꿔 넣기는 ``os.replace`` 를 한 번 부른다 — 지금 값 고정 (Windows 3단계 차례 3-2).

원자 쓰기(`fsio.atomic_write_text`)는 임시 파일을 쓰고 ``os.replace`` 로 덮는다. POSIX 에서는 한 번 부르고, 실패하면
다시 하지 않고 그 예외를 그대로 올린다(임시 파일은 지운다). Windows 의 다시 시도는 ``tests/test_osdep_windows_files.py``
가 본다.
"""

from __future__ import annotations

import os
import sys

import pytest

from agent_cli.fsio import atomic_write_text

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 동작")


def test_atomic_write_replaces_once(tmp_path, monkeypatch):
    calls: list[tuple[str, str]] = []
    real = os.replace

    def counting(src, dst):
        calls.append((str(src), str(dst)))
        real(src, dst)

    monkeypatch.setattr(os, "replace", counting)
    p = tmp_path / "s.json"
    atomic_write_text(p, "v")
    assert len(calls) == 1
    assert calls[0][1] == str(p)
    assert p.read_text(encoding="utf-8") == "v"


def test_a_refused_replace_is_not_tried_again(tmp_path, monkeypatch):
    calls: list[str] = []

    def refused(src, dst):
        calls.append(str(dst))
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", refused)
    p = tmp_path / "s.json"
    with pytest.raises(PermissionError):
        atomic_write_text(p, "v")
    assert calls == [str(p)]
    assert list(tmp_path.iterdir()) == []  # 임시 파일도 남지 않는다
