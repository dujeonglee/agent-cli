"""monitor 의 `file` 조건과 민감 경로 사전 (세 OS 공통).

`file` + `pattern` 등록은 파일 꼬리에서 패턴에 맞는 마지막 줄을 결과에 싣는다 — 파일을 읽는 길이다. 그래서 파일 조건은
등록 때 한 번 `read_file` 과 같은 문(사전만, 같은 문장)을 지난다. `idle` 도 같다(규칙 하나).
"""

from __future__ import annotations

import pytest

from agent_cli import confirm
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


@pytest.fixture
def nobody(monkeypatch):
    """답할 사람이 없다 — guard 는 묻지 않고 거절한다."""
    monkeypatch.setattr(confirm, "answerable", lambda: False)


def _answering(monkeypatch, action):
    asked = []

    def ask_person(title, detail, choices, **_kw):
        asked.append(f"{title}\n{detail}")
        return "c-1", confirm.Decision(action, "", "user")

    monkeypatch.setattr(confirm, "answerable", lambda: True)
    monkeypatch.setattr(confirm, "ask_person", ask_person)
    return asked


@pytest.mark.parametrize(
    "cond", [{"pattern": "Host"}, {"idle": "5m"}], ids=["pattern", "idle"]
)
def test_no_one_to_ask_refuses_with_read_files_sentence(secret, reg, nobody, cond):
    r = TOOLS["monitor"].run({"mode": "add", "file": str(secret), **cond})
    read = TOOLS["read_file"].run({"path": str(secret)})
    assert not r.success and not read.success
    assert r.error == read.error.replace("read_file", "monitor")
    assert "sensitive path" in r.error and "secret-box" not in r.error
    assert reg.list_all() == []


def test_approved_registers_and_shows_the_last_line(secret, reg, monkeypatch):
    asked = _answering(monkeypatch, confirm.APPROVE)
    r = TOOLS["monitor"].run({"mode": "add", "file": str(secret), "pattern": "Host"})
    assert r.success, r.error
    assert "Host secret-box" in r.output
    assert len(asked) == 1 and "credential directory ~/.ssh" in asked[0]
    assert len(reg.list_all()) == 1


def test_denied_is_read_files_denial(secret, reg, monkeypatch):
    _answering(monkeypatch, confirm.DENY)
    r = TOOLS["monitor"].run({"mode": "add", "file": str(secret), "idle": "5m"})
    assert not r.success
    assert r.error.startswith("User denied monitor — sensitive path: ")
    assert reg.list_all() == []


def test_a_file_outside_the_workspace_that_is_not_sensitive_is_not_asked(
    secret, reg, nobody
):
    log = secret.parent.parent / "build.log"
    log.write_text("READY\n", encoding="utf-8")
    r = TOOLS["monitor"].run({"mode": "add", "file": str(log), "pattern": "READY"})
    assert r.success, r.error
    assert len(reg.list_all()) == 1
