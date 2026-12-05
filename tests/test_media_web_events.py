"""웹 카드의 매체 표시 줄 — 서버 쪽 두 이벤트 (영상 입력 5단계, PROP-media-stage5 §0.1).

- ``media_mark``: 기록 칸(``blocked``·``description``)이 적힐 때 한 번 — ``ContextManager.record_on_media`` 가 부른다.
- ``media_view``: ``separate_media`` 모델의 본 호출마다 빠지는 매체(sha256 → 나중 종류) — 다른 모델은 없다.
웹 렌더러는 ``media_mark`` 를 버퍼에, ``media_view`` 를 스코프별 sticky 로(바뀔 때만) 보낸다.
"""

from __future__ import annotations

from agent_cli import media
from agent_cli.render.web import WebRenderer
from agent_cli.render.web_hub import WebConnection
from tests.test_media_describe import DONE, FakeProvider, png, run
from tests.test_media_video import mp4_bytes, write


def _spy(monkeypatch):
    marks: list[tuple[str, dict]] = []
    views: list[dict] = []
    monkeypatch.setattr(
        "agent_cli.context.manager.render_media_mark",
        lambda field, values: marks.append((field, dict(values))),
    )
    monkeypatch.setattr(
        "agent_cli.loop.llm.render_media_view", lambda left: views.append(dict(left))
    )
    return marks, views


class TestLoopEvents:
    def _setup(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        write(tmp_path / "demo.mp4", mp4_bytes())
        return img

    def test_separate_model_reports_what_each_call_leaves_out(
        self, tmp_path, monkeypatch
    ):
        img = self._setup(tmp_path, monkeypatch)
        marks, views = _spy(monkeypatch)
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, "A box.", DONE])
        assert run(tmp_path, p, query_media=[img]).success
        # 본 호출 둘: 그림만 → 빠짐 없음, 영상이 나중 → 그림이 빠짐. 설명 호출은 보내지 않는다.
        assert views == [{}, {img["sha256"]: "video"}]
        assert marks == [("description", {img["sha256"]: "A box."})]

    def test_other_models_send_no_view(self, tmp_path, monkeypatch):
        img = self._setup(tmp_path, monkeypatch)
        _, views = _spy(monkeypatch)
        p = FakeProvider([{"action": "view_video", "path": "demo.mp4"}, DONE])
        assert run(tmp_path, p, query_media=[img], separate=False).success
        assert views == []

    def test_left_out_names_the_later_kind(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        img = media.make_ref(png(tmp_path / "a.png")).to_dict()
        vid = media.make_ref(write(tmp_path / "v.mp4", mp4_bytes())).to_dict()
        msgs = [
            {"role": "user", "content": "", "media": [vid]},
            {"role": "user", "content": "", "media": [img]},
        ]
        assert media.left_out(msgs, lambda k: True) == {vid["sha256"]: "images"}
        assert media.left_out(msgs, lambda k: k == "image") == {}
        assert media.left_out(msgs[:1], lambda k: True) == {}


class TestRecordOnMediaEmits:
    def test_blocked_mark_reaches_the_renderer(self, tmp_path, monkeypatch):
        from agent_cli.context.manager import ContextManager

        monkeypatch.chdir(tmp_path)
        marks, _ = _spy(monkeypatch)
        ref = media.make_ref(png(tmp_path / "a.png")).to_dict()
        ctx = ContextManager(session_dir=tmp_path / "s")
        ctx.add({"role": "user", "content": "x", "media": [ref]})
        ctx.record_on_media("blocked", {ref["sha256"]: "the server rejected it — no"})
        assert marks == [("blocked", {ref["sha256"]: "the server rejected it — no"})]


def _bare(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "ts"}


class TestWebRenderer:
    def test_media_mark_is_buffered_for_reconnects(self):
        r = WebRenderer()
        r.media_mark("blocked", {"a" * 64: "why"})
        snapshot = r.hub.register(WebConnection(id="c"))
        marks = [_bare(d) for e, d in snapshot if e == "media_mark"]
        assert marks == [{"field": "blocked", "values": {"a" * 64: "why"}}]

    def test_media_view_is_sticky_and_sent_only_on_change(self):
        r = WebRenderer()
        c = WebConnection(id="c1")
        r.hub.register(c)
        r.media_view({"a" * 64: "video"})
        r.media_view({"a" * 64: "video"})
        r.media_view({})
        sent = []
        while not c.queue.empty():
            ev, data = c.queue.get_nowait()
            if ev == "media_view":
                sent.append(_bare(data))
        assert sent == [{"left_out": {"a" * 64: "video"}}, {"left_out": {}}]
        snapshot = r.hub.register(WebConnection(id="c2"))
        assert [_bare(d) for e, d in snapshot if e == "media_view"] == [
            {"left_out": {}}
        ]

    def test_scoped_view_carries_task_id(self):
        r = WebRenderer()
        r.begin_scope(task_id="t-1", kind="run", label="x", agent="a")
        try:
            r.media_view({"b" * 64: "images"})
        finally:
            r.end_scope(task_id="t-1")
        snapshot = r.hub.register(WebConnection(id="c"))
        views = [_bare(d) for e, d in snapshot if e == "media_view"]
        assert views == [{"left_out": {"b" * 64: "images"}, "task_id": "t-1"}]


class TestRunStartNotice:
    """웹 표면의 런 시작 알림 — 질의에 딸린 매체를 모델이 못 볼 때 한 줄."""

    def _notices(self, caps, refs):
        from types import SimpleNamespace

        from agent_cli.web.surface import WebSurface
        from tests.binding_support import make_binding

        lines = []
        renderer = SimpleNamespace(status=lambda state, msg: lines.append((state, msg)))
        surface = WebSurface(
            renderer=renderer,
            server=None,
            ctx=None,
            binding=make_binding(
                provider=SimpleNamespace(capability_transport=None),
                capabilities=caps,
                model="m",
            ),
            dispatch=lambda *a: True,
        )
        surface.run_starting(SimpleNamespace(media=refs))
        return lines

    def test_one_notice_per_kind_the_model_cannot_see(self):
        """종류마다 그 종류의 능력으로 — 영상만 붙인 질의는 영상 알림만(종전: 그림 능력만 봐서 그림 알림이
        뜨거나 아무것도 없었다)."""
        from agent_cli.providers.capabilities import ModelCapabilities

        img = {"path": "a.png", "mime": "image/png", "bytes": 1, "sha256": "a" * 64}
        vid = {"path": "v.mp4", "mime": "video/mp4", "bytes": 1, "sha256": "b" * 64}
        image_line = (
            "error",
            (
                "this model cannot view images — the attachment reaches it as a "
                "placeholder line only"
            ),
        )
        video_line = (
            "error",
            (
                "this model takes no video input — the attachment reaches it as a "
                "placeholder line only"
            ),
        )
        sees_images = ModelCapabilities(1, 1, False, supports_vision=True)
        blind = ModelCapabilities(1, 1, False, supports_vision=False)
        sees_both = ModelCapabilities(
            1, 1, False, supports_vision=True, video_input="video_url"
        )
        assert self._notices(sees_images, [vid]) == [video_line]
        assert self._notices(blind, [vid]) == [video_line]
        assert self._notices(blind, [img, vid, img]) == [image_line, video_line]
        assert self._notices(sees_both, [img, vid]) == []
