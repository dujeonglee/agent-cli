"""경로 정책 — 지금 값 고정 (osdep 1단계 이음매 6, 조사 N6-1·N6-2 와 대소문자 접기).

민감 경로 비교는 디렉터리 경계를 문자열 ``/`` 로 본다(형제 이름은 갈린다). 대소문자는 darwin 에서만
접는다 — 판정은 부를 때의 ``sys.platform`` 이다. Environment 절의 작업 디렉터리 줄은 ``str(Path.cwd())``
그대로다. (`display_path` 의 지금 값은 ``test_oversized_observation.py::TestDisplayPath`` 가 이미 본다.)
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agent_cli.prompts.system_prompt import _build_environment_section
from agent_cli.tools._sensitive import sensitive_reason

HOME = Path.home()


def test_a_credential_directory_does_not_cover_a_sibling_with_a_longer_name():
    assert sensitive_reason("~/.ssh/notes.txt") == "credential directory ~/.ssh"
    assert sensitive_reason("~/.sshx/notes.txt") is None


def test_the_workspace_config_tail_needs_a_whole_directory_name():
    assert sensitive_reason("/nowhere/proj/.agent-cli/config.json") is not None
    assert sensitive_reason("/nowhere/proj/my.agent-cli/config.json") is None


def test_case_is_folded_on_darwin(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert sensitive_reason(f"{HOME}/.SSH/notes.txt") == "credential directory ~/.ssh"
    assert sensitive_reason("/nowhere/ID_RSA") == "secret-key filename pattern `id_rsa`"


@pytest.mark.skipif(sys.platform == "win32", reason="Linux 의 값 — Windows 는 접는다")
def test_case_is_kept_elsewhere(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert sensitive_reason(f"{HOME}/.SSH/notes.txt") is None
    assert sensitive_reason("/nowhere/ID_RSA") is None
    assert sensitive_reason("/nowhere/id_rsa") == "secret-key filename pattern `id_rsa`"


def test_the_working_directory_line_is_the_cwd_as_str():
    lines = _build_environment_section().splitlines()
    assert f"- Working directory: {Path.cwd()}" in lines
