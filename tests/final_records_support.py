"""최종 답이 그려지는 기록 모양 — 레코드 단위 테스트와 웹 `--resume` 브라우저 테스트가 같은 장면을 쓴다.

장면마다 ``(history 레코드들, 라이브가 그린 final 수)``. 레코드는 지금 루프가 실제로 남기는 모양이다:
실행된 `complete` 은 언제나 ops 가 `complete` 하나인 종결 레코드(`_terminal_record`)를 따로 남기고, 여러 호출의 응답
레코드(`turn.record`)는 모델이 쓴 ops 를 그대로 남긴다."""

from __future__ import annotations


def _assistant(ops, thought="t", turn=1):
    return {
        "role": "assistant",
        "thought": thought,
        "turn": turn,
        "ops": [{"action": a, "action_input": ai} for a, ai in ops],
    }


def _obs(text, tool="batch", success=True, turn=1):
    return {
        "role": "user",
        "tool": tool,
        "success": success,
        "content": f"Observation: {text}",
        "turn": turn,
    }


DONE = {"result": "fixed", "answers": ["u-1"]}
QUERY = {"role": "user", "content": "fix it", "kind": "query", "request_id": "u-1"}

#: 장면 → (레코드, 라이브 final 수)
SCENES = {
    # 묶음 끝의 `complete` — 받아들여짐: 응답 레코드 + 종결 레코드
    "batch-accepted": (
        [
            QUERY,
            _assistant([("shell", {"command": "ls"}), ("complete", DONE)]),
            _obs("[1/2] shell — OK\na.txt", tool="shell"),
            _assistant([("complete", DONE)]),
        ],
        1,
    ),
    # D1 로 미룬 `complete` — 응답 레코드만(종결 레코드 없음), 다음 턴의 단독 `complete`
    "batch-held": (
        [
            QUERY,
            _assistant([("read_file", {"path": "no.txt"}), ("complete", DONE)]),
            _obs(
                "[1/2] read_file — FAILED\nno such file\n[2/2] batch — FAILED\nNot executed — `complete` "
                "came after a call that failed in this turn ([1/2] read_file), so it did not run: [2/2] complete.",
                tool="read_file+batch",
                success=False,
            ),
            _assistant([("complete", DONE)], turn=2),
        ],
        1,
    ),
    # 단독 `complete` 하나
    "single": ([QUERY, _assistant([("complete", DONE)])], 1),
    # 단독 `complete` 이 되돌려지고(라이브도 final 을 먼저 그린다) 다음 `complete` 으로 끝남
    "single-nagged": (
        [
            QUERY,
            _assistant([("complete", {"result": "fixed"})]),
            _obs(
                "your result is recorded, but your `complete` did not say which items it closes",
                tool="",
            ),
            _assistant([("complete", DONE)], turn=2),
        ],
        2,
    ),
}
