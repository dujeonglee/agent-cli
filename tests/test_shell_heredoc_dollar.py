"""셸이 보지 않는 글(here-doc 본문·줄 주석)의 ``$`` 든 단어 (세 OS 공통).

셸 단어의 ``$`` 는 bash 규칙대로 뒤에 변수 이름이 올 때만 변수로 본다(``C$/`` 는 글자). here-doc 본문과 줄 주석은
셸이 펼치지 않는 글이라 지금 판정 그대로다 — 본문의 vim·awk·perl 정규식(``/,$/``·``/[[:space:]]$/``)이 경로로
잡혀 작업 폴더 밖 확인을 띄우지 않는다. 측정 기록에서 거름을 어디서나 좁혔을 때 새로 확인이 떴던 한 건(vim 본문)과
항목만 늘었던 네 건의 모양을 고정한다.
"""

from __future__ import annotations

import pytest

from agent_cli import confirm
from agent_cli.tools import _confine, shell


@pytest.fixture
def ws(tmp_path, monkeypatch):
    w = tmp_path / "ws"
    w.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(w))
    monkeypatch.setenv("AGENT_CLI_DANGEROUS_SHELL_CONFIRM", "0")
    monkeypatch.chdir(w)
    monkeypatch.setattr(confirm, "answerable", lambda: False)
    return w


def test_a_vim_script_in_a_heredoc_is_not_asked(ws):
    cmd = "cat > p1.vim <<'S'\n:%s/[0-9]*$//\n:normal /,$/\n:x\nS\nvim -Es t.txt -S p1.vim"
    assert shell._guard(cmd) is None
    assert _confine.extract_shell_paths(cmd) == []


#: 본문·주석의 ``$`` 든 단어(거름을 어디서나 좁히면 잡히는 것)와 같은 명령의 다른 단어
CASES = [
    "cd /tmp && cat > chk.awk <<'EOF'\n{ if ($0 ~ /[[:space:]]$/) print }\nEOF",
    '# test showed "/ /ge<CR>a bb$" as typed text\nvim -es -c x t.txt',
    "# :%s/ //ge then :s/x$/y/g\nvim -es -c x t.txt",
    "cat << 'PYEOF' > x.pl\n$s =~ /,$/;\n$u =~ /\\btotal\\b/;\nPYEOF",
]


def _before(cmd: str, monkeypatch) -> list[str]:
    """v10.190.29 의 판정 — 펼치지 않고, ``$`` 든 단어는 어디서나 버린다(이 명령들에는 펼칠 것이 없다)."""
    with monkeypatch.context() as m:
        m.setattr(_confine, "_IMPLAUSIBLE_IN_PATH", _confine._IMPLAUSIBLE_IN_TEXT)
        return _confine._extract_paths(cmd)


@pytest.mark.parametrize("cmd", CASES)
def test_dollar_words_in_heredoc_bodies_and_comments_stay_out(ws, cmd, monkeypatch):
    """뽑는 경로가 v10.190.29 와 같다 — OS 마다의 판정(Windows 는 ``//ge`` 를 프로그램 스위치로 본다)은 그대로."""
    assert _confine.extract_shell_paths(cmd) == _before(cmd, monkeypatch)
