"""셸 훅의 시한·정지와 그 자식 (묶음 E — H2, PROP-bundle-e-stop-coverage) — 훅은 자기 프로세스 그룹으로 돌고, 시한·런의
정지에 그룹째 끝난다(전경 `shell` 과 같은 장치 — `tools.shell.wait_or_stop`·`stop_group`).

자식의 PID 는 훅이 파일에 적는다 — 돌아온 뒤 그 PID 가 끝났는지 본다(시각 단언 없음, 시한은 실제 1초).
"""

from __future__ import annotations

import os
import time

from agent_cli.hooks.shell import (
    HookEntry,
    HookMatcher,
    _execute_hook_command,
    run_hooks,
)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _cleanup(pid: int) -> None:
    if _alive(pid):
        os.kill(pid, 9)


def _gone(pid: int) -> bool:
    """끝난 자식이 거둬지기까지의 짧은 틈은 기다린다 — 상한은 실패 판정용."""
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.01)
    return False


def _hook(cmd: str, timeout: int) -> dict:
    return {"PreToolUse": [HookMatcher("", [HookEntry(cmd, timeout=timeout)])]}


def test_a_timed_out_hook_ends_with_its_background_child(tmp_path):
    """시한은 훅의 그룹째 끝낸다 — 뒤로 보낸 자식도 남지 않는다. 시한의 결과는 종전 그대로(막지 않음, "Hook timed out")."""
    pidfile = tmp_path / "child.pid"
    cmd = f"sleep 30 & echo $! > {pidfile}; sleep 30"
    result = _execute_hook_command(HookEntry(cmd, timeout=1), "{}")
    pid = int(pidfile.read_text())
    try:
        assert result.allowed and result.stderr == "Hook timed out"
        assert _gone(pid)
    finally:
        _cleanup(pid)


def test_a_child_holding_the_output_does_not_outlive_the_timeout(tmp_path):
    """훅은 곧 끝나도 뒤로 보낸 자식이 출력 파이프를 쥐면 훅은 돌아오지 않는다 — 시한에 그 자식까지 끝난다."""
    pidfile = tmp_path / "child.pid"
    cmd = f"sleep 30 & echo $! > {pidfile}; exit 0"
    result = run_hooks("PreToolUse", "shell", {}, hooks_config=_hook(cmd, 1))
    pid = int(pidfile.read_text())
    try:
        assert result.allowed
        assert _gone(pid)
    finally:
        _cleanup(pid)


def test_a_stopped_run_ends_the_hook_and_its_children_without_a_verdict(tmp_path):
    """런의 정지가 서면(``stopped``) 시한을 기다리지 않고 그룹째 끝낸다 — 판정은 없다(막지도 입력을 바꾸지도 않음).
    PreToolUse 면 그 호출은 실행 직전의 정지 판정이 멈춘다(test_hook_stop)."""
    pidfile = tmp_path / "child.pid"
    cmd = f'sleep 30 & echo $! > {pidfile}; sleep 30; echo \'{{"updatedInput": {{"x": 1}}}}\''
    result = run_hooks(
        "PreToolUse",
        "shell",
        {},
        hooks_config=_hook(cmd, 60),
        stopped=pidfile.exists,
    )
    pid = int(pidfile.read_text())
    try:
        assert result.allowed and result.updated_input is None
        assert _gone(pid)
    finally:
        _cleanup(pid)


def test_the_hook_reads_its_input_and_answers_as_before(tmp_path):
    """표준입력의 JSON 을 읽고 `updatedInput` 으로 답하는 훅 — 그룹으로 돌려도 종전과 같다."""
    cmd = (
        "python3 -c 'import json,sys; d=json.load(sys.stdin); "
        'print(json.dumps({"updatedInput": {"seen": d["tool_name"]}}))\''
    )
    result = run_hooks("PreToolUse", "shell", {}, hooks_config=_hook(cmd, 30))
    assert result.updated_input == {"seen": "shell"}
