"""Windows 구현 — 3단계에서 이음매마다 채운다. 채운 것: 글자 입출력의 인코딩(`TEXT_ENCODING`)·표준 입출력(`utf8_stdio`).

이름은 `posix` 와 같고 함수의 인자 모양도 같다(`tests/test_osdep_parity.py` 가 지킨다). 아직 채우지 않은 함수는 부르면
`NotImplementedError` 를 던진다. 상수는 import 는 되되 쓰면(비교·포함·속성·참거짓·되풀이·경로·글자) 같은 오류를
던지는 자리표시다 — 값이 없다는 것이 조용히 지나가지 않게. 모듈 수준에서 불리는 함수(`shell_executable`)도 던지지 않고
그 자리표시를 돌려준다(import 가 깨지지 않게). POSIX 전용 모듈(``fcntl``·``termios`` 등)은 import 하지 않는다.
"""

from __future__ import annotations

import sys


def _missing(name: str) -> NotImplementedError:
    return NotImplementedError(f"osdep.{name} is not implemented on Windows yet")


class _NotYet:
    """아직 값이 없는 상수 — 쓰는 순간 :func:`_missing` 의 오류."""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return f"<osdep.{self._name}: not implemented on Windows yet>"

    def __getattr__(self, attr: str):
        raise _missing(self._name)

    def __eq__(self, other: object) -> bool:
        raise _missing(self._name)

    __hash__ = None

    def __contains__(self, item: object) -> bool:
        raise _missing(self._name)

    def __iter__(self):
        raise _missing(self._name)

    def __bool__(self) -> bool:
        raise _missing(self._name)

    def __fspath__(self) -> str:
        raise _missing(self._name)

    def __str__(self) -> str:
        raise _missing(self._name)


#: 글자 입출력의 인코딩 — 우리가 쓰지 않은 글자(사용자의 파일·다른 프로그램의 출력)도 UTF-8 로 읽는다
TEXT_ENCODING = "utf-8"
DEVICE_PATHS = _NotYet("DEVICE_PATHS")
DEVICE_FD = _NotYet("DEVICE_FD")
TERMINATE = _NotYet("TERMINATE")


def try_lock(fd: int, *, shared: bool) -> None:
    raise _missing("try_lock")


def read_at(fd: int, n: int, offset: int) -> bytes:
    raise _missing("read_at")


def shell_executable(*, bash: bool) -> str | None:
    # 모듈 수준에서 불린다(`jobs.SHELL`) — 던지면 Windows 에서 `agent_cli.jobs` 의 import 가 깨진다. 그래서 자리표시를
    # 돌려준다: 쓰는 순간(참거짓·경로·글자) 오류다. 값을 찾지 못했다는 None 은 돌려주지 않는다 — None 이면 `cmd.exe` 로 돈다.
    return _NotYet("shell_executable")


def system_temp_dirs() -> tuple[str, ...]:
    raise _missing("system_temp_dirs")


def strip_path_alias(s: str) -> str:
    raise _missing("strip_path_alias")


def fold_case(s: str) -> str:
    raise _missing("fold_case")


def stdin_ready(timeout: float) -> bool:
    raise _missing("stdin_ready")


def in_terminal_foreground() -> bool:
    raise _missing("in_terminal_foreground")


def drop_typeahead(fd: int) -> None:
    raise _missing("drop_typeahead")


def on_terminate(handler):
    raise _missing("on_terminate")


def terminate_default() -> None:
    raise _missing("terminate_default")


def thread_signaller():
    raise _missing("thread_signaller")


def die_by_terminate():
    raise _missing("die_by_terminate")


def group_popen_kwargs() -> dict:
    raise _missing("group_popen_kwargs")


def signal_group(pgid: int, *, hard: bool) -> None:
    raise _missing("signal_group")


def group_alive(pgid: int) -> bool:
    raise _missing("group_alive")


def group_size(pgid: int) -> int:
    raise _missing("group_size")


def group_stop_hint(pgid: int) -> str:
    raise _missing("group_stop_hint")


def utf8_stdio() -> None:
    """표준 입출력을 UTF-8 로 — 파일·파이프로 이어진 stdin·stdout·stderr 는 로캘(cp949 등)이라 "⚡"·한글이
    ``UnicodeEncodeError`` 를 낸다. ``reconfigure`` 가 있는 것만(테스트의 캡처 객체에는 없다), ``errors`` 는 그대로."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
