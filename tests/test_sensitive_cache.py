"""민감 경로 판정의 사전 캐시 (세 OS 공통).

판정 한 번은 경로 자신과 사전 항목들을 `canonical`(expanduser + resolve)로 풀어 비교한다. 사전 쪽 풀기가 판정 시간의
대부분이라(Mac 1.0 ms 중 0.95 ms, VM 6.7 ms) 풀어 둔 값을 지문으로 지킨다 — 지문(HOME, 조상 폴더의 dev·ino·mtime,
항목 자신의 dev·ino)이 같으면 다시 풀지 않는다. 바뀌는 경우마다 "캐시 없이 푼 판정과 같은 답" 을 단언한다.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from agent_cli.tools import _sensitive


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


def _uncached(path, monkeypatch) -> str | None:
    """참조 — 캐시 없이 사전을 매번 푼 판정."""
    with monkeypatch.context() as m:
        m.setattr(
            _sensitive,
            "_dictionary",
            lambda: {e: _sensitive.canonical(e) for e in _sensitive._ENTRIES},
        )
        return _sensitive.sensitive_reason(path)


def _same(paths, monkeypatch) -> None:
    for p in paths:
        assert _sensitive.sensitive_reason(p) == _uncached(p, monkeypatch), p


def _link(link, target) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        r = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            check=False,
        )
        if r.returncode != 0:
            pytest.skip("neither a symbolic link nor a junction can be made here")


def _unlink(link) -> None:
    if os.name == "nt" and not os.path.islink(link):
        os.rmdir(link)  # 정션
    else:
        os.unlink(link)


def _aws_folder(root, name):
    d = root / name / "aws"
    d.mkdir(parents=True)
    (d / "credentials").write_text("x\n", encoding="utf-8")
    return d


def test_an_unchanged_fingerprint_resolves_only_the_path(home, tmp_path, canon_calls):
    plain = tmp_path / "ws" / "a.py"
    _sensitive.sensitive_reason(plain)
    canon_calls.clear()
    assert _sensitive.sensitive_reason(plain) is None
    assert canon_calls == [str(plain)]


def test_a_link_made_later(home, tmp_path, monkeypatch):
    """(1) 첫 판정 뒤에 ``~/.aws`` 가 다른 폴더를 가리키는 링크로 생긴다."""
    elsewhere = _aws_folder(tmp_path, "elsewhere")
    first = elsewhere / "credentials"
    assert _sensitive.sensitive_reason(first) is None
    _link(home / ".aws", elsewhere)
    _same([first, home / ".aws" / "credentials"], monkeypatch)
    assert _sensitive.sensitive_reason(first) == "credential directory ~/.aws"


def test_a_home_change(home, tmp_path, monkeypatch):
    """(2) HOME 이 바뀐다."""
    _sensitive.sensitive_reason(home / "x")
    other = (tmp_path / "home2").resolve()
    (other / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(other))
    monkeypatch.setenv("USERPROFILE", str(other))
    _same([other / ".ssh" / "config", home / ".ssh" / "config"], monkeypatch)
    assert _sensitive.sensitive_reason(other / ".ssh" / "config") == (
        "credential directory ~/.ssh"
    )


def _target_side_chain(home, tmp_path):
    """``~/.aws -> <data>/secrets/aws``, ``<data>/secrets -> <vol>/A`` — 대상 쪽 중간에 링크."""
    a = _aws_folder(tmp_path / "vol", "A").parent
    (tmp_path / "data").mkdir()
    _link(tmp_path / "data" / "secrets", a)
    _link(home / ".aws", tmp_path / "data" / "secrets" / "aws")
    return tmp_path / "data" / "secrets"


def test_a_target_side_link_moved_to_another_folder(home, tmp_path, monkeypatch):
    """(3) 대상 쪽 중간 링크를 다른 폴더로 바꿔 끼운다 — ``~`` 쪽 조상 폴더의 mtime 은 그대로."""
    middle = _target_side_chain(home, tmp_path)
    by_name = home / ".aws" / "credentials"
    assert _sensitive.sensitive_reason(by_name) == "credential directory ~/.aws"
    b = _aws_folder(tmp_path / "vol", "B").parent
    _unlink(middle)
    _link(middle, b)
    _same(
        [
            by_name,
            b / "aws" / "credentials",
            tmp_path / "vol" / "A" / "aws" / "credentials",
        ],
        monkeypatch,
    )
    assert _sensitive.sensitive_reason(by_name) == "credential directory ~/.aws"


def test_a_target_side_link_renamed_to_the_same_folder(home, tmp_path, monkeypatch):
    """(4) 대상 쪽 중간 링크를 같은 폴더의 다른 이름(링크를 한 번 더 거친 길)으로 바꿔 끼운다."""
    middle = _target_side_chain(home, tmp_path)
    by_name = home / ".aws" / "credentials"
    assert _sensitive.sensitive_reason(by_name) == "credential directory ~/.aws"
    alias = tmp_path / "alias"
    _link(alias, tmp_path / "vol" / "A")
    _unlink(middle)
    _link(middle, alias)
    _same([by_name, tmp_path / "vol" / "A" / "aws" / "credentials"], monkeypatch)
    assert _sensitive.sensitive_reason(by_name) == "credential directory ~/.aws"


def test_an_entry_folder_removed_and_made_again(home, tmp_path, monkeypatch):
    """(5) 항목 폴더를 지우고 다시 만든다 — 진짜 폴더로, 그다음 다른 곳을 가리키는 링크로."""
    by_name = home / ".ssh" / "config"
    assert _sensitive.sensitive_reason(by_name) == "credential directory ~/.ssh"
    shutil.rmtree(home / ".ssh")
    (home / ".ssh").mkdir()
    _same([by_name], monkeypatch)
    shutil.rmtree(home / ".ssh")
    keys = tmp_path / "keys"
    keys.mkdir()
    _link(home / ".ssh", keys)
    _same([by_name, keys / "config"], monkeypatch)
    assert _sensitive.sensitive_reason(keys / "config") == "credential directory ~/.ssh"


def test_an_entry_that_appears(home, tmp_path, monkeypatch):
    """(6) 없던 항목(``~/.kube``)이 진짜 폴더로 생긴다 — 이름이 그대로라 원래 맞지만 지문도 바뀐다."""
    by_name = home / ".kube" / "config"
    assert _sensitive.sensitive_reason(by_name) == "credential directory ~/.kube"
    before = _sensitive._dictionary_cache
    (home / ".kube").mkdir()
    _same([by_name], monkeypatch)
    assert _sensitive._dictionary_cache is not before
