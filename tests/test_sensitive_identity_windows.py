"""Windows: 같은 파일의 다른 이름(`\\\\?\\`·자기 자신의 관리 공유 UNC)과 민감 경로 사전.

`resolve()` 는 ``\\\\?\\C:\\…`` 의 접두를 남기고 ``\\\\localhost\\C$\\…`` 를 ``C:\\`` 로 접지 않는다 — 이름으로는 같은 파일인지
알 수 없어, ``\\\\`` 로 시작하는 경로는 정체(볼륨·파일 id)로도 비교한다. 관리 공유를 못 여는 기계(CI 러너 등)에서는
UNC 시험을 건너뛴다. 정체 비교의 논리는 기계와 무관하게 `test_sensitive_identity.py` 가 stat 을 끼워 고정한다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli.tools._sensitive import sensitive_reason

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows path forms")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    f = home / ".ssh" / "config"
    f.write_text("Host x\n", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    return f.resolve()


def _admin_share(p) -> str:
    drive, rest = os.path.splitdrive(str(p))
    return f"\\\\localhost\\{drive[0]}${rest}"


def test_long_prefix_form_of_a_credential_file(cfg):
    assert sensitive_reason("\\\\?\\" + str(cfg)) == "credential directory ~/.ssh"


def test_long_prefix_form_of_an_ordinary_file_is_not_sensitive(cfg):
    other = cfg.parent.parent / "notes.txt"
    other.write_text("x\n", encoding="utf-8")
    assert sensitive_reason("\\\\?\\" + str(other)) is None


def test_admin_share_form_of_a_credential_file(cfg):
    unc = _admin_share(cfg)
    if not os.path.exists(unc):
        pytest.skip("the admin share \\\\localhost\\C$ is not reachable here")
    assert sensitive_reason(unc) == "credential directory ~/.ssh"
    assert sensitive_reason(_admin_share(cfg.parent / "new_key")) == (
        "credential directory ~/.ssh"
    )
