"""웹 📁 서랍의 지우기와 링크 (세 OS 공통 — POSIX 심볼릭 링크).

서랍의 트리는 항목을 링크 이름(어휘적 경로)으로 보인다. 지우기는 경로를 먼저 풀어(resolve) 판정한다.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, create_app

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symbolic links")


@pytest.fixture
def ws(tmp_path):
    w = (tmp_path / "ws").resolve()
    out = (tmp_path / "outside").resolve()
    (w / "real").mkdir(parents=True)
    (w / "real" / "k.txt").write_text("x\n", encoding="utf-8")
    (w / "f.txt").write_text("x\n", encoding="utf-8")
    (out / "od").mkdir(parents=True)
    (out / "od" / "p.txt").write_text("x\n", encoding="utf-8")
    (out / "o.txt").write_text("x\n", encoding="utf-8")
    os.symlink(w / "real", w / "dlink_in")
    os.symlink(w / "f.txt", w / "flink_in")
    os.symlink(out / "od", w / "dlink_out")
    os.symlink(out / "o.txt", w / "flink_out")
    os.symlink(tmp_path / "nowhere", w / "broken")
    return w, out


@pytest.fixture
def client(ws):
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = ws[0]
    return TestClient(create_app(server), base_url="http://localhost")


def _post(client, rel):
    return client.post("/api/workspace/delete?token=testtoken", json={"paths": [rel]})


def test_a_link_inside_takes_its_folder(client, ws):
    w, _ = ws
    assert _post(client, "dlink_in").json() == {"deleted": ["real"], "errors": []}
    assert not (w / "real").exists() and os.path.islink(w / "dlink_in")


def test_a_file_link_inside_takes_its_file(client, ws):
    w, _ = ws
    assert _post(client, "flink_in").json() == {"deleted": ["f.txt"], "errors": []}
    assert not (w / "f.txt").exists() and os.path.islink(w / "flink_in")


@pytest.mark.parametrize("rel", ["dlink_out", "flink_out", "broken"])
def test_a_link_pointing_out_or_nowhere_is_refused(client, ws, rel):
    w, out = ws
    assert _post(client, rel).status_code == 400
    assert os.path.lexists(w / rel)
    assert (out / "o.txt").exists() and (out / "od" / "p.txt").exists()


@pytest.mark.parametrize(
    "rel", ["dlink_out/p.txt", "../outside/o.txt", "/etc/hosts", "", "."]
)
def test_paths_that_leave_or_are_the_root_are_refused(client, ws, rel):
    _, out = ws
    assert _post(client, rel).status_code == 400
    assert (out / "od" / "p.txt").exists() and (out / "o.txt").exists()
