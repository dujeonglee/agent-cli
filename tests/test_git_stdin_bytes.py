"""스냅샷 저장소의 git 에 넘기는 표준 입력은 넘긴 글자 그대로의 바이트다 (세 OS 공통).

Windows 의 ``subprocess`` text 모드는 표준 입력의 ``\\n`` 을 ``\\r\\n`` 으로 바꾼다 — ``update-ref --stdin`` 은 그 ``\\r`` 을
값으로 읽어 거절했고(VM 실측 ``expected SP but got: ?``), 기준점 Clear·Undo·하위 저장소 기록이 Windows 에서 깨졌다.
POSIX 에서는 text 모드도 바꾸지 않았으므로 이 시험은 지금 값을 고정하고, Windows 에서는 고친 뒤에 통과한다.
"""

from __future__ import annotations

import hashlib

import pytest

from agent_cli.snapshot import GitSnapshot, git_available

pytestmark = pytest.mark.skipif(not git_available()[0], reason="git not installed")


def _blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@pytest.fixture
def store(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("a\n", encoding="utf-8")
    s = GitSnapshot(ws, min_interval_s=0)
    assert s.init("s-1"), s.reason
    return s


def test_hash_object_sees_the_text_as_given(store):
    text = "one\ntwo\n한글\n"
    got = store._git("hash-object", "--stdin", input=text).stdout.strip()
    assert got == _blob_id(text.encode("utf-8"))


def test_update_ref_from_stdin_takes_the_lines(store):
    head = store.head()
    r = store._git("update-ref", "--stdin", input=f"update refs/probe/x {head}\n")
    assert r.returncode == 0, r.stderr
    assert store._git("rev-parse", "refs/probe/x").stdout.strip() == head


def test_clear_and_undo_move_the_baseline(store):
    """Clear·Undo 는 ref 넷을 ``update-ref --stdin`` 한 트랜잭션으로 옮긴다 — Windows 에서 실패하던 길."""
    (store.workspace / "a.txt").write_text("changed\n", encoding="utf-8")
    done = store.clear()
    assert done is not None
    assert done[0][1] == "cleared"
    assert store.undo_clear() is True
