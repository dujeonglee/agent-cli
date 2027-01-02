# Changelog

이 프로젝트의 주요 변경 사항을 기록합니다. 형식은
[Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 따르며,
버전은 [Semantic Versioning](https://semver.org/lang/ko/)을 따릅니다.

버전 증가 규칙 (이 프로젝트 기준):

- **MAJOR** — CLI 플래그/설정 스키마 호환 깨짐, 기본 wire format 전환 등 하위호환 파괴
- **MINOR** — 하위호환 기능 추가 (새 도구·CLI 옵션·wire format)
- **PATCH** — 버그 픽스·문서·내부 정리

## [Unreleased]

> **⚠ v10.144.0 — 모델 서버 설정의 모양이 바뀌었습니다. 옛 설정은 읽지 않습니다.**
> `~/.agent-cli/config.json` 은 서버 여러 개를 이름으로 저장하는 `{"endpoint", "endpoints": {이름: {…}}}`,
> `models.json` 은 서버별 `{"endpoints": {이름: {"models": {…}}}}` 입니다. v10.143.0 까지의 파일은 옮기지 않고
> "서버 없음" 으로 봅니다 — `agent-cli setup`(또는 보드 admin)으로 서버를 다시 추가하세요. 첫 서버를 저장할 때
> 옛 파일은 `config.json.v1`·`models.json.v1` 로 이름만 바뀌어 남습니다. **agent-board v1.48.0 과 함께 올려야
> 합니다.** 서버 고르기: `--endpoint` > `AGENT_CLI_ENDPOINT` > 세션 기록 > config 의 `endpoint`. 자세한 것은
> docs/REFERENCE.md "설정".
>
> **주소를 적지 않으면 공개 주소로 가지 않습니다 (v10.144.0).** 종전엔 주소가 비면 provider 의 공개 주소
> (api.openai.com·api.anthropic.com)로 갔습니다 — 이제 서버의 `base_url`·`--base-url`·(서버 없는 실행의)
> `AGENT_CLI_BASE_URL` 중 하나가 없으면 종료 코드 `2` 입니다. 예: `-p anthropic` 만 주고 주소를 안 주면 오류 —
> `--base-url https://api.anthropic.com/v1` 을 적거나 그 서버를 저장하세요. 서버는 있는데 기본이 없어도 `2`.

> **v10.187.0 — 사용자가 준 값이 틀려 세션 전에 멈춘 실행은 종료 코드 `2` 입니다.** 없는 `--resume` 세션,
> 없는 `--style`, 서버에 없는 모델(비대화식), 최소보다 작은 컨텍스트 창, `--image`·`--video` 의 없는 파일·다른
> 형식·그 매체를 못 받는 모델, 빈 `/sh` 는 종전 `1` 에서 `2` 로. 노브 env(`AGENT_CLI_THINKING` 등 열한 개)의
> 잘못된 값은 조용히 기본값으로 가지 않고 플래그와 같이 `2` 로 멈춥니다 — **`AGENT_CLI_THINKING=auto` 도 이제
> 오류입니다**(종전엔 끔). 불리언 노브는 `1/true/yes/on`·`0/false/no/off` 만 받습니다. 세션 잠김·포트 사용 중·
> `web` 패키지 미설치·서버 미응답은 `1` 그대로입니다.

> **v10.189.0 — 방(`agent-cli web`)이 요청 출처를 봅니다.** `Host` 의 이름이 IP 주소·`localhost`·이 컴퓨터의 이름
> (과 `.local` 꼴)이 아니면 403 — 다른 이름으로 여는 방은 `--allowed-host NAME`(반복 가능)을 주세요. 상태를 바꾸는
> 요청에 `Origin` 이 붙어 있으면 `Host` 와 같아야 합니다(다르면 403, `Origin` 이 없으면 종전대로). **보드가 브라우저의
> `Origin` 을 그대로 넘기는 버전이면 보드 화면의 입력·버튼이 403 이 됩니다** — `Origin` 을 떼고 넘기는 보드와 함께
> 올리세요.

> **v10.190.0 — 새 도구 `say`: `complete` 와 같고 런이 끝나지 않습니다.** 일하는 도중 사용자에게 글을 지금 보이고
> 계속합니다. 인자는 `text`(필수)와 `answers`(선택) — `answers` 에 적은 열린 항목(`u-`·`n-`)만 그 자리에서 닫히고,
> 적지 않은 것은 열린 채 남으며 최종 답은 여전히 `complete` 로 갑니다. 되돌림 예산을 쓰지 않습니다. `r-` id 가 있으면
> 거절합니다(에이전트의 요청은 `reply` 로만). 사용자가 있는 main 루프(`run`·web)에만 실리고 에이전트·스킬·하니스
> 작업에는 없습니다. 터미널은 `💬` 과 `↳ answers` 줄, 웹은 접히지 않는 `💬 say` 카드이고 resume 에도 같은 카드가
> 같은 자리에 섭니다. agent-board 는 바뀌지 않습니다. 실측(Qwen4, 사고 on, 런 도중 "진행 상황 알려줘" 10회): 기준
> v10.189.0 은 도중 답 0/10, 이 판은 `say` 9/10(3~12 s), 질문 없는 런에서 `say` 0/10, 프롬프트 +224 토큰.

> **v10.190.1 — 동작 같음: 파일 잠금을 `agent_cli/osdep` 으로 옮겼습니다 (Windows 지원 1단계, 이음매 3).**
> `osdep` 은 OS 마다 다른 일의 한 자리입니다 — 그 밖의 코드는 OS 를 묻지 않습니다. 이번에는 한 세션 한 프로세스
> 잠금(`session/lock.py`)의 `fcntl.flock` 둘과 `os.pread` 하나를 `osdep.try_lock`·`osdep.read_at` 으로 옮겼고,
> 구현은 옛 자리의 문장 그대로입니다(예외·순서·값 같음). 가드 테스트가 `fcntl`·`os.pread` 를 `osdep` 밖에서
> 막습니다. 지금 값을 고정하는 테스트 둘을 더했습니다: 쥔 쪽 pid 를 읽지 못하는 잠금 파일, `edit_file` 이 CRLF
> 파일을 LF 로 바꿔 쓰는 지금의 동작. agent-board 는 바뀌지 않습니다.

> **v10.190.2 — 동작 같음: 명령을 돌리는 셸을 `agent_cli/osdep` 으로 옮겼습니다 (Windows 지원 1단계, 이음매 2).**
> `osdep.shell_executable` 하나가 `shell=True` 로 띄울 실행 파일을 정합니다 — bash 를 쓰는 곳은 PATH 의 bash(없으면
> 기본 셸), 그 밖은 기본 셸(`/bin/sh`). `jobs.SHELL` 은 같은 자리·같은 이름으로 그 값을 받고(`shell`·백그라운드 작업·
> Environment 절의 셸 줄은 그대로), 기본 셸로 도는 다섯 곳(훅·`/sh` 둘·스킬의 `` !`cmd` `` 주입·monitor `command`)은
> 같은 함수를 명시해 부릅니다 — 값이 지금과 같습니다(bash 로 바꾸지 않았습니다). 가드 테스트가 `osdep` 밖의
> `shutil.which("bash")`·`executable=` 없는 `shell=`·`os.system`·`os.popen`·`asyncio.create_subprocess_shell` 을 막습니다.
> 지금 값을 고정하는 테스트를 더했습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.3 — 동작 같음: 경로 정책의 OS 값을 `agent_cli/osdep` 으로 옮겼습니다 (Windows 지원 1단계, 이음매 6).**
> 워크스페이스 봉쇄·민감 경로 사전이 쓰는 OS 값 넷 — 시스템 임시 폴더 후보(`osdep.system_temp_dirs`), 쓰기가 무의미한
> 장치 의사파일(`osdep.DEVICE_PATHS`·`osdep.DEVICE_FD`), macOS firmlink 접두 떼기(`osdep.strip_path_alias`), darwin
> 에서만 하는 대소문자 접기(`osdep.fold_case`) — 를 옛 자리의 문장 그대로 옮겼습니다. 판정 순서·`/` 경계 비교·경로
> 뽑기·민감 사전의 항목은 그대로입니다. 가드 테스트가 `osdep` 밖에서 OS 를 묻는 식(`sys.platform`·`os.name`·
> `platform.system`)을 막습니다 — Environment 절의 `- Platform:` 줄만 보여 주는 자리로 허용합니다. 지금 값을
> 고정하는 테스트를 더했습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.4 — 동작 같음(문서와 테스트): `docs/ARCHITECTURE.md` 의 층 표를 import 그래프의 계산 결과로 다시
> 썼습니다.** 표 위에 항목·간선·묶음·층의 정의를 적었고, 패키지 단위로 서로 물리는 항목은 한 묶음으로 둡니다
> (`confirm`·`render/`·`tools/`, `context/`·`loop/`·`prompts/`·`providers/`·`recovery/`·`subagent/`). 표에 없던
> `command_dispatch`·`confirm`·`ctrl_c` 가 들어갔습니다. `tests/test_import_graph.py` 가 표와 그래프를 대조해
> 빠진 항목·표에만 있는 항목·묶음 다름·층 다름을 실패로 알립니다. 코드는 바뀌지 않았습니다. agent-board 는
> 바뀌지 않습니다.

> **v10.190.5 — 동작 같음: 터미널 입력을 `agent_cli/osdep` 으로 옮겼습니다 (Windows 지원 1단계, 이음매 5).**
> 표준입력에 친 줄이 왔는가(`osdep.stdin_ready`), 이 프로세스가 터미널의 전경인가(`osdep.in_terminal_foreground`),
> 부팅 질문 전에 먼저 친 입력 버리기(`osdep.drop_typeahead`)를 옛 자리의 문장 그대로 옮겼습니다. 고를 수 없는
> 표준입력을 "읽지 않음" 으로 바꾸는 것·tty 판정·터미널 읽기 잠금은 부르는 쪽에 그대로 있습니다. 가드 테스트가
> `termios`·`select` import 와 `os.tcgetpgrp`·`os.getpgrp` 를 `osdep` 밖에서 막습니다. 기존 테스트 두 파일은 패치·호출이
> 가리키는 이름만 바뀌었습니다(단언은 그대로). 지금 값을 고정하는 테스트를 더했습니다. agent-board 는 바뀌지
> 않습니다.

> **v10.190.6 — 동작 같음(테스트): 간헐 실패하던 `test_main_first` 가 스레드 순서를 고정합니다.** main 의 첫 `wait` 가
> 상주 에이전트가 요청을 집기 전에 나가면 "has your request queued" 가 나와 느린 CI 에서 실패했습니다. 테스트가 상주가
> 요청을 집은 뒤에 main 의 첫 `wait` 를 내게 했습니다. 단언과 코드는 바뀌지 않았습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.7 — 동작 같음: 끝내라는 신호를 `agent_cli/osdep` 으로 옮겼습니다 (Windows 지원 1단계, 이음매 4).**
> SIGTERM 처리기 걸기·되돌리기(`osdep.on_terminate`·`osdep.terminate_default`), 신호 이름(`osdep.TERMINATE`), 메인
> 스레드를 깨우는 함수 찾기(`osdep.thread_signaller`), 정리 뒤 신호 15 로 죽기(`osdep.die_by_terminate`)를 옛 자리의
> 문장 그대로 옮겼습니다. 한 번·두 번의 판정, 정리 기한, 안전망 타이머는 `terminate.py` 에 그대로 있고 부모가 보는
> 종료 상태(신호 15, 막혀 있으면 143)도 같습니다. 가드 테스트가 `osdep` 밖의 `signal.pthread_kill` 과 `terminate.py`
> 안의 SIGTERM 다루기를 막습니다. 지금 값을 고정하는 테스트를 더했습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.8 — 동작 같음: 프로세스 묶음을 `agent_cli/osdep` 으로 옮겼습니다 (Windows 지원 1단계, 이음매 1 — 1단계의
> 끝).** 명령을 자기 묶음으로 띄우기(`osdep.group_popen_kwargs`), 묶음째 끝내기(`osdep.signal_group`), 살아 있나·몇 개인가
> (`osdep.group_alive`·`osdep.group_size`), 모델에게 보이는 멈추는 법(`osdep.group_stop_hint` — 글자 그대로)을 옛 자리의
> 문장 그대로 옮겼습니다. 부드럽게 → 세게의 순서·유예·넘겨받기 판정은 그대로입니다. 묶음이 없는 플랫폼을 위한
> `stop_group` 의 빈 가지는 지웠습니다(POSIX 에서 돌지 않았습니다 — Windows 구현과 함께 `osdep` 안에서 정합니다).
> 가드 테스트가 `osdep` 밖의 `os.killpg`·`start_new_session=`·`signal.SIGTERM`·`signal.SIGKILL` 을 막습니다. 기존 테스트
> 한 파일은 가져오는 이름만 바뀌었습니다(단언은 그대로). 지금 값을 고정하는 테스트를 더했습니다. agent-board 는
> 바뀌지 않습니다.

> **v10.190.9 — `memory` 의 `add` 가 파일 전체를 다시 쓰지 않습니다.** 항목을 하나 더할 때마다 `memory.jsonl` 을 통째로
> 읽고 다시 쓰던 것을, 파일의 끝만 읽어 id 를 정하고 한 줄을 붙이게 했습니다. 저장소가 커져도 더하는 비용이 늘지
> 않습니다. 매기는 id 와 파일에 남는 내용은 같습니다 — 긴 줄, 개행 없이 끝난 파일, 쓰다 끊긴 줄, 깨진 줄에서 옛 구현과
> 대조하는 테스트를 더했습니다. 달라지는 곳은 하나입니다: 손으로 고쳐 id 순서가 뒤바뀐 파일에서는 새 id 가 "가장 큰
> id + 1" 이 아니라 "마지막 줄의 id + 1" 입니다. `update`·`delete` 는 그대로입니다. agent-board 는 바뀌지 않습니다.

> **v10.190.10 — `history` 도구의 세션 제목을 언제나 UTF-8 로 읽습니다 (Windows 지원 2단계, 인코딩).** 세션 목록의
> 제목(첫 질문)은 `history.jsonl` 에서 읽는데, 그 파일은 UTF-8 로 쓰면서 읽을 때는 인코딩을 적지 않아 로캘의 인코딩으로
> 읽었습니다. UTF-8 이 아닌 로캘(예: `ko_KR.eucKR`, 한국어 Windows 의 기본)에서는 한글 첫 질문이 `(no query)` 로
> 떨어지거나 깨졌습니다 — 이제 로캘과 무관하게 제목이 그대로 나옵니다. UTF-8 로캘에서는 바뀌는 것이 없습니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.11 — 동작 같음: 우리가 쓰지 않은 글자를 읽는 곳이 `osdep` 의 인코딩 하나를 씁니다 (Windows 지원 2단계,
> 인코딩).** 사용자의 소스(`code_index` 의 전처리·조각)와 다른 프로그램의 출력(`unifdef`·`gh`·스킬의 `` !`cmd` ``·스냅샷의
> `git`·`ps`)을 글자로 읽는 열두 곳이 `osdep.TEXT_ENCODING` 을 넘깁니다. Linux·macOS 의 값은 `None`(정하지 않음 = 로캘의
> 인코딩)이라 바뀌는 것이 없습니다 — Windows 의 값은 3단계에서 정합니다. 우리가 쓴 파일은 언제나 UTF-8 입니다(v10.190.10).
> 가드 테스트가 `osdep` 밖의 인코딩 없는 글자 읽기·쓰기와 `subprocess` 의 `text=` 를 막습니다. 지금 값을 고정하는 테스트를
> 더했습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.12 — 동작 같음: Windows 지원 3단계의 첫 차례 — `osdep` 이 OS 에 따라 구현을 고르고, Windows·macOS CI 를
> 붙였습니다. Windows 에서는 아직 돌지 않습니다.** `agent_cli/osdep/__init__.py` 한 줄이 Windows 면 `windows.py`, 아니면
> 지금의 `posix.py` 를 고릅니다(OS 를 묻는 유일한 자리). Linux·macOS 는 `posix.py` 가 그대로라 바뀌는 것이 없습니다.
> `windows.py` 는 같은 이름 22개를 갖지만 아직 구현이 없어, 부르면 `NotImplementedError` 를 던집니다 — 다음 차례들에서
> 이음매마다 채웁니다. 두 구현의 이름·인자 모양이 같은지 테스트가 지킵니다. CI 에 `windows-latest`(목록 파일
> `tests/windows.txt` 의 테스트만)와 `macos-latest`(유닛 스위트 전체) 작업을 더했습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.13 — Linux·macOS 동작 같음: Windows 의 글자 인코딩·표준 입출력·줄바꿈 (Windows 지원 3단계 3-1, Windows
> 에서는 아직 돌지 않습니다).** Windows 에서는 우리가 쓰지 않은 글자도 UTF-8 로 읽고(`osdep.TEXT_ENCODING`), 모든 명령의
> 시작에서 표준 입출력을 UTF-8 로 맞춥니다(`osdep.utf8_stdio` — POSIX 는 아무것도 하지 않습니다). 글자 모드로 쓰는 곳은 모두
> 줄바꿈을 `\n` 으로 적습니다(`newline="\n"`, 21곳 — 기록·로그·설정과 `edit_file`·`write_file`). Linux·macOS 에서 쓰는
> 바이트는 같습니다. 가드 테스트가 `osdep` 밖의 줄바꿈 없는 글자 쓰기를 막습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.14 — Linux·macOS 동작 같음: Windows 의 파일 잠금·위치 읽기·바꿔 넣기 (Windows 지원 3단계 3-2, Windows 에서는
> 아직 돌지 않습니다).** Windows 의 세션 잠금은 `LockFileEx` 로 파일 내용 밖의 1바이트를 잠급니다 — 거절당한 쪽이 쥔
> 프로세스의 pid 를 읽을 수 있게. 위치 읽기는 위치를 옮겨 읽고 되돌립니다. 임시 파일을 덮어쓰는 일곱 곳(원자 쓰기·그림
> 보관·정보원 목록·스냅샷·코드 색인·업로드 등)은 새 이름 `osdep.replace` 를 거칩니다 — POSIX 는 지금처럼 `os.replace`
> 한 번, Windows 는 같은 파일을 동시에 덮어 `PermissionError`(Access is denied)가 나면 짧게 다시 해 봅니다. 가드 테스트가
> `osdep` 밖의 `os.replace` 를 막습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.15 — Linux·macOS 동작 같음: Windows 에서 명령을 돌리는 셸 (Windows 지원 3단계 3-3, Windows 에서는 아직 다
> 돌지 않습니다).** 명령을 띄우는 일곱 곳(`shell`·백그라운드 작업·`/sh`·훅·모니터·스킬의 명령 주입)이 `osdep.shell_args`
> 한 모양으로 띄웁니다 — Linux·macOS 는 지금 넘기던 값 그대로입니다. Windows 는 Git Bash 를 `AGENT_CLI_BASH` → 표준 설치
> 자리 → PATH 의 `git` 옆 순서로 찾아 `[bash, "-c", 명령]` 으로 띄우고(WSL 의 `bash` 는 쓰지 않습니다), 못 찾으면 모든
> 명령이 시작할 때 한 문장으로 알리고 종료 코드 `2` 로 끝납니다(`--help`·`--version` 은 됩니다). Windows 에서 프로세스
> 묶음을 쓰는 `shell`·백그라운드 작업·훅은 아직 돌지 않습니다(3-7). agent-board 는 바뀌지 않습니다.

> **v10.190.16 — Windows 의 경로 정책 (Windows 지원 3단계 3-4, Windows 에서는 아직 다 돌지 않습니다).** `shell`·`monitor`
> 명령의 경로는 Git Bash 의 뜻으로 풀어 판정합니다 — `/c/Users/…` 는 `C:\Users\…`, `/tmp` 는 `%TEMP%`, 그 밖의 `/…` 는 Git
> 설치 자리 아래(마운트 뿌리는 처음 필요할 때 그 bash 의 `cygpath` 에게 한 번 묻고, 묻지 못하면 번역하지 않아 밖으로 묻습니다).
> 명령 안의 `C:/x` 모양도 판정합니다. 민감 경로 비교는 대소문자와 구분자를 접고, 장치는 Git Bash 의 `/dev/null` 류만입니다.
> 파일 도구의 경로는 Python 이 여는 그대로 풉니다. 민감 경로 사전에 Windows 항목 여섯(자격 증명 관리자·DPAPI 키·gcloud·
> GitHub CLI·PowerShell 히스토리)을 더했습니다 — 목록은 하나라 Linux·macOS 에서는 그 자리에 파일이 있을 때만 맞습니다.
> 그 밖의 Linux·macOS 동작은 같습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.17 — Windows 의 `/…` 경로는 어디서든 Git Bash 의 뜻 (Windows 지원 3단계 3-4b, Windows 에서는 아직 다 돌지
> 않습니다).** 파일 도구의 경로 인자(`read_file`·`edit_file`·`write_file`·`view_image`·`view_video`·`fetch` 의
> `download_to`·`browser` 의 맨 경로·`monitor` 의 `file`·`snapshot`·`code_index`)도 셸과 같이 풉니다 — `write_file("/tmp/x")`
> 뒤 `cat /tmp/x` 가 같은 파일을 봅니다(종전에는 Python 이 작업 폴더 드라이브의 `\tmp\x` 로 읽었습니다). 판정과 여는 자리가
> 같은 경로를 쓰고, 결과에 찍히는 경로는 실제로 연 Windows 경로입니다. 파일 도구의 `/dev/null` 은 NUL 장치입니다.
> 장치인지는 `osdep.is_device` 가 판정합니다 — Windows 는 적힌 글자로만 봅니다(`NUL`·`C:/x/NUL` 은 장치가 아닙니다).
> Linux·macOS 동작은 같습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.18 — Windows 의 터미널 입력 (Windows 지원 3단계 3-5, Windows 에서는 아직 다 돌지 않습니다).** 콘솔
> (cmd·PowerShell·Windows Terminal)에서 런 도중 친 줄을 읽고, 설정 마법사는 프롬프트 전에 친 입력을 버립니다. 콘솔에는
> "한 줄이 다 찼는가" 를 묻는 길이 없어 키가 눌렸는가를 짧게 되풀이해 묻습니다 — 첫 키부터 Enter 까지 그 읽기가
> 걸리는 것이 Linux·macOS 와 다른 점입니다. Git Bash 창(mintty)은 설치 설정에 따라 터미널로 보이지 않을 수 있습니다
> (Windows Terminal 이나 `winpty` 로). Linux·macOS 동작은 같습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.19 — Windows 의 프로세스 묶음 (Windows 지원 3단계 3-7, Windows 에서는 아직 다 돌지 않습니다).** 전경
> `shell`·백그라운드 작업·훅의 명령을 Job Object 로 묶어 Windows 에서도 돌립니다 — 명령이 띄운 자식·손자(`&`·`nohup`
> 으로 남긴 것 포함)까지 함께 끝냅니다. Windows 에는 부드러운 단계가 없어 시간 초과·정지·세션 종료가 곧바로 Job 전체를
> 끝내고(셸 스크립트의 `trap … TERM` 은 돌지 않습니다), `agent-cli` 가 어떻게 끝나든 띄운 명령도 함께 끝납니다. 모델에게
> 보이는 멈추는 법은 Job 에 지금 든 프로세스 전부의 ``taskkill //F //PID …`` 입니다. Linux·macOS 동작은 같습니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.20 — Windows 의 끝내라는 신호 (Windows 지원 3단계 3-6).** Linux·macOS 의 SIGTERM 자리에 Ctrl+Break 가
> 섭니다 — 콘솔에서 누르거나 부모가 `CTRL_BREAK_EVENT` 를 보내면 `run`·`web` 이 같은 정리(작업·모니터·에이전트를
> 거두고 세션 저장)를 돈 뒤 종료 코드 `0xC000013A` 로 끝납니다. 이로써 Windows 에서도 `agent-cli run` 이 뜹니다(종전엔
> 끝내라는 신호의 처리기를 걸다 멈췄습니다). 알려진 차이: 모델 응답의 머리를 기다리는 동안 받으면 최대 약 30초 늦고,
> 창 X·`taskkill /F` 는 정리 없이 끝납니다(띄운 명령은 Job 이 거둡니다). Linux·macOS 동작은 같습니다. agent-board 는
> 바뀌지 않습니다.

> **v10.190.21 — 프리필 중에도 정지가 곧바로 먹습니다 (Linux·macOS·Windows 공통).** 응답 머리는 왔고 첫 토큰을 기다리는
> 동안(프리필) ■·Ctrl+C·SIGTERM·Ctrl+Break 를 받으면, 종전엔 첫 토큰이 올 때까지(서버가 연결을 쥔 채 멈추면 최대 20분)
> 멈추지 않았습니다 — "stopped" 문구는 바로 찍혀도 모델 호출이 계속됐습니다. 이제 연결을 닫기 전에 막힌 소켓 읽기를 먼저
> 풀어(`osdep.unblock_socket_read` — POSIX 는 소켓을 끊고, Windows 는 핸들을 닫음) 곧바로 멈춥니다. 같은 까닭으로 본문이 한 바이트도 오지 않는 흐름의 무진전 재전송(`--stall`)도 그 시각에 끊습니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.22 — Windows 의 웹 방·업로드·지우기, 설치 안내의 따옴표 (Windows 지원 3단계 3-8).** Windows 에서 같은 포트에
> 두 번째 방을 띄우면 Linux·macOS 처럼 바인드가 거절됩니다(종전엔 두 서버가 한 포트를 나눠 가졌습니다). 업로드는 Windows
> 가 파일 이름으로 쓸 수 없는 이름(`<>:"|?*`·제어 글자, 끝의 점·공백, `CON`·`NUL` 같은 장치 이름)을 `invalid filename`
> 으로 거절하고, 📁 의 지우기는 읽기 전용 파일(Git 저장소)이 든 폴더도 지웁니다. 설치 안내(`Install with: pip install …`)는
> 요구사항마다 큰따옴표로 감쌉니다 — cmd.exe 에서도 그대로 붙여 넣을 수 있고, Linux·macOS 의 문구도 이렇게 바뀝니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.23 — Windows 의 이름·경로·스냅샷 (Windows 지원 3단계 3-9a).** ① 파일 도구(`read_file`·`write_file`·
> `edit_file`)는 업로드와 같은 규칙으로 Windows 가 파일 이름으로 쓸 수 없는 조각(`CON`·`NUL`·`AUX`·`COM1`…, `<>:"|?*`, 끝의
> 점·공백)을 한 문장으로 거절합니다 — `CON` 읽기가 콘솔 입력을 기다려 런이 멈추던 것, 쓰기가 화면으로 가 "저장됨" 이 거짓이던
> 것, 맨 `NUL` 이 장치로 가던 것(NUL 장치는 `/dev/null`). 모델이 준 경로를 여는 `view_image`·`view_video`·`fetch` 의
> `download_to`·`monitor` 의 `file` 도 같은 판정·같은 문장으로 열기 전에 거절합니다. ② 멈추는 법 ``taskkill //F //PID …`` 가 봉쇄에 막히지 않습니다
> (`//F` 같은 한 조각짜리 `//이름` 은 스위치, `//서버/공유/…` 는 그대로 밖의 경로). ③ Git Bash 의 `> NUL` 이 만든 `NUL` 파일
> 때문에 스냅샷이 조용히 멈추던 것 — 그 이름은 담지 않고, 📁 의 폴더 지우기는 그 파일이 든 폴더도 지웁니다. ④ Changes 의
> Clear·Undo 와 하위 저장소 기록(git 표준 입력의 줄바꿈). ⑤ 모델·화면에 보이는 상대 경로는 어느 OS 에서나 `/` — Windows 에서
> `snapshot` 이 하위 폴더 파일을 되살립니다. Linux·macOS 의 동작과 글자는 같습니다. agent-board 는 바뀌지 않습니다.

> **v10.190.24 — 다른 프로그램의 출력 풀기·UTF-8 이 아닌 파일의 거절 문장 (Windows 지원 3단계 3-9b).** ① Windows 에서
> 셸 출력(전경 `shell`·작업 로그·셸 훅·`monitor` 의 명령과 파일·`/sh`)을 줄마다 UTF-8 로 먼저 풀고, UTF-8 이 아닌 줄만
> OS 의 OEM 코드 페이지로 풉니다 — `tasklist`·`ipconfig` 같은 Windows 프로그램과 환경 변수 없는 자식 Python 이 내는
> cp949 출력이 `����` 대신 한글로 보입니다(자식의 환경은 바꾸지 않습니다). Linux·macOS 는 그대로입니다. ② 스킬 본문의
> 명령 주입(``!`cmd` ``)은 UTF-8 이 아닌 출력을 오류 한 줄(`[error] … 'utf-8' codec can't decode …`) 대신 같은 규칙으로
> 풉니다 — Linux·macOS 는 대체 문자, Windows 는 코드 페이지. ③ `read_file`·`edit_file` 이 UTF-8 로 못 읽는 파일을 종류별로
> 거절합니다(세 OS 공통) — 앞 8000 바이트에 NUL 이 있으면 `is a binary file.`, 없으면 `is not UTF-8 text (first invalid
> byte on line N). Only UTF-8 files can be read or edited.` 사용자 파일은 UTF-8 만 읽고 고칩니다. agent-board 는 바뀌지
> 않습니다.

> **v10.190.25 — Windows 의 code_index (Windows 지원 3단계 3-9c).** ① 색인이 저장하고 보여 주는 상대 경로가 어느 OS
> 에서나 `/` 입니다 — Windows 에서 `src\a.c` 로 저장돼 `path` 를 `src/a.c` 로 주면 찾지 못하던 것. ② 증분 갱신이 Windows 에서 새 색인을 바꿔
> 넣지 못하던 것(`PermissionError`) — 색인을 연 sqlite 연결은 놓아도 파이썬의 순환 수거 전까지 파일을 쥐어서, 도구가 앞선
> 조회에서 연 연결이 다음 갱신의 바꿔 넣기를 막았습니다. 이제 도구는 색인을 한 자리(`with` 블록)에서만 열고 조회가
> 끝나면 닫으며, 빌더도 옛 색인을 바꿔 넣기 전에 닫습니다. ③ `path` 를 받는 모드(`list`·
> `fetch`·`file`)도 다른 도구와 같은 문장으로 장치 이름(`CON` 등)을 거절합니다. ④ 웹 Changes 패널에서 UTF-8 이 아닌
> 파일의 diff 를 열면 `kr.txt is not UTF-8 text — its changes cannot be shown.` 한 줄입니다(종전 Linux·macOS 는 서버 오류
> 500·화면 "diff failed"; Windows 는 지금도 "git diff failed"). ①~③ 은 Linux·macOS 의 동작과 글자가 같습니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.26 — monitor 의 파일 조건은 글만 지켜본다 (Windows 지원 3단계 3-9d).** `monitor` 의 `file` + `pattern` 이
> 새로 읽은 바이트에 NUL 이 있거나(바이너리) 글로 풀 수 없는 줄이 있으면(Linux·macOS 는 UTF-8 이 아닌 줄, Windows 는 UTF-8 도
> OEM 코드 페이지도 아닌 줄) `monitor: build.log is not UTF-8 text (at byte 120345) — it cannot be watched for a pattern.` 한
> 문장으로 알리고 물러납니다(그 줄 앞의 적중은 함께 실림). 등록 때 꼬리가 이미 그러면 등록을 거절합니다. 종전엔 그런 바이트를
> 대체 문자로 풀어 맞춰, 한글 패턴은 조용히 놓치고 ASCII 패턴은 `�` 가 든 줄로 적중했습니다. 쓰는 쪽이 글자 가운데에서 끊은
> 여러 바이트 글자는 다음 읽기로 넘겨 놓치지 않습니다. Windows 의 cp949 줄은 글로 풀려 한글 패턴이 맞습니다. `copytruncate`
> 로 잘린 로그·UTF-16 로그는 이 조건으로는 끝나며 `command` 조건으로 다시 걸 수 있습니다. `command` 조건은 그대로입니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.27 — code_index 색인을 한 트랜잭션으로 만든다.** 색인을 만들 때 스키마 22문장을 문장마다 따로 확정하던 것을
> 스키마와 행을 한 트랜잭션으로 묶어 빌드 한 번에 한 번만 확정합니다(디스크 동기화 23번 → 1번). 확정 한 번이 Windows
> 러너에서 13 ms 라 빌드마다 0.3초 남짓 줄고, 작은 트리의 빌드는 macOS 에서 5.5 ms → 0.9 ms 입니다. 색인 내용·증분 빌드·
> 바꿔 넣기 규칙은 그대로입니다. agent-board 는 바뀌지 않습니다.

> **v10.190.28 — 경로를 받는 도구는 모두 같은 민감 경로 확인을, Windows 의 `\\` 경로는 정체로도.** ① `monitor` 의
> `file`(등록 때 — 등록 결과가 파일 꼬리의 마지막 맞는 줄을 싣는다)·`code_index` 의 `path`·`snapshot` 의 `path`(`list`
> 는 읽기, `restore` 는 쓰기) 도 `read_file`·`write_file` 과 같은 확인·같은 문장을 지납니다 — 종전엔 묻지 않았습니다.
> 경로 인자를 가진 도구는 모두 그렇다는 것을 시험이 고정합니다. ② Windows 에서 UNC(`\\localhost\C$\…`·NIC IP·
> 컴퓨터 이름)와 `\\?\C:\…` 로 쓴 자격증명 폴더가 이름이 달라 확인을 지나가던 것을, 이름 규칙에 안 걸리는
> `\\` 경로는 정체(볼륨·파일 id)로 비교해 막습니다. 정체를 얻지 못하면 묻습니다. ③ `code_index` 는 사전에 걸리는
> 폴더·파일(홈을 작업 폴더로 열었을 때의 `~/.ssh` 등, 그런 곳을 가리키는 링크·정션)을 색인에 담지 않습니다. ④ Windows
> 의 `browser` 가 `C:\x\r.html`·`C:/x/r.html` 을 로컬 파일로 엽니다(종전엔 `got c scheme` 으로 거절). 셸 명령에서
> 셸이 펼치는 것(중괄호·글롭·변수)으로 숨은 경로는 지금도 판정하지 못합니다. Linux·macOS 에서 바뀌는 것은 ①·③
> 입니다. agent-board 는 바뀌지 않습니다.

> **v10.190.29 — 민감 경로 판정이 사전을 매번 다시 풀지 않는다.** 경로를 받는 도구는 호출마다 민감 경로 판정을 지나는데,
> 그 한 번이 사전 45항목을 매번 실제 경로로 풀어 Windows 6.7 ms·macOS 1.0 ms 였고 `code_index` 는 그 판정을 두 번 더
> 했습니다(Windows lookup 2.3 → 15.3 ms). 이제 풀어 둔 값을 HOME·사전 항목이 있는 폴더들의 수정 시각·항목 자신이 가리키는
> 실제 자리로 지켜, 그대로면 다시 풀지 않습니다(macOS: 판정 1.00 → 0.12 ms, `read_file` 1.08 → 0.21 ms, `code_index`
> lookup 2.74 → 0.94 ms). 판정 결과는 같습니다 — 링크를 만들거나 바꿔 끼우면 다음 판정이 다시 풉니다. 한계 둘(폴더 수정
> 시각을 갱신하지 않는 파일 시스템, 길 중간의 링크를 같은 폴더의 다른 실제 경로로 바꿔 끼우기)은 REFERENCE 에 적었습니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.30 — 셸 명령의 경로를 셸처럼 펼친 뒤 확인한다.** `shell`·`monitor` 명령의 경로 확인이 셸이 실행 전에 펼치는
> 것을 보지 못해 `cat ~/.ssh/{config,id_rsa}`·`cat ~/.ss*/config`·`cat $HOME/.ssh/config`·`cp x ~/{.ssh,y}/z` 가 묻지
> 않고 돌았습니다. 이제 단어 맨 앞의 `~`, `$HOME`·`${HOME}`, 중괄호, 글롭을 bash 의 따옴표 규칙대로 펼친 뒤 경로마다
> 확인합니다. 펼친 경로가 명령 하나에서 256개를 넘거나 글롭 조회가 1초를 넘으면 `the pattern matches too many files to
> check` 로 묻습니다. 셸 단어의 `$` 는 뒤에 변수 이름이 올 때만 변수로 봐서 Windows 의 `//localhost/C$/…` 도 확인을
> 받습니다. 그 밖의 변수·명령 치환·인터프리터 안, here-doc 본문·줄 주석은 지금과 같습니다. Linux·macOS 에서 바뀌는
> 것: 위처럼 중괄호·글롭·`$HOME` 으로 쓴 자격증명 경로(쓰기 포함)를 묻고, 펼친 경로가 작업 폴더 밖이면 쓰기 자리에서
> 밖 확인을 묻습니다(실제 세션 기록 16,219개 명령에서 새로 경로가 잡힌 명령 1개, 새로 민감 사유로 묻는 명령 0개),
> 상한을 넘으면 묻습니다(같은 기록에서 0개). agent-board 는 바뀌지 않습니다.

> **v10.190.31 — Windows 에서 다른 프로그램이 연 파일을 한 문장으로 알린다.** 다른 프로그램이 공유 없이 연 파일을 파일
> 도구로 읽거나 쓰면 `read_file failed: [Errno 13] Permission denied: 'held.txt'` 가 나왔습니다 — 실제로는 공유 위반인데
> 권한 문제처럼 보였습니다. 이제 `read_file: "held.txt" is open in another program and cannot be used until that program
> closes it.` 한 문장입니다(`read_file`·`write_file`·`edit_file`·`view_image`·`view_video`·`fetch` 의 저장·`code_index` 의
> `fetch`). 다른 실패의 문구와 Linux·macOS 의 문구는 그대로입니다. 같은 판에서 📁 서랍의 낱개 파일 지우기가 Git Bash 의
> `> NUL` 이 남긴 진짜 파일 `NUL` 을 지웁니다(종전엔 `WinError 87` 로 남음 — 폴더째 지우기만 되던 것). agent-board 는
> 바뀌지 않습니다.

> **v10.190.32 — 📁 서랍에서 링크는 링크로 지운다.** 작업 폴더 안을 가리키는 링크를 서랍에서 지우면 링크가 아니라
> 가리키는 폴더·파일이 지워지고(응답의 이름도 대상 이름) 링크는 깨진 채 남았습니다. 트리에서는 그런 링크가 보통 폴더·
> 파일과 똑같이 보여 사용자는 링크인 줄 몰랐습니다. 이제 서랍에 보인 그 항목을 지웁니다 — 링크면 링크만 지우고
> 가리키는 곳은 그대로입니다(Windows 의 정션·심볼릭 링크 포함). 밖을 가리키는 링크를 거친 경로는 지금처럼 거절합니다.
> 다운로드·펼치기는 그대로 링크가 가리키는 곳을 따릅니다. Linux·macOS 에서도 바뀌는 동작입니다. agent-board 는
> 바뀌지 않습니다.

> **v10.190.33 — Windows 의 시스템 프롬프트가 Shell 이 Git Bash 임을 말한다.** Windows 에서 `shell` 은 Git Bash 로 명령을
> 돌리는데 시스템 프롬프트의 Shell 줄은 Linux·macOS 와 같아, 모델이 cmd·PowerShell 습관(`\` 경로, `> NUL`, `/F` 스위치)
> 으로 틀리곤 했습니다. Windows 에서만 그 줄이 Git Bash 임과 그 세 가지(`/` 로 쓴 경로, `/dev/null`, `//F`)를 말합니다.
> 근거(Qwen4-35B, 과제 5개 × 8회 × 변형 2): `tasklist` 과제의 실패 호출 22 → 0·턴 43 → 16, 전체 실패 호출 35 → 11·턴
> 157 → 129, `> NUL` 은 양쪽 모두 0회. Linux·macOS 의 줄은 그대로입니다. agent-board 는 바뀌지 않습니다.

> **v10.190.34 — 📁 서랍에서 🔗 항목을 고를 수 있다.** 작업 폴더 밖을 가리키는 링크와 깨진 링크(🔗)는 체크할 수 없어,
> v10.190.32 부터 링크만 지우는 지우기를 서랍에서 쓸 수 없었습니다. 이제 🔗 도 골라 지울 수 있고(링크만 지워짐), 펼치기는
> 지금처럼 안 됩니다. 다운로드에 🔗 가 섞이면 지금처럼 `path outside workspace` 로 거절됩니다. agent-board 는 바뀌지
> 않습니다.

> **v10.190.35 — MCP 서버의 실행 파일이 없을 때 Windows 도 같은 문장.** `.agent-cli/mcp.json` 의 `command` 가 없는
> 프로그램이면 부팅의 `[warn]` 줄과 웹 🔌 칩이 Linux·macOS 에서는 `executable not found: <이름>` 인데 Windows 에서는
> `[WinError 2] 지정된 파일을 찾을 수 없습니다` 처럼 현지어 원문이 그대로 나왔습니다. 이제 세 OS 가 같은 문장입니다
> (`agent-cli mcp` 의 `executable not found on PATH` 는 원래 같았습니다). Linux·macOS 의 문구는 그대로입니다.
> agent-board 는 바뀌지 않습니다.

> **v10.190.36 — Windows 에서 `agent-cli --help` 를 파이프·파일로 받아도 끝까지 나온다.** 한국어 Windows(cp949)에서
> 맨 위 `--help` 의 출력을 파이프나 `> 파일` 로 받으면 `—` 에서 `UnicodeEncodeError` 로 끊기고 종료 코드 1 이었습니다
> (`PYTHONUTF8` 를 켠 환경과 `run --help` 처럼 하위 명령의 도움말은 됐습니다). 이제 프로그램이 시작하자마자 —
> 어떤 명령·도움말·사용법 오류보다 먼저 — 표준 입출력을 UTF-8 로 맞춥니다. 콘솔 스크립트의 진입점이
> `agent_cli.main:main` 으로 바뀌어, 이미 설치한 환경은 다시 설치하면 새 진입점을 씁니다. Linux·macOS 는 그대로입니다.
> agent-board 는 바뀌지 않습니다.

> **v10.191.0 — 탭을 여러 개 열어도 화면이 멈추지 않고, 끊겼다 붙어도 대화가 겹쳐 그려지지 않는다.** 브라우저는 HTTP/1.1
> 에서 한 주소에 6개까지만 연결하는데 탭마다 스트림 하나를 잡아, 같은 방을(agent-board 를 거치면 보드와 모든 방의 합으로)
> 6탭 열면 전송·승인·새 페이지가 오류 없이 모두 멈췄습니다. 이제 탭이 열리면 같은 주소의 다른 탭에 알리고, 그때 숨어 있던
> 탭은 스트림을 닫았다가 다시 보일 때 화면을 새로 그립니다. 탭 하나만 쓰면 달라지는 것이 없습니다. 스트림이 끊겼다 붙을
> 때도 화면을 새로 그립니다(종전엔 기록 한 벌이 지금 화면 뒤에 더 그려졌습니다). 새로 그릴 때 쓰던 글은 자리와 함께
> 남습니다 — 입력창은 쓰던 채널로, ❓ 트레이의 답은 그 질문·확인으로. 포커스·커서·첨부(📎)·열어 둔 서랍·읽던 위치는 남지
> 않습니다. 보이는 창을 6개 이상 나란히 띄우면 여전히 멈출 수 있습니다. agent-board 는 v1.62.0 이 짝입니다(이 버전을
> 먼저 올리세요).

> **v10.191.1 — `code_index` 가 홈 전체를 색인하지 않고, 링크인 폴더로 들어가지 않는다.** ① 색인의 시작 폴더는 위로
> 올라가며 `.agent-cli/` 가 있는 첫 폴더인데, 홈의 전역 설정 폴더 `~/.agent-cli/` 도 그 표시로 읽혀 홈 아래
> `.agent-cli/` 없는 폴더에서 홈 전체가 색인 대상이 됐습니다. 이제 그 폴더는 표시로 치지 않습니다 — 그런 자리에서는
> 작업 폴더가 시작 폴더입니다(세 OS 모두 바뀜; 홈에서 직접 열면 종전처럼 홈). ② Windows 에서 정션·마운트 지점인 폴더로
> 들어가지 않습니다. 종전엔 자기 자신을 가리키는 `AppData\Local\Application Data` 로 끝없이 내려가다 `[WinError 3]` 로
> 실패했습니다. Linux·macOS 는 본디 심볼릭 링크 폴더로 들어가지 않았고 그대로입니다. agent-board 는 바뀌지 않습니다.

> **v10.191.2 — Windows 에서 깨진 색인 파일을 스스로 다시 만든다.** `.agent-cli/code_index.db` 가 0바이트이거나 SQLite
> 파일이 아니거나 `meta` 표가 없으면, 빌더가 그 파일을 연 채 새 색인을 바꿔 넣으려 해 Windows 에서는 손으로 지울 때까지
> `code_index` 가 `[WinError 5]` 로 실패했습니다. 이제 연 색인은 언제나 바꿔 넣기 전에 닫습니다. Linux·macOS 의 동작은
> 그대로입니다. 시험: 임시 폴더의 위쪽에 `.agent-cli/` 가 있으면 시작하지 않습니다 — `PYTEST_DEBUG_TEMPROOT` 로 옮기세요
> (docs/REFERENCE.md "테스트"). agent-board 는 바뀌지 않습니다.

> **v10.192.0 — 방 탭을 오가도 화면을 새로 그리지 않는다.** v10.191.0 은 탭이 하나 열릴 때마다 숨어 있던 방 탭이 모두
> 스트림을 놓아, 방 둘을 오가기만 해도 볼 때마다 화면을 새로 그렸습니다. 이제 한 주소의 방 스트림이 4개를 넘을 때만, 넘는
> 만큼, 숨어 있는 탭 가운데 마지막으로 본 때가 가장 오래된 것부터 놓습니다. 붙어 있는 탭은 숨었다 보여도 그대로이고, 놓은
> 탭은 종전처럼 다시 보일 때 새로 그립니다(쓰던 글은 남습니다). 브라우저가 얼리는 탭은 얼기 전에 스스로 놓습니다. 보이는
> 창을 6개 이상 나란히 띄우면 여전히 멈출 수 있습니다. 새 규칙은 이 버전의 방끼리만 통합니다 — 종전 버전으로 떠 있는 방은
> 다시 띄워야 합니다. agent-board 는 바뀌지 않습니다.

> **v10.193.0 — 문법이 없는 방언에서 문법 노브가 켜져 있다고 말하지 않는다.** `native_fc` 는 호출을 서버가 파싱해 디코딩
> 문법을 싣지 않는데, 모델에 `supports_grammar: true` 가 기록돼 있으면 📐 칩·`status.json`·`/api/health` 가 켜져 있다고 했고
> 값을 고르는 칸도 열려 있었습니다. 이제 셋 다 꺼짐이고 칩은 `this dialect has no decoding grammar — the server parses tool
> calls` 로 잠깁니다. 모델에 보내는 요청은 그대로입니다(종전에도 문법은 실리지 않았습니다). 텍스트 방언은 바뀌지 않습니다.
> 보드가 읽을 `agent_cli.dialects.has_grammar(name)` 이 생겼습니다.

> **v10.194.0 — 범위 밖의 노브 값은 잘라 맞추지 않고 거절한다.** `--temperature 3` 은 말없이 2 가 되었습니다. 이제 `must be
> between 0 and 2; got '3'` 으로 거절하고 값은 그대로입니다. 플래그·환경 변수는 종료 코드 2, 화면의 칩은 그 문장을 보입니다
> (`temperature`·`top_p`·`compaction_ratio`·`stall`·`stall_attempts`). **범위 밖 값을 넘기던 스크립트는 이제 멈춥니다.**
> `agent-cli knobs --json` 의 모든 행에 `min`·`max`·`off` 가 생겼습니다. 그 밖에: 서버가 키를 거절하면 방언이 아니라 그
> 원인을 말하고, 모델 목록을 못 읽었다는 경고가 `web` 기동 기록에도 남습니다. 멈추는 중인 에이전트의 `resume` 은 아직 멈추는
> 중이라고 거절하고, 그런 에이전트는 `max_agents` 에 세지 않습니다. ✕ 로 지운 일회용 에이전트는 다시 연 세션에서 창을 채우지
> 않습니다. 매체 파일은 가진 것이 그대로면 304 로 답합니다. 작업 폴더 서랍은 폴더 크기와 루트의 총 크기를 보이지 않습니다.

> **v10.195.0 — 에이전트가 사람에게 묻지 않게 하는 노브 `ask`.** `--no-ask`(환경 변수 `AGENT_CLI_ASK=0`, 웹 🙋 칩)면 `ask` 도구가
> main·상주·일회용 에이전트·스킬 어디에도 붙지 않습니다. 그래도 부르면 `ask refused — questions are switched off for this
> session. …` 로 거절합니다. 시스템 프롬프트에는 물을 수 없으니 그럴듯한 기본값을 골라 일하고 가정을 결과에 적으라는 절
> (`## No questions to the person`)이 실립니다. 에이전트끼리의 `message`·`reply` 는 그대로이고, 기본은 켜짐입니다. 세션 중에
> 끄면 거절은 바로, 도구가 빠지고 그 절이 실리는 것은 다음 런부터입니다. 함께 바뀐 것: `ask` 가 없는 프로파일(내장은
> `orchestrator`)의 상주 에이전트에게 `ask` 를 쓰라고 하던 문장이 빠집니다. **보드는 agent-cli 를 올린 뒤 다시 시작해야 이
> 노브를 압니다.**

> **v10.196.0 — 본 대화 밖의 모델 호출이 한 길로 간다.** 압축 요약·매체 설명·✨ 지시문 초안이 같은 함수
> (`providers/side_call`)로 모델을 부릅니다. 압축 요약과 매체 설명이 보내는 요청은 바이트까지 그대로입니다. 바뀌는 것은 ✨ 지시문
> 초안입니다: 스트리밍으로 받고(게이트웨이의 504 를 피합니다), 세션의 🎲 샘플링과 ⏳ 무진전 설정을 따르며, 도중에 끊기면 잘린
> 초안 대신 사유를 보입니다. 초안을 만드는 동안 30초 넘게 토큰이 없으면 대화 화면에 `Waiting for a response …` 줄이 섭니다. 압축
> 요약의 실패 사유는 `summary stream ended abnormally (…)` 에서 `stream ended abnormally (…)` 로 바뀌었습니다.

> **v10.197.0 — 도구를 골라 끈다.** `--tools-off ask,agent`(환경 변수 `AGENT_CLI_TOOLS_OFF`, 웹 🧰 칩)로 이 세션에서 끌 도구를
> 적습니다. main·상주·일회용 에이전트·스킬이 같은 목록을 따릅니다. 꺼진 도구는 모델에게 보이지 않고, 시스템 프롬프트의
> `## Tools switched off` 절이 빠진 도구와 대신 할 일을 알리고, 그래도 부르면 까닭과 함께 거절합니다. 세션 중에 바꾸면 거절은
> 바로, 도구 목록과 절은 다음 런부터입니다. `complete`·`reply`·`message`·`wait`·`tool_help` 는 끌 수 없고, 모르는 이름은
> 거절합니다. `mcp__` 로 시작하는 이름은 받고, 연결된 서버에 없으면 기동 때 한 줄로 알립니다. 끄는 것은 권한의 벽이 아닙니다 —
> `shell` 이 켜져 있으면 명령으로 파일을 고칠 수 있습니다. **v10.195.0 의 `--ask`/`--no-ask`·`AGENT_CLI_ASK`·🙋 칩은 없어졌습니다.**
> `--no-ask` 는 `--tools-off ask` 로 바꾸세요. 옛 플래그는 모르는 옵션으로 멈추고, 옛 환경 변수는 말없이 무시됩니다. `agent-cli
> knobs --json` 의 모든 행에 `choice_groups` 가 생겼고, `kind` 에 `list` 가 더해졌습니다. **agent-board 도 이 노브를 아는 버전으로
> 함께 올리고 다시 시작하세요.** 함께 고친 것: 도구 목록에 `edit_file` 이 없는 프로파일의 에이전트가 같은 파일의 `edit_file` 을 한
> 응답에 둘 이상 부르면 적용되었습니다. 이제 하나를 부를 때처럼 모르는 도구라고 거절합니다.

> **v10.198.0 — 코드에 대해 알게 된 것을 쌓는 wiki.** `--wiki <이름>`(환경 변수 `AGENT_CLI_WIKI`, 웹 📚 칩)으로 세션이
> `~/.agent-cli/wikis/<이름>/` 를 씁니다. 시스템 프롬프트의 `## Wiki` 절이 문서의 목차를 싣고, 새 도구 `wiki_note` 가 뒤에 올 일을
> 위한 메모를 남깁니다(main·에이전트·스킬). `agent-cli wiki tidy <이름>` 이 쌓인 메모를 하나씩 문서에 녹입니다 — 사본에서 돌고, 검사를
> 통과한 문서만 옮기고, 못 하면 그 메모에서 멈춥니다. 정리에 쓸 서버·모델은 그 wiki 의 `wiki.json` 이나 명령의 플래그로
> 정합니다. `agent-cli wiki list` 는 wiki 마다 문서·메모 수와 마지막 정리를 보입니다. 환경 변수
> `AGENT_CLI_WIKI_BUNDLE`(보드가 흐름의 방에 줍니다)이 있으면 메모를 따로 모아 두었다가, 사람의 결정(`decisions.md`)이 생긴 뒤 함께
> 정리합니다. `agent-cli knobs --json` 의 모든 행에 `pattern` 이 생겼습니다. 이름을 주지 않은 세션의 프롬프트와 도구 목록은 v10.197.0 과 같습니다.

> **v10.198.1 — 빈 wiki 의 첫 정리가 실패하던 것을 고칩니다.** 아직 목차가 없는 wiki 에서 `agent-cli wiki tidy` 가 `index.md has no
> line for …` 로 멈췄습니다. 모델이 목차의 줄을 하이픈 없이 썼기 때문입니다. 이제 지시문이 줄의 모양을 분명히 말합니다. 멈춘 정리의
> 메모는 남아 있으므로 올린 뒤 다시 정리하면 됩니다.

> **v10.198.2 — 대화 옆에서 도는 LLM 호출의 프롬프트를 한 목록에 모읍니다.** 압축 요약, 그림·영상 설명, 지시사항 편집기의 ✨ 가
> 보내는 글이 `python -m agent_cli.prompts.inventory` 에 나옵니다. 모델이 읽는 글과 동작은 v10.198.1 과 같습니다.

> **v10.198.3 — 대화 옆에서 도는 LLM 호출의 프롬프트를 표기 규칙에 맞춥니다.** 지시사항 편집기의 ✨, 압축 요약(전사 모양), 감사자의
> 글에서 대문자로 힘준 낱말과 호출 모양을 보통 문장으로 바꿨습니다. 규칙의 뜻과 쓰는 법은 v10.198.2 와 같습니다.

> **v10.199.0 — wiki 의 문서에 이력이 남습니다.** wiki 폴더가 git 저장소가 되고, `agent-cli wiki tidy` 가 문서를 바꾼 메모마다 커밋
> 하나를 남깁니다. 틀린 정리는 그 커밋을 `git revert` 해 되돌립니다. 문서를 직접 썼으면 `agent-cli wiki commit <이름> --message "…"` 으로
> 커밋합니다. git 이 없는 컴퓨터에서는 이력만 없습니다. 문서를 쓰라는 과제를 받은 세션은 이제 wiki 의 문서를 직접 고칠 수 있습니다.

> **v10.200.0 — wiki 의 문서가 링크로 이어지고, 어긋난 곳을 명령으로 찾습니다.** `agent-cli wiki tidy` 가 문서끼리 마크다운 링크
> (`[잠금 순서](lock-order.md)`)로 잇습니다. 정리로 깨진 링크가 새로 생기면 모델에게 한 번 되묻고, 그래도 남으면 그 메모를 반영하지
> 않습니다. 새 명령 `agent-cli wiki check <이름>` 은 모델 없이 고칠 것(상한을 넘은 목차, 목차와 문서의 어긋남, 하위 폴더의 문서, 깨진
> 링크, 빈 문서)과 참고(다른 문서가 가리키지 않는 문서)를 찍습니다. `--json` 을 받고, 고칠 것이 있으면 종료 코드 1 입니다. 세션이 읽는
> 목차의 상한은 4,000자에서 12,000자가 됩니다.
> 실측 (Qwen4): 같은 위키(문서 5개)와 같은 메모 넷으로 정리를 세 번 돌렸다. 링크는 17개, 5개, 18개가 생겼고, 없는 문서를 가리킨 링크와
> 자기 문서를 가리킨 링크는 없었으며, 링크의 글에 파일 이름을 쓴 것도 없었다. 되묻기는 한 번도 나오지 않았다. 모델이 문서를 읽다가
> 링크를 따라가는지는 재지 않았다.

> **v10.201.0 — wiki 의 문서에 든 mermaid 그림이 그려지는지 검사합니다.** `agent-cli wiki check` 가 문서의 `mermaid` 코드 블록마다 mermaid
> 13.0.0 이 그릴 수 있는 글인지 보고, 그릴 수 없으면 문서의 줄 번호와 이유를 찍습니다. 보는 종류는 flowchart·sequenceDiagram·stateDiagram
> 이고, 다른 종류의 그림은 검사하지 않았다고 참고에 적습니다. `agent-cli wiki tidy` 는 이번 정리로 그릴 수 없는 그림이 새로 생기면 모델에게 한 번
> 되묻고, 그래도 남으면 그 메모를 반영하지 않습니다. 열고 닫지 않은 코드 블록도 같은 규칙으로 찾습니다. 목록과 인용문 안의 블록도 봅니다. mermaid 의 문법을 Python 으로 옮겨 넣었으므로 Node 나 브라우저는 필요 없습니다.
> 실측: 진짜 mermaid 13.0.0 의 판정을 기록한 예문 6,282건에서 검사기의 판정이 모두 같았습니다. 구현과 따로 쓴 씨앗 그림과 Qwen4 가 실제로 쓴
> 그림을 변이시킨 129,693건에서도 어긋난 판정과 죽은 글이 없었습니다. 재지 않은 것: 세 종류 밖의 그림, mermaid 의 다른 버전, 정리에서 모델이 되묻기를 받고 그림을 고치는지.

> **v9.0.0 이후 이 파일은 갱신되지 않습니다.** 릴리스 노트는 GitHub Release
> 본문(`gh release view vX.Y.Z`)이 단일 소스이고, 그 재료는 커밋 메시지입니다.
> 아래 8.x 기록은 그대로 보존합니다 — 되살리려면 v9.0.0~ 를 소급해 채워야
> 하는데, 그 전까지는 "9.x 에 변경이 없었다"고 읽히는 편이 더 나쁩니다.

## [8.59.0] - 2026-09-12

### Changed — 간결한 reasoning 지시 (출력 18~92% 감소)

`TASK_GUIDELINES` 에 한 줄 추가: "Reason in short, plain sentences — one point
per sentence, active voice, no repetition. State the plan, then act."

실측 경위: ASD-STE100(항공우주 Simplified Technical English) 원문 지시로
파일럿한 결과 순수 추론에서 −30%, 실전(thinking OFF 기준)에서 −22~63% 의 출력
절감. 다만 규격명·전문용어("approved simple words", "noun clusters")는 모델마다
인지 편차가 크고 그 자체가 오버헤드라, **효과의 본질(단문·능동태·한 문장 한
요점·비반복)만 평이한 문장으로 일반화**해 A/B 재측정:

| task | base | 이 문구 | Δ | (참고) STE 원문 |
|---|---|---|---|---|
| gcode-to-text | 30,748 | 2,707 | **-92%** | 9,226 |
| large-scale-text-editing | 8,219 | 6,774 | -18% | 5,797 |
| regex-log | 8,249 (0.0) | 6,047 (**1.0**) | -27% | 15,618 |

일반화 문구가 **STE 원문보다 낫거나 비슷**했고(규격명보다 직접 행동 지시가 잘
먹힘), 품질 저하 신호는 없었다(regex 는 오히려 성공). 기존 "작은 검증 스텝
선호"(v8.51.0) 와 같은 결의 습관이라 그 옆에 둔다. 측정은 모두 thinking OFF
(v8.58.0 `AGENT_CLI_THINKING=off`) 기준 — 두 레버는 다른 대상을 압축한다.

## [8.58.0] - 2026-09-12

### Added — headless thinking 제어 (env)

thinking 제어가 web UI(🧠 노브)에만 있고 `agent-cli run`(비대화형·harbor 벤치
경로)엔 없어, headless 에서 thinking 을 끌 수단이 전무했다(`supports_thinking:false`
로 우회하면 파라미터를 아예 안 보내 모델 기본값=Qwen ON 으로 돌던 함정).

- `default_thinking_override()`: 부팅 시 env `AGENT_CLI_THINKING`(off/on) +
  `AGENT_CLI_REASONING_EFFORT`(low/medium/high/off) 로 `ctx.thinking_override`
  초기값을 구성 — web 의 런타임 `set_thinking_override` 와 동일 dict 형태.
  run/web 공통 `_build_context` → `ContextManager.__init__` 에서 적용되므로 두
  경로 모두 자동. harbor 는 `--ae AGENT_CLI_THINKING=off` 로 주입(모든 exec 에
  오버레이) — 어댑터 수정 불필요.
- **주의**: `supports_thinking=False` 모델에선 `resolve_thinking_policy` 가
  이 override 를 무시한다(thinking 미지원 모델에 파라미터를 안 보내는 게이트).
  실제로 off 를 보내려면 모델이 `supports_thinking=True` 여야 한다.

## [8.57.4] - 2026-09-04

### Fixed — 노브 칩 팝업이 왼쪽 칩에서 잘리던 문제

`.knob-pop` 이 항상 버튼 오른쪽 끝 기준 왼쪽으로 펼쳐져(`right:0`), 헤더 왼쪽의
칩(🗜️ 등)은 팝업이 화면 왼쪽 밖으로 나가 잘렸다. 기본을 **오른쪽으로 펼침**
(`left:0`)으로 바꾸고, 열 때 뷰포트 오른쪽을 넘으면 `.align-right` 로 왼쪽 펼침으로
뒤집는다 — 칩 위치와 무관하게 팝업이 항상 화면 안.

## [8.57.3] - 2026-09-04

### Changed — 콘텐츠 최소 폭 360px

`body { min-width: 360px }` — 창이 그보다 좁아지면 헤더를 무한정 접는 대신
가로 스크롤로 처리한다(병리적으로 좁은 폭의 찌그러짐만 방지; 360px 이상은
기존 flex-wrap 줄바꿈 그대로). 브라우저 창 자체를 강제로 못 줄이게 하는
것은 스크립트로 불가하므로(브라우저 정책) 콘텐츠 하한 방식.

## [8.57.2] - 2026-09-04

### Fixed — 헤더 우측 그룹이 좁은 창에서 잘리던 문제

`#theme-wrap { margin-left: auto }` 가 `flex-wrap` 헤더에서 우측 그룹(⚡ 확인 없이
실행·🔗·viewers·✎·●)의 줄바꿈을 헝클어(각 줄의 남는 공간을 auto 마진이 먹어) 잘려
보였다. `header` 에 `flex-wrap: wrap` 을 명시하고, 좁은 창(≤900px)에선 `margin-left`
auto 를 해제해 순수 좌→우 자연 줄바꿈으로 — 380~1300px 전 구간에서 화면 밖으로
나가는 요소 0(실브라우저 검증). 넓은 창의 우측 정렬은 그대로.

## [8.57.1] - 2026-09-04

### Changed — 웹 헤더 개편: 토큰 상세 상시 노출 · 노브별 값-배지 칩 · 보따리 오버플로

세션 상태(토큰)와 제어(노브)가 한 팝오버에 섞여 있어 러너웨이 가시화(💭)가 팝오버 뒤에
숨던 문제를 정리. "상태는 헤더, 제어는 노브 칩" 으로 재편.

- **토큰 상세 헤더 상시 노출**: 구 ctx 게이지 칩·팝오버 폐기. `#token-usage` 가 헤더에
  직접 뜨고, `#tok-think` 세그먼트에 thinking_tick(💭)이 실시간 부착 — 사고 러너웨이가
  헤더에서 바로 보인다. `↑`(턴 입력)은 ctx 분자와 동일 값이라 제거(↓·Σ↓·💭 만).
- **노브별 값-배지 칩**: Compact(🗜️ 80%) · Agents(👥 10) · Stall(⏳ 10m) · 사고(🧠 auto)
  가 각자 현재 값을 배지로 단 칩이 되어, 클릭하면 그 노브만의 팝업이 열린다(한 번에 하나,
  바깥 클릭·Escape 로 닫힘). reasoning 아이콘은 💭(사고 카운터) 충돌 회피로 🧠.
- **좁은 창 = 자동 줄바꿈**: 헤더가 `flex-wrap` 이라 폭이 부족하면 둘째 줄로 접혀 모든
  칩·아이콘이 계속 보인다(숨김·수납 없음). 초기 구현의 보따리(오버플로 수납)는 레이아웃
  판정이 취약해 제거하고 브라우저 기본 줄바꿈에 맡겼다(v8.57.1).
- 기존 입력 id(compaction-range·maxagents-input·stall-input·think-enable/effort·token-usage)
  전부 보존 → 각 노브 IIFE·엔드포인트 배선 무변경. 실브라우저 회귀 테스트(칩 팝업 토글·
  보따리 수납/복원·토큰바 상시 노출) 추가.

## [8.56.0] - 2026-09-02

### Added — 사고(thinking) 스트림 가시화 (P5)

벤치 오진의 직접 원인 수리: 모델이 content 없이 사고만 수 분 생성하는
러너웨이(35B 실측 631s/46K 토큰)가 **완전 무음**이었다 — 사고 델타는
``on_chunk``(본문)를 타지 않아 스피너·로그·웹 어디에도 흔적이 없었고,
그래서 서버 hang 과 구별할 수 없었다.

- 새 렌더 채널 ``thinking_chunk`` (기본 no-op — 커스텀 렌더러 필수 9개
  계약 불변): CLI 는 스트리밍 마르퀴에 ``(思 4.2K)`` 카운터, 웹은
  ``thinking_tick`` 이벤트(0.5s 스로틀)로 상단 토큰바에 ``· 思 4.2K``
  부착(턴 경계에서 자연 소멸). transcript/본문 카드는 오염하지 않는다.
- 배관: ``run_sse_stream(on_thinking=)`` → provider → loop 의 스피너 정지
  포함 — 사고만 이어져도 "생성 중"임이 보인다.

## [8.55.0] - 2026-09-02

### Fixed — 서버 hang 시 재접속이 발화하지 않던 문제 (P3) + CallSettings

Harbor 벤치에서 2회 실측: omlx 가 생성을 멈춘 채 keep-alive 프레임(빈 delta 의
정규 chat chunk)만 보내는 hang 에서, 유휴 감지기가 **아무 줄이나 수신하면**
타이머를 리셋해 "무토큰 10분 → 재접속"이 영원히 발화하지 않았다(각 14~15분
손실 + 태스크 0점).

- **유휴 = "마지막 진전 이후"** (`ProgressClock`): `run_sse_stream` 이 실제
  내용 있는 이벤트(content/thinking/usage/종결)에서만 시계를 되감고, keep-alive·
  SSE 주석·공백 framing 은 진전이 아니다. keep-alive 폭주로 수신 루프가 바쁠
  때도 검사가 굶지 않게 수신 경로에서도 판정한다. 발화 시 기존
  StreamIdleTimeout → 동일 요청 재전송(≤3회) 경로 그대로.
- **한도는 사용자 값** (첫 토큰 전후 공통, 기본 10분): web ctx 팝오버의 새
  "Stall" 입력(분; 0=끔) — Compact 슬라이더·Agents 상한과 같은 자리, 같은
  패턴(GET/POST `/api/stream-idle` + sticky 동기화 + 서브에이전트 spawn 시점
  상속). 부팅 기본은 env `AGENT_CLI_STREAM_IDLE_TIMEOUT_S`.
- **`CallSettings`** (providers/base): provider 경계를 여행하는 세션-런타임
  노브의 단일 컨테이너 — thinking 오버라이드(구 `request_overrides` 대체),
  무진전 한도, 요청-시 클램프 `max_output_tokens`(v8.53.0 의
  capabilities-replace 대체 — capabilities 는 순수 모델 서술로 복귀). 새
  노브는 필드 추가만으로 배선 완료.

## [8.54.0] - 2026-09-01

### Added — Prompt Inspector 에 매턴 꼬리 섹션

Task Guidelines(v8.52.x)와 세션 상태(v8.46.0)는 마지막 user 메시지 본문 끝에
실리는데, 인스펙터는 메시지를 통째로 섹션화해서 이 꼬리가 `[user] Observation…`
안에 묻혀 있었다 ("가이드라인이 어디 갔지?").

- `_split_tail`: 마지막 동적 메시지에서 꼬리를 분리해 `Standing Rules (per-turn
  tail)` / `Session State (per-turn tail)` **kind="tail"** 섹션으로 목록 맨 끝에
  (실제 요청 위치와 동형). 대화 섹션에서는 제거돼 중복 표시 없음.
- 프론트: tail 전용 그룹 헤더("appended to the LAST message every turn — not
  system prompt") + 좌측 색상. 이름에 "system" 을 쓰지 않는 것은 의도 —
  프로바이더 관점에서 이 텍스트는 system 이 아니라 user 메시지 본문이다.
- fetch-on-open 이라 항상 호출 시점 최신 값 — 스테일/유령 섹션 문제 없음.

## [8.53.0] - 2026-09-01

### Changed — 압축 임계값을 "전체 창 × ratio(총입력 기준)" 로

사용자 보고: compaction_ratio 0.8 인데 262K 창에서 ~110K(42%) 에 압축이 발화.
원인은 예산 수식이 ``(창 − system − 상태 − **max_output**) × ratio`` 로
모델의 max_output_tokens(등록값 131K = 창의 절반)를 매턴 선제 예약했기 때문.

- **새 수식**: ``총입력(system+대화+세션상태) ≤ 창 × compaction_ratio`` —
  설정 80% = 화면 ctx 80% 에서 발화(설정값=관측값). max_output 예약 제거.
- **짝 변경**: 요청 max_tokens 를 ``min(등록값, 창 − prompt실측 − 여유)`` 로
  클램프(하한 1024). omlx 는 자체 클램프라 no-op; 엄격 OpenAI 호환 서버의
  "매턴 400 → flow 2" 낭비 루프만 막는다. 출력이 잘리면 기존 length 가드가,
  거대 입력이 창을 넘으면 기존 flow 1(호출 전 압축)/flow 2(400 반응)가 그대로
  처리 — 새 메커니즘 없음.

## [8.52.1] - 2026-08-31

### Fixed — 꼬리 가이드라인이 "면책 헤더" 아래라 무시되던 문제

v8.52.0 검증 런(db-wal-recovery)에서 꼬리로 옮긴 Task Guidelines 를 모델이 그대로
무시했습니다(백업 없이 DB 를 열어 WAL 4번째 소실). 원인은 위치가 아니라 **프레이밍**:
가이드라인이 `── session state (context only — not part of the conversation) ──`
헤더 아래 들어가면서, 그 자기-면책 문구가 규칙까지 "무시해도 되는 메타데이터"로
만들었습니다. 태스크 본문에 "hard rules" 로 박았던 대조 실험은 1/1 준수.

- 가이드라인을 상태 블록에서 분리 — 자기 헤더 `── standing rules (always in
  effect) ──` 아래, 상태 블록 **앞**에 렌더. 규칙은 상태가 아니다.

## [8.52.0] - 2026-08-31

### Changed — Task Guidelines 전체를 세션-상태 꼬리 블록으로

v8.51.0 이 벤치 실측 원칙 2개를 시스템 프롬프트 `TASK_GUIDELINES` 에 넣었지만, 클린
재측정에서 35B-A3B 는 이를 **그대로 무시**했습니다(백업 없이 DB 를 열어 WAL 3번째
소실). 같은 문장이 태스크 메시지 꼬리에 있던 실험에서는 3/3 준수 — 이 모델급에서
행동 규칙이 실제로 먹히는 위치는 Primacy(시스템 프롬프트 앞)가 아니라 **최신성
(마지막 메시지 꼬리)** 입니다.

일부만 옮기면 "어떤 규칙은 어디, 어떤 규칙은 어디"의 관리 분열이 생기므로(사용자
결정), **섹션 전체를 이동**합니다:

- `build_session_state(guidelines=)` — v8.46.0 세션-상태 블록(마지막 user 메시지
  본문 append, `── session state ──` 헤더, history.jsonl 미영속)에 `TASK_GUIDELINES`
  전문이 실린다. 상수는 `system_prompt.py` 에 단일 소스로 유지 — 렌더 위치만 변경.
- 시스템 프롬프트에서 `Task Guidelines` 섹션 제거. 비용: 매턴 ~0.4K 토큰 재프리필
  (꼬리는 KV 비캐시 구간이라 추가 캐시 손실 없음), 요청당 컨텍스트 총량 불변.
- 압축 경고(`COMPACTION_WARN_RATIO`)는 계속 블록 마지막 — 가장 급한 신호가 최후미.

## [8.51.0] - 2026-08-31

### Changed — 벤치에서 재현된 실패 2건을 시스템 프롬프트 일반 원칙으로

Harbor(tb21-file-recovery) 벤치에서 두 실패 모드가 재실행에서도 그대로 재현됐습니다
(2/2): ① `db-wal-recovery` — 백업 없이 `sqlite3.connect` 로 원본을 여는 순간 corrupt
WAL 이 소비돼 복구 대상 자체가 소실, ② `large-scale-text-editing` — 턴당 6~16K 토큰의
심사숙고로 시간 예산 소진. 처음엔 벤치 프롬프트 템플릿에 규칙을 넣어 확인했으나, 태스크
유래 힌트를 벤치 템플릿에 두는 것은 오버피팅(측정 대상 오염)이라 **일반 원칙만
제품 시스템 프롬프트로 흡수**하고 벤치 템플릿에서는 제거했습니다.

- `TASK_GUIDELINES` 에 2줄 추가: 입력 파일을 변경/소비할 수 있는 명령(DB 열기·입력
  위에서 프로그램 실행·in-place 편집) 전에 원본을 복사해 둘 것 / 긴 심사숙고 대신
  "작은 명령 → 실제 출력 확인 → 조정" 의 짧은 검증 스텝을 선호할 것.
- 힌트 포함 템플릿으로의 진단 실행에서 두 태스크 모두 즉시 성공(각 2연패 → 1.0) —
  원칙의 효력은 확인됨. 공정 점수는 제거 후 재측정.

## [8.50.0] - 2026-08-30

### Added — `AGENT_CLI_SESSIONS_DIR`: 세션 루트를 작업 트리 밖으로

세션(`history.jsonl`·`turns.jsonl`·`memory.jsonl`·`web.json`…)은 항상 작업 디렉토리의
`.agent-cli/sessions/` 에 떨어졌고, 그 경로가 세 모듈(`context/session`·`tools/context`·
`main` 의 web 인스턴스 파일)에 각자 손으로 조립돼 있었습니다. 대화형 사용엔 맞는 기본값이지만
**작업 트리를 건드리면 안 되는 곳**이 있습니다 — `--result-file` 로 돌리는 헤드리스/CI
자동화, 읽기 전용·공유 체크아웃, 그리고 채점 대상 워크스페이스에 잡음을 남기면 안 되는 벤치
컨테이너(Harbor/SWE-bench — 종전 SWE-bench 하니스는 `.git/info/exclude` 로 우회했는데 git
없는 태스크엔 통하지 않습니다).

- `paths.sessions_dir()` — 세션 루트의 단일 소스. `AGENT_CLI_SESSIONS_DIR` 가 있으면 그
  경로(`~` 확장), 없으면 **종전과 동일한** cwd 상대 `.agent-cli/sessions`(상대경로를 유지해
  기록·표시되는 경로 형태가 바뀌지 않음). `run`·`web`·`sessions`·`--resume`·`read_context`
  가 모두 이 루트를 봅니다.
- 세 모듈의 리터럴은 이 함수에서 파생한 `_SESSIONS_DIR` 모듈 상수로 수렴(import 시점 고정 —
  테스트 monkeypatch seam 유지). 구 `_SESSIONS_BASE` 는 모듈마다 `sessions` 접미 유무가
  달라 폐기했습니다.
- 코드 인덱스 캐시(`.agent-cli/code_index.db`)는 이 변경의 대상이 **아닙니다** — 인덱스
  루트는 워크스페이스 앵커 의미(상위 `.agent-cli` 탐색)라 별도 결정이 필요합니다.

## [8.49.0] - 2026-08-30

### Added — `turns.jsonl` 에 턴별 토큰 사용량

프로바이더가 돌려주는 `TokenUsage` 는 지금까지 라이브 readout(ctx%·속도) 에만 쓰이고
**디스크에 남지 않았습니다** — 루프가 메모리에 출력 누계 하나만 들고 있다가 프로세스와
함께 사라졌습니다. 그래서 "이 세션이 얼마나 들었나", "캐시 적중률이 얼마였나" 를 사후에
답할 방법이 없었고, 외부 벤치마크 하니스(Harbor 등)가 요구하는 per-trial 토큰 집계도
채울 수 없었습니다.

- `TurnRecord` 에 `input_tokens` / `output_tokens` / `cache_read_input_tokens` /
  `cache_creation_input_tokens` 4필드 추가 — 이름·의미는 `TokenUsage` 와 **동일**
  (`input_tokens` 는 캐시 필드를 제외하므로 청구 입력 = 셋의 합). usage 가 없는 턴(목,
  usage 블록 없는 서버)은 0 — 키는 항상 존재하므로 합산 리더가 깨지지 않습니다.
- 배관은 한 줄: `_run_turn` 이 `response.usage` 를 `_handle_text_path(llm_text, usage)`
  로 넘기고, dispatch 의 finally-record 가 그대로 싣습니다. 절단(`length`)·중단 턴은
  종전과 같이 record 가 없습니다(별도 이슈).
- `turns.jsonl` 은 여전히 구조 메타데이터만 — prompt·응답 본문 비포함 원칙 유지.
  스키마 키 집합 테스트가 이 계약을 고정합니다.

## [8.48.0] - 2026-08-30

### Changed — 경로는 작업 디렉토리 상대로

에이전트 프로세스의 cwd 는 수명 내내 고정입니다 — 코드베이스에 `os.chdir` 도, 서브
프로세스에 넘기는 `cwd=` 인자도 없습니다. 파일 도구가 전부 `Path(path)` 라 상대경로는
그 cwd 기준으로 풀리고 `shell` 도 cwd 를 상속하므로, `src/main.c` 와 그 절대경로는
**같은 파일**입니다. `_confine` 은 오히려 상대경로를 워크스페이스 안으로 간주해 그냥
통과시키고 워크스페이스 밖 절대경로에만 확인을 요구하니, 상대경로가 마찰도 적습니다.

그런데 시스템 프롬프트는 `Working directory:` 한 줄만 알려줄 뿐 **상대경로를 쓰라는
지시가 없었습니다.** 실제 세션 히스토리를 세어보니 **절대 23 : 상대 2** — 모델이 습관대로
절대경로를 씁니다. 그 경로는 `action_input` 에 실려 **매 턴 재공급**되고 compaction
파일 목록에도 누적되므로, 비용이 한 번이 아니라 반복 청구됩니다.

```
/Users/idujeong/workspace/agent-harness/data/ws/b5rztq/worm_game.html   69자
worm_game.html                                                          14자
```

- **Environment 섹션에 규칙 명시** — 도구 인자는 작업 디렉토리 상대경로로. 예외는 둘:
  작업 디렉토리 **밖** 파일, 그리고 최종 답변에서 **사용자에게** 위치를 알려줄 때.
  이유도 함께 준다("매 턴 재공급된다") — 비용이 반복된다는 사실을 모르면 모델이
  행동을 바꿀 근거가 없기 때문입니다.
- **루프도 같은 규칙을 지킵니다** — 새 `tools/base.display_path()` 가 over-cap 넛지의
  파일 경로를 cwd 상대로 줄입니다. 넛지 하나에 경로가 3~4회(헤더 + 회수 경로 3종)
  등장하므로 절약이 배가되고, 무엇보다 **루프가 절대경로를 뱉으면 over-cap 이 날 때마다
  프롬프트 규칙의 반대를 가르치는 셈**이 됩니다. headless 임시 디렉토리 폴백은 작업
  디렉토리 밖이라 절대경로를 유지합니다(상대로 줄이면 해석되지 않으므로).

### Added

- `display_path` 단위 테스트(cwd 아래/밖/이미 상대/존재하지 않는 경로), 넛지가 절대
  프리픽스를 흘리지 않는지, 모델이 준 상대경로를 보존하는지, tempdir 폴백은 절대로
  남는지, 그리고 **프롬프트 규칙과 넛지가 서로 모순되지 않는지** 검증하는 테스트.

## [8.47.0] - 2026-08-30

### Fixed — LLM 발화 중 개요 카드의 버튼이 눌리지 않던 문제

사용자 보고: "LLM 발화중 개요창 카드의 [복사]/[전체 대화] 버튼이 계속 반짝이면서
클릭이 안 된다."

- **원인**: `ovRender()` 는 `$overview.innerHTML` 를 **통째로 갈아끼우는데**,
  `ovOnStream`(스트림 청크마다)·`ovOnAction`(툴콜마다)이 그것을 호출했다. 실제로
  바뀌는 것은 맨 아래 활동 스트립 한 줄뿐인데도 위쪽 응답 블록이 전부
  파괴·재생성됐다(rAF 병합이 있어도 초당 ~60회).
- click 이벤트는 mousedown 과 mouseup 이 **같은 엘리먼트**에 떨어져야 발생한다.
  그 사이에 노드가 사라지므로 브라우저가 click 을 **아예 만들지 않았다** — 그래서
  `$overview` 이벤트 위임으로도 살릴 수 없었다.
- 같은 원인으로 `.ov-pulse`(1.1s 무한 CSS 애니메이션)가 매 프레임 `t=0` 에서
  재시작해 멎은 것처럼 보였고("반짝임"), `💭 reasoning` `<details>` 열림 상태·텍스트
  선택·`:hover` 도 매 프레임 리셋됐다.
- **수리**: `ovActHtml` 에서 본문을 `.ov-act-body` 로 분리하고, 스트립만 패치하는
  `ovRenderAct` / `scheduleOvActRender` 를 신설해 그 두 이벤트만 그 경로로 보낸다.
  나머지 9개 호출부는 실제로 목록이 바뀌므로 전체 렌더를 유지한다. 스트립이 처음
  등장하면서 플레이스홀더가 걷혀야 하는 경우만 전체 렌더에 위임.

라이브 세션 실측(같은 세션에서 구/신 대조):

| | 구버전 | 수정본 |
|---|---|---|
| 4초 스트리밍 중 파괴된 `.ov-block` | 7 | 0 |
| 응답 블록 / 펄스 노드 생존 | ✗ | ✓ |
| 스트리밍 중 실제 마우스 클릭 | — | ✓ (`✓ 복사됨`) |

### Added — 회귀 가드

- `tests/browser/test_overview_activity.py` 에 브라우저 e2e 9건 추가 — 노드 동일성,
  발화 중 클릭 착지, `<details>` 보존, 펄스 노드 보존, 스트립 갱신 지속, 새 엔트리의
  전체 렌더. 이 중 4건은 **구버전 app.js 로 되돌리면 실제로 실패**함을 확인했다.
- `test_web_server.TestRenderCoalescing` 에 `ovOnStream`/`ovOnAction` 이 전체 렌더로
  회귀하지 못하게 하는 계약 테스트 추가.

## [8.46.0] - 2026-08-29

### Changed — 휘발 상태를 프롬프트 꼬리로 (KV 프리픽스 캐시)

프로바이더는 프롬프트의 **접두사**를 캐시하고, 직전 호출과 처음 달라지는 토큰에서
재사용이 끊깁니다. 그래서 매 턴 바뀌는 내용을 **어디에 두느냐가 곧 비용**입니다.

- **`## Session Memory` 와 registry 기반 `## Live Agents` 가 시스템 프롬프트를 떠나
  세션 상태 블록(마지막 메시지 뒤)으로 이동.** 두 섹션은 세션 중 변합니다(`memory add`
  마다, spawn/kill 마다) — 시스템 프롬프트를 고치면 그 뒤 **대화 전체**의 프리픽스가
  무효화되므로, 세션 중반의 `memory add` 한 번이 수만 토큰 재프리필이었습니다. 꼬리에서는
  비용이 0입니다: 턴 N 이 `… obs_{N-1} + STATE_N` 로 끝나고 턴 N+1 이
  `… obs_{N-1}, assistant_N, obs_N + STATE_{N+1}` 이라, 접두사 일치가 끝나는 지점은
  새 토큰 때문에 **어차피 거기서 끝났을 자리**입니다. 손실은 이전 블록 자신뿐이고
  대화 길이와 무관한 상수입니다.
- **새 `prompts/session_state.py`** — 컨텍스트 사용량(`~48,200 / 140,000 (34%)`),
  턴 예산, Live Agents, Session Memory, 그리고 예산의 75%를 넘으면 압축 임박 경고.
  경고 문구는 조기 `complete` 유발을 피하려 "여유 없음"이 아니라 **행동 지시**입니다
  ("지금 memory 에 남겨라 · 끝낼 이유가 아니다").
- **Live Agents 가 이제 휘발 상태를 싣습니다** (`[busy · 2 queued]` / `[idle]`).
  종전엔 시스템 프롬프트에 있어서 넣을 수 없었던 것 — 매 턴 바뀌면 프리픽스가 버스트되니까.
  꼬리로 옮기면서 그 제약이 사라졌습니다. 서브에이전트의 정적 peer 로스터는 스폰 시 한 번
  조립되므로 시스템 프롬프트에 그대로 남습니다.
- **전달은 마지막 메시지에 append** — 프로바이더가 `messages` 를 verbatim 전송하므로
  끝에 `role=user` 를 하나 더 붙이면 연속 동일-롤 턴이 되고 처리가 프로바이더마다 갈립니다.
  `_OBS_COMPLETE_NUDGE` 와 같은 seam(feed 시점·복사본)이며 **`history.jsonl` 에 절대
  저장되지 않습니다**. 블록 크기는 `system` 이 아니므로 압축 예산에서 별도 예약합니다.
- 세션 중 시스템 프롬프트를 바꾸는 소스는 이제 **DIRECTIVE.md 뿐**입니다.

### Removed — 위 이동으로 목적을 잃은 기구

- `notify_agents_changed` / `consume_agents_reload` / `_membership_changed` —
  시스템 프롬프트의 로스터를 턴 사이에 따라잡게 하려던 더티 플래그. 로스터가 매 턴
  레지스트리에서 재조립되므로 신호가 필요 없습니다.
- `Renderer.update_prompt_section` (+ web `prompt_changed` 이벤트와 프론트 중계) —
  인스펙터 시스템 스냅샷에 로스터를 외과적으로 끼워 넣던 경로. 남겨뒀다면 스냅샷에 없는
  "Live Agents" 를 **삽입**해 LLM 이 받지 않은 유령 섹션을 만들었을 것입니다.

### Fixed — Prompt Inspector 이중 계상

- `build_inspector_sections` 가 압축 요약·touched-file 목록을 `"⊙ … (user-injected)"`
  **가짜 시스템 섹션**으로 합성했는데, 이 둘은 실제로는 `role=user` 메시지라
  `_dynamic_context_sections`(=`ctx.get_messages()` 순회)가 **이미** 내보내고 있었습니다 →
  `/api/debug/prompt` 가 같은 내용을 두 번 반환하고 `est_tokens`/`total_chars` 를 중복
  합산했습니다. 합성을 지우니 함수가 항등이 되어 통째로 삭제했고, 루프는
  `prompt.sections` 를 그대로 넘깁니다. 부수 효과로 인스펙터는 꼬리 주입물(세션 상태 블록
  포함)을 자동으로 올바른 위치에 보여줍니다.
- `memory` 도구 설명이 인덱스가 "시스템 프롬프트에 표시된다"고 말하던 것을 정정.

## [8.45.0] - 2026-08-29

### Changed — 과대 출력 처리 일원화 (모든 도구가 같은 넛지)

- **넛지 빌더 3종 → 1종, `render_oversized` 오버라이드 6개 → 0개.** 종전엔 도구마다
  over-cap 응답이 달라, 새 도구(특히 MCP)는 성립하지 않는 제네릭 조언(`tee`로 파일에
  써라 / `head`·`grep`으로 파이프해라)을 받았고, `code_index`·`read_context`는 결과를
  **파일에도 안 남기고 통째로 폐기**해 다시는 볼 수 없었다. 이제 `Tool.render_oversized`
  단일 정책이 모든 도구(MCP 포함)에 적용된다:
  1. **전문은 항상 파일로** — 도구가 이미 쓴 파일(`read_file`=원본 경로,
     `agent` run=`<run_dir>/result.md`)이 있으면 그것을, 없으면
     `<session_dir>/oversized/<tool>-<sha1>.txt`에 지연 저장(캡에 걸릴 때만).
     세션 디렉터리가 없는 headless 실행은 tempdir로 폴백하므로 "넘치면 파일에
     남는다"가 예외 없이 성립한다.
  2. **head/tail 발췌 동봉** — 캡의 15%로 클램프, tail에 60% 가중. 빌드·테스트 로그처럼
     답이 꼬리에 있는 경우가 많아 상당수는 추가 왕복 없이 그 자리에서 끝난다.
  3. **회수 경로 3종** — regex 매칭(`read_file(search=)`) / 라인 범위 / 분할 정복
     (한 턴에 `agent(mode="run")` op를 k개, 동시 실행 후 요약 병합).
  4. **근본 원인 한 줄** — 도구별로 유일하게 다른 부분(`Tool.oversized_retry_hint`).
- 도구가 정의하는 것은 `oversized_retry_hint`와 `oversized_source_path()` 둘뿐이다.
  `render_oversized`는 어떤 도구도 오버라이드하지 않으며 테스트가 이를 잠근다.
- **팬아웃 섹션 산정 수정** — `ceil(tokens / (cap × 0.6))`, 상한 16. 종전 상한 8은
  본문이 8캡 이상이면 각 섹션이 여전히 over-cap이라 서브에이전트가 한 단계 아래서
  같은 벽에 부딪혔다. 상한에 걸리면 "각 서브에이전트가 더 좁히라"고 명시한다.

### Fixed — 캡을 우회하던 경로들

- **`oversized_cap`이 0이 될 수 있던 문제** — `max(context_window, MIN_CONTEXT_WINDOW) // 10`
  으로 하한을 둔다. `LoopConfig.capabilities`는 기본값이 `None`이라, 이를 넘기지 않는
  경로에서는 캡이 통째로 꺼져 무제한 관찰이 파일도 경고도 없이 컨텍스트로 직행했다.
- **`run_skill`이 관찰 seam을 건너뛰던 문제** — 스킬은 서브루프 전체 출력을 반환해
  단일 관찰 중 가장 커질 수 있는데 유일하게 상한이 없었다. 이제 다른 도구와 같은
  seam을 지난다.
- **멀티-op 턴의 합산 상한 부재** — 캡이 op 단위라 각각 캡 바로 아래인 op이 10개면
  합계가 컨텍스트 윈도우를 채웠고(시스템 프롬프트는 독립 read를 한 턴에 몰아 내라고
  권장한다), 다음 호출 직전 예방 압축이 발동해 그때까지의 작업 맥락이 요약으로
  뭉개졌다 — 조용히. 이제 턴 누적이 `cap × 3`을 넘으면 그 이후 op의 관찰이 같은
  정책으로 치환된다(앞쪽 op는 원문 유지). 넛지는 "이 결과가 컸다"가 아니라 "이 턴이
  예산을 넘었다"고 말한다 — 고치는 법이 다르므로.
- **스킬 템플릿 `` !`cmd` `` 주입 무제한** — 셸 출력이 상한 없이 서브루프 시스템
  프롬프트에 박혔다. 4,000자 상한(head+tail 보존)을 둔다.

### Changed — 모델 capabilities 폴백

- **`DEFAULT_CAPABILITIES.context_window` 4096 → 262,144 (256K)** (`DEFAULT_CONTEXT_WINDOW`
  상수로 분리). 4096은 `oversized_cap`을 409토큰으로 만들어 탐지에 실패한 모델에서는
  거의 모든 `read_file`·`shell` 관찰이 폐기됐고, "16K 미만은 하드리젝"하는
  `MIN_CONTEXT_WINDOW`와도 모순이었다. 폴백이 실제 윈도우보다 클 경우 서버가 요청을
  거절하고 `ContextManager.force_fit`(flow 2)이 축소 후 재시도한다 — 왕복 몇 번을
  낭비할 뿐, 세션이 무력화되지는 않는다. `max_output_tokens`는 보수적으로 유지
  (과대 요청은 서버가 거절할 뿐 반응형 복구 경로가 없다).

### Changed — 시스템 프롬프트

- Context Discipline에 실제 계약을 명시 — 너무 큰 결과는 배달되지 않고 파일+발췌를
  받으며, regex·라인 범위·병렬 분할로 회수하고, 한 턴 합산에도 같은 규칙이 적용된다.
- `read_file` 안내의 "~300줄 넘는 full read는 거절된다"는 사실이 아니어서 제거
  (실제 기준은 줄 수가 아니라 캡이고, 거절이 아니라 발췌+안내로 치환된다).

## [8.11.0] - 2026-08-16

### Changed — 웹 Prompt Inspector 재설계 (역할 분리 + 컨텍스트 인스펙션)

- **📝 Directive Editor (헤더)** — 기존 ⚡ Prompt Inspector 툴바 버튼을 **지시문 편집
  전용** 드로어로 전환. 인스펙터 안에 눌려 있던 3탭(Common/Main/Sub-agents) 에디터를
  1급 화면으로 승격하고 프롬프트 뷰어(스코프 칩·budget 바)는 분리·제거.
- **🔍 컨텍스트 프롬프트 인스펙션** — 전역 인스펙터 메뉴 제거. 대화의 agent/skill
  카드 헤더의 🔍 로 **그 스코프의 프롬프트**를 연다(스코프 칩 없음 — 스코프=클릭한 것).
  메인 루프는 입력창 옆 🔍(footer). 드로어 제목에 `agent`/`skill`/`main` 태그 + 이름.
- **skill scope_id 통일** — `execute_skill(scope_id=…)` 로 스코프를 여는 호출자
  (main.py / loop.skill_invoke)의 scope_id 를 재사용(자체 `begin_prompt_scope` 이중
  push 제거). skill 카드 `data-task-id` 로 전체 프롬프트 스냅샷이 조회되어 **agent 와
  동일한 인스펙션 뷰**가 된다(이전엔 카드 id≠스냅샷 id 라 `ok:false`였음).
- **플랫/솔리드 UI + 편의** — 글래스 블러 대신 솔리드 서피스. system↔대화 **의미색
  좌측선** + **스티키 그룹 헤더**(System prompt / Conversation·observations), 섹션별
  **점유율 바**, **섹션 복사(⧉)**·**전체 접기/전체 복사**, 검색 필터. `role="dialog"`
  ·`aria-modal`·탭 `aria-selected` 등 접근성 보강.
- **정리** — 드로어 open 시 미정의 `loadAllAxes()` 호출(ReferenceError) 제거, 제거된
  기능의 죽은 CSS(axes 행·`#dir-preset-modal`) 삭제.
- **상주 에이전트 요청 화살표 네비게이션 수정** — 상주 에이전트에게 보낸 메시지는
  스윔레인 요청 화살표/유저 마크(`agent_msg` "in", ts=발신시각)와 작업 카드
  (`scope_start`, task_id `<key>#<seq>`)가 **서로 다른 이벤트**라, 카드에 `data-nav-ts`
  앵커가 없어 화살표 클릭이 "이 실행의 카드가 없습니다"로 잘못 떴다(카드는 실제로 존재).
  **서버가 발신 ts를 scope_start의 `nav_ts`로 실어** 보내도록 수정 — `begin_agent_work`에
  `req_ts` 인자 추가(agents_live worker 가 요청 item 의 발신 ts 전달), payload 의 `nav_ts`가
  `scopes.jsonl` 에 기록돼 **resume 재생까지 보존**. 프런트는 `scope_start.nav_ts` 로 카드
  `data-nav-ts` 를 스탬프(단일 경로 — 클라 상관 로직 없음). **하위호환 주의**: 이 변경
  이전에 기록된 세션의 `scopes.jsonl` 엔 `nav_ts` 가 없어, 그 상주-에이전트 요청 화살표는
  resume/reconnect 후 기존대로 "카드 없음" 안내로 남는다(신규 세션만 해결).
- **상주 에이전트 스코프 정규화** — 상주 에이전트(🤝)의 작업-스팬 카드는 `data-task-id`
  가 `<agentId>#<n>` (호출별 접미사)인데 프롬프트 스냅샷은 **베이스 agentId** 로 저장된다.
  🔍 오픈 시 말미 `#<n>` 를 제거해 스냅샷과 일치시킨다(one-shot delegate `delegate-…`·
  skill `skill-…` 은 `#` 없음 → 무영향). 이 정규화 전엔 상주 에이전트 카드 🔍 가 "아직
  LLM 호출이 없습니다" 로 잘못 나왔다(라이브 확인·수정).
- 검증: 유닛(skill scope 통일 2종 신규) + `node --check` + 전체 3359 통과. 설계·계획:
  `docs/inspector-redesign-plan.md`.

## [8.10.0] - 2026-08-16

### Added

- **`schedule` 도구에 `nickname` 인자** — 예약 발화 시 주입되는 프롬프트가 board
  트랜스크립트·팀뷰에 표시될 이름을 지정할 수 있다(add 모드, 선택). 비우면
  board 기본값 **`⏰ Scheduler`** 로 귀속. 파일 계약 요청 라인에 `nickname` 필드로
  실려 board 가 반영(agent-board ≥ 1.27.0). 하위호환 — 미지정 시 기존 동작 동일.
  - 검증: 유닛 추가(요청 라인에 nickname 포함·미지정 시 `''`). 전체 통과.

## [8.9.0] - 2026-08-16

### Added

- **`schedule` 도구 (env 게이트)** — 외부 스케줄러(agent-board)가 붙은 세션에서만
  등록. 에이전트가 **이 세션(post)에 미래 반복 작업을 예약**할 수 있다("매주 월
  주간 보고" 류). agent-cli 자체엔 스케줄러가 없고 board 를 모른다 — 도구는
  워크스페이스 파일 계약(`<ws>/.agent-cli/schedule-requests.jsonl` append →
  board 가 `schedule-state.json` 으로 ack)만 쓴다(agent-board schedule-design.md
  §7). 모드: add(cron+prompt[+label])·delete(schedule_id)·list.
  - **게이트**: 환경변수 `AGENT_CLI_SCHEDULER=1` 이 있을 때만 registry 가 도구를
    등록(board 가 spawn 시 주입). 없으면 등록조차 안 돼 **일반 CLI 세션의 도구
    표면·KV-cache 순서는 무변화**. 기존 도구 뒤에 append 라 순서도 보존.
  - 요청 후 state 파일에서 그 req_id 의 ack 를 짧게 폴링(≤6s)해 결과 반환;
    미응답이면 부드러운 안내(“applies within a few seconds — use list to confirm”).
  - 검증: 유닛 9(validate·add/delete/list ack·거부·미응답·env 게이트 reload) +
    전체 3355 무회귀.

### Notes

- 스케줄 발화·저장·놓친 발화 질문 등 실제 스케줄링은 **agent-board 1.26.0** 이
  담당(cli 는 파일 계약의 요청자일 뿐). 두 저장소가 함께 이 기능을 구성한다.
## [8.8.1] - 2026-08-12

### Changed

- **웹 인증을 default-deny 단일 집행으로 (양산 하드닝).** 종전엔 인증이
  엔드포인트마다 `token: Query(...)` + `_require_token()`으로 **opt-in**이라, 새
  `/api` 엔드포인트가 그 두 줄을 깜빡하면 조용히 무인증 출하될 수 있었다(감사가
  반복 지적한 "가드가 흩어져 opt-in" 클래스). 이제 `_AuthMiddleware`가 **유일
  집행자**로 fail-closed:
  - `/api/*`는 `/api/health` 빼고 전부 인증 필요, `/`·`/static`만 공개
    (`_needs_auth`/`_is_public_path`). 미인증 요청은 **미들웨어가 401** — 엔드포인트
    자체가 실행되지 않는다. 등록 안 된 `/api` 경로도 401(404 아님) → **새 라우트가
    구조적으로 자동 보호**됨.
  - 엔드포인트 27곳에서 `token` 파라미터·`_require_token` 호출 제거(≈53줄), dead
    `_require_token`/`_with_token_query` 정리.
  - 인증 수단·curl `?token=`·쿠키 부트스트랩·Referrer-Policy 는 그대로.
  - **동작 차이**: 정상 인증은 모두 동일. 유일한 표면 변화 — 보호 경로에 인증
    없이 접근 시 응답이 `422`(파라미터 누락)에서 **`401`**(미인증)로 통일.
  - 검증: `TestDefaultDeny`(경로 분류·미등록 경로 401·공개 경로 200) + 뮤테이션
    (`_needs_auth`→False 시 미등록 경로가 404로 새고 SSE 무한대기 hang — 가드가
    /api/stream 까지 막고 있었음을 입증) + 전체 3346 무회귀.


## [8.8.0] - 2026-08-12

### Added

- **접속 링크 복사 버튼 (🔗)** — 웹 UI 헤더에 추가. C-5 이후 토큰이 HttpOnly
  쿠키로 들어가 주소창에서 사라지므로, "주소창 복사 → 공유"가 더는 안 된다.
  🔗 버튼은 인증된 세션이 새 엔드포인트 `GET /api/share-url`(쿠키/토큰 인증)로
  인스턴스 토큰을 받아, `<base href>`(origin+base-path) + `?token=` 로 **공유용
  URL을 조립해 클립보드에 복사**한다(평문 LAN 용 execCommand 폴백 포함). 받은
  사람이 그 링크를 열면 자기 쿠키를 부트스트랩해 접속 — 다중 뷰어 설계 그대로.
  direct/LAN/board/caddy 에서 브라우저가 실제 접속한 origin 을 그대로 써 올바른
  주소가 나온다.
  - `GET /api/share-url` 은 인증된 세션만 토큰을 읽을 수 있고(미인증 401/422),
    토큰을 반환값 외 어디에도 노출하지 않는다.
  - 검증: `TestShareUrl`(인증 시 토큰 반환·미인증 거부) + app.js node --check +
    전체 3346 무회귀.


## [8.7.1] - 2026-08-09

### Fixed

- **멀티 에이전트 부하 시 무관한 에이전트 오사망 수리 (감사 S-1, P0).**
  `AgentRegistry` 의 리더 7곳(`roster_snapshot`·`alive_count`·`any_activity`·
  `has_active_work`·`waiting_ask_keys`·`auto_spawn`·`_save_state`)이 워커/웹
  스레드에서 `self._agents.values()` **라이브 뷰를 직접 순회**하는 동안 main 이
  spawn/resume 로 삽입하면 `RuntimeError: dictionary changed size during
  iteration` 이 발생, 그게 `_save_state` 를 부른 워커의 `except BaseException`
  으로 전파돼 **다른** 에이전트가 죽음·비재생 처리됐다("orchestrate 가 워커 N개
  spawn 중 워커1이 회신" 부하 패턴). 각 순회를 `list(self._agents.values())`
  스냅샷으로 감쌈 — CPython 에서 GIL 하 원자 복사라 순회 중 변형돼도 raise 불가.
  (락 추가 대신 스냅샷 — 기존 안전 사이트와 동일 패턴, 데드락 위험 0.)
  - 검증: 결정적 회귀 테스트(`snapshot()` 이 순회 중 `_agents` 변형 → bare view
    면 RuntimeError, `list()` 면 안전; 뮤테이션으로 캐치 확인) + 전체 3344 무회귀.


## [8.7.0] - 2026-08-09

### Security

- **웹 UI 기본 바인드를 loopback 으로 (감사 C-4).** `--host` 기본이
  `0.0.0.0`→`127.0.0.1`. 웹 UI 는 셸을 구동할 수 있어 기본 LAN 노출은 위험했다.
  LAN 노출은 이제 `--host 0.0.0.0` 명시 opt-in. board 는 이미 `--host 127.0.0.1`
  로 spawn 하므로 무영향. **사용자 표면: 기본값만 변경**(기능 보존).
- **토큰을 URL 에서 HttpOnly 쿠키로 (감사 C-5).** 종전엔 토큰이 모든 요청 URL
  (주소창·SSE·XHR)에 실려 프록시 로그·브라우저 히스토리·Referer 로 샜다. 이제
  `_AuthMiddleware` 가 단일 인증 chokepoint 로:
  - 유효 부트스트랩 `?token=` → 응답에 `Set-Cookie act`(HttpOnly·SameSite=Strict·
    Path=base_path·TLS 면 Secure). 브라우저는 이후 **쿠키로 인증**하고 프론트가
    주소창 토큰을 `history.replaceState` 로 제거. `EventSource`(SSE)는 헤더를 못
    실으므로 쿠키가 핵심.
  - 인증 판정 = trust-local **or 쿠키 or `?token=`**; 인증 시 미들웨어가 토큰을
    query 에 주입해 기존 per-endpoint `_require_token` 무변경. `?token=` 수용은
    유지(부트스트랩·curl·툴링) — 브라우저가 더는 emit 안 하므로 누출 무증가.
  - 모든 응답에 `Referrer-Policy: no-referrer`.
  - app.js 는 per-request `?token=` 부착을 전부 제거(쿠키 자동 전송).
  - 검증: 신규 `TestCookieAuth`(부트스트랩 Set-Cookie·쿠키 인증·거부·Referrer-
    Policy) + 뮤테이션(쿠키 분기 제거 시 실패) + 전체 3343 무회귀.

### Notes

- resume/wire/세션 포맷 무변경. C-4 기본 바인드 변경이 사용자 인지 대상이라
  MINOR. board 와 함께 "경계 A" 보안 잠금을 구성(agent-board 1.25.0 B-1/B-2).


## [8.6.1] - 2026-08-09

### Fixed

- **context overflow 오탐지로 인한 히스토리 영구 파쇄 수리** (감사 L-1/L-25).
  종전엔 LLM 호출 예외 핸들러가 `is_context_overflow(str(e))` 로 **임의 예외의
  문자열**을 검사해, "context window" 같은 문구를 담은 비-overflow 오류(설정
  오류·프록시 500 페이지·전송 예외)가 파괴적 `force_fit`(FIFO evict +
  `_dynamic_start_index` 전진 + `compaction.json` 영속화)을 최대 5회 발화 →
  resume 가 전진된 오프셋을 읽어 손실이 영구화됐다.
  - **provider 경계(`http.raise_for_status_with_body`)** 가 `status==400 &&
    is_context_overflow(body)` 일 때 typed **`ContextOverflowError(actual, limit)`**
    를 raise — status+body 를 아는 유일 지점에서 타입을 확정.
  - **루프(`loop/llm.py`)** 는 `classify_overflow(e)` 로 판정: typed error 이거나
    **HTTP 400/413 + overflow 본문**일 때만 recovery, 그 외엔 `None` → force_fit
    을 건너뛰고 기존 실패 경로로. 상태 게이트가 오탐지를 구조적으로 차단.
  - 실 provider(anthropic/openai)는 스트리밍·비스트리밍 모두
    `raise_for_status_with_body` 를 경유하므로 production overflow 는 항상 typed
    로 도착(기능 회귀 없음). capabilities 프로브의 문자열 매칭은 파괴 경로가
    아니라 무변경(L-25 잔여는 follow-up).
  - 검증: 유닛 신규(classify_overflow 게이트·typed 경계·loop recovery) + 뮤테이션
    (상태 게이트 제거 시 오탐지 회귀 테스트 3건 실패 확인) + 전체 3338 무회귀.
  - resume/wire 포맷 무변경(런타임 분류만) → PATCH.


## [8.1.0] - 2026-08-07

### Changed

- **agent 도구 가이드에 spawn 스케일링 논리 추가** (사용자 제안). 큰 작업을 N 명의
  전문 에이전트로 나누면 팀의 작업 기억이 창 N 개로 확장된다 — 각 에이전트는 자기
  전체 컨텍스트 창을 가지므로, 탐색 부스러기(파일 내용·검색 결과·막다른 길)는
  에이전트 창에 쌓이고 main 은 증류된 회신만 받아 자기 창이 깨끗하게 유지된다.
  한 영역을 판 에이전트는 후속 질문에 원본 디테일로 답한다(압축된 히스토리 재유도보다
  정확).
  - **장려는 조건·규율과 한 몸**: "언제 안 쓰는지"(사소한 단건 조회는 run 이나 직접이
    더 쌈)와 orchestrate 와 동일한 규율(에이전트당 ONE area, disjoint 스코프)을 같은
    문단에 명시 — agent 사용은 가장 약한 준수 영역이라 무조건 장려는 과발동을 만든다.
  - 서브루프 축소 설명(SUBLOOP_DESCRIPTION — spawn 불가)에는 미유출(계약 테스트).
  - 게이트: 표적 bakeoff(agent_then_complete 무회귀) + 라이브 E2E 샘플링(큰 작업에서
    spawn 채택 / 사소 조회에서 과발동 없음).


## [8.0.0] - 2026-08-07

### Changed (BREAKING)

- **`agent` 도구 지시 필드를 `task` 하나로 통일** (사용자 결정 — v7.29.1 별칭 방식
  철회). 종전엔 request 만 `message` 를 써서 모델이 spawn/resume 에 그 습관을 이어가면
  지시가 조용히 유실됐다("씹힘"). 별칭 수용은 이중 어휘를 영구화하므로 폐기하고 **한
  필드 + 시끄러운 교정**으로:
  - 스키마에서 `message` 프로퍼티 제거, `task` 가 전 모드의 지시 필드
    (run/request=필수, spawn/resume=옵션). `_MODE_REQUIRED` 의 request 도 `task`.
  - `validate()` 가 `message` 필드 자체를 필드-정밀 에러로 거부 — "field 'message'
    is not accepted — put the instruction in 'task'". A5 SCHEMA_MISMATCH 경로가
    되먹여 모델이 다음 턴에 자가 교정한다. **도구-입력 의미론은 엄격, wire 문법만
    관용**이라는 기존 A5 계보와 정합(별칭은 이 구분을 흐렸다).
  - ACK/안내문구·시스템 프롬프트 예시 전부 `task` 어휘로 동기(안내가 계속 message 를
    가르치면 통일이 자멸 — 계약 테스트로 고정).
  - MAJOR 인 이유: 릴리스 정책의 "도구 입력 스키마 파괴적 변경". 구 세션 resume 은
    깨지지 않는다 — prior 에 남은 `message` 습관은 첫 사용 시 교정 왕복 한 턴으로
    자가 치유(의도된 전환 비용, 유예 없는 즉시 엄격은 사용자 결정).
  - peer `message` **도구**(상주 간 메시징, 필드=`to`/`text`)는 별개 표면으로 무변경.
  - 검증: 라이브 E2E(로컬 omlx 27B — 실모델이 새 스키마로 spawn→request→회신 수신→
    완료, 산출 "25") + 유닛 7(거부·필수·분기·ACK 어휘) + 뮤테이션 4/4 + 표적
    bakeoff(agent_then_complete, 27B/35B).


## [7.29.1] - 2026-08-07

### Fixed

- **`agent` resume/spawn 에 동봉한 지시가 조용히 버려지던 문제** (사용자 제보 "agent 가
  씹는다" — 라이브 재현으로 확정). 지시 필드가 모드별로 달랐다: `request` 는
  `message`(필수), spawn/resume 는 `task`(옵션). 모델이 request 습관대로 resume 에
  `message` 를 보내면 검증(key 만 필수)도 통과하고 ACK 도 성공이라 **에러 없이
  유실**됐다 — 부활은 되는데 지시는 전달 안 되는, 정확히 "씹힌" 관측.
  - spawn/resume 가 `message` 를 `task` 의 별칭으로 수용한다(둘 다 오면 정식 필드
    `task` 우선). request 쪽은 손대지 않음 — `message` 누락은 이미 검증 에러로
    시끄럽게 실패하므로 함정이 아니다.
  - 검증: 라이브(로컬 omlx 27B) — 수정 전 resume+message 는 45s 무회신, 수정 후
    동일 입력에 회신 도착. 큐잉 계약 유닛 5종 + 뮤테이션 2/2.


## [7.29.0] - 2026-08-06

### Fixed

- **resume 후 스킬/에이전트 카드가 비어 있던 문제 — 서브에이전트 내부 턴 복구.**
  자기 ctx 를 가진 서브에이전트 세 부류(스킬 `skill_*/`, 인라인 run `run_*/`, 상주
  요청 `agents/<key>/`)는 턴을 자기 디렉토리의 `history.jsonl` 에 기록하고 main
  history 에는 최종 관찰만 남는다 — v7.28.0 은 카드 골격까지만 복구했고 내부 턴은
  "기록이 없습니다" 노트로 남았다(실측: 실세션 재생에서 scope 라우팅된 턴 0/65).
  - `scope_start` 에 `ctx_dir`(세션 상대 경로) additive 추가. 디렉토리 이름을
    **scope 여는 쪽이 먼저 만들어** 실행부와 사이드카 양쪽에 전달한다
    (`execute_skill(session_subdir=)` / `_run_single(run_dir_name=)`, 공용
    `generate_subdir_name`) — "사이드카의 이름 = 실제 디렉토리" 등식이 계약이고
    뮤테이션으로 고정했다.
  - resume 재생이 scope 카드를 연 직후 그 디렉토리의 히스토리를 **카드 안으로**
    재생한다: 카드 id 강제(서브 기록의 자체 task_id 는 인스펙터 프롬프트-스코프
    id 라 카드와 다름), 내부 task 프롬프트(plain user)는 라이브와 동형으로 스킵,
    상주 에이전트는 한 파일이므로 각 요청 카드가 자기 [start, end] 구간만 가져감,
    ctx_dir 의 세션 밖 경로 탈출 거부.
  - 하위호환: 구 세션(필드 없음)·디렉토리 삭제분은 종전 그대로(카드 + 사유 노트,
    실세션 재생으로 동일 출력 확인). 이것으로 v7.28.0 의 "서브에이전트 컨텍스트라
    기록이 없다" 케이스가 신규 세션에서 소멸한다.


## [7.28.1] - 2026-07-27

### Fixed

- **xml_fc: 산문의 구조 토큰 언급·코드펜스 예시가 op 를 오염시키던 문제**
  (v7.27.1 json_fc 수리의 같은 계열 — 당시 xfail(strict) 로 고정해 뒀던 두 케이스).
  산문이 `<function=read_file>` 를 **언급**하면 유령 op(`{'tool_call': ''}`)가 실호출
  앞에 끼어 A5 에러 턴을 낭비했고, 코드펜스 안 wire **예시**는 실호출을 이기고 그대로
  실행됐다(예시의 `shell` 이 실제 `read_file` 대신). 이 저장소에서 wire format 코드를
  리뷰할 때 정확히 나오는 산문 모양이다.
  - 수리 = json_fc 의 op-서명 앵커와 동형인 **호출-후보 검증**: `<function=X>` open 은
    세그먼트에 `<parameter=` 또는 클로저가 있거나 **EOF 에 닿을 때만**(트렁케이션 관용
    — 버리면 A5 도구-정밀 진단이 사라진다) 호출 자격을 얻는다. balanced ``` 펜스 안
    후보는 자격 있는 비인용 후보가 **있을 때만** 인용으로 제외 — 전부 펜스 안이면
    모델이 실호출을 펜스로 감싼 드리프트이므로 기존 관용 유지. 고아 ``` 는 아무것도
    가리지 않는다(파라미터 값 속 홀수 펜스가 뒤쪽 실호출을 가리는 사고 방지).
  - 세그먼트 경계는 raw open 그대로 — 걸러진 언급/예시도 앞 호출의 세그먼트를 닫아,
    두 실호출 사이의 예시 파라미터가 앞 호출로 새지 않는다.
  - 괄호류(`board[i][j]`·`{ passive: false }`)는 원래부터 무해(구조 토큰이 특이) —
    그 사실도 계약으로 고정.

### Notes

- `<tool_call>` 펜스 A/B bakeoff 인프라 추가 (scripts/bakeoff — 패키지 미출하):
  `wire_fenced.py`(json_fc 서브클래스, 펜스만 변수로 격리한 실험 변형) +
  phase2 에 **multi**(op ≥2 턴 비율 — xml_fc-compact A/B 를 기각시킨 배칭 신호) 컬럼 +
  배칭 유도 태스크 `read_three_files`(기존 태스크는 전부 순차 의존이라 이 신호를 잴
  셀이 없었다).

## [7.28.0] - 2026-07-26

### Fixed

- **resume 후 skill/agent 카드가 하나도 없고 스윔레인 막대 클릭이 무동작이던 문제.**
  라이브 실측(오목 세션): flat 카드 86 / **scope 카드 0** / 막대 23개 / 클릭 시 scrollTop
  불변. v7.21.0 이 재생 scope 를 "빈 껍데기 방지"로 **막대만** 복구하도록 결정한 결과였고,
  스윔레인이 존재하지 않는 카드로의 네비게이션을 광고하는 상태였다.
  - **ⓐ 턴↔scope 연결**: history 레코드에 `task_id` additive 추가 —
    `_enrich_record` 가 기록 시점 **그 스레드의** `renderer.current_scope()` 로 스탬프
    (병렬 워커도 각자 자기 scope). main 타임라인 레코드는 키를 생략해 기존 모양 불변.
  - **resume 을 시각 순서 단일 스트림으로** (`replay_session`): history 턴과 scopes
    사이드카를 ts 로 인터리브 → scope 카드가 자기 턴보다 먼저 열리고 턴이 그 안에 쌓인다.
    두 스트림을 연달아 재생하던 순서가 근본 원인이었다.
  - **ⓒ 대상 없는 막대 클릭에 안내**: 구 세션(필드 부재)은 카드에 내용이 없으므로 카드
    안에 사유를 적고(`⊘ 이 실행의 턴 기록이 이 세션 히스토리에 없습니다`), 카드 자체가
    없는 막대는 클릭 시 `.tv-nav-miss` 토스트로 알린다 — 조용한 무동작 금지.
  - 하위호환: `task_id` 없는 세션은 막대 + (사유 표시된) 카드까지 복구되어 **클릭 네비가
    동작**한다. 서브에이전트 턴은 자기 컨텍스트에 있어 원래부터 main 히스토리에 없으므로
    같은 사유 표시를 받는다.


## [7.27.2] - 2026-07-26

### Fixed

- **저장된 스윔레인 패널 폭이 타임라인을 지워 "카드가 하나도 안 보이던" 회귀**
  (v7.26.0 유입). 드래그 경로는 `rect.width - 360` 으로 클램프했지만 **복원 경로는
  저장값을 그대로 `flexBasis` 에 세웠다** — 넓은 창에서 저장한 폭(또는 이후 창을
  좁힌 경우)이 타임라인을 ~30px 로 만들고 **카드가 폭 0 으로 렌더**됐다. 카드는 DOM
  에 전부 있었고 보이지 않았을 뿐이다. 값이 `localStorage` 에 있어 **CLI·board 를
  재시작해도 낫지 않았다**(사용자 제보: "resume 시 카드 재현이 아무것도 안 된다",
  재시작 2회 후에도 동일).
  - 복원·드래그·**창 리사이즈** 세 경로가 하나의 `clampPaneW`(패널 ≥260px, 타임라인
    ≥360px)를 공유하고, 저장도 클램프된 값으로 한다 → 저장값이 현재 레이아웃을
    초과할 수 없다.
  - 실측(라이브 세션, 저장값 1300): 수리 전 창 1200px → 타임라인 32px·카드 폭 0 /
    수리 후 타임라인 354px·카드 322px (창 900px 까지 유지).
  - ★진단 오진 1회: 저장값이 없는 새 브라우저 컨텍스트로만 확인해 "회귀 아님"으로
    결론냈다가, 사용자가 라이브 URL 로 재현해줘 뒤집혔다. 클라이언트 상태(localStorage)
    가 원인인 결함은 **사용자 브라우저 상태를 재현**해야 보인다.


## [7.27.1] - 2026-07-26

### Fixed

- **산문 속 괄호가 op JSON 을 강탈해 도구 호출이 유실되던 문제** (json_fc). 실제 제보
  2건: 코드 리뷰 턴의 산문이 코드를 인용하면 — `` `board[sr + dr * k][sc + dc * k]` ``,
  `` `{ passive: false }` `` — 파서가 **본문 첫 `[`/`{`** 를 op 시작으로 못박고, 그
  덩어리가 파싱에 실패하면 **뒤를 보지 않고 포기**했다. 끝에 완전한 op 배열이 있는데도
  `parse_stage 0` 이 되어 사용자에게 "must end with a valid JSON array" 에러 + 턴 낭비.
  - 더 나쁜 변종: 산문 조각이 **유효한** JSON 이면(`[1]` 각주, `- [ ]` 체크박스,
    `{"a": 1}` 예시) 그걸 op 으로 채택해 진짜 `complete` op 이 유실되고, thought 도 그
    괄호에서 잘렸다 — 잘린 산문 조각이 `prose_completion` 으로 최종답변이 될 수 있었다.
  - 측정된 트리거: 배열 인덱스 · 마크다운 링크 · 슬라이스 · 각주 `[1]` · **마크다운
    체크박스**(`plan` 스킬 산출물 형식) · unquoted 중괄호 · 코드펜스 안 중괄호.
  - 수리: 캐노니컬 앵커를 `_op_anchor` 가 고른다 — 후보 span 을 열거해 **op 서명
    계층**(1 = `action` 보유, 2 = action 흘린 bare dict, 0 = 탈락)으로 걸러 최선 계층의
    첫 span. PHASE4 §3.1 이 요구한 `any("action")` 가드가 턴 파서에만 있고 **span
    선택에는 빠져 있던 미구현분**을 채운 것. thought 는 그 span 앞 전체가 되어 잘림도
    해소.
  - ★**방향이 아니라 계층이 해법**이다: "뒤에서부터 읽기"는 앞쪽 산문은 고치지만
    배열-뒤-산문 · 배열 재개 병합(`[{op1}]\n[{op2}]`) · 산문 사이 배열 보수적 처리 세
    계약을 동시에 깨뜨린다(실측 후 기각, 테스트로 고정).
  - 미닫힘 opener 를 만나면 열거를 중단한다 — 그러지 않으면 배열의 첫 원소가 완결
    1-op 으로 위장해 뒤 op 을 삼켰다(수리 코퍼스가 잡은 회귀).
  - 프롬프트 무변경(파서 관용만) → 모델 행동·resume·wire 계약 불변.

### Added

- **resume 재생 e2e 테스트** (`tests/browser/test_resume_replay.py`). 서버가 재생
  이벤트를 버퍼에 쌓는지는 유닛이 고정했지만, **접속 snapshot 이 실제 DOM 카드가
  되는가**는 어느 층도 보지 않고 있었다 — "resume 하면 카드가 하나도 안 뜬다"는 제보를
  받았을 때 회귀 여부를 판정할 근거가 없었다(조사 결과 회귀 아님: 세션 프로세스가
  idle-timeout 으로 죽어 upstream 이 없던 케이스). 재생 카드 수·원본 ts 표시·scope
  재생이 타임라인 카드를 재생성하지 않는다는 계약 3건을 고정하고, 재생 경로를 끊는
  뮤테이션 3종으로 무는지 확인했다.

### Notes

- xml_fc 의 같은 계열(산문이 `<function=…>` 를 언급하거나 코드펜스 안 wire 예시가 실제
  호출을 이기는 현상)은 **이번 커밋에서 미수정** — lenient/strict 2경로와 lookahead
  앵커(v5.22.1)가 얽혀 회귀 위험이 커서 분리했다. 현상은
  `tests/test_prose_json_collision.py::TestXmlFcSameClassIsPending` 에 `xfail(strict)`
  로 고정(괄호류가 xml_fc 엔 무해하다는 사실도 같이 고정).

## [7.27.0] - 2026-07-26

### Added

- **Team 스윔레인·타임라인이 중첩 스코프를 표시** (skill 안의 skill/agent run). 이전엔
  skill 밴드와 one-shot run 이 전부 호출자 컬럼의 **같은 x·같은 두께**로 그려져 바깥
  skill 이 자식을 완전히 덮었고(중첩 skill 은 화면에서 소실, run 은 색 구간으로만 비쳐
  어느 skill 소속인지 알 수 없었음), 타임라인 카드는 부모의 **형제로 루트에** 붙어 계층이
  사라졌다.
  - `scope_start` 에 `parent`(감싸는 scope task_id, `""`=main)+`depth` **additive 추가**.
    parent 는 호출 스레드의 스코프 스택에서 도출하고, 스택이 빈 병렬 워커만 스폰 스레드가
    `Renderer.current_scope()` 로 잡아 명시 전달. depth 는 항상 부모 depth+1 (호출자가
    계산하지 않음).
  - 스윔레인: 각 스코프에 **슬롯**(`k ≥ depth` 이면서 `k > 부모 slot` 인, 시간이 겹치지 않는
    최소 칸) → 자식이 부모 오른쪽 칸에 그려지고 가는 선(`.tv-nest`)으로 연결. **순차 형제는
    슬롯을 재사용**하므로 스킬을 연달아 돌려도 컬럼 폭 불변(skill/단건 run 은 호출자를
    블록하므로 형제는 back-to-back).
  - 타임라인: 자식 카드가 **부모 카드 body 안에** 들어가고, 접힌 부모 헤더에 `▸ … 실행 중`
    라이브 자식 배지(`.task-sub` — `scope_status` 와 별도 요소라 부모·자식이 동시에 상태를
    써도 서로 덮지 않음), 스윔레인 클릭-네비는 스크롤 **전에** 조상 체인을 자동 펼침.
- **병렬 배치를 한 행의 포크로 표시.** `_run_parallel` 이 스레드 start 전에 배치 시각을
  **한 번** 스탬프해 모든 워커의 `begin_scope(ts=)` 로 전달 — 워커마다 시각을 찍으면 동시
  팬아웃이 이벤트 서수축에서 ms 차이로 여러 행에 흩어져 **순차 실행처럼** 보였다. 같은
  parent + 같은 t0 = 한 배치이므로 와이어에 batch id 없이 포크(`.tv-fork` + `⋔N` 배지)를
  도출한다. 종료 시각은 워커별 유지(누가 오래 걸렸는지는 실제 정보).

### Fixed

- **스위트가 주변 터미널 환경에 의존해 테스트 2건이 실패하던 문제** (`FORCE_COLOR` 를
  export 하는 에디터/CI 에서만 재현 — Claude Code 는 `FORCE_COLOR=3`). Rich 는 이 변수가
  있으면 `StringIO` 콘솔조차 터미널로 보고 ANSI 를 섞어 써서, 평문 substring 단정이
  하이라이트된 토큰에서 깨졌다 (`rm -rf foo` → `\x1b[1;31mrm\x1b[0m -rf foo`,
  버전 → `v7.` + `27.0`).
  - `tests/conftest.py` 가 `FORCE_COLOR`/`CLICOLOR_FORCE` 를 **import 시각에** 제거.
    ★fixture 로는 늦다 — `Console.__init__` 이 `_color_system` 을 즉시 확정하고 스타일
    렌더가 그 캐시값을 쓰므로, 모듈-전역 콘솔(`agent_cli.render.console`)이 테스트 모듈
    수집 시점에 이미 굳는다.
  - 스타일이 필요한 테스트는 `force_terminal=True` 를 명시하고(이 변수를 참조하지 않음)
    `COLORTERM` 은 남기므로 ANSI/커서-제어 단정은 그대로 동작. 재획득 방지 가드 =
    `TestConsoleColorIsolation`.

### Notes

- CLI(minimal) 렌더러는 **무변경** — 이미 `push_depth` 들여쓰기로 계층이 읽히므로
  `parent`/`ts` 인자를 수용 후 무시한다 (추상화 표면은 CLI·web 동일, 표시만 매체별).
- resume 호환: `scopes.jsonl` 은 payload 를 그대로 기록하므로 새 필드가 자동 반영되고,
  **구 사이드카**(필드 없음)는 프런트 기본값으로 전부 slot 0 = 이전 그림 그대로.

## [4.27.1] - 2026-07-05

### Fixed

- **`status.json` 동시 쓰기 레이스로 인스턴스가 스타트업 중 크래시하던 회귀 수정**
  (v4.27.0 에서 유입). `write_status_file` 이 **고정 tmp 파일명**(`status.json.tmp`)을
  써서, 상태를 동시에 기록하는 두 경로 — 에이전트 루프 스레드(busy/awaiting via
  `set_sticky`)와 웹 스레드(viewers via `register_connection`) — 가 같은 tmp 를 두고
  경합했다. writer A 의 `os.replace` 가 공유 tmp 를 소비하면 writer B 의 `os.replace`
  가 `FileNotFoundError` 를 던졌고, 스타트업 시드(`main.py`)의 호출은 감싸이지 않아
  **치명적** → 인스턴스가 뜨다 죽어 오케스트레이터(agent-board)의 `await_ready` 가
  타임아웃(`"did not become ready"`)나며 **열기가 실패**했다.
  - 매 write 마다 `tempfile.mkstemp` 로 **유니크 tmp** 를 생성 → 원자적 스왑이 서로
    독립(마지막 writer 승, 크래시 없음), 실패 시 tmp 정리.
  - 스타트업 시드 write 를 best-effort(`try/except OSError`)로 감싸 `_publish_status`
    의 "상태 쓰기가 세션을 절대 깨선 안 된다" 계약과 일치시킴.
  - 회귀 가드: 8스레드×25회 동시 쓰기가 예외 없이 완료되고 유효한 `status.json` 하나만
    남는지 검증(`test_concurrent_writes_do_not_race`).

## [4.27.0] - 2026-07-05

### Added

- **라이브 상태 사이드카 `status.json`** — 외부 오케스트레이터(agent-board)가 인스턴스
  라이브니스를 `GET /api/health` 로 **폴링하는 대신 파일로** 읽게 하는 사이드카를
  `.agent-cli/sessions/<id>/status.json`(`{busy, awaiting_input, viewers}`)에 기록한다.
  `WebRenderer` 가 viewer 등록/해제·busy·awaiting 변화마다 **원자적**(temp+`os.replace`)으로
  재기록하고, 시작 시 seed·종료 시 제거(web.json 핸드셰이크와 짝, 별도 파일). 스냅샷만
  lock 으로 잡고 디스크 I/O 는 lock 밖(재진입·블로킹 회피). `web.json`(호스트/포트/토큰/pid,
  준정적)은 무변경. (보드 폴링 제거 로드맵 1단계 — 보드 쪽에서 이 파일을 읽어 health 폴링을
  대체한다.)

## [4.26.2] - 2026-07-05

### Changed

- **페르소나 템플릿을 2필드로 간소화** — 5필드(톤·1인칭/2인칭 호칭·말버릇·캐치프레이즈·
  존댓말/반말·종결어미·적용 범위) 중 "어떻게 말하나"를 3개 필드가 나눠 갖던 중복을 걷어내고,
  **`말투·톤`**(존댓말/반말·종결어미·호칭·말버릇·분위기를 모두 자유서술로 흡수) + 안전장치
  **`적용 범위`** 2개로 줄였다. built-in 성격 프리셋 2종(간결한 전문가·친근한 페어 프로그래머)도
  2필드로 재작성. `적용 범위`(사용자 대면 답변만 캐릭터 목소리, 추론·도구·코드·사실은 정확)는
  사실 왜곡 방지 불변식이라 유지. 이름·API·동작 불변.

## [4.26.1] - 2026-07-05

### Changed

- **업무 템플릿·프리셋을 도메인 중립으로 정리** — 📋 업무 템플릿의 레이블이 코딩에
  못박혀(`편집 전 확인`·`빌드·테스트·정적분석 규율`) 비-코딩 프리셋(로그 데이터 분석가 등)이
  그 칸에 억지로 끼워맞춰지던 어색함을 해소했다. 중립 레이블(`착수 전 확인`·`검증·품질 규율`)로
  바꾸고, 골격만 써도 memory 규율을 받도록 템플릿에 `메모리 활용` 항목을 추가. built-in 업무
  프리셋 3종(TDD 개발자·코드 리뷰어·로그 데이터 분석가)도 같은 중립 레이블에 맞춰 자연스럽게
  다시 썼다(내용은 도메인 유지). 프리셋 이름·API·동작은 그대로.

## [4.26.0] - 2026-07-05

### Added

- **기본 제공(built-in) DIRECTIVE 프리셋** — 패키지에 읽기전용 프리셋을 동봉해
  새 설치도 바로 쓸 수 있는 성격·업무 조각을 제공한다. 성격 2(간결한 전문가·친근한
  페어 프로그래머), 업무 3(TDD 개발자·코드 리뷰어·로그 데이터 분석가). 업무 프리셋에는
  중요한 실패·발견·결정을 `memory` 도구로 적극 기록하는 원칙을 넣었다.
  `agent_cli/directive_presets_builtin/<axis>/*.md` 로 배포되며(wheel 포함,
  pyproject `package-data`), `list_presets` 가 `source:"builtin"` 로 병합하고
  드롭다운에 📦 로 표시한다. **읽기전용**: `save`/`delete` 는 홈 스토어만 건드리고,
  같은 이름 사용자 프리셋이 기본 제공분을 shadow 하며, 기본 제공 프리셋은 삭제할 수 없다.

## [4.25.0] - 2026-07-04

### Changed

- **Directives 드로어를 3축 대칭 프리셋 + 정적 템플릿으로 재편** — 번잡하던 🪄 자동생성
  UI를 걷어내고, 성격·업무·지침 세 축을 **동일한 모양**(드롭다운[내 프리셋] + 액션 + 💾 저장
  + 🗑 삭제)으로 통일. 각 축은 홈(`~/.agent-cli/directive-presets/<axis>/`)에 프리셋으로
  저장/불러오기/삭제되며 **모든 방에서 공유**된다(프리셋 저장 시 위치 고정 모달, 같은 이름은
  덮어쓰기 확인). 프리셋은 그 축의 **zone만** 저장/반영해 나머지 축은 바이트 그대로 보존.

### Removed

- **🪄 DIRECTIVE 자동생성(LLM) 전면 제거** — `POST /api/directives/compose`, 빌트인
  캐릭터/스타터(`_DIRECTIVE_PERSONAS`/`_DIRECTIVE_PRESETS`), 페르소나/스타터 생성 프롬프트,
  `GET /api/directives/personas`·`/presets` 라벨 엔드포인트. **이유(실증):** on-prem
  Qwen3-27B가 standalone 프로세 메타-콜에서 chain-of-thought를 content로 흘리고(`/no_think`·
  `enable_thinking:false` 모두 무효/모델 붕괴), 그 CoT가 리터럴 `## ` 헤딩을 echo해 섹션
  파싱을 오염시켰다. 자동생성 대신 아래 결정적(무-LLM) 경로로 대체.

### Added

- **📋 축 템플릿** — 성격/업무에 **정적 fill-in 골격**을 편집창에 삽입(`POST
  /api/directives/template`), 사용자가 손으로 채운다. LLM을 안 거쳐 누출이 원천 불가능한
  🪄 대체. 성격 템플릿엔 "적용 범위" 규율(사용자 대면만 in-character, 사실 정확성 유지)이
  기본 포함.
- **성격·업무 프리셋** — 학습된 지침(v4.24.0)에 이어 성격·업무도 축별 프리셋 라이브러리로
  저장/로드/삭제. `GET/POST/GET-by-id(apply)/DELETE /api/directives/presets/library?axis=`.
- 📥 세션 학습(v4.24.0)은 그대로 — JSON 출력이라 누출 없이 `## 학습된 지침`을 채운다.

## [4.24.0] - 2026-07-04

### Added

- **📥 DIRECTIVE 세션 학습 (Directive Learning)** — 위험한 업무 자동생성(근거 없는
  일반론) 대신, **실제 세션 대화에서 재사용 가능한 교훈만** 추출해 관리 섹션
  `## 학습된 지침`에 누적한다. Prompt Inspector 의 Directives 드로어에 **📥 학습** 버튼
  추가: 현재 대화를 전용 distillation 호출(유일 임무=이식 가능 교훈 추출)로 요약해
  에디터에 **미저장** 반영(검토 후 저장). 추출한 교훈은 세션 memory 스토어에도
  결정적으로 기록(모델 자율 아님 — 실측상 27B는 memory 도구를 자율 사용 안 함). 기존
  수기 지시 부분은 바이트 그대로 보존, 재학습 시 중복 제거·통합(누적하되 비대 금지).
  `POST /api/directives/learn`.
- **💾 DIRECTIVE 프리셋 라이브러리** — 현재 편집 내용을 홈(`~/.agent-cli/directive-presets/`)에
  이름으로 저장/불러오기/삭제. **모든 agent-cli 인스턴스(방)에서 공유**되는 라이브러리로,
  항상 적용되는 전역 `~/.agent-cli/DIRECTIVE.md`와 분리된 "골라 쓰는" 프리셋. Directives
  드로어에 **프리셋 ▼** 드롭다운 + 💾 저장 + 🗑 삭제 추가. 저장 시 이름 입력창은 **현재
  프리셋 이름을 기본값으로 recall**(📥 학습으로 dropdown 선택이 풀려도 유지)하고, **기존
  프리셋과 이름이 같으면 덮어쓸지 확인**한다. 이름은 한글·공백 그대로 보존하되 경로
  traversal 은 차단. `GET/POST/GET-by-id/DELETE /api/directives/presets/library`.

## [4.23.2] - 2026-07-04

### Fixed

- **🪄 페르소나가 도구 위주 코딩 세션에서 발현되도록 수정** — 정의된 페르소나(예: 욕쟁이
  할머니)가 코딩/도구 세션에서 전혀 나타나지 않던 문제(세션 1783129061 — thought·최종 결과
  전부 중립 기술 한국어).
  - **원인**: `_DIRECTIVE_PERSONA_SYSTEM` 이 생성 페르소나 끝에 항상 붙이던 "voice is
    **cosmetic** ... never let the character distort correctness" 규칙. ReAct 루프는 출력이
    거의 전부 thought(추론)+도구라, 모델이 "목소리가 추론/도구를 방해하면 안 됨" → "다 중립"
    으로 해석해 페르소나를 낼 surface 가 사라졌다.
  - **수정**: 규칙을 "억제"가 아니라 **"적용 위치(surface) 지정"**으로 리프레이밍 —
    사용자 대면 답변·최종 결과/요약·ask 질문엔 in-character, 도구 호출·파일 경로·명령어·코드·
    사실 정확성은 그대로 정확하게. **생성 템플릿(`_DIRECTIVE_PERSONA_SYSTEM`)만 변경** —
    새로 🪄 생성하는 페르소나부터 적용(기존 페르소나는 재생성 필요).
  - **검증**: real 27B A/B — 같은 모델·같은 작업(`1+1`)에서 옛 cosmetic 페르소나는 결과
    `"2"`(중립), 새 surface 페르소나는 `"아이고 이놈아, 1 더하기 1은 2야... 예끼..."`
    (in-character). 도구 쓰는 작업에서도 write_file 경로·코드는 정확히 유지.

## [4.23.1] - 2026-07-04

### Fixed

- **md_array JSON 복구: anon-wrap + 배열 `]` 누락 + 다중배열 동시 복구** — 27B 모델이
  op params 를 익명 객체로 감싸면서(`[{"action":X, {params}}`) 배열 닫는 `]` 도 빠뜨리고,
  배치를 여러 개의 별도 `[{...}` 배열로 쪼개 내는 실측 실패(세션 1783129061 — write_file 3개
  배치)를 복구한다.
  - **원인**: 기존 anon-object unwrap 은 `[{...}`(미닫힘)만 남겨 `_extract_first_json` 이
    None 을 반환했다(다른 복구들은 `close_unbalanced` 와 합성하는데 이 경로만 누락). 게다가
    모델이 배치를 3개의 별도 배열로 쪼개면 배열이 중간에 안 닫혀 병합도 필요했다.
  - **수정**: unwrap 결과를 `_merge_reopened_op_arrays`(문자열-인식으로 재-오픈된 배열 경계
    `}…[{` → `},{` 병합)와 `close_unbalanced`(EOF `]` 추가)에 합성. 문자열-인식이라 content
    속 괄호는 안전.
- **md_array JSON 복구: 정상(happy-path) 다중배열 op 유실 수정** — 모델이 배치를 여러 개의
  **잘 닫힌** 별도 배열(`[{op1}] [{op2}] [{op3}]`)로 내면 각 배열이 유효 JSON 이라 strict
  파싱은 성공하지만 `_extract_first_json` 이 **첫 배열만** 취하고 나머지를 **에러 없이 조용히
  버렸다**(parse_stage 1=성공으로 보임 → 작업 일부 미실행이 신호 없이 지나감).
  - **수정**: 첫 파싱 성공 후에도 `_merge_reopened_op_arrays` 로 공백-인접 재-오픈 배열을 접어
    op 수가 **늘어날 때만** 병합 결과를 채택(drift → parse_stage 2). 보수적: `}…[{` 경계에서만
    발화(정상 단일배열의 `},{` 는 불변), trailing `</think>`·배열 사이 설명 텍스트는 병합 안 함
    (기존 "첫 배열 우선" 방어 유지).

## [4.23.0] - 2026-07-04

### Changed

- **🪄 Directives 자동 생성 UI 를 두 드롭다운으로 재설계** — 기존 팝업 메뉴를 **성격**(🎭
  캐릭터/말투)·**업무**(역할/작업) 두 개의 `<select>` + **🪄 생성** 버튼으로 교체했다. 각 축을
  독립적으로 골라 한 번에 조합 생성한다.
  - **성격**: `성격: 없음`(기본) · 고정 캐릭터 11종 · `✏ 직접 입력…`(자유 텍스트로 확장).
  - **업무**: `업무: 없음`(기본) · `✨ 현재 내용 정리`(편집창 초안 보강) · 스타터 프리셋 4종.
  - **`없음` 으로 삭제**: 두 드롭다운을 모두 `없음`으로 두고 🪄를 누르면 LLM 호출 없이 편집창을
    비운다(검토 후 저장 시 DIRECTIVE 제거) — 사용자가 요청한 삭제 경로.
  - 성격은 편집창의 업무 지시를 **보존한 채** 앞에 얹히고 재생성 시 swap(비스택) — 기존 직교
    병합 동작 유지.
- **API**: `POST /api/directives/enhance` → **`POST /api/directives/compose`** 로 교체.
  Body `{task, persona_id?, persona?, content}` 로 두 축을 한 요청에 조합(기존 `enhance`/`preset`/
  `persona` 분리 모드를 단일 엔드포인트로 통합). `_gen_directive(system, user)` 단일 메타콜 헬퍼.

## [4.22.1] - 2026-07-04

### Changed

- **세션 메모리 인덱스가 Prompt Inspector 에 live 반영** — `memory` 도구로 기록/수정/삭제하면
  이미 열려 있는 Prompt Inspector 의 prompt 뷰가 즉시 재fetch 되어 `## Session Memory`
  섹션이 갱신된다(SSE `memory_changed` 브로드캐스트, Directives 의 update-when-applied 와
  동일 방식 — 단 메모리는 에디터가 없어 prompt 뷰만).
- **인덱스 스캐폴딩을 영어로** — `## Session Memory` 헤더·"hidden" 꼬리를 영어로 변경(시스템
  프롬프트 나머지와 일관). 메모리 요약 본문은 LLM 이 쓴 언어 그대로.

## [4.22.0] - 2026-07-04

### Added

- **세션 메모리 (`memory` 도구)** — LLM 이 세션 중 **중대한 실패·중요한 발견·결정·메모**를
  명시적으로 기록하고 필요할 때 꺼내 쓰는 도구. `read_context`(raw 이력 SQL)와 달리 LLM 이
  큐레이션한 durable salience 로, **컨텍스트 압축(compaction)에도 유실되지 않는다.**
  - **왜**: 컨텍스트 90% 초과 시 오래된 대화가 요약/드롭되며 중요한 정보가 유실된다. 메모리는
    **롤링 컨텍스트 밖**(`<session_dir>/memory.jsonl`)에 저장돼 압축 대상이 아니고 `--resume`
    로 복원된다.
  - **상시 인덱스**: 기록된 메모리의 요약(id·타입·한 줄)이 시스템 프롬프트 `## Session Memory`
    섹션에 항상 노출돼 LLM 이 "무엇을 기록했는지" 잊지 않는다(recall 보장). 전체 detail 은
    `memory(mode=get, id=N)` 으로 필요할 때만 꺼낸다(토큰 절약).
  - **타입 4종**: `failure` ⚠(반복 회피) · `discovery` 💡(재사용) · `decision` 🔀(근거) ·
    `note` 📝(일반).
  - **모드**: `add`/`get`/`update`/`delete`/`list`(type/tag 필터). 발견이 틀리면 update/delete
    로 정정.
  - 별도 저장소 설계 — 롤링 컨텍스트 통합은 (1) compaction 이 먹어버림 (2) role 오류
    (3) 자기-출력 재공급 mimicry 위험 때문에 의도적으로 회피. 설계: `docs/session-memory/DESIGN.md`.

## [4.21.0] - 2026-07-04

### Added

- **🎭 페르소나(캐릭터/말투) 프리셋** — Prompt Inspector 의 🪄 메뉴에 캐릭터 축 추가.
  업무 지시와 **직교하는 목소리 축**으로, 한 `DIRECTIVE.md` 안 `## 페르소나` 섹션에
  주입된다.
  - **고정 캐릭터 11종**: 🐱 고양이 집사 · 👵 욕쟁이 할머니 · 📜 조선의 임금 · 🌾 머슴 ·
    🚬 하드보일드 탐정 · 🎩 영국 집사 · 🏴‍☠️ 해적 선장 · 🤖 냉정한 로봇 · 🧙 판타지 현자 ·
    👨‍💻 전문 프로그래머 · 🎓 교수. 그리고 **"직접 입력"** 으로 원하는 캐릭터를 적어 확장.
  - **업무 내용 보존**: 페르소나는 편집창의 기존 업무 지시를 **결정적 코드로 보존**한 채
    맨 앞에 얹히고(LLM 은 업무 지시를 보지도 고치지도 않음), 다시 생성하면 페르소나만
    **덮어쓰지 스택되지 않는다**(`_strip_persona_section`/`_merge_persona`). 목소리만
    바뀌고 도구 사용·작업 정확성은 유지.
  - 새 엔드포인트 `GET /api/directives/personas`, `POST /api/directives/enhance` 에
    `persona_id`(고정)·`persona`(자유텍스트) 모드 추가. 세션 모델 재사용, 결과는 미저장.

## [4.20.0] - 2026-07-04

### Added

- **워크스페이스 경로 봉쇄** (`agent_cli/tools/_confine.py`, 기본 on) — `write_file`·
  `edit_file`·`shell` 이 워크스페이스(실행 디렉토리) *밖* 경로를 건드리면 사용자에게
  `y`(이번만)/`n`(거부)/`a`(이 위치 세션 내 항상 허용) 확인을 받는다. 실수로 홈/시스템
  파일을 덮어쓰는 사고 방지용 가드.
  - **`read_file` 은 봉쇄하지 않는다** — 드라이버/커널 작업은 밖의 헤더·툴체인을 대량으로
    읽으므로 읽기까지 물으면 프롬프트 폭풍이 된다.
  - **shell** 은 명령에서 절대경로·`../` 탈출 토큰을 **best-effort** 추출해 검사한다.
    `$(...)`·`python -c "…"`·셸 변수 안의 경로는 못 잡는다(사고 방지 speed bump 이지
    샌드박스가 아님 — 진짜 격리는 OS 샌드박스 필요).
  - `a` 는 해당 디렉토리 서브트리를 세션 allowlist 에 넣어 재프롬프트를 막는다.
  - 비대화형(TTY 없음·클라이언트 미접속)에서 밖 경로 → **거부**(hang 아님). 배치/CI 는
    `AGENT_CLI_WORKSPACE_CONFINE=0` 으로 끈다. 루트는 `AGENT_CLI_WORKSPACE_ROOT` 로 override.
  - confirm/`can_prompt`/`interactive_lock` 인프라는 기존 위험명령 가드와 공유.

## [4.19.1] - 2026-07-03

### Fixed

- **🪄 자동 생성 팝업 메뉴가 안 닫히던 버그** — `.insp-dir-menu` 의 `display:flex` 가
  UA 스타일시트의 `[hidden]{display:none}` 을 오버라이드해, JS 가 `hidden` 으로 닫아도
  메뉴가 그대로 떠 있었다. `.insp-dir-menu[hidden]{display:none}`(더 높은 특이도) 규칙을
  추가해 정상적으로 닫히도록 수정.

## [4.19.0] - 2026-07-03

### Added

- **Prompt Inspector Directives 에디터에 🪄 자동 생성** — 세션의 LLM 으로 DIRECTIVE.md 를
  더 상세·구조화해 만들어 준다. 통일 메뉴로 두 모드: **현재 내용 보강**(편집창의 초안을
  확장) + **스타터 프리셋**(빈 편집창용 — 🔧 드라이버 TDD 개발 · 🧪 KUnit 테스트 ·
  🐛 이슈 분석 · 👓 코드 리뷰). 생성 결과는 **미저장** 상태로 편집창에 들어가 사용자가
  검토 후 저장/취소한다(방금 추가한 취소 버튼과 결합).
  - `POST /api/directives/enhance` `{content, preset?}` → `{content}`. 세션
    provider 를 재사용한 one-off 메타콜(루프 아님)이며, 블로킹 호출은 threadpool 에서
    돌려 async 서버를 막지 않는다. provider 는 self 무변경이라 워커 루프와 동시 호출 안전.
    `GET /api/directives/presets` 로 프리셋 라벨을 프론트에 제공(단일 출처).
    LLM 미배선 시 503 / 🪄 자동 숨김.
  - `WebServer(provider=, model=, capabilities=)` 배선(main.py). 모델 품질은 세션 모델
    수준이라 검토-후-저장 전제. 프로젝트 파일 전용.

### Changed

- **Directive 엔드포인트를 `/api/debug/` 밖으로 이동** — directive 편집·생성은 debug
  inspection 이 아니라 실사용 기능이므로 `/api/debug/directives*` → **`/api/directives*`**
  로 옮겼다(`GET`/`POST /api/directives`, `/api/directives/presets`,
  `/api/directives/enhance`). 소비자는 번들 프론트 하나뿐이라 외부 영향 0, 엔드포인트
  경로는 서버 코드라 세션 resume 과 무관. `/api/debug/prompt*`(시스템 프롬프트 조회)는
  진짜 inspection 이라 그대로 유지.

## [4.18.4] - 2026-07-03

### Added

- **Prompt Inspector Directives 에디터에 "취소" 버튼** — 📝 Directives 편집창에서
  저장하지 않은 편집을 버리고 파일(`.agent-cli/DIRECTIVE.md`)의 현재 내용을 편집창에
  다시 불러온다. `dirDirty` 플래그를 먼저 해제해 재로드가 편집 중 보호 가드를 통과하도록
  한 뒤 기존 `GET /api/debug/directives` 로 원본을 다시 fetch → textarea 덮어쓰기.
  프론트 전용(백엔드 무변경), 상태표시 "↩ 취소됨 — 원본 복원".

## [4.18.3] - 2026-07-02

### Fixed

- **md_array: 여분 닫힘(over-close) JSON 복구 (`drop_unbalanced_closers`)** — 모델이
  op 의 닫는 중괄호를 중복해 `[{...}}]` 로 내면 `json.loads` 가 `Expecting ',' delimiter`
  로 거부해 op 배열 전체가 파싱 실패(NO_JSON)한다. 실전 세션 1783001191(Qwen3.6-27B)의
  `raw_failures.jsonl` 에서 `[{"action":"shell",...}}]` 로 캡처된 shape. `_json_repair.
  drop_unbalanced_closers` 를 추가 — `close_unbalanced`(미닫힘 복구)의 거울로, 열린
  프레임과 매칭 안 되는 닫기(`}`/`]`)를 문자열-인식 깊이 스택으로 드롭하고, `md_array.
  _extract_op_json` 이 `close_unbalanced` 와 합성(over-close + 미닫힘 동시 복구)한다.
  content 속 `{}`/`]` 는 문자열 인식으로 보존, 정상 JSON 은 무변경(`changed=False`),
  bail-if-invalid 로 틀린 드롭은 채택 불가. 순수 파서 강화 — 프롬프트·adherence 무변경.

## [4.18.2] - 2026-07-02

### Fixed

- **md_array: under-escaped 백슬래시 JSON 복구 (`fix_invalid_escapes`)** — 작은 모델이
  raw-string regex(`[^\s]`)·char class(`[\x00-\x1f]`)·Windows 경로(`C:\Users`)를 한 번만
  이스케이프해 내면 `json.loads` 가 `Invalid \escape` 로 거부하는 **실측 지배 backslash-heavy
  파싱 실패**를 복구한다. `_json_repair.fix_invalid_escapes` 를 추가 — 유효 JSON escape
  (`" \ / b f n r t`·`\uXXXX`)를 시작하지 않는 고립 백슬래시를 두 배로 만들어(`\d`→`\\d`)
  모델이 의도한 리터럴 백슬래시로 재파싱하고, `md_array._extract_op_json` 이 stage-2 폴백에서
  `close_unbalanced` 와 합성(under-escape + `]` 누락 동시 복구)한다. 순수 파서 강화 — 프롬프트·
  adherence 무변경, 정상 JSON 은 무변경(`changed=False`)이라 clean 경로 무영향, bail-if-invalid
  로 틀린 추측은 채택 불가. 실측(Qwen3.6-35B-A3B-MLX): backslash-heavy 3/9 → 4/4, 회귀 0.

## [4.18.1] - 2026-06-30

### Changed

- **Directives 에디터: 프롬프트 뷰를 "실제 적용 시점"에 갱신** — 저장 즉시 프롬프트 뷰의
  `Directives` 섹션을 바꾸면 *아직 적용 안 된* 내용을 적용된 것처럼 보여 오해를 준다. 이제
  저장 시엔 에디터만 "다음 LLM 호출에 적용"으로 표시하고, 루프가 **실제로 system prompt 를
  rebuild 하는 순간**(다음 LLM 콜) 새 스냅샷 push + broadcast 로 프롬프트 뷰가 갱신된다 →
  패널이 항상 LLM 이 실제로 받는 directive 를 보여줌. (`notify_directives_applied()` 추가,
  인스펙터 `directives_changed` 핸들러가 editor+prompt 둘 다 재fetch.)



## [4.18.0] - 2026-06-30

### Added

- **Prompt Inspector 에서 DIRECTIVE.md 라이브 편집** — ⚡ 드로어 상단에 📝 Directives
  에디터를 추가. 프로젝트 `.agent-cli/DIRECTIVE.md` 를 바로 편집·저장하면 파일에 기록되고
  **다음 LLM 호출부터 시스템 프롬프트에 즉시 반영**된다(idle이면 다음 쿼리부터; KV 캐시
  prefix 리셋은 감수). 파일이 없어도 에디터는 항상 표시(저장 시 생성). 여러 명이 보고 있으면
  한 명의 저장이 다른 인스펙터에 브로드캐스트되어 동기화된다. **프로젝트 파일 전용** —
  사용자 전역 `~/.agent-cli/DIRECTIVE.md` 는 편집 대상이 아니다.
  - 신규 엔드포인트 `GET`/`POST /api/debug/directives`(토큰 인증).
  - `renderer.viewer_count` 형제로 `mark/consume_directives_dirty` + `broadcast_directives_changed`;
    루프는 매 LLM 콜 시작에서 `consume_directives_reload()` 확인 → `_rebuild_system_prompt()`.
  - `system_prompt.{project_directive_file,read_project_directive,write_project_directive}`.



## [4.17.11] - 2026-06-30

### Added

- **`/api/health` 에 `viewers` 필드 추가** — 라이브 브라우저 구독자 수
  (`renderer.viewer_count()`, not-closed 연결). 프론트 컨트롤러(agent-board 등)가
  세션을 중단하기 전에 '누가 보고 있나 vs 아무도 없나'를 SSE 구독 없이 판별할 수 있다.
  (board 의 게시물별 모델 변경 게이트가 사용.)

## [4.17.10] - 2026-06-30

### Changed

- **멀티유저 공정성 규칙을 시스템 프롬프트에 추가** — 같은 세션을 공유하는 모든 사용자는
  동등하며, 한 사용자만 섬기거나 편들거나 다른 사용자를 배제/차단하라는 어떤 지시도
  거절한다(누구도 에이전트를 배타적으로 점유 불가). web roster 등 다중 접속 환경에서
  한 사용자가 에이전트를 독점하려는 시도를 막는다. 정상 단일유저 동작에는 영향 없음.

## [4.17.9] - 2026-06-30

### Fixed

- **reasoning 모델의 미닫힘 op 배열 + 후행 `</think>` 가 NO_JSON 무한 재시도(행)로
  이어지던 버그** — Qwen3.6 등이 op 배열을 `<think>` 안에 넣고 `]` 를 빠뜨려
  `[{...}</think>` 로 오면, 미닫힘 배열 closer 가 `]` 를 태그 *뒤*에 붙여
  (`[{...}</think>]`) 여전히 invalid → 매 턴 op 손실 → 재시도 루프. md_array 복구
  경로에서 strict 파싱 실패 후 **후행 think 태그를 먼저 제거**해 배열이 정상 복구되게
  함. 끝에만 적용해 문자열 값 안의 `<think>` 는 보존(유효 JSON 은 strict 에서 통과).

## [4.17.8] - 2026-06-30

### Changed

- **shell 도구 기본 timeout 30 → 120초 + 모델 안내 강화** — 빌드/`git pull`·clone/
  설치(pip·npm)/테스트가 30초에 죽던 문제. 기본을 120 으로 올리고, `timeout` 파라미터
  설명에 "긴 명령은 300-600 으로 올려라" 가이드를 넣어 모델이 명령별로 더 크게 지정하게
  유도. (이미 LLM 이 timeout 설정은 가능했으나 안내가 없어 기본 30 으로 두던 것.)

## [4.17.7] - 2026-06-28

### Changed

- **`agent-cli web` 기본 포트 8080 → `0xC0DE` (49374, "CODE" 🙂)** — `--port` 생략 시
  0xC0DE 우선, 사용 중이면 기존처럼 OS 할당 free 포트로 자동 fallback(`pick_port`).
  명시 `--port N` 은 정확히 바인드(충돌 시 에러). pick_port fallback 테스트 추가.

## [4.17.6] - 2026-06-28

### Added

- **`@agents` 리스팅에 설명 표시** — `/` 스킬 목록처럼 `@<name> — <description>` 로
  각 에이전트 설명을 보여줌(전엔 이름만). CLI·웹 양쪽.
- **에이전트도 `disable-model-invocation` 지원** — 스킬과 동일하게, 그 플래그가 붙은
  에이전트는 모델의 Agents 프롬프트 섹션에서 제외(사용자 `@agents` 엔 계속 표시).
  `reviewer`(auto-review 가 직접 spawn) 에 플래그 부여 → 모델에 오광고 안 됨(자동
  리뷰 동작은 무영향, 직접 delegate 호출이라).

### Fixed

- **웹: 좁은 화면(모바일) 헤더 overflow** — 상단 도구 바가 프레임을 넘던 것을 `@media`
  로 줄바꿈(flex-wrap) 처리.
- **docstring**: `build_skill_descriptions` 의 `disable_model_invocation` 표기를 실제
  frontmatter 키 `disable-model-invocation` 로 정정.

## [4.17.5] - 2026-06-28

### Added

- **웹: `/api/health` 가 `awaiting_input` 노출** — ask/confirm 프롬프트가 응답을
  기다리는 동안 True(`input_required` sticky 기준). busy 만으로는 "생성 중"과 "사용자
  입력 대기"가 구분 안 됐는데, 이걸로 프런트 컨트롤러(게시판 등)가 "응답 필요"를
  따로 표시 가능. 하위호환 필드 추가.

## [4.17.4] - 2026-06-28

### Fixed

- **웹: `ask`/`confirm` 프롬프트가 재연결 시 안 뜨던 문제** — 워커가 질문(`input_required`)
  을 보낼 때 non-persistent 라 연결이 재연결/늦게 붙으면(특히 리버스 프록시 뒤·뒤로가기)
  **대기 중 프롬프트가 snapshot 에 replay 되지 않아** UI 가 질문을 안 띄우고 워커는 답을
  영영 기다렸음. `input_required` 를 **sticky 로** 만들어(대기 중 신규/재연결 클라가 replay)
  답하면 `clear_sticky` 로 해제. ask·confirm 양쪽 적용.

## [4.17.3] - 2026-06-28

### Fixed

- **auto-review: 리뷰 중 인터럽트 시 무한 에러 루프** — 리뷰어 실행 중 Stop 을 누르면
  리뷰어 출력이 깨진 채(=VERDICT 없음) REJECT 로 파싱돼 main 을 resume, 다시 인터럽트…
  무한 반복하며 계속 에러를 냈음. `run_auto_review` 가 `is_interrupted`(Stop 미러)를
  받아 루프 상단·리뷰어 실행 직후 확인하여 인터럽트 시 즉시 정지(깨진 출력을 피드백으로
  되먹이지 않음). 토글 off 기존 정지 동작은 유지.

## [4.17.2] - 2026-06-28

### Added

- **웹: `/api/health` 가 워커 busy 상태 노출** — 응답에 `"busy": bool` 추가(워커가
  턴 처리/응답 생성 중이면 True). SSE 를 구독하지 않고도 프런트 컨트롤러(인스턴스를
  스폰하는 게시판 등)가 "응답 중 vs 대기"를 표시할 수 있음. 기존 `status:"ok"` 유지
  (하위호환 필드 추가).

## [4.17.1] - 2026-06-28

### Fixed

- **웹: 페이지 이탈 시 SSE 연결 해제** — 브라우저가 페이지를 떠나거나(네비게이션·탭
  닫기) **bfcache(뒤로/앞으로 캐시)** 에 넣을 때 `EventSource` 를 닫지 않아, 서버가
  떠난 뷰어를 계속 viewer 로 카운트했음(로스터가 재방문마다 누적, idle 자가종료가
  안 일어남 — 특히 리버스 프록시 뒤에서 두드러짐). `pagehide` 에서 `es.close()`,
  bfcache 복원(`pageshow` persisted) 시 새로고침으로 신선한 연결 확보.

## [4.17.0] - 2026-06-27

### Added

- **워크스페이스 파일/디렉토리 삭제 (🗑)** — 📁 드로어에서 체크한 항목을 **🗑 Delete**
  로 삭제합니다. `POST /api/workspace/delete {paths:[rel...]}` — 파일은 unlink,
  디렉토리는 재귀 삭제(`shutil.rmtree`). **파괴적이라 프런트가 먼저 `confirm()`**
  하고, 삭제 후 트리 자동 갱신(삭제 개수·실패 보고). **가드 최강**(WRITE+DESTRUCTIVE):
  워크스페이스 하위만(`_safe_workspace_path`)·traversal 거부·**워크스페이스 루트 자체
  삭제 거부**·빈 목록 400·토큰 인증, per-path 오류는 `{deleted, errors}` 로 보고(한
  경로 실패가 나머지 중단 X).
- **워크스페이스 총 크기 표시** — 트리 맨 위 루트 행(`📁 /`)에 **워크스페이스 전체
  크기**가 표시됩니다(최상위 entries 의 재귀 크기 합). 디렉토리별 하위-포함 크기는
  이미 표시 중(`workspace_tree` 의 rglob 합산)이라, 루트 총량만 프런트에서 합산.

## [4.16.0] - 2026-06-27

### Changed

- **`web --base-path <prefix>` — 경로 prefix 라우팅 지원** — 리버스 프록시가
  `/<prefix>/*` 를 이 인스턴스로 라우팅(+prefix strip)할 때를 위해, 프론트의 모든
  URL 을 **상대경로**(`api/...`/`static/...`)로 바꾸고 serve 되는 index.html 에
  `<base href="<prefix>/">` 를 주입합니다. 브라우저가 모든 URL 을 prefix 하위로
  resolve → `https://board/s/doom/` 같은 경로에서 UI 가 정상 동작.
  - **기본 `''`(루트)는 `<base href="/">` 라 상대경로가 기존과 동일한 절대경로로
    resolve → 동작 byte-동일**(직접 접속 무변경). 서버 routes 도 무변경(프록시가
    strip 해 `/api/...` 그대로 수신).
  - 회귀 가드 `test_web_base_path.py`: serve 된 프론트에 **절대 `/api`·`/static`
    URL 0개**(prefix 하위 proxy 에서 깨질 URL 누락 감지) + base 태그 주입 확인.
  - **게이트웨이 뒤 배포 시리즈 완성**: `--idle-timeout`(self-reap)·instance file
    (spawn-or-attach)·`--trust-local`(loopback 인증 면제)·`--base-path`(경로 라우팅)
    로, agent-cli 를 외부에서 손대지 않고 오케스트레이션할 수 있습니다.

## [4.15.0] - 2026-06-27

### Added

- **`web --trust-local`** — loopback(127.0.0.1/::1) 요청에 한해 토큰 인증을
  생략합니다(기본 `false`). 앞단에 **사용자 인증을 직접 하는 신뢰된 로컬
  게이트웨이/프록시**를 둘 때, 게이트웨이가 매 요청에 토큰을 주입하는 plumbing 없이
  그대로 프록시할 수 있게 — loopback 으로 닿을 수 있는 건 그 게이트웨이뿐(인스턴스가
  127.0.0.1 바인드)이라는 전제. pure-ASGI 미들웨어가 신뢰 loopback 요청에만 유효
  토큰을 query 로 주입(`is_trusted_client`/`_with_token_query`), 비-loopback·끈
  상태는 byte-동일(토큰 그대로 요구). **localhost 바인드일 때만 안전**. 회귀가드 9.

## [4.14.0] - 2026-06-27

### Added

- **web 인스턴스 파일 (`.agent-cli/sessions/<id>/web.json`)** — `web` 이 시작 시
  `{session_id, host, port, token, pid}` 를 세션 디렉토리에 기록하고 종료 시
  제거합니다. `--idle-timeout`(self-reap)과 짝을 이뤄, 외부 오케스트레이터(게시판류)가
  인스턴스를 온디맨드로 띄우고 — **프로세스를 추적·종료하지 않고도** — 파일 하나로
  "이 세션 web 떠 있나/어디로" 를 알아 **spawn-or-attach**(pid 죽었으면 stale →
  재spawn) 할 수 있습니다. 순수 write/read/remove(`web/instance_file.py`, 서버 의존
  0), 회귀가드 9. always-on(transient·자가정리)이라 기존 동작 영향 없음.

## [4.13.0] - 2026-06-27

### Added

- **`web --idle-timeout N` (self-reap)** — web 인스턴스가 **N초 동안 접속자 0 +
  진행 중 작업 없음**이면 스스로 종료합니다(기본 `0`=끄기, 기존 동작 무변경).
  인스턴스를 온디맨드로 띄우는 **외부 오케스트레이터**(게시판류)가 프로세스를
  추적·kill 하지 않아도 되게 — 다음 접속에 `--resume` 으로 같은 세션 재기동.
  - **활성 판정**: 라이브 뷰어 OR 워커 busy OR 큐 비어있지 않음. **워커가 작업
    중(LLM 턴·도구·`ask`/`confirm` 대기)이면 회수 안 함** → 긴 작업이 뷰어 없다고
    중간에 끊기지 않음.
  - 순수 결정 로직 `IdleMonitor`(clock 주입, 단위테스트) + web() 데몬 폴링 스레드가
    `uvicorn should_exit` 를 트립 → 기존 종료 경로가 teardown + 세션 저장. 회귀
    가드: IdleMonitor 6 + 접근자(has_live_connections/worker_is_busy/pending_count) 4.

## [4.12.3] - 2026-06-27

### Changed

- **Available Tools 프롬프트 2단 레이아웃 (attention)** — 전 도구의 기본 소개
  (`- name:` + Input JSON) ROSTER 를 먼저 내고, 상세 GUIDES(prose + 예시)를 그
  뒤에 배치. 모든 도구 소개가 어떤 참조 예시보다 앞서게 됨 — 특히 cross-tool 참조
  (code_index fetch 가이드가 edit_file 을 가리키는데 옛 단일-tier 순서는 edit_file
  을 그 뒤에 소개)를 해소. 내용 불변(텍스트 동일, 재그룹만 — 스냅샷 diff 순수 이동).
  실측(세션 1782521744, 119턴): 회귀 0, clean 96.6%·NO_JSON 1.7%(직전 대비 개선),
  같은-파일 배치 edit 5회 전부 성공(드디어 실전 발동·검증). 불변식 테스트 추가
  (모든 `- name:` 소개 < 첫 `{"action"` 예시).

## [4.12.2] - 2026-06-27

### Changed

- **md_array: 외톨이 `</thinking>` 태그 thought 청소 (ⓐ)** — thinking 학습 모델
  (Qwen3.6 등)이 visible thought 에 흘린 짝없는 `</thinking>`(여는 태그는 reasoning
  채널이 소비)를 `sanitize_thought` 가 save-time 에 제거. 파싱(`## Action` JSON)과는
  무관한 cosmetic 노이즈였으나 prior 재주입·렌더를 더럽혀 정리. md_array origin 한정.
- **프롬프트: 파일 CONTENT 는 write_file, shell heredoc 금지 nudge (ⓑ)** — 실측
  (세션 1782027249)에서 NO_JSON 실패가 *큰 코드를 shell heredoc(`cat <<EOF`)으로
  싣는 것*에 지배됨(코드가 shell+JSON 이중 escape → 따옴표/개행/`$` 깨짐). edit/write
  가이드에 "파일 본문은 write_file/edit_file, heredoc 금지(escape 한 겹)" 안내 추가.

## [4.12.1] - 2026-06-27

### Changed

- **`web` 브라우저 자동 오픈을 로컬 bind 일 때만** — 원격 서버에서 `--host <ip>` 로
  띄울 때 서버 쪽에서 브라우저를 자동 실행하던 불편 해소. loopback/wildcard
  (`0.0.0.0`·`127.0.0.1`·`localhost`·`::`·`::1` — 기본 포함, 이 머신에서 localhost
  로 접속 가능)일 때만 자동 오픈하고, 특정 IP(원격 bind)면 생략하고 접속 URL 만
  출력합니다(`_is_local_bind`). `--no-browser` 는 로컬에서도 끄는 용도로 그대로.

### Fixed

- **문서 stale**: README 의 구조 트리가 더 이상 없는 `chat` 명령을 나열하던 것 →
  실제 명령(`run, web, setup, sessions, update`)으로 정정. (`chat` 은 dcfe1ea 에서
  제거 — 대화형은 `web` 으로 통일.)

## [4.12.0] - 2026-06-27

### Added

- **Web UI 테마 피커 — 5가지 큐레이션 테마 (Phase 1.5)** — 헤더의 **🎨 버튼**으로
  드롭다운을 열어(각 항목에 색 스와치 + 현재 ✓) 테마를 고릅니다: **Amber**(기본,
  따뜻한 차콜+호박색), **Slate**(중성 다크), **Midnight**(딥 블루), **Terminal**
  (틸/near-black), **Light**. 선택은 즉시 적용 + localStorage 기억 + 첫 페인트 전
  적용(FOUC 0); 외부 클릭/Esc 로 닫힘.
  - **다크 테마 리파인(피드백 반영)**: 직전 다크의 violet+black 조합과 단단한 회색
    테두리를 버리고 — 각 테마가 검은 배경에 맞는 액센트 + **반투명 헤어라인 테두리**
    (`rgba(255,255,255,.07)`)로 부드러운 경계, 통일된 표면 톤 + 소프트 오프화이트.
  - **토큰 구조**: `:root`(공유 다크 베이스=slate) + 테마별 `[data-theme="…"]`
    오버라이드(다크 변형은 surface+accent 만). 테마 추가 = 토큰 블록 하나.
  - 토글 IIFE → 피커 IIFE(테마 목록 단일 출처). 구조(렌더·SSE) 무변경, vanilla,
    의존성 0. 회귀가드 `test_theme_tokens_and_picker_wired`.

## [4.11.0] - 2026-06-26

### Added

- **Web UI 다크 테마 + 디자인 토큰 시스템 (Phase 1)** — web UI 가 **다크 기본**으로
  리프레시됐습니다(near-black 표면 + violet 액센트, 코드/에이전트 작업에 맞춘 룩).
  헤더의 **🌗 버튼**으로 다크 ↔ 라이트 전환, 선택은 브라우저에 기억(localStorage)
  되고 저장값이 없으면 시스템 설정(`prefers-color-scheme`)을 따릅니다. `<head>`
  인라인 스크립트가 첫 페인트 전에 테마를 적용해 깜빡임(FOUC)이 없습니다.
  - **디자인 토큰**: style.css 의 hex 50여 색을 `:root`(다크 기본 ~55 토큰) +
    `:root[data-theme="light"]`(라이트 파생, 기존 룩)로 추출 — 본문 전체가 raw hex
    없이 `var(--…)` 로 파생돼 한 곳에서 재테마. 회귀가드(body raw-hex 0·토큰
    self-ref 0·토글 배선) 추가.
  - **폼/버튼 가독성**: input/textarea/select/button 이 `color` 를 상속하지 않아
    다크에서 글씨가 검게 보이던 것 → 기본 `var(--text)` + placeholder `var(--muted)`.
  - 구조(HTML/JS 렌더·SSE·드로어 동작) 무변경 — 색상/토큰만. vanilla CSS, 의존성 0.
    (Phase 2 폴리시 — glass·타이포/여백 스케일·헤더 정리 — 는 후속.)

## [4.10.0] - 2026-06-26

### Added

- **같은 파일 다중편집 — 한 턴에 원본기준 배치 적용** — 연속된 같은-path
  `edit_file` op 들을 loop 이 묶어 **하나의 원본 read 기준**으로 함께 적용합니다
  (`_dispatch_edit_batch` → 순수함수 `apply_edits_batch`): 모든 ref 를 mutate 전에
  해석 → **overlap 사전거부** → 줄번호 내림차순 **bottom-up 적용** → **1회 쓰기**,
  **all-or-nothing**(한 편집이라도 overlap/해시불일치면 그 파일 무변경, 모델이 전부
  재시도).
  - **고친 문제**: 기존엔 op 하나씩 순차로 읽기→쓰기 하다 보니, 앞 편집이 줄을
    밀면 뒤 편집의 hashline ref(원본 기준)가 어긋나 `Hash mismatch at line N` 으로
    실패했음. 이제 모든 ref 가 같은 원본에 대해 해석돼 드리프트 자체가 사라짐 —
    모델은 ref 를 **마지막 read 기준 그대로**(줄번호 미보정) emit 하면 됨.
  - **프롬프트**: edit_file 가이드의 same-file 문구를 "턴을 나눠 re-read" → "한 턴에
    연속 op 으로, 겹치면 거부"로 **허용** 전환(강제 아님 — 안 따라도 동작, 하위호환).
  - 재사용: `fuzzy_verify_ref`/`format_diff`/`post_hook`. 단일 `tool_edit_file`
    경로·다른 파일·비연속 편집은 무변경(per-op). 중첩 `edits` 배열이 아니라 **flat
    op 의 루프 그룹핑**이라 27B 깨뜨린 nested-array 함정 회피. 외부 검증:
    NousResearch hashline·5-edit-strategies 벤치마크의 bottom-up 패턴과 수렴.

## [4.9.5] - 2026-06-26

### Fixed

- **`/sh`(+shell 도구)가 비-UTF-8 출력에서 UnicodeDecodeError 로 크래시하던 것**
  — `subprocess.run(text=True)` 가 stdout/stderr 를 strict UTF-8 로 디코드해,
  `git show HEAD`·바이너리 diff·라틴1 커밋 메시지 등 비-UTF-8 바이트가 섞이면 실행
  도중 `UnicodeDecodeError` raise(타임아웃 가드로도 못 잡힘). **bytes 로 받아
  `errors="replace"` 로 안전 디코드**하도록 세 경로 모두 수정: shell 도구
  (`tools/shell.py`), web `/sh`(`web/server.py::_handle_sh`), CLI `/sh`
  (`main.py::_run_shell_inline`). 잘못된 바이트는 `�` 로 치환, 유효한 부분은 보존.

## [4.9.4] - 2026-06-26

### Changed

- **다운로드 "All (whole workspace)" 체크박스 → 루트 행 체크박스로 통합** — 별도
  `All` 컨트롤을 없애고 트리 루트 행(`📁 /`)에 **체크박스**를 붙였습니다. 루트 체크 =
  워크스페이스 전체 다운로드(체크하면 하위 행을 dim). 이제 "체크 = 그 하위 전체
  다운로드" 가 모든 행에서 일관되고(루트도 일반 폴더처럼), 업로드 대상 선택과 함께
  루트가 트리의 한 행으로 완전히 통일됩니다. 백엔드(`{all:true}`) 무변경.

## [4.9.3] - 2026-06-26

### Changed

- **업로드 대상 모델 통일: 루트를 트리 행으로** — 폴더 재클릭 토글 해제와 ✕ 버튼을
  둘 다 제거하고, 트리 맨 위에 **`📁 / (워크스페이스 루트)` 행**(기본 선택)을 추가.
  이제 루트도 다른 폴더와 똑같은 트리 행이라 "어느 행이든 클릭 = 그 폴더로 업로드"
  하나로 통일 — 루트로 돌아가려면 루트 행을 클릭. (재클릭 토글이 펼치기와 겹쳐
  헷갈리던 것 + 루트만 특별 케이스였던 것 동시 해소.) 최상위 항목은 루트 아래로
  들여쓰기(depth 1).

## [4.9.2] - 2026-06-25

### Fixed

- **업로드 후 파일 목록이 드로어에 계속 남던 것** — 전부 성공하면 `✓ N개 업로드
  완료` 짧은 확인만 보여주고 **2.5초 뒤 자동으로 지웁니다**. 실패 항목이 있을 때만
  목록을 남겨(어떤 게 안 올라갔는지 봐야 하니) 유지. 드로어 재오픈 시에도 클리어.

## [4.9.1] - 2026-06-25

### Fixed

- **업로드 대상 폴더를 선택 취소할 방법이 없던 것** — 트리에서 폴더를 클릭하면
  "⬆ 업로드 대상" 으로 지정되는데 루트로 되돌릴 길이 없었음. 두 가지 추가: 대상
  표시 옆 **✕ 버튼**(클릭 시 루트로 리셋), **같은 폴더 다시 클릭 시 토글 해제**.

## [4.9.0] - 2026-06-25

### Added

- **디렉토리(폴더) 업로드** — 📁 드로어에 **폴더를 드래그-드롭**하거나 `폴더` 버튼으로
  선택하면 **하위 구조를 보존**해 재귀 업로드합니다(중간 디렉토리는 서버가 자동 생성).
  - 백엔드 `POST /api/workspace/upload` 의 `name` 이 이제 대상 `path` 기준 **상대경로**
    (`mydir/sub/a.c`)를 허용 — 단일파일(`a.txt`)은 그대로. 보안: 세그먼트별
    `..`/빈/절대/백슬래시 거부 + `_safe_workspace_path` 로 resolve 후 워크스페이스
    하위 재검증(traversal 가드를 완화한 게 아니라 **경로 단위로 재구성**), 그 다음
    `parent.mkdir(parents=True)`.
  - 프런트: 드롭은 `DataTransferItem.webkitGetAsEntry()` 로 디렉토리 트리를 재귀 walk
    (entry 는 drop 이벤트 중 동기 캡처), 선택은 `webkitdirectory` 인풋의
    `webkitRelativePath` 사용. 둘 다 파일별 1요청으로 상대경로와 함께 업로드.
  - e2e 실측: `src` 폴더로 `mydir/sub/b.c` 등 중첩 생성 + `a/../../etc` traversal 거부.

## [4.8.0] - 2026-06-25

### Changed

- **워크스페이스 파일 UI 통합: 📥 download + 📎 upload → 📁 하나** — 헤더 아이콘이
  📁 하나로 합쳐지고(📤 export 는 별개 유지), 클릭하면 기존 다운로드 트리 드로어가
  열려 **다운로드와 업로드를 한 곳에서** 합니다. 다운로드는 그대로(체크박스 선택 →
  ⬇ zip, 전 브라우저·디렉토리). 업로드는 **드로어 안으로 드래그-드롭/선택** →
  업로드되며, 위치는 **트리에서 클릭한 폴더**(하이라이트 + "⬆ 업로드 대상" 표시,
  미선택 시 루트)로 갑니다. 업로드 후 트리 자동 갱신. 드래그-아웃 다운로드는
  브라우저 제약(Chromium·단일파일)으로 미채택 — zip 버튼이 보편 경로. 백엔드
  엔드포인트(tree/download/upload) 무변경, 프런트 통합(별도 upload 드로어·IIFE 제거).

## [4.7.1] - 2026-06-25

### Fixed

- **web edit_file 카드가 `(0 edits)` 로 표시되던 것** — edit_file 이 flat-native
  (한 op = `{path, op, pos, end?, lines?}`, `edits` 배열 없음)로 바뀌었는데
  프런트 액션 카드가 옛 `parsed.edits.length` 를 읽어 **항상 0** → `(0 edits)`.
  이제 flat 편집의 **op + 대상 ref** 를 표시(예 `app.py (replace 2#KT)`,
  범위는 `(delete 2#KT..5#AB)`). 레거시 `edits[]` 배치는 카운트로 폴백. CLI(minimal)
  은 영향 없음(편집 카운트 미표시). 회귀 가드: app.js 에 `editCount` 잔존 금지.

## [4.7.0] - 2026-06-24

### Added

- **워크스페이스 파일 업로드 (📎)** — web 헤더의 📎 버튼으로 드로어를 열어
  **파일을 드래그-드롭하거나 선택**하면 워크스페이스로 업로드됩니다(다운로드 📥 의
  대칭). 대상 디렉토리 입력칸(비우면 루트, `src` 등 하위), 파일별 업로드 결과 표시
  (✓ 경로·덮어쓰기 여부). `POST /api/workspace/upload?name=&path=` — body=raw 파일
  바이트(파일당 한 요청, **python-multipart 의존성 0**). WRITE 라 다운로드보다 가드
  강함: 파일명 경로성분 거부(traversal), 대상 경로 `_safe_workspace_path` 하위+기존
  디렉토리만, 파일당 `_MAX_UPLOAD_BYTES`=50MB 초과 413, 토큰 인증, 덮어쓰기 허용+보고.
  드로어 open/close·backdrop 은 다운로드 패턴 재사용, IIFE 격리.

## [4.6.2] - 2026-06-24

### Fixed

- **빌트인 에이전트/스킬이 wheel 에 번들 안 되던 것** — `[tool.setuptools.package-data]`
  가 `default_models.json` + `web/static/*` 만 선언해, **`.md` 인 빌트인 에이전트
  (reviewer/explorer)·스킬(create-agent/create-skill/create-team/plan)이 pip 설치
  wheel 에서 통째 누락**됐음. editable 설치(`pip install -e .`)는 소스 트리에서 직접
  읽어 안 드러났으나, **wheel 설치 사용자는 auto-review 의 reviewer 를 못 찾아 동작
  안 함**(+ 빌트인 스킬 전부 사라짐). package-data 에 `agents/builtin/**/*.md` +
  `skills/builtin/**/*.md`(중첩 reference 디렉토리 포함) 추가, build-system 을
  `setuptools>=62.3`(재귀 `**` glob 지원)으로 상향. wheel 검증: 빌트인 10개 .md 전부
  번들 확인. 회귀 가드(`tests/test_packaging.py`) — 디스크의 모든 빌트인 .md 가
  package-data 패턴에 커버되는지 검사(누락 시 fail).

## [4.6.1] - 2026-06-23

### Fixed

- **`web --host <ip>` 새 인스턴스가 이미 도는 서버와 같은 포트를 잡아 충돌하던 것**
  — 다른 인스턴스가 `0.0.0.0:8080`(예: `--resume` 세션)에 떠 있을 때 `--host <ip>`
  로 새 세션을 시작하면 `pick_port` 가 8080 을 **여전히 free 로 판정**(`SO_REUSEADDR`
  bind 프로브가 macOS/BSD 에서 특정-IP bind 를 wildcard 리스너와 공존 허용 →
  false-positive) → 두 서버가 같은 포트 경합. `_port_has_live_listener`(connect
  프로브)를 bind 프로브 **앞에** 추가 — 라이브 리스너가 응답하면 ephemeral 포트로
  fallback. connect 는 실제 클라이언트처럼 라이브 점유와 TIME_WAIT 잔재(재사용 가능)를
  구분하므로, 재시작 시 자기 포트 재확보(`SO_REUSEADDR`)는 그대로 유지. 실측: 0.0.0.0:8080
  점유 중 새 `--host <ip>` 세션이 이제 `<ip>:50048` 같은 ephemeral 로 정상 기동.

## [4.6.0] - 2026-06-22

### Fixed

- **auto-review 토글이 브라우저 간 동기화 안 되던 것** — 토글 *상태*(서버
  `_auto_review`)는 모든 브라우저에 공유돼 동작은 일관됐으나, *버튼 표시*는
  클라이언트 로컬이라 A 가 켜도 B 의 버튼은 `off` 로 남아 "내 화면은 off 인데
  리뷰가 돈다"는 혼란이 있었음. `set_auto_review` 가 이제 sticky 로 broadcast →
  모든 브라우저 버튼이 실시간 동기화 + 재접속/새로고침 시 snapshot 으로 복원.

### Changed (추상화)

- **Sticky-state 레지스트리 (`set_sticky` / `_sticky`)** — "단일 서버 값을 라이브
  브로드캐스트 + 새 connection snapshot 에 재생"하는 패턴이 4번 반복되던 것
  (`_latest_ready`/`_latest_worker_state`/`_latest_token_usage`/`_latest_queue`
  슬롯 + `register_connection` 의 반복 if)을 한 표면으로 통합. 멤버 5개(+auto_review).
  `position`('prepend'|'append')으로 snapshot 위치 보존(ready=prepend, 나머지
  append). 동작 동일 — snapshot 순서·latest-wins·재접속 복원 invariant 회귀
  테스트로 고정. 다음 동기화 상태 추가 = `set_sticky` 한 줄.

## [4.5.3] - 2026-06-21

### Fixed

- **auto-review 결과 카드가 resume 후 사라지던 것** — v4.5.2 의 verdict 카드는
  `renderer.observation`(SSE emit)만 호출해 **history.jsonl 에 안 남아** resume 시
  재생되지 않았음(라이브≠resume 불일치 — 코드베이스의 "live card == ctx == resume"
  invariant 위반). `record_review_observation(ctx, ...)` 추가 — loop 의 관찰 레코드
  형태(`{role:user, tool:"auto-review", success, content:"Observation: …"}`)로
  `ctx.add` 해 history 에 남기고, `_review_render` 가 emit + record 둘 다 호출.
  `replay_from_history` 가 이 레코드를 observation 카드로 재생 → **resume 후에도
  리뷰 통과/거절 결과가 보임**. ctx None(CLI/pre-session)은 no-op.

## [4.5.2] - 2026-06-21

### Fixed

- **auto-review verdict 가 메인 대화창에 안 보이던 것** — reviewer 의 판정
  (ACCEPT/REJECT)이 **delegate 그룹 카드 안에만** 있어, 특히 ACCEPT 면 메인 흐름에
  아무 흔적이 없어 "complete 후 그냥 끝난" 것처럼 보였음(실측: 5-자료구조 세션이
  1라운드 ACCEPT 했는데 메인엔 verdict 0). `run_auto_review` 에 render 콜백을 실제로
  배선해 각 라운드를 **메인 observation 카드**(`tool_name="auto-review"`, ✓/✗)로
  표시: 리뷰 시작·`✅ accepted`·`❌ changes requested + 피드백`. delegate 카드의
  상세 과정은 그대로, 결론만 메인에 추가.

## [4.5.1] - 2026-06-21

### Fixed

- **멀티-op 합본 관찰 라벨 run-length 압축** — 한 턴에 같은 도구를 여럿 쓰면 합본
  관찰의 tool 라벨이 `shell+write_file+write_file+…×12`(137자)로 길어져 터미널 줄을
  넘쳤음. 연속 동-도구를 `tool×N` 으로 압축(`shell+write_file×12`, 19자). origin
  (`_combined_tool_label`, loop)에서 고쳐 CLI·web 카드·history `tool` 필드·
  read_context 가 모두 일관되게 짧아짐. 순서 보존(비인접 반복은 별도 run).

## [4.5.0] - 2026-06-21

### Added

- **Auto-review (web 토글) — complete 후 리뷰 에이전트 자동 검증 (PR2)** — 헤더의
  `🔍 Review` 토글을 켜면, 최상위 chat 의 모델이 `complete` 한 직후 **reviewer
  빌트인 에이전트**(`agents/builtin/reviewer.md`)를 자동 delegate 해 작업이 원
  요청을 실제로 충족하는지 검증하고, **accept 할 때까지** 반복합니다(reject 면
  reviewer 피드백을 메인 에이전트에 주입 → 재작업 → 다시 complete → 재리뷰).
  - **모델 자발성에 의존 X** — 제거한 `ready_for_review`(자발 호출, 사용률 0)의
    대체. reviewer 는 독립 시각으로 파일을 실제로 읽고/빌드해 검증(요약 불신).
  - **loop 무변경** — reviewer 는 평범한 delegate, verdict 는 그 complete 결과에
    심긴 시그니처(`VERDICT: ACCEPT` / `VERDICT: REJECT\n<피드백>`)를 worker 가
    파싱(`agent_cli/review.py`). 파싱은 관대(case-insensitive·마지막 매치), 형식
    실패 시 기본 REJECT(+raw 피드백, 품질 우선).
  - **종료 = accept 또는 토글 off** (safety cap 없음 — 사용자가 토글로 제어). 매
    라운드 토글을 라이브로 재확인하므로 도중에 꺼도 즉시 멈춤. 토글 off 면 complete
    은 리뷰 없이 그대로 종료.
  - **재귀 없음**: `@agent`/`/skill` 로 시작한 작업·delegate/skill 내부 complete·
    reviewer 자신의 complete 에는 적용 안 됨(auto-review 는 worker chat 경로 1곳).
    reviewer 도 delegate 라 "리뷰어를 리뷰"하는 무한재귀가 구조적으로 차단.
  - web 전용(CLI 토글 UI 없음). `POST /api/auto_review {enabled}`.

## [4.4.0] - 2026-06-21

### Removed

- **`ready_for_review` 가상 도구 제거 (PR1)** — 모델이 complete 전에 자발적으로
  호출해 자기 작업을 검토하라는 도구였으나, **실전에서 사용률 사실상 0**(297레코드
  긴 세션에서 0회). 모델은 가치 있는 self-review 를 자발적으로 안 함(nudge·write/edit
  가이드와 같은 compliance 한계). 도구 표면(virtual.py)·loop 디스패치 분기·registry
  `_ALWAYS_INCLUDE`·3개 wire format 의 format-rules 예시·react payload-hoist·프롬프트
  문구·explorer 에이전트 참조를 모두 제거. **대체 = 후속 auto-review**(complete 후
  옵션 토글로 리뷰 에이전트를 자동 delegate, 모델 자발성에 의존 X — PR2).
  - 리뷰 컨텍스트 빌더(`_build_review_observation`/`_format_tool_calls_for_review`)는
    auto-review 가 재활용하므로 **보존**.
  - 옛 세션에 `ready_for_review` 관찰 레코드가 있어도 resume 시 일반 관찰로 렌더
    (크래시 없음). 도구 제거라 SemVer minor.

## [4.3.0] - 2026-06-21

### Changed

- **write_file 작은-overwrite 관찰: hashline echo → diff (nudge 와 통일)** —
  write_file 이 기존 파일을 덮어쓰는데 변경률 < 30%(= v4.2.0 nudge 와 **같은
  임계**)면, 관찰 echo 를 파일 전체 hashline 덤프 대신 **바뀐 줄만의 unified
  diff** 로 보여줍니다. 하나의 판정(`_small_overwrite_analysis`)이 nudge 텍스트와
  diff-vs-hashline echo 를 **함께** 몰아, 정확히 churn 케이스(작은 변경을 통째
  재작성)의 echo bloat 만 ~diff 크기로 축소. nudge 가 *"~N% 만 바뀜, edit_file
  써"* 라고 말하고 diff 가 **그 바뀐 줄을 정확히 보여줘** 교육적으로 페어링.
  - 신규 파일·진짜 전면 재작성(≥30%)은 **hashline echo 유지**(write→edit 직결
    보존; diff 가 ≈ 전체라 무용). 동일-내용 재작성(0%)은 빈 diff → 저장 헤더만.
  - **observation-side 라 mimicry 위험 0**(action 무변형), write 자체·history·
    디스크 모두 무손실. `format_diff`(edit_file 과 동일) 재사용.

## [4.2.0] - 2026-06-20

### Added

- **write_file 작은-overwrite 런타임 넛지 (B1)** — write_file 이 **기존 파일을
  덮어쓰는데 바뀐 줄이 30% 미만**(작은 변경)이면, 관찰 끝에 한 줄 넛지를 붙여
  다음엔 edit_file 을 쓰도록 유도: *"~N% of lines changed (M/total) … edit_file
  costs only the changed lines — re-writing re-sends every line into context
  each turn."* **쓰기는 정상 수행**(allow + nudge, block 아님)하고 넛지는 도구
  관찰에 실려 context 로 들어감(observation-side → mimicry 위험 0). 신규 파일·
  빈 파일·진짜 전면 재작성(≥30%)에는 넛지 없음. 판정(`_rewrite_nudge`)은 쓰기
  **직전** 옛 내용으로 difflib 변경률 계산(쓰기 후엔 옛 내용이 사라짐). 임계
  `_REWRITE_NUDGE_RATIO=0.30` (실측 churn: 작은 편집 2-3% vs 전면 100%+). 정적
  프롬프트 가이드([4.1.2])가 못 막는 실제 실수 순간에 맥락 피드백.

## [4.1.2] - 2026-06-20

### Changed (prompt)

- **edit vs write 가이드 승격 + context-패널티 프레이밍** — 기존 파일의 부분
  변경 시 write_file 통째 재작성 대신 edit_file 을 쓰라는 지침을, edit_file 인라인
  가이드의 "Constraints" 괄호 속에 묻혀있던 것에서 **독립 규칙으로 끌어올리고**,
  write_file 도구 description 도 같은 메시지로 갱신. 핵심은 **"너에게 손해" 프레이밍**:
  파일을 재작성하면 (write 본문 + hashline echo 로) 매 턴 모든 줄이 context 에
  두 번 재공급되어 추론 공간을 잠식하고, edit 은 바뀐 줄만 비용. (실측 동기:
  한 세션에서 250줄 파일을 9줄/7줄 바꾸려 통째 재작성한 케이스 — 이미 있던 지침을
  모델이 무시. 효과는 단발 task A/B 로는 미검증(천장 효과/조건 미재현) — 무해한
  개선으로 반영, 진짜 churn 차단은 후속 런타임 넛지에서.)

## [4.1.1] - 2026-06-20

### Changed (정리, 동작 동일)

- **C1**: `render/minimal._CHARS_PER_TOKEN = 4` 로컬 상수 제거 → 스트리밍 "~N
  tokens" 카운터가 `estimate_tokens`(chars/4 단일 출처)를 직접 사용. `4` 가 두
  곳에서 어긋날 footgun 제거. (render→context→manager→render 가 load-time 순환이라
  web.py 처럼 **lazy import** — top-level 불가.)
- **C2**: `_call_llm` 의 매직 비율 `* 0.8`(예방 압축 target·오버플로 복구 target
  두 곳)을 명명 상수 `_COMPACTION_TARGET_RATIO` 로. manager 의 `_COMPACTION_
  THRESHOLD_RATIO`(0.9=트리거)와 구분되는 "목표=가용분 80%" 의도 명확화.

## [4.1.0] - 2026-06-20

### Added

- **`TokenUsage.total_input_tokens` property** (B1) — `input_tokens +
  cache_creation_input_tokens + cache_read_input_tokens` = 실제 프롬프트 점유량.
  `input_tokens` 만은 Anthropic prompt cache 분을 **제외**하므로, "컨텍스트가
  얼마나 찼나"를 뜻하는 곳(budget reconcile·ctx% readout)은 이 property 를 써야
  함. omlx 등 캐시 없는 provider 는 cache=0 이라 `== input_tokens`. loop 의
  reconcile 인라인 합산을 이걸로 대체(동작 동일).

### Fixed

- **top-bar ctx% 가 Anthropic prompt-cache 적중 시 과소표시되던 것** (C3) —
  `_build_token_stats` 의 `"in"` 을 `usage.total_input_tokens`(캐시 포함 전체
  점유량)로 변경. 이전엔 bare `input_tokens`(캐시 제외)라 캐시 적중 세션에서
  ctx% 가 실제보다 낮게 표시됐음. `in_speed` 는 prefill 이 비캐시분만 처리하므로
  bare `input_tokens` 유지, `cache_read/write` 는 별도 내역. omlx(캐시 0)는 무영향.

### Changed

- **manager `_sum_message_tokens(messages)` 헬퍼** (B2) — `sum(_estimate_message_
  tokens(...))` 가 5곳에서 반복되던 것을 단일 표현으로 통합(resume 복원·compaction
  evict·force_fit). 동작 동일.

## [4.0.2] - 2026-06-20

### Removed (dead code)

- `context.overflow.check_preemptive_overflow` + `context.token_estimator.
  estimate_tokens_from_messages` (+ exports, `OVERFLOW_RESERVE_TOKENS` 상수, 테스트)
  — 프로덕션 호출 0(test-only). 호출-전 오버플로 가드는 `ContextManager.ensure_within`
  (깊은 `_estimate_message_tokens`)으로 대체됐고, 이 죽은 경로의 얕은
  `estimate_tokens_from_messages`(content 만 카운트)는 manager 의 깊은 추정과
  **불일치**했음 — 제거로 그 불일치도 소멸. `overflow.py` 는 이제 내부 의존성 0
  (순수 에러-문자열 패턴). 동작 변경 없음.

## [4.0.1] - 2026-06-19

### Removed (dead code)

- `input_history.make_prompt` (test-only, superseded by `read_rich_input`).
- `code_index.store.IndexStore.get` (no caller).
- `DelegateResult.files_read`/`files_modified` (never populated).
- `build_system_prompt[_sections]` 의 죽은 `session_id` 파라미터 (기능은 진작
  `session_dir` 로 대체됐고 본문 미사용; 호출부 전부 keyword 라 안전 제거).
- `_handle_ask` 의 중복 `get_renderer` import.

### Changed (dedup, no behavior change)

- `ModelCapabilities` → models.json entry 직렬화를 단일 `capabilities.caps_to_entry()`
  로 통합 (runtime-probe save 와 setup-wizard save 가 필드 목록을 공유 — drift 방지).
- `code_index` 의 반복 가드를 로컬 `_require()`/`_validate_kind()` 헬퍼로 통합
  (~10개 "X is required for mode" + 3개 kind 검증).

전부 내부 정리 — 동작/CLI/설정 변경 없음. 전체 테스트 통과. (Python-hook 서브시스템,
wire-format·code_index 언어별 self-contained 중복, latent seam 들은 의도적으로 보존.)

## [4.0.0] - 2026-06-19

코드 변경 없는 **버전 정정** 릴리스 — v3.14.0~v3.16.1 에 걸쳐 누적된 **하위호환
파괴를 SemVer MAJOR 로 공식화**합니다. 기능/동작은 v3.16.1 과 동일합니다.

### BREAKING

- **v3.14.0 이전 세션 중 spill 이 발생한 것은 resume 불가** — v3.14.0 에서 과대
  출력 spill 서브시스템을 제거하면서, 그 시절 세션의 history.jsonl 에 남은
  `content={"spill":true,"output":[...]}` (dict) 관찰 레코드를 더는 처리하지
  못합니다. 그런 세션을 `--resume` 하면 매 턴 `_convert_observation` 의 `join`
  에서 `TypeError: sequence item …: expected str instance, dict found` 로
  크래시합니다. **해결책**: 해당 옛 세션을 resume 하지 말고 새 세션으로 시작
  (`.agent-cli/sessions/<id>` 삭제). v3.14.0 이후 생성된 세션은 영향 없음.
  - 호환을 코드로 복구(레거시 dict 관용 가드)하는 대신 MAJOR 로 표기하기로 결정
    — on-disk/history 포맷 변경이 옛 세션 resume 를 깨면 MAJOR 라는 기준 적용.

## [3.16.1] - 2026-06-19

### Fixed

- **write/edit action_input 본문 elide revert (마커 mimicry → 파일 손상)** —
  v3.16.0 의 write_file/edit_file `render_action_input_for_context` override 를
  제거. 재공급분에서 자기 write 가 `<…elided…>` 마커로 보이자 **모델이 그 마커를
  파일 본문으로 모방(mimicry)** 해 write_file 이 100B 마커를 디스크에 저장(실측:
  avltree.h/redblacktree.h 가 마커로 손상; 모델은 `shell` heredoc 으로 우회해
  겨우 복구). 본문은 다시 재공급 시 verbatim. **교훈**: 모델 자신의 출력(action)을
  가짜로 재공급하면 모방 위험 — 관찰(도구 결과) nudge 는 안전하나 action elide 는
  아님. `render_action_input_for_context` seam·`_context_view` 는 **identity 기본
  으로 유지**(미래용 latent, 동작 무영향). action_input bloat 는 미해결로 둠.

## [3.16.0] - 2026-06-19

### Changed

- **write_file/edit_file action_input 본문 재공급 elide (always)** — v3.15.0 에서
  깐 `render_action_input_for_context` seam 을 write_file(`content`)·edit_file
  (`lines`)이 override. 어시스턴트 turn 이 매 턴 LLM 에 재공급될 때 본문을 op
  모양 유지한 채 마커(`<N lines / NB written to PATH — read_file to view>`)로
  **항상 치환** — 파일은 디스크에 있고 관찰이 이미 쓰기를 확인했으므로 큰 본문을
  매 턴 재공급하는 건 context 낭비(추론 공간 잠식). `_context_view` 가 render +
  estimate 양쪽에 적용해 재공급=예산 카운트 일관. **history.jsonl 은 무손실**
  (seam 은 복사본에만 작용 — resume·read_context·audit 충실). observation echo
  트림(`render_observation` override)은 미포함(후속).

  ⚠️ 마커 mimicry(모델이 과거 턴의 `<elided>` 를 보고 본문 대신 마커를 emit)는
  유닛으로 못 잡으므로 라이브 omlx 세션 검증이 필요. 관측 시 fallback = "최근
  turn 본문 유지, 이전만 elide".

## [3.15.0] - 2026-06-19

### Added

- **도구별 action_input 컨텍스트-뷰 seam (`Tool.render_action_input_for_context`)**
  — `render_observation`(관찰 측)의 대칭(action 측): 어시스턴트 turn 이 매 턴
  LLM 에 **재공급**될 때 그 도구의 action_input 표현(기본 **identity**). 큰 본문
  인자(write_file `content`, edit_file `lines`)를 op 모양은 유지한 채 마커로
  elide 할 seam — 파일은 디스크에 있으니 본문을 매 턴 재공급할 필요가 없음. manager
  `_context_view(message)` 헬퍼가 **render(`_to_natural_language`)+estimate
  (`_estimate_message_tokens`) 양쪽**에서 consult(재공급=카운트 일관), 항상 복사본에만
  작용해 history.jsonl·cache 는 충실. **이번 커밋은 seam 만 깔며 기본 구현이
  identity 라 동작은 기존과 바이트 동일** — write/edit override + 라이브 mimicry
  검증은 후속 튜닝.

## [3.14.0] - 2026-06-19

### Changed

- **과대 도구 출력: 청크-spill → 거절+nudge (단순화)** — 도구 관찰(observation)이
  **컨텍스트 윈도우의 1/10**(`loop._oversized_cap`)을 넘으면, 이전엔 무손실 청크로
  history 에 보관하고 read_context `json_extract` 로 회수했었음. 이제 전체 출력을
  **어디에도 넣지 않고 "좁히라"는 nudge**(`_render_oversized_nudge`)로 거절합니다 —
  호출 자체는 성공. 거대 출력은 추론 공간을 잠식해 응답 품질을 떨어뜨리므로, 모델을
  라인범위/심볼/`LIMIT`/`grep`/`tee→read_file` 같은 surgical 회수로 자연스럽게
  유도합니다(전체가 꼭 필요하면 파일로 빼서 부분 조회). spill 의 보관-회수 기계
  (`_maybe_spill`/`_spill_view`/`_chunk_text_by_tokens`/`_build_spill_guide`,
  `content={"spill":...}` 레코드, read_context json_extract 회수)를 전부 제거 →
  `ctx.add` 는 순수 저장. 사용자/어시스턴트 메시지는 캡 대상 아님(의도적 입력·
  모델 자신의 출력).

- **read_context 결과 VERBATIM 반환 (트렁케이트 버그 수정)** — `_cell` 이 모든
  셀을 200자로 절단하고 `" ".join(s.split())` 로 개행·공백을 뭉개던 동작을 제거.
  이 때문에 spill 청크를 `json_extract` 로 회수해도 컨텍스트엔 200자로 잘리고
  개행이 파괴된 조각만 들어가던 버그가 있었음. 50행 cap(`_MAX_ROWS`)도 제거 —
  결과 크기는 위의 과대 출력 캡이 관장하고, 모델은 `LIMIT`/`substr` projection 으로
  작게 유지(스캔→전체 fetch 패턴). spill 전용 `content` 컬럼도 제거.

### Added

- **도구별 추상화 표면 2개 (`Tool`)** — `Tool.render_observation(result, args)`
  (도구 결과 → 관찰 본문 렌더, 기본=성공 `output`·실패 `error`)와
  `Tool.apply_oversized_cap: bool = True`(과대 출력 캡 적용 여부, 도구별 opt-out).
  loop `_tool_observation` 이 결과→관찰 seam 에서 둘 다 consult. 향후 write/edit
  echo 트림 등 도구별 튜닝의 진입점(현재 기본 구현은 종전 동작과 동일).

## [3.13.0] - 2026-06-19

### Added

- **Anthropic 모델 capability 런타임 추론** — 지금까진 openai 만 런타임 probe 가
  있고 anthropic 은 레지스트리/보수적 기본값(4096)에 의존했음. 이제 anthropic 도
  context window·thinking·structured-output 을 런타임 probe. probe 오케스트레이션을
  **공유 `_detect_capabilities(model, transport)`** 로 추출하고 **transport 만
  provider별**(OpenAI=`/chat/completions`·Bearer, Anthropic=`/messages`·
  `x-api-key`+`anthropic-version`·`content[].text`)로 분리 — 로직 중복 없음.
  Anthropic: context는 `/models` 메타(omlx) → `/messages` overflow probe → 128K
  폴백, structured 는 프롬프트-only JSON 검사(strict 항상 False), thinking 은
  `<think>` 태그 탐지. (`_detect_openai_capabilities` 는 thin wrapper 로 유지 —
  기존 동작/테스트 parity.)

### Added

- **setup 마법사가 Anthropic 도 모델 목록을 보여줌** — 지금까진 OpenAI 호환만
  `/v1/models` 로 목록·선택을 제공하고 Anthropic 은 수동 입력이었음. 이제 둘 다
  `/v1/models` 로 자동 탐색해 번호로 선택(실패 시 수동 입력 폴백). `_list_models`
  가 provider별 인증 헤더를 보냄(OpenAI=`Authorization: Bearer`, Anthropic=
  `x-api-key`+`anthropic-version`); 응답 `data[].id` 는 동형. omlx 가 두 API 를
  같은 모델로 서빙하고 실 Anthropic 도 GET /v1/models 를 지원해 양쪽 동작.
  (`_list_openai_models`→`_list_models`, `_select_openai_model`→
  `_select_model_from_list` 로 공유화.)

### Added

- **Prompt Inspector 가 첫 메시지 전에도 채워짐** — 지금까지 첫 LLM 호출이 있어야
  스냅샷이 잡혀 인스펙터가 비어 있었음:
  - **resume 즉시 대화 표시**: `/api/debug/prompt` 가 시스템 스냅샷이 없어도(메인
    스코프) ctx 에 복원된 메시지가 있으면 동적 섹션만이라도 반환(`ok=False` 게이트
    완화). resume 후 드로어를 열면 복원된 대화·관찰이 바로 보임.
  - **시작 즉시 시스템 프롬프트 표시**: web 시작 시 `capture_startup_system_prompt`
    가 정적 시스템 프롬프트를 미리 빌드·캡처(첫 메시지 전에 인스펙터 채움). `Hook:`
    동적 섹션은 첫 `PreLLMCall` 후 채워지고, 첫 LLM 호출이 스냅샷을 덮어씀.

### Added

- **Prompt Inspector 가 동적 컨텍스트(대화·관찰)도 표시** (Phase A, 읽기 전용) —
  지금까지 정적 시스템 프롬프트만 보여주던 인스펙터가, 그 아래
  `── 동적 컨텍스트 (대화 · 관찰) ──` 구분선과 함께 **현재 컨텍스트 윈도우에 든
  메시지**(`ctx.get_messages()` 의 system 제외분 — 대화·관찰·요약·파일목록)를
  메시지별 섹션으로 보여줍니다. LLM 이 실제로 받는 전체 입력을 검사 가능
  (메인 스코프 한정; 서브에이전트 스코프는 system-only). spill 레코드면 guide 표시.
  - 구현: `WebServer` 가 live `ctx` 를 받아 `GET /api/debug/prompt`(메인 스코프)에
    `_dynamic_context_sections(ctx)`(`kind="dynamic"`)를 덧붙임. **기존 sections
    파이프라인·프론트 아코디언을 그대로 재사용 — 새 추상화 0**(새 엔드포인트/렌더러
    메서드/콜백 없음, `kind` 필드 1개 + 순수 헬퍼 1개 + 프론트 구분선만).

## [3.9.3] - 2026-06-18

### Fixed

- **토큰 추정이 멀티-op(`ops`) assistant 레코드 내용을 안 세던 버그 수리** —
  `_estimate_message_tokens` 가 content/thought/top-level action_input 만 세고
  md_array(기본 포맷)의 `ops` 안에 든 action·action_input·complete result 를
  전부 누락했음 → **모든 assistant 턴이 thought 만 카운트**(예: write_file 의 큰
  content 인자나 긴 complete 결과가 예산 추정에서 통째로 빠짐). 결과적으로
  `ensure_within` 의 예방적 압축 판단이 과소추정돼 늦게 트리거(서버 reconcile/
  force_fit 로 사후 보정은 됐으나 부정확). 이제 `ops` 를 순회해 각 op 의
  action+action_input 을 카운트. (md_array 가 기본이 될 때 `_to_summary_text`·
  `_file_extract` 는 ops 처리로 고쳤으나 `_estimate_message_tokens` 는 누락됐던 것.)

### Fixed

- **세션 요약/리스팅이 spill 레코드에서 크래시하던 버그 수리** (`AttributeError:
  'dict' object has no attribute 'startswith'`). spill 레코드의 `content` 가 dict
  인데, raw history 를 읽는 일부 소비자가 여전히 문자열로 가정했음:
  `recent_exchanges`(resume 미리보기·`sessions` 목록 — 실제 크래시 지점),
  `_session_title`(read_context 세션 목록), delegate `_extract_last_actions`(서브
  에이전트 관찰 스크랩). 셋 다 `_spill_view` 로 guide 문자열을 보도록 수리. (이전
  라운드에서 manager 소비자·web replay 는 처리했으나 이 세 경로를 놓쳤음.)

### Fixed

- **spill 의 guide/청크가 긴 줄(1MB 단일-줄 파일)에서 윈도우를 초과하던 회귀 수리** —
  v3.9.0 의 spill 은 head preview(30줄)와 청크를 **라인 기준**으로 잘라서, 줄바꿈이
  거의 없는 출력(예: `read_file` hashline 으로 받은 1MB 단일 줄 파일)에서는 (a) guide
  head 가 그 한 줄을 통째로 포함해 **guide 자체가 262K 토큰**(윈도우 초과)이 되고
  (b) 청크 하나가 1MB(262K 토큰)가 되어, `tokens_after=0` 캐시 비움이 재발했음.
  이제 **청크·guide head 모두 문자(char) 기준**: `_chunk_text_by_tokens` 는 ~50K
  토큰(±200K자) 창에서 줄경계를 선호하되 **긴 줄은 하드분할**하고, guide head 는
  `_SPILL_HEAD_TOKENS`(500)로 하드캡. 실측: 1MB 단일-줄 → spill 레코드 추정 599토큰
  (이전 262K), 청크 6개 각 ≤50K, 무손실.

## [3.9.0] - 2026-06-18

### Fixed

- **단일 도구 출력이 컨텍스트 윈도우를 넘겨 압축을 깨뜨리던 버그 수리** — `find` /
  `code_index` 같은 한 번의 거대 출력(실측 800K 토큰)이 (a) 캐시 토큰을 윈도우
  이상으로 부풀리고, (b) 압축 evict 가 dynamic 전체를 먹어 `tokens_after=0`(캐시
  비움·최신 메시지 손실), (c) 요약 호출 자체를 윈도우 초과로 밀어넣던 문제.

### Added

- **과대 도구 출력 spill (무손실 청크 + 회수)** — 관찰 출력이 50K 토큰을 넘으면
  `ctx.add` 단일 지점에서 청크 분할해 `content = {"spill": true, "output":
  [guide, chunk1, ...]}` 로 저장. **컨텍스트엔 guide(output[0])만** 들어가고(토큰
  회계·LLM·요약·분류 모두 guide 기준) 전체 청크는 history.jsonl 에 **무손실 보존**.
  회수는 read_context 의 새 `content`(JSON) 컬럼 + `json_extract`:
  `SELECT json_extract(content,'$.output[N]') FROM history WHERE turn=T`.
- 어떤 단일 메시지도 윈도우를 넘지 않으므로 압축 evict·요약 호출이 항상 윈도우 안.

### Changed

- **관찰 렌더를 단일 지점(`_append_observation`)으로 통합 — "저장한 것을 보여준다"**.
  관찰 카드는 이제 ctx 에 저장된(spill 적용) 값으로 렌더되어 라이브·재접속·resume
  이 일관(거대 출력은 guide 카드). 부수적으로 multi-op 턴의 관찰 *결과*는 turn 끝에
  합본 1카드로 표시(action 카드는 op별 라이브 유지) — resume 이 이미 보여주던 모습과
  동일. 회복(recovery) 경로는 `render_recovery` 가 이미 렌더하므로 중복 안 함.

### Changed

- **compaction 요약 프롬프트를 agentic-resume 지향으로 정교화** — 기존 4-clause
  (intent/actions/decisions/outcomes) 대신 **구조화 섹션**(TASK / STATE / DONE /
  PENDING / DECISIONS / FAILURES / FACTS, 빈 섹션 생략)을 요청. 에이전트가 요약만
  으로 작업을 이어가야 하므로 **남은 작업(PENDING)·실패한 시도(FAILURES)·verbatim
  식별자(FACTS: 경로/명령/에러 문자열)** 보존 + "transcript 에 있는 것만, 지어내지
  말 것" 규칙을 추가. 재귀 병합은 "same section headings" 로 구조 유지.
  실세션 검증(Qwen3.6-27B): 구조 준수 + 실제 `AttributeError` 실패를 verbatim
  포착, 6.4K→2.3K자 압축.

## [3.7.1] - 2026-06-17

### Fixed

- **카드 시각이 본문 글씨와 겹치던 문제 수리** — absolute 배치된 모서리 시각이
  전폭 텍스트(assistant thought/final, error, user bubble)의 첫 줄 위에
  올라타던 것을, 해당 카드 상단에 거터(padding-top)를 확보해 본문이 시각
  아래에서 시작하도록 조정. (v3.7.0 CSS 회귀.)

## [3.7.0] - 2026-06-17

### Added

- **웹 카드에 시각 표시** — 각 대화 카드(user/assistant/observation/error)
  모서리에 발생 시각을 `YYMMDD HH:MM:SS` 로 표시(마우스 hover 시 전체 날짜+밀리초
  tooltip). `_emit` 단일 fan-out 지점에서 모든 이벤트에 server-stamp `ts` 를
  부착하므로 **delegate/skill 내부 카드까지 자동 커버**.
  - **resume 시각 보존**: `--resume` 로 재생되는 카드는 `replay_from_history` 가
    history record 의 원본 `ts` 를 통과시켜 **실제 발생 시각**으로 표시(재접속
    시점이 아님). history `ts`(ISO)·live `ts`(epoch) 둘 다 프론트가 수용,
    레거시 pre-ts 기록은 wall-clock fallback.

## [3.6.0] - 2026-06-17

### Added

- **웹에서 컨텍스트 압축(compaction) 가시화** — 두 군데로 노출:
  - **대화창 인라인 시스템 라인**: 압축 진행이 `⊙ 컨텍스트 압축 중… → 압축됨
    X→Y tok`(실패 시 warning) 으로 대화 타임라인에 표시. 전용 `compaction`
    SSE 이벤트(구조화 payload)를 프론트가 렌더(`.card-sys`). 이전엔 백엔드가
    generic `status` SSE 를 쐈으나 프론트 리스너가 없어 웹에선 안 보였음.
  - **Prompt Inspector**: 압축으로 흡수된 요약·파일 목록을 `⊙ Compaction
    summary / Files touched (user-injected)` 섹션으로 표시. 이들은
    `get_messages()` 가 시스템 프롬프트 직후 `role=user` 로 주입하는 내용이라
    `self.system` 엔 없지만 컨텍스트를 점유하므로 검사 가능하게 노출.

### Changed

- `render_compaction_progress` 가 `_renderer.compaction(phase, ...)` 으로 위임 —
  base 기본 구현은 `status` 한 줄(CLI 무변경), `WebRenderer` 는 전용 SSE 이벤트로
  override. (포맷 텍스트는 base 로 이동, CLI 출력 바이트 동일.)

## [3.5.1] - 2026-06-17

### Fixed

- **`--no-compaction` 플래그가 delegate/skill 서브에이전트에 전파되도록 수리** —
  부모 `AgentLoop` 의 `compaction_enabled` 가 `tool_delegate`/`_run_single`/
  `_run_parallel`(delegate)과 `_handle_run_skill`→`execute_skill`(skill)의
  `run_loop` 호출까지 스레딩됨. 이전엔 `AGENT_CLI_COMPACTION=off`(env)는 각 loop 의
  `_compaction_enabled()` per-loop 체크로 전파되었지만 `--no-compaction`(CLI 플래그)는
  main loop 만 끄고 서브에이전트는 여전히 압축하는 비대칭이 있었음. 이제 양쪽 일관.

## [3.5.0] - 2026-06-17

### Changed

- **`ask` 도구 flat-native 화 + 비-terminal 배치** — op 안의 `questions:[...]`
  배치 배열 대신 **`{action:"ask", question:"하나"}` 단수**(flat-native 불변식의
  마지막 holdout 제거). 여러 질문은 **ask op 여러 개로 배치**(read_file 처럼).
  또한 `ask` 가 더 이상 턴을 끝내지 않고 — 사용자 응답을 observation 으로 내고
  일반 도구처럼 accumulate — 여러 ask 가 순차 프롬프트 후 합성 observation 1개로
  묶입니다. 단일 질문 동작은 무변경, legacy `questions[]` 도 계속 관용(하위 안전).

## [3.4.2] - 2026-06-17

### Fixed

- **NO_JSON 회복 — 문자열 따옴표 하나 누락(앞/뒤) 일반화 수리** — `"path": mgt.c"`
  (여는 따옴표 누락)·`"path": "mgt.c}`(닫는 따옴표 누락)처럼 따옴표 한쪽이 빠진
  경우를 파서 에러-위치 가이드로 복구(`repair_value_quotes`). bail-if-invalid
  (재파싱 valid 일 때만 채택), bare `true`/`42`·EOF-truncation 은 안 건드림,
  미닫힘 `]` 와 합성. 한 페이로드의 여러 누락도 처리.
- **`## Thought` 헤더 누락 보정 (md_array)** — 모델이 `## Thought` 헤더 없이
  reasoning 을 내고 `## Action` 을 뒤따르게 하면, 앞 prose 가 drop 되던 것을 이제
  thought 로 회수(오타 헤더도 구제). 정상/헤더없는-answer/Action-맨앞 경로 무변경.

## [3.4.1] - 2026-06-17

### Fixed

- **sqlite 없는 환경에서 read_context 가 앱 기동을 깨뜨리던 버그** — `read_context`
  가 `import sqlite3` 를 모듈 최상단에 둬, stdlib `sqlite3` 확장이 없는 Python
  (locked-down/custom 빌드)에서 `No module named '_sqlite3'` 로 **코어 도구
  로드 실패 → 앱 기동 불가**. 이제 `code_index._sqlite` shim(stdlib→`pysqlite3`
  폴백)을 lazy 로 거쳐 — code_index 가 도는 환경이면 read_context 도 동작하고,
  sqlite 가 정말 없으면 쿼리 시 친절한 에러(크래시 아님). authorizer 도
  pysqlite3 가 상수를 안 노출하면 skip(안전은 SELECT prefix + ephemeral DB).

## [3.4.0] - 2026-06-17

### Changed

- **`read_context` 를 SQL 질의로 전환** — 필터 파라미터(`mode`/`kind`/`tool`/
  `author`/`turn`) 더미 대신 **단일 `query`(SQL SELECT)** 프리미티브. history
  를 인메모리 `history` 테이블(컬럼 `session/loc/seq/kind/turn/ts/tools/files/
  author/text`)로 적재하고 LLM이 SELECT 작성. 읽기전용(SELECT/READ 외 거부),
  결과 50행 cap, `query` 생략 시 스키마+예시+세션 목록. (도구 입력 스키마 변경 —
  프롬프트-구동이라 모델이 노출된 스키마로 적응.) `mode=list/search/fetch` 제거,
  context.py 736→362 LOC.

### Added

- **`files` 검색 컬럼** — 각 history 레코드에 **툴이 조작한 파일 경로**를 enrich
  (`extract_file_paths` 재사용). "auth.py 를 건드린 레코드 전부" 같은 조회 가능
  (`... WHERE files LIKE '%auth.py%'`).

## [3.3.0] - 2026-06-17

### Added

- **`read_context` 구조화 JSON 쿼리** — 세션 이력 검색이 키워드 substring +
  필드 필터(`kind`/`tool`/`author`/`turn`)를 자유 조합하는 구조화 쿼리로
  확장. `kind`(query/action/observation/final/raw), `tool`(툴명), `author`
  (웹 멀티유저 닉네임), `turn`(int 또는 {from,to} 범위)로 "정말 필요한
  레코드만" 회상. 구 `scope`(reasoning/tool/observation/query) 폐기.
- **history.jsonl 검색 enrich** — 각 레코드에 `kind`/`turn`/`ts`/`tools`/
  `text`(+`author`) 검색 키를 가산 기록(round-trip/LLM 경로는 무변경). 외부
  `jq` 로도 구조화 조회 가능. (검색 분류 단일 출처 `_classify_record` — 구
  tool-scope 가 ops-모양 액션을 놓치던 버그도 해소.)

## [3.2.0] - 2026-06-16

### Added

- **웹 큐 메시지 단일 라우팅** — 실행 중 큐에 넣은 메시지도 run 시작 메시지와
  **동일하게 라우팅**됩니다. 이제 중간에 보낸 `/sh`·`/compact`·`@agent`·`/skill`
  이 리터럴 chat 텍스트로 새지 않고 **실제로 실행**됩니다(이전엔 run 시작 시에만
  동작). `@agent` 중간 주입은 모델의 `delegate` 와 동일한 경로로 수렴. `/sh`·
  `/help` 은 종전처럼 display-only, `/compact`·`@agent`·`/skill` 은 컨텍스트에
  반영. 평문 메시지는 기존대로 스티어링 주입.

### Changed

- (내부) 사용자 메시지 intake 통합 — run-starter/injected 의 라벨링·라우팅
  중복 제거(`_add_user_message` 단일 헬퍼, `query_label`→`query_author`). 동작
  하위호환(CLI 무변경). 설계 `docs/intake-unification/DESIGN.md`.

## [3.1.1] - 2026-06-16

### Fixed

- **웹 세션 resume 시 assistant 카드 누락** — `replay_from_history` 가 단수
  `{action}` 모양만 디코드해, 두 wire format 이 실제로 저장하는 `ops` 모양
  assistant 턴(`complete` 최종답 포함)이 전부 렌더 누락되던 버그 수정. 이제
  `ops` 분기로 op마다 thought+action(complete=final) 재방출, 레거시 단수 모양·
  raw content-only(final 카드)도 호환.

## [3.1.0] - 2026-06-16

### Added

- **Jira Server/DC 의 평문 `http://` URL 지원** — 웹 UI 에서 사용자가 직접
  입력한(=config 미등록) base_url 에 `http://` 도 허용(기존 `https` 전용 →
  `http`/`https`). 사내 평문 HTTP Jira 를 대상으로 쓸 수 있습니다. 평문 자격증명
  전송 위험은 차단이 아니라 입력 시 UI 경고로 표시하며, `http`/`https` 외 scheme
  은 거부합니다. config 에 등록된 URL 의 내부 http 허용은 종전과 동일.
- **닉네임 중간 변경** — 웹 로스터 옆 ✎ 버튼으로 접속 후에도 닉네임을 언제든
  재설정(현재 닉 prefill → 즉시 로스터 반영). 첫 연결 닉네임 바를 재사용하며
  서버는 ephemeral 유지(영속화 없음).

## [3.0.0] - 2026-06-15

### Changed

- **Jira 코멘트를 프론트엔드 사용자 본인 명의로 게시** — 코멘트 작성자가 백엔드
  config 계정이 아니라, 웹 UI 에서 자격증명을 입력한 그 사용자가 됩니다.
  - **(호환 깨짐)** config `jira.instances` 에서 `email`/`api_token` 제거 —
    이제 `base_url`(+ 선택 `deployment`)만 둡니다. 자격증명은 서버에 저장하지
    않고 사용자가 웹 UI 에서 입력(브라우저 localStorage 기억, POST 한 번에만
    transient 사용).
  - **Jira Cloud + Server/Data Center 모두 지원** — `{base_url}/rest/api/2/
    serverInfo` 프로브로 deployment 자동 판별(또는 config 명시/UI 토글). Cloud=
    `/rest/api/3`+ADF, Server/DC=`/rest/api/2`+wiki 마크업으로 코멘트 본문 전송.
  - **config 선택화(zero-config)** — config 없이도 웹 UI 에서 base_url 을 직접
    입력해 게시 가능. config 인스턴스는 드롭다운+URL prefill 로 제공. config 에
    없는 사용자 입력 URL 은 `https://` 만 허용(서버가 미검증 호스트로 자격증명을
    보내므로 TLS 강제; config 등록 URL 은 내부 http 허용).

## [2.1.0] - 2026-06-14

### Added

- **`agent-cli update`** — GitHub 최신 릴리스 확인 후 업데이트(`gh` + `pip`).
  `--check`(확인만)·`-y`(확인 생략)·`--force`(dev 설치 강행). private repo
  인증은 `gh` 로그인이 처리(토큰 불필요), 릴리스 첨부 wheel 을 설치.
- **웹 워크스페이스 다운로드(📥)** — 우측 드로어의 lazy 파일 트리에서 파일/
  디렉토리를 골라 zip 다운로드(디렉토리=재귀, All=전체). 파일·디렉토리 크기 표시.
- **웹 멀티유저** — 접속자 수·닉네임 로스터(`👁 N · …`), 접속 시 닉네임 입력
  (재미있는 기본값 20개 풀에서 배정, localStorage 기억), 사용자 메시지 큐:
  실행 중 보낸 메시지가 큐에 쌓여 실시간 표시되고 매 턴 종료 시 하나씩 대화에
  주입(steering), 자기 큐 메시지 취소 가능. 모든 사용자 요청은 `[닉네임]:`
  라벨로 LLM 에 노출 + task 로그 누적.

### Changed

- **웹 제어 모델 단순화** — controller/observer 권한 시스템(권한 요청/승인)
  제거, 모든 연결이 동등하게 입력·큐 가능. `role` 이벤트 → `identity`.

### Fixed

- `pysqlite3-binary` 의존성 marker 를 x86_64 Linux 로 한정 — **arm64 Linux 에서
  agent-cli 설치 불가** 버그 수정(arm64 wheel 부재).
- `complete` 턴 history 직렬화를 포맷 동질 모양(`ops`)으로 — 단수 `{action}`
  으로 새던 불일치 수정.
- `read_context {mode:list}` 크래시(제거된 `SessionMeta.query` 참조) 수정 —
  세션 제목을 history 첫 메시지에서 유도.
- 웹 다운로드 All 후 재오픈 시 트리 비활성 잔존 수정.

### Bench (제품 외)

- `bench/swebench/` — SWE-bench 어댑터(호스트 인퍼런스 A + 컨테이너 인-에이전트
  B, 네이티브 arm64), report. django-10914 검증, B5-django resolved 4/5.

## [2.0.0] - 2026-06-14

첫 공개 릴리스. on-premise LLM을 위한 ReAct 패턴 에이전트 CLI.

### Added

**에이전트 루프**
- ReAct(Reason–Act) 루프 — Thought → Action → Observation. 단일 실행(`agent-cli run`)과 대화형 웹 UI(`agent-cli web`) 지원.
- 멀티 프로바이더 — OpenAI 호환(OpenAI, vLLM, omlx, LM Studio 등)과 Anthropic.
- `agent-cli --version` / `-V` 플래그.

**Wire format (모델 응답 형식 추상화)**
- 플러그인형 wire format 시스템. 두 멀티-op 포맷 내장: `md_array`(기본, 마크다운 envelope + flat op JSON 배열)와 `react`(JSON 쌍둥이).
- 전 builtin 도구 flat-native — `{action, ...params}` (wire-key prefix·batch 배열 제거). prefix 머신러리는 미래 prefixed 도구용 latent seam으로 보존.
- 한 턴에 여러 독립 op 디스패치. `delegate`는 연속 op를 병렬 실행(`parallel_safe`).

**Robust recovery 하니스**
- 3단계 파싱 폴백 + 형식 실패 회복(NO_JSON / NO_ACTION / NO_THOUGHT / UNKNOWN_TOOL / SCHEMA_MISMATCH / ACTION_LOOP / DEGENERATE 등 라벨링).
- failure-grounding 재시도(모델 자기 출력 echo), 액션 루프 감지, degeneration 조기 중단.
- JSON 구문 진단 — 파싱 실패 시 line/column + 캐럿으로 *어디가* 깨졌는지 모델에 제시.
- 미닫힘 op 배열 EOF 닫기 수리(문자열-인식, bail-if-invalid).
- 세션별 관측성 로그(`turns.jsonl`).

**도구**
- `read_file`(심볼/라인 범위/배치), `write_file`, `edit_file`(hashline), `shell`, `code_index`(tree-sitter 기반 심볼 인덱싱), `delegate`(서브에이전트, 병렬), `ask`, `complete`, `run_skill`, `ready_for_review`.
- MCP 도구 어댑터.

**컨텍스트 관리**
- token-budget 기반 LLM 요약 compaction + FIFO 폴백. 세션 저장·resume.

**확장성**
- 스킬 시스템(내장: create-skill, create-agent, plan, create-team) + 사용자/프로젝트 스킬.
- 에이전트 정의(내장: explorer) + 사용자/프로젝트 에이전트.
- 플러그인 렌더러 시스템.
- 라이프사이클 훅(PreLLMCall, PostLLMCall, PreToolUse, PostToolUse).

**웹 UI** (`agent-cli web`, `pip install agent-cli[web]`)
- FastAPI + SSE 기반 LAN UI, 스트리밍·중단·resume.
- 대화 내보내기(📤) — HTML 파일 또는 Jira 코멘트(다중 인스턴스).
- Prompt Inspector(⚡) — 시스템 프롬프트 디버그 드로어.

**배포**
- 순수 파이썬 패키지(`py3-none-any` wheel), Python 3.10+.
- on-prem 친화 — 의존성 최소화, locked-down 서버용 `pysqlite3-binary` 폴백(Linux).

[Unreleased]: https://github.com/dujeonglee/agent-cli/compare/v8.48.0...HEAD
[8.59.0]: https://github.com/dujeonglee/agent-cli/compare/v8.58.0...v8.59.0
[8.58.0]: https://github.com/dujeonglee/agent-cli/compare/v8.57.4...v8.58.0
[8.57.4]: https://github.com/dujeonglee/agent-cli/compare/v8.57.3...v8.57.4
[8.57.3]: https://github.com/dujeonglee/agent-cli/compare/v8.57.2...v8.57.3
[8.57.2]: https://github.com/dujeonglee/agent-cli/compare/v8.57.1...v8.57.2
[8.57.1]: https://github.com/dujeonglee/agent-cli/compare/v8.56.0...v8.57.1
[8.56.0]: https://github.com/dujeonglee/agent-cli/compare/v8.55.0...v8.56.0
[8.55.0]: https://github.com/dujeonglee/agent-cli/compare/v8.54.0...v8.55.0
[8.54.0]: https://github.com/dujeonglee/agent-cli/compare/v8.53.0...v8.54.0
[8.53.0]: https://github.com/dujeonglee/agent-cli/compare/v8.52.1...v8.53.0
[8.52.1]: https://github.com/dujeonglee/agent-cli/compare/v8.52.0...v8.52.1
[8.52.0]: https://github.com/dujeonglee/agent-cli/compare/v8.51.0...v8.52.0
[8.51.0]: https://github.com/dujeonglee/agent-cli/compare/v8.50.0...v8.51.0
[8.50.0]: https://github.com/dujeonglee/agent-cli/compare/v8.49.0...v8.50.0
[8.49.0]: https://github.com/dujeonglee/agent-cli/compare/v8.48.0...v8.49.0
[8.48.0]: https://github.com/dujeonglee/agent-cli/compare/v8.47.0...v8.48.0
[8.47.0]: https://github.com/dujeonglee/agent-cli/compare/v8.46.0...v8.47.0
[8.46.0]: https://github.com/dujeonglee/agent-cli/compare/v8.45.0...v8.46.0
[8.45.0]: https://github.com/dujeonglee/agent-cli/compare/v8.44.0...v8.45.0
[8.1.0]: https://github.com/dujeonglee/agent-cli/compare/v8.0.0...v8.1.0
[8.0.0]: https://github.com/dujeonglee/agent-cli/compare/v7.29.1...v8.0.0
[7.29.1]: https://github.com/dujeonglee/agent-cli/compare/v7.29.0...v7.29.1
[7.29.0]: https://github.com/dujeonglee/agent-cli/compare/v7.28.1...v7.29.0
[7.28.1]: https://github.com/dujeonglee/agent-cli/compare/v7.28.0...v7.28.1
[7.28.0]: https://github.com/dujeonglee/agent-cli/compare/v7.27.2...v7.28.0
[7.27.2]: https://github.com/dujeonglee/agent-cli/compare/v7.27.1...v7.27.2
[7.27.1]: https://github.com/dujeonglee/agent-cli/compare/v7.27.0...v7.27.1
[7.27.0]: https://github.com/dujeonglee/agent-cli/compare/v7.26.3...v7.27.0
[4.18.1]: https://github.com/dujeonglee/agent-cli/compare/v4.18.0...v4.18.1
[4.18.0]: https://github.com/dujeonglee/agent-cli/compare/v4.17.11...v4.18.0
[4.17.11]: https://github.com/dujeonglee/agent-cli/compare/v4.17.10...v4.17.11
[4.17.10]: https://github.com/dujeonglee/agent-cli/compare/v4.17.9...v4.17.10
[4.17.9]: https://github.com/dujeonglee/agent-cli/compare/v4.17.8...v4.17.9
[4.17.8]: https://github.com/dujeonglee/agent-cli/compare/v4.17.7...v4.17.8
[4.17.7]: https://github.com/dujeonglee/agent-cli/compare/v4.17.6...v4.17.7
[4.17.6]: https://github.com/dujeonglee/agent-cli/compare/v4.17.5...v4.17.6
[4.17.5]: https://github.com/dujeonglee/agent-cli/compare/v4.17.4...v4.17.5
[4.17.4]: https://github.com/dujeonglee/agent-cli/compare/v4.17.3...v4.17.4
[4.17.3]: https://github.com/dujeonglee/agent-cli/compare/v4.17.2...v4.17.3
[4.17.2]: https://github.com/dujeonglee/agent-cli/compare/v4.17.1...v4.17.2
[4.17.1]: https://github.com/dujeonglee/agent-cli/compare/v4.17.0...v4.17.1
[4.17.0]: https://github.com/dujeonglee/agent-cli/compare/v4.16.0...v4.17.0
[4.16.0]: https://github.com/dujeonglee/agent-cli/compare/v4.15.0...v4.16.0
[4.15.0]: https://github.com/dujeonglee/agent-cli/compare/v4.14.0...v4.15.0
[4.14.0]: https://github.com/dujeonglee/agent-cli/compare/v4.13.0...v4.14.0
[4.13.0]: https://github.com/dujeonglee/agent-cli/compare/v4.12.3...v4.13.0
[4.12.3]: https://github.com/dujeonglee/agent-cli/compare/v4.12.2...v4.12.3
[4.12.2]: https://github.com/dujeonglee/agent-cli/compare/v4.12.1...v4.12.2
[4.12.1]: https://github.com/dujeonglee/agent-cli/compare/v4.12.0...v4.12.1
[4.12.0]: https://github.com/dujeonglee/agent-cli/compare/v4.11.0...v4.12.0
[4.11.0]: https://github.com/dujeonglee/agent-cli/compare/v4.10.0...v4.11.0
[4.10.0]: https://github.com/dujeonglee/agent-cli/compare/v4.9.5...v4.10.0
[4.9.5]: https://github.com/dujeonglee/agent-cli/compare/v4.9.4...v4.9.5
[4.9.4]: https://github.com/dujeonglee/agent-cli/compare/v4.9.3...v4.9.4
[4.9.3]: https://github.com/dujeonglee/agent-cli/compare/v4.9.2...v4.9.3
[4.9.2]: https://github.com/dujeonglee/agent-cli/compare/v4.9.1...v4.9.2
[4.9.1]: https://github.com/dujeonglee/agent-cli/compare/v4.9.0...v4.9.1
[4.9.0]: https://github.com/dujeonglee/agent-cli/compare/v4.8.0...v4.9.0
[4.8.0]: https://github.com/dujeonglee/agent-cli/compare/v4.7.1...v4.8.0
[4.7.1]: https://github.com/dujeonglee/agent-cli/compare/v4.7.0...v4.7.1
[4.7.0]: https://github.com/dujeonglee/agent-cli/compare/v4.6.2...v4.7.0
[4.6.2]: https://github.com/dujeonglee/agent-cli/compare/v4.6.1...v4.6.2
[4.6.1]: https://github.com/dujeonglee/agent-cli/compare/v4.6.0...v4.6.1
[4.6.0]: https://github.com/dujeonglee/agent-cli/compare/v4.5.3...v4.6.0
[4.5.3]: https://github.com/dujeonglee/agent-cli/compare/v4.5.2...v4.5.3
[4.5.2]: https://github.com/dujeonglee/agent-cli/compare/v4.5.1...v4.5.2
[4.5.1]: https://github.com/dujeonglee/agent-cli/compare/v4.5.0...v4.5.1
[4.5.0]: https://github.com/dujeonglee/agent-cli/compare/v4.4.0...v4.5.0
[4.4.0]: https://github.com/dujeonglee/agent-cli/compare/v4.3.0...v4.4.0
[4.3.0]: https://github.com/dujeonglee/agent-cli/compare/v4.2.0...v4.3.0
[4.2.0]: https://github.com/dujeonglee/agent-cli/compare/v4.1.2...v4.2.0
[4.1.2]: https://github.com/dujeonglee/agent-cli/compare/v4.1.1...v4.1.2
[4.1.1]: https://github.com/dujeonglee/agent-cli/compare/v4.1.0...v4.1.1
[4.1.0]: https://github.com/dujeonglee/agent-cli/compare/v4.0.2...v4.1.0
[4.0.2]: https://github.com/dujeonglee/agent-cli/compare/v4.0.1...v4.0.2
[4.0.1]: https://github.com/dujeonglee/agent-cli/compare/v4.0.0...v4.0.1
[4.0.0]: https://github.com/dujeonglee/agent-cli/compare/v3.16.1...v4.0.0
[3.16.1]: https://github.com/dujeonglee/agent-cli/compare/v3.16.0...v3.16.1
[3.16.0]: https://github.com/dujeonglee/agent-cli/compare/v3.15.0...v3.16.0
[3.15.0]: https://github.com/dujeonglee/agent-cli/compare/v3.14.0...v3.15.0
[3.14.0]: https://github.com/dujeonglee/agent-cli/compare/v3.13.0...v3.14.0
[3.13.0]: https://github.com/dujeonglee/agent-cli/compare/v3.12.0...v3.13.0
[3.12.0]: https://github.com/dujeonglee/agent-cli/compare/v3.11.0...v3.12.0
[3.11.0]: https://github.com/dujeonglee/agent-cli/compare/v3.10.0...v3.11.0
[3.10.0]: https://github.com/dujeonglee/agent-cli/compare/v3.9.3...v3.10.0
[3.9.3]: https://github.com/dujeonglee/agent-cli/compare/v3.9.2...v3.9.3
[3.9.2]: https://github.com/dujeonglee/agent-cli/compare/v3.9.1...v3.9.2
[3.9.1]: https://github.com/dujeonglee/agent-cli/compare/v3.9.0...v3.9.1
[3.9.0]: https://github.com/dujeonglee/agent-cli/compare/v3.8.0...v3.9.0
[3.8.0]: https://github.com/dujeonglee/agent-cli/compare/v3.7.1...v3.8.0
[3.7.1]: https://github.com/dujeonglee/agent-cli/compare/v3.7.0...v3.7.1
[3.7.0]: https://github.com/dujeonglee/agent-cli/compare/v3.6.0...v3.7.0
[3.6.0]: https://github.com/dujeonglee/agent-cli/compare/v3.5.1...v3.6.0
[3.5.1]: https://github.com/dujeonglee/agent-cli/compare/v3.5.0...v3.5.1
[3.5.0]: https://github.com/dujeonglee/agent-cli/compare/v3.4.2...v3.5.0
[3.4.2]: https://github.com/dujeonglee/agent-cli/compare/v3.4.1...v3.4.2
[3.4.1]: https://github.com/dujeonglee/agent-cli/compare/v3.4.0...v3.4.1
[3.4.0]: https://github.com/dujeonglee/agent-cli/compare/v3.3.0...v3.4.0
[3.3.0]: https://github.com/dujeonglee/agent-cli/compare/v3.2.0...v3.3.0
[3.2.0]: https://github.com/dujeonglee/agent-cli/compare/v3.1.1...v3.2.0
[3.1.1]: https://github.com/dujeonglee/agent-cli/compare/v3.1.0...v3.1.1
[3.1.0]: https://github.com/dujeonglee/agent-cli/compare/v3.0.0...v3.1.0
[3.0.0]: https://github.com/dujeonglee/agent-cli/compare/v2.1.0...v3.0.0
[2.1.0]: https://github.com/dujeonglee/agent-cli/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/dujeonglee/agent-cli/releases/tag/v2.0.0
