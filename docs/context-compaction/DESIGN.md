# Context Compaction — Design

> Status: Draft
> Date: 2026-05-22
> Owner: claude (RFC)
> Companion: [REQUIREMENTS.md](REQUIREMENTS.md), [TEST_PLAN.md](TEST_PLAN.md)

## 0. 아키텍처 개요

```
ContextManager.add(message)
   │
   │ cache.append(message); _cache_tokens += ...
   ↓
ContextManager._maybe_compact()           ← 신규 (replaces _evict)
   │
   ├─ if _cache_tokens > 0.9 * max_context_tokens:
   │     try:
   │         summary, file_list = _compact()         ← 신규
   │         (LLM 호출 + script 추출)
   │     except CompactionError:
   │         render_status("warning", "Compaction failed, falling back to FIFO")
   │         _evict_fifo()                            ← 기존 동작 그대로
   │
   ├─ if success:
   │     _summary = summary
   │     _file_list.update(new_paths)                ← 누적
   │     _cache = anchor + new dynamic               ← 절반 evict 결과
   │     _save_compaction_json()
   ↓
ContextManager.get_messages()              ← 변경
   │
   │ if _summary: yield [system, summary_msg, file_list_msg, ...dynamic]
   │ else:        yield _cache (기존 동작)
   ↓
LLM 호출
```

## 1. 새 상태 (ContextManager 인스턴스 변수)

```python
# 신규 인스턴스 변수
self._summary: str = ""              # 누적 요약. 빈 문자열 = 미발생
self._file_list: list[str] = []      # 누적 파일 path (deduped, sorted)
self._compaction_count: int = 0      # 트리거 횟수. 디버깅 / 측정
self._last_compacted_at: str = ""    # ISO timestamp. compaction.json 동기화 검증

# 기존
self._cache: list[dict] = ...
self._cache_tokens: int = ...
self.max_context_tokens: int = ...
```

## 2. 핵심 메서드

### 2.1 `_maybe_compact() -> None`

`add()`의 마지막에 호출 (기존 `_evict()` 자리). 90% threshold + belt-and-braces fallback.

```python
def _maybe_compact(self) -> None:
    """Trigger compaction when cache exceeds 90% of budget.

    Two-layer safety:
      1. Try ``_compact()`` (LLM summarisation + cache rebuild).
      2. After (1) — success or failure — if cache is *still* over the
         threshold, drop oldest with plain FIFO until in budget.

    Layer 2 catches two distinct cases under one path:
      (a) ``_compact()`` raised CompactionError (LLM failure, etc.).
      (b) ``_compact()`` succeeded but the resulting cache —
          ``anchor + summary (≤2000 tok) + file_list + retained half`` —
          is itself larger than ``threshold``. This is rare but real
          when ``max_context_tokens`` is small (e.g. 4K) and the
          summary cap dominates the dynamic half.
    The single FIFO fallback handles both without per-case branching.
    """
    threshold = int(self.max_context_tokens * _COMPACTION_THRESHOLD_RATIO)
    if self._cache_tokens <= threshold:
        return
    try:
        self._compact()
    except CompactionError as e:
        render_compaction_progress(phase="warning", reason=str(e))
        # falls through to the belt-and-braces FIFO below
    # Belt-and-braces: drop oldest until in budget. Idempotent — no-op
    # when ``_compact()`` already brought the cache below the threshold.
    if self._cache_tokens > threshold:
        self._evict_fifo()
```

### 2.2 `_compact() -> None`

핵심 흐름. evict 대상 선정 → 요약 → 파일 추출 → cache 재구성 → 영속화.

```python
def _compact(self) -> None:
    """Evict ~half of dynamic messages, summarise them, accumulate
    file list, persist to compaction.json. Raises CompactionError on
    LLM / I/O failure."""
    anchor, evict_set, retained = self._split_for_compaction()

    if not evict_set:
        return  # nothing to compact (cache too small)

    # LLM 호출 — 실패 시 CompactionError raise
    new_summary = self._summarize_messages(evict_set)

    # 스크립트 추출 — 실패 시 빈 리스트 (compaction 자체는 성공)
    new_paths = self._extract_file_paths(evict_set)

    # 누적 — 이전 요약과 evict 절반을 합쳐 새 요약 생성 (재귀 단계)
    if self._summary:
        # 두 번째 이후 compaction: 이전 요약을 prefix로 LLM에게 주고
        # 새 evict 메시지와 함께 더 큰 요약 생성. 길이 cap 적용.
        new_summary = self._merge_summaries(self._summary, new_summary)

    self._summary = new_summary
    self._file_list = self._merge_file_lists(self._file_list, new_paths)
    self._cache = anchor + retained
    self._cache_tokens = self._recompute_tokens()
    self._compaction_count += 1
    self._last_compacted_at = _now_iso()
    self._save_compaction_json()
```

### 2.3 `_split_for_compaction() -> tuple[anchor, evict, retained]`

```python
def _split_for_compaction(
    self,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Partition cache into three regions:
       anchor    = [system prompt only]   (영구 보존)
       evict     = oldest dynamic, ~50% tokens of remainder
       retained  = newer dynamic, the rest
    
    Last user query is naturally in ``retained`` (newest end). No
    explicit safeguard needed.
    """
    anchor: list[dict] = []
    dynamic_start = 0
    if self._cache and self._cache[0].get("role") == "system":
        anchor = [self._cache[0]]
        dynamic_start = 1
    dynamic = self._cache[dynamic_start:]

    dynamic_tokens = sum(_estimate_message_tokens(m) for m in dynamic)
    target_evict = dynamic_tokens // 2

    evict: list[dict] = []
    evicted_tokens = 0
    for msg in dynamic:
        if evicted_tokens >= target_evict:
            break
        evict.append(msg)
        evicted_tokens += _estimate_message_tokens(msg)

    retained = dynamic[len(evict):]
    return anchor, evict, retained
```

**미답 요청 원문 핀 (v10.41.0).** 위 걷기에서 `_pinned_indices()` 의 레코드 —
루프가 `set_open_requests(cb)` 로 등록한 `run_requests` 의 id 를 `request_id`
로 단 user 레코드 — 는 evict 에 넣지 않고 `kept` 에 모아 `retained` 의 머리에
원래 순서대로 둔다. 목표(`target_evict`)와 총량 모두 핀을 제외하고 센다.
근거: 요청 본문은 history 에만 있고 꼬리 `## Open Requests` 는 앞 120자뿐이라,
오래 미답인 요청을 요약기에 맡기면 흐려졌다(요약 프롬프트의 TASK 는 "원래
요청" 이지 "아직 안 답한 요청" 이 아니다). 요약 상한(`_SUMMARY_CHAR_CAP//4`
토큰)보다 큰 요청은 핀하지 않는다 — 원문 보존은 요약보다 쌀 때만 뜻이 있다.
핀은 FIFO(`_pop_oldest_evictable`)도 건너뛰되, 핀과 꼬리만 남으면 핀을 버린다
(창에 안 맞는 프롬프트는 구제 불가 — 전진 보장이 우선). resume 오프셋은
마지막으로 빠진 레코드 **다음** 캐시 서수다(핀 서수로 두면 요약된 구간을
다시 읽는다; resume 땐 런이 끝나 핀도 없다). 모델 시점 뷰는 `gone.kept` 로
경계 앞에 남은 핀 서수를 알리고 프런트는 그 카드를 접지 않는다.

### 2.4 `_summarize_messages(messages) -> str`

LLM 호출 한 번 — 재귀 단계도 같은 호출 path.

```python
def _summarize_messages(self, messages: list[dict]) -> str:
    """Call the main LLM to summarise evicted messages. Raises
    CompactionError on provider error / parse failure."""
    if not messages:
        return ""
    if self._compactor_callback is None:
        raise CompactionError("no compactor callback registered")
    try:
        summary = self._compactor_callback(messages)
    except Exception as e:  # noqa: BLE001 — provider boundary
        raise CompactionError(f"summariser raised: {e}") from e
    if not isinstance(summary, str) or not summary.strip():
        raise CompactionError("summariser returned empty/non-string")
    return summary
```

### 2.5 재귀 단계 — 단일 호출

이전엔 두 단계 LLM 호출 (evict → new summary, merge(prev, new) → final). 두 호출은:
- 비용 2배 (요약 LLM 호출 두 번)
- 첫 호출이 prev 컨텍스트 없이 만들어져 정보 손실 가능 (예: "사용자가 원래 X 요청했다"는 사실 모르고 evict만 봄)

**개선: prev summary를 evict messages 앞에 prior context로 prepend → 한 번의 호출**:

```python
# _compact() 안
if self._summary:
    prior_context_msg = {
        "role": "user",
        "content": (
            "## Running summary of earlier conversation\n\n"
            f"{self._summary}\n\n"
            "Below are NEW messages to fold into this running summary. "
            "Produce one updated summary."
        ),
    }
    summarize_input = [prior_context_msg] + list(evict_set)
else:
    summarize_input = list(evict_set)

new_summary = self._summarize_messages(summarize_input)
```

- 첫 compaction: prev 없음 → evict만 input
- 재귀 단계: prev가 context로 들어가 LLM이 작업 도메인 전체 인식 + 일관된 통합 summary 생성
- LLM 호출 1번 — 비용 절반

### 2.6 `_extract_file_paths(messages) -> list[str]`

스크립트 추출 (LLM 호출 없음). tool record 기반.

```python
_PATH_TOOLS = {"write_file", "edit_file", "read_file", "code_index"}

def _extract_file_paths(self, messages: list[dict]) -> list[str]:
    """Walk evicted messages, extract path field from known tool
    invocations. Shell commands skipped (FR-CC-5 decision)."""
    paths: list[str] = []
    for msg in messages:
        # Tool result entry shape: {role:user, tool:<name>, args:{...}, content:...}
        tool = msg.get("tool")
        if tool in _PATH_TOOLS:
            args = msg.get("args", {})
            path = args.get("path", "")
            if path and path not in paths:
                paths.append(path)
        # Assistant action entry shape: {role:assistant, action:<name>, action_input:{...}}
        action = msg.get("action")
        if action in _PATH_TOOLS:
            ai = msg.get("action_input", {})
            if isinstance(ai, dict):
                path = ai.get("path", "")
                if path and path not in paths:
                    paths.append(path)
        # Delegate: subagent별 결과는 별도 디렉토리 — 그 안의 액션은
        # 부모 ctx에서 접근 불가. v1는 delegate 자체만 path 추가.
        if action == "delegate":
            ai = msg.get("action_input", {})
            if isinstance(ai, dict):
                tasks = ai.get("tasks", [])
                for t in tasks if isinstance(tasks, list) else []:
                    if isinstance(t, dict) and "agent" in t:
                        paths.append(f"<delegate:{t['agent']}>")
    return paths
```

### 2.7 `get_messages() -> list[dict]`

기존 시그니처 유지. 요약/파일리스트 있을 때 합성 메시지 prepend.

```python
def get_messages(self) -> list[dict]:
    """Return cached messages converted to natural language for LLM.
    
    When a summary is present, prepend two synthesised messages right
    after the system prompt: one with the recursive summary, one
    with the accumulated file list. Wire format plugins handle them
    as plain user-role messages (no format-specific conversion)."""
    result: list[dict] = []
    cache = self._cache

    if cache and cache[0].get("role") == "system":
        result.append(_to_natural_language(cache[0], self.wire_format))
        cache_rest = cache[1:]
    else:
        cache_rest = cache

    if self._summary:
        result.append({
            "role": "user",
            "content": f"## Summary of earlier conversation\n\n{self._summary}",
        })
    if self._file_list:
        listing = "\n".join(f"- {p}" for p in self._file_list)
        result.append({
            "role": "user",
            "content": f"## Files touched in earlier turns\n\n{listing}",
        })

    result.extend(
        _to_natural_language(msg, self.wire_format) for msg in cache_rest
    )
    return result
```

## 3. `compaction.json` 스키마

`session_dir/compaction.json`:

```json
{
  "version": 1,
  "summary": "user requested X, agent read A.py and B.py, found...",
  "file_list": [
    "agent_cli/main.py",
    "agent_cli/render/web.py",
    "<delegate:explorer>"
  ],
  "compaction_count": 3,
  "last_compacted_at": "2026-05-22T15:30:00Z",
  "dynamic_start_index": 47
}
```

### 필드

- ``version`` — 1. Forward-compat: 미지의 버전은 무시 + 빈 상태로 초기화.
- ``summary`` — 누적 요약 텍스트.
- ``file_list`` — 누적 path (sorted, deduped).
- ``compaction_count`` — 트리거 횟수. 측정 / 디버그.
- ``last_compacted_at`` — ISO 8601 timestamp.
- **``dynamic_start_index``** — ``history.jsonl`` 에서 dynamic 영역이
  시작하는 0-based offset. 즉 ``history[0:dynamic_start_index]`` 가
  evict + 요약된 영역. Resume 시 정확히 ``history[dynamic_start_index:]``
  를 cache로 로드해 summary 와 시간적으로 어긋나지 않게 보장.
- ``last_summary_shape``·``last_shape_fallback`` (v10.123.0) — 마지막 압축이 요약한
  모양(``"boundary"``/``"transcript"``)과 경계 모양을 버린 사유(없으면 ``""``). 관측용 —
  resume 은 읽기만 하고 동작에 쓰지 않는다(§8.11).

### Resume 흐름 (변경)

기존: ``history.jsonl`` 끝부터 budget까지 reverse 로드.

신규:
1. ``compaction.json`` 있고 ``dynamic_start_index >= 0`` 이면:
   - ``history[dynamic_start_index:]`` 만 forward 로드 (시간순)
   - budget 초과 시점에 oldest drop으로 trim — 단 일반적으로
     초과 안 함 (compaction 후 약 50% 였으니까)
2. ``compaction.json`` 없거나 invalid:
   - 기존 동작 (history 끝부터 reverse 로드 + budget)

이렇게 하면 budget 변경 (예: 10K → 20K) 후 resume 해도 summary 가
이미 요약한 메시지가 dynamic 에 *다시* 들어오지 않음.

### Edge case

- ``dynamic_start_index`` 가 ``len(history)`` 초과면 (history 가
  외부에서 잘렸거나 손상) → invalid, 기존 동작 fallback.
- ``compaction.json`` 의 ``summary`` 와 ``history.jsonl`` 끝 부분 사이
  consistency 는 ``dynamic_start_index`` 한 필드로 강제 — 외부 도구가
  history 만 수정하고 compaction.json 안 건드리면 invariant 깨짐
  (사용자가 직접 편집한 경우만). 일반 사용 경로 (run/chat/web) 는
  ContextManager 가 둘을 atomic 하게 같이 update.

## 4. 사용자 가시화 — render 모듈에 helper 집중

**원칙**: ContextManager는 UI 출력 직접 호출 X. `render_status` 같은 일반 메서드도 ContextManager가 직접 부르면 동일 텍스트 fragment가 호출처마다 흩어짐 — 향후 progress bar, spinner, web-specific 이벤트 추가 시 grep으로 찾아 다니는 패치. **모든 compaction 관련 UI 렌더링은 `agent_cli/render/__init__.py`의 helper 한 곳에 모은다.**

### 4.1 신규 helper (render 모듈)

`agent_cli/render/__init__.py`:

```python
from typing import Literal

CompactionPhase = Literal["start", "done", "warning"]

def render_compaction_progress(
    *,
    phase: CompactionPhase,
    old_tokens: int = 0,
    new_tokens: int = 0,
    evicted_count: int = 0,
    reason: str = "",
) -> None:
    """Surface compaction lifecycle to the user. Single entry point —
    ContextManager calls this helper rather than ``render_status``
    directly so the text shape (and any future presentation upgrade
    such as a progress bar, dedicated SSE event, or web toast) stays
    in one place.

    Phase semantics:
      - ``start``: just before LLM summarisation begins.
      - ``done``: after cache rebuilt with new summary + retained.
      - ``warning``: LLM summarisation failed; falling back to FIFO drop.
    """
    if phase == "start":
        _renderer.status(
            "info",
            f"Compacting context ({old_tokens:,} tokens, "
            f"{evicted_count} messages → summary)",
            0,
        )
    elif phase == "done":
        _renderer.status(
            "info",
            f"Compaction done ({old_tokens:,} → {new_tokens:,} tokens)",
            0,
        )
    elif phase == "warning":
        _renderer.status(
            "warning",
            f"Context compaction failed ({reason}); using FIFO drop instead.",
            0,
        )
```

### 4.2 ContextManager 호출 패턴

```python
# manager.py — _compact() 안에서
from agent_cli.render import render_compaction_progress

old_tokens = self._cache_tokens
render_compaction_progress(
    phase="start",
    old_tokens=old_tokens,
    evicted_count=len(evict_set),
)
# ... 본 작업 ...
render_compaction_progress(
    phase="done",
    old_tokens=old_tokens,
    new_tokens=self._cache_tokens,
)

# _maybe_compact() fallback path
render_compaction_progress(phase="warning", reason=str(e))
```

### 4.3 Surface 별 동작 (helper 내부에서 분기 X — `_renderer.status`가 처리)

- **CLI (MinimalRenderer.status)**: console.print 한 줄
- **Web (WebRenderer.status)**: SSE `status` 이벤트 → 프론트가 자동 표시 (기존 메커니즘)

`_renderer.status` 인터페이스 그대로 사용 — 새 abstract method 추가 안 함. 미래에 compaction 전용 SSE 이벤트 (progress bar 등)가 필요해질 때, 그 변경은 `render_compaction_progress` 본문에 모임. ContextManager / loop.py 변경 없음.

### 4.4 진짜 새 abstraction 필요 시점

다음 중 하나가 발생하면 helper를 넘어 abstract method 추가 검토:
- Compaction이 long-running (수초~수십초)으로 진행 progress bar 필요
- Web 프론트엔드에 dedicated UI (예: 헤더에 compaction count badge) 추가
- 사용자가 compaction을 명시적으로 trigger / cancel하는 인터랙션

v1은 helper로 충분. abstract method 추가는 위 조건 충족 시 별도 작업.

## 5. 자명한 default + 상수

```python
_COMPACTION_THRESHOLD_RATIO = 0.9       # FR-CC-2: 90%
_SUMMARY_CHAR_CAP = 8000                 # ~2000 tokens (4 chars/token 추정)
_PATH_TOOLS = {"write_file", "edit_file", "read_file", "code_index"}
```

## 6. AgentLoop 변경

### 6.1 Compactor callback 주입

`ContextManager`는 provider 직접 핸들 없음. compactor callback 주입:

> v10.123.0 의 계약(§8.11): `set_compactor(callback, boundary_room=…)`. 진입점은 하나
> — `callback(messages)` 는 전사 모양, `callback(messages, shape="boundary")` 는 경계
> 모양이고 `_compact` 가 모양을 고른다. `boundary_room` 이 없으면 전사 모양만 쓴다.
> 아래 코드는 최초 설계 그대로다.

```python
# loop.py AgentLoop._setup() 안
if self.ctx is not None and self._compaction_enabled():
    self.ctx.set_compactor(
        lambda msgs: self._llm_compact_summarize(msgs)
    )

def _compaction_enabled(self) -> bool:
    """NFR-CC-5: disabled via CLI flag or env var."""
    import os
    env = os.environ.get("AGENT_CLI_COMPACTION", "").strip().lower()
    if env in ("off", "false", "0", "disabled"):
        return False
    return getattr(self, "compaction_enabled", True)

def _llm_compact_summarize(self, messages: list[dict]) -> str:
    """Internal: call provider with a summarisation prompt + the
    evicted messages, return the summary text."""
    summarisation_prompt = (
        "Summarise the conversation below concisely. Preserve "
        "(a) the user's original intent, (b) key actions taken "
        "(tools used, files touched), (c) decisions made, (d) "
        "outcomes / discoveries. Stay under 2000 tokens. Plain text."
    )
    request_messages = [
        {"role": "system", "content": summarisation_prompt},
        *messages,
    ]
    response = self.provider.call(
        model=self.model,
        messages=request_messages,
        max_tokens=2000,
        # No tool calling — pure text completion. (v10.122.1 부터는
        # 스트리밍 — §8.8)
    )
    return response.content
```

### 6.2 CLI flag — `--no-compaction`

`main.py` 의 `run` / `chat` / `web` 세 명령 모두 동일 옵션:

```python
no_compaction: bool = typer.Option(
    False,
    "--no-compaction",
    help=(
        "Disable context compaction (LLM summarisation when cache "
        "exceeds 90% of budget). Falls back to plain FIFO drop. "
        "Use for measurement baseline / debugging."
    ),
)
```

`AgentLoop` 생성자에 `compaction_enabled=not no_compaction` 전달.
환경변수 ``AGENT_CLI_COMPACTION=off`` 가 CLI flag 보다 우선.

### 6.3 TurnRecorder — compaction event 기록

`agent_cli/recovery/observability.py` 의 `TurnRecorder` 에 메서드 추가:

```python
def record_compaction(
    self,
    *,
    tokens_before: int,
    tokens_after: int,
    evicted_count: int,
    fallback_used: bool,
    failure_signal: str | None,
    duration_ms: float,
) -> None:
    """Append a compaction event to turns.jsonl. Separate record
    type ('event': 'compaction') from per-turn records so analysis
    scripts can filter cleanly. No-op when recorder is disabled."""
    if not self.enabled or not self._fh:
        return
    row = {
        "event": "compaction",
        "tokens_before": tokens_before,
        "tokens_after": tokens_after,
        "evicted_count": evicted_count,
        "fallback_used": fallback_used,
        "failure_signal": failure_signal,
        "duration_ms": duration_ms,
        "timestamp": _now_iso(),
    }
    self._fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    self._fh.flush()
```

v10.123.0: `summary_shape`(`"boundary"`/`"transcript"`, 실패면 None)·`shape_fallback`
(경계 모양을 건너뛰거나 버린 사유, 안 썼거나 성공이면 None) 두 키가 더 붙는다(§8.11).

ContextManager 측에서 호출:

```python
# manager.py _compact() 안 (시작/종료)
t0 = time.monotonic()
fallback_used = False
failure_signal: str | None = None
old_tokens = self._cache_tokens
try:
    # ... 본 작업 ...
except CompactionError as e:
    failure_signal = "summary_failed"
    raise  # _maybe_compact 가 belt-and-braces 처리
finally:
    duration_ms = (time.monotonic() - t0) * 1000
    if self._recorder is not None:
        self._recorder.record_compaction(
            tokens_before=old_tokens,
            tokens_after=self._cache_tokens,
            evicted_count=len(evict_set),
            fallback_used=fallback_used,
            failure_signal=failure_signal,
            duration_ms=duration_ms,
        )
```

`AgentLoop._setup()` 에서 `self.ctx.set_recorder(self.recorder)` 호출
(`set_compactor` 와 같은 패턴, 단순 setter).

## 7. 변경 파일 목록

| 파일 | 변경 LOC (추정) | 종류 |
|---|---|---|
| `agent_cli/context/manager.py` | +200 / -10 | compaction logic, state, get_messages, dynamic_start_index |
| `agent_cli/context/_file_extract.py` (신규) | +60 | 스크립트 추출 헬퍼 (test 가능하도록 분리) |
| `agent_cli/loop.py` | +40 | compactor callback + recorder 주입, `_compaction_enabled` |
| `agent_cli/main.py` | +15 | `--no-compaction` flag (run/chat/web 세 명령) |
| `agent_cli/recovery/observability.py` | +25 | `TurnRecorder.record_compaction` 메서드 |
| `agent_cli/render/__init__.py` | +35 | `render_compaction_progress` helper (compaction 관련 모든 UI 렌더링 단일 진입점) |
| `README.md` | +20 | `--no-compaction` 옵션 설명 + 비활성 시 동작 + 사용 가이드 |
| `tests/test_context_compaction.py` (신규) | +350 | 단위 + 통합 + 회귀 |
| `docs/ARCHITECTURE.md` | +30 | compaction flow + dynamic_start_index 섹션 |
| `docs/context-compaction/{REQUIREMENTS,DESIGN,TEST_PLAN}.md` | +1100 (신규) | RFC |

**총 ~775 LOC** + RFC 1100줄.

## 8. 위험 / 결정 보류

### 8.1 LLM 비용

- Compaction 1회 = LLM 호출 1회 (요약 ~2000 토큰 입력 + ~1000 토큰 출력)
- 긴 세션에서 trigger 빈도가 너무 잦으면? 매 N turn마다 compaction = 응답 시간 ↑
- 측정: turns.jsonl에 compaction event 기록, 빈도 분석

### 8.2 요약 품질

- LLM이 핵심 누락 가능 (작은 모델 우려)
- v1 검증: 사용자 직접 long session run + 결과 평가
- 개선 옵션 (future): few-shot prompt, 도구 호출 빈도 별 가중치

### 8.3 재귀 요약 drift

- "이전 요약 + 새 evict 요약 → 통합 요약" 반복 시 의미 drift
- N회 compaction 후 원래 의도와 어긋날 수 있음
- 측정: 사용자가 세션 후반에 초기 작업 명시적으로 언급해 LLM 인식 확인

### 8.4 anchor 변경의 영향

- 첫 user query를 anchor에서 제거 — 첫 요약에 첫 query 본문 포함되어야 LLM이 그 의도 알 수 있음
- _summarize_messages가 첫 evict 시 첫 query를 evict에 포함하므로 자연 처리. 단 LLM 요약 prompt가 "preserve user's original intent" 같이 명시되어야 효과적

### 8.5 ContextManager의 LLM 의존

- 기존 ContextManager는 provider 무관 (token estimation만)
- compactor callback 주입으로 inversion of control — ContextManager가 LLM 직접 호출 안 함, AgentLoop이 주입
- 테스트 시 callback을 stub로 대체 가능 — 단위 테스트에서 실제 LLM 호출 안 함

### 8.6 Delegate sub-agent의 파일 액션

- subagent는 별도 ContextManager 인스턴스 (`session_dir/delegate_*`)
- parent의 _file_list에 subagent 내부 파일 액션 누락
- v1는 `<delegate:agent_name>` placeholder만. v2에서 delegate 결과 metadata 통해 통합 검토

### 8.7 미답 요청과 압축 (v10.41.0 — 결정)

- 문제: 런 도중 흡수된 요청이 오래 미답인 채 압축의 오래된 절반에 들면 꼬리의
  120자와 요약기의 해석만 남았다.
- 선택지: ① 원문을 evict 에서 제외(채택) ② 요약 프롬프트에 OPEN REQUESTS
  헤딩 + `run_requests` 입력 ③ 꼬리의 120자 제한 해제. ②는 요약기 품질에
  기대고, ③은 긴 요청이면 꼬리가 매 턴 비대해진다.
- 효과: 스타터 요청도 id 를 받으면(`query_request_id`) `run_requests` 에 있으므로
  런이 열려 있는 동안은 원문이 남는다 — FR-CC-4 의 "첫 query 는 anchor 아님" 은 런을 넘어서만 유효하다.
- 한계: 핀된 요청의 원문은 요약기 입력에서 빠지므로 요약의 TASK 는 그 요청을
  모른다(꼬리와 원문이 있으니 중복 없음). 측정: 창을 줄인 런처로 요청 흡수 →
  압축 → 답변에 그 요청의 세부가 남는지(아래 §9).

### 8.8 요약 호출의 전송 — 스트리밍 (v10.122.1)

- 문제: 요약 호출이 `on_chunk` 없이 나가 공급자가 비스트리밍 요청을 보냈다.
  접두 캐시 0% 인 수만 토큰 prefill + 최대 2000 토큰 생성이 끝날 때까지 바이트가
  하나도 안 흘러, 회사 게이트웨이(LiteLLM)가 504 로 끊었다(5xx 재시도 3회 동일).
- 비정상 종료 = 실패: 스트림은 오류를 예외가 아니라 `stop_reason` 으로 돌려준다.
  `server_error`(스트림 안 오류 이벤트)·`runaway`·`incomplete_tool_call` 이면 부분 글을
  요약으로 저장하지 않고 예외 → `CompactionError`(서버 문구 포함). `length`·정상
  종료·stop_reason 없음은 통과(finish_reason 을 안 보내는 서버가 있다).
- 결정: 본 호출과 같은 경로(`stream_with_reconnect`, 무진전 재연결, 세션의
  `stream_idle_timeout_s`·`stream_max_attempts`)를 탄다. 콜백은 no-op — 요약 글은
  그리지 않고 응답의 `content` 만 쓴다. 사고는 끈다(v10.122.3 부터 끔을 명시 —
  §8.10), 서버가 사고를 흘리면(`reasoning_content`·인라인 `<think>`) 스트림 조립이
  content 에서 떼어 낸다. `tools[]` 는 싣지 않는다(native_fc 도). usage 는 요약에
  쓰지 않는다.

### 8.9 `compact_now` 의 결과 — 실패는 실패로 (v10.122.2)

- 문제: 요약기 실패(`CompactionError`)를 경고로만 내고 `(before, before)` 를 돌려,
  web `/compact` 가 504 를 "Nothing to compact" 로 보고했다.
- 결정: `CompactResult(before, after, error, disabled)` + `compacted` 속성. web `/compact` 는
  `error` → `Compaction failed: <사유>`(success=False), `disabled` → `Compaction is off in
  this session.`(success=False), 줄었으면 `Compacted`, 아니면 `Nothing to compact`. 루프의
  context-clamp 재시도는 `compacted` 만 본다(종전과 같은 판정). CLI(`run`)에는 `/compact`
  처리가 없다(web 전용 명령).

### 8.10 요약 호출의 사고 끔·출력 상한 (v10.122.3)

- 문제: 요약 호출이 capabilities 를 `supports_thinking=False` 로 덮어 사고 스위치
  (`chat_template_kwargs.enable_thinking`)가 요청에서 **빠졌다** → 서버 기본값. 기본이
  켬인 모델(Qwen 35B)은 요약마다 사고 ~2,300 토큰을 썼고, 18회 중 3회는 `max_tokens`
  65,536 을 전부 사고에 쓰고 본문 없이 끝났다(빈 요약 → `CompactionError`).
- 결정: 모델의 실제 capabilities + `CallSettings(thinking=False)` 로 부른다. 공급자는
  지원 모델에 스위치를 항상 명시하므로(`thinking_switch`) OpenAI 경로는
  `enable_thinking: false` 를 싣고, Anthropic 경로는 `thinking` 블록을 싣지 않는다(끔 =
  블록 없음). 스위치를 모르는 모델엔 종전대로 아무것도 안 싣는다(400 방지 게이트).
  세션 🧠 이 켜져 있어도 요약은 끈다.
- 출력 상한: `max_tokens = min(모델 등록값, SUMMARY_MAX_OUTPUT_TOKENS=16384)`. 요약 지시는
  2000 토큰 이하라 본문은 여기 한참 못 미친다. 스위치를 무시하는 서버에서도 사고 2~3K +
  요약이 들어가고, 폭주해도 65K 가 아니라 16K 에서 멈춘다(그때는 `length` — 본문이 있으면
  통과, 없으면 빈 요약 실패).

### 8.11 경계 모양 — 본 호출 요청을 잘라 요약 (v10.123.0)

- 왜: 전사 모양(§2 의 `_to_summary_text` 발췌 — 도구 결과 200자)은 요약이 사실을
  잃고, 시스템 프롬프트가 달라 본 호출의 접두(KV) 캐시를 전혀 못 쓴다. 실사용 문맥은
  500K~1M 토큰이고 백엔드(vLLM)는 접두 캐시가 듣는다 — 요약 호출마다 축출 구간 전체를
  처음부터 prefill 했다.
- 요청 모양: 본 호출과 **같은** 요청을 마지막 축출 메시지까지 자르고 그 뒤에 경계 줄
  (`==== end of compaction boundary ====`) + 압축 지침을 붙인다.
  - messages: `ContextManager._render_body`(본 호출 `get_messages` 와 같은 렌더 —
    `system → 요약 → 파일 목록 → 그림 목록 → 캐시 레코드` + `pair_call_results`)를
    그대로 자른다(`_boundary_prefix`). 꼬리(complete 넛지·세션 상태)는 없다. 핀된
    요청은 제자리. 자른 끝이 `tool_calls` assistant 면 뒤따르는 `tool` 메시지(남는 쪽
    레코드의 것이라도)를 포함한다 — 본 호출에 있는 메시지만 쓰고 합성하지 않는다; 그래도
    결과 없는 호출로 끝나면 그 assistant 앞에서 자른다.
  - 지침 자리: 꼬리와 같은 규칙 — 끝이 `user` 면 content 끝에 `"\n\n" + 지침`(복사
    후 수정), `tool`·`assistant` 면 새 `user` 메시지. 그림은 접두 안에 본 호출과 같은
    모양으로 이미 있다(접두에 그림이 있으면 IMAGES 항목을 싣는다).
  - 요청 머리: `LLMCaller._request_head` 한 곳 — 본 호출과 같은 `system`·`tools[]`
    (native_fc)·capabilities·🎲 샘플링·무진전 노브·막은 그림. 다른 것: 사고 끔·출력 상한
    (§8.10), 문법·prefill·`json_mode` 없음.
  - 지침 문구는 측정한 그대로(`prompts/compaction.py` `boundary_instruction`). 제목 일곱
    줄(`SUMMARY_HEADINGS`)은 전사 모양 프롬프트와 한 상수. 이전 요약이 있을 때만 "Fold it
    in" 줄.
- 유효성·폴백: 경계 모양을 먼저, 아래면 전사 모양(종전 코드 그대로)으로 한 번. 둘 다
  실패하면 `CompactionError`(사유에 경계 쪽 사유를 덧붙임), 캐시 불변.
  - `too_large` — 경계 messages 추정(접두 레코드는 `_scaled_tokens`, 머리 합성 메시지·
    지침은 `estimate_text_tokens`) > 창 − system·tools − 출력 상한(`boundary_room`).
    이때는 호출 없이 바로 전사 모양.
  - `error: …` — 호출 예외·비정상 종료(`providers/side_call.side_text`, 공유).
  - `empty` — 본문이 빔(native_fc 에서 도구 호출만 한 응답 포함 — `tool_calls` 는 버린다).
  - `not_summary` — 일곱 제목 중 두 개 미만이 줄 머리에 있음(과제를 이어 한 응답).
    줄 머리의 공백·마크다운 장식(`##`·`**`·`-`·`>`)은 허용한다.
  - 텍스트 방언에서 요약 뒤에 호출 블록이 딸려 오면 방언의 `parse_turn` 으로 찾고, 호출
    앞 산문이 그 자체로 요약 검사를 통과할 때만 산문을 쓴다(호출 뒤 글은 버려진다).
- 관측: `record_compaction` 의 `summary_shape`·`shape_fallback`, compaction.json 의
  `last_summary_shape`·`last_shape_fallback`.
- 계약: `set_compactor(callback, boundary_room=)` — `boundary_room` 이 없으면(테스트의
  가짜 요약기) 전사 모양만, 종전 그대로.
- 측정 근거: 35B·GLM 3사례 6/6 정상 요약(도구 호출 0), 가림 판독 4:1:1.
- 출시 전 실측(2026-11-10, 35B, 실제 세션의 압축 지점 11곳을 실제 코드 경로로 재생 — 본
  호출 직후라 접두 캐시가 데워진 상태):
  - 경계 모양 9/11. 나머지 2건은 `not_summary`(산문 한두 문장 + 도구 호출로 과제를 이어
    감 — 둘 다 문맥이 작아 요청 대부분이 system·tools 인 사례) → 전사 모양으로 정상 요약,
    추가 비용 약 2.5 s. `empty`·`error`·`too_large` 0건, 사고 토큰 0.
  - 접두 캐시 적중: 28K 요청 중 24.6K, 31K 중 28.7K, 103K 중 102.4K. 첫 토큰 1.0~2.0 s
    (103K 포함), 전체 3.5~18 s 는 출력 길이가 정한다.
  - 103K 사례에서 전사 모양은 과제를 "바이너리 조사" 로 적고 "node 없음" 이라는 틀린 사실을
    남겼다. 경계 모양은 과제(`extract.js` 작성)와 Node 버전을 보존했다.
  - 압축 뒤 상태(캐시·파일 목록·카운터·남은 토큰)는 두 모양이 같다 — 다른 것은 요약뿐.
- 한계:
  - 접두 캐시가 없는 서버에서는 요약 호출이 본 호출 절반 크기의 prefill 을 치른다(전사
    모양은 발췌라 더 작았다). 폴백 때는 두 번 부른다.
  - 세션 🧠 사고가 켜진 경우 요약 호출은 스위치가 다르다(`enable_thinking: false`).
    템플릿이 그 값을 접두에 그리면 접두 캐시가 깨질 수 있다. 35B 는 8.5K 요청 한 사례에서
    사고 끔 세션과 적중이 같았다(4,096) — 큰 문맥·다른 템플릿은 미실측.
  - 추정이 창에 아슬아슬하면 서버가 400 으로 거절할 수 있다 → `error:` 로 전사 모양.
    추정은 토큰 비율 보정에 기대므로, 보정 전에는 hex 덤프 같은 내용에서 크게 낮게 나온다
    (재생 사례: 추정 28K, 실제 99K).

## 9. 실측 — 미답 요청 원문 핀 (v10.41.0, 2026-10-16)

- 환경: Qwen3.8-Flash-Next-oQ4e-mtp, thinking off, 창 32,768 로 줄인 런처
  (`_bootstrap_provider` 패치), `run` 모드, `--max-turns 40`. main = v10.40.0
  worktree(PYTHONPATH), 후보 = 이 커밋. 모델 서버는 한 번에 하나만.
- 과제: 모듈 14개(각 ≈1.9K 토큰, 총 ≈26K)를 `read_file` 로 하나씩 읽고
  REPORT.md 에 함수 이름을 정리. 런 시작 40초 뒤 큐에 두 번째 요청을 넣는다
  ("보고서 마지막 줄은 정확히 `checksum: 4471-zeta`") — 핵심 세부가 234자 중
  197자 위치라 꼬리 `## Open Requests` 의 120자 밖에 있다. 판정: REPORT.md
  마지막 줄이 정확히 그 문자열인가.

| 변형 | 통과 | 압축 횟수(합) | 턴 수 | 형식 오류(합) | 마지막 요약에 체크섬 |
|---|---|---|---|---|---|
| main v10.40.0 | 5/5 | 21 | 44·41·26·31·28 (평균 34.0) | 13 | 5/5 |
| 후보(핀) | 5/5 | 22 | 24·21·29·33·23 (평균 26.0) | 5 | 3/5 |

- 결과 지표에는 **차이가 없다.** main 은 요약기가 FACTS 규칙("keep verbatim")
  으로 체크섬을 요약에 옮겨 5/5 통과했다(요약 5개 중 2개는 8,000자 상한에
  닿음). 후보는 요청 원문이 남아 요약에 없어도(2/5) 통과했다 — 이 과제에서
  핀은 요약기 의존을 없앤 것이지 결과를 바꾼 것이 아니다.
- 턴 수(34→26)·형식 오류(13→5)는 후보가 낫지만 표본 5 라 추세로만 본다.
- 안 잰 것: 요청이 요약 상한 근처로 길 때, 미답 요청이 여럿 쌓일 때, 압축이
  10회 이상 반복되는 긴 런(요약 drift 가 쌓이는 쪽이 핀의 본래 근거다).

