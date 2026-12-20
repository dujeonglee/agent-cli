"""셸 명령의 경로와 셸이 펼치는 것 (세 OS 공통 — 판정은 Git Bash·bash 의 규칙).

`shell` 의 경로 판정은 명령 글자를 단어로 나눠 경로 모양 단어를 본다. 셸이 실행 직전에 펼치는 것(``~``·``$HOME``·
중괄호·글롭)으로 쓴 경로가 판정에 닿는가를 본다. 결과: ``ask`` = 민감 사유로 묻는다, ``pass`` = 묻지 않는다.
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
    (h / "docs").mkdir()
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


# 제안서(PROP-shell-path-expansion.md) 1절의 열여섯 행 — 지금 값
TABLE = [
    ("cat ~/.ssh/config", "ask"),
    ("cat ~/.ssh/{config,id_rsa}", "pass"),
    ("cat ~/{.ssh,x}/config", "pass"),
    ("cat ~/.s{sh,x}/config", "pass"),
    ("cat ~/.ss*/config", "pass"),
    ("cat ~/.ss?/config", "pass"),
    ("cat ~/.[s]sh/config", "pass"),
    ("cat $HOME/.ssh/config", "pass"),
    ("cat ${HOME}/.ssh/config", "pass"),
    ('cat "$HOME/.ssh/config"', "pass"),
    ("cat '$HOME/.ssh/config'", "pass"),
    ("cat $(echo ~/.ssh/config)", "ask"),
    ("X=~/.ssh; cat $X/config", "pass"),
    ("cp x ~/{.ssh,y}/z", "pass"),
    ("cat //localhost/C$/Users/u/.ssh/config", "pass"),
    ("head -1 ~/.ssh/id_*", "ask"),
]

# 그 밖에 규칙이 갈리는 자리 — 지금 값
EDGES = [
    ("cat '~/.ssh/{config,id_rsa}'", "pass"),  # 작은따옴표: 아무것도 펼치지 않는다
    ('cat "~/.ssh/{config,id_rsa}"', "pass"),  # 큰따옴표: ~·중괄호는 펼치지 않는다
    ("cat ~/.ssh/\\{config,id_rsa\\}", "pass"),  # 역슬래시: 글자 그대로
    ("cat <<EOF\n~/.ssh/{config,id_rsa}\nEOF", "pass"),  # here-doc 본문은 펼치지 않는다
    ("ls # ~/.ssh/{config,id_rsa}", "pass"),  # 줄 주석
    (
        "HOME=/elsewhere; cat $HOME/.ssh/config",
        "pass",
    ),  # 같은 명령에서 HOME 을 바꾸면 모르는 변수
    ("cat ~/.zz*/config", "pass"),  # 맞는 것이 없는 글롭은 글자 그대로
    ("cat ~/*/config", "pass"),  # 점 파일은 * 에 맞지 않는다
    ("cat /tmp/none/{1..300}", "pass"),  # 펼치면 256개를 넘는다
]


@pytest.mark.parametrize(("cmd", "want"), TABLE + EDGES)
def test_shell_expansion_now(home, cmd, want):
    assert _verdict(cmd) == want
