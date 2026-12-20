"""Windows: 같은 파일의 다른 이름(`\\\\?\\`·자기 자신의 관리 공유 UNC)과 민감 경로 사전.

`resolve()` 는 ``\\\\?\\C:\\…`` 의 접두를 남기고 ``\\\\localhost\\C$\\…`` 를 ``C:\\`` 로 접지 않는다 — 이름으로 비교하는
사전을 그냥 지나간다. 관리 공유를 못 여는 기계(CI 러너 등)에서는 UNC 시험을 건너뛴다.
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
    assert sensitive_reason("\\\\?\\" + str(cfg)) is None


def test_admin_share_form_of_a_credential_file(cfg):
    unc = _admin_share(cfg)
    if not os.path.exists(unc):
        pytest.skip("the admin share \\\\localhost\\C$ is not reachable here")
    assert sensitive_reason(unc) is None
