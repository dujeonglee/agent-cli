"""Windows: 시스템 프롬프트 Environment 절의 Shell 줄.

`shell` 은 Windows 에서 Git Bash 로 명령을 돌린다 — 줄은 그 사실과 cmd·PowerShell 습관(``\\`` 경로·``> NUL``·``/F``)이
조용히 틀리는 세 가지를 말한다(v10.190.33, 측정한 문장 글자 그대로).
"""

from __future__ import annotations

import os

import pytest

from agent_cli.prompts.system_prompt import _build_environment_section

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows prompt line")

#: 측정한 문장(probe-shell-note 8c4dc29d) — 한 글자도 바꾸지 않는다
MEASURED = (
    "- Shell: bash — on Windows this is Git Bash, not cmd or PowerShell "
    "(`shell` runs commands through it). Write paths with `/` (`C:/x` or "
    "`/c/x`; a `\\` is an escape character and disappears), discard output "
    "with `/dev/null` (`NUL` creates a file named NUL), and give a Windows "
    "program's switch as `//F` (a single `/F` is turned into a path)."
)


def test_the_shell_line_on_windows(monkeypatch):
    monkeypatch.setattr("agent_cli.jobs.SHELL", "C:/Program Files/Git/bin/bash.exe")
    lines = _build_environment_section().split("\n")
    assert [ln for ln in lines if ln.startswith("- Shell:")] == [MEASURED]
