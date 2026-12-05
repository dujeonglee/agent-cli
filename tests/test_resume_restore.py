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

    def test_resume_keeps_the_eight_video_question(self, tmp_path, monkeypatch):
        """다시 열어도 첫 레코드(질문 + 영상 8개)가 캐시에 그대로 있다 (종전: 빠졌다)."""
        sd, refs = _eight_video_session(tmp_path, monkeypatch)
        resumed = ContextManager(sd, binding=_binding(), resume=True)
        raw = resumed.get_raw_messages()
        assert [m["role"] for m in raw] == ["user", "assistant"]
        assert [r["sha256"] for r in raw[0]["media"]] == [r["sha256"] for r in refs]

    def test_first_call_target_keeps_it_without_compaction(self, tmp_path, monkeypatch):
        """첫 호출의 라이브 목표로 ``ensure_within`` 을 불러도 압축이 없다 — 라이브 첫 호출과 같다."""
        sd, _ = _eight_video_session(tmp_path, monkeypatch)
        resumed = ContextManager(sd, binding=_binding(), resume=True)
        calls = []
        resumed.set_compactor(lambda msgs, **kw: calls.append(msgs) or "## Goal\nx")
        resumed.add({"role": "user", "content": "And the first line of c1.mp4?"})
        resumed.ensure_within(live_target(WINDOW))
        assert calls == []
        assert len(resumed.get_raw_messages()) == 3


def _fake_describer(ctx, seen: list):
    """설명 콜백 대역 — 받은 참조를 적고 설명을 기록에 쓴다(`LLMCaller.describe_media` 가 하는 일)."""

    def describe(refs):
        seen.extend(refs)
        ctx.record_on_media("description", {r.sha256: f"clip {r.path}" for r in refs})

    return describe


class TestFirstCallDecides:
    """넘치는 슬라이스는 첫 호출의 ``ensure_within`` 이 라이브 규칙으로 — 요약·설명, 실패하면 경고 + FIFO."""

    def _resume_smaller(self, tmp_path, monkeypatch, window):
        sd, refs = _eight_video_session(tmp_path, monkeypatch)
        ctx = ContextManager(sd, binding=_binding(window), resume=True)
        ctx.add({"role": "user", "content": "And the first line of c1.mp4?"})
        return ctx, refs

    def test_smaller_window_compacts_with_descriptions(self, tmp_path, monkeypatch):
        """창이 줄어 다시 열림(모델 교체) — 영상 8개가 요약·설명으로 남는다(종전: 말없이 빠짐)."""
        ctx, refs = self._resume_smaller(tmp_path, monkeypatch, 32_768)
        summaries, described = [], []
        ctx.set_compactor(
            lambda msgs, **kw: summaries.append(msgs) or "## Goal\nx\n## Progress\ny"
        )
        ctx.set_describer(_fake_describer(ctx, described))
        target = live_target(32_768)
        ctx.ensure_within(target)
        assert len(summaries) == 1
        assert [r.sha256 for r in described] == [r["sha256"] for r in refs]
        assert len(ctx.media_list) == 8
        assert all(
            line.endswith(f"— clip c{i + 1}.mp4")
            for i, line in enumerate(ctx.media_list)
        )
        assert ctx.get_estimated_tokens() <= target
        assert ctx.get_raw_messages()[-1]["content"] == "And the first line of c1.mp4?"

    def test_failed_summary_warns_then_drops(self, tmp_path, monkeypatch):
        ctx, _ = self._resume_smaller(tmp_path, monkeypatch, 32_768)
        warnings = []
        monkeypatch.setattr(
            "agent_cli.context.manager.render_compaction_progress",
            lambda **kw: warnings.append(kw) if kw.get("phase") == "warning" else None,
        )

        def fail(msgs, **kw):
            raise RuntimeError("server said no")

        ctx.set_compactor(fail)
        target = live_target(32_768)
        ctx.ensure_within(target)
        assert len(warnings) == 1 and "server said no" in warnings[0]["reason"]
        assert ctx.get_estimated_tokens() <= target

    def test_single_record_larger_than_the_window(self, tmp_path, monkeypatch):
        """창보다 큰 레코드 하나(영상 20개, 추정 240K) — 첫 호출의 압축이 그것을 설명과 함께 내보낸다."""
        monkeypatch.chdir(tmp_path)
        refs = []
        for i in range(20):
            p = tmp_path / f"v{i}.mp4"
            p.write_bytes(mp4_bytes() + bytes([i]) * 32)
            refs.append(media.make_ref(p).to_dict())
        sd = tmp_path / "s"
        ContextManager(sd, binding=_binding()).add(
            {"role": "user", "content": "Compare all of these.", "media": refs}
        )
        ctx = ContextManager(sd, binding=_binding(), resume=True)
        assert len(ctx.get_raw_messages()) == 1  # 종전에도 마지막 하나는 남았다
        ctx.add({"role": "user", "content": "Which one had the red frame?"})
        described = []
        ctx.set_compactor(lambda msgs, **kw: "## Goal\nx\n## Progress\ny")
        ctx.set_describer(_fake_describer(ctx, described))
        ctx.ensure_within(live_target(WINDOW))
        assert len(described) == 20 and len(ctx.media_list) == 20
        assert [m["content"] for m in ctx.get_raw_messages()] == [
            "Which one had the red frame?"
        ]


class TestOffset:
    def test_restore_without_compaction_state_starts_at_zero(self, tmp_path):
        """compaction.json 없이 다시 열면 기록 전체 — 첫 서수 0, 오프셋 0 (종전: 잘라 싣고 오프셋은 0 으로 어긋남)."""
        sd = tmp_path / "s"
        ctx = ContextManager(sd, max_context_tokens=15)
        for i in range(10):
            ctx.add({"role": "user", "content": f"msg-{i}"})
        resumed = ContextManager(sd, max_context_tokens=15, resume=True)
        assert resumed._cache_hidx == list(range(10))
        assert resumed._dynamic_start_index == 0

    def test_screen_folds_nothing_the_restore_used_to_drop(self, tmp_path):
        """모델 시점(``ctx_view``): 압축이 내보낸 것이 없으면 접을 경계도 없다 (종전: 복원이 버린 앞 7개가 "컨텍스트 밖")."""
        sd = tmp_path / "s"
        ctx = ContextManager(sd, max_context_tokens=15)
        for i in range(10):
            ctx.add({"role": "user", "content": f"msg-{i}"})
        resumed = ContextManager(sd, max_context_tokens=15, resume=True)
        assert resumed.context_view()["gone"] is None

    def test_invalid_offset_restores_from_zero(self, tmp_path):
        sd = tmp_path / "s"
        ctx = ContextManager(sd, max_context_tokens=100_000)
        for i in range(4):
            ctx.add({"role": "user", "content": f"msg-{i}"})
        ctx._dynamic_start_index = 99
        ctx._save_compaction_json()
        resumed = ContextManager(sd, max_context_tokens=100_000, resume=True)
        assert resumed._cache_hidx == list(range(4))
        assert resumed._dynamic_start_index == 0

    def test_offset_slice_is_loaded_whole_past_the_budget(self, tmp_path):
        """압축한 세션: 요약 뒤의 슬라이스를 예산을 넘어도 통째로 (종전: 앞에서부터 pop)."""
        sd = tmp_path / "s"
        ctx = ContextManager(sd, max_context_tokens=100_000)
        ctx.set_compactor(lambda msgs, **kw: "## Goal\nx\n## Progress\ny")
        for i in range(6):
            ctx.add({"role": "user", "content": f"q{i} " * 40})
        assert ctx.compact_now().compacted
        start = ctx._dynamic_start_index
        for i in range(6, 12):
            ctx.add({"role": "user", "content": f"q{i} " * 40})
        resumed = ContextManager(sd, max_context_tokens=50, resume=True)
        assert resumed._cache_hidx == list(range(start, 12))
        assert resumed.summary


class TestFork:
    def test_fork_carries_the_parents_summary(self, tmp_path):
        """fork 는 compaction.json 도 복사한다 — 자식은 부모의 요약과 그 뒤 기록을 받는다 (종전: history 만, 요약 없음)."""
        parent = ContextManager(tmp_path / "p", max_context_tokens=100_000)
        parent.set_compactor(lambda msgs, **kw: "## Goal\nx\n## Progress\ny")
        for i in range(6):
            parent.add({"role": "user", "content": f"q{i} " * 40})
            parent.add({"role": "assistant", "content": f"a{i} " * 40})
        assert parent.compact_now().compacted
        parent.fork_context_to(tmp_path / "child")
        child = ContextManager(
            tmp_path / "child", max_context_tokens=100_000, resume=True
        )
        assert (tmp_path / "child" / "compaction.json").exists()
        assert child.summary == parent.summary

        def shape(ctx):
            return [(m["role"], m["content"]) for m in ctx.get_raw_messages()]

        assert shape(child) == shape(parent)
        assert child._cache_hidx == parent._cache_hidx
