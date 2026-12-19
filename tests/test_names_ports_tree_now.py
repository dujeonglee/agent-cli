"""듣는 소켓·업로드 이름·폴더 지우기 — POSIX 의 지금 값 고정 (Windows 3단계 차례 3-8).

셋 다 Windows 에서만 달라진다(`osdep.prepare_listener`·`file_name_problem`·`remove_tree`). POSIX 에서는 지금처럼:
이미 누가 듣는 포트에 다시 바인드하면 거절, 업로드는 `:`·`CON`·끝의 점이 든 이름도 받아들임, 읽기 전용 파일이 든
폴더도 지워짐. 이 고정은 Windows 판이 들어와도 뒤집히지 않는다.
"""

from __future__ import annotations

import io
import os
import stat
import sys

import pytest
from fastapi.testclient import TestClient

from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, bind_listener, create_app

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX 의 값")


@pytest.fixture
def client(tmp_path):
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = tmp_path.resolve()
    return TestClient(create_app(server), base_url="http://localhost")


def test_a_port_someone_listens_on_is_refused():
    first = bind_listener("127.0.0.1", 0)
    first.listen(1)
    try:
        with pytest.raises(OSError):
            bind_listener("127.0.0.1", first.getsockname()[1]).close()
    finally:
        first.close()


@pytest.mark.parametrize("name", ["a:b.txt", "CON", "x.", "a?b.txt"])
def test_a_workspace_upload_takes_the_name_as_given(client, tmp_path, name):
    r = client.post(f"/api/workspace/upload?token=testtoken&name={name}", content=b"x")
    assert r.status_code == 200, r.text
    assert (tmp_path / name).read_bytes() == b"x"


def test_a_media_upload_takes_the_name_as_given(client, tmp_path):
    pil = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    pil.new("RGB", (4, 4)).save(buf, format="PNG")
    r = client.post(
        "/api/media/upload?token=testtoken&name=a:b.png", content=buf.getvalue()
    )
    assert r.status_code == 200, r.text
    assert r.json()["path"].endswith("-a:b.png")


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
