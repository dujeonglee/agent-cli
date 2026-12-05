"""세션 영속화의 디스크 I/O primitive (C5, v4.47.0).

정책 0 — 모든 함수가 ``path`` 를 인자로 받는 순수 I/O 다. 압축 정책
상태(summary/file_list/offset …)와 캐시 재구성은 ContextManager 소유
그대로: store 경계 비교(A vs B)에서 ``_dynamic_start_index`` 소유권
역전 때문에 상태-소유 클래스(B)가 성립 불가함을 확인하고 primitive
함수(A)로 확정했다. 두 번째 스토리지 백엔드가 실재하거나 fake-store
수요가 monkeypatch 로 감당 안 될 때 클래스로 승격한다 (호출부가 이미
이 모듈로 수렴돼 있어 저비용).

저장 패턴은 :mod:`agent_cli.fsio` 규율을 따른다 — compaction.json 은
원자 교체(이전의 고정-tmp 는 v4.27.1 status.json 레이스와 같은 패턴이라
유니크 tmp 로 교정), history.jsonl 은 가드 append. history.jsonl 을 다시 쓰는 길은
:func:`rewrite_records` 하나 — 줄 수·순서는 그대로 두고 바뀐 레코드의 줄만 다시
직렬화한다(서버가 거절한 매체를 그 참조에 적을 때, docs/vision/DESIGN.md §15).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

from agent_cli.fsio import append_line, atomic_write_json, atomic_write_text

# Bump when the compaction.json schema changes incompatibly — loader
# ignores files with a different version (falls back to fresh state).
COMPACTION_JSON_VERSION = 1


def append_record(path: Path, record: dict) -> None:
    """history.jsonl 에 레코드 1건 append (가드 append 패턴)."""
    append_line(path, json.dumps(record, ensure_ascii=False))


def rewrite_records(path: Path, change: Callable[[dict], dict | None]) -> None:
    """history.jsonl 의 레코드를 제자리에서 고친다 — ``change`` 가 새 레코드를 돌려준 줄만
    다시 직렬화하고(``append_record`` 와 같은 꼴), 나머지 줄은 원문 바이트 그대로. 줄 수·
    순서가 같아 줄 번호로 레코드를 가리키는 읽는 쪽(재생의 서수, ``history`` 의 ``loc``,
    resume 의 ``dynamic_start_index``)이 그대로 맞는다. 원자 교체라 읽는 쪽은 옛 파일이나
    새 파일 하나만 본다. 덧붙이는 쪽과 같은 스레드(루프)에서만 부른다."""
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines(keepends=True)
    out: list[str] = []
    changed = False
    for line in lines:
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue
        new = change(rec) if isinstance(rec, dict) else None
        if new is None:
            out.append(line)
            continue
        out.append(json.dumps(new, ensure_ascii=False) + "\n")
        changed = True
    if changed:
        atomic_write_text(path, "".join(out))


def load_records(path: Path) -> list[dict]:
    """history.jsonl 전체를 관용 파싱 (깨진 줄은 건너뜀)."""
    with open(path, "r", encoding="utf-8") as f:
        raw_lines = [line.strip() for line in f if line.strip()]
    records: list[dict] = []
    for line in raw_lines:
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def save_compaction(path: Path, state: dict) -> None:
    """compaction.json 원자 저장. ``state`` 는 manager 가 소유한 압축
    상태의 스냅샷 dict — version 스탬프는 여기서 찍는다."""
    atomic_write_json(path, {"version": COMPACTION_JSON_VERSION, **state})


def load_compaction(path: Path) -> dict | None:
    """compaction.json 로드 — 부재/파손/버전 불일치는 None (fresh 시작)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != COMPACTION_JSON_VERSION:
        return None
    return data


def fork_context(src_dir: Path, dst_dir: Path) -> Path:
    """컨텍스트 폴더의 ``history.jsonl`` 과 ``compaction.json`` 을 fork 대상 폴더로 복사 — 대상 history 경로를
    돌려준다(delegate fork 모드). 자식은 이것을 resume 한다: 부모가 마지막으로 본 것(요약 + 그 뒤 기록)을 그대로
    받는다(F1 — 종전엔 history 만 복사해 자식이 부모의 요약 없이 기록의 일부만 받았다). 없는 파일은 건너뛴다."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    for name in ("history.jsonl", "compaction.json"):
        if (src_dir / name).is_file():
            shutil.copy2(src_dir / name, dst_dir / name)
    return dst_dir / "history.jsonl"


def save_token_ratio(path: Path, ratio: float, samples: int) -> None:
    """token_ratio.json 원자 저장 — 서버 실측으로 잰 토큰/바이트 비율."""
    atomic_write_json(path, {"version": 1, "ratio": ratio, "samples": samples})


def load_token_ratio(path: Path) -> tuple[float, int] | None:
    """token_ratio.json 로드 — 부재/파손/이상값은 None (미실측으로 시작)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    ratio = data.get("ratio")
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or ratio <= 0:
        return None
    samples = data.get("samples")
    return float(ratio), samples if isinstance(samples, int) else 1
