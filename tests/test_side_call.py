"""본 대화 밖의 모델 호출 넷 — 경계 요약·전사 요약·매체 설명·지시문 초안 — 의 요청과 끝맺음.

실제 공급자를 가짜 HTTP 위에 올려 나간 본문을 본다.
"""

from __future__ import annotations

import dataclasses
import json
from unittest.mock import MagicMock, patch

import pytest

from agent_cli import media
from agent_cli.web.directives import generate_directive_section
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


def test_a_summary_cut_by_the_server_says_so(loop):
    with pytest.raises(RuntimeError) as e:
        _sent(_call(loop, "transcript"), "TASK - half", error=True)
    assert str(e.value) == (
        "summary stream ended abnormally (server_error: timeout: upstream timed out)"
    )


class TestDirectiveDraft:
    """✨ 지시문 초안 — 세션의 바인딩으로 부른다."""

    @staticmethod
    def _draft(loop):
        return lambda: generate_directive_section(
            "main", "brief", "", binding=loop._config.kind.binding
        )

    def test_request(self, loop):
        body, out = _sent(self._draft(loop), "```md\n- a\n```")
        assert out == "- a"
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        assert body["max_tokens"] == 65_536  # 등록값
        assert "stream" not in body
        assert "temperature" not in body and "top_p" not in body

    def test_leaked_thinking_is_not_in_the_draft(self, loop):
        _, out = _sent(self._draft(loop), "<think>plan</think>\n- a")
        assert out == "- a"

    def test_a_cut_draft(self, loop):
        _, out = _sent(self._draft(loop), "- half", error=True)
        assert out == "- half"
