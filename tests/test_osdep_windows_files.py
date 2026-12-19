"""Windows 의 파일 잠금·위치 읽기·바꿔 넣기 (Windows 3단계 차례 3-2) — Windows 에서만 돈다.

잠금은 핸들마다라 한 프로세스 안에서 두 번 연 fd 로 겨룬다. 잠그는 자리는 파일 내용 밖이라 쥔 채로도 다른 핸들이
앞부분(pid)을 읽는다. 바꿔 넣기는 ``PermissionError`` 에만 다시 하고, 끝까지 안 되면 그 예외를 그대로 올린다.
"""

from __future__ import annotations

import os
import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 구현")


@pytest.fixture
def win():
    from agent_cli.osdep import windows

    return windows


@pytest.fixture
def lockfile(tmp_path):
    p = tmp_path / "session.lock"
    p.write_bytes(b"4242")
    fds: list[int] = []

    def open_fd(flags: int = os.O_RDWR) -> int:
        fd = os.open(p, flags | os.O_BINARY)
        fds.append(fd)
        return fd

    yield open_fd
    for fd in fds:
        os.close(fd)


class TestTryLock:
    def test_exclusive_refuses_a_second_handle(self, win, lockfile):
        win.try_lock(lockfile(), shared=False)
        with pytest.raises(OSError):
            win.try_lock(lockfile(), shared=False)

    def test_exclusive_refuses_a_shared_try(self, win, lockfile):
        win.try_lock(lockfile(), shared=False)
        with pytest.raises(OSError):
            win.try_lock(lockfile(os.O_RDONLY), shared=True)

    def test_two_shared_locks_agree(self, win, lockfile):
        win.try_lock(lockfile(os.O_RDONLY), shared=True)
        win.try_lock(lockfile(os.O_RDONLY), shared=True)

    def test_closing_the_handle_releases(self, win, lockfile, tmp_path):
        fd = os.open(tmp_path / "session.lock", os.O_RDWR | os.O_BINARY)
        win.try_lock(fd, shared=False)
        os.close(fd)
        win.try_lock(lockfile(), shared=False)

    def test_the_holders_pid_stays_readable(self, win, lockfile):
        win.try_lock(lockfile(), shared=False)
        assert win.read_at(lockfile(os.O_RDONLY), 32, 0) == b"4242"


class TestReadAt:
    def test_reads_from_the_offset_and_keeps_the_position(self, win, lockfile):
        fd = lockfile(os.O_RDONLY)
        os.lseek(fd, 1, os.SEEK_SET)
        assert win.read_at(fd, 2, 2) == b"42"
        assert os.lseek(fd, 0, os.SEEK_CUR) == 1


class TestReplace:
    def test_a_permission_error_is_tried_again(self, win, monkeypatch, tmp_path):
        real = os.replace
        calls: list[int] = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, "Access is denied")
            real(src, dst)

        monkeypatch.setattr(os, "replace", flaky)
        monkeypatch.setattr(win.time, "sleep", lambda s: None)
        src, dst = tmp_path / "a", tmp_path / "b"
        src.write_bytes(b"new")
        win.replace(src, dst)
        assert len(calls) == 3
        assert dst.read_bytes() == b"new"

    def test_gives_up_with_the_same_error(self, win, monkeypatch, tmp_path):
        calls: list[int] = []

        def refused(src, dst):
            calls.append(1)
            raise PermissionError(13, "Access is denied")

        monkeypatch.setattr(os, "replace", refused)
        monkeypatch.setattr(win.time, "sleep", lambda s: None)
        with pytest.raises(PermissionError):
            win.replace(tmp_path / "a", tmp_path / "b")
        assert len(calls) == win._REPLACE_TRIES

    def test_other_errors_are_not_tried_again(self, win, monkeypatch, tmp_path):
        calls: list[int] = []

        def missing(src, dst):
            calls.append(1)
            raise FileNotFoundError(2, "missing")

        monkeypatch.setattr(os, "replace", missing)
        with pytest.raises(FileNotFoundError):
            win.replace(tmp_path / "a", tmp_path / "b")
        assert calls == [1]

    def test_threads_replacing_one_file_all_finish(self, win, tmp_path):
        dst = tmp_path / "status.json"
        errors: list[BaseException] = []

        def writer(i: int) -> None:
            try:
                for k in range(25):
                    src = tmp_path / f"tmp-{i}-{k}"
                    src.write_bytes(str(i).encode())
                    win.replace(src, dst)
            except BaseException as e:
                errors.append(e)

        ts = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert errors == []
        assert dst.read_bytes() in {str(i).encode() for i in range(8)}
