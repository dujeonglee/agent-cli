"""셸 훅의 시한·정지와 그 자식 (묶음 E — H2, PROP-bundle-e-stop-coverage) — 훅은 자기 프로세스 그룹으로 돌고, 시한·런의
정지에 그룹째 끝난다(전경 `shell` 과 같은 장치 — `tools.shell.wait_or_stop`·`stop_group`).

자식의 PID 는 훅이 파일에 적는다 — 돌아온 뒤 그 PID 가 살아 있는지 본다(시각 단언 없음, 시한은 실제 1초).
"""

from __future__ import annotations

import os

from agent_cli.hooks.shell import HookEntry, HookMatcher, run_hooks


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _cleanup(pid: int) -> None:
    if _alive(pid):
        os.kill(pid, 9)


def test_a_timed_out_hook_leaves_its_background_child(tmp_path):
    """지금: 시한은 셸만 끝낸다 — 훅이 뒤로 보낸 자식은 살아남는다."""
    pidfile = tmp_path / "child.pid"
    cmd = f"sleep 30 & echo $! > {pidfile}; sleep 30"
    cfg = {"PreToolUse": [HookMatcher("", [HookEntry(cmd, timeout=1)])]}
    result = run_hooks("PreToolUse", "shell", {}, hooks_config=cfg)
    pid = int(pidfile.read_text())
    try:
        assert result.allowed
        assert _alive(pid)
    finally:
        _cleanup(pid)
