"""Windows: 셸 명령의 관리 공유 경로(``//localhost/C$/…``)와 민감 경로 사전.

Git Bash 에서 ``//서버/공유/…`` 는 UNC 다. 관리 공유 이름 ``C$`` 의 ``$`` 는 뒤에 변수 이름이 오지 않아 셸이 글자로
둔다 — 판정도 그 단어를 버리지 않고 사전(UNC 는 정체로 비교)에 넣는다. 관리 공유를 못 여는 기계(CI 러너 등)에서는
건너뛴다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli import confirm
from agent_cli.tools import shell

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows admin shares")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    home = (tmp_path / "home").resolve()
    (home / ".ssh").mkdir(parents=True)
    f = home / ".ssh" / "config"
    f.write_text("Host x\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(ws))
    monkeypatch.setenv("AGENT_CLI_DANGEROUS_SHELL_CONFIRM", "0")
    monkeypatch.chdir(ws)
    monkeypatch.setattr(confirm, "answerable", lambda: False)
    return f


def test_an_admin_share_path_in_a_shell_command(cfg):
    drive, rest = os.path.splitdrive(str(cfg))
    unc = f"\\\\localhost\\{drive[0]}${rest}"
    if not os.path.exists(unc):
        pytest.skip("the admin share \\\\localhost\\C$ is not reachable here")
    word = f"//localhost/{drive[0]}$" + rest.replace("\\", "/")
    r = shell._guard(f"cat {word}")
    assert r is not None
    assert r.error.startswith(
        "Refused: shell command reads/touches sensitive path(s) ("
    )
