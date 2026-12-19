"""POSIX 구현 — 옮겨 오기 전 자리의 문장 그대로다(동작이 같다)."""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import sys
import tempfile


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


def system_temp_dirs() -> tuple[str, ...]:
    """시스템 임시 디렉터리의 후보 — 있는지 거르고 ``resolve()`` 하는 것은 부르는 쪽이다. (옛 자리:
    ``tools/_confine.py`` 의 ``temp_roots`` 안의 집합)"""
    return (tempfile.gettempdir(), "/tmp", "/var/tmp")


#: 쓰기가 디스크 상태를 바꿀 수 없는 장치 의사파일 (옛 자리: ``tools/_confine.py`` 의 ``_DEVICE_PASS``)
DEVICE_PATHS = frozenset(
    {
        "/dev/null",
        "/dev/zero",
        "/dev/random",
        "/dev/urandom",
        "/dev/stdin",
        "/dev/stdout",
        "/dev/stderr",
        "/dev/tty",
    }
)
#: 열린 fd 의 의사파일 (옛 자리: ``tools/_confine.py`` 의 ``_DEV_FD``)
DEVICE_FD = re.compile(r"^/dev/fd/\d+$")

# APFS firmlink: ``/System/Volumes/Data/Users/x`` 와 ``/Users/x`` 는 같은 파일인데
# ``resolve()`` 가 접지 않는다. 떼지 않으면 사전을 그냥 지나간다(실측 확인).
_FIRMLINK_PREFIX = "/System/Volumes/Data"


def strip_path_alias(s: str) -> str:
    """같은 파일의 다른 이름(firmlink 접두)을 뗀다 — 플랫폼을 묻지 않는다(접두가 없으면 그대로). (옛 자리:
    ``tools/_sensitive.py`` 의 ``canonical`` 안)"""
    if s.startswith(_FIRMLINK_PREFIX + "/"):
        return s[len(_FIRMLINK_PREFIX) :]
    return s


def fold_case(s: str) -> str:
    """경로 비교용 대소문자 접기 — darwin 은 기본 APFS 가 대소문자 무시라 ``~/.SSH/id_rsa`` 가 열린다.
    ``sys.platform`` 은 부를 때 읽는다. (옛 자리: ``tools/_sensitive.py`` 의 ``_fold``)"""
    return s.casefold() if sys.platform == "darwin" else s
