"""서버가 디코딩하지 못한 그림을 막는 일 — 런·resume 을 넘어서 (영상 1단계, PROP-media-stage1 §2.3).

모든 시나리오는 같은 세션 디렉터리에서 런을 이어 돌린다(웹 방의 말 하나 = 런 하나, resume 도 같다).
보낸 요청은 공급자 경계(``media.expand``)를 직접 돌려 모델이 받을 모양으로 본다.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import requests
from PIL import Image

from agent_cli import images, media
from agent_cli.context.manager import ContextManager
from agent_cli.providers.base import LLMResponse
from agent_cli.providers.capabilities import ModelCapabilities
from tests.loop_ports import TEST_PORTS
from tests.loopkit import run_loop

UNDECODABLE = (
    '{"error":{"message":"image_url does not contain a decodable image.",'
    '"type":"invalid_request_error","param":"image_url"}}'
)
LINE = (
    "not shown: the server could not decode it — the file is damaged or "
    "incomplete; regenerate it)"
)


def _400() -> requests.HTTPError:
    r = requests.Response()
    r.status_code = 400
    return requests.HTTPError(f"400 Error: {UNDECODABLE}", response=r)


def _png(path, color):
    Image.new("RGB", (40, 20), color).save(path, format="PNG")


def _run(sdir, replies, *, query="look", resume=False, query_media=None):
    """같은 세션에서 런 하나 — 돌려주는 것은 (결과, 보낸 요청들의 펼친 모양)."""
    provider = MagicMock()
    provider.call.side_effect = [
        r if isinstance(r, Exception) else LLMResponse(content=json.dumps(r))
        for r in replies
    ]
    result = run_loop(
        ports=TEST_PORTS,
        query=query,
        provider=provider,
        capabilities=ModelCapabilities(
            context_window=32768,
            max_output_tokens=4096,
            supports_thinking=False,
            supports_vision=True,
        ),
        model="m",
        ctx=ContextManager(session_dir=sdir, resume=resume),
        max_turns=8,
        query_media=query_media,
    )
    sent = [_expanded(c.kwargs) for c in provider.call.call_args_list]
    return result, sent


def _expanded(kwargs) -> str:
    """보낸 요청을 공급자 경계로 펼쳐, 그림 조각은 ``<IMG>`` 로 적은 한 덩어리 글."""
    out = []
    for m in media.expand(
        kwargs["messages"],
        seen=lambda _k: True,
        parts={"image": lambda mime, b64: {"type": "image_url"}},
    ):
        c = m["content"]
        if isinstance(c, list):
            out.append(c[0]["text"])
            out.extend("<IMG>" for p in c[1:])
        else:
            out.append(c)
    return "\n".join(out)


def test_block_survives_into_the_next_run(tmp_path, monkeypatch):
    """막음은 기록에 있다 — 같은 세션의 다음 런(resume 도 같다)은 처음부터 사유 줄을 보내고
    400 을 다시 받지 않는다."""
    monkeypatch.chdir(tmp_path)
    _png(tmp_path / "bad.png", (0, 0, 255))
    sdir = tmp_path / "s"
    r1, sent1 = _run(
        sdir,
        [
            {"action": "view_image", "path": "bad.png"},
            _400(),
            {"action": "complete", "result": "done"},
        ],
    )
    assert r1.success and f"(image bad.png {LINE}" in sent1[2]
    r2, sent2 = _run(
        sdir,
        [{"action": "complete", "result": "again"}],
        query="and now?",
        resume=True,
    )
    assert r2.success
    assert len(sent2) == 1  # 400 없음
    assert "<IMG>" not in sent2[0] and f"(image bad.png {LINE}" in sent2[0]


def test_first_call_of_a_run_blocks_only_the_new_image(tmp_path, monkeypatch):
    """새 런의 첫 호출에서 400 이 나도(그 런의 질의에 붙은 그림) 막히는 것은 마지막
    assistant 메시지 뒤의 그림뿐 — 앞 런에서 잘 보낸 그림은 그대로 간다."""
    monkeypatch.chdir(tmp_path)
    _png(tmp_path / "good.png", (0, 255, 0))
    _png(tmp_path / "bad.png", (0, 0, 255))
    sdir = tmp_path / "s"
    r1, _ = _run(
        sdir,
        [
            {"action": "view_image", "path": "good.png"},
            {"action": "complete", "result": "seen"},
        ],
    )
    assert r1.success
    r2, sent2 = _run(
        sdir,
        [_400(), {"action": "complete", "result": "done"}],
        query="and this one?",
        resume=True,
        query_media=[media.make_ref(tmp_path / "bad.png").to_dict()],
    )
    assert r2.success
    assert f"(image bad.png {LINE}" in sent2[1]
    assert f"(image good.png {LINE}" not in sent2[1] and "<IMG>" in sent2[1]


def test_unblocked_wording_is_the_image_constant():
    assert images.SERVER_UNDECODABLE in LINE


def _history(sdir) -> list[str]:
    return (
        (sdir / "history.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    )


def test_the_block_is_written_onto_the_reference_after_the_retry(tmp_path, monkeypatch):
    """재시도가 성공한 뒤 history.jsonl 의 그 참조에 ``blocked`` 가 적힌다 — 줄 수·순서는
    그대로, 다른 줄은 바이트 그대로."""
    monkeypatch.chdir(tmp_path)
    _png(tmp_path / "bad.png", (0, 0, 255))
    sdir = tmp_path / "s"
    before: list[str] = []

    def snapshot_then_400():
        before.extend(_history(sdir))
        return _400()

    provider_replies = [
        {"action": "view_image", "path": "bad.png"},
        None,  # 자리 — 아래에서 400 으로
        {"action": "complete", "result": "done"},
    ]
    provider = MagicMock()
    calls = iter(provider_replies)

    def fake_call(**kwargs):
        r = next(calls)
        if r is None:
            raise snapshot_then_400()
        return LLMResponse(content=json.dumps(r))

    provider.call.side_effect = fake_call
    run_loop(
        ports=TEST_PORTS,
        query="look",
        provider=provider,
        capabilities=ModelCapabilities(
            context_window=32768,
            max_output_tokens=4096,
            supports_thinking=False,
            supports_vision=True,
        ),
        model="m",
        ctx=ContextManager(session_dir=sdir),
        max_turns=8,
    )
    after = _history(sdir)
    n = len(before)
    assert len(after) > n  # 재시도 뒤에 덧붙은 줄들
    changed = [i for i in range(n) if before[i] != after[i]]
    (i,) = changed  # 그 참조가 든 관찰 레코드 한 줄만 바뀌었다
    rec = json.loads(after[i])
    (ref,) = rec["media"]
    assert ref["blocked"] == images.SERVER_UNDECODABLE
    del ref["blocked"]
    assert rec == json.loads(before[i])  # 바뀐 것은 그 칸 하나


def test_a_failed_retry_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _png(tmp_path / "bad.png", (0, 0, 255))
    sdir = tmp_path / "s"
    r, sent = _run(sdir, [{"action": "view_image", "path": "bad.png"}, _400(), _400()])
    assert not r.success and len(sent) == 3
    assert not any(
        ref.get("blocked")
        for line in _history(sdir)
        for ref in json.loads(line).get("media") or []
    )


def test_the_boundary_summary_call_carries_the_pending_leave_out():
    """재시도 대기 중의 경계 요약 호출은 본 호출과 같게 뺀 모양을 싣는다(접두가 같도록)."""
    from agent_cli.loop.llm import LLMCaller

    caller = LLMCaller.__new__(LLMCaller)
    caller._leave_out = {"abc": images.SERVER_UNDECODABLE}
    caller.cfg = MagicMock(capabilities=ModelCapabilities(32768, 4096, False))
    caller.ctx = None
    caller.prompt = MagicMock(system="s")
    caller._function_schemas = lambda: None
    caller.provider = MagicMock()
    ref = {"path": "a.png", "mime": "image/png", "bytes": 1, "sha256": "abc"}
    caller._boundary_summary_call([{"role": "user", "content": "x", "media": [ref]}])
    (sent,) = caller.provider.call.call_args.kwargs["messages"]
    assert sent["media"] == [{**ref, "blocked": images.SERVER_UNDECODABLE}]


def test_a_blocked_ref_costs_no_tokens():
    ref = {"path": "a.png", "mime": "image/png", "bytes": 1, "sha256": "x"}
    ref.update(width=2000, height=2000)
    assert media.message_media_tokens({"media": [ref]}) == 4000
    blocked = {**ref, "blocked": images.SERVER_UNDECODABLE}
    assert media.message_media_tokens({"media": [blocked]}) == 0


def test_the_summariser_does_not_get_a_blocked_image():
    from agent_cli.context.manager import _evicted_image_refs

    ok = {"path": "a.png", "mime": "image/png", "bytes": 1, "sha256": "a"}
    bad = {"path": "b.png", "mime": "image/png", "bytes": 1, "sha256": "b"}
    bad["blocked"] = images.SERVER_UNDECODABLE
    assert _evicted_image_refs([{"media": [ok, bad]}]) == [ok]


def test_new_media_is_what_came_after_the_last_assistant_message():
    def m(role, *shas, blocked=()):
        refs = [
            {"path": f"{s}.png", "mime": "image/png", "bytes": 1, "sha256": s}
            | ({"blocked": "x"} if s in blocked else {})
            for s in shas
        ]
        return {"role": role, "content": "", "media": refs}

    msgs = [m("user", "a"), m("assistant"), m("user", "b", "c", blocked="c")]
    msgs.append(m("user", "b"))
    assert [r.sha256 for r in media.new_media(msgs)] == ["b"]
    assert [r.sha256 for r in media.new_media([m("user", "a")])] == ["a"]
