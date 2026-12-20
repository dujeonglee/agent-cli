"""민감 경로 사전의 정체 비교 (세 OS 공통 — stat 을 끼워 고정한다).

이름으로는 같은 파일인지 알 수 없는 경로(`osdep.identity_compared` — Windows 의 ``\\\\`` 로 시작하는 경로)는 경로
자신과 조상들의 정체 ``(볼륨, 파일 id)`` 를 사전의 폴더·파일의 정체와 비교한다. 정체를 못 얻은 자리가 있으면
묻는다. 그 밖의 경로(로컬 드라이브·POSIX 전부)는 정체를 한 번도 보지 않는다.
"""

from __future__ import annotations

import pytest

from agent_cli import osdep
from agent_cli.tools import _sensitive
from agent_cli.tools._sensitive import sensitive_reason


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = (tmp_path / "home").resolve()
    (h / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


@pytest.fixture
def ids(monkeypatch):
    """정체를 끼운다 — ``{경로: 정체}``, 적지 않은 자리는 없음(None). 정체를 본 경로를 ``seen`` 에 남긴다."""
    table: dict[str, tuple] = {}
    seen: list[str] = []

    def fake(p):
        seen.append(str(p))
        return table.get(str(p))

    monkeypatch.setattr(_sensitive, "_identity", fake)
    return table, seen


@pytest.fixture
def by_identity(monkeypatch):
    """이 시험의 경로를 정체로 봐야 하는 경로로 친다(Windows 의 ``\\\\`` 경로 자리)."""
    monkeypatch.setattr(osdep, "identity_compared", lambda resolved: True)


def test_an_alias_under_a_credential_directory(home, tmp_path, ids, by_identity):
    table, _ = ids
    alias = tmp_path / "share" / "config"
    table[str(home / ".ssh")] = (7, 10)
    table[str(alias.parent)] = (7, 10)
    table[str(alias)] = (7, 11)
    assert sensitive_reason(alias) == "credential directory ~/.ssh"


def test_a_new_file_in_an_alias_of_a_credential_directory(
    home, tmp_path, ids, by_identity
):
    table, _ = ids
    alias = tmp_path / "share" / "authorized_keys"
    table[str(home / ".ssh")] = (7, 10)
    table[str(alias.parent)] = (7, 10)
    assert sensitive_reason(alias) == "credential directory ~/.ssh"


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (".netrc", "credential file ~/.netrc"),
        (
            ".agent-cli/config.json",
            "agent-cli's own config `~/.agent-cli/config.json` (api_key, extra_headers)",
        ),
    ],
)
def test_an_alias_of_a_credential_file(home, tmp_path, ids, by_identity, entry, reason):
    table, _ = ids
    alias = tmp_path / "share" / "plain.txt"
    table[str(home / entry)] = (7, 20)
    table[str(alias.parent)] = (7, 30)
    table[str(alias)] = (7, 20)
    assert sensitive_reason(alias) == reason


def test_every_identity_known_and_none_matches(home, tmp_path, ids, by_identity):
    table, _ = ids
    alias = tmp_path / "share" / "plain.txt"
    table[str(home / ".ssh")] = (7, 10)
    table[str(alias.parent)] = (7, 30)
    table[str(alias)] = (7, 31)
    assert sensitive_reason(alias) is None


@pytest.mark.parametrize("unknown_at", ["self", "parent"])
def test_an_identity_that_cannot_be_had_asks(
    home, tmp_path, ids, by_identity, unknown_at
):
    """stat 오류(없음 말고)·id 0 은 빈 튜플 — 그 자리가 자격증명 폴더일 수 있어 묻는다."""
    table, _ = ids
    alias = tmp_path / "share" / "plain.txt"
    table[str(home / ".ssh")] = (7, 10)
    table[str(alias.parent)] = () if unknown_at == "parent" else (7, 30)
    table[str(alias)] = () if unknown_at == "self" else (7, 31)
    assert sensitive_reason(alias) == _sensitive._IDENTITY_UNKNOWN


def test_nothing_there_is_not_asked(home, tmp_path, ids, by_identity):
    """닿지 않는 서버·없는 경로 — 읽을 것도 쓸 자리도 없어 도구가 어차피 실패한다."""
    table, _ = ids
    table[str(home / ".ssh")] = (7, 10)
    assert sensitive_reason(tmp_path / "gone" / "x.txt") is None


def test_the_name_rules_come_first(home, ids, by_identity):
    _, seen = ids
    assert sensitive_reason(home / ".ssh" / "config") == "credential directory ~/.ssh"
    assert seen == []


def test_ordinary_paths_never_look_at_identities(home, tmp_path, ids):
    """로컬 드라이브(Windows)·POSIX 의 경로 — 정체를 한 번도 보지 않는다(stat 0)."""
    _, seen = ids
    (tmp_path / "w").mkdir()
    for p in (tmp_path / "w" / "a.txt", tmp_path / "w", home / "docs" / "n.md"):
        assert sensitive_reason(p) is None
    assert seen == []
