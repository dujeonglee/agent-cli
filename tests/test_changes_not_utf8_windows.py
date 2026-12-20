"""Changes 패널의 diff — UTF-8 이 아닌 파일, Windows 의 지금 값 (3-9c).

POSIX 는 한 문장(`test_changes_not_utf8.py`). Windows 는 git 출력을 푸는 실패가 subprocess 의 읽는 스레드에서 삼켜져
`change_diff` 까지 예외가 오지 않고 "returncode 0 인데 stdout 이 None" 으로 돌아온다 — 그 표식은 디코딩 말고 다른 읽기
실패에서도 나올 수 있어 문장을 짐작하지 않고 ``git diff failed`` 로 둔다.
"""

from __future__ import annotations

import sys

import pytest
from fastapi.testclient import TestClient

from agent_cli.render.web import WebRenderer
from agent_cli.snapshot import get_snapshot, git_available, reset_snapshot
from agent_cli.web.server import WebServer, create_app

pytestmark = [
    pytest.mark.skipif(not git_available()[0], reason="git not installed"),
    pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값"),
]


@pytest.fixture
def room(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("a\n", encoding="utf-8")
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = ws.resolve()
    reset_snapshot()
    store = get_snapshot(ws, create=True, session_id="sess-1")
    assert store.enabled, store.reason
    (ws / "kr.txt").write_bytes("한글\n".encode("cp949"))
    yield store, TestClient(create_app(server), base_url="http://localhost")
    reset_snapshot()


def test_change_diff_says_git_diff_failed(room):
    store, _ = room
    assert store.change_diff("kr.txt") == (None, "git diff failed")


def test_the_web_answers_400(room):
    _, client = room
    r = client.get("/api/changes/diff?path=kr.txt&token=testtoken")
    assert r.status_code == 400 and r.json() == {"detail": "git diff failed"}
