"""본 대화 밖의 모델 호출 넷 — 경계 요약·전사 요약·매체 설명·지시문 초안 — 의 요청과 끝맺음.

실제 공급자를 가짜 HTTP 위에 올려 나간 본문을 본다.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import agent_cli
from agent_cli import media
from agent_cli.providers.base import LLMResponse
from agent_cli.render.web import WebRenderer
from agent_cli.web.directives import generate_directive_section
from agent_cli.web.server import WebServer, create_app
from tests.test_compaction_boundary import _POST, _loop
from tests.test_media_describe import png

_ERROR = {"error": {"code": "timeout", "message": "upstream timed out"}}


def _reply(text: str, *, error: bool = False):
    """스트리밍으로 읽든 통째로 읽든 같은 글을 주는 응답 — ``error`` 면 글 뒤에 스트림 오류."""
    r = MagicMock(status_code=200)
    r.raise_for_status.return_value = None
    r.json.return_value = {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}]
    }
    end = _ERROR if error else {"choices": [{"delta": {}, "finish_reason": "stop"}]}
    events = [{"choices": [{"delta": {"content": text}}]}, end]
    r.iter_lines.return_value = iter(
        [f"data: {json.dumps(e)}".encode() for e in events]
    )
    return r


def _sent(fn, text: str = "TASK - a\nSTATE - b", *, error: bool = False):
    """``fn`` 이 보낸 본문 하나와 돌려준 값."""
    with patch(_POST) as post:
        post.return_value = _reply(text, error=error)
        out = fn()
    (call,) = post.call_args_list
    return call.kwargs["json"], out


@pytest.fixture
def loop(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    loop, ctx = _loop(tmp_path, "json_fc")
    ctx.set_thinking(True)  # 세션이 사고를 켜도 옆 호출은 끈다
    ctx.sampling = {"temperature": 0.2, "top_p": 0.9}
    return loop


def _call(loop, name: str):
    msgs = [{"role": "user", "content": "t"}]
    if name == "describe":
        # 그림을 보는지는 등록값으로 — 프로브하지 않는다
        binding = loop._config.kind.binding
        binding.capabilities = dataclasses.replace(
            binding.capabilities, supports_vision=True
        )
        ref = media.make_ref(png(loop.ctx.session_dir.parent / "a.png"))
        return lambda: loop._llm.describe_media([ref])
    return lambda: loop._llm_compact_summarize(msgs, shape=name)


@pytest.mark.parametrize(
    ("name", "max_tokens"),
    [("boundary", 16_384), ("transcript", 16_384), ("describe", 1_024)],
)
def test_the_loop_side_calls_send_one_shape(loop, name, max_tokens):
    body, out = _sent(_call(loop, name))
    assert out
    assert body["stream"] is True
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert (body["temperature"], body["top_p"]) == (0.2, 0.9)
    assert body["max_tokens"] == max_tokens
    assert "guided_grammar" not in body and "tools" not in body


def test_a_stop_reaches_the_description_call(loop):
    """설명은 사람의 정지를 본다 — 요약은 보지 않는다."""
    loop._state.stop_event = threading.Event()
    call = _call(loop, "describe")
    with patch.object(loop._config.kind.binding.provider, "call") as provider_call:
        provider_call.return_value = LLMResponse(content="D")
        call()
        check = provider_call.call_args.kwargs["interrupt_check"]
        assert check() is False
        loop._state.stop_event.set()
        assert check() is True
        _call(loop, "transcript")()
        assert provider_call.call_args.kwargs["interrupt_check"] is None


def test_a_summary_cut_by_the_server_says_so(loop):
    with pytest.raises(RuntimeError) as e:
        _sent(_call(loop, "transcript"), "TASK - half", error=True)
    assert str(e.value) == (
        "stream ended abnormally (server_error: timeout: upstream timed out)"
    )


class TestDirectiveDraft:
    """✨ 지시문 초안 — 세션의 바인딩으로 부른다."""

    @staticmethod
    def _draft(loop):
        return lambda: generate_directive_section(
            "main", "brief", "", binding=loop._config.kind.binding, ctx=loop.ctx
        )

    def test_request(self, loop):
        body, out = _sent(self._draft(loop), "```md\n- a\n```")
        assert out == "- a"
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        assert body["max_tokens"] == 65_536  # 등록값
        assert body["stream"] is True
        assert (body["temperature"], body["top_p"]) == (0.2, 0.9)

    def test_the_session_stall_settings_reach_the_stream(self, loop):
        loop.ctx.stream_idle_timeout_s, loop.ctx.stream_max_attempts = 90, 2
        binding = loop._config.kind.binding
        with patch.object(binding.provider, "call") as call:
            call.return_value = LLMResponse(content="- a")
            self._draft(loop)()
        settings = call.call_args.kwargs["settings"]
        assert (settings.stream_idle_timeout_s, settings.stream_max_attempts) == (90, 2)

    def test_the_web_endpoint_uses_the_session_knobs(self, loop):
        binding = loop._config.kind.binding
        server = WebServer(WebRenderer(), token="t", ctx=loop.ctx, binding=binding)
        client = TestClient(create_app(server), base_url="http://localhost")
        payload = {"audience": "main", "brief": "b"}
        url = "/api/directives/generate?token=t"
        body, r = _sent(lambda: client.post(url, json=payload), "- a")
        assert r.json() == {"content": "- a"}
        assert body["temperature"] == 0.2
        _, r = _sent(lambda: client.post(url, json=payload), "- half", error=True)
        assert r.status_code == 502 and "upstream timed out" in r.json()["detail"]

    def test_leaked_thinking_is_not_in_the_draft(self, loop):
        _, out = _sent(self._draft(loop), "<think>plan</think>\n- a")
        assert out == "- a"

    def test_a_cut_draft(self, loop):
        with pytest.raises(RuntimeError, match=r"\(server_error: timeout: upstream"):
            _sent(self._draft(loop), "- half", error=True)

    def test_a_draft_cut_by_length_is_kept(self, loop):
        with patch.object(loop._config.kind.binding.provider, "call") as call:
            call.return_value = LLMResponse(content="- half", stop_reason="length")
            assert self._draft(loop)() == "- half"


def test_only_two_places_call_the_provider():
    """본 대화와 옆 호출 — 셋째 자리가 생기면 설정과 끝맺음의 규칙이 다시 갈라진다."""
    root = Path(agent_cli.__file__).parent
    found = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "call"
        and "provider" in ast.unparse(node.func.value)
    }
    assert found == {"loop/llm.py", "providers/side_call.py"}
