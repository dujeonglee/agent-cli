"""방 서버의 요청 출처 — 다른 사이트가 브라우저를 시켜 보낼 수 있는 모양의 요청.

보드가 방을 ``--trust-local`` 로 띄우므로 루프백 요청에는 토큰이 없다. 다른 사이트의 페이지는
브라우저에게 사전 요청 없는 POST(``text/plain``·form 본문)를 방의 포트로 보내게 할 수 있고,
DNS rebinding 은 공격자의 이름으로 방에 닿게 한다(``Host`` 가 그 이름).

지금은 아래 요청을 전부 받는다 — 이 파일은 그 동작을 고정한다.
"""

from __future__ import annotations

import httpx
import pytest

from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, create_app

PORT = 49374
ROOM = f"127.0.0.1:{PORT}"
INPUT = b'{"kind": "chat", "content": "hi"}'


def _client():
    """보드 뒤의 방처럼 — ``--trust-local`` 이고 요청은 루프백에서 온다."""
    app = create_app(WebServer(WebRenderer(), token="secret", trust_local=True))
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5555))
    return httpx.AsyncClient(transport=transport, base_url=f"http://{ROOM}")


async def _post_input(host=ROOM, origin=None, content_type="application/json"):
    headers = {"Host": host, "Content-Type": content_type}
    if origin is not None:
        headers["Origin"] = origin
    async with _client() as c:
        return await c.post("/api/input", content=INPUT, headers=headers)


async def _get(path, host):
    async with _client() as c:
        return await c.get(path, headers={"Host": host})


class TestCrossOriginInput:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "ctype", ["text/plain", "application/x-www-form-urlencoded"]
    )
    async def test_foreign_origin_simple_request_accepted_today(self, ctype):
        r = await _post_input(origin="https://evil.example", content_type=ctype)
        assert r.status_code == 200
        assert r.json() == {"accepted": True}

    @pytest.mark.asyncio
    async def test_null_origin_accepted_today(self):
        r = await _post_input(origin="null", content_type="text/plain")
        assert r.status_code == 200


class TestHostName:
    @pytest.mark.asyncio
    async def test_foreign_host_read_accepted_today(self):
        assert (await _get("/api/health", f"evil.example:{PORT}")).status_code == 200
        assert (
            await _get("/api/debug/prompt", f"evil.example:{PORT}")
        ).status_code == 200

    @pytest.mark.asyncio
    async def test_foreign_host_input_accepted_today(self):
        r = await _post_input(host=f"evil.example:{PORT}")
        assert r.status_code == 200
