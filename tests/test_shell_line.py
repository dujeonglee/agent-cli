"""시스템 프롬프트 Environment 절의 Shell 줄.

Linux·macOS 는 글자 그대로(지금과 같다). Windows 판 줄(osdep/windows.py 의 `shell_line`)은 Windows 에서만 불리지만,
모델이 읽는 글이라 표기 가드를 어느 OS 의 CI 에서든 지나야 한다 — 그 줄을 소스에서 읽어 Environment 절에 끼워 넣고
가드의 판정(`tests/test_prompt_notation.py`)을 그대로 건다.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

import agent_cli
from agent_cli import osdep
from agent_cli.prompts.system_prompt import _build_environment_section
from tests import test_prompt_notation as notation

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX prompt line")


def _windows_shell_line() -> str:
    """Windows 판 `shell_line` 의 문장 — 그 모듈은 Windows 에서만 들여올 수 있어 소스에서 읽는다."""
    src = (Path(agent_cli.__file__).parent / "osdep" / "windows.py").read_text(
        encoding="utf-8"
    )
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name == "shell_line":
            return ast.literal_eval(node.body[-1].value)
    raise AssertionError("osdep/windows.py has no shell_line")


@posix_only
def test_the_shell_line_with_bash(monkeypatch):
    monkeypatch.setattr("agent_cli.jobs.SHELL", "/bin/bash")
    lines = _build_environment_section().split("\n")
    assert [ln for ln in lines if ln.startswith("- Shell:")] == [
        "- Shell: bash (`shell` runs commands through it)"
    ]


@posix_only
def test_the_shell_line_without_bash(monkeypatch):
    monkeypatch.setattr("agent_cli.jobs.SHELL", None)
    lines = _build_environment_section().split("\n")
    assert [ln for ln in lines if ln.startswith("- Shell:")] == [
        (
            "- Shell: sh — there is no bash on this system, so no `[[ ]]`, no "
            "`<(…)` and no arrays"
        )
    ]


def test_the_windows_shell_line_passes_the_notation_guards(monkeypatch):
    line = _windows_shell_line()
    monkeypatch.setattr("agent_cli.jobs.SHELL", "/bin/bash")
    monkeypatch.setattr(osdep, "shell_line", lambda: line)
    section = _build_environment_section()
    assert line in section
    lines = list(notation._lines(section))
    assert not [ln for ln in lines if notation._BARE.search(ln)]
    assert not [ln for ln in lines if notation._QUOTED.search(ln)]
    assert not [ln for ln in lines if notation._QUOTED_ID.search(ln)]
    assert not [
        ln
        for ln in lines
        if notation._QUOTED_PATH.search(
            notation._DQ_SPAN.sub("", notation._CODE_SPAN.sub("", ln))
        )
    ]
    assert not [ln for ln in lines if notation._CALL.search(ln)]
    assert notation.caps_emphasis(section) == []
