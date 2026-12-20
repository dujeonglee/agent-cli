"""Windows: browser 의 `open` 이 드라이브 경로(``C:\\x``·``C:/x``)를 로컬 파일로 본다.

`urlparse` 는 ``C:\\x`` 를 스킴 ``c`` 로 읽는다 — 그대로면 URL 로 넘어가 민감 경로 확인 없이 열기 단계에서
"got c scheme" 로 거절된다(열리지 않는다). Playwright 없이 판정 함수만 본다.
"""

from __future__ import annotations

import os

import pytest

from agent_cli import browser as B

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows drive paths")


@pytest.fixture
def page(tmp_path):
    f = tmp_path / "out dir" / "r.html"
    f.parent.mkdir()
    f.write_text("<h1>x</h1>", encoding="utf-8")
    return f


@pytest.mark.parametrize("shape", ["native", "forward"])
def test_a_drive_path_is_taken_as_a_url(page, tmp_path, shape):
    target = str(page) if shape == "native" else page.as_posix()
    assert B.resolve_target(target, tmp_path) == (target, None)
    assert "got c scheme" in B.host_allowed(target, ()).lower()
