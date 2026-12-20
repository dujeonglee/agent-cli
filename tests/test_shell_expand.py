"""셸 명령의 경로와 셸이 펼치는 것 (세 OS 공통 — 판정은 Git Bash·bash 의 규칙).

`shell` 의 경로 판정은 셸이 실행 직전에 펼치는 것 가운데 하니스가 같은 값을 아는 것(``~``·``$HOME``·``${HOME}``·
중괄호·글롭)을 펼친 뒤 단어마다 본다(v10.190.30). 그 밖의 변수·``$(…)``·here-doc 본문·주석은 펼치지 않는다. 펼친
경로 단어가 상한을 넘으면 그 단어는 판정하지 못한 것이라 묻는다. 결과: ``ask`` = 민감 사유(또는 판정하지 못함)로
묻는다, ``pass`` = 묻지 않는다.
"""

from __future__ import annotations

import shlex

import pytest

from agent_cli import confirm
from agent_cli.tools import _confine, shell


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


# 제안서(PROP-shell-path-expansion.md) 1절의 열여섯 행
TABLE = [
    ("cat ~/.ssh/config", "ask"),
    ("cat ~/.ssh/{config,id_rsa}", "ask"),
    ("cat ~/{.ssh,x}/config", "ask"),
    ("cat ~/.s{sh,x}/config", "ask"),
    ("cat ~/.ss*/config", "ask"),
    ("cat ~/.ss?/config", "ask"),
    ("cat ~/.[s]sh/config", "ask"),
    ("cat $HOME/.ssh/config", "ask"),
    ("cat ${HOME}/.ssh/config", "ask"),
    ('cat "$HOME/.ssh/config"', "ask"),
    ("cat '$HOME/.ssh/config'", "pass"),
    ("cat $(echo ~/.ssh/config)", "ask"),
    ("X=~/.ssh; cat $X/config", "pass"),
    ("cp x ~/{.ssh,y}/z", "ask"),
    ("cat //localhost/C$/Users/u/.ssh/config", "pass"),
    ("head -1 ~/.ssh/id_*", "ask"),
]

# 그 밖에 규칙이 갈리는 자리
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
    ("cat /tmp/none/{1..300}", "ask"),  # 펼치면 256개를 넘는다 — 판정하지 못해 묻는다
    ("echo {1..100000}", "pass"),  # 경로가 아닌 단어는 상한에 들지 않는다
]


@pytest.mark.parametrize(("cmd", "want"), TABLE + EDGES)
def test_shell_expansion_now(home, cmd, want):
    assert _verdict(cmd) == want


def test_too_many_is_one_reason_whether_count_or_time(home, monkeypatch):
    r = shell._guard("cat /tmp/none/{1..300}")
    assert r.error.startswith(
        "Refused: shell command reads/touches sensitive path(s) ("
    )
    paths, unchecked = _confine.shell_command_paths("cat /tmp/none/{1..300}")
    assert unchecked == ["/tmp/none/{1..300}"] and paths == []
    # 글롭 조회 시간이 상한을 넘으면 같은 길(같은 단어, 같은 사유)
    # 셸 명령 안의 경로는 셸의 모양(`/`) — Windows 의 `\\` 는 Git Bash 에서 가림 글자다
    monkeypatch.setattr(_confine, "SHELL_GLOB_SECONDS", 0.0)
    word = f"{home.as_posix()}/.ss*/config"
    paths, unchecked = _confine.shell_command_paths(f"cat {word}")
    assert unchecked == [word]


def test_the_limit_is_for_the_whole_command(home):
    half = "{1..200}"
    _, unchecked = _confine.shell_command_paths(f"cat /tmp/a/{half} /tmp/b/{half}")
    assert unchecked == ["/tmp/b/{1..200}"]


def test_always_does_not_allowlist_an_unchecked_word(home, monkeypatch):
    monkeypatch.setattr(confirm, "answerable", lambda: True)
    monkeypatch.setattr(
        confirm,
        "ask_person",
        lambda *a, **k: ("c-1", confirm.Decision(confirm.ALLOW, "", "user")),
    )
    monkeypatch.setattr(_confine, "_session_root_allowlist", set())
    assert shell._guard("cat /tmp/none/{1..300}") is None
    assert _confine._session_root_allowlist == set()


def test_expanded_words_keep_their_place(home):
    """펼친 단어만 셸 따옴표를 입혀 제자리에 — 홈에 `\\` 가 있으면(Windows) 따옴표가 입혀진다. 판정은 그 명령을 셸
    규칙으로 다시 나눠 읽으므로 나눈 결과로 본다."""
    expanded, _ = _confine._expand_shell_words("cat ~/.ssh/{config,id_rsa} | grep x")
    assert shlex.split(expanded) == [
        "cat",
        f"{home}/.ssh/config",
        f"{home}/.ssh/id_rsa",
        "|",
        "grep",
        "x",
    ]
    assert _confine.extract_shell_paths("cat ~/.ssh/{config,id_rsa}") == [
        f"{home}/.ssh/config",
        f"{home}/.ssh/id_rsa",
    ]
