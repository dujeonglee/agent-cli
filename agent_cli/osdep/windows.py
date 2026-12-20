"""Windows 구현 — 글자 입출력의 인코딩(`TEXT_ENCODING`)·표준 입출력(`utf8_stdio`),
파일 잠금(`try_lock`)·위치 읽기(`read_at`)·바꿔 넣기(`replace`), 명령을 돌리는 셸(`bash_path`·`shell_args`·
`startup_problem`), 경로 정책의 OS 값(`system_temp_dirs`·`is_device`·`strip_path_alias`·`fold_case`)과
Git Bash 모양 경로의 번역(`native_path`)·스위치 낱말(`is_switch_word`), 다른 프로그램의 출력 풀기(`decode_output`), 터미널 입력(`stdin_ready`·`in_terminal_foreground`·
`drop_typeahead`), 프로세스 묶음(`group_popen_kwargs`·`track_group`·`signal_group`·`group_alive`·`group_size`·
`group_stop_hint` — Job Object), 끝내라는 신호(`TERMINATE`·`on_terminate`·`terminate_default`·`thread_signaller`·
`die_by_terminate` — Ctrl+Break, ``SIGBREAK``), 막힌 소켓 읽기 풀기(`unblock_socket_read`), 듣는 소켓·파일 이름·폴더
지우기(`prepare_listener`·`file_name_problem`·`remove_tree`).

이름은 `posix` 와 같고 함수의 인자 모양도 같다(`tests/test_osdep_parity.py` 가 지킨다). POSIX 전용 모듈(``fcntl``·
``termios`` 등)은 import 하지 않는다.
"""

from __future__ import annotations

import _thread
import codecs
import ctypes
import functools
import msvcrt
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

#: 글자 입출력의 인코딩 — 우리가 쓰지 않은 글자(사용자의 파일·다른 프로그램의 출력)도 UTF-8 로 읽는다
TEXT_ENCODING = "utf-8"
#: 쓰기가 디스크 상태를 바꿀 수 없는 장치 — Git Bash 의 ``/dev/*`` 이름(POSIX 와 같은 글자)과, 파일 도구가 받은
#: ``/dev/null`` 을 `native_path` 가 푼 Windows 의 이름 ``\\.\NUL``(cygpath 의 답). 맨 ``NUL`` 은 넣지 않는다 —
#: Git Bash 의 ``> NUL`` 은 ``NUL`` 이라는 파일을 만든다(실측).
_DEVICE_PATHS = frozenset(
    {
        r"\\.\NUL",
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
_DEVICE_FD = re.compile(r"^/dev/fd/\d+$")
#: 끝내라는 신호 — Ctrl+Break(``CTRL_BREAK_EVENT``). 콘솔의 Ctrl+Break 와, 이 프로세스를 새 프로세스 그룹으로 띄운
#: 부모가 보내는 ``os.kill(pid, signal.CTRL_BREAK_EVENT)`` 가 닿는다. 밖의 ``taskkill /F`` 는 처리기 없이 즉사다.
TERMINATE = signal.SIGBREAK


class _OVERLAPPED(ctypes.Structure):
    # Internal·InternalHigh 는 ULONG_PTR(포인터 폭), Offset·OffsetHigh 는 Pointer 와 겹치는 공용체의 앞 8바이트
    _fields_ = (
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    )


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_LockFileEx = _kernel32.LockFileEx
_LockFileEx.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_OVERLAPPED),
)
_LockFileEx.restype = wintypes.BOOL
_FlushConsoleInputBuffer = _kernel32.FlushConsoleInputBuffer
_FlushConsoleInputBuffer.argtypes = (wintypes.HANDLE,)
_FlushConsoleInputBuffer.restype = wintypes.BOOL


# ── 프로세스 묶음 = Job Object ─────────────────────────────────────────
class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = (
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    )


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = (
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    )


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = (
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    )


class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = (
        ("TotalUserTime", ctypes.c_longlong),
        ("TotalKernelTime", ctypes.c_longlong),
        ("ThisPeriodTotalUserTime", ctypes.c_longlong),
        ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    )


#: 멈추는 법 문구에 적을 pid 의 상한 — 넘으면 앞의 것만 적는다
_PID_LIST_MAX = 256


class _JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
    _fields_ = (
        ("NumberOfAssignedProcesses", wintypes.DWORD),
        ("NumberOfProcessIdsInList", wintypes.DWORD),
        ("ProcessIdList", ctypes.c_size_t * _PID_LIST_MAX),  # ULONG_PTR
    )


_JobObjectBasicAccountingInformation = 1
_JobObjectBasicProcessIdList = 3
_JobObjectExtendedLimitInformation = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

_CreateJobObjectW = _kernel32.CreateJobObjectW
_CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
_CreateJobObjectW.restype = wintypes.HANDLE
_SetInformationJobObject = _kernel32.SetInformationJobObject
_SetInformationJobObject.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
)
_SetInformationJobObject.restype = wintypes.BOOL
_QueryInformationJobObject = _kernel32.QueryInformationJobObject
_QueryInformationJobObject.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
_QueryInformationJobObject.restype = wintypes.BOOL
_AssignProcessToJobObject = _kernel32.AssignProcessToJobObject
_AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
_AssignProcessToJobObject.restype = wintypes.BOOL
_TerminateJobObject = _kernel32.TerminateJobObject
_TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
_TerminateJobObject.restype = wintypes.BOOL
_CloseHandle = _kernel32.CloseHandle
_CloseHandle.argtypes = (wintypes.HANDLE,)
_CloseHandle.restype = wintypes.BOOL

_LOCKFILE_FAIL_IMMEDIATELY = 0x1
_LOCKFILE_EXCLUSIVE_LOCK = 0x2
#: 잠그는 1바이트의 자리 — 파일 내용 밖. Windows 의 잠금은 잠근 구간을 다른 핸들이 읽지 못하게 한다(POSIX 의 flock
#: 은 읽기를 막지 않는다). 잠금 파일의 앞부분에는 쥔 프로세스의 pid 가 있고 거절당한 쪽이 그것을 읽는다
#: (``session/lock.py`` 의 ``_read_pid``) — 그래서 내용이 닿지 않는 1 GiB 자리를 잠근다(파일 끝 너머를 잠그는 것은
#: 오류가 아니다. SQLite 가 같은 까닭으로 같은 자리를 잠근다).
_LOCK_OFFSET = 0x40000000


def try_lock(fd: int, *, shared: bool) -> None:
    """비차단 잠금 — 공유(``shared``) 또는 배타. 다른 핸들이 쥐고 있으면 ``OSError`` 를 올린다(POSIX 와 같은 종류 —
    부르는 쪽은 ``OSError`` 를 잡는다). 핸들을 닫으면 풀린다."""
    flags = _LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else _LOCKFILE_EXCLUSIVE_LOCK)
    ov = _OVERLAPPED(Offset=_LOCK_OFFSET & 0xFFFFFFFF, OffsetHigh=_LOCK_OFFSET >> 32)
    if not _LockFileEx(msvcrt.get_osfhandle(fd), flags, 0, 1, 0, ctypes.byref(ov)):
        raise ctypes.WinError(ctypes.get_last_error())


def read_at(fd: int, n: int, offset: int) -> bytes:
    """``offset`` 부터 ``n`` 바이트까지 읽는다 — Windows 에는 ``os.pread`` 가 없어 위치를 옮겨 읽고 되돌린다(그 fd 를
    다른 스레드가 함께 쓰지 않는 자리에서만 부른다)."""
    here = os.lseek(fd, 0, os.SEEK_CUR)
    os.lseek(fd, offset, os.SEEK_SET)
    try:
        return os.read(fd, n)
    finally:
        os.lseek(fd, here, os.SEEK_SET)


def system_temp_dirs() -> tuple[str, ...]:
    """시스템 임시 디렉터리의 후보 — ``%TEMP%``(Git Bash 의 ``/tmp`` 도 이 자리다)."""
    return (tempfile.gettempdir(),)


def strip_path_alias(s: str) -> str:
    """같은 파일의 다른 이름을 뗀다 — Windows 에는 뗄 접두가 없다(짧은 이름은 ``resolve()`` 가 긴 이름으로 푼다)."""
    return s


def is_link_entry(entry: os.DirEntry) -> bool:
    """걸음의 항목이 다른 자리를 가리키는 링크인가 — 재분석 지점(심볼릭 링크·정션·마운트 지점). ``scandir`` 가 이미 가진
    속성이라 stat 이 더 들지 않고, ``DirEntry.is_junction`` 이 없는 3.10·3.11 에서도 정션을 본다. 속성을 못 읽으면
    링크로 친다(부르는 쪽이 사전 판정을 한 번 더 할 뿐이다)."""
    try:
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
    except OSError:
        return True
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


#: 다른 프로그램이 파일을 쥐고 있어 열지 못한 Windows 오류 — 공유 위반(32)·잠금(33)
_IN_USE_ERRORS = frozenset({32, 33})
_CreateFileW = _kernel32.CreateFileW
_CreateFileW.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
)
_CreateFileW.restype = wintypes.HANDLE
_INVALID_HANDLE = wintypes.HANDLE(-1).value
#: 들여다보기 열기 — 읽기·쓰기 권한(어느 쪽으로 막혔든 공유 위반이 나게), 공유는 전부 허용(우리 쪽이 막지 않게),
#: 있는 것만(OPEN_EXISTING), 폴더도 열리게(FILE_FLAG_BACKUP_SEMANTICS)
_PROBE_ACCESS = 0x80000000 | 0x40000000
_PROBE_SHARE = 0x1 | 0x2 | 0x4
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000


def in_use_by_another(exc: BaseException, path: str | os.PathLike) -> bool:
    """``path`` 를 열다 난 ``exc`` 가 "다른 프로그램이 그 파일을 쥐고 있어서" 인가. Python 의 ``open`` 은 C 런타임을
    거쳐 공유 위반도 ``PermissionError``(Errno 13, ``winerror`` 없음)로 올린다 — 예외만으로는 접근 거부(권한·읽기
    전용)와 가를 수 없다(VM 실측). 그래서 ``PermissionError`` 일 때만 그 경로를 Win32 로 한 번 열어 보아 오류가
    32(공유 위반)·33(잠금)이면 참. 열리면 곧 닫는다. 접근 거부(5)·없음(2)은 거짓."""
    if not isinstance(exc, PermissionError):
        return False
    handle = _CreateFileW(
        os.fspath(path),
        _PROBE_ACCESS,
        _PROBE_SHARE,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle != _INVALID_HANDLE:
        _CloseHandle(handle)
        return False
    return ctypes.get_last_error() in _IN_USE_ERRORS


def identity_compared(resolved: Path) -> bool:
    """민감 경로 사전이 이 경로를 이름이 아니라 정체(볼륨·파일 id)로도 봐야 하는가 — ``\\\\`` 로 시작하는 경로(UNC·
    ``\\\\?\\``). ``resolve()`` 는 ``\\\\?\\C:\\…`` 의 접두를 남기고 자기 자신의 공유(``\\\\localhost\\C$\\…``·
    NIC IP·``net use`` 드라이브)를 ``C:\\`` 로 접지 않아, 이름으로는 같은 파일인지 알 수 없다."""
    return str(resolved).startswith("\\\\")


def fold_case(s: str) -> str:
    """경로 비교용으로 접는다 — NTFS 는 대소문자를 가리지 않으므로 접고, 구분자 ``\\`` 도 ``/`` 로 접는다(민감 경로
    비교가 디렉터리 경계를 ``/`` 로 본다)."""
    return s.casefold().replace("\\", "/")


#: 키가 눌렸는가를 다시 묻는 간격(초)
_KEY_POLL_S = 0.05


def stdin_ready(timeout: float) -> bool:
    """콘솔에 키가 ``timeout`` 초 안에 눌리는가. 콘솔에는 "한 줄이 다 찼는가" 를 묻는 길이 없다 — 키가 하나라도
    눌리면 참이고, 줄은 이어지는 ``readline`` 이 콘솔의 줄 입력(에코·편집·IME·이력)으로 모은다. 그래서 첫 키부터
    Enter 까지 읽기가 걸린다(POSIX 는 줄이 다 찼을 때 참이라 걸리지 않는다). 부르는 쪽이 표준입력이 터미널일 때만
    부른다 — 파이프·ConPTY 없는 mintty 는 묻지 않는다."""
    deadline = time.monotonic() + timeout
    while not msvcrt.kbhit():
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(_KEY_POLL_S, left))
    return True


def in_terminal_foreground() -> bool:
    """이 프로세스가 터미널의 전경인가 — Windows 에는 작업 제어가 없어 언제나 그렇다고 본다(POSIX 의 SIGTTIN 판정이
    없다)."""
    return True


def drop_typeahead(fd: int) -> None:
    """콘솔 ``fd`` 에 먼저 친 입력을 버린다 — 콘솔 입력 버퍼를 비운다. 콘솔이 아니면 ``OSError``."""
    if not _FlushConsoleInputBuffer(msvcrt.get_osfhandle(fd)):
        raise ctypes.WinError(ctypes.get_last_error())


def on_terminate(handler):
    """끝내라는 신호(Ctrl+Break)의 처리기를 건다 — 이전 처리기를 돌려준다. 처리기는 메인 스레드가 바이트코드로 돌아올
    때 돈다(Windows 는 막힌 시스템 호출을 깨우지 않는다 — 기다림을 짧게 쪼갠 자리에서 늦지 않는다)."""
    return signal.signal(signal.SIGBREAK, handler)


def terminate_default() -> None:
    """끝내라는 신호를 기본 동작(즉시 죽음)으로 되돌린다."""
    signal.signal(signal.SIGBREAK, signal.SIG_DFL)


def thread_signaller():
    """메인 스레드에 신호를 보내는 함수(``(스레드 id, 신호)``) — Windows 는 ``pthread_kill`` 이 없어
    ``_thread.interrupt_main`` 으로 메인 스레드에서 그 신호의 처리기를 돌린다(겨누는 스레드는 언제나 메인이다). 막힌
    C 대기는 깨우지 못한다."""

    def signal_main(thread_id: int, signum: int) -> None:
        _thread.interrupt_main(signum)

    return signal_main


def die_by_terminate():
    """기본 동작으로 되돌린 뒤 끝낸다 — 부모는 Ctrl+Break 의 기본 동작으로 죽었을 때와 같은 종료 코드
    ``0xC000013A`` 를 본다. 그 값을 부호 있는 모양으로 넘긴다(큰 양수는 ``0xffffffff`` 가 된다). 자기에게 신호를 다시
    보내지 않는 것은 Ctrl+Break 가 프로세스 그룹 단위라 같은 그룹의 다른 프로세스까지 닿기 때문이다."""
    signal.signal(signal.SIGBREAK, signal.SIG_DFL)
    raise SystemExit(-1073741510)  # 0xC000013A - 2**32


#: 묶음의 장부 — 리더의 pid → Job 핸들. 셸·작업·훅의 스레드가 함께 만진다 — 장부의 핸들은 잠금 안에서만 쓴다(꺼내
#: 잠금 밖에서 쓰면 그 사이 다른 스레드가 닫고 같은 핸들 값이 새 Job 에 쓰여 남의 묶음을 건드릴 수 있다). 살아 있는
#: 프로세스가 없는 Job 은 `track_group`·`group_alive` 가 핸들을 닫고 지운다.
_GROUPS: dict[int, int] = {}
_GROUPS_LOCK = threading.Lock()


def _active(job: int) -> int:
    """Job 에 살아 있는 프로세스 수 — 묻지 못하면 0."""
    info = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    if not _QueryInformationJobObject(
        job,
        _JobObjectBasicAccountingInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
        None,
    ):
        return 0
    return info.ActiveProcesses


def _pids(job: int) -> list[int]:
    """Job 에 지금 든 프로세스의 pid — 묻지 못하면 빈 목록(넘치면 앞의 `_PID_LIST_MAX` 개)."""
    info = _JOBOBJECT_BASIC_PROCESS_ID_LIST()
    _QueryInformationJobObject(
        job, _JobObjectBasicProcessIdList, ctypes.byref(info), ctypes.sizeof(info), None
    )  # 넘치면 실패(ERROR_MORE_DATA)를 돌려주되 담을 수 있는 만큼은 채운다
    n = min(info.NumberOfProcessIdsInList, _PID_LIST_MAX)
    return [int(info.ProcessIdList[i]) for i in range(n)]


def group_popen_kwargs() -> dict:
    """명령을 자기 프로세스 묶음으로 띄우는 ``Popen`` 인자 — 새 콘솔 프로세스 그룹. 끝내는 데는 쓰지 않는다(묶음은
    `track_group` 의 Job 이다). 새 그룹은 콘솔의 Ctrl+C 를 받지 않아, Ctrl+C 가 셸 명령에 바로 닿지 않고 agent-cli 의
    정지로만 간다 — POSIX 의 새 세션과 같은 성질."""
    return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}


def track_group(proc: subprocess.Popen) -> None:
    """띄운 직후의 명령을 Job 에 넣는다 — 그 명령이 띄우는 자식·손자도 같은 Job 에 든다. Job 은 마지막 핸들이 닫히면
    든 프로세스를 모두 끝낸다(``KILL_ON_JOB_CLOSE``) — agent-cli 가 어떻게 끝나든 띄운 명령도 끝난다. 넣지 못하면
    묶음 밖에서 도는 프로세스를 남기지 않게 그 명령을 끝내고(파이프를 닫고 거둔다) ``OSError`` 를 올린다."""
    job = _CreateJobObjectW(None, None)
    ok = bool(job)
    if ok:
        limits = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        # ``Popen._handle`` 은 Windows 에서 그 프로세스의 핸들이다(``subprocess`` 가 닫지 않고 들고 있다)
        ok = bool(
            _SetInformationJobObject(
                job,
                _JobObjectExtendedLimitInformation,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
            )
            and _AssignProcessToJobObject(job, int(proc._handle))
        )
    if not ok:
        err = ctypes.get_last_error()
        if job:
            _CloseHandle(job)
        proc.kill()
        proc.communicate()
        raise ctypes.WinError(err)
    with _GROUPS_LOCK:
        for pid, old in list(_GROUPS.items()):
            if pid == proc.pid or not _active(old):
                _CloseHandle(old)
                del _GROUPS[pid]
        _GROUPS[proc.pid] = job


def signal_group(pgid: int, *, hard: bool) -> None:
    """묶음을 끝낸다 — Windows 에는 부드러운 단계가 없어 ``hard`` 와 무관하게 곧바로 Job 전체를 끝낸다(CTRL_BREAK 는
    받는 쪽에 따라 즉사하거나 닿지 않아 믿을 수 없었다 — VM 실측). 장부에 없으면 ``ProcessLookupError``(POSIX 의
    없는 그룹과 같은 뜻)."""
    with _GROUPS_LOCK:
        job = _GROUPS.get(pgid)
        if job is None:
            raise ProcessLookupError(pgid)
        if not _TerminateJobObject(job, 1):
            raise ctypes.WinError(ctypes.get_last_error())


def group_alive(pgid: int) -> bool:
    """묶음(Job)에 살아 있는 프로세스가 있는가 — 없으면 핸들을 닫고 장부에서 지운다(그 뒤의 `signal_group` 은
    ``ProcessLookupError``)."""
    with _GROUPS_LOCK:
        job = _GROUPS.get(pgid)
        if job is None:
            return False
        if _active(job):
            return True
        _CloseHandle(job)
        del _GROUPS[pgid]
    return False


def group_size(pgid: int) -> int:
    """묶음의 프로세스 수(최소 1)."""
    with _GROUPS_LOCK:
        job = _GROUPS.get(pgid)
        n = _active(job) if job is not None else 0
    return max(n, 1)


def group_stop_hint(pgid: int) -> str:
    """모델이 그 묶음을 멈추는 명령 — Job 에 지금 든 프로세스 전부. ``//`` 는 Git Bash 가 ``/F`` 를 경로로 바꾸지
    않게 하는 표기다. 장부에 없거나 비었으면 리더의 pid 하나."""
    with _GROUPS_LOCK:
        job = _GROUPS.get(pgid)
        pids = _pids(job) if job is not None else []
    targets = " ".join(f"//PID {p}" for p in (pids or [pgid]))
    return f"`taskkill //F {targets}`"


def utf8_stdio() -> None:
    """표준 입출력을 UTF-8 로 — 파일·파이프로 이어진 stdin·stdout·stderr 는 로캘(cp949 등)이라 "⚡"·한글이
    ``UnicodeEncodeError`` 를 낸다. ``reconfigure`` 가 있는 것만(테스트의 캡처 객체에는 없다), ``errors`` 는 그대로."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


#: 바꿔 넣기를 다시 해 보는 횟수와 간격(초) — 같은 파일을 동시에 덮는 다른 스레드·프로세스가 있으면 Windows 는
#: ``PermissionError``(Access is denied)를 낸다(POSIX 는 그냥 덮는다). 그 찰나가 지나가기를 짧게 기다린다.
_REPLACE_TRIES = 20
_REPLACE_WAIT = 0.02


def replace(src: str | os.PathLike, dst: str | os.PathLike) -> None:
    """``src`` 를 ``dst`` 위에 바꿔 넣는다 — ``PermissionError`` 면 짧게 기다렸다 다시, 끝까지 안 되면 그 예외를
    그대로. 다른 예외는 다시 하지 않는다."""
    for _ in range(_REPLACE_TRIES - 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(_REPLACE_WAIT)
    os.replace(src, dst)


def _bash_candidates():
    """bash 를 찾는 자리, 고르는 순서대로 — PATH 의 ``bash`` 는 믿지 않는다(``System32\\bash.exe`` 는 WSL 이다)."""
    env = os.environ.get("AGENT_CLI_BASH")
    if env:
        yield env
    for root, rest in (
        ("ProgramFiles", ("Git", "bin", "bash.exe")),
        ("ProgramFiles(x86)", ("Git", "bin", "bash.exe")),
        ("LocalAppData", ("Programs", "Git", "bin", "bash.exe")),
    ):
        base = os.environ.get(root)
        if base:
            yield os.path.join(base, *rest)
    git = shutil.which("git")  # <설치 자리>\cmd\git.exe → <설치 자리>\bin\bash.exe
    if git:
        yield os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe")


@functools.cache
def _found_bash() -> str | None:
    return next((p for p in _bash_candidates() if os.path.isfile(p)), None)


def bash_path() -> str | None:
    """명령을 돌릴 Git Bash. 못 찾으면 기본 설치 자리를 돌려준다 — None 이면 ``cmd.exe`` 로 조용히 돌기 때문이고, 없는
    자리라 띄우는 순간 ``FileNotFoundError`` 가 난다(시작할 때 :func:`startup_problem` 이 먼저 알린다)."""
    found = _found_bash()
    if found:
        return found
    return os.path.join(
        os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe"
    )


def shell_args(command: str, shell: str | None) -> tuple[str | list[str], dict]:
    """명령 하나를 셸로 띄울 인자 한 벌 — Windows 의 ``shell=True`` 는 ``<셸> /c "명령"`` 을 만들어 bash 가 ``/c`` 를
    스크립트 이름으로 받는다. 그래서 ``[bash, "-c", 명령]`` 을 ``shell=False`` 로 띄운다. ``shell`` 이 None(기본 셸)이어도
    bash 다 — ``cmd.exe`` 로는 돌지 않는다."""
    return [shell or bash_path(), "-c", command], {"shell": False, "executable": None}


def startup_problem() -> str | None:
    """시작할 수 없는 까닭 한 문장 — Git Bash 를 찾지 못했을 때."""
    if _found_bash():
        return None
    return (
        "agent-cli runs commands through Git Bash and could not find it: install Git for Windows, "
        "or set AGENT_CLI_BASH to the full path of bash.exe."
    )


def decode_output(data: bytes) -> str:
    """다른 프로그램이 낸 바이트(셸 출력·작업 로그·훅·monitor) → 글 — 줄마다 UTF-8 로 먼저 풀고, UTF-8 로 올바르지 않은
    줄만 OS 의 OEM 코드 페이지로(그래도 안 되는 바이트는 대체 문자). Git Bash 의 msys 도구는 UTF-8 을, Windows 프로그램
    (``tasklist``·``ipconfig``)과 환경 변수 없는 자식 Python 은 그 코드 페이지를 낸다 — 콘솔이 있든 없든(3-9 VM 실측). 줄 끝
    ``\\n`` 은 cp949 의 둘째 바이트에도 UTF-8 의 여러 바이트 글자 안에도 나오지 않아 바이트에서 나눠도 글자가 갈리지 않는다."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    return "\n".join(_decode_line(line) for line in data.split(b"\n"))


def _decode_line(line: bytes) -> str:
    text = _line_text(line)
    return text if text is not None else line.decode(_oem_codec(), errors="replace")


def _line_text(line: bytes) -> str | None:
    """한 줄을 글로 — UTF-8, 아니면 OEM 코드 페이지(둘 다 strict). 어느 쪽으로도 안 풀리면 None. `decode_output` 과
    `text_split` 이 같은 규칙을 쓰는 한 자리."""
    try:
        return line.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return line.decode(_oem_codec())
    except UnicodeDecodeError:
        return None


#: 끝에서 뒤 바이트가 아직 안 와 덜 끝난 여러 바이트 글자의 오류 사유 — UTF-8 과 CJK 코드 페이지
_INCOMPLETE = ("unexpected end of data", "incomplete multibyte sequence")


def text_split(data: bytes) -> tuple[int, int | None]:
    """다른 프로그램이 낸 바이트가 글인가 — ``(글로 끝난 길이, 처음으로 글이 아닌 바이트의 위치 | None)``. 규칙은
    `decode_output` 과 같다 — 줄마다 UTF-8, 아니면 OEM 코드 페이지(`_line_text`). 마지막 줄 끝의 덜 끝난 여러 바이트
    글자(UTF-8 이든 코드 페이지든)는 글이 아닌 것이 아니라 길이에서만 빠진다. 위치는 그 줄에서 처음으로 UTF-8 이 아닌
    바이트."""
    try:
        data.decode("utf-8")
        return len(data), None
    except UnicodeDecodeError:
        pass
    lines = data.split(b"\n")
    pos = 0
    for i, line in enumerate(lines):
        if i == len(lines) - 1:
            # UTF-8 먼저 — 끝의 덜 끝난 UTF-8 글자만 빼면 올바른 UTF-8 이면 코드 페이지를 묻기 전에 꼬리다. 묻고 나면
            # 갈린 한글의 앞 두 바이트가 cp949 한자로 풀려(EA B0 → 媛) 삼켜졌다(3-9d VM: 22,344 경우 중 4,992).
            try:
                line.decode("utf-8")
            except UnicodeDecodeError as e:
                if e.reason == "unexpected end of data" and e.end == len(line):
                    return pos + e.start, None
        if _line_text(line) is not None:
            pos += len(line) + 1
            continue
        errors = []
        for codec in ("utf-8", _oem_codec()):
            try:
                line.decode(codec)
            except UnicodeDecodeError as e:
                errors.append(e)
        if i == len(lines) - 1:
            for err in errors:
                # 끝의 덜 끝난 글자이고 그 앞까지가 글이면 꼬리일 뿐이다
                if (
                    err.reason in _INCOMPLETE
                    and err.end == len(line)
                    and _line_text(line[: err.start]) is not None
                ):
                    return pos + err.start, None
        bad = pos + errors[0].start
        return bad, bad
    return len(data), None


@functools.cache
def _oem_codec() -> str:
    """OEM 코드 페이지의 코덱 이름(``cp949`` 등) — Python 에 그 코덱이 없으면 UTF-8(대체 문자로 끝난다)."""
    name = f"cp{_kernel32.GetOEMCP()}"
    try:
        codecs.lookup(name)
    except LookupError:
        return "utf-8"
    return name


#: Git Bash 모양 경로의 번역에 쓸 마운트 뿌리를 그 bash 에게 묻는 시간 상한(초)
_CYGPATH_TIMEOUT_S = 10.0
#: ``/<드라이브 한 글자>`` 또는 ``/<글자>/…`` — Git Bash 의 드라이브 마운트(``C: on /c``)
_DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")


@functools.cache
def _mount_roots() -> tuple[tuple[str, str], ...] | None:
    """Git Bash 의 마운트 뿌리와 ``/dev/null`` 의 자리 ``(접두, Windows 경로)`` — 긴 접두가 먼저. 그 bash 의 ``cygpath -w`` 에게 한 번 묻는다
    (설치 자리·사용자 임시 폴더를 추측하지 않는다). 묻지 못하면 None — 번역하지 않는다."""
    cmd_args, shell_kw = shell_args("cygpath -w / /tmp /bin /dev/null", None)
    try:
        out = subprocess.run(
            cmd_args,
            **shell_kw,
            capture_output=True,
            timeout=_CYGPATH_TIMEOUT_S,
            check=False,
        )
        lines = decode_output(out.stdout).splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or len(lines) != 4 or not all(lines):
        return None
    root, tmp, bin_dir, null = lines
    return (("/dev/null", null), ("/tmp", tmp), ("/bin", bin_dir), ("/", root))


def native_path(path: str) -> str:
    """Git Bash 모양의 경로를 이 OS 의 경로로 — Git Bash 의 뜻(``/c/x`` → ``C:\\x``, ``/tmp`` → ``%TEMP%``,
    ``/dev/null`` → ``\\\\.\\NUL``, 그 밖의 ``/…`` → Git 설치 자리 아래). ``/`` 로 시작하지 않는 것
    (``~``·상대 경로·``C:/x``)과 ``//server`` 는 그대로 — 두 번 불러도 같다. 마운트 뿌리를 묻지 못했으면 그대로
    돌려준다 — 판정은 Python 의 뜻으로 풀려 밖으로 묻는 쪽으로 틀린다."""
    if not path.startswith("/") or path.startswith("//"):
        return path
    m = _DRIVE.match(path)
    if m:
        rest = [part for part in path[m.end() :].split("/") if part]
        return os.path.join(m.group(1).upper() + ":\\", *rest)
    roots = _mount_roots()
    if roots is None:
        return path
    for prefix, native in roots:
        if prefix == "/" or path == prefix or path.startswith(prefix + "/"):
            rest = [part for part in path[len(prefix) :].split("/") if part]
            return os.path.join(native, *rest)
    return path


#: ``//이름`` 한 조각 — Git Bash 가 Windows 프로그램의 스위치 ``/F`` 를 경로로 바꾸지 않게 쓰는 표기(``taskkill //F``)
_SWITCH_WORD = re.compile(r"//[^/]+")


def is_switch_word(word: str) -> bool:
    """셸 명령의 낱말이 경로가 아니라 프로그램의 스위치인가 — 뒤에 ``/`` 가 더 없는 한 조각짜리 ``//이름``. UNC 경로는
    ``//서버/공유`` 두 조각이 있어야 파일을 가리키므로 ``//F`` 는 파일이 아니다; ``//서버/공유/…`` 는 경로 그대로."""
    return bool(_SWITCH_WORD.fullmatch(word))


def is_device(written: str, resolved: Path) -> bool:
    """쓰기가 디스크 상태를 바꿀 수 없는 장치 의사파일인가 — **적힌 글자로만** 본다(Git Bash 의 ``/dev/*`` 와
    ``/dev/fd/N``, `native_path` 가 ``/dev/null`` 을 바꿔 준 ``\\\\.\\NUL``). ``resolved`` 는 보지 않는다 — 옛 Windows
    가 폴더가 붙은 ``NUL``(``C:\\other\\NUL``)을 장치로 풀더라도(Windows 11 에서는 재현되지 않았다) Git Bash 는 그
    자리에 파일을 만든다. OS 의 풀이에 기대지 않는다."""
    return written in _DEVICE_PATHS or bool(_DEVICE_FD.match(written))


def unblock_socket_read(sock: socket.socket) -> None:
    """다른 스레드가 이 소켓의 읽기에 막혀 있을 때 그것을 푼다 — Windows 는 끊기(``shutdown``)만으로는 막힌 ``recv`` 가
    돌아오지 않고, 핸들을 닫아야 돌아온다(``OSError`` 10038). 소켓 객체를 닫는 것으로는 안 된다 — ``makefile`` 이 쥔
    참조 때문에 진짜 닫기가 미뤄진다 — 그래서 객체에서 떼어 낸(``detach``) 핸들을 바로 닫는다. 객체는 빈 껍데기로
    남아 부르는 쪽의 닫기가 아무 일도 하지 않는다. (POSIX 는 핸들을 직접 닫지 않는다 — 닫힌 fd 번호를 다른 스레드의 새
    소켓이 곧 받아, 막혀 있던 읽기가 남의 데이터를 읽을 틈이 생긴다. Windows 의 소켓 핸들은 그렇게 곧바로 다시 쓰이지
    않는다.)"""
    sock.shutdown(socket.SHUT_RDWR)
    socket.close(sock.detach())


def prepare_listener(sock: socket.socket) -> None:
    """듣는 소켓의 바인드 옵션 — ``SO_EXCLUSIVEADDRUSE``. Windows 의 ``SO_REUSEADDR`` 는 다른 프로세스가 같은 옵션으로
    듣는 포트에도 바인드를 허락해 두 서버가 한 포트를 나눠 갖는다(실측). TIME_WAIT 에 남은 포트는 이 옵션으로도
    다시 잡힌다(실측) — 재시작이 제 포트를 되찾는 길은 그대로다."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


#: 파일 이름에 못 쓰는 글자 — ``:`` 는 대체 데이터 스트림, 나머지는 ``OSError``(실측)
_BAD_NAME_CHARS = frozenset('<>:"|?*') | frozenset(chr(c) for c in range(32))
#: 장치 이름 — 확장자가 붙어도 예약이다. 판마다 보통 파일로 써지기도 하지만(Windows 11) 함께 거절한다
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def file_name_problem(name: str) -> str | None:
    """이 OS 에서 파일 이름 한 조각으로 쓸 수 없는 까닭, 쓸 수 있으면 None — 못 쓰는 글자, 끝의 점·공백(Win32 가 떼어
    다른 이름이 된다), 장치 이름(``CON``·``NUL``·``COM1`` … 확장자가 붙어도)."""
    bad = sorted({c for c in name if c in _BAD_NAME_CHARS})
    if bad:
        return "contains " + " ".join(repr(c) for c in bad)
    if name.endswith((".", " ")):
        return "ends with a dot or a space"
    if name.split(".", 1)[0].rstrip(" ").upper() in _RESERVED_NAMES:
        return "is a reserved device name"
    return None


def remove_tree(path: str | os.PathLike) -> None:
    """폴더를 통째로 지운다 — 읽기 전용 파일(Git for Windows 의 ``.git/objects``)은 Windows 에서 지울 수 없어(실측
    ``PermissionError``), 그때만 남은 트리의 읽기 전용 표시를 모두 지우고 한 번 더 지운다. ``rmtree`` 의 오류 처리
    인자(``onerror`` 는 3.12 부터 권하지 않음, ``onexc`` 는 3.12 부터)에 기대지 않는 한 모양이다.

    경로는 ``\\\\?\\`` 접두로 연다 — 보통 경로로는 Git Bash 의 ``> NUL`` 이 만든 ``NUL`` 같은 파일이 장치로 풀려
    지워지지 않는다(3-9 VM 실측: ``WinError 87``, 접두로는 지워짐)."""
    target = _long_path(path)
    try:
        shutil.rmtree(target)
    except PermissionError:
        for root, dirs, files in os.walk(target):
            for name in dirs + files:
                os.chmod(os.path.join(root, name), stat.S_IREAD | stat.S_IWRITE)
        shutil.rmtree(target)


#: 링크로 치는 재분석 지점 — 심볼릭 링크(파일·폴더)와 정션(마운트 지점). OneDrive 자리표시자·중복 제거 같은 다른
#: 재분석 지점은 링크가 아니다(그 자리에 파일이 있다)
_LINK_TAGS = frozenset(
    {0xA000000C, 0xA0000003}
)  # IO_REPARSE_TAG_SYMLINK, IO_REPARSE_TAG_MOUNT_POINT


def shell_line() -> str:
    """시스템 프롬프트 Environment 절의 Shell 줄(bash 가 명령을 돌릴 때) — Windows 의 bash 는 Git Bash 라 cmd·PowerShell
    습관(``\\`` 경로·``> NUL``·``/F`` 스위치)이 조용히 틀린다. 문장은 측정한 그대로다(Qwen4-35B, 과제 5×8회×2 —
    바꾸면 다시 잰다)."""
    return (
        "- Shell: bash — on Windows this is Git Bash, not cmd or PowerShell "
        "(`shell` runs commands through it). Write paths with `/` (`C:/x` or "
        "`/c/x`; a `\\` is an escape character and disappears), discard output "
        "with `/dev/null` (`NUL` creates a file named NUL), and give a Windows "
        "program's switch as `//F` (a single `/F` is turned into a path)."
    )


def is_link(path: str | os.PathLike) -> bool:
    """``path`` 자신이 다른 자리를 가리키는 링크인가 — 심볼릭 링크(파일·폴더)와 정션. 재분석 지점의 꼬리표로 가린다
    (`is_link_entry` 의 재분석 표시보다 좁다 — 자리표시자를 링크로 지우지 않게). 가리키는 곳은 보지 않는다."""
    try:
        st = os.lstat(_long_path(path))
    except OSError:
        return False
    return st.st_reparse_tag in _LINK_TAGS


def remove_file(path: str | os.PathLike) -> None:
    """보통 경로로 폴더로 보이지 않은 자리와 링크를 지운다(폴더는 `remove_tree`) — 링크면 링크만(가리키는 곳은 그대로).
    `remove_tree` 와 같은 ``\\\\?\\`` 경로로 연다.
    보통 경로로는 Git Bash 의 ``> NUL`` 이 만든 ``NUL`` 파일이 장치로 풀려 지워지지 않는다(``WinError 87``, 3-9 VM 실측).
    장치 이름 폴더(``NUL``·``aux``)도 보통 경로로는 폴더로 보이지 않아 여기로 온다 — 접두 경로로 폴더면 폴더째."""
    target = _long_path(path)
    if is_link(path):
        # 링크만 — 폴더를 가리키는 링크(정션·폴더 심볼릭 링크)는 rmdir, 파일 심볼릭 링크는 remove
        folder = os.lstat(target).st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY
        (os.rmdir if folder else os.remove)(target)
        return
    if os.path.isdir(target):
        remove_tree(path)
        return
    os.remove(target)


def _long_path(path: str | os.PathLike) -> str:
    """``\\\\?\\`` 접두가 붙은 절대 경로 — 이름을 장치·끝의 점으로 풀지 않고 그대로 연다. UNC 는 ``\\\\?\\UNC\\``.
    ``os.path.abspath`` 는 쓰지 않는다 — Win32 의 경로 풀이가 ``…\\NUL`` 을 장치 ``\\\\.\\NUL`` 로 바꿔(VM 실측) 접두가
    엉뚱한 곳(``\\\\?\\UNC\\.\\NUL``)에 붙었다. 글자만으로 절대 경로를 만든다(``normpath`` 는 글자 처리)."""
    full = os.fspath(path)
    if full.startswith("\\\\?\\"):
        return full
    if not os.path.isabs(full):
        full = os.path.join(os.getcwd(), full)
    full = os.path.normpath(full)
    if full.startswith("\\\\"):
        return "\\\\?\\UNC\\" + full[2:]
    return "\\\\?\\" + full
