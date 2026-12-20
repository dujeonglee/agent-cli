"""Windows: browser 의 `open` 이 드라이브 경로(``C:\\x``·``C:/x``)를 로컬 파일로 본다.

`urlparse` 는 ``C:\\x`` 를 스킴 ``c`` 로 읽는다 — 종전엔 URL 로 넘어가 민감 경로 확인 없이 열기 단계에서
"got c scheme" 로 거절됐다(열리지 않았다). 절대 경로는 스킴보다 먼저 경로로 본다. Playwright 없이 판정 함수만 본다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli import browser as B
from agent_cli import confirm
from agent_cli.tools.browser_tool import BrowserTool

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows drive paths")


@pytest.fixture
def page(tmp_path):
    f = tmp_path / "out dir" / "r.html"
    f.parent.mkdir()
    f.write_text("<h1>x</h1>", encoding="utf-8")
    return f


@pytest.mark.parametrize("shape", ["native", "forward", "lower-drive"])
def test_a_drive_path_is_a_local_file(page, tmp_path, shape):
    target = {
        "native": str(page),
        "forward": page.as_posix(),
        "lower-drive": str(page)[0].lower() + str(page)[1:],
    }[shape]
    want = page.resolve()
    url, path = B.resolve_target(target, tmp_path)
    assert url == want.as_uri() and url.startswith("file:///")
    assert "%20" in url
    assert os.path.normcase(path) == os.path.normcase(str(want))
    assert B.host_allowed(url, ()) is None


def test_a_sensitive_drive_path_is_asked(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    key = home / ".ssh" / "id_rsa"
    key.write_text("<p>x</p>", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setattr(confirm, "answerable", lambda: False)
    url, denied = BrowserTool._local_target(str(key))
    assert url.startswith("file:///")
    assert denied is not None
    assert denied.error.startswith("Refused: browser reads/touches sensitive path(s) (")
