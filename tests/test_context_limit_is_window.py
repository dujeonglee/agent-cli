"""한도는 창 하나 (PROP-remove-max-context-tokens, v10.185.0).

`--max-context-tokens` 와 창의 70% 예산을 지웠다. 남은 쓰임 둘 — 서버가 한도 없이 넘침 400 을 줄 때 재시도의 대체 목표와
`/compact` 의 "할 것 없음" 글 — 이 무엇을 쓰는지 고정한다. 모델 서버 없음.
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock

from typer.testing import CliRunner

from agent_cli.context.manager import ContextManager
from agent_cli.context.overflow import ContextOverflowError
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from tests.loop_ports import TEST_PORTS
from tests.loopkit import run_loop

WINDOW = 32_768


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _complete(text: str) -> str:
    import json

    return json.dumps([{"action": "complete", "result": text}])


class TestOption:
    def test_run_and_web_refuse_the_removed_option(self):
        """옵션이 없다 — typer 의 사용 오류, 종료 코드 2 (run 종료 코드 계약의 사용·설정 오류)."""
        from agent_cli.main import app

        for cmd in ("run", "web"):
            # typer 는 GITHUB_ACTIONS 가 있으면 색을 강제해 `--max…` 가 글자 단위로 칠해진다 —
            # ANSI 를 벗긴 뒤 본다(`test_ui_english`·`test_dialects_compat` 와 같은 방법).
            helped = CliRunner().invoke(app, [cmd, "--help"], env={"COLUMNS": "200"})
            assert "--max-context-tokens" not in _plain(helped.output)
            assert "--max-turns" in _plain(
                helped.output
            )  # 벗긴 글이 옵션 이름을 읽는다
            args = [cmd, "--max-context-tokens", "5"] + (["q"] if cmd == "run" else [])
            out = CliRunner().invoke(app, args, env={"COLUMNS": "200"})
            assert out.exit_code == 2, (cmd, out.output)
            assert "No such option: --max-context-tokens" in _plain(out.output)


class TestOverflowFallback:
    def test_no_limit_overflow_targets_the_window(self, tmp_path, monkeypatch):
        """서버가 한도를 말하지 않는 넘침 — 재시도의 대체 목표는 창 × 비율 (종전: 예산 × 비율)."""
        ctx = ContextManager(tmp_path / "s", compaction_enabled=False)
        for i in range(6):
            ctx.add({"role": "user", "content": f"old turn {i} " * 30})
        targets = []
        real = ctx.force_fit

        def spy(target, actual_tokens=None):
            targets.append(target)
            return real(target, actual_tokens=actual_tokens)

        monkeypatch.setattr(ctx, "force_fit", spy)
        provider = MagicMock()
        provider.call.side_effect = [
            ContextOverflowError(50_000, None, "context length exceeded"),
            LLMResponse(content=_complete("recovered")),
        ]
        result = run_loop(
            ports=TEST_PORTS,
            query="do it",
            provider=provider,
            capabilities=ModelCapabilities(WINDOW, 4096, False),
            model="test",
            ctx=ctx,
        )
        assert result.output == "recovered"
        assert targets == [int(WINDOW * ctx.compaction_ratio)]


class TestCompactLine:
    def test_nothing_to_compact_shows_one_number(self, tmp_path):
        """한 숫자만 — 압축 전 크기 (종전: ``N / 예산 tokens``)."""
        from agent_cli.render.web import WebRenderer
        from agent_cli.render.web_hub import WebConnection
        from agent_cli.web.slash import handle_slash_command

        ctx = ContextManager(tmp_path / "s")
        ctx.set_compactor(lambda m: "S")
        ctx.add({"role": "system", "content": "sys"})
        renderer = WebRenderer()
        conn = WebConnection(id="c1")
        renderer.hub.register(conn)
        assert handle_slash_command("/compact", renderer, ctx=ctx) is True
        while True:
            event, data = conn.queue.get(timeout=1)
            if event == "observation":
                break
        before = ctx.get_estimated_tokens()
        assert data["content"] == f"Nothing to compact ({before:,} tokens)."


class TestRemovedNamesStayGone:
    """지운 이름이 코드·지도에 돌아오지 않는다 — 예산 개념이 다시 생기면 한도가 둘이 된다."""

    NAMES = (
        "max_context_tokens",
        "max-context-tokens",
        "compute_token_budget",
        "context_budget_override",
        "DEFAULT_TOKEN_BUDGET",
    )

    def test_source_and_map_have_none(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        files = sorted((root / "agent_cli").rglob("*.py"))
        files += [root / "README.md", root / "docs" / "ARCHITECTURE.md"]
        found = [
            f"{p.relative_to(root)}: {name}"
            for p in files
            for name in self.NAMES
            if name in p.read_text(encoding="utf-8")
        ]
        assert found == []
