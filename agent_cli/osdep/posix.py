"""POSIX 구현 — 옮겨 오기 전 자리의 문장 그대로다(동작이 같다)."""

from __future__ import annotations

import fcntl
import os
import shutil


def try_lock(fd: int, *, shared: bool) -> None:
    """비차단 잠금 — 공유(``shared``) 또는 배타. 다른 프로세스가 쥐고 있으면 ``OSError`` 를 그대로 올린다.
    fd 를 닫으면 풀린다. (옛 자리: ``session/lock.py`` 의 ``fcntl.flock``)"""
    fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)


def read_at(fd: int, n: int, offset: int) -> bytes:
    """``offset`` 부터 ``n`` 바이트까지 읽는다 — 파일 위치를 옮기지 않는다. (옛 자리: ``session/lock.py`` 의 ``os.pread``)"""
    return os.pread(fd, n, offset)


def shell_executable(*, bash: bool) -> str | None:
    """``shell=True`` 로 띄울 때 넘길 실행 파일 — ``bash`` 면 PATH 의 bash(없으면 None), 아니면 None(기본 셸
    ``/bin/sh``). (옛 자리: ``jobs.py`` 의 ``SHELL`` 식, 그리고 ``executable`` 을 주지 않던 다섯 곳)"""
    return shutil.which("bash") if bash else None
