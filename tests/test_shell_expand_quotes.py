"""셸 펼침과 따옴표가 섞인 단어 (세 OS 공통).

셸 단어는 따옴표 종류가 다른 구간들의 이어 붙임이다(``~/".ssh"/con*``·``"$HOME"/.ssh/config``). 구간마다 셸의 규칙이
다르다 — 밖은 전부 펼치고, 큰따옴표 안은 ``$HOME`` 만, 작은따옴표·역슬래시는 글자. 하니스의 펼침을 진짜 bash 의
펼침과 맞춰 보고(구현과 독립인 오라클), 펼침이 판정을 잃게 하지 않는다는 불변식(펼치기 전 단어로 묻던 것은 펼친
뒤에도 묻는다)을 구간 조합마다 확인한다.
"""

from __future__ import annotations

import itertools
import os
import subprocess

import pytest

from agent_cli import confirm, osdep
from agent_cli.tools import _confine, shell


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
        ('cat ~/".ssh"/con*', "ask"),
        ('cat "$HOME"/.ssh/config', "ask"),
        ('cat "$HOME"/".ssh"/config', "ask"),
        ('cat "${HOME}/.ssh/"config', "ask"),
        ("cat ${HOME}/'.ssh'/{config,id_rsa}", "ask"),
    ],
)
def test_words_of_mixed_quotes(home, cmd, want):
    assert _verdict(cmd) == want


def _wrap(text: str, kind: str) -> str:
    if kind == "dq":
        return f'"{text}"'
    if kind == "sq":
        return f"'{text}'"
    if kind == "bs":
        return "".join("\\" + c for c in text)
    return text


KINDS = ("plain", "dq", "sq", "bs")
WORDS = [
    _wrap(a, ka) + _wrap(b, kb) + _wrap(c, kc)
    for a, b, c in itertools.product(
        ("~", "$HOME", "${HOME}"),
        ("/.ssh/", "/.ss*/", "/.s{sh,x}/"),
        ("config", "con*", "{config,id_rsa}"),
    )
    for ka, kb, kc in itertools.product(KINDS, repeat=3)
]


#: 오라클 — 하니스가 명령을 돌리는 바로 그 bash(Windows 는 Git Bash)
BASH = osdep.bash_path()


def _bash_words(home, words: list[str]) -> list[list[str]]:
    """진짜 bash 가 각 단어를 펼친 결과(``printf '%s\\n'``) — 임시 HOME 에서."""
    script = "".join(f"printf '%s\\n' {w}; echo __END__\n" for w in words)
    out = subprocess.run(
        # 스크립트는 stdin 으로 — 명령줄로 넘기면 Windows 의 길이 상한을 넘는다
        [BASH, "--noprofile", "--norc", "-s"],
        input=script,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "HOME": str(home)},
        cwd=str(home),
        check=True,
    ).stdout
    chunks = out.split("__END__\n")[: len(words)]
    return [c.splitlines() for c in chunks]


def _same_place(paths: list[str]) -> list[str]:
    """비교용으로 한 모양으로 — Git Bash 는 홈을 ``/c/Users/…`` 로 내놓는다(`osdep.native_path` 로 이 OS 의 모양,
    구분자·대소문자는 `os.path.normcase`·`normpath`). POSIX 에서는 그대로다."""
    return [os.path.normcase(os.path.normpath(osdep.native_path(p))) for p in paths]


@pytest.mark.skipif(
    not (BASH and os.path.exists(BASH)), reason="needs bash as the oracle"
)
def test_expansion_matches_bash(home):
    want = _bash_words(home, WORDS)
    for word, expected in zip(WORDS, want):
        got, _ = _confine._expand_word(
            word, _confine._quote_kinds(word), str(home), True, _confine._Budget()
        )
        assert _same_place(got) == _same_place(expected), word


def test_expansion_never_loses_a_judgement(home, monkeypatch):
    """펼치기 전 단어(v10.190.29 의 판정 — 펼치지 않고, ``$`` 든 단어는 버림)로 묻던 명령은 펼친 뒤에도 묻는다."""
    for word in WORDS:
        cmd = f"cat {word}"
        with monkeypatch.context() as m:
            m.setattr(_confine, "_IMPLAUSIBLE_IN_PATH", _confine._IMPLAUSIBLE_IN_TEXT)
            m.setattr(
                _confine,
                "shell_command_paths",
                lambda c: (_confine._extract_paths(c), []),
            )
            before = _verdict(cmd)
        if before == "ask":
            assert _verdict(cmd) == "ask", word
