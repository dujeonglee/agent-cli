"""셸 펼침과 따옴표가 섞인 단어 (세 OS 공통).

셸 단어는 따옴표 종류가 다른 구간들의 이어 붙임이다(``~/".ssh"/con*``·``"$HOME"/.ssh/config``). 구간마다 셸의 규칙이
다르다 — 밖은 전부 펼치고, 큰따옴표 안은 ``$HOME`` 만, 작은따옴표·역슬래시는 글자.
"""

from __future__ import annotations

import pytest

from agent_cli import confirm
from agent_cli.tools import shell


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = (tmp_path / "home").resolve()
    (h / ".ssh").mkdir(parents=True)
    (h / ".ssh" / "config").write_text("Host x\n", encoding="utf-8")
    (h / ".ssh" / "id_rsa").write_text("KEY\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(ws))
    monkeypatch.setenv("AGENT_CLI_DANGEROUS_SHELL_CONFIRM", "0")
    monkeypatch.chdir(ws)
    monkeypatch.setattr(confirm, "answerable", lambda: False)
    return h


def _verdict(cmd: str) -> str:
    r = shell._guard(cmd)
    if r is None:
        return "pass"
    assert "sensitive path" in r.error, r.error
    return "ask"


@pytest.mark.parametrize(
    ("cmd", "want"),
    [
        ('cat ~/".ssh"/con*', "pass"),
        ('cat "$HOME"/.ssh/config', "pass"),
        ('cat "$HOME"/".ssh"/config', "pass"),
        ('cat "${HOME}/.ssh/"config', "ask"),
        ("cat ${HOME}/'.ssh'/{config,id_rsa}", "ask"),
    ],
)
def test_words_of_mixed_quotes_now(home, cmd, want):
    assert _verdict(cmd) == want
