"""웹 📁 서랍의 지우기와 Windows 의 ``NUL`` 파일.

Git Bash 의 ``> NUL`` 은 작업 폴더에 진짜 파일 ``NUL`` 을 남긴다. 보통 경로로는 그 이름이 NUL 장치로 풀려 지워지지
않는다(``WinError 87``) — ``\\\\?\\`` 접두로만 그 파일을 연다. 낱개 파일 지우기도 폴더 지우기(`osdep.remove_tree`)와
같은 경로 풀이로 지운다(`osdep.remove_file`, v10.190.31).
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from agent_cli import osdep
from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, create_app

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows device names")


@pytest.fixture
def client(tmp_path):
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = tmp_path.resolve()
    return TestClient(create_app(server), base_url="http://localhost")


def test_a_nul_file_alone(client, tmp_path):
    nul = "\\\\?\\" + str(tmp_path.resolve() / "NUL")
    with open(nul, "w", encoding="utf-8") as f:
        f.write("x\\n")
    r = client.post("/api/workspace/delete?token=testtoken", json={"paths": ["NUL"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"deleted": ["NUL"], "errors": []}
    assert not os.path.exists(nul)


@pytest.mark.parametrize("name", ["NUL", "aux"])
def test_a_folder_named_like_a_device(client, tmp_path, name):
    folder = "\\\\?\\" + str(tmp_path.resolve() / name)
    os.mkdir(folder)
    with open(folder + "\\in.txt", "w", encoding="utf-8") as f:
        f.write("x\n")
    r = client.post("/api/workspace/delete?token=testtoken", json={"paths": [name]})
    assert r.json() == {"deleted": [name], "errors": []}
    assert not os.path.exists(folder)


def test_remove_tree_on_a_folder_named_like_a_device(tmp_path):
    folder = tmp_path.resolve() / "aux"
    os.mkdir("\\\\?\\" + str(folder))
    osdep.remove_tree(folder)
    assert not os.path.exists("\\\\?\\" + str(folder))
