"""Windows: 시스템 프롬프트 Environment 절의 Shell 줄.

`shell` 은 Windows 에서 Git Bash 로 명령을 돌린다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli.prompts.system_prompt import _build_environment_section

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows prompt line")


def test_the_shell_line_on_windows(monkeypatch):
    monkeypatch.setattr("agent_cli.jobs.SHELL", "C:/Program Files/Git/bin/bash.exe")
    assert "- Shell: bash (`shell` runs commands through it)\n" in (
        _build_environment_section() + "\n"
    )
