"""resume 복원 (PROP-resume-restore, F1) — 다시 열 때 자기 예산으로 기록을 버리지 않는다.

B1-n8 (영상 6단계 실측, ``claude-scratch-keep/meas/video6/meas.jsonl``): 창 131,072 에서 영상 8개(추정 96K)가 든 첫 메시지는
라이브 목표(약 123K) 안이라 첫 호출은 그대로 갔는데, resume 의 예산(창의 70% = 91.7K)을 넘어 질문째 빠졌다.
모델 서버 없이 ContextManager 수준에서 재현한다.
"""

from __future__ import annotations

from agent_cli import media
from agent_cli.context.manager import ContextManager
from agent_cli.providers.capabilities import ModelCapabilities
from tests.binding_support import make_binding
from tests.test_media_video import mp4_bytes

WINDOW = 131_072


def _binding(window: int = WINDOW):
    caps = ModelCapabilities(
        window, 8192, False, supports_vision=True, video_input="video_url"
    )
    return make_binding(capabilities=caps, model="Qwen3.6-35B-A3B-8bit")


def _eight_video_session(tmp_path, monkeypatch) -> tuple:
    """B1-n8 의 기록: 영상 8개 + 질문, 그 답. 돌려주는 것은 (세션 폴더, 첫 레코드의 참조들)."""
    monkeypatch.chdir(tmp_path)
    refs = []
    for i in range(8):
        p = tmp_path / f"c{i + 1}.mp4"
        p.write_bytes(mp4_bytes() + bytes([i]) * 32)
        refs.append(media.make_ref(p).to_dict())
    sd = tmp_path / "s"
    ctx = ContextManager(sd, binding=_binding())
    ctx.add(
        {
            "role": "user",
            "content": "What is the final line shown in the last video?",
            "media": refs,
        }
    )
    ctx.add({"role": "assistant", "content": "ERROR: timeout after 30 s"})
    return sd, refs


def live_target(window: int, system_tokens: int = 6_000) -> int:
    """`LLMCaller._call_llm` 의 압축 목표와 같은 식 — 창 × 비율(1.0) − 시스템 − 세션 상태(0) − 최소 출력 몫."""
    return int(window * 1.0) - system_tokens - 0 - (1024 + 512)


class TestB1n8:
    def test_the_question_is_over_the_resume_budget_and_inside_the_live_target(
        self, tmp_path, monkeypatch
    ):
        """전제: 첫 레코드의 추정이 복원 예산(창의 70%)은 넘고 라이브 목표 안이다."""
        sd, _ = _eight_video_session(tmp_path, monkeypatch)
        live = ContextManager(sd, binding=_binding())
        from agent_cli.context import store

        first = store.load_records(live.history_path)[0]
        est = live._scaled_tokens(first)
        assert WINDOW * 7 // 10 < est < live_target(WINDOW)

    def test_resume_drops_the_eight_video_question(self, tmp_path, monkeypatch):
        """지금 값: 다시 열면 첫 레코드(질문 + 영상 8개)가 캐시에 없다."""
        sd, _ = _eight_video_session(tmp_path, monkeypatch)
        resumed = ContextManager(sd, binding=_binding(), resume=True)
        assert [m["role"] for m in resumed.get_raw_messages()] == ["assistant"]


class TestLegacyOffset:
    def test_trimmed_legacy_restore_keeps_offset_zero(self, tmp_path):
        """지금 값: compaction.json 없이 잘라 실은 뒤에도 ``_dynamic_start_index`` 는 0 — 캐시의 첫 서수와 어긋난다."""
        sd = tmp_path / "s"
        ctx = ContextManager(sd, max_context_tokens=15)
        for i in range(10):
            ctx.add({"role": "user", "content": f"msg-{i}"})
        resumed = ContextManager(sd, max_context_tokens=15, resume=True)
        assert resumed._cache_hidx[0] == 7
        assert resumed._dynamic_start_index == 0


class TestFork:
    def test_fork_copies_history_only(self, tmp_path):
        """지금 값: fork 는 history.jsonl 만 복사한다 — 부모의 요약이 자식에 없다."""
        parent = ContextManager(tmp_path / "p", max_context_tokens=100_000)
        parent.set_compactor(lambda msgs, **kw: "## Goal\nx\n## Progress\ny")
        for i in range(6):
            parent.add({"role": "user", "content": f"q{i} " * 40})
            parent.add({"role": "assistant", "content": f"a{i} " * 40})
        assert parent.compact_now().compacted
        parent.fork_history_to(tmp_path / "child")
        child = ContextManager(
            tmp_path / "child", max_context_tokens=100_000, resume=True
        )
        assert not (tmp_path / "child" / "compaction.json").exists()
        assert child.summary == ""
