"""POSIX 구현 — 옮겨 오기 전 자리의 문장 그대로다(동작이 같다)."""

from __future__ import annotations

import fcntl
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

#: 글자 입출력의 인코딩 — 사용자의 파일·다른 프로그램의 출력처럼 우리가 쓰지 않은 글자를 읽을 때 넘긴다. POSIX 는
#: None(정하지 않는다 = 로캘의 인코딩 — 옮겨 오기 전과 같다). 우리가 쓴 파일은 이것이 아니라 언제나 UTF-8 이다.
TEXT_ENCODING = None

try:
    import termios
except (
    ImportError
):  # 터미널 제어가 없는 곳(Windows) — 먼저 친 입력을 거르지 않는다(종전 동작)
    termios = None


def try_lock(fd: int, *, shared: bool) -> None:
    """비차단 잠금 — 공유(``shared``) 또는 배타. 다른 프로세스가 쥐고 있으면 ``OSError`` 를 그대로 올린다.
    fd 를 닫으면 풀린다. (옛 자리: ``session/lock.py`` 의 ``fcntl.flock``)"""
    fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)


def read_at(fd: int, n: int, offset: int) -> bytes:
    """``offset`` 부터 ``n`` 바이트까지 읽는다 — 파일 위치를 옮기지 않는다. (옛 자리: ``session/lock.py`` 의 ``os.pread``)"""
    return os.pread(fd, n, offset)


def system_temp_dirs() -> tuple[str, ...]:
    """시스템 임시 디렉터리의 후보 — 있는지 거르고 ``resolve()`` 하는 것은 부르는 쪽이다. (옛 자리:
    ``tools/_confine.py`` 의 ``temp_roots`` 안의 집합)"""
    return (tempfile.gettempdir(), "/tmp", "/var/tmp")


#: 쓰기가 디스크 상태를 바꿀 수 없는 장치 의사파일 (옛 자리: ``tools/_confine.py`` 의 ``_DEVICE_PASS``)
_DEVICE_PATHS = frozenset(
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
_DEVICE_FD = re.compile(r"^/dev/fd/\d+$")

# APFS firmlink: ``/System/Volumes/Data/Users/x`` 와 ``/Users/x`` 는 같은 파일인데
# ``resolve()`` 가 접지 않는다. 떼지 않으면 사전을 그냥 지나간다(실측 확인).
_FIRMLINK_PREFIX = "/System/Volumes/Data"


def strip_path_alias(s: str) -> str:
    """같은 파일의 다른 이름(firmlink 접두)을 뗀다 — 플랫폼을 묻지 않는다(접두가 없으면 그대로). (옛 자리:
    ``tools/_sensitive.py`` 의 ``canonical`` 안)"""
    if s.startswith(_FIRMLINK_PREFIX + "/"):
        return s[len(_FIRMLINK_PREFIX) :]
    return s


def is_link_entry(entry: os.DirEntry) -> bool:
    """걸음의 항목이 다른 자리를 가리키는 링크인가 — POSIX 는 심볼릭 링크. 항목이 이미 가진 정보라 stat 이 더 들지
    않는다."""
    return entry.is_symlink()


def in_use_by_another(exc: BaseException, path: str | os.PathLike) -> bool:
    """``path`` 를 다른 프로그램이 쥐고 있어 열지 못했나(Windows 의 공유 위반) — POSIX 의 잠금은 권고라 그런 실패가
    없다."""
    return False


def identity_compared(resolved: Path) -> bool:
    """민감 경로 사전이 이 경로를 이름이 아니라 정체(볼륨·파일 id)로도 봐야 하는가 — POSIX 는 아니다(같은 파일의
    다른 이름은 ``resolve()`` 와 `strip_path_alias` 가 접는다)."""
    return False


def fold_case(s: str) -> str:
    """경로 비교용 대소문자 접기 — darwin 은 기본 APFS 가 대소문자 무시라 ``~/.SSH/id_rsa`` 가 열린다.
    ``sys.platform`` 은 부를 때 읽는다. (옛 자리: ``tools/_sensitive.py`` 의 ``_fold``)"""
    return s.casefold() if sys.platform == "darwin" else s


def stdin_ready(timeout: float) -> bool:
    """표준입력에 읽을 것이 ``timeout`` 초 안에 오는가. 고를 수 없으면 ``OSError``·``ValueError`` 를 그대로 올린다.
    (옛 자리: ``main.read_terminal_line`` 의 ``select.select``)"""
    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    return bool(ready)


def in_terminal_foreground() -> bool:
    """이 프로세스가 표준입력 터미널의 전경 프로세스 그룹인가 — 친 줄을 읽어도 커널이 세우지 않는가(v10.177.23).

    작업 제어 셸에서 뒤로 보낸 프로세스(`run … &`, ^Z 뒤 `bg`)가 제어 터미널을 읽으면 SIGTTIN 으로 선다 — 그때 친 줄은 셸의
    것이다. 판정은 읽기 직전마다 다시 묻는다: `fg` 로 올라오면 다음 읽기부터 읽는다. 작업 제어가 없는 플랫폼(Windows —
    `os.tcgetpgrp` 없음)과 묻지 못하는 표준입력(제어 터미널이 아닌 tty 등 — SIGTTIN 이 나지 않는다)은 전경으로 본다.
    (옛 자리: ``main.in_terminal_foreground``)"""
    tcgetpgrp = getattr(os, "tcgetpgrp", None)
    if tcgetpgrp is None:
        return True
    try:
        return tcgetpgrp(sys.stdin.fileno()) == os.getpgrp()
    except (OSError, ValueError):
        return True


def drop_typeahead(fd: int) -> None:
    """터미널 ``fd`` 에 먼저 친 입력을 버린다 — 터미널 제어(``termios``)가 없으면 아무것도 하지 않는다. 읽기·비우기의
    ``OSError``·``ValueError`` 는 그대로 올린다. (옛 자리: ``render/base.py`` ``Renderer._drop_typeahead``)"""
    if termios is None:
        return
    while select.select([fd], [], [], 0)[0]:
        if not os.read(fd, 65536):
            break
    termios.tcflush(fd, termios.TCIFLUSH)


#: 끝내라는 신호 (옛 자리: ``terminate.py`` 의 ``signal.SIGTERM``)
TERMINATE = signal.SIGTERM


def on_terminate(handler):
    """끝내라는 신호의 처리기를 건다 — 이전 처리기를 돌려준다. (옛 자리: ``terminate.py`` 의 ``signal.signal``)"""
    return signal.signal(signal.SIGTERM, handler)


def terminate_default() -> None:
    """끝내라는 신호를 기본 동작(즉시 죽음)으로 되돌린다. (옛 자리: ``terminate.py`` 의 ``signal.SIG_DFL``)"""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)


def thread_signaller():
    """스레드 하나에 신호를 보내는 함수(``(스레드 id, 신호)``) — 없는 플랫폼이면 None. 부를 때 찾는다.
    (옛 자리: ``terminate.py`` 의 ``hasattr(signal, "pthread_kill")``·``signal.pthread_kill``)"""
    return getattr(signal, "pthread_kill", None)


def die_by_terminate():
    """기본 동작으로 되돌린 뒤 자기에게 끝내라는 신호 — 부모는 신호 15 로 본다. 신호가 막혀 있던 드문 경우는
    ``SystemExit(143)``. (옛 자리: ``terminate.py`` 의 ``SigTerm.die``)"""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTERM)
    raise SystemExit(128 + signal.SIGTERM)  # 신호가 막혀 있던 드문 경우의 대비


def group_popen_kwargs() -> dict:
    """명령을 자기 프로세스 묶음으로 띄우는 ``Popen`` 인자. (옛 자리: ``jobs.py``·``tools/shell.py``·``hooks/shell.py`` 의
    ``start_new_session=True``)"""
    return {"start_new_session": True}


def signal_group(pgid: int, *, hard: bool) -> None:
    """묶음 전체에 끝내라는 신호 — ``hard`` 면 강제. ``ProcessLookupError``·``PermissionError`` 는 그대로 올린다.
    (옛 자리: ``jobs.py`` ``ProcHandle``·``GroupHandle`` 과 ``tools/shell.py`` ``stop_group`` 의 ``os.killpg``)"""
    os.killpg(pgid, signal.SIGKILL if hard else signal.SIGTERM)


def group_alive(pgid: int) -> bool:
    """프로세스 그룹에 살아 있는 프로세스가 있는가 — 신호 0 (보내지 않고 확인만). (옛 자리: ``jobs.group_alive``)"""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # 있다 — 다른 사용자 것이라 신호는 못 보낸다
    return True


def group_size(pgid: int) -> int:
    """그룹의 프로세스 수 — 넘겨받을 때 결과 한 줄에 적는다(`ps`, 실패하면 1). (옛 자리: ``jobs.group_size``)"""
    try:
        out = subprocess.run(
            ["ps", "-A", "-o", "pgid="],
            capture_output=True,
            text=True,
            encoding=TEXT_ENCODING,
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return 1
    n = sum(1 for ln in out.split() if ln.strip() == str(pgid))
    return max(n, 1)


def group_stop_hint(pgid: int) -> str:
    """모델이 그 묶음을 멈추는 명령 — ``--`` 는 음수를 신호 번호로 읽지 않게 하는 표기다. (옛 자리: ``jobs.py``
    ``ProcHandle.stop_hint``·``GroupHandle.stop_hint``)"""
    return f"`kill -- -{pgid}`"


def utf8_stdio() -> None:
    """표준 입출력을 UTF-8 로 — POSIX 는 아무것도 하지 않는다(로캘을 그대로 쓴다)."""


def replace(src: str | os.PathLike, dst: str | os.PathLike) -> None:
    """``src`` 를 ``dst`` 위에 바꿔 넣는다 — 한 번, 실패하면 그 예외를 그대로. (옛 자리: 부르던 곳마다의 ``os.replace``)"""
    os.replace(src, dst)


def bash_path() -> str | None:
    """명령을 돌릴 bash — PATH 의 bash, 없으면 None(기본 셸 ``/bin/sh`` 로 돈다). (옛 자리: ``shell_executable(bash=True)``,
    그 전에는 ``jobs.py`` 의 ``SHELL`` 식)"""
    return shutil.which("bash")


def shell_args(command: str, shell: str | None) -> tuple[str | list[str], dict]:
    """명령 하나를 셸로 띄울 인자 한 벌 — ``subprocess.Popen``/``run`` 의 첫 인자와 ``shell``·``executable`` 키워드.
    ``shell`` 은 띄울 셸의 경로, None 이면 기본 셸 ``/bin/sh``. (옛 자리: 일곱 곳의 ``shell=True, executable=…``)"""
    return command, {"shell": True, "executable": shell}


def startup_problem() -> str | None:
    """시작할 수 없는 까닭 한 문장 — POSIX 는 없다(None)."""
    return None


def native_path(path: str) -> str:
    """Git Bash 모양의 경로를 이 OS 의 경로로 — POSIX 는 적힌 그대로다(셸과 Python 이 같은 경로를 본다)."""
    return path


def is_device(written: str, resolved: Path) -> bool:
    """쓰기가 디스크 상태를 바꿀 수 없는 장치 의사파일인가 — 적힌 글자·``~`` 를 푼 글자·풀린 결과 중 하나라도.
    ``/dev/stdin`` 류는 심볼릭 링크라 ``resolve()`` 가 ``/dev/fd/0`` 로 푼다. (옛 자리: ``tools/_confine.py`` 의
    ``_device_pass``)"""
    for cand in (written, str(Path(written).expanduser()), str(resolved)):
        if cand in _DEVICE_PATHS or _DEVICE_FD.match(cand):
            return True
    return False


def track_group(proc: subprocess.Popen) -> None:
    """띄운 직후의 명령을 묶음 장부에 넣는다 — POSIX 는 할 일이 없다(묶음은 ``start_new_session`` 이 만든 프로세스
    그룹이고 pgid 는 리더의 pid 다)."""


def unblock_socket_read(sock: socket.socket) -> None:
    """다른 스레드가 이 소켓의 읽기에 막혀 있을 때 그것을 푼다 — 양방향을 끊으면 막힌 ``recv`` 가 빈 읽기로 돌아온다.
    소켓 객체는 닫지 않는다(닫기는 부르는 쪽의 몫)."""
    sock.shutdown(socket.SHUT_RDWR)


def prepare_listener(sock: socket.socket) -> None:
    """듣는 소켓의 바인드 옵션 — ``SO_REUSEADDR``: 재시작이 TIME_WAIT 에 남은 제 포트를 다시 잡는다(누가 듣고 있는
    포트는 OS 가 거절한다). (옛 자리: ``web/server.py`` 의 ``pick_port``·``bind_listener`` 의 ``setsockopt``)"""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def file_name_problem(name: str) -> str | None:
    """이 OS 에서 파일 이름 한 조각으로 쓸 수 없는 까닭, 쓸 수 있으면 None — POSIX 는 없다(``/``·``.``·``..`` 는
    부르는 쪽이 거른다)."""
    return None


def remove_tree(path: str | os.PathLike) -> None:
    """폴더를 통째로 지운다. (옛 자리: ``web/server.py`` 의 작업 폴더 지우기의 ``shutil.rmtree``)"""
    shutil.rmtree(path)


def shell_line() -> str:
    """시스템 프롬프트 Environment 절의 Shell 줄(bash 가 명령을 돌릴 때) — POSIX 의 bash 는 설명이 필요 없다."""
    return "- Shell: bash (`shell` runs commands through it)"


def is_link(path: str | os.PathLike) -> bool:
    """``path`` 자신이 다른 자리를 가리키는 링크인가(가리키는 곳은 보지 않는다 — 깨진 링크도 참). POSIX 는 심볼릭 링크."""
    return os.path.islink(path)


def remove_file(path: str | os.PathLike) -> None:
    """파일 하나나 링크를 지운다(폴더는 `remove_tree`) — 링크면 링크만. POSIX 는 이름 그대로 지운다."""
    os.unlink(path)


def is_switch_word(word: str) -> bool:
    """셸 명령의 낱말이 경로가 아니라 프로그램의 스위치인가 — POSIX 에는 그런 표기가 없다(``//F`` 는 ``/F`` 라는 경로)."""
    return False


def decode_output(data: bytes) -> str:
    """다른 프로그램이 낸 바이트(셸 출력·작업 로그·훅·monitor) → 글 — POSIX 는 UTF-8, 아닌 바이트는 대체 문자. (옛 자리:
    그 자리마다의 ``data.decode("utf-8", errors="replace")``)"""
    return data.decode("utf-8", errors="replace")


def text_split(data: bytes) -> tuple[int, int | None]:
    """다른 프로그램이 낸 바이트가 글인가 — ``(글로 끝난 길이, 처음으로 글이 아닌 바이트의 위치 | None)``. 끝의 덜 끝난
    여러 바이트 글자(뒤 바이트가 아직 안 옴)는 글이 아닌 것이 아니라 길이에서만 빠진다. 규칙은 `decode_output` 과 같다 —
    POSIX 는 UTF-8."""
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.reason == "unexpected end of data" and e.end == len(data):
            return e.start, None
        return e.start, e.start
    return len(data), None
