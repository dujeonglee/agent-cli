"""웹 📁 서랍의 지우기 — 파일·폴더·폴더를 가리키는 링크 (세 OS 공통의 지금 동작)."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, create_app


@pytest.fixture
def client(tmp_path):
    server = WebServer(WebRenderer(), token="testtoken")
    server.workspace = tmp_path.resolve()
    return TestClient(create_app(server), base_url="http://localhost")


def _delete(client, *paths):
    r = client.post(
        "/api/workspace/delete?token=testtoken", json={"paths": list(paths)}
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_a_file_and_a_folder(client, tmp_path):
    (tmp_path / "a.txt").write_text("x\n", encoding="utf-8")
    (tmp_path / "d" / "e").mkdir(parents=True)
    (tmp_path / "d" / "e" / "f.txt").write_text("x\n", encoding="utf-8")
    assert _delete(client, "a.txt", "d") == {"deleted": ["a.txt", "d"], "errors": []}
    assert not (tmp_path / "a.txt").exists() and not (tmp_path / "d").exists()


def test_a_missing_path(client):
    assert _delete(client, "gone.txt") == {
        "deleted": [],
        "errors": [{"path": "gone.txt", "error": "not found"}],
    }


@pytest.mark.skipif(os.name == "nt", reason="POSIX symbolic links")
def test_a_link_to_a_folder_takes_the_folder(client, tmp_path):
    """지금 동작 그대로 고정 — 경로를 먼저 풀어(`_safe_workspace_path`) 링크가 아니라 가리키는 폴더를 지운다."""
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "k.txt").write_text("x\n", encoding="utf-8")
    os.symlink(tmp_path / "real", tmp_path / "link")
    assert _delete(client, "link") == {"deleted": ["real"], "errors": []}
    assert not (tmp_path / "real").exists() and os.path.islink(tmp_path / "link")
