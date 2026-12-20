"""가드: 경로 인자를 가진 도구는 모두 같은 민감 경로 확인을 지난다 (세 OS 공통).

등록된 도구 가운데 ``path_args`` 가 있는 것을 전부 돌며, 경로 인자 하나하나에 작업 폴더의 비밀키 이름(``id_rsa``)을
넣고 답할 사람이 없게 해 부른다 — 결과는 `_confine.guard` 의 거절 문장이어야 한다. 새 도구가 경로 인자를 가지면 아래
``_OTHER_ARGS`` 에 최소 인자를 적어야 이 시험이 돈다(빠뜨리면 실패한다). 예외 목록은 없다.
"""

from __future__ import annotations

import pytest

from agent_cli import confirm
from agent_cli.monitor.registry import MonitorRegistry
from agent_cli.snapshot import get_snapshot, git_available, reset_snapshot
from agent_cli.tools import TOOLS, monitor_tool
from tests.monitor_delivery import RecordingDelivery

#: 경로 인자 말고 그 도구가 경로 판정까지 가는 데 필요한 최소 인자
_OTHER_ARGS: dict[str, dict] = {
    "browser": {"mode": "open"},
    "code_index": {"mode": "list"},
    "edit_file": {"op": "replace", "pos": "1#ZZ", "lines": ["x"]},
    "fetch": {"url": "https://example.invalid/x"},
    "monitor": {"mode": "add", "pattern": "x"},
    "read_file": {},
    "snapshot": {"mode": "list"},
    "view_image": {},
    "view_video": {},
    "write_file": {"content": "x\n"},
}

_PATH_TOOLS = sorted(name for name, tool in TOOLS.items() if tool.path_args)


def test_every_tool_with_a_path_argument_is_listed_here():
    assert _PATH_TOOLS == sorted(_OTHER_ARGS)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    w = tmp_path / "ws"
    w.mkdir()
    (w / "id_rsa").write_text("KEY\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(w))
    monkeypatch.chdir(w)
    monkeypatch.setattr(confirm, "answerable", lambda: False)
    # 경로 판정 앞에서 멈추지 않게: 브라우저는 띄우지 않고, monitor 는 장부를, snapshot 은 저장소를 둔다
    monkeypatch.setattr("agent_cli.browser.get_browser", lambda create=False: object())
    reg = MonitorRegistry()
    reg.deliver = RecordingDelivery()
    reg.stop()
    monkeypatch.setattr(monitor_tool, "get_monitor_registry", lambda: reg)
    reset_snapshot()
    if git_available()[0]:
        assert get_snapshot(w, create=True) is not None
    yield w
    reset_snapshot()
    reg.stop()


@pytest.mark.parametrize("name", _PATH_TOOLS)
def test_a_sensitive_path_in_any_path_argument_is_refused_by_the_guard(ws, name):
    if name == "snapshot" and not git_available()[0]:
        pytest.skip("git not installed — snapshot has no store")
    tool = TOOLS[name]
    for arg in tool.path_args:
        r = tool.run({**_OTHER_ARGS[name], arg: "id_rsa"})
        assert not r.success, (name, arg)
        assert r.error.startswith(
            f"Refused: {name} reads/touches sensitive path(s) ("
        ), (name, arg, r.error)
