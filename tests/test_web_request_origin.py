"""방 서버의 요청 출처 — 다른 사이트가 브라우저를 시켜 보낼 수 있는 모양의 요청.

보드가 방을 ``--trust-local`` 로 띄우므로 루프백 요청에는 토큰이 없다. 다른 사이트의 페이지는
브라우저에게 사전 요청 없는 POST(``text/plain``·form 본문)를 방의 포트로 보내게 할 수 있고,
DNS rebinding 은 공격자의 이름으로 방에 닿게 한다(``Host`` 가 그 이름).

규칙 둘을 인증보다 먼저 본다(`server._origin_refusal`):

1. ``Host`` 의 이름은 IP 리터럴·``localhost``·이 컴퓨터의 이름(과 그 ``.local`` 꼴)·``--allowed-host`` 에
   적은 이름 중 하나 — 모든 메서드·모든 경로.
2. 상태를 바꾸는 메서드에 ``Origin`` 이 붙어 있으면 ``Host`` 와 같아야 한다(``Origin: null`` 은 다르다).
   ``Origin`` 이 없으면 받는다.
"""

from __future__ import annotations

import socket

import httpx
import pytest

from agent_cli.render.web import WebRenderer
from agent_cli.web.server import WebServer, create_app

PORT = 49374
ROOM = f"127.0.0.1:{PORT}"
INPUT = b'{"kind": "chat", "content": "hi"}'


def _client(**server_kw):
    """보드 뒤의 방처럼 — ``--trust-local`` 이고 요청은 루프백에서 온다."""
    server_kw = {"token": "secret", "trust_local": True, **server_kw}
    app = create_app(WebServer(WebRenderer(), **server_kw))
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5555))
    return httpx.AsyncClient(transport=transport, base_url=f"http://{ROOM}")


async def _post_input(
    host=ROOM, origin=None, content_type="application/json", **server_kw
):
    headers = {"Host": host, "Content-Type": content_type}
    if origin is not None:
        headers["Origin"] = origin
    async with _client(**server_kw) as c:
        return await c.post("/api/input", content=INPUT, headers=headers)


async def _get(path, host, origin=None, **server_kw):
    headers = {"Host": host}
    if origin is not None:
        headers["Origin"] = origin
    async with _client(**server_kw) as c:
        return await c.get(path, headers=headers)


class TestCrossOriginInput:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "ctype", ["text/plain", "application/x-www-form-urlencoded"]
    )
    async def test_foreign_origin_simple_request_refused(self, ctype):
        r = await _post_input(origin="https://evil.example", content_type=ctype)
        assert r.status_code == 403
        assert r.json() == {
            "detail": "Origin 'https://evil.example' does not match the host "
            f"'{ROOM}' of this request."
        }

    @pytest.mark.asyncio
    async def test_null_origin_refused(self):
        r = await _post_input(origin="null", content_type="text/plain")
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_other_port_of_same_machine_refused(self):
        # 같은 컴퓨터의 다른 방(다른 포트)도 다른 출처다
        r = await _post_input(origin="http://127.0.0.1:49375")
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_no_origin_accepted(self):
        # curl·스크립트·보드가 방에 보내는 요청
        r = await _post_input(content_type="text/plain")
        assert r.status_code == 200
        assert r.json() == {"accepted": True}

    @pytest.mark.asyncio
    async def test_same_origin_accepted(self):
        r = await _post_input(origin=f"http://{ROOM}")
        assert r.status_code == 200

    @pytest.mark.asyncio
    async def test_read_with_foreign_origin_accepted(self):
        # 상태를 바꾸지 않는 메서드는 출처를 보지 않는다
        r = await _get("/api/health", ROOM, origin="https://evil.example")
        assert r.status_code == 200


class TestHostName:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "path", ["/", "/static/app.js", "/api/health", "/api/debug/prompt"]
    )
    async def test_foreign_host_read_refused(self, path):
        r = await _get(path, f"evil.example:{PORT}")
        assert r.status_code == 403
        assert r.json() == {
            "detail": "Host name 'evil.example' is not allowed; start the room "
            "with --allowed-host evil.example to accept it."
        }

    @pytest.mark.asyncio
    async def test_foreign_host_input_refused(self):
        r = await _post_input(host=f"evil.example:{PORT}")
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_refused_before_auth(self):
        # 토큰 없는 비루프백 요청도 401 이 아니라 403 — 인증보다 먼저 본다
        app = create_app(WebServer(WebRenderer(), token="secret"))
        transport = httpx.ASGITransport(app=app, client=("10.0.0.5", 5555))
        async with httpx.AsyncClient(transport=transport, base_url="http://x") as c:
            r = await c.get("/api/debug/prompt", headers={"Host": "evil.example"})
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_base_path_changes_nothing(self):
        r = await _get("/", f"evil.example:{PORT}", base_path="/s/doom")
        assert r.status_code == 403

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "host",
        [
            f"192.168.0.7:{PORT}",
            f"[::1]:{PORT}",
            f"localhost:{PORT}",
            "LOCALHOST",
            f"{socket.gethostname()}:{PORT}",
            f"{socket.gethostname()}.local:{PORT}",
        ],
    )
    async def test_ip_localhost_and_machine_name_accepted(self, host):
        assert (await _get("/api/health", host)).status_code == 200
        r = await _post_input(host=host, origin=f"http://{host}")
        assert r.status_code == 200

    @pytest.mark.asyncio
    async def test_allowed_host_option_accepted(self):
        host = f"room.corp.example:{PORT}"
        kw = {"allowed_hosts": ("Room.Corp.Example",)}
        assert (await _get("/api/health", host, **kw)).status_code == 200
        r = await _post_input(host=host, origin=f"http://{host}", **kw)
        assert r.status_code == 200
