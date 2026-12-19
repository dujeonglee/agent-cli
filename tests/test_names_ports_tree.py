"""듣는 소켓·업로드 이름·폴더 지우기의 OS 값 (Windows 3단계 차례 3-8).

- `osdep.prepare_listener`: Windows 는 ``SO_EXCLUSIVEADDRUSE`` — 같은 포트에 두 번째 방이 바인드되지 않는다(POSIX 는
  ``SO_REUSEADDR`` 로도 OS 가 거절한다 — ``tests/test_names_ports_tree_now.py``).
- `osdep.file_name_problem`: Windows 는 못 쓰는 글자·끝의 점·공백·장치 이름을 까닭으로 돌려주고, 두 업로드가 400 으로
  거절한다. POSIX 는 언제나 None.
- `osdep.remove_tree`: Windows 는 읽기 전용 파일(Git 저장소의 객체)이 든 폴더도 지운다.
"""

from __future__ import annotations

import os
import stat
import sys

import pytest
from fastapi.testclient import TestClient

from agent_cli import osdep
from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, bind_listener, create_app

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 값")
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


@pytest.fixture
def client(tmp_path):
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = tmp_path.resolve()
    return TestClient(create_app(server), base_url="http://localhost")


@posix
@pytest.mark.parametrize("name", ["a:b.txt", "CON", "x.", "x ", "a?b", "ok.txt"])
def test_posix_has_no_file_name_problem(name):
    assert osdep.file_name_problem(name) is None


@windows
@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("a:b.png", True),
        ("a?b", True),
        ("a<b", True),
        ('a"b', True),
        ("a|b", True),
        ("a*b", True),
        ("tab\tx", True),
        ("x.", True),
        ("x ", True),
        ("CON", True),
        ("con.txt", True),
        ("NUL", True),
        ("com1.log", True),
        ("LPT9", True),
        ("1700-CON", False),
        ("CONSOLE.txt", False),
        ("ok.png", False),
        ("한글 이름.png", False),
    ],
)
def test_windows_file_name_problems(name, bad):
    assert (osdep.file_name_problem(name) is not None) is bad


@windows
def test_a_second_listener_on_the_same_port_is_refused():
    first = bind_listener("127.0.0.1", 0)
    first.listen(1)
    try:
        with pytest.raises(OSError):
            bind_listener("127.0.0.1", first.getsockname()[1]).close()
    finally:
        first.close()


@windows
@pytest.mark.parametrize("name", ["a:b.txt", "CON", "x.", "a?b.txt"])
def test_a_workspace_upload_refuses_a_name_windows_cannot_keep(client, tmp_path, name):
    r = client.post(f"/api/workspace/upload?token=testtoken&name={name}", content=b"x")
    assert r.status_code == 400
    assert r.json()["detail"] == "invalid filename"


@windows
def test_a_workspace_upload_checks_every_path_segment(client, tmp_path):
    r = client.post(
        "/api/workspace/upload?token=testtoken&name=CON/a.txt", content=b"x"
    )
    assert r.status_code == 400


@windows
def test_a_media_upload_refuses_a_name_windows_cannot_keep(client, tmp_path):
    r = client.post("/api/media/upload?token=testtoken&name=a?b.png", content=b"x")
    assert r.status_code == 400
    assert r.json()["detail"] == "invalid filename"
    assert not (tmp_path / ".agent-cli" / "tmp" / "uploads").exists()


@windows
def test_a_folder_with_a_read_only_file_is_deleted(client, tmp_path):
    d = tmp_path / "repo" / ".git" / "objects"
    d.mkdir(parents=True)
    f = d / "ab"
    f.write_bytes(b"x")
    os.chmod(f, stat.S_IREAD)
    r = client.post("/api/workspace/delete?token=testtoken", json={"paths": ["repo"]})
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == ["repo"]
    assert not (tmp_path / "repo").exists()
