"""``agent-cli web`` 의 펌프 표면 (``pump.PumpSurface``, docs/pump/DESIGN.md).

run 과 다른 것만 여기 있다: 전송 버튼 상태(``worker_idle/busy``), 말풍선 에코, Stop 버튼의 중단 핸들(``server.set_stop_handle``), 웹 전용 슬래시
명령(``/help``·``/sh``·``/compact``)이 공용 디스패치보다 먼저, 런 예외는
화면에 알리고 계속(워커가 죽으면 큐만 쌓인다), 결과 파일은 없다(화면이 결과).
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from agent_cli.providers.capabilities import binding_sees_kind

#: 매체 딸린 메시지가 그 종류를 못 보는 모델에 갈 때의 알림 — 종류마다 (그림 v10.60.0, 영상 5단계). run 은
#: 부트 검사로 즉시 끝내지만 웹은 런을 열어야 다음 메시지를 받는다.
NOT_SEEN_NOTICES = {
    "image": (
        "this model cannot view images — the attachment reaches it as a "
        "placeholder line only"
    ),
    "video": (
        "this model takes no video input — the attachment reaches it as a "
        "placeholder line only"
    ),
}


class WebSurface:
    graceful_interrupt = True  # Stop 버튼 = 턴 경계의 우아한 중단

    def __init__(self, *, renderer, server, ctx, binding, dispatch: Callable):
        self._renderer = renderer
        self._server = server
        self._ctx = ctx
        self._binding = binding  # 런 시작 알림의 능력 조회 (세션의 ModelBinding)
        self._dispatch = dispatch  # (text, stop_event) -> bool
        # 이 런의 중단 핸들 — 워커는 하나라 두 런이 겹치지 않는다. 종전엔
        # 반복마다 클로저가 잡았다(``noqa: B023``).
        self._stop: threading.Event | None = None

    def idle(self) -> None:
        # 프런트에 "다음 메시지 대기" — ``_latest_worker_state`` 로 가서
        # 새로 연 클라이언트도 스냅샷 재생으로 같은 전송 버튼 상태에 선다.
        self._renderer.worker_idle()

    def busy(self) -> None:
        # 다음 dequeue 까지 바쁨 — 그 사이의 확인 대화 대기도 포함.
        self._renderer.worker_busy()

    def echo(self, item: dict) -> None:
        # 메일이 연 런은 부르지 않는다 (v10.51.0) — 그 런의 관찰 줄이 메일이고, 바빴다면 메일은 입력창 위
        # 대기열에 서 있다가 주입됐다.
        hidx = getattr(self._ctx, "next_ordinal", None)
        text = item.get("text") or ""
        nickname = item.get("nickname") or ""
        self._renderer.push_user_message(
            f"[{nickname}]: {text}",
            author=nickname,
            hidx=hidx,
            media=item.get("media") or None,  # v10.60.0 말풍선 아래 썸네일
        )

    def bind_stop(self, event: threading.Event | None) -> None:
        self._stop = event
        self._server.set_stop_handle(event)

    def route(self, text: str, *, item: dict | None = None) -> bool:
        from agent_cli.command_table import IMAGES_NOT_TAKEN, command_takes_images
        from agent_cli.web.slash import WebDispatchOutput, handle_slash_command

        handled = handle_slash_command(
            text, self._renderer, ctx=self._ctx
        ) or self._dispatch(text, self._stop, item)
        if handled and (item or {}).get("media") and not command_takes_images(text):
            WebDispatchOutput(self._renderer).agent_dispatch_result(
                IMAGES_NOT_TAKEN, False
            )
        return handled

    def run_starting(self, start) -> None:
        # 못 보는 모델에 매체가 왔다: 런은 연다(자리표시 줄로 가고 공급자가 사유를 적는다) — 다만 화면에
        # 종류마다 한 줄 알린다. 그림 프로브 결과는 기억되므로 다음 `/api/media/support` 부터 그림 첨부가 막힌다.
        kinds = dict.fromkeys(
            str(r.get("mime", "")).split("/", 1)[0] for r in start.media or []
        )
        for kind in kinds:
            if kind in NOT_SEEN_NOTICES and not binding_sees_kind(self._binding, kind):
                self._renderer.status("error", NOT_SEEN_NOTICES[kind])

    def run_ended(self, result) -> None:
        pass  # 화면이 결과다

    def run_failed(self, exc: Exception) -> bool:
        # 프런트가 보게 밀어 넣고 워커는 다음 메시지를 계속 받는다.
        self._renderer.error(f"Worker error: {exc}", 0)
        return True
