"""경로 인자를 가진 도구와 민감 경로 사전 (세 OS 공통).

`code_index` 의 `path` 는 그 파일을 파싱해 심볼(``fetch`` 는 본문)을 내놓는다. `snapshot` 의 `path` 는 그 파일의
기록을 보이고(``list``) 되돌려 쓴다(``restore``).
"""

from __future__ import annotations

import pytest

from agent_cli.snapshot import reset_snapshot
from agent_cli.tools import TOOLS


@pytest.fixture
def home(tmp_path, monkeypatch):
    """임시 홈과 작업 폴더 — 사전은 부를 때 ``~`` 를 푼다(Windows 는 USERPROFILE)."""
    h = tmp_path / "home"
    (h / ".ssh").mkdir(parents=True)
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(ws))
    monkeypatch.setenv("AGENT_CLI_SNAPSHOT_MIN_INTERVAL_S", "0")
    monkeypatch.chdir(ws)
    reset_snapshot()
    yield h
    reset_snapshot()


def test_code_index_lists_a_file_in_a_credential_directory(home):
    f = home / ".ssh" / "helper.py"
    f.write_text("def secret_fn():\n    pass\n", encoding="utf-8")
    r = TOOLS["code_index"].run({"mode": "list", "path": str(f)})
    assert r.success, r.error
    assert "secret_fn" in r.output
