"""시스템 프롬프트 Environment 절의 Shell 줄 (Linux·macOS — 글자 그대로)."""

from __future__ import annotations

import os

import pytest

from agent_cli.prompts.system_prompt import _build_environment_section

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX prompt line")


def test_the_shell_line_with_bash(monkeypatch):
    monkeypatch.setattr("agent_cli.jobs.SHELL", "/bin/bash")
    lines = _build_environment_section().split("\n")
    assert [ln for ln in lines if ln.startswith("- Shell:")] == [
        "- Shell: bash (`shell` runs commands through it)"
    ]


def test_the_shell_line_without_bash(monkeypatch):
    monkeypatch.setattr("agent_cli.jobs.SHELL", None)
    lines = _build_environment_section().split("\n")
    assert [ln for ln in lines if ln.startswith("- Shell:")] == [
        "- Shell: sh — there is no bash on this system, so no `[[ ]]`, no `<(…)` "
        "and no arrays"
    ]
