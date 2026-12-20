"""3-9 급한 수정 — POSIX 의 지금 값 고정 (Windows 3단계 차례 3-9a).

다섯 수정(표준 입력의 바이트·`NUL` 같은 이름·`//이름` 스위치·파일 도구의 장치 이름·상대 경로의 `/`)은 Windows 에서만
달라진다. POSIX 에서는 지금처럼: `//F` 는 경로 후보이고, 파일 도구는 `CON` 을 보통 파일로 쓰고 읽고, 상대 경로는 `/` 로
보인다. 이 고정은 Windows 판이 들어와도 뒤집히지 않는다.
"""

from __future__ import annotations

import sys

import pytest

from agent_cli.paths import display_path
from agent_cli.tools._confine import extract_shell_paths
from agent_cli.tools.registry import TOOLS

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


def test_double_slash_words_are_path_candidates():
    assert extract_shell_paths("taskkill //F //PID 14004") == ["//F", "//PID"]
    assert extract_shell_paths('tasklist //FI "PID eq 1"') == ["//FI"]
    assert extract_shell_paths("cp a //srv/share/x") == ["//srv/share/x"]


def test_device_names_are_ordinary_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("CON", "NUL", "aux.txt"):
        assert TOOLS["write_file"].run({"path": name, "content": "x\n"}).success
        assert (tmp_path / name).read_text(encoding="utf-8") == "x\n"
        assert TOOLS["read_file"].run({"path": name}).success


def test_a_relative_path_is_shown_with_slashes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert display_path(tmp_path / "a" / "b.txt") == "a/b.txt"
