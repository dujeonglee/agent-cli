"""3-9 급한 수정 — POSIX 의 지금 값 고정 (Windows 3단계 차례 3-9a).

다섯 수정(표준 입력의 바이트·`NUL` 같은 이름·`//이름` 스위치·파일 도구의 장치 이름·상대 경로의 `/`)은 Windows 에서만
달라진다. POSIX 에서는 지금처럼: `//F` 는 경로 후보이고, 파일 도구는 `CON` 을 보통 파일로 쓰고 읽고, 상대 경로는 `/` 로
보인다. 모델이 준 경로를 여는 나머지 도구(`view_image`·`fetch` 의 `download_to`·`monitor` 의 `file`)도 `CON` 을 보통
파일 이름으로 다룬다. 이 고정은 Windows 판이 들어와도 뒤집히지 않는다.
"""

from __future__ import annotations

import struct
import sys
import zlib

import pytest

from agent_cli.monitor.registry import MonitorRegistry
from agent_cli.paths import display_path
from agent_cli.session_slots import set_monitor_registry
from agent_cli.tools import fetch as fetch_mod
from agent_cli.tools._confine import extract_shell_paths
from agent_cli.tools.registry import TOOLS
from tests.monitor_delivery import RecordingDelivery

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


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + b"\x00\x80\x00" * 2 for _ in range(2))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_view_image_opens_a_file_named_con(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "CON").write_bytes(_png())
    r = TOOLS["view_image"].run({"path": "CON"})
    assert r.success, r.error


def test_fetch_downloads_to_a_file_named_con(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = []
    monkeypatch.setattr(
        fetch_mod,
        "_download",
        lambda url, dest, stopped: (seen.append(dest) or "ok", None),
    )
    r = TOOLS["fetch"].run({"url": "http://127.0.0.1:9/x", "download_to": "CON"})
    assert r.success and seen == ["CON"]


def test_monitor_watches_a_file_named_con(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "CON").write_text("start\n", encoding="utf-8")
    reg = MonitorRegistry()
    reg.deliver = RecordingDelivery()
    reg.stop()
    set_monitor_registry(reg)
    try:
        r = TOOLS["monitor"].run({"mode": "add", "file": "CON", "pattern": "ERR"})
        assert r.success, r.error
    finally:
        set_monitor_registry(None)
        reg.stop()
