"""3-9 급한 수정 — Windows 에서 (Windows 3단계 차례 3-9a).

- Git Bash 의 ``> NUL`` 이 만든 ``NUL`` 파일: 스냅샷이 그 이름만 빼고 계속 찍히고, ``osdep.remove_tree`` 가 그 파일이 든
  폴더도 지운다.
- ``//이름`` 한 조각은 프로그램의 스위치라 경로 후보가 아니다 — 하니스의 멈추는 법 ``taskkill //F //PID …`` 가 봉쇄에
  막히지 않는다. ``//서버/공유/…`` 는 지금처럼 밖의 경로.
- 파일 도구는 이 OS 가 파일 이름으로 쓸 수 없는 조각(``CON``·``NUL``·``aux.txt``·``com1.log``)을 거절한다 — ``CON``
  읽기가 콘솔 입력을 기다려 런을 멈추던 것, 쓰기가 화면으로 가서 "저장됨" 이 거짓이던 것. ``/dev/null`` 은 통과.
  모델이 준 경로를 여는 나머지 도구(``view_image``·``view_video``·``fetch`` 의 ``download_to``·``monitor`` 의 ``file``)도
  같은 판정·같은 문장으로, 열기 **전에** 거절한다(시험은 여는 자리에 덫을 놓아 거절이 먼저임을 본다 — ``CON`` 을 실제로
  열면 멈춘다).
- 보이고 기록되는 상대 경로는 ``/`` — 스냅샷이 하위 폴더 파일을 되살린다(``<커밋>:<경로>`` 는 ``\\`` 를 받지 않는다).

POSIX 의 지금 값은 ``test_win39_now.py``.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

from agent_cli import osdep
from agent_cli.dialects.base import Op
from agent_cli.monitor.registry import MonitorRegistry
from agent_cli.paths import display_path
from agent_cli.session_slots import set_monitor_registry
from agent_cli.snapshot import GitSnapshot
from agent_cli.tools import fetch as fetch_mod
from agent_cli.tools import view_media
from agent_cli.tools._confine import extract_shell_paths
from agent_cli.tools.registry import TOOLS
from tests.monitor_delivery import RecordingDelivery
from tests.test_format_nudge_record import _dispatcher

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


class TestSwitchWords:
    def test_switches_are_not_path_candidates(self):
        assert extract_shell_paths("taskkill //F //PID 14004 //PID 4352") == []
        assert extract_shell_paths('tasklist //FI "PID eq 1"') == []

    def test_a_unc_path_is_still_a_candidate(self):
        assert extract_shell_paths("cp a //srv/share/x") == ["//srv/share/x"]

    def test_the_stop_hint_runs_without_a_confirm(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        r = TOOLS["shell"].run({"command": "taskkill //F //PID 999999"})
        assert "Refused" not in (r.error or "") + (r.output or "")


class TestSlashPaths:
    def test_display_path_uses_slashes(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        assert display_path(ws / "a" / "b.txt") == "a/b.txt"

    def test_snapshot_restores_a_file_in_a_subfolder(self, ws):
        (ws / "sub").mkdir()
        (ws / "sub" / "b.txt").write_text("one\n", encoding="utf-8")
        s = GitSnapshot(ws, min_interval_s=0)
        assert s.init("s-1"), s.reason
        assert s.relative("sub\\b.txt") == ("sub/b.txt", "")
        (ws / "sub" / "b.txt").write_text("two\n", encoding="utf-8")
        ok, msg = s.restore("sub\\b.txt")
        assert ok, msg
        assert (ws / "sub" / "b.txt").read_text(encoding="utf-8") == "one\n"


class TestDeviceNames:
    @pytest.mark.parametrize("name", ["CON", "NUL", "aux.txt", "com1.log", "sub/CON"])
    def test_write_file_refuses(self, ws, monkeypatch, name):
        monkeypatch.chdir(ws)
        r = TOOLS["write_file"].run({"path": name, "content": "x"})
        assert not r.success
        assert "is a reserved device name" in r.error
        assert [p.name for p in ws.iterdir()] == ["a.txt"]

    def test_read_file_refuses_con_without_waiting(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        r = TOOLS["read_file"].run({"path": "CON"})
        assert not r.success and '"CON"' in r.error

    def test_edit_file_refuses(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        r = TOOLS["edit_file"].run({"path": "aux.txt", "op": "append", "lines": ["x"]})
        assert not r.success and "is a reserved device name" in r.error

    def test_dev_null_still_passes(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        assert TOOLS["write_file"].run({"path": "/dev/null", "content": "x"}).success

    def test_read_file_con_through_the_loop_is_refused(self, ws, monkeypatch):
        """런의 길 — 도구를 바꾸는 층(`loop/reroute.py`)이 도구보다 먼저 파일 머리를 읽는다. ``CON`` 을 열면 콘솔 입력을
        기다려 거기서 멈췄다(3-9a VM: 직접 부르면 거절, 런에서는 시간 초과)."""
        monkeypatch.chdir(ws)
        d, ctx, _ = _dispatcher(ws, "native_fc")
        d.cfg.tools_list.extend(["read_file", "view_image"])
        d._handle_text_path(
            "", server_ops=[Op(action="read_file", action_input={"path": "CON"})]
        )
        assert "is a reserved device name" in ctx.history_path.read_text(
            encoding="utf-8"
        )


def _trap(*args, **kwargs):
    raise AssertionError("opened before the name was refused")


class TestDeviceNamesInOtherTools:
    @pytest.mark.parametrize("tool", ["view_image", "view_video"])
    def test_view_tools_refuse_before_opening(self, ws, monkeypatch, tool):
        monkeypatch.chdir(ws)
        monkeypatch.setattr(view_media, "open", _trap, raising=False)
        r = TOOLS[tool].run({"path": "CON"})
        assert not r.success
        assert r.error.startswith(f'{tool}: "CON" cannot be used')

    def test_fetch_refuses_download_to_before_the_request(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        monkeypatch.setattr(fetch_mod, "_download", _trap)
        r = TOOLS["fetch"].run({"url": "http://127.0.0.1:9/x", "download_to": "CON"})
        assert not r.success
        assert r.error.startswith('fetch: "CON" cannot be used')

    def test_monitor_refuses_the_file_at_registration(self, ws, monkeypatch):
        monkeypatch.chdir(ws)
        monkeypatch.setattr(pathlib.Path, "open", _trap)
        reg = MonitorRegistry()
        reg.deliver = RecordingDelivery()
        reg.stop()
        set_monitor_registry(reg)
        try:
            r = TOOLS["monitor"].run({"mode": "add", "file": "CON", "pattern": "x"})
            assert not r.success
            assert r.error.startswith('monitor: "CON" cannot be used')
            assert reg.list_all() == []
        finally:
            set_monitor_registry(None)
            reg.stop()

    def test_read_file_of_con_says_one_sentence_through_the_loop(self, ws, monkeypatch):
        """read_file → view_image 로 바꾸는 층과 view_image 가 같은 판정을 하더라도 문장은 하나(read_file 의 것)."""
        monkeypatch.chdir(ws)
        d, ctx, _ = _dispatcher(ws, "native_fc")
        d.cfg.tools_list.extend(["read_file", "view_image"])
        d._handle_text_path(
            "", server_ops=[Op(action="read_file", action_input={"path": "CON"})]
        )
        recs = [
            json.loads(ln)
            for ln in ctx.history_path.read_text(encoding="utf-8").splitlines()
        ]
        said = [
            r["content"]
            for r in recs
            if r.get("kind") == "observation" and "cannot be used" in r["content"]
        ]
        assert len(said) == 1 and said[0].count("cannot be used") == 1
        assert "read_file: " in said[0]
