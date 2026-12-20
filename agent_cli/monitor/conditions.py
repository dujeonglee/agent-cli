"""감시 조건 3종 — `type` 키로 찾는 작은 레지스트리 (docs/monitor/DESIGN.md §4.2).

조건 추가 = 클래스 하나 + `@register`, 소비 지점 0. `DialectBase`·`Tool`·
`render/<name>.py` 와 같은 방식이다.

세 종류로 좁힌 경위는 §4.2 에 있다. 요약하면:

- `exit` **삭제** — `shell` 이 `start_new_session` 없이 `subprocess.run(shell=True)`
  라 `&` 로 띄운 자식은 재부모화된다. 부모가 아닌 우리 스레드는 `waitpid` 를 못
  하므로 "종료 코드 포함"이 명세부터 불가능했다. 관용구
  ``( cmd; echo "EXIT:$?" ) > log 2>&1 &`` + `match` 가 대신한다.
- `interval` **삭제** — 주기형 `command` 가 상위집합이다(`interval` 은 "시간이
  됐다"만 알려 모델이 로그를 다시 읽어야 하는데, 주기 `command` 는 내용을 보고문에
  실어 온다 → 턴 하나 절약).
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from agent_cli import osdep

# 주기 `command` 한 번의 실행 상한 — 폴링 스레드를 오래 잡으면 다른 모니터가 밀린다.
COMMAND_TIMEOUT_S = 30


@dataclass
class Match:
    """조건 발화 1건. ``lines`` 가 보고문 본문이 된다. ``retire`` 가 비어 있지
    않으면 발화가 아니라 **물러남**(사유) — 레지스트리가 마지막 보고를 남기고
    감시를 해제한다 (v10.47.0 `match` 의 조용함 한도)."""

    lines: list[str] = field(default_factory=list)
    retire: str = ""
    #: 적중 수 (v10.111.0+, None = ``lines`` 의 줄 수). 보고 본문 줄과 적중이 다른
    #: 조건이 직접 센다 — `command` 한 번의 발화는 stdout 이 여러 줄이어도 한 번이다.
    count: int | None = None

    @property
    def hits(self) -> int:
        return len(self.lines) if self.count is None else self.count


class Condition(ABC):
    """``st`` 는 이 모니터의 가변 상태(바이트 커서·inode·마지막 실행 시각).

    레지스트리가 모니터당 dict 하나를 들고 매 틱 넘긴다 — 조건 객체 자신은
    **상태를 갖지 않는다**(영속·재시작이 dict 하나만 다루면 되도록).
    """

    type: ClassVar[str]

    @abstractmethod
    def check(self, st: dict, *, now: float) -> Match | None: ...

    def register(self, *, observed_at: float | None) -> tuple[dict, str]:
        """등록 시점 한 번 — ``(초기 상태, 등록 관찰에 덧붙일 한 줄)``.

        ``observed_at`` 은 모델이 **마지막 도구 결과를 받은 시각**(없으면 None).
        기본은 아무것도 안 한다; `match` 가 "파일이 이미 있을 때" 를 여기서 다룬다.
        """
        return {}, ""

    def describe(self) -> str:
        """보고문 머리줄에 쓸 한 줄 — 모니터가 여럿일 때 어느 것인지 알아야 한다."""
        return self.type


_REGISTRY: dict[str, type[Condition]] = {}


def register(cls: type[Condition]) -> type[Condition]:
    _REGISTRY[cls.type] = cls
    return cls


#: 조건의 **서명 키** — 이 키들이 있으면 그 조건이다 (v10.67.0). 세 집합은 서로
#: 겹치지 않아(`command` / `file`+`pattern` / `file`+`idle`) 라벨 없이 결정된다.
#: 종전 `when.type` 라벨은 레지스트리(`_REGISTRY[type]`)의 키가 와이어에 새어
#: 나온 것이었다 — 모델이 서술은 맞게 하고 라벨만 빠뜨린 호출이 15턴 거절됐다
#: (docs/monitor/DESIGN.md §4.2).
_SIGNATURES: tuple[tuple[str, frozenset[str]], ...] = (
    ("command", frozenset({"command"})),
    ("match", frozenset({"file", "pattern"})),
    ("silence", frozenset({"file", "idle"})),
)

#: 모델이 보는 세 모양 — 인자 짝으로 (v10.79.0). 종전 ``{command, every}`` 중괄호와
#: 내부 조건 이름(`match`·`silence`)은 모델이 쓰는 어휘가 아니었다.
SHAPES = "`command` + `every`, `file` + `pattern`, or `file` + `idle`"
# ── 모델이 보는 문구 (v10.111.0) ─────────────────────────────
# 조건 조립의 거절, 등록 안내, 발화·물러남 줄. 실행과 ``prompts.inventory`` 의 표본
# (`_monitor_result_samples`)이 같은 출처를 쓴다 — 표기 가드(tests/test_prompt_notation.py).
MIXED = "give one condition — {shapes}; yours mixes {given}"
NOT_ONE = "the condition must be one of {shapes} — {why}"
ONLY_SOME = "yours has only {given}"
NONE_GIVEN = "none of those arguments were given"
NOT_OBJECT = "condition arguments must be an object"
#: ``{pair}`` 는 `file` + `pattern` 처럼 백틱 짝, ``{key}`` 는 인자 이름.
NEEDS = "{pair} needs `{key}`"
BAD_REGEX = '`pattern` "{pattern}" is not a valid regex — {why}'
#: 기간 인자(`silent`·`idle`·`every`)를 못 읽었을 때 — ``{why}`` 는 `parse_duration` 의 사유.
BAD_DURATION = "`{arg}` — {why}"
IDLE_ZERO = "`idle` must be longer than zero"
#: 등록 때 파일이 이미 있고 모델이 못 본 작은 내용 — 전부 새 줄로 본다.
REGISTER_SMALL_NEW = (
    "The file already exists (modified {when}, {age}s ago, after your "
    "last tool result) and is small, so its current contents count "
    "as new lines — expect a report shortly."
)
#: 등록 때 파일이 이미 있다 — 근거만 준다. ``{rel}`` 은 아래 셋 중 하나, ``{tail}`` 은
#: ``LAST_MATCH`` 또는 ``NO_MATCH_YET``.
REGISTER_EXISTING = (
    "The file already exists (modified {when}, {age}s ago, {rel}); "
    "lines written before now are not reported. {tail}"
)
REL_NO_OBSERVATION = "before this registration"
REL_AFTER = "after your last tool result"
REL_BEFORE = "before your last tool result"
LAST_MATCH = (
    'Its last line matching the pattern: "{line}" — not a new event; '
    "decide whether it is what you are waiting for."
)
NO_MATCH_YET = "No existing line matches the pattern."
#: 조용함 한도로 물러남 — ``{what}`` 은 ``NEVER_APPEARED`` 또는 ``UNCHANGED_SINCE``.
SILENT_RETIRE = (
    "silent for {minutes}m without a match — the file {what}; the writer is "
    "probably gone. Retiring (set `silent` to change the limit)."
)
NEVER_APPEARED = "never appeared"
UNCHANGED_SINCE = "unchanged since {when}"
#: `file` + `idle` 발화 줄 — 아직 없는 파일이면 ``{where}`` 에 ``NOT_CREATED`` 가 붙는다.
IDLE_HIT = "{where} — no change for {seconds}s"
NOT_CREATED = "{file} (not created yet)"
#: 지켜보는 파일이 글이 아니다 — 물러나는 사유이자 등록 거절 글(`read_file` 과 같은 낱말). ``{at}`` 은 파일의 바이트 위치.
NOT_TEXT = "monitor: {file} is not UTF-8 text (at byte {at}) — it cannot be watched for a pattern."
BINARY = "monitor: {file} is a binary file (at byte {at}) — it cannot be watched for a pattern."
COMMAND_TIMEOUT = "(command did not finish within {seconds}s)"
COMMAND_NO_OUTPUT = "(exit 0, no output)"
DESCRIBE_MATCH = "`file` + `pattern` on {file}"
DESCRIBE_IDLE = "`file` + `idle` on {file} for {duration}"
DESCRIBE_COMMAND = "`command` + `every` running `{command}` every {duration}"

#: 서명 + 그 조건이 받는 선택 키 — 이 밖의 조건 키가 섞이면 거절.
_ALLOWED = {
    "command": frozenset({"command", "every"}),
    "match": frozenset({"file", "pattern"}),
    "silence": frozenset({"file", "idle"}),
}
_COND_KEYS = frozenset().union(*_ALLOWED.values())


def infer_type(spec: dict) -> str:
    """키 집합 → 조건 이름. 서명 하나에 정확히 맞아야 한다 — 둘 이상에 걸치거나
    (``file`` + ``command``) 서명 밖 조건 키가 남으면(``file`` + ``pattern`` +
    ``every``) 섞인 것으로 거절한다: 조용히 하나를 고르면 모델은 제 호출이 맞았다고
    배운다(실측: 평평 1판이 `file+pattern+every` 를 match 로 받아 영원히 안 울렸다)."""
    present = {k for k, v in spec.items() if v not in (None, "")}
    cond = present & _COND_KEYS
    hits = [kind for kind, keys in _SIGNATURES if keys <= cond]
    if len(hits) == 1 and cond <= _ALLOWED[hits[0]]:
        return hits[0]
    given = ", ".join(f"`{k}`" for k in sorted(cond))
    if hits:
        raise ValueError(MIXED.format(shapes=SHAPES, given=given))
    raise ValueError(
        NOT_ONE.format(
            shapes=SHAPES,
            why=ONLY_SOME.format(given=given) if given else NONE_GIVEN,
        )
    )


def build(spec: dict) -> Condition:
    """조건 인자(도구 인자 그대로, 평평한 dict) → Condition. 종류는 키 집합으로
    정한다(`infer_type`). 잘못된 파라미터는 ValueError (도구가 ToolResult 로
    변환한다 — `constants.parse_duration` 과 같은 분업)."""
    if not isinstance(spec, dict):
        # ValueError 로 통일한다 — 호출자(도구)가 ToolResult 로 변환하는데
        # 예외 종류가 갈리면 변환부가 둘이 된다.
        raise ValueError(NOT_OBJECT)  # noqa: TRY004
    cls = _REGISTRY[infer_type(spec)]
    return cls.from_spec(spec)  # type: ignore[attr-defined]


# ── 파일 커서 공용 ──────────────────────────────────────────


def _stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except OSError:
        return None


def _cursor_reset_needed(st: dict, stt: os.stat_result) -> bool:
    """파일이 **갈렸는가** — 축소(truncate)와 **inode 변경**(logrotate 의 rename)
    둘 다 본다.

    크기만 보면 rename 로테이션을 놓친다: 새 파일이 한 틱 안에 옛 오프셋을
    넘어서면 크기는 커진 채라 "정상 전진"으로 읽히고, **그 사이 줄을 통째로
    건너뛴다.** `st_ino` 는 필드 하나다.
    """
    if st.get("ino") not in (None, stt.st_ino):
        return True
    return stt.st_size < st.get("offset", 0)


@register
class MatchCondition(Condition):
    """파일의 **새 줄**에서 정규식을 찾는다.

    커서는 **등록 시점의 EOF 에서 시작**한다(0 이 아니다) — 이미 수십 MB 쌓인
    로그에 모니터를 걸면 과거 전체가 한꺼번에 매치된다. 단 **등록 때 없던
    파일은 0 에서 시작**한다 — 없는 동안 쌓인 과거가 없으니 나타난 내용
    전부가 새 줄이다. 첫 관측에서 EOF 로 잡으면 통째로 생기는 파일(결과를
    한 번에 쓰는 스크립트, `done.txt` 류)은 영영 발화하지 않는다(v10.31.1).

    **등록 때 파일이 이미 있으면** (v10.34.0, :meth:`register`): 하니스는 그
    내용이 "지난 빌드의 ERROR(역사)" 인지 "방금 끝난 작업의 READY(사건)" 인지
    내용만으로는 알 수 없다. 그래서 판정 대신 **근거**를 준다 — 등록 관찰에
    mtime 과 "모델의 마지막 도구 결과 **이후/이전** 수정" 과 패턴에 맞는 마지막
    줄(꼬리 `MONITOR_PREVIEW_TAIL_BYTES` 만 읽음)을 적는다. 애매하지 않은 경우
    (이후 수정 + 파일이 `MONITOR_REPLAY_MAX_BYTES` 이하)만 커서를 0 에 두어
    다음 틱에 정상 발화시킨다 — 작은 파일은 결과·상태 파일이라 전부 새 내용일
    확률이 높고, 큰 파일은 누적 로그라 앞쪽이 옛것일 확률이 높다(틀려도 안전한
    쪽: 큰 결과 파일은 알림 대신 정보로 온다). 실측 사례: 넛지 A/B cand-4 —
    `done.txt` 가 등록 2초 전에 써져 EOF 시작으로는 영영 안 울렸다.

    **전제: append-only 로그.** 같은 크기로 제자리 덮어쓰기(rewrite-in-place)는
    보이지 않는다 — 크기도 inode 도 안 바뀌기 때문이다. 감시 대상은 리다이렉션된
    스크립트 출력이라 append 가 정상이고, 이걸 잡으려면 매 틱 전문을 다시 읽어야
    해서 비용이 뒤집힌다. 알고 두는 한계다.
    """

    type = "match"

    def __init__(self, file: str, pattern: str, silent_s: int = 0):
        self.file = file
        self.pattern = pattern
        self._re = re.compile(pattern)
        #: 조용함 한도(초, v10.47.0): 파일이 이만큼 안 바뀌면(없는 채로도) 물러난다.
        #: 0 = 끔. 셸 A/B 실측: 끝 줄을 안 쓰는 로그·죽은 producer 의 로그를 2시간
        #: 기다리다 run 이 멈췄다 — 멈춤을 깨우기로 바꾼다.
        self.silent_s = max(0, int(silent_s))

    @classmethod
    def from_spec(cls, spec: dict) -> MatchCondition:
        file = str(spec.get("file") or "").strip()
        pattern = str(spec.get("pattern") or "")
        if not file:
            raise ValueError(NEEDS.format(pair="`file` + `pattern`", key="file"))
        if not pattern:
            raise ValueError(NEEDS.format(pair="`file` + `pattern`", key="pattern"))
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(BAD_REGEX.format(pattern=pattern, why=exc)) from None
        from agent_cli.constants import MONITOR_SILENT_DEFAULT_S, parse_duration

        raw = spec.get("silent")
        if raw in (None, ""):
            silent_s = MONITOR_SILENT_DEFAULT_S
        else:
            try:
                silent_s = parse_duration(str(raw))
            except ValueError as exc:
                raise ValueError(BAD_DURATION.format(arg="silent", why=exc)) from None
        return cls(file, pattern, silent_s)

    def describe(self) -> str:
        # 모델이 쓰는 말은 인자 짝뿐이다 (v10.79.0) — 종전 "match · <file>"
        return DESCRIBE_MATCH.format(file=self.file)

    def register(self, *, observed_at: float | None) -> tuple[dict, str]:
        from agent_cli.constants import (
            MONITOR_PREVIEW_TAIL_BYTES,
            monitor_replay_max_bytes,
        )

        path = Path(self.file).expanduser()
        stt = _stat(path)
        if stt is None:
            return {}, ""  # 없는 파일 = 대기; 나타나면 0 부터 (check 참조)
        size, mtime = stt.st_size, stt.st_mtime
        after = observed_at is not None and mtime > observed_at
        when = time.strftime("%H:%M:%S", time.localtime(mtime))
        age = max(0, int(time.time() - mtime))
        cap = monitor_replay_max_bytes()
        if after and (cap < 0 or size <= cap):
            # 모델이 못 본 내용이고 작다 — 전부 새 줄로 본다.
            note = REGISTER_SMALL_NEW.format(when=when, age=age)
            return {"offset": 0, "ino": stt.st_ino}, note
        if observed_at is None:
            rel = REL_NO_OBSERVATION
        elif after:
            rel = REL_AFTER
        else:
            rel = REL_BEFORE
        last = self._last_matching_line(path, size, MONITOR_PREVIEW_TAIL_BYTES)
        tail = LAST_MATCH.format(line=last) if last is not None else NO_MATCH_YET
        return {}, REGISTER_EXISTING.format(when=when, age=age, rel=rel, tail=tail)

    def _last_matching_line(self, path: Path, size: int, tail_bytes: int) -> str | None:
        """꼬리 ``tail_bytes`` 안에서 패턴에 맞는 마지막 줄 — 큰 로그도 비용 고정. 그 꼬리가 글이 아니면
        ``ValueError``(등록을 거절하는 문장) — 잘라 읽은 첫 줄은 판정 **전에** 버리고(첫머리에서 잘린 글자는 깨진 것이
        아니다), 끝의 덜 끝난 글자는 꼬리일 뿐이다."""
        try:
            with path.open("rb") as f:
                start = size - tail_bytes if size > tail_bytes else 0
                f.seek(start)
                chunk = f.read()
        except OSError:
            return None
        if start:
            cut = chunk.find(b"\n") + 1  # 잘린 첫 줄은 버린다(줄바꿈이 없으면 전부)
            start, chunk = start + (cut or len(chunk)), chunk[cut:] if cut else b""
        problem = self._not_text(chunk, start)
        if problem:
            raise ValueError(problem[0])
        end, _ = osdep.text_split(chunk)
        for ln in reversed(osdep.decode_output(chunk[:end]).splitlines()):
            if self._re.search(ln):
                return ln
        return None

    def _not_text(self, chunk: bytes, start: int) -> tuple[str, int] | None:
        """새로 읽은 바이트가 글이 아니면 ``(문장, 덩어리 안의 위치)`` — 문장에는 파일의 바이트 위치. 글이면 None.
        NUL 은 바이너리 — OS 와 무관하다(Windows 의 코드 페이지는 NUL 도 글로 풀어 버린다)."""
        nul = chunk.find(b"\0")
        _, bad = osdep.text_split(chunk)
        if nul >= 0 and (bad is None or nul <= bad):
            return BINARY.format(file=self.file, at=start + nul), nul
        if bad is not None:
            return NOT_TEXT.format(file=self.file, at=start + bad), bad
        return None

    def _silent(self, st: dict, stt: os.stat_result | None, now: float) -> Match | None:
        """조용함 한도 — 파일의 (크기, mtime) 가 마지막으로 바뀐 시각을 ``st`` 에
        들고, 한도를 넘으면 물러남을 돌려준다. 없는 파일은 등록 시각부터 센다."""
        if not self.silent_s:
            return None
        sig = (stt.st_size, stt.st_mtime) if stt is not None else None
        if st.get("sig") != sig:
            st["sig"] = sig
            st["last_change"] = now
            return None
        since = st.get("last_change") or st.get("registered_at") or now
        if now - since < self.silent_s:
            return None
        m = self.silent_s // 60
        when = time.strftime("%H:%M:%S", time.localtime(since))
        what = NEVER_APPEARED if stt is None else UNCHANGED_SINCE.format(when=when)
        return Match(retire=SILENT_RETIRE.format(minutes=m, what=what))

    def check(self, st: dict, *, now: float) -> Match | None:
        path = Path(self.file).expanduser()
        stt = _stat(path)
        quiet = self._silent(st, stt, now)
        if quiet is not None:
            return quiet
        if stt is None:
            # 아직 없는 파일 = **대기**, 죽음이 아니다. 스크립트가 나중에
            # 만드는 로그가 정상 경로다(§9 테스트 계획). 나타나면 전부 새
            # 줄이므로 커서를 0 에 둔다 — 등록 때 있던 파일이 사라진 경우는
            # 커서를 건드리지 않는다(다시 생기면 inode 가 달라 어차피 리셋).
            st.setdefault("offset", 0)
            return None
        if "offset" not in st:
            # 등록 때 있던 파일의 첫 관측 — 지금의 EOF 부터 본다.
            st["offset"] = stt.st_size
            st["ino"] = stt.st_ino
            return None
        if _cursor_reset_needed(st, stt):
            st["offset"] = 0
        st["ino"] = stt.st_ino
        if stt.st_size <= st["offset"]:
            return None
        start = st["offset"]
        try:
            with path.open("rb") as f:
                f.seek(start)
                chunk = f.read()
        except OSError:
            return None
        problem = self._not_text(chunk, start)
        if problem:
            # 글만 지켜본다 — 깨진 줄 **앞**의 줄은 마저 보고 그 적중을 물러남 보고에 싣는다(뒤는 보지 않는다)
            why, at = problem
            text = osdep.decode_output(chunk[: chunk.rfind(b"\n", 0, at) + 1])
            hits = [ln for ln in text.splitlines() if self._re.search(ln)]
            return Match(hits, retire=why)
        # 끝의 덜 끝난 여러 바이트 글자는 다음 읽기로 넘긴다(그 바이트만 — 줄바꿈 없는 마지막 줄은 지금 본다)
        end, _ = osdep.text_split(chunk)
        st["offset"] = start + end
        text = osdep.decode_output(chunk[:end])
        hits = [ln for ln in text.splitlines() if self._re.search(ln)]
        return Match(hits) if hits else None


@register
class SilenceCondition(Condition):
    """파일이 ``seconds`` 동안 조용하면 발화 — **침묵은 성공이 아니다.**

    기준 시각은 ``max(mtime, registered_at)`` 이다. mtime 만 쓰면 아직 쓰기
    시작 전인 로그(또는 오래된 로그)에 모니터를 건 순간 **즉시 발화**한다.
    """

    type = "silence"

    def __init__(self, file: str, seconds: int):
        self.file = file
        self.seconds = seconds

    @classmethod
    def from_spec(cls, spec: dict) -> SilenceCondition:
        from agent_cli.constants import parse_duration

        file = str(spec.get("file") or "").strip()
        if not file:
            raise ValueError(NEEDS.format(pair="`file` + `idle`", key="file"))
        try:
            seconds = parse_duration(str(spec.get("idle")))
        except ValueError as exc:
            raise ValueError(BAD_DURATION.format(arg="idle", why=exc)) from None
        if seconds <= 0:
            raise ValueError(IDLE_ZERO)
        return cls(file, seconds)

    def describe(self) -> str:
        from agent_cli.constants import format_duration

        return DESCRIBE_IDLE.format(
            file=self.file, duration=format_duration(self.seconds)
        )

    def check(self, st: dict, *, now: float) -> Match | None:
        path = Path(self.file).expanduser()
        stt = _stat(path)
        base = st.get("registered_at", now)
        last = max(stt.st_mtime, base) if stt is not None else base
        if now - last < self.seconds:
            return None
        quiet = int(now - last)
        where = self.file if stt is not None else NOT_CREATED.format(file=self.file)
        return Match([IDLE_HIT.format(where=where, seconds=quiet)])


@register
class CommandCondition(Condition):
    """``every`` 초마다 명령을 돌리고 **exit 0 이면** 발화. stdout 이 보고 본문.

    **주기 실행이지 스트리밍이 아니다.** 스트리밍이면
    ``grep --line-buffered``/``awk fflush()`` 를 정확히 써야 하고, 한 단이라도
    버퍼링하면 매치가 갇혀 **조용히 아무 알림도 안 온다** — 선언형을 고른 바로
    그 실패 모드를 탈출구가 다시 들여오는 꼴이다. 주기 실행은 프로세스가
    끝나므로 **구조적으로** 플러시된다(지시가 아니라 구조로 해결).
    """

    type = "command"

    def __init__(self, command: str, every: int):
        self.command = command
        self.every = every

    @classmethod
    def from_spec(cls, spec: dict) -> CommandCondition:
        from agent_cli.constants import MONITOR_INTERVAL_MIN_S, parse_duration

        command = str(spec.get("command") or "").strip()
        if not command:
            raise ValueError(NEEDS.format(pair="`command` + `every`", key="command"))
        raw = spec.get("every", MONITOR_INTERVAL_MIN_S)
        try:
            every = parse_duration(str(raw))
        except ValueError as exc:
            raise ValueError(BAD_DURATION.format(arg="every", why=exc)) from None
        # clamp (거부 아님) — §10.2
        every = max(MONITOR_INTERVAL_MIN_S, every)
        return cls(command, every)

    def describe(self) -> str:
        from agent_cli.constants import format_duration

        return DESCRIBE_COMMAND.format(
            command=self.command[:60], duration=format_duration(self.every)
        )

    def check(self, st: dict, *, now: float) -> Match | None:
        last = st.get("last_run")
        if last is not None and now - last < self.every:
            return None
        st["last_run"] = now
        try:
            cmd_args, shell_kw = osdep.shell_args(self.command, None)
            proc = subprocess.run(
                cmd_args,
                **shell_kw,
                capture_output=True,
                timeout=COMMAND_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return Match([COMMAND_TIMEOUT.format(seconds=COMMAND_TIMEOUT_S)], count=1)
        if proc.returncode != 0:
            return None
        out = osdep.decode_output(proc.stdout).strip()
        return Match(out.splitlines() if out else [COMMAND_NO_OUTPUT], count=1)
