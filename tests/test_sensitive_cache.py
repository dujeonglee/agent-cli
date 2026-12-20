"""민감 경로 판정의 사전 풀기 횟수 (세 OS 공통).

판정 한 번은 경로 자신과 사전 항목들(폴더·파일)을 `canonical`(expanduser + resolve)로 풀어 비교한다. 사전 쪽 풀기가
판정 시간의 대부분이다(Mac 1.0 ms 중 0.95 ms, VM 6.7 ms).
"""

from __future__ import annotations

import pytest

from agent_cli.tools import _sensitive

ENTRIES = len(_sensitive._DIRS) + len(_sensitive._FILES)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = (tmp_path / "home").resolve()
    (h / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


@pytest.fixture
def canon_calls(monkeypatch):
    calls: list[str] = []
    real = _sensitive.canonical

    def counting(p):
        calls.append(str(p))
        return real(p)

    monkeypatch.setattr(_sensitive, "canonical", counting)
    return calls


def test_every_judgement_resolves_the_whole_dictionary(home, tmp_path, canon_calls):
    plain = tmp_path / "ws" / "a.py"
    _sensitive.sensitive_reason(plain)
    canon_calls.clear()
    assert _sensitive.sensitive_reason(plain) is None
    assert len(canon_calls) == 1 + ENTRIES
