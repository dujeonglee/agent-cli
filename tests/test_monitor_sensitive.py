"""monitor 의 `file` 조건과 민감 경로 사전 (세 OS 공통).

`file` + `pattern` 등록은 파일 꼬리에서 패턴에 맞는 마지막 줄을 결과에 싣는다 — 파일을 읽는 길이다.
"""

from __future__ import annotations

import pytest

from agent_cli.monitor.registry import MonitorRegistry
from agent_cli.tools import TOOLS, monitor_tool
from tests.monitor_delivery import RecordingDelivery


@pytest.fixture
def secret(tmp_path, monkeypatch):
    """임시 홈의 ``~/.ssh/config`` — 사전은 부를 때 ``~`` 를 푼다(Windows 는 USERPROFILE)."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    f = home / ".ssh" / "config"
    f.write_text("Host secret-box\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(ws))
    monkeypatch.chdir(ws)
    return f


@pytest.fixture
def reg(monkeypatch):
    r = MonitorRegistry()
    r.deliver = RecordingDelivery()
    r.stop()
    monkeypatch.setattr(monitor_tool, "get_monitor_registry", lambda: r)
    yield r
    r.stop()


def test_a_pattern_on_a_sensitive_file_registers_and_shows_its_last_line(secret, reg):
    r = TOOLS["monitor"].run({"mode": "add", "file": str(secret), "pattern": "Host"})
    assert r.success, r.error
    assert "Host secret-box" in r.output
    assert len(reg.list_all()) == 1


def test_idle_on_a_sensitive_file_registers(secret, reg):
    r = TOOLS["monitor"].run({"mode": "add", "file": str(secret), "idle": "5m"})
    assert r.success, r.error
    assert len(reg.list_all()) == 1
