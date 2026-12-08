"""일회용 에이전트(`agent` run·사람의 ``@<profile>``) 런 블록 머리의 과제 줄 — 실브라우저, 실제 웹 표면·펌프·레지스트리.

사용자 보고(2026-12): 일회용 에이전트 창에서 처음 시킨 과제가 ``← 과제`` 두 줄로 찍힌다. 런 블록 머리에 줄을 세우는
길이 둘이다 — 그 런이 받은 항목(요청 ``r-N`` 의 수신 줄)과, 일회용 전용으로 스코프의 과제 원문(``label``)."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent_cli import render as render_mod
from agent_cli.command_dispatch import _command_dispatch
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.pump import ForeverPolicy
from agent_cli.subagent.agents_live import AgentRegistry
from agent_cli.web.slash import WebDispatchOutput
from agent_cli.web.surface import WebSurface
from tests.binding_support import make_binding
from tests.browser import test_image_attach as _ia
from tests.pump_support import make_pump

_wait = _ia._wait
ws = _ia.ws


@pytest.fixture
def main_pump(stack, ws, monkeypatch, tmp_path):
    """실제 WebSurface + 펌프(main 런은 가짜) + 실제 레지스트리(에이전트 런은 가짜, 과제를 적는다) — 사람의
    ``@<profile> 과제`` 가 실제 명령 경로(`launch_run`)로 일회용 에이전트를 띄운다."""
    monkeypatch.setattr(render_mod, "_renderer", stack.renderer)
    monkeypatch.setattr(render_mod, "get_renderer", lambda: stack.renderer)
    seen: list = []

    def runner(kind, start, ctx):
        seen.append((start.query, [i["path"] for i in start.media]))
        stack.renderer.final("looked", 1)
        return SimpleNamespace(success=True, output="looked"), 0.01

    reg = AgentRegistry(tmp_path / "agents", runtime={"model": "m"}, runner=runner)
    stack.server.agent_registry = reg
    caps = ModelCapabilities(32768, 4096, True, supports_vision=True)
    binding = make_binding(provider=MagicMock(), capabilities=caps)
    stack.server.binding.capabilities = caps
    spec = SimpleNamespace(
        binding=binding,
        max_turns=0,
        verbose=False,
        max_depth=2,
        ctx=stack.ctx,
        session=None,
        mcp_manager=None,
    )
    output = WebDispatchOutput(stack.renderer)
    surface = WebSurface(
        renderer=stack.renderer,
        server=stack.server,
        ctx=stack.ctx,
        binding=binding,
        dispatch=_command_dispatch(
            spec,
            SimpleNamespace(agent_registry=reg),
            lambda: output,
            graceful_interrupt=True,
        ),
    )
    pump = make_pump(
        main_input=stack.server.main_input,
        run_main=lambda start: SimpleNamespace(output="", success=True, waiting=False),
        registry=reg,
        surface=surface,
        policy=ForeverPolicy(),
    )
    worker = threading.Thread(target=pump.run, daemon=True)
    worker.start()
    yield SimpleNamespace(reg=reg, seen=seen)
    stack.server.main_input.close()
    worker.join(timeout=5)
    reg.shutdown_all()


TASK = "check the parser\nsecond line of the task"


def _launch(stack, page, main_pump, text=f"@general {TASK}"):
    stack.emit_ready()
    page.goto(stack.url)
    page.wait_for_selector("#input", timeout=8000)
    page.fill("#input", text)
    page.press("#input", "Enter")
    reg = main_pump.reg
    assert _wait(lambda: main_pump.seen), "일회용 에이전트의 런이 열리지 않았다"
    (key,) = [t.key for t in reg._agents.values()]
    return key


def _window(page, key):
    """그 에이전트 창의 카드들(종류·글) — 라이브와 다시 연 세션을 견준다."""
    return page.evaluate(
        """(key) => Array.from(document.querySelectorAll('#messages > .card[data-ch="' + key + '"]'))
              .map((c) => [c.className, c.innerText])""",
        key,
    )


def _heads(page, key):
    return page.locator(f'.card-run[data-ch="{key}"] .run-head .run-item')


def test_live_and_after_reconnect(stack, page, main_pump):
    key = _launch(stack, page, main_pump)
    heads = _heads(page, key)
    assert _wait(lambda: heads.count() >= 1)
    live = heads.count()
    whos = [heads.nth(i).locator(".who").inner_text() for i in range(live)]
    page.reload()
    page.wait_for_selector(
        f'.card-run[data-ch="{key}"]', state="attached", timeout=8000
    )
    heads = _heads(page, key)
    assert _wait(lambda: heads.count() >= 1)
    # 머리의 받은 줄은 그 런이 받은 항목에서만 온다 — 과제 한 줄, 누가는 부른 쪽(main)
    assert (live, heads.count()) == (1, 1)
    assert whos == ["main"]


def test_after_resume(stack, page, main_pump, monkeypatch, tmp_path):
    """세션 다시 열기 — 새 프로세스의 렌더러가 스코프 사이드카(`scopes.jsonl`)를 재생하고, 레지스트리가 명단을
    되살린다(`restore` — 끝난 일회용은 툼스톤이라 `conversation.jsonl` 을 재생하지 않는다)."""
    from tests.browser.conftest import WebStack

    scopes = tmp_path / "scopes.jsonl"
    stack.renderer._scope_log_path = (
        scopes  # 실 세션은 session_dir 로 켠다 — 같은 파일을 쓰게
    )
    key = _launch(stack, page, main_pump)
    assert _wait(lambda: main_pump.reg.get(key).state == "dead")
    main_pump.reg._save_state()
    page.wait_for_selector(
        f'.card-run[data-ch="{key}"].run-ok, .card-run[data-ch="{key}"].run-fail',
        state="attached",
        timeout=8000,
    )
    live_window = _window(page, key)

    again = WebStack()
    again.renderer._scope_log_path = scopes
    again.start()
    try:
        monkeypatch.setattr(render_mod, "_renderer", again.renderer)
        monkeypatch.setattr(render_mod, "get_renderer", lambda: again.renderer)
        reg = AgentRegistry(tmp_path / "agents", runtime={"model": "m"})
        reg.restore()
        again.emit_ready()
        again.renderer.replay_session(again.ctx)
        page.goto(again.url)
        # 재생은 스코프의 시작·끝을 차례로 낸다 — 블록이 닫혔으면 그 머리는 다 섰다
        page.wait_for_selector(
            f'.card-run[data-ch="{key}"].run-ok, .card-run[data-ch="{key}"].run-fail',
            state="attached",
            timeout=8000,
        )
        heads = _heads(page, key)
        # 끝난 일회용 툼스톤도 대화(`conversation.jsonl`)를 재생한다 — 받은 항목의 줄 하나
        assert _wait(lambda: heads.count() == 1)
        assert heads.locator(".who").inner_text().startswith("main")
        assert heads.get_attribute("data-item", timeout=2000).startswith("r-")
        # 다시 채운 창 — 답 없음 회신의 ⚠ 줄이 라이브 때처럼 그 블록에 선다. (가짜 런은 history 를 남기지 않아
        # 몸통의 최종답 카드는 다시 연 세션에 없다 — 이 비교는 대화 줄만.)
        fallback = "ended without a reply — the harness told the requester so"
        assert _wait(lambda: fallback in _window(page, key)[0][1])
        assert fallback in live_window[0][1]
        reg.shutdown_all()
    finally:
        again.stop()
