"""Windows: 웹 📁 서랍의 지우기와 링크 — 정션·폴더 심볼릭 링크·파일 심볼릭 링크.

링크는 링크로 지운다 — 가리키는 곳은 그대로(v10.190.32). 심볼릭 링크는 권한(개발자 모드·관리자)이 있어야 만들어진다 —
못 만들면 그 경우만 건너뛴다. 정션은 권한 없이 된다.
"""

from __future__ import annotations

import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from agent_cli import osdep
from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, create_app

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows links")


@pytest.fixture
def ws(tmp_path):
    w = (tmp_path / "ws").resolve()
    out = (tmp_path / "outside").resolve()
    (w / "real").mkdir(parents=True)
    (w / "real" / "k.txt").write_text("x\n", encoding="utf-8")
    (w / "f.txt").write_text("x\n", encoding="utf-8")
    (out / "od").mkdir(parents=True)
    (out / "od" / "p.txt").write_text("x\n", encoding="utf-8")
    return w, out


@pytest.fixture
def client(ws):
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = ws[0]
    return TestClient(create_app(server), base_url="http://localhost")


def _junction(link, target) -> None:
    r = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    if r.returncode != 0:
        pytest.skip("a junction cannot be made here")


def _symlink(link, target, *, folder: bool) -> None:
    try:
        os.symlink(target, link, target_is_directory=folder)
    except OSError:
        pytest.skip("symbolic links need a privilege here")


def _post(client, rel):
    return client.post("/api/workspace/delete?token=testtoken", json={"paths": [rel]})


def test_a_junction_inside_is_deleted_as_a_link(client, ws):
    w, _ = ws
    _junction(w / "jin", w / "real")
    assert _post(client, "jin").json() == {"deleted": ["jin"], "errors": []}
    assert (w / "real" / "k.txt").exists() and not os.path.lexists(w / "jin")


def test_a_junction_pointing_out_is_deleted_as_a_link(client, ws):
    w, out = ws
    _junction(w / "jout", out / "od")
    assert _post(client, "jout").json() == {"deleted": ["jout"], "errors": []}
    assert (out / "od" / "p.txt").exists() and not os.path.lexists(w / "jout")


def test_a_path_through_a_junction_pointing_out_is_refused(client, ws):
    w, out = ws
    _junction(w / "jout", out / "od")
    assert _post(client, "jout/p.txt").status_code == 400
    assert (out / "od" / "p.txt").exists()


def test_a_folder_symlink_inside_is_deleted_as_a_link(client, ws):
    w, _ = ws
    _symlink(w / "sin", w / "real", folder=True)
    assert _post(client, "sin").json() == {"deleted": ["sin"], "errors": []}
    assert (w / "real" / "k.txt").exists() and not os.path.lexists(w / "sin")


def test_a_file_symlink_inside_is_deleted_as_a_link(client, ws):
    w, _ = ws
    _symlink(w / "fin", w / "f.txt", folder=False)
    assert _post(client, "fin").json() == {"deleted": ["fin"], "errors": []}
    assert (w / "f.txt").exists() and not os.path.lexists(w / "fin")


def test_a_plain_folder_and_file_are_not_links(ws):
    w, _ = ws
    assert not osdep.is_link(w / "real") and not osdep.is_link(w / "f.txt")
