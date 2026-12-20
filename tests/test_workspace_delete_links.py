"""웹 📁 서랍의 지우기와 링크 (세 OS 공통 — POSIX 심볼릭 링크).

서랍의 트리는 항목을 링크 이름(어휘적 경로)으로 보인다. 지우기는 그 항목을 지운다 — 링크면 링크만, 가리키는
곳(안이든 밖이든 없든)은 그대로(v10.190.32). 부모는 풀어 작업 폴더 안인지 본다 — 밖을 가리키는 링크를 거친 경로는 400.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from agent_cli import osdep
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


@pytest.mark.parametrize(
    "rel", ["dlink_in", "flink_in", "dlink_out", "flink_out", "broken"]
)
def test_a_link_is_deleted_as_a_link(client, ws, rel):
    w, out = ws
    assert _post(client, rel).json() == {"deleted": [rel], "errors": []}
    assert not os.path.lexists(w / rel)
    assert (w / "real" / "k.txt").exists() and (w / "f.txt").exists()
    assert (out / "o.txt").exists() and (out / "od" / "p.txt").exists()


@pytest.mark.parametrize(
    "rel", ["dlink_out/p.txt", "../outside/o.txt", "/etc/hosts", "", "."]
)
def test_paths_that_leave_or_are_the_root_are_refused(client, ws, rel):
    _, out = ws
    assert _post(client, rel).status_code == 400
    assert (out / "od" / "p.txt").exists() and (out / "o.txt").exists()


def test_is_link(ws):
    w, _ = ws
    from_osdep = [osdep.is_link(w / n) for n in ("dlink_in", "broken", "real", "f.txt")]
    assert from_osdep == [True, True, False, False]
