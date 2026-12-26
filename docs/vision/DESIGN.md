# 이미지 입력 (vision) — 설계

> **이름 (v10.178.0, §14):** 레코드·요청 메시지·도구 결과·웹 입력·SSE·에이전트 채널의 참조 키는 `images` 가 아니라
> `media`, 참조는 `ImageRef` 가 아니라 `media.MediaRef`, 공용 코드(참조·보관·올리기·`expand`)는 `agent_cli/media.py`,
> 보관소는 `.agent-cli/media/`, 업로드는 `POST /api/media/upload` 다. 아래 §3~§8 의 옛 이름은 그 이름으로 읽는다
> (출시 기록은 그때의 이름 그대로 둔다).

> 상태: **P1 출시 (v10.59.0)** · **P2 웹 출시 (v10.60.0)** · **P3 출시 (v10.61.0, 2026-10-21)** — 두 공급자·`read_file`·CLI `--image`·능력 프로브·토큰·살아 있는 수 상한·재개 + 웹 붙여넣기·끌어놓기·📎·썸네일·재생 + browser `screenshot`·MCP 이미지·에이전트 채널 이미지. 남은 것은 §8 의 실측(축소 기본값·keep-N).

## 1. 왜

모델이 볼 수 없는 것이 셋 있다 — 사용자가 보여 주는 화면(버그 캡처, 도면, 표 사진),
fetch 가 `.agent-cli/tmp/downloads/` 에 받아 둔 이미지, 브라우저가 그린 화면.
지금은 `read_file` 로 PNG 를 열면 `UnicodeDecodeError` 로 실패하고, 웹·CLI 어디에도
이미지를 건넬 길이 없다. 코드 전체에 `image_url` 이 한 번도 나오지 않는다.

로컬 모델(Qwen3.6-35B-A3B, `vision_config` 보유)과 omlx 는 이미지를 받는다 — 0층 실측:

| 실측 (scratchpad `vision/probe.py`) | 결과 |
|---|---|
| user 메시지 `image_url`(data URL) 480×240 도형·글자 | 정확 |
| **tool 역할 메시지 안의 이미지** | **조용히 버려짐** — 토큰 안 늘고 파일명으로 추측 |
| tool 결과는 글, 이미지는 **다음 user 메시지** | 정확 |
| 한 메시지에 두 장 | 각각 구별 |
| 토큰 480×240 / 1280×720 / 1920×1080 | ≈130 / ≈890 / ≈2,050 (픽셀 ∝, ≈1K px/token) |
| 60px 글자 판독 | 1280×720 두 번 오독("KW400"), 1920×1080 정확 — 축소 정책은 실측 뒤 |

## 2. 원칙

1. **`content` 는 끝까지 문자열.** 레코드·`messages`·꼬리·압축·재생·표시가 전부 `content: str`
   을 가정한다(`manager.py:614` `last["content"] + tail`, `dispatch.py:657` 결합,
   `render.py:64` `_message_texts` 는 list 를 0 토큰으로 센다, `records.py:76`,
   `session.py:216`, `web.py:1145`). 이 가정을 바꾸지 않는다 — 이미지는 **별도 필드**로
   레코드에 실리고, **공급자 경계에서만** 조각(parts)으로 펼친다.
2. **기록은 참조, 내용은 보관본 (v10.101.0).** history.jsonl 에는 base64 가 아니라 경로·크기·해시만.
   참조를 만들 때 내용을 `.agent-cli/media/<sha256>.<ext>` 에 복사하고 (v10.178.0 전엔 `.agent-cli/images/`), 보낼 때·웹 썸네일을
   그릴 때 그것부터 읽는다 — 덮어써도 기록된 그림. 보관본이 없으면 해시가 맞는 원본, 그것도
   아니면 글 자리표시(웹은 404). 워크스페이스 밖에서 본 그림(`view_image` 는 밖도 연다)도
   사본이 보관소로 들어와 웹에서 보인다(토큰 게이트 뒤, 워크스페이스 서빙 범위). 종전(~v10.100.1)
   은 "파일이 진실" — 덮어쓴 그림의 옛 카드가 새 그림을 그렸다.
3. **공급자마다 자기 모양.** OpenAI 는 `image_url` data URL, Anthropic 은
   `{"type":"image","source":{"type":"base64",…}}`. 변환은 provider 안 한 함수.
   방언·컨텍스트·도구는 공급자 모양을 모른다.
4. **tool 메시지엔 이미지를 넣지 않는다.** omlx 가 버리고(실측) OpenAI 규격도 tool 은
   글만이다. 관찰이 `role:"tool"` 이면(native_fc) 이미지는 **바로 뒤 user 메시지**에 —
   꼬리가 이미 그렇게 간다(`manager.py:607-611`, "OpenAI 규격상 허용").
5. **없는 능력을 약속하지 않는다.** `supports_vision` 이 거짓인 모델엔 이미지를 보내지
   않고, 그 사실을 사용자와 모델 양쪽에 말한다(snapshot 도구의 광고 원칙과 같다).

## 3. 데이터

### 3.1 `ImageRef` — 레코드의 이미지 참조

```json
{"path": ".agent-cli/tmp/uploads/1792502779-shot.png",
 "mime": "image/png", "width": 1280, "height": 720, "bytes": 184302, "sha256": "…"}
```

- `path` 는 워크스페이스 기준 상대 경로(`display_path` 규칙). 워크스페이스 밖 파일은
  입력 단계에서 `.agent-cli/tmp/uploads/` 로 복사한다(세션과 함께 정리, 재개 때도 남아 있다).
- 크기는 헤더만 읽어 구한다(PNG·JPEG·GIF·WebP, stdlib) — Pillow 없이 동작.
- `sha256` 은 보관본의 이름(v10.101.0)이자, 보관본이 없을 때 "같은 파일인가" 확인용 — 다르면
  자리표시로 대체하고 알린다.

### 3.2 레코드 — `images` 필드

history.jsonl 의 user 레코드(질의·관찰)에 `images: [ImageRef]` 를 더한다. `content` 는
그대로 글이다. 글 쪽에도 자리표시 한 줄을 넣는다 — 이미지가 못 가는 경로(요약기·
텍스트 전용 모델·파일 소실·인스펙터 글 보기)에서 같은 레코드가 그대로 읽히도록:

```
[image: .agent-cli/tmp/uploads/1792502779-shot.png (1280×720)]
```

(번호는 뺐다 — 경로가 이미 유일하고, 여러 op 의 결과를 합칠 때 다시 매길 일이 없다.)

| 레코드 | 누가 넣나 | 예 |
|---|---|---|
| 질의(`kind: query`) | `_add_user_message(text, images=…)` — content 끝에 자리표시 줄 | 사용자가 붙인 캡처 |
| 관찰(`kind: observation`) | `_append_observation(…, images=result.images)` | `read_file` 이 연 PNG, browser 스크린샷 |
| 요약(압축 산물) | 없음 — 글로만 | `_to_summary_text` 가 자리표시 줄을 그대로 쓴다 |

### 3.3 `ToolResult.images`

`ToolResult(success, output, error, artifact)` 에 `images: list[dict] = []` (`ImageRef.to_dict()` 모양 — 레코드에 그대로 적힌다).
`output` 은 여전히 글(크기·형식·자리표시). 여러 op 를 합치는 `_flush_op_results` 는
`images` 를 이어 붙인다(글은 지금처럼 결합).

## 4. 요청 조립 — 공급자 경계

### 4.1 컨텍스트 → `messages`

`get_messages()` 는 지금처럼 `content: str` 메시지 목록을 만들되, 레코드에 `images` 가
있으면 **어느 메시지에 붙일지**만 정한다(`render_history_message` 의 `_with_images` /
`_with_observation_images`):

| 렌더된 마지막 메시지 | 붙이는 곳 |
|---|---|
| `role: user` (질의, 텍스트 방언의 관찰) | 그 메시지의 `images` |
| `role: tool` (native_fc 관찰) | 뒤에 `{"role":"user","content":"<자리표시 줄들>","images":[…]}` 추가 |

여기까지 이미지는 참조뿐이고 파일은 안 읽는다. `pair_call_results`(native_fc 가 빠진
tool 답을 채우는 자리)는 이 user 메시지를 "답 없는 호출"로 오인하면 안 된다 — 꼬리
메시지와 같은 취급.

~~**살아 있는 이미지 수 상한(`AGENT_CLI_IMAGE_KEEP`, 기본 6; `images.keep_recent`).**~~ —
**v10.77.0 에서 삭제(§12.1).** 이미지는 붙은 레코드와 함께 압축이 내보낼 때만 사라진다.

### 4.2 provider — 조각으로 펼치기

`provider.call(messages, …)` 안, 본문을 만들기 직전에 공용 `images.expand(messages, enabled, part)`
(조각 생성자 `openai_part`/`anthropic_part` 만 공급자 것):

```python
# openai.py
{"role": "user", "content": [
    {"type": "text", "text": msg["content"]},
    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}, …]}
# anthropic.py
{"role": "user", "content": [
    {"type": "text", "text": msg["content"]},
    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}, …]}
```

- 파일은 여기서 읽는다(세션당 `(path, size, mtime) → (sha, mime, b64)` 캐시, 같은 이미지가
  턴마다 다시 인코딩되지 않게). `images` 키는 **항상** 떼어 낸다 — 서버에 모르는 키를 보내지 않는다.
- 파일 없음·해시 불일치·인코딩 실패 → 조각을 빼고 `content` 끝에
  `(image path not shown: <사유>)` 를 덧붙인다(레코드는 안 건드린다).
- 못 보는 모델(`vision_support` 거짓)이면 펼치지 않고 `content` 끝에 "이 모델은 이미지를
  못 본다 — 다른 길로(스크립트로 읽기)" 한 줄 — 모델이 봤다고 착각하지 않게.
- Anthropic 은 user 메시지 여러 개가 이어져도 받으므로(native_fc 가 Anthropic 에선
  부팅 거부라 실제론 텍스트 방언만) 4.1 의 "뒤에 user 추가" 경로는 OpenAI 전용이다.
- 요약기 호출(`llm.py:577`)과 directives(`web/directives.py`)는 `images` 를 안 싣는다.

### 4.3 토큰

- `_estimate_message_tokens` 가 `images` 를 센다: `pixels / IMAGE_PX_PER_TOKEN`
  (1,000 하나 — Qwen 실측 ≈1K; Anthropic 공식 ≈750 과의 차이는 서버 실측 재조정이
  흡수하므로 공급자별 상수는 두지 않았다).
- `request_bytes` 는 이미지 **글**만 센다(base64 를 넣으면 글 토큰/바이트 비율이 깨진다).
  `reconcile_actual_tokens` 는 서버 실측에서 이미지 추정 토큰을 뺀 값으로 비율을 맞춘다.
- 과대 출력 정책(`ToolBridge.observe`): 관찰의 이미지 토큰은 op 캡·턴 예산에 **들어간다**.
  이미지만으로 캡을 넘으면 이미지를 빼고 본문에 "축소해서 다시" 를 적는다(글은 작으니
  그대로). 글이 과대 경로를 타면 이미지도 싣지 않는다 — 자리표시 줄이 발췌에 남는다.

## 5. 들어오는 길

| 길 | 어디서 | 레코드 | 단계 |
|---|---|---|---|
| **사용자 — CLI** | `agent-cli run "…" --image a.png --image b.png` (`_stage_query_images` → 큐 아이템 `images` → `RunRequest.images` → `run_loop(query_images=)`) | 질의 | P1 ✅ |
| **사용자 — 웹** | 입력창에 붙여넣기(`paste` 의 `clipboardData.files`) · 끌어다 놓기 · 📎 버튼 → `POST /api/images/upload?name=<name>`(서버가 `.agent-cli/tmp/uploads/<epoch>-<name>` 에 두고 매직 바이트를 검사, `ImageRef` 반환) → 칩 → `POST /api/input {"kind":"chat","content":…,"images":[path]}`(서버가 참조를 다시 만든다). 이미지만 있는 메시지도 된다. 런 시작 에코·턴 경계 주입 둘 다 `images` 를 싣는다 | 질의 | P2 ✅ v10.60.0 |
| **사용자 — 웹, 에이전트 채널** | `POST /api/agent/{key}/input {"content":…,"images":[path]}` — 같은 `image_refs` 검증 → `registry.request(images=)` → inbox 항목 `images` → `_run_message(query_images=)` → `run_subagent_message(query_images=)` → 런의 첫 user 레코드. 🤝 창의 `agent_msg`(in) 와 `conversation.jsonl` 에도 실려 ⏳ 대기 줄·런 머리 썸네일, resume 재생. 답(`answer_id`)에는 안 붙는다(400) | 질의 | P3 ✅ v10.61.0 |
| **모델 — `read_file`** | 경로의 매직 바이트가 이미지면 글 대신 `images=[ref]`, `output` 첫 줄은 자리표시 `[image: a.png (1280×720)]`, 둘째 줄 `image/png, 184,302 bytes — attached` | 관찰 | P1 ✅ |
| **모델 — `browser`** | `mode: "screenshot"` {`full_page?`} → `BrowserSession.screenshot(path)`(`page.screenshot`) → `.agent-cli/tmp/screenshots/<epoch>-shot.png` + `images=[ref]`; 출력은 `read_file` 과 같은 모양(자리표시 줄 + 파일 정보) | 관찰 | P3 ✅ v10.61.0 |
| **모델 — fetch** | 이미 `downloads/` 에 저장 — 그다음 `read_file` 로 본다. 변경 없음 | — | — |
| **MCP 도구** | `adapter._extract_mcp_result` 가 `type=="image"` 조각을 base64 디코드해 `.agent-cli/tmp/mcp/<epoch>-<server>-<tool>-<n>.<ext>` 로 두고 자리표시 줄 + `images`; 깨진 base64 는 사유 한 줄, 못 보는 형식(svg 등)은 저장만. 종전엔 base64 가 글로 들어갔다 | 관찰 | P3 ✅ v10.61.0 |

- `read_file` 을 쓰는 이유: 모델이 지금도 PNG 에 `read_file` 을 부른다(실패 관찰이
  남아 있다). 새 도구 이름을 가르치는 것보다 있던 길을 넓히는 게 싸다. 이미지엔
  줄 범위·해시라인·`search` 가 무의미하므로 그 인자는 무시하고 결과에 적는다. 대안
  `view_image` 는 §9.
- 웹 서버 검증: `images` 의 경로는 워크스페이스 안이어야 하고(`_confine.resolve_within`),
  존재해야 하며, 매직 바이트가 이미지여야 한다. 아니면 400.
- 텍스트 전용 모델: 웹은 📎 를 숨기고 붙여넣기에 "이 모델은 이미지를 못 본다" 토스트,
  CLI `--image` 는 즉시 오류. `read_file` 은 성공 결과에
  `this model cannot view images (supports_vision=false); describe it another way`.

## 6. 크기와 축소

- 보내기 전 상한: 긴 변 `AGENT_CLI_IMAGE_MAX_EDGE`(기본 후보 2048 — Anthropic 권장
  ≤1568, OpenAI 고해상도 2048) · 바이트 상한(기본 후보 5MB, Anthropic 한도).
- 축소는 Pillow — **선택 의존성 `agent-cli[image]`** (결정 2026-10-21 저녁, v10.61.1; 같은 날
  아침의 "필수" 결정을 뒤집음 — 사내 pip 미러에 Pillow 가 없는 배포가 실제로 있었다).
  크기 읽기는 `image_size`(PNG·GIF·JPEG·WebP 헤더, 표준 라이브러리), 프로브 이미지는
  상수 PNG 라 **이미지 기능 자체는 의존성 0**. Pillow 가 없을 때 빠지는 것은 보내기 전
  축소·JPEG 재인코딩뿐이고(§8.1 실측: 축소는 정확도를 올리지 않고 토큰만 아낀다), 바이트
  상한(5MB)을 넘는 이미지만 "too large — downscale it first; pip install pillow …" 사유로
  빠진다. 자체 축소기(PNG 전용 순수 파이썬, 수백 줄·FHD 수 초)와 라이브러리 동봉(C 확장이라
  플랫폼별 휠 — 불가)은 검토 뒤 기각.
- 기본값은 §1 실측(1280×720 에서 60px 오독, FHD 정확)이 축소에 불리한 신호라
  **실측 뒤** 정한다: 같은 화면을 원본·2048·1568·1024 로 보내 글자 판독률을 잰다.

## 7. 표면

| 표면 | 무엇 |
|---|---|
| **대기 줄·런 머리 (v10.61.3)** | main 대기열(`⏳[닉]`)·에이전트 채널 ⏳ 줄·런 머리 `← 본문` 의 요약 칸 끝에 28px 작은 썸네일 — 접힌 채로도 이미지가 있다는 사실이 보인다(사용자 실측: 대기열에 아무것도 안 보였다). 펼치면 160px |
| **웹 사용자 카드** | 썸네일(최대 높이 160px) + 파일명·크기. 클릭하면 원본(새 탭). `GET /api/workspace/file?path=` 가 워크스페이스 안 **매체만** 서빙(매직 바이트; 글 파일은 400 — 영상은 §19). 본문의 `[image: …]` 자리표시 줄은 썸네일이 대신하므로 뗀다 ✅ |
| **웹 관찰 카드** | `read_file`·`screenshot` 결과에 같은 썸네일 — 접힌 행 안이라 펼쳐야 로드된다(lazy). "컨텍스트 밖"(살아 있는 수 상한·압축)이면 지금 규칙대로 흐리게 ✅ |
| **웹 재생(`_replay_record`)** | `images` 를 `push_user_message`/`observation` 페이로드에 실어 같은 카드 ✅ |
| **인스펙터** | 대화는 챗이 곧 모델 시점이므로 카드로 충분. 글 보기는 자리표시 줄 |
| **CLI(minimal)** | `🖼 shot.png (1280×720)` 한 줄 |
| **history/verbose** | `images` 필드 그대로, base64 없음 |

## 8. 단계

| 단계 | 내용 | 끝났다는 증거 |
|---|---|---|
| **P1 핵심 ✅ v10.59.0** | `ImageRef`·레코드 `images`·`ToolResult.images` / 두 provider `_expand_images` / 토큰 추정·`request_bytes` 분리 / 압축 자리표시 / `read_file` 이미지 분기 / `supports_vision`(models.json 키·프로브·마법사) / CLI `--image` / minimal 한 줄 / 재개(파일 없음·해시) | Qwen(openai)·Claude(anthropic) 양쪽에서 `run --image` 로 캡처 질문 정답, native_fc·json_fc 둘 다, 압축 뒤 재개 정상, 텍스트 모델에서 거절 문구 |
| **P2 웹 ✅ v10.60.0** | 붙여넣기·끌어놓기·📎, `/api/images/upload`·`/api/images/support`, `/api/input images`, `/api/workspace/file` 서빙, 썸네일(사용자·관찰), 재생, 주입 메시지 이미지, 못 보는 모델 안내 | 헤드리스 크롬 테스트 `tests/browser/test_image_attach.py` 3건 통과(첨부→큐 왕복, 썸네일 실제 로드, 📎 숨김) |
| **P3 확장 ✅ v10.61.0** | browser `screenshot`, MCP 이미지, 에이전트 채널 이미지 | 유닛(가짜 페이지·mcp.types·가짜 러너) + 실브라우저 `test_screenshot_writes_a_real_png` |
| **P4 실측** | 살아 있는 수 상한·축소 기본값 실측(아래 측정 계획) | A/B 재생 |

측정(P1 뒤): 과제 4종(캡처 속 오류 읽기 · 표 사진 → 숫자 · 두 화면 비교 · 도면 설명)
× 3회 × Qwen, 축소 단계별 판독률, 추정 토큰 대 서버 실측 오차.

### 8.1 축소 단계별 판독률 — 실측 (2026-10-21, omlx Qwen3.6-35B-A3B-8bit, thinking off, 3회)

합성 1920×1080 화면 4종(Menlo 12~14px 글자): 터미널 오류(코드 `E4471`·`router.py:218`),
표(Q3 Revenue), 두 설정 패널 비교(cache enabled/disabled), 상자 도면(화살표 라벨 `retry 3x`).
공급자 경계와 같은 축소 코드(`images._encode_bytes`)로 긴 변을 바꿔 보냈다. 스크립트
scratchpad `vision/measure/measure.py`.

| 긴 변 | 크기 | prompt 토큰 | 오류 | 표 | 비교 | 도면 |
|---|---|---|---|---|---|---|
| 원본 | 1920×1080 | 2,071 | 3/3 | 3/3 | 3/3 | 3/3 |
| 1568 | 1568×882 | 1,403 | 3/3 | 3/3 | 3/3 | 3/3 |
| 1280 | 1280×720 | 911 | 3/3 | 3/3 | 3/3 | 3/3 |
| 1024 | 1024×576 | 607 | **1/3** | 3/3 | 3/3 | 3/3 |
| 768 | 768×432 | 367 | **0/3** | 3/3 | 3/3 | 3/3 |

- 토큰은 픽셀에 정확히 비례(≈ 1,000 px/token, §4.3 상수 그대로). 1568 은 원본 대비 −32%,
  1280 은 −56%.
- 깨지는 것은 **작은 글자**뿐이다: 1024 부터 `E4471` 을 `4471`·`E4871`·`4041` 로 읽는다.
  표·비교·도면은 768 에서도 정확하다.
- 기본값 2048 은 FHD 캡처를 원본 그대로 보낸다. 1568 로 내리면 이 과제들에서는 손실 없이
  토큰 1/3 을 아낀다. 1280 도 여기서는 손실이 없지만 §1 의 0층 실측(다른 캡처, 60px 글자
  오독)과 함께 보면 여유가 없다. **결정은 사용자 몫** — 바꾸려면 `IMAGE_MAX_EDGE_DEFAULT`
  한 상수다.
- keep-N(6)은 비용만 셈했다: 1280×720 여섯 장 ≈ 5.5K 토큰/요청, FHD 원본 여섯 장 ≈ 12.4K.
  회상 손실 측정은 다턴 과제가 필요해 하지 않았다.

## 9. 결정 (2026-10-21, 사용자)

> 아래 여덟 항목은 모두 결정됐다. 원안의 선택지는 기록으로 남긴다.

1. **진입 도구** — `read_file` 확장(추천) vs 별도 `view_image`. → **`read_file` 확장**.
2. **Pillow** — 선택 의존성 vs 필수 vs 축소 없음. → **필수** (설명 뒤 추천을 필수로 바꿨고 사용자가 택함). → **선택으로 되돌림 (같은 날, v10.61.1)**: 사내 미러에 Pillow 가 없어 설치가 막혔다. 크기·프로브를 의존성 0 으로 바꿔 없을 때 빠지는 건 축소 하나.
3. **살아 있는 이미지 수** 기본값(후보 6) — 실측 뒤 조정. → **6, 0=무제한**.
4. **긴 변 상한** 기본값(후보 2048) — §6 실측 뒤. → **2048 후보 승인**, 축소값은 실측 뒤(P3).
5. **`supports_vision` 판정** — 프로브(1×1 PNG 보내 200 이면 참) vs models.json 수기만.
   프로브는 omlx 처럼 조용히 버리는 서버에서 거짓 양성이 날 수 있다 — user 메시지는
   실제로 봤으므로(§1) 프로브 질문을 "이 이미지의 색은?" 으로 하고 답을 검사하면 가린다.
   → **색을 묻는 프로브** (왼 green·오른 blue 두 색을 순서대로; `vision_support`, 프로세스당 한 번,
   사용자 엔트리는 파일에 안 씀 — 매번이 싫으면 `supports_vision` 을 적어 둔다).
6. **업로드 자리** `.agent-cli/tmp/uploads/`(추천) — 세션 재개 때도 남아야 하므로
   세션 디렉토리가 아니라 tmp. → **승인**.
7. **파일 서빙 범위** — 워크스페이스 안 이미지 전부(추천, 모델이 읽은 어느 그림이든
   카드에 보여야 하므로) vs `.agent-cli/tmp/` 만. → **워크스페이스 안 전부** (P2 에서 구현).
8. **CLI 플래그 이름** `--image`(반복 가능). → **`--image`** (`--vision` 안은 "플래그는 받는 값을
   이름으로" 라는 이유로 기능 이름에만 쓰기로).

## 10. 안 하는 것

- 모델 **출력** 이미지(생성) — 범위 밖.
- 영상 — 프레임 추출은 모델이 `shell ffmpeg` 로 하고 `view_image` 로 본다(v10.77.0 전엔
  `read_file`). 창은 압축과 턴 예산 가드(§12.1)가 지킨다.
- PDF 렌더 — 같은 길(`shell` 로 페이지를 PNG 로).
- 이미지 안의 글을 지시로 삼는 문제(prompt injection) — 글 관찰과 같은 규칙, 별도 방어 없음.

## 11. 출시 기록

| 버전 | 내용 |
|---|---|
| v10.113.0 | §13: 디코딩 불가 이미지가 런을 죽이지 않게 — `images.decode_check`(Pillow `load()`), `view_image` 가 본문을 풀어 보고 손상본은 도구 오류(보관 안 함), `_encode_bytes` 는 Pillow 가 있으면 크기와 무관하게 언제나 `load()` 해 손상본이 `cannot encode (…) — the file is damaged or incomplete; regenerate it` 사유 줄로, OpenAI 호환 400 `image_url`+`decodable`(상태 코드 게이트, `is_undecodable_image_error`)이면 마지막 성공 요청 뒤 새로 들어간 그림만 막고(`CallSettings.blocked_images` → `expand(blocked=)`) 한 번 재시도. |
| v10.101.0 | 보관소 `.agent-cli/images/<sha256>.<ext>`: `make_ref` 가 사본을 남기고 공급자 경계·웹 썸네일(`?v=<sha256>`)이 그것부터 읽는다 — 덮어쓴 그림도 기록된 그림(사용자 결정: 카드는 그때 본 것의 기록). 모델 쪽도 "file changed" 사유 줄 대신 기록된 그림이 가서 대화 앞부분이 안 바뀐다. 보관본이 없으면(이전 기록) 해시 맞는 원본만, 아니면 사유/404. 마크다운 그림은 참조가 없어 `&t=` 로 주소만 가른다. 정리(GC) 없음 — 같은 내용은 한 번. |
| v10.100.1 | 썸네일·마크다운 그림 URL 에 판(`&v=`) — 참조가 있으면 `sha256` 앞 16자, 없으면 그린 시각. 브라우저는 한 문서 안에서 같은 URL 의 이미지를 메모리에서 다시 써(`no-cache` 무관) 덮어쓴 스크린샷의 새 카드가 옛 그림을 그렸다(사용자 제보). 서버는 `v` 를 보지 않고 지금 파일을 준다 — 새로고침 뒤의 옛 카드는 지금 그림이다(과거 내용은 저장하지 않는다). |
| v10.77.0 | §12: `view_image` 도구(read_file 이미지 분기 이전), 도구를 바꾸는 층 `loop/reroute.py`(read_file 이미지 → view_image, 레코드에 바뀐 호출 + `rewritten_from`), 장수 상한 `keep_recent`·`AGENT_CLI_IMAGE_KEEP` 삭제(압축만), 요약 IMAGES 항목·`## Images viewed in earlier turns` 블록(`image_list`), read_file 의 텍스트 아님 한 줄. |
| v10.68.0 | 프로브 결과 영속: `vision_support` 가 판정(답 수신 또는 4xx)이면 `config.fill_model_entry` 로 엔트리의 **빠진** `supports_vision` 만 채운다. 연결 실패·5xx 는 프로세스 한정. 동기: v10.59.0 이전 엔트리 셋이 harbor trial·보드 방마다 다시 프로브했다. |
| v10.61.3 | 대기 줄·런 머리의 작은 썸네일(`miniThumbs`) — 사용자 검토 1차. |
| v10.61.1 | Pillow 선택 의존성(`[image]`): `image_size` 헤더 파싱, 프로브 PNG 상수, `has_pillow`, `ImageTooLarge`(5MB 초과만 거절). 사내 미러에 Pillow 가 없는 배포 실측. |
| v10.61.0 | P3: browser `screenshot` 모드(`BrowserSession.screenshot`, `SCREENSHOT_DIR`) · MCP 이미지 조각 → 파일 + 참조(`_save_mcp_image`, `MCP_IMAGE_DIR`, `IMAGE_EXT`) · 에이전트 채널 이미지(`/api/agent/{key}/input images` → `request(images=)` → inbox → `run_subagent_message(query_images=)`; `agent_msg`·`conversation.jsonl` 에 `images`, 프런트 ⏳ 줄·런 머리 썸네일) · `fresh_upload_path(subdir=)`. 실측(축소·keep-N)은 P4 로 남긴다. |
| v10.60.0 | P2 웹: `POST /api/images/upload`(공용 스트리밍 `_stream_body_to`, `images.fresh_upload_path`, 매직 바이트 검사) · `GET /api/images/support`(`vision_known` — 프로브 없음) · `GET /api/workspace/file`(이미지만) · `/api/input` chat `images: [path]` → `WebServer.image_refs` 재검증 · 큐→`RunRequest`→런 시작 에코와 턴 경계 주입(`_inject_queued_messages`) 둘 다 `images` · 렌더러 ABC `observation(images=)`/`push_user_message(images=)` · web 페이로드·재생 · 프런트 📎/붙여넣기/끌어놓기 → 칩 → 보내기, 사용자·관찰 썸네일, 못 보는 모델이면 📎 숨김(+ 웹 런 시작 `status` 한 줄) · minimal 주입 에코 `🖼` 줄. 에이전트 채널 이미지는 P3 로 미룸(메일 경로). |
| v10.59.0 | P1: `images.py`(참조·축소·공급자 경계 `expand`·프로브 이미지), `supports_vision` + `vision_support` 프로브, OpenAI `image_url`/Anthropic `image` 블록, `read_file` 이미지 분기, `ToolResult.images`, 관찰·질의 레코드 `images`, native_fc 는 `tool` 뒤 user 메시지, 토큰 추정·재조정, keep-N, `run --image`, minimal `🖼` 줄, 마법사 질문, 내장 모델 둘 `supports_vision: true`, Pillow 필수. 실측(§8 측정 계획)은 출시 뒤 과제. |

## 12. view_image · 도구를 바꾸는 층 · 압축 (v10.77.0, 2026-10-28)

동기: 9과제 짝 벤치(2026-10-27) GLM financial r2 — JPG 11장을 차례로 읽자 6장 상한이 앞의
5장을 말없이 뗐고, 모델은 빠진 그림을 다시 읽었다. 다시 읽을 때마다 다른 그림이 밀려나 15턴을
돌다 시간 초과(같은 그림 다시 읽기 25회). 11장 × 2.2K = 24K 토큰, 262K 창의 9% 라 창에는 여유가
있었다. 검토(사용자와, 개정안 1~5판)에서 모델이 직접 내리는 hide·20% 예산 방어·꼬리 `## Images`
목록까지 갔다가, **숨기기도 대화 중간을 바꿔 KV 캐시를 깨므로** 압축에 맡기기로 정했다.

### 12.1 이미지가 빠지는 길은 압축 하나

- `keep_recent`·`image_keep`·`IMAGE_KEEP_DEFAULT`·`AGENT_CLI_IMAGE_KEEP` 삭제(호환층 없음). 대화
  중간의 참조를 떼면 그 지점부터 끝까지 다시 prefill 한다(GLM 1.3K tok/s 면 뒤 50K 에 40초).
  압축은 원래 앞부분 전체를 바꾸므로 추가 비용이 없다.
- 한 턴에 창을 넘는 이미지는 압축이 못 막는다(지금 턴은 못 내보냄) — 기존 `ToolBridge.observe`
  가 이미 이미지 토큰을 op 캡·턴 예산에 넣는다(v10.59.0). 새 장치 없음.
- 같은 그림을 다시 보면 새 결과에도 붙고 앞의 것도 그대로다 — 앞의 것을 떼면 캐시가 깨진다.

### 12.2 `view_image` 와 도구를 바꾸는 층

- `view_image(path)` — read_file 의 이미지 분기(`_read_image`)를 옮긴 도구. 결과는 같은 두 줄
  (자리표시 + `mime, bytes — the image is attached to this result.`). `requires_handler="vision"`:
  바인딩이 `supports_vision: false` 면 광고하지 않고, 모르면(프로브 전) 광고한다.
- **구제하지 않는다**(사용자 결정): 목록 `path` 는 `PATH_NOT_ONE` 오류("call view_image once per
  image"). 관측되면 그때 구제한다.
- read_file 은 텍스트만 — 설명의 이미지 문장 삭제, 텍스트가 아닌 파일은 `read_file: X is not a
  text file`(종전 `'utf-8' codec can't decode …`).
- **층** `agent_cli/loop/reroute.py`: 결과가 똑같다고 보장될 때만 도구를 바꾼다. 규칙 하나 —
  read_file(매직 바이트가 이미지) → view_image, 루프에 view_image 가 있을 때만(지난 벤치에서
  read_file 로 이미지 53회 — 관측된 경우). 이미지에 뜻이 없는 `line_start`·`search`·`stat` 은
  버린다(바뀐 호출이 스키마에 맞게). `_handle_text_path` 가 파싱 직후 부르고, 바꾼 턴의 레코드는
  ops shape 로 만든다 — **컨텍스트·history 에 바뀐 호출이 남는다**(사용자 결정: 모델의 자기
  기록이 곧 예시). 원래 호출은 `Op.rewritten_from` → 레코드의 `rewritten_from`(렌더러는
  `action`·`action_input` 만 읽어 모델에게 안 그린다). 결과에 알림 줄은 없다. turns.jsonl
  primitives 에 `reroute:read_file>view_image`.
- 범위: 도구에서 도구로만. 인자 모양 구제는 각 도구 안. `shell cat` → read_file 은 조건부 후보,
  `shell python` → python 은 뜻이 달라(REPL·인터프리터) 넣지 않는다.

### 12.3 압축할 때 이미지

요약기는 같은 모델이다. v10.77.0 전에는 이미지를 떼고 받아(`strip_images`) 아직 글로 옮기지 않은
그림의 내용과 "무엇을 봤나" 의 기억이 사라졌다.

- (a) 요약 프롬프트 FACTS 뒤 `IMAGES — for each image in the transcript (marked "[image: …]"): its
  path, and what was read from it that this summary does not already record.` — 입력에 자리표시가
  있을 때만(`images.mentions_image`). 없으면 프롬프트가 종전과 바이트 같다. 개정안의 "a line
  starting" 은 요약 입력이 `[view_image] → [image: …]` 한 줄로 풀려 사실이 아니라 "marked" 로.
- (b) 하니스가 내보낸 레코드의 `images` 를 모아(`_evicted_images`, `경로 (W×H)`, 경로 중복 없음)
  요약·`## Files touched` 뒤에 `## Images viewed in earlier turns — their pictures left with the
  summarized turns; viewing one again with view_image shows it` 블록. 뒤 구절("; viewing one again
  with view_image shows it")은 루프가 `ctx.set_image_viewer` 로 알려 줄 때만 — 도구를 좁힌 에이전트도
  채널·screenshot 으로 그림을 보지만 다시 볼 길은 없다(read_file 은 이미지를 못 열고, screenshot·MCP 재호출은
  새 그림). 그 루프엔 "빠졌다" 는 사실만 싣는다. `compaction.json` 의 `image_list` 로 resume
  에도 남는다. 압축 때만 바뀐다 — 다시 본 그림도 빼지 않는다(빼면 앞자리 블록이 바뀌어 대화 전체를
  다시 prefill). 컨텍스트는 루프의 도구를 모르기
  때문 — 그래서 루프가 시작할 때 이름을 넘긴다(기존 `set_compactor`·`set_open_requests` 와 같은 방향의 setter, 새 import 없음). 못 본다고 알려진 모델이면 싣지 않는다.
- (c) **요약기에 그림을 싣는다(사용자 결정, 2026-10-28).** 내보내는 구간의 그림(같은 경로·내용은 한 번)을
  요약 입력 메시지에 붙이고 순서를 글로 적는다("attached below, in this order: 1. … 2. …" — 조각엔 이름이 없다).
  IMAGES 항목은 그림마다 한 줄: 경로·무엇이 있는 그림인지·아직 요약에 없는 읽은 값, 같은 종류(영상 프레임)는
  한 줄로 묶어도 됨. **상한을 따로 두지 않는다** — 그림은 이미 내보내는 절반의 토큰 안에 있었으므로 요약 호출은
  그 절반을 넘지 않는다(처음 안의 "20% 상한" 은 이 점을 놓친 것, 사용자 지적). 못 본다고 알려진 모델은 안 붙인다.
  `images.strip_images` 삭제.

### 12.4 측정과 회귀 판정

10.76.1 기준과 짝, GLM·35B, financial·video 교차 반복. 먼저 셀 것: 층이 바꾼 수와 view_image 를
직접 부른 수, 같은 이미지 다시 보기 수, view_image 인자 오류 종류별 수, 압축 횟수·첫 압축 턴·압축
뒤 다시 보기 수·요약의 IMAGES 항목, 그림에서 읽을 값을 틀린 수, 이미지 턴의 TTFT·`cached_tokens`,
그다음 통과 수·턴 수. **회귀**(어느 한 모델이라도 두 짝 모두에서 두 과제 통과 수가 기준보다 적거나
다시 보기·압축이 눈에 띄게 늘면)면 이미지를 read_file 로 되돌리고 층은 규칙만 비운 채 남긴다.

## 13. 디코딩 불가 이미지 (v10.113.0, 2026-11-07)

### 13.1 사실 (벤치 실측)

gcode 과제 `-n 1` 40 트라이얼 중 3회(`tb21-glm53flash-oq4-off-n1-{base-8,cand-9,v110-8}`)에서 런이 이렇게 죽었다:

1. 모델이 손수 PNG 를 만든다(zlib·struct 로 직접 씀). 헤더(시그니처·IHDR)는 정상이고 본문(IDAT)이 잘렸거나 비었다. 실물 둘(20,435 B 1057×1378, 70 B 870×310) 모두 Pillow `Image.open(…).verify()` 는 **통과**하고 `load()` 만 `OSError: image file is truncated (0 bytes not processed)` 로 실패한다 — 그래서 검사는 `load()` 다.
2. `view_image` 는 매직 바이트(`sniff_image`)와 헤더 크기(`image_size`)만 보고 성공을 돌려줬다.
3. 공급자 경계 `images.encode` → `_encode_bytes` 는 Pillow 가 있어도 긴 변 2048 초과·5MB 초과일 때만 `load()` 했다. 작은 손상 PNG 는 원본 바이트 그대로 `image_url` 조각이 됐다.
4. omlx 가 400 `{"error":{"message":"image_url does not contain a decodable image.","type":"invalid_request_error","param":"image_url"}}` 을 돌려주고, `loop/llm.py` 의 except 는 overflow 가 아니라 `LLM call failed` 로 런을 끝냈다.

### 13.2 세 울타리

| 울타리 | 자리 | Pillow 있음 | Pillow 없음 |
|---|---|---|---|
| F1 | `view_image._run` — `make_ref` **전에** `images.decode_check(data)`(`load()`) | 손상본을 도구 오류로: `view_image: <path> is a PNG whose image data cannot be decoded (<Pillow 오류 한 줄>) — the file is damaged or incomplete; regenerate it`. 그림을 붙이지도 보관소에 남기지도 않는다. | 검사 못 함 — 종전대로 헤더만 보고 통과. 문구에 Pillow 설치를 권하지 않는다(이 오류는 Pillow 가 있을 때만 난다). |
| F2 | 공급자 경계 `_encode_bytes` — 크기와 무관하게 언제나 `im.load()` | 레코드에 이미 들어간 손상본(이전 세션·`run --image`·웹 업로드·MCP 그림)이 조각 대신 `(image <path> not shown: cannot encode (<오류>) — the file is damaged or incomplete; regenerate it)` 사유 줄. 비용은 파일당 한 번(`_encode_cache`). | 해당 없음(원본 그대로) |
| F3 | `loop/llm.py` except — `images.is_undecodable_image_error(e)` | 두 울타리를 지난 경우의 마지막 그물 | **유일한 보호.** HTTP 400 **상태 코드 게이트** 위에서 본문에 `image_url` 과 `decodable` 이 함께 있을 때만. **(v10.179.0 부터 §15 — 막음은 기록에)** 마지막 성공 요청에 실리지 않았던 그림(sha256)을 막힌 집합에 넣고 턴을 되돌려 한 번 재시도한다 — 막힌 그림은 `CallSettings.blocked_images` → `images.expand(blocked=)` 로 조각 대신 `(image <path> not shown: the server could not decode it — the file is damaged or incomplete; regenerate it)`. 상태 줄 `Server rejected an image as undecodable — retrying without it`. 새로 들어간 그림이 없으면 재시도 없이 실패, 재시도는 성공 사이에 한 번(두 번째 400 은 실패). 막힌 집합은 루프 상태 — 세션에 저장하지 않고, 레코드는 건드리지 않는다. |

### 13.3 범위 밖

- 서버는 어느 그림인지 말하지 않는다 — 이분 탐색이나 전체 그림 제거는 하지 않는다. 마지막 성공 요청 뒤 새로 들어간 그림을 모두 막는다(보통 한 장).
- Anthropic 공급자의 손상 이미지 오류 문구는 모른다 — F3 는 OpenAI 호환 경로(omlx 실측)의 문구만 알아본다. 지어내지 않는다.
- `view_image` 에 Pillow 설치 안내를 넣지 않는다.

## 14. 매체 종류 표와 `media` 키 (v10.178.0, 영상 입력 1단계)

영상 입력(설계 `PROP-video-input.md`)의 바탕. 그림 동작은 바뀌지 않는다 — 모델이 읽는 문구도 바이트 그대로다
(`tests/test_media_wording.py`).

### 14.1 표 하나, 공용 코드

- `agent_cli/media.py` 의 `KINDS: dict[str, MediaKind]` — 종류마다 다른 것만 한 줄에: 알아보는 형식(`formats`, mime →
  확장자)·매직 바이트 판정(`sniff`)·참조에 적을 크기(`measure`)·자리표시 줄(`placeholder`)·추정 토큰(`tokens`)·못 보는
  모델에 남기는 줄(`unseen_line`, 한 메시지에서 같은 줄은 한 번)·보내기 전 바이트(`prepare`, 거절은 사유를 담은
  `ValueError`). 지금은 `"image"` 한 줄이고, 그 칸들은 `images.py` 의 함수를 가리킨다.
- 표를 도는 공용 코드: `MediaRef`(참조)·`make_ref`·보관소(`stored_path`·`resolve_file`)·`stage_upload`·`fresh_upload_path`·
  `message_media_tokens`·`encode`·`expand`. 종류는 참조의 mime 앞부분(`image/png` → `image`)이다 — 따로 적지 않는다.
- 업로드 자리는 종류와 무관하게 하나(`media.UPLOAD_DIR` = `.agent-cli/tmp/uploads`): 웹 업로드는 바이트가 오기 전에
  자리를 정해야 해 종류를 모른다.
- **능력 판정은 표에 없다.** 공급자 층(`providers.capabilities.kind_seen(kind, …)`)의 일이고, 공급자가 `expand(seen=…,
  parts={종류: 조각 함수})` 로 넘긴다. 표는 층 1, 판정(프로브)은 층 4 라서다. 조각 함수가 없는 종류는 못 보는 종류와 같다.
- `images.py` 에는 그림 고유의 것만 남는다(형식·크기 판정, 자리표시, 축소, 손상본 판정, 공급자 조각 모양, 프로브 그림) —
  `agent_cli` 를 import 하지 않는다.

### 14.2 `images` → `media`, 호환층 없음

참조 목록이 옮겨 다니는 키·필드·인자는 모두 `media` 다 — history.jsonl user 레코드, 요청 메시지(경계에서 떼어 낸다),
`ToolResult.media`, 루프 시작 `Start.media`, 사람 말 봉투 `{…, media, …}`, 웹 `POST /api/input`·`/api/agent/{key}/input`
본문, SSE 페이로드(`user_message`·`observation`·`agent_msg`), 에이전트 inbox·`conversation.jsonl`. 옛 세션의 `images` 키는
읽지 않는다(사용자 결정: 옛 방의 옛 그림은 안 보인다 — 모델에게는 자리표시 줄만 글로 간다). 그림만 다루는 이름
(`view_image`·`supports_vision`·`--image`·요약 프롬프트의 `IMAGES` 항목·`## Images viewed in earlier turns`)은 그대로다.

## 15. 막음은 기록에 (v10.179.0, 영상 입력 1단계)

§13 F3 의 막음은 루프 상태(`_images_blocked`·`CallSettings.blocked_images`)였다. `LLMCaller` 는 런마다 새로 만들어지므로
웹 방의 다음 말(새 런)·resume 마다 막음이 사라져 첫 호출이 같은 400 을 다시 받았고, 새 런의 첫 호출에서는 "마지막 성공
요청에 없던 그림" 이 비어 있어 대화의 **모든** 그림이 막혔다. 이제 막음은 그 매체의 참조(기록)에 적힌다 — 요청은 기록만의
함수다. 영상의 거절 3단계(2단계)가 같은 장치를 쓴다.

- **칸:** 참조의 `blocked` — 모델에게 갈 사유 문장(그림은 `images.SERVER_UNDECODABLE`). 비거나 없으면 막히지 않았다.
  `expand` 는 막힌 참조를 조각 대신 `(<종류> <path> not shown: <blocked>)` 로 — 문구는 v10.113.0 과 바이트 같다.
- **뺄 것 정하기:** 400 + `is_undecodable_image_error` 면 요청의 마지막 `assistant` 메시지 뒤에 실린, 막히지 않은 매체
  (`media.new_media`) — 마지막으로 성공한 호출 뒤 들어온 것. 성공한 호출의 응답은 assistant 레코드로 남으므로 기록만으로
  정해진다. 없으면 재시도 없이 실패.
- **재시도:** 뺄 것은 `LLMCaller._leave_out`(sha256 → 사유)에 담아 재시도 요청의 **사본**에만 얹는다(`media.with_marks`;
  본 호출·경계 요약·전사 요약 모두 같게). 기록·캐시는 아직 그대로. 재시도는 한 번 — 대기 중에 다시 400 이면 비우고 실패,
  **아무것도 적지 않는다**.
- **적기:** 재시도가 성공한 직후 `ContextManager.record_on_media("blocked", _leave_out)` — 캐시의 같은 sha256 참조를 모두 막고(렌더
  캐시·토큰 합 다시 셈) history.jsonl 을 `store.rewrite_records` 로 다시 쓴다: 줄 수·순서 그대로, 바뀐 레코드의 줄만 다시
  직렬화, 원자 교체. history.jsonl 의 덧붙이기 전용 규칙의 유일한 예외다(사용자 승인 Q1). 덧붙이는 쪽과 같은 스레드(루프)
  에서만 부른다 — main 컨텍스트에 쓰는 길은 모두 루프 스레드다.
- **막힌 참조**는 토큰 추정에 들지 않고(보내지 않는다), 압축 요약기의 첨부 목록에서도 빠진다. 웹 카드에는 썸네일로 보인다.
- 따로 푸는 길은 없다 — 다시 열거나 다시 붙이면 새 참조다(같은 내용이면 같은 sha256 이라 다음 400 전까지는 보낸다).

## 16. 영상 (v10.180.0, 영상 입력 2단계 — `PROP-media-stage2.md`)

- **종류 줄** `media.KINDS["video"]` — `agent_cli/video.py`: 형식 판정(MP4·MOV 는 `ftyp` 와 브랜드 `qt  `, WebM·MKV 는 EBML DocType;
  판정에 읽는 머리 64 바이트), 자리표시 `[video: {path} ({size})]`(1024 단위 소수 한 자리 `human_size`), 토큰 12,000 고정, 가로·세로를 재지
  않아 참조에 그 칸이 없다, 보내기 전 바이트는 원본 그대로, `caches_encoding` 거짓 — base64 를 기억하지 않고 판정(해시·실패 사유)만(사용자
  결정: 메모리).
- **models.json** `video_input`(조각 모양 표 `video.VIDEO_PARTS` 의 키 — `video_url` 은 oMLX 로 확인했다, `file`(LiteLLM)·`input_video`(llama.cpp — `data` 만) 는 각 서버의 문서에서 가져온 모양이고 살아 있는 서버로 확인하지 않았다)·`separate_media`.
  `kind_seen("video")` = `video_input` 이 있다(탐지 없음). 모르는 값은 `ModelEntryError` — 부팅 종료 2, 모델 바꾸기는 그 문장.
  OpenAI 호환만 영상 조각이 있고 Anthropic 은 언제나 못 봄 줄.
- **혼합** `expand(one_kind=)` — `separate_media` 모델은 호출마다 실릴 참조(볼 수 있음·조각 있음·막히지 않음) 가운데 가장 나중 것의 종류만.
  줄의 차례: 못 봄 → 막힘 → 밀림(`MIXED_LINE`) → 읽기 실패 → 조각.
- **거절 3단계** `LLMCaller._retry_steps` — §15 의 `_leave_out` 에 `(뺄 매체, 상태 줄)` 을 차례로 끼운다. 영상: 400 + 문장에 `video` +
  요청에 막히지 않은 영상 → ① 이전 영상(새 것이 아닌 영상) ② 새 영상(마지막 assistant 뒤), 없는 쪽은 건너뛴다. 사유는 첫 거절의
  `the server rejected it — {server_message}`. 그림 디코딩 불가는 같은 꼴의 한 단계(새 그림만). 성공한 단계의 뺌만 기록.
- **압축** — 그림 자리(요약기 첨부 `_evicted_image_refs`·목록 `_evicted_images`·경계 IMAGES 항목)는 그림만(`_image_refs`).
- **CLI** `--video`(`_stage_query_media(paths, kind, flag)`, `_require_video`), 콘솔 줄 `media_echo_line` — `🎞 path (size)`.
- 웹 첨부·썸네일(5단계), `view_video`·`read_file` 바꿔 주기·에이전트 사이(3단계), 설명(4단계)은 아직이다.

## 17. 모델이 영상을 연다 (v10.181.0, 영상 입력 3단계 — `PROP-media-stage3.md`)

- **한 바탕** `tools/view_media.py` `ViewMediaTool` — 경로 하나 검사 → 민감 경로 게이트 → 파일 머리로 그 도구의 종류(`media.KINDS[kind].sniff`)
  → 종류의 본문 검사(`check_body` — 그림만, Pillow) → `media.make_ref` → 결과 두 줄 + 매체. `view_image`(문구·본문 검사)와
  `view_video`(문구)는 하위 클래스다. `view_image` 의 문구·결과·오류는 바이트 그대로.
- **광고** — `view_video` 는 `requires_handler="video"`: 바인딩의 `video_input` 이 있고 공급자가 OpenAI 호환일 때만. 영상에는 "모름" 이 없다
  (탐지 없음). 도구 안에서 "이 모델은 못 받는다" 로 거절하는 갈래는 없다 — `view_image` 와 같은 규칙(광고에서 한 번, 경계에서 한 번).
- **바꿔 주기** `loop/reroute.py` `_read_file_media` — 종류 표를 한 번 돌아 `read_file`(매체 파일) → `view_<종류>`, 그 도구가 루프에 있을 때만.
  규칙 이름 `read_file>view_image`·`read_file>view_video`.
- **결과 하나의 상한** — 규칙은 하나(창의 1/10), 문장은 종류 줄의 칸 `over_cap_line`. 영상은 길이와 무관하게 12,000 이라 줄이라는 안내 없이 사실만.
- **도구 결과의 영상** — 길은 그대로: native_fc 는 `tool` 메시지 뒤 user 메시지(`_with_observation_media`), 텍스트 방언은 관찰 user 메시지.
  뒤 user 메시지의 자리표시 접두(`[image: `·`[video: `)는 종류 표에서 하니스의 말로(`dialects._FORMAT_AGNOSTIC_USER_PREFIXES`).
  `separate_media` 에서는 도구 결과의 종류가 그 호출의 남는 종류를 정한다(결정 7 그대로 — 뒤집힐 때마다 그 지점부터 다시 prefill).
- **에이전트 사이** — 모델에게 매체 인자는 없다(그림과 같다). 사람이 에이전트에게 붙인 매체는 1단계의 공용 키 `media` 로 그대로 간다.
- 웹 화면(결과 행 썸네일)은 5단계, 압축 때의 영상 설명은 4단계.

## 18. 설명 (v10.182.0, 영상 입력 4단계 — `PROP-media-stage4.md`)

매체가 모델에게 더는 실리지 않게 될 때 줄에 설명을 싣는다(결정 16~18). 설명은 따로 부른 호출이 쓴다 — 모델이 본 적 없는 매체의 것일 수 있어
"보였을 때 쓴" 이라 하지 않는다(문구는 `— description: …`).

- **칸** 참조의 `description`(비면 없음, 줄바꿈은 공백으로 접힘). 적는 일은 막음과 같은 원시 동작 하나 `ContextManager.record_on_media(field,
  values)`·`media.mark_refs` — 같은 sha 의 참조 모두, 이미 있는 칸은 덮지 않는다(한 번 만든 설명은 다시 만들지 않는다). 캐시 레코드는 제자리에서 고친다.
- **요청** `media.describe_request(ref)` — 그 매체만 든 user 메시지(글 조각 없음) 다음에 종류의 지침(`KINDS[…].describe_instruction` —
  그림은 측정 `exp.py` 의 지침, 영상은 §6 의 지침). 시스템 프롬프트 없음(공급자가 빈 시스템을 보내지 않는다), 사고 끔, 출력 1,024, 정지를 본다.
  요약과 같은 옆 호출 `providers/side_call.side_call`.
- **장치** `LLMCaller.describe_media(refs)` — 설명이 있는 것·이 루프에서 실패한 sha·못 보는 종류(`binding_sees_kind`, 결정 17)는 건너뛰고, 같은 sha 는
  한 번. 실패·빈 글·비정상 종료·영상 400 은 아무것도 적지 않는다(막음은 본 호출의 일). 상태 줄 `Describing <path> for later turns...`, 본 호출의
  `CallMetrics.describes` → turns.jsonl `describes`.
- **때 ①** (`_describe_pushed_out`) — `separate_media` 모델에서 이번 본 호출에 밀릴 매체(`media.pushed_out` — `expand` 의 `one_kind` 와 같은 판정),
  본 호출 직전. 같은 묶음으로 들어와 그 종류가 답한 호출에 실린 적이 없어도 된다(요청이 그 매체 하나라).
- **때 ②** (`ContextManager._describe_evicted`, 압축의 호출 자리 하나 — `set_describer`) — 내보낼 매체, 요약 직전. 이 커밋 하나를 되돌리면 압축은
  설명 호출을 하지 않고 목록 줄은 이미 있는 설명만 싣는다.
- **줄** `media._line` — `({kind} {path} not shown: {사유} — description: {설명}[ — call `view_{kind}` to see it again])`. 안내는 밀린 종류이고
  그 루프에 보는 도구가 있을 때만(`CallSettings.media_viewers`). 못 보는 모델의 그림은 설명이 있으면 참조마다
  `(image {path} not shown: this model cannot view images — description: …)`, 없으면 지금처럼 메시지에 한 번.
- **압축 목록** `_media_list`(compaction.json `media_list`, 옛 `image_list` 는 읽지 않는다) — 줄 `경로 (크기) — 설명`, 볼 수 없다고 알려진 종류·막힌 매체는
  오르지 않는다. 머리 `media_block_head(viewers)`. 전사 모양 요약에 그림을 붙이지 않는다(§12.3 (c) 는 이 판에서 끝났다). 경계 모양은 본 호출의 접두라 그대로.
- 모델 바꾸기(못 보는 종류)·resume·에이전트(자기 컨텍스트)·다시 보임은 새 설명을 만들지 않는다 — 있으면 쓴다.


## 19. 웹 화면 (v10.183.0, 영상 입력 5단계 — `PROP-media-stage5.md`)

웹이 영상을 붙이고, 그 자리에서 재생하고, 매체가 모델에게 어떻게 갔는지를 카드에 보인다. 범위 밖: 자르기·프레임 뽑기·fps·원격 URL·MCP 영상·소리.

- **능력 질의 하나** `GET /api/media/support` — 종류 표의 키마다 아는 값(`capabilities.binding_knows_kind` — 그림은 `vision_known`, 모르면 `null`;
  영상은 `binding_sees_kind`). 프로브하지 않는다. 옛 `GET /api/images/support` 는 호환층 없이 지웠다.
- **첨부** 📎·붙여넣기·끌어놓기가 그림 넷과 MP4/MOV/WebM/MKV 를 받는다(형식이 비어 오면 확장자로 — 서버가 파일 머리로 다시 판정). 못 보는 종류는
  칩 없이 한 줄(`This model takes no video input — describe it in words`). 둘 다 못 보면 📎 가 숨는다. `separate_media` 방도 그림과 영상을 함께
  붙인다(사용자 결정 Q8 — CLI 의 `--image`·`--video` 와 같은 규칙, 밀린 종류는 설명을 단다). 영상 칩은 브라우저가 그린 첫 장면(`<video>`, 서버
  디코딩 없음)과 `경로 · 길이 · 크기`, 못 푸는 형식은 🎞 상자.
- **올리기의 메모리** 업로드 본문은 청크로 디스크에(상한 없음). `media.make_ref` 도 파일을 청크로 한 번 읽어 해시와 보관본을 같은 바이트로 짓는다
  (`_copy_hashing`) — 크기를 재는 종류(그림)만 사본을 다시 읽는다. `/api/input` 의 재검증도 같은 길. 공급자 경계는 지금처럼 호출마다 읽어
  base64 로(§16).
- **서빙** `GET /api/workspace/file` 이 매체 표의 모든 형식을 준다(`media.sniff_file`, 그 밖은 400 `NOT_MEDIA`). `?v=<sha256>` 는
  보관본(덮어쓴 파일도 그때의 영상). `Range` 는 하니스가 직접 처리한다(`web/server.requested_span`·`media_file_response`, 사용자 결정 Q2 —
  의존성 하한을 올리지 않는다: `fastapi>=0.110` 의 Starlette 0.36 `FileResponse` 는 `Range` 를 모르고, 새 판은 처리해 판마다 달랐다).
  한 구간(`bytes=a-b`·`a-`·`-n`)만 206, 시작 ≥ 크기는 416 `Content-Range: bytes */크기`, 여러 구간·다른 단위·틀린 모양·100자 넘는 머리는
  무시하고 200 전체(RFC 9110 허용). 본문은 디스크에서 64 KB 청크로, `Accept-Ranges: bytes`·정확한 `Content-Length`. 그림도 같은 길.
- **카드** 사용자 카드·관찰 행(`view_video`)의 영상은 `<video controls>`(가로 최대 480px·줄 폭, 높이 최대 240px), 캡션 `경로 (4.1 MB)` — 크기 글은
  서버 `human_size` 와 같은 `humanSize`. 못 푸는 형식은 `This browser cannot play this file — download it`. 접힌 줄(대기·런 머리·로스터)의
  영상은 🎞 상자 — 디코딩은 펼친 카드에서만.
- **표시 줄** 규칙 하나: 그 내용(sha256)의 기록 칸 + 그 스코프의 마지막 호출 + 방의 능력. 우선순위 막힘 > 못 봄 > 빠짐, 설명은 접힌
  `Description`. 막힘·못 봄은 흐리게, 빠짐은 그대로.
  - 기록 칸: 참조에 실려 오고(재생·resume), 라이브는 `media_mark` 이벤트(버퍼) — `ContextManager.record_on_media` 가 `render_media_mark` 로.
  - 마지막 호출: `media_view` 이벤트(스코프별 sticky, 바뀔 때만) — `separate_media` 모델의 본 호출마다 `media.left_out`(expand 와 같은 판정).
    다른 모델은 보내지 않는다. 재시작한 세션은 다음 호출까지 없다.
  - 결과 하나의 상한에 걸린 영상은 레코드에 매체가 없어 표시할 썸네일이 없다 — 관찰 행의 글이 말한다.
- **런 시작 알림** 종류마다 그 종류의 능력으로(`web/surface.NOT_SEEN_NOTICES`).
- **바뀌지 않는 것** 📁 서랍(미리보기가 원래 없다), 인스펙터 틀(대화의 매체는 챗 카드가 곧 모델 시점), agent-board.

## 20. 실제 방 확인과 쌓이는 비용 (v10.183.0 실측, 영상 입력 6단계 — `PROP-media-stage6.md`)

2026-12-06, agent-cli v10.183.0 · agent-board v1.50.0 · oMLX 의 Qwen3.6-35B-A3B-8bit (`video_input` "video_url", `separate_media` `true`).
코드는 바꾸지 않았다. 자료는 작업 밖 보관 폴더(`claude-scratch-keep/meas/video6/`).

### 20.1 보드를 거친 경로 (스크래치 보드, Chrome)

| 번호 | 확인 | 결과 |
|---|---|---|
| A1 | 보드 경유 재생 | 통과 — 카드의 두 영상 readyState 4, 길이 12초·60초 |
| A2 | 보드 경유 첨부 업로드 | 통과 — 27.7 KB 와 47.6 MB 를 함께 첨부, 칩이 2초 안에 뜸 |
| A3 | 보드 경유 `?v=` 보관본 | 통과 — 업로드 파일을 다른 영상으로 덮어쓴 뒤에도 카드는 12초짜리 원본 |
| A4 | 큰 영상의 위치 이동 | 통과 — 50 MB 영상에서 55초로 이동 62 ms, 받은 구간은 [0–1초]·[49–60초]뿐 |
| A5 | 방 다시 띄우기 | 통과 — 보드로 방을 다시 띄운 뒤 카드·재생·이동 같음 |

보드의 프록시는 206 을 `Content-Length` 없이 조각 전송으로 내려보낸다(`Content-Range`·`Accept-Ranges` 는 그대로). Chrome 은 문제없다.

### 20.2 쌓이는 비용

| 조건 | 첫 호출 | 전체 입력 토큰 | 후속 질문 |
|---|---|---|---|
| 영상 1개 | 5.5초(되묻기 1회 포함) | 10.5K | 2.2초 |
| 2개 | 5.3초 | 13.2K | 4.2초 |
| 4개 | 15.6초(되묻기 1회 포함) | 18.9K | 3.4초 (캐시 16.4K 적중) |
| 8개 | 17.6초 | 29.8K | 영상이 빠짐 — F1 |
| 16개 | 58.6초 (그중 설명 16번 47.3초) | 압축 뒤 14.8K | 3.3초 |
| 50 MB 한 개 | 11.6초 | 19.6K | 하니스 최대 메모리 365 MB |
| 200 MB 한 개 | 14.0초 | 19.6K | 하니스 최대 메모리 1,253 MB |

- 12초 클립은 실제 약 2.8K 토큰, 60초·240초 클립은 약 12K 토큰(하니스의 영상당 추정 12,000 과 같다).
- "이전 영상 빼고 재시도": 한 요청에 8개까지 서버가 거절하지 않았다. 16개는 하니스가 먼저 압축해 서버에 함께 가지 않았다.

### 20.3 확인하지 못한 것

- `video_input` "file"(LiteLLM)·"input_video"(llama.cpp) 모양 — 그 서버가 없다. 각 서버의 문서에서 가져온 모양이다.
- 그림과 영상을 한 요청에 함께 받는 모델에서의 압축 비용 — oMLX 에 그런 모델이 없다(GLM·Qwen4 는 영상을 거절한다).
- 회사 게이트웨이 경유.
- Safari 에서 보드를 거친 재생(길이 없는 206).
- 살아 있는 서버에서 "이전 영상 빼고 재시도"(`Server rejected a video — retrying without the earlier videos`) — 거절을 일으키지 못했다.

### 20.4 열린 발견 (고칠지·어떻게 고칠지는 정하지 않았다 — F1 은 v10.184.0 에서 닫힘)

- **F1 resume 복원이 큰 메시지를 말없이 버린다. — 닫힘 (v10.184.0, `PROP-resume-restore.md`)**: 복원은 자기 예산으로 자르지 않고 슬라이스를
  통째로 싣는다. 넘치면 첫 호출의 `ensure_within` 이 라이브 규칙(요약·매체 설명, 실패하면 경고 + FIFO)으로 정한다. fork 는 `compaction.json` 도
  복사한다. 재현 시험 `tests/test_resume_restore.py`. 아래는 발견 당시의 기록.
   `ContextManager._restore_cache` 는 기록을 예산(창의 70%) 안에 들 때까지 오래된 것부터
  버린다. 요약도 설명도 없다. 영상 8개(추정 96K)가 든 첫 메시지는 131K 창의 70%(91.7K)를 넘어 질문째 통째로 빠졌고, 후속 질문을 받은 모델은
  영상 없이 ffmpeg 를 뒤지다 턴 상한에서 끝났다(종료 코드 `1`). 영상 이전부터 있던 동작이다(글·그림도 같다) — 영상은 한 개가 12K 로 세어져 쉽게
  닿는다. 보드는 5분 쉬면 방을 내렸다가 다시 띄우므로(resume) 웹에서도 같은 길이다.
- **F2 짧은 영상의 토큰 추정이 실제보다 크다.** 추정은 영상당 고정 12,000, 12초 클립의 실제는 약 2.8K. 16개(실제 약 45K)가 추정 192K 로
  세어져 131K 창에서 전부 압축으로 밀렸다(설명 16번, 47초). 답은 설명에서 맞게 나왔다.
- **F3 큰 영상의 메모리.** 호출 하나 동안 하니스 프로세스가 파일 크기의 약 6배를 쓴다(50 MB → 365 MB, 200 MB → 1,253 MB). 2단계의 추정
  (200 MB → 약 470 MB)보다 크다.
- **F4 디스크.** 첨부한 영상은 두 벌 남는다(업로드 원본 + 보관본). 작업 폴더의 영상은 스냅샷 저장소에도 한 벌 더 들어간다.
