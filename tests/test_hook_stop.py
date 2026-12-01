"""정지와 PreToolUse 훅 (묶음 E — H1, PROP-bundle-e-stop-coverage) — 훅이 도는 동안 런의 정지(■)가 서면 그 호출은
실행하지 않는다(멈춘 뒤엔 도구를 실행하지 않는다 — 훅 앞과 같은 판정을 실행 직전에 한 번 더).

정지는 훅 안에서 세운다(파이썬 훅의 `fire`, 셸 훅 층은 `run_hooks` 를 갈아 끼워) — 시각 없이 "훅 도중의 정지" 를 만든다.
도구는 `write_file` — 실행되면 파일이 생긴다(부작용이 눈에 보인다).
"""

from __future__ import annotations

import json
import threading

import agent_cli.hooks as hooks_pkg
from agent_cli.context.manager import ContextManager
from agent_cli.dialects import get
from agent_cli.hooks.context import HookContext
from agent_cli.hooks.shell import HookEntry, HookMatcher, HookResult
from agent_cli.loop.state import LoopState
from agent_cli.loop.tool_bridge import PRE_HOOK_STOPPED, ToolBridge
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from agent_cli.tools.read_file import compute_line_hash
from tests.loop_ports import make_ports
from tests.loopkit import make_config, run_loop

CAPS = ModelCapabilities(
    context_window=32768, max_output_tokens=4096, supports_thinking=False
)


class _Provider:
    def __init__(self):
        self.n = 0

    def call(self, **kw):
        self.n += 1
        if self.n == 1:
            ops = [{"action": "write_file", "path": "out.txt", "content": "x\n"}]
        else:
            ops = [{"action": "complete", "result": "done", "answers": ["u-1"]}]
        return LLMResponse(content="x\n\n" + json.dumps(ops))


class _StoppingRunner:
    """파이썬 훅 층 — PreToolUse 가 불리는 동안 런의 정지를 세운다."""

    def __init__(self, stop: threading.Event):
        self.stop = stop

    def fire(self, event, **kw):
        if event == "PreToolUse":
            self.stop.set()
        return HookContext(event=event, tool_name=kw.get("tool_name"))


def _run(tmp_path, monkeypatch, *, runner=None, hooks_config=None, stop=None):
    monkeypatch.chdir(tmp_path)
    ctx = ContextManager(
        tmp_path / "s", max_context_tokens=30000, dialect=get("json_fc")
    )
    run_loop(
        query="q",
        provider=_Provider(),
        capabilities=CAPS,
        model="m",
        dialect=get("json_fc"),
        ctx=ctx,
        ports=make_ports(hook_runner=runner),
        hooks_config=hooks_config,
        stop_event=stop,
    )
    return [
        r for r in ctx.records_since(0) if r.get("role") == "user" and r.get("tool")
    ]


def _assert_not_run(tmp_path, records) -> None:
    assert not (tmp_path / "out.txt").exists()
    first = records[0]
    assert first["tool"] == "write_file" and first["success"] is False
    assert first["stopped"] is True
    assert first["content"] == f"Observation: {PRE_HOOK_STOPPED}"
    assert records[-1]["tool"] == "interrupt"


def test_a_stop_during_a_python_pre_hook_does_not_run_the_tool(tmp_path, monkeypatch):
    """훅 도중 선 정지 — 훅 뒤·실행 직전에 같은 판정(`ToolBridge.run_stopped`)을 다시 본다: 도구는 돌지 않고 그 호출의
    결과는 정지 문장(``stopped``, 화면 ■), 다음은 `[interrupt]`."""
    stop = threading.Event()
    records = _run(tmp_path, monkeypatch, runner=_StoppingRunner(stop), stop=stop)
    _assert_not_run(tmp_path, records)


def test_a_stop_during_a_shell_pre_hook_does_not_run_the_tool(tmp_path, monkeypatch):
    stop = threading.Event()

    def stopping_run_hooks(event, *a, **kw):
        if event == "PreToolUse":
            stop.set()
        return HookResult(allowed=True)

    monkeypatch.setattr(hooks_pkg, "run_hooks", stopping_run_hooks)
    cfg = {"PreToolUse": [HookMatcher("", [HookEntry("true")])]}
    records = _run(tmp_path, monkeypatch, hooks_config=cfg, stop=stop)
    _assert_not_run(tmp_path, records)


def test_without_hooks_the_path_is_unchanged(tmp_path, monkeypatch):
    """훅이 없는 호출 — 실행 직전의 둘째 판정은 없다(훅 앞의 판정 하나): 정지가 없으면 그대로 실행된다."""
    records = _run(tmp_path, monkeypatch)
    assert (tmp_path / "out.txt").exists()
    assert records[0]["tool"] == "write_file" and records[0]["success"] is True


def test_a_stop_during_a_pre_hook_of_a_same_file_batch_applies_no_edit(tmp_path):
    """같은 파일 편집 묶음 — 훅은 편집마다 돈다. 첫 편집의 훅 도중 정지가 서면 어느 편집도 적용하지 않는다(묶음의
    전부-아니면-없음 — 그 사실 한 줄은 종전의 막힘과 같은 자리에 붙는다)."""
    p = tmp_path / "f.txt"
    p.write_text("a\nb\nc\n", encoding="utf-8")
    state = LoopState()
    bridge = ToolBridge(
        make_config(hook_runner=_StoppingRunner(state.stop_event)),
        state,
        ctx=None,
        provider=None,
    )
    edits = [
        {"op": "replace", "pos": f"{n}#{compute_line_hash(n, t)}", "lines": [t.upper()]}
        for n, t in ((1, "a"), (3, "c"))
    ]
    result, parts = bridge.dispatch_edit_batch(str(p), edits)
    assert p.read_text() == "a\nb\nc\n"
    assert result.stopped and not result.success
    assert result.error == (
        f"{PRE_HOOK_STOPPED} (batch of 2 same-file edits — none applied)"
    )
    assert len(parts) == 2
