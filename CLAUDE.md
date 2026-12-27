# Agent-CLI 프로젝트 규칙

## 코드 수정 시 필수 사항

1. **유닛 테스트**: 코드 수정/추가 시 관련 유닛 테스트를 반드시 추가하거나 업데이트한다. `pytest tests/` 전체 통과를 확인한다.

2. **docs/REFERENCE.md · README.md**: 사용자 대면 기능이 변경되면 `docs/REFERENCE.md` 를 업데이트한다 (CLI 옵션, 사용법, 기능 설명). `README.md` 는 설치·첫 실행·대표 사용 예시가 바뀔 때만 고친다.

3. **docs/ARCHITECTURE.md**: 내부 구조가 변경되면 아키텍처 문서를 업데이트한다 (모듈, 의존성, 데이터 구조, 플로우). 지금의 구조만 적는다 — 줄 수·버전·이력은 적지 않는다.

4. **ruff**: `ruff check agent_cli/ tests/` 와 `ruff format --check agent_cli/ tests/` 모두 통과해야 한다.

5. **regression 없음**: 모든 변경 후 기존 테스트가 깨지지 않는지 확인한다.

6. **커밋/푸쉬**: 위 1~5 항목을 모두 충족한 후, 수정 코드·docs/REFERENCE.md·README.md(바뀐 경우)·docs/ARCHITECTURE.md(3번에 해당할 때)·tests 를 **하나의 커밋에 함께 포함**하여 커밋하고 푸쉬한다.

7. **기술 부채 금지**: 기술 부채 요인이 있으면 즉각 멈추고 사용자와 의논할 것. 임시 해결책이나 불필요한 추상화를 만들지 않는다.

## 코드 스타일

- Python 3.10+ 호환
- ruff format 적용
- 새 의존성 추가 최소화 (on-premise 배포 고려)

## 프로젝트 구조

- `agent_cli/` — 소스 코드 패키지
- `agent_cli/render/` — 플러그인 렌더러 시스템 (minimal — 커스텀 추가 가능)
- `agent_cli/skills/builtin/` — 패키지 내장 스킬 (모델 호출 가능: orchestrate, plan, windows-dump · 사용자 전용: create-skill, create-agent). `windows-dump/` 는 Windows 덤프 분류 도구 `kdump.py`(표준 라이브러리만, 단일 파일)를 들고 다닌다
- `agent_cli/agents/builtin/` — 패키지 내장 에이전트 프로파일 (general, code-writer, code-reviewer, code-analyst, unittest-writer, log-analyst, orchestrator)
- `agent_cli/agents/harness/` — 하니스 전용 프로파일 (auditor — 모델이 spawn 하지 않음)
- `agent_cli/resource_loader.py` — 공유 파일 로더 (스킬/에이전트/지시사항)
- `tests/` — 유닛 + 통합 테스트
- `docs/` — 아키텍처 문서 + 설계 문서 (`delegate-redesign/` 등)
- `~/.agent-cli/` — 유저(머신) 설정: `config.json` · `models.json`(자동 저장 대상) · `wikis/<이름>/`(이름 붙은 wiki, v10.198.0). **이것뿐** (v9.0.0, docs/config-scopes)
- `.agent-cli/` — 프로젝트 설정 (.gitignore 대상, skills/ 만 커밋): `mcp.json` · `skills/` · `agents/` · `hooks/` · `hooks.json` · `DIRECTIVE.md`
- `.agent-cli/sessions/` — 세션 + `chat_history` (`AGENT_CLI_SESSIONS_DIR` 로 이전 가능)
- `.agent-cli/images/` — 기록된 그림의 보관본 `<sha256>.<ext>` (v10.101.0, `images.make_ref` 가 씀; 지워도 안전 — `paths.images_dir()`)
- `.agent-cli/tmp/` — 모델의 임시 파일·백업본 자리 (v10.27.0, 꼬리 Task Guidelines 가 안내; v10.28.0 백업 규칙도 같은 줄; 프로젝트와 함께 지워짐; v10.90.0 부터 세션 조립 때 하니스가 만들어 둠 — `paths.scratch_dir()`)
- `agent_cli/default_models.json` — 패키지 기본 모델 정의
