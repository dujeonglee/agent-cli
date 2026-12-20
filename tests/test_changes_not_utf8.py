"""Changes 패널의 diff — UTF-8 이 아닌 파일 (세 OS, 3-9c).

종전 POSIX 는 git diff 출력을 text 모드로 풀다 ``UnicodeDecodeError`` 가 `change_diff` 밖으로 올라와 `/api/changes/diff` 가
500 이었다(화면은 "✗ diff failed"). 이제 다른 diff 실패와 같은 400 + 한 문장(화면은 "✗ " + 그 문장). Windows 는 같은
오류가 subprocess 의 읽는 스레드에서 삼켜져 이 길에 오지 않는다 — 거기는 여전히 ``git diff failed``(이 시험은 POSIX 만).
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
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값"),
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
    client = TestClient(
        create_app(server), base_url="http://localhost", raise_server_exceptions=False
    )
    yield store, client
    reset_snapshot()


SENTENCE = "kr.txt is not UTF-8 text — its changes cannot be shown."


def test_change_diff_says_the_file_is_not_utf8(room):
    store, _ = room
    assert store.change_diff("kr.txt") == (None, SENTENCE)


def test_the_web_answers_400_with_the_sentence(room):
    _, client = room
    r = client.get("/api/changes/diff?path=kr.txt&token=testtoken")
    assert r.status_code == 400 and r.json() == {"detail": SENTENCE}
