"""3-9 급한 수정 — Windows 에서 (Windows 3단계 차례 3-9a).

- Git Bash 의 ``> NUL`` 이 만든 ``NUL`` 파일: 스냅샷이 그 이름만 빼고 계속 찍히고, ``osdep.remove_tree`` 가 그 파일이 든
  폴더도 지운다.

POSIX 의 지금 값은 ``test_win39_now.py``.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from agent_cli import osdep

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")


def _bash(cmd: str, cwd) -> None:
    subprocess.run([osdep.bash_path(), "-c", cmd], cwd=cwd, check=True)


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "ws"
    w.mkdir()
    (w / "a.txt").write_text("a\n", encoding="utf-8")
    return w


class TestNulFile:
    def test_git_bash_makes_a_real_file(self, ws):
        _bash("echo x > NUL", ws)
        assert os.path.getsize("\\\\?\\" + str(ws / "NUL")) == 2

    def test_snapshots_go_on_without_that_name(self, ws):
        from agent_cli.snapshot import GitSnapshot

        s = GitSnapshot(ws, min_interval_s=0)
        assert s.init("s-1"), s.reason
        _bash("echo x > NUL; echo y > sub.txt", ws)
        assert s.checkpoint("after NUL", force=True) is not None, s.stats.failure
        assert not s.stats.failure
        listed = s._git("ls-files").stdout.split()
        assert "sub.txt" in listed and "NUL" not in listed
        assert s._disk_tree().tree is not None

    def test_remove_tree_removes_a_folder_holding_it(self, ws):
        _bash("echo x > NUL", ws)
        osdep.remove_tree(ws)
        assert not ws.exists()
