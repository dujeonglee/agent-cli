# 백그라운드 작업 — 하니스가 소유하는 긴 명령 (v10.47.0)

> 상태: **구현됨 (v10.47.0, 2026-10-17)**. 셸 안내 문구 A/B 의 결론. `agent_cli/jobs.py`.

## 0. 한 줄 요약

1분 넘게 도는 명령(테스트 스위트·빌드·설치)은 `shell` 에 `background: true` 로 넘긴다. 하니스가 **자식으로** 띄워 로그로 보내고, 끝나면 종료 코드와 함께 소유자에게 통지한다. 돌고 있는 동안은 매 턴 꼬리에 PID·로그 경로로 보인다. 모델은 폴링하지 않고, 패턴으로 kill 하지 않고, 끝 줄을 기다리는 monitor 를 걸지 않는다.

## 1. 왜 — 셸 안내 문구 A/B (2026-10-17, 과제 2종 × 3회 × 변형 3)

| 변형 | 문구 | check 과제 중앙값 | fix 과제 중앙값 | 사고 |
|---|---|---|---|---|
| A (종전) | "긴 명령은 timeout 을 올려라" | 450초 · 10턴 | 358초 · 24턴 | 모델이 알아서 `&` + monitor 를 썼는데, 스크립트가 쓰지 않는 끝 줄을 기다리다 2시간 deadline 까지 멈춤 1회 |
| B | "로그로 백그라운드, tail 로 확인" | 937초 · 22턴 | 529초 · 21턴 | tail 폴링이 턴마다 LLM 호출(최대 27회); `ps \| grep pytest \| xargs kill` 이 과제 문장을 argv 에 가진 agent-cli 자신을 죽임(SIGTERM) 1회 |
| C | "로그로 백그라운드, monitor 로 끝 줄" | 196초 · 8턴 | 330초 · 18턴 | `pkill -f "[p]ytest"` 가 끝 줄을 쓸 서브셸까지 죽여 monitor 가 영영 안 울림 → run 이 deadline 까지 멈춤 1회 |

세 변형의 사고는 전부 문구가 아니라 **구조** 탓이었다. ① 모델이 띄운 `cmd &` 는 재부모화돼 하니스가 종료를 모른다(그래서 monitor 의 `exit` 조건이 애초에 불가능했다 — docs/monitor/DESIGN.md §4.2). ② 종료를 모르니 모델이 로그를 보거나 프로세스를 찾아 죽인다 — 그 패턴이 자기 자신을 잡는다. ③ 끝 줄을 기다리는 monitor 는 writer 가 죽으면 영영 기다린다.

작업을 하니스가 들면 셋이 사라진다: 하니스가 부모라 `poll()` 로 종료 코드를 알고, 끝나면 통지하므로 볼 필요가 없고, PID 가 꼬리에 있으니 패턴 kill 이 필요 없다. 문구는 C 를 "작업 소유" 모양으로 고쳐 넣었다(Task Guidelines 한 줄 + `shell` 설명·`timeout` 설명).

## 2. 표면

- **도구**: `shell(command, background: true)` → 즉시 `job #n started (pid P) — output goes to .agent-cli/tmp/jobs/n.log. You will be told when it ends …`. 위험 키워드 확인·워크스페이스 봉쇄는 포그라운드와 같은 문(`_guard`)을 지난다.
- **로그**: `.agent-cli/tmp/jobs/<n>.log` (작업 디렉터리 기준; 모델 임시 파일의 자리와 같다). 첫 줄 `$ <command>`, 끝 줄 `[job #n exited rc=R after T]`.
- **통지**: 종료 시 소유자에게 `kind="job"` 메일 — main 이면 깨우기 런, 에이전트면 inbox, private 주소(`run:<dir>` one-shot·`harness:<job>`, v10.84.0)면 그 루프가 턴 경계·`wait` 에서 읽는 메일함(docs/wait/DESIGN.md §7). 관찰 레코드 `tool="job"`. 본문: `🧵 job #n finished rc=R after T — \`cmd\`` + 로그 마지막 8줄(줄당 300자). 우리가 죽인 작업(소유자 사망·세션 종료)은 통지하지 않는다. **사람이 멈춘 작업은 통지한다 (v10.121.0)** — web 방의 🧵 칩 ■ → `POST /api/jobs/stop {id, conn_id}`(동기 핸들러 — kill 이 최대 6초 막는다) → `kill(job, by=<닉네임>)`. 본문은 같은 모양에 머리줄만 `🧵 job #n stopped by user <name> after T — \`cmd\``(신호 rc 는 싣지 않는다 — 35B 가 `stopped by alice … · rc=-15` 를 "하니스가 signal -15 로 죽였다" 로 읽고 서버를 10/10 되살렸고, `user` 를 붙이면 rc 유무와 무관하게 0/10 이었다(2026-11-10 재생, docs/complete-while-running/MEASURE.md); 멈춤 전에 스스로 끝났으면 `· it had already exited, rc=R`; 이름을 모르면 `stopped by a user`), 로그 끝 줄 `[job #n stopped by user <name> after T]`, `success` False(일을 끝내지 않았다)에 `stopped` true(v10.177.19 — 화면은 실패 ✗ 가 아니라 멈춤 ■), 지시 없음. 사실이 없으면 모델에게 rc=-15 는 "죽었다" 이고 같은 명령을 다시 띄운다(리뷰 후속 (a)). 경합: `kill` 이 시작되면 `Job.stopping` 이라 폴링이 그 작업을 건너뛴다 — 폴링이 먼저 자연 종료를 봤으면 "finished", 사람이 먼저면 "stopped by user …"(TERM 전에 스스로 끝났으면 "it had already exited, rc=0"), 통지는 정확히 하나. 화면: `JobRegistry.on_change(view)` → 렌더러 스티키 `jobs` → status.json·`/api/health` `jobs {count, list: [{id, pid, owner, command, started_at}]}`(epoch — 읽는 쪽이 경과 계산)·방 칩. run 에는 UI 가 없다(Ctrl-C 가 `stop_all`).
- **꼬리**: `## Background jobs (running — you are told when each one ends; do not poll)` 아래 `- job #n · pid P · 경과 · \`cmd\` → 로그 · stop it: \`kill -- -P\`` (v10.79.0 — 프로세스 묶음째, `Job.stop_hint`; pid 는 `sh -c` 리더라 `kill P` 는 셸만 죽이고 자식이 살아남는다. `shell` 결과·Task Guidelines·`wait` 중간 깨우기 알림도 같은 모양, docs/wait/DESIGN.md §6.5). 자기 주소(`LoopConfig.owner`)의 작업만. 끝난 작업은 통지가 갔으므로 꼬리에서 빠진다(중복 금지 — 사용자 결정).
- **수명**: `runtime.session_has_live_work(jobs=)` 의 한 항. run 은 `QuietPolicy` 가 `on_wait("jobs")` 로 한 번 알리고 기다린다(`🧵 백그라운드 작업 N개 대기 중`), web 은 `web_instance_is_active` 가 거두지 않는다.
  **알려진 한계 (2026-11-10, docs/complete-while-running/REVIEW-fable.md §4 E2):** `complete` 로 끝난 런에는 체크인을 걸지 않는다(의도). 끝나지 않는 작업을 둔 채 `complete` 하면 run 은 종료 통지까지 기다리고 web 방은 reap 되지 않는다. 하니스는 유한·무한 작업을 구별하지 않는다. web 에서는 v10.121.0 부터 방의 🧵 칩(보드 카드에도 🧵 N)으로 보이고 사람이 ■ 로 멈출 수 있다.
- **정리**: 소유자(에이전트) 사망 → `JobRegistry.drop_owner` 가 그 작업을 죽인다(`AgentRegistry._drop_monitors` 와 같은 자리). 세션 종료(`teardown_session`) → `stop_all` 이 남은 작업을 전부 죽이고 콘솔에 적는다. 프로세스 그룹에 TERM, 3초 뒤 KILL. 영속 없음(PID 는 프로세스와 함께 죽는다).
- **배선**: `build_job_registry()` → 세션 슬롯(`session_slots.get_job_registry`, 도구가 닿는 길) + `wire_job_delivery(agent_registry, jobs)`(`deliver` seam, 역방향 `registry.jobs`). `build_agent_registry(jobs=)` 가 monitor 와 같은 자리에서 건다.

그냥 `cmd &` 는 종전대로 된다(추적 없음) — 안내가 `background: true` 로 유도한다.

- **명령은 평문으로 — 하니스가 거부한다 (v10.47.1).** 두 번째 재측정(E-fix-1)에서도 안내를 넘어 `nohup … & echo $!` 가 들어와 작업이 1초 만에 끝나고 진짜 일이 추적 밖으로 떨어졌다. `tool_shell_background` 가 `nohup`/`setsid`/`disown`·끝의 `&` 를 보면 거부하고 평문으로 다시 보내게 한다(`_detaches_itself`). 첫 재측정(D-fix-1)에서 모델이 `background: true` 에 `( … ) > log 2>&1 &` 를 그대로 넣어 작업이 1초 만에 "끝났다"(안쪽 `&` 가 진짜 일을 떼어 냈다). `background` 설명과 Task Guidelines 가 "`&`·리다이렉션·`echo EXIT` 없이 평문" 을 못 박는다.
- **`--result-file` 의 예외.** 질의 런이 백그라운드 작업을 **썼으면**(끝났어도 — 1초짜리 작업의 통지가 런 종료와 겹친 경합, E-fix-2) 그 뒤 깨우기 런들의 답을 결과 파일에 **덮어쓴다**(`command_dispatch._ConsoleSurface.run_ended`, `_continuing`·`_used_jobs`). 사슬은 깨우기 런이 작업을 새로 띄우지도(`started_since(run_start)`) 돌리고 있지도 않을 때 닫힌다 — E-fix-2 처럼 깨우기 런이 진짜 스위트를 띄우는 경우를 따라간다. 작업 없이 끝난 질의는 v10.34.1 규칙 그대로. 실측 D-fix-1: 파일엔 "still waiting on job #2" 만 남고 진짜 요약은 깨우기 런에 있었다.

- **기다리는 동안은 `wait` (v10.65.0).** 아래 v10.47.1 의 "`complete` 로 기다린다고 말하라" 는 장부 P3(v10.56.0)의 `answers` 요구와 충돌했다 — 벤치 실측에서 같은 complete 가 9번 되돌려졌다. 이제 기다림은 `wait` 도구다(`docs/wait/DESIGN.md`); 안내·꼬리·넛지가 전부 그것을 가리킨다.
- **기다리는 동안 (v10.47.1).** 보드 방 실측(pwm1n9): 작업을 띄운 뒤 할 일이 없자 모델이 "기다리겠다" 산문만 7번 내 no_action 넛지를 받고, 넛지에 떠밀려 없는 파일 읽기·code_index 조회 같은 빈 행동을 하다 `complete` 했다(결과 자체는 통지 뒤 깨우기 런에서 정답). 규칙은 "행동 하나" 인데 할 행동이 없는 상태였다. 그래서 Task Guidelines 와 꼬리의 작업 블록 머리에 "할 일이 없으면 `complete` 로 기다린다고 말하라 — 통지가 깨운다, 빈 행동으로 턴을 채우지 말라" 를 넣었다. 넛지 수로 잰다(종전 D 런 check 8·4·5, fix 9·2·0).

## 3. 테스트 (`tests/test_jobs.py`)

띄움은 즉시 반환·PID·로그 머리; 종료는 로그 끝 줄·통지 본문(rc·경과·꼬리 8줄·머리/끝 줄 제외)·성공 여부·주소; kill 은 프로세스 그룹·무통지; `drop_owner` 는 그 소유자만; `stop_all` 은 전부 + closed; 닫힌 뒤 종료는 조용; 꼬리는 자기 작업만·경과·축약; 세션 상태 블록과 루프 조립; `shell` 표면(`background` true/"true"·기본 소유자·포그라운드 불변·레지스트리 없음·가드 적용·스키마); 수명(`session_has_live_work`·`QuietPolicy` 한 번 알림·web 술어·teardown 콘솔); 에이전트 사망 정리; 메일 → 관찰; 조립·문구.

## 4. 짝: monitor `match` 의 조용함 한도 (docs/monitor/DESIGN.md §12)

작업을 하니스가 들어도 모델이 로그에 `match` 를 거는 경우는 남는다(중간 진행 줄). 파일이 `silent`(기본 10분, 도구 인자, 0 = 끔) 동안 안 바뀌면 보고를 남기고 물러난다 — A·C 의 멈춤이 깨우기로 바뀐다.

## 5. foreground 시간 초과 (v10.77.0)

foreground 명령도 자기 프로세스 그룹으로 띄운다(`start_new_session=True`). 시간이 초과되면 그룹에 TERM, `KILL_GRACE_S`
뒤 남았으면 KILL — background 작업을 끝내는 `kill` 과 같은 순서. 계기: 9과제 벤치(GLM video)에서 `subprocess.run(shell=True,
timeout=)` 이 `/bin/sh` 만 죽였고, 그 아래 `apt-get` 이 dpkg 잠금을 쥔 채 남아 다음 `apt-get` 이 "Could not get lock …"
로 실패했다. 결과 문구는 끝냈다는 사실, 그때까지의 출력 끝 `TAIL_LINES`(8)줄, "이만큼 걸리는 명령은 `background` true" 교정 —
시간 초과 8건 중 5건이 foreground `apt-get install` 이었다(설명의 작업 종류 나열 "an install" 이 있는데도). 나열은 지우고
교정은 이 자리(트리거 직후)가 맡는다.

**런의 정지도 같은 길로 끝낸다 (v10.146.2).** v10.146.0 실측: 웹 방에서 "Stop everything" 을 눌러도 전경 `sleep 100; echo finished`
는 95초 뒤 끝까지 돌았고 그동안 에이전트는 busy, 정지 회신도 그때서야 갔다 — 기다림이 `communicate(timeout=)` 하나라 정지를
보지 않았다. 이제 `tool_shell` 은 `STOP_POLL_S`(0.2 s)씩 `communicate` 로 기다리고(select — 바쁜 대기 아님) 사이마다
`RunContext.stopped`(브리지가 부를 때의 `state.stop_event.is_set()` 을 읽는 콜러블 — main 은 런마다 새 Event, 에이전트는
`LinkedStop` 이라 ✕ 의 평생 정지와 세션 종료 — main 상자의 닫힘, v10.177.22 — 도 닿는다)를 본다. 서면 시간 초과와 같은 `_stop_group`(TERM → KILL) 뒤 결과:
"This run was stopped, so the command was ended after 12s, together with everything it started." + 같은 출력 꼬리(없으면
" It printed nothing before that."). 주체가 없다 — 도구는 누가 멈췄는지 모른다(사람의 ■·Ctrl+C, 모델의 `agent` `kill`,
세션 종료). background 교정 줄도 없다(시간 문제가 아니다). 결과는 관찰로 기록·표시되고 런은 다음 경계에서 `[interrupt]` 로
끝난다 — 모델 호출 없음, 다음 런의 history 에 남는다. `background` 작업은 정지와 무관하게 산다(종전과 같다).
`fetch` 도 같은 플래그를 같은 간격으로 본다(`tools/fetch.py` `_get_or_stop` — 요청을 옆 스레드에서 돌리고 기다리는
쪽이 `STOP_POLL_S` 마다 본다): 서면 요청을 버리고 "This run was stopped, so the request was given up after 0s." — 버린
요청은 제 시한에 스스로 끝난다. 종전엔 정지 뒤에도 시한 15초를 다 기다렸고, 세션을 닫으면 정리가 끝난 뒤에 main 이
기록에 "Fetch failed (timeout)" 을 썼다.
기다리는 도중 끊겨도(CLI 의 창 밖 Ctrl+C 가 던지는 `KeyboardInterrupt`, SIGTERM 의 `Terminated`) 그룹을 끝내고 그대로
던진다 — 명령은 `start_new_session` 이라 터미널의 SIGINT 를 받지 않아, 종전엔 고아로 남았다(테스트가 재현).
테스트: `tests/test_shell_stop.py`.

## 6. 기본 = 상한, 데몬화 조각은 지운다, 몸은 핸들 (v10.91.0)

GLM 벤치 36 트라이얼(2026-10-31) 도구 사용 검토에서 나온 셋 — 사용자 결정은 "timeout 최대값을 줄이고 넘으면
도구 층에서 background 로 강제 바꾸고 observation 에 말한다", "`&`·`nohup` 은 거부 대신 지우고 알린다".

- **전경 `timeout` 의 기본값이 상한이다** (`shell.FOREGROUND_LIMIT` = 120). 종전엔 기본 120 에 상한이 없어 모델이
  `timeout: 600` 을 넣고(설명의 "올리지 말라" 는 있었다) 10분을 막혀 있다가 죽는 것을 봤다 — 380장 OCR 중 352장이
  끝난 루프였다. 이제 상한 위의 값은 `ShellTool._run` 이 백그라운드 작업으로 바꾸고 결과 첫 줄에 적는다:
  "`timeout` 600 is above the foreground limit of 120 seconds, so the command was started as a background job
  instead. job #1 started …". 작업 레지스트리가 없는 런(통지가 갈 곳이 없다)만 상한으로 깎아 전경에서 돈다.
- **데몬화 조각은 거부 대신 지우고 말한다** (`shell.strip_detachers`). v10.47.1 의 거부는 다시 보내는 턴을 들였다.
  하니스가 이미 자식으로 띄우고 로그로 받고 끝을 통지하므로 `nohup`·`setsid`·`disown` 단어와 명령 끝(`)`·`;` 앞)의
  `&` 는 뜻이 없고, `& echo $!` 같은 짧은 꼬리 앞의 `&` 는 `;` 로 바꾼다. 인용부 안은 보지 않는다(`_unquoted_mask` —
  `echo "a & b"`, URL 의 `&b=2`, `&&` 는 그대로). heredoc 본문은 가리지 못하는데 종전 거부 판별도 같은 한계였고,
  지운 것은 결과에 적으므로 모델이 본다: "Removed `nohup`, the trailing `&` — a background job is already detached,
  logged and reported by the harness; use the pid below instead of `$!`." `setsid` 는 새 세션으로 그룹을 빠져나가
  `kill -- -<pid>` 가 닿지 않으니 반드시 지운다. 다 지우고 남는 게 없으면 "Nothing is left to run."
- **작업의 몸은 핸들** (`ProcHandle`: `pid`·`poll`·`stop`·`force`·`stop_hint`; v10.102.1 에 구현 하나뿐인 `JobHandle` 프로토콜 삭제). 셸 명령은 `ProcHandle`
  (TERM → KILL, `kill -- -P`). v10.91.0~v10.101.0 엔 한도를 넘긴 `python` 셀(`pyworker.PendingCell`)도
  `JobRegistry.adopt` 로 받았다 — v10.102.0 에 `python` 도구와 함께 `adopt` 를 지웠다(docs/python-tool/DESIGN.md §0).
  v10.135.0 에 같은 이름이 다른 일로 돌아왔다 — 전경 명령이 남긴 프로세스 그룹(`GroupHandle`, §7).
- **셸은 bash** (`jobs.SHELL` = `shutil.which("bash")`, 없으면 `/bin/sh`). 벤치에서 모델은 bash 문법을 썼고 컨테이너의
  sh 는 dash 였다: `diff <(…)` 두 턴 연속 실패, `[[ $f == *.pdf ]]` 가 분류 루프 결과를 전부 비웠다. 전경(`tool_shell`)과
  작업(`JobRegistry.start`)이 같은 실행기를 쓰고, Environment 절이 그 이름을 한 줄로 적는다("- Shell: bash (`shell` runs
  commands through it)", bash 가 없으면 "- Shell: sh — … no `[[ ]]`, no `<(…)` and no arrays").
- 테스트: `tests/test_jobs.py` `TestShellToolSurface`(지움 6종·인용부/논리 `&` 불변·빈 명령·상한 전환·상한 이하 전경·
  레지스트리 없음 깎기), `TestAdoptedHandles`, `TestBashExecutable`; `tests/test_system_prompt.py` 셸 줄 둘.
- 다음 벤치 지표: 전경 timeout kill 0, `Removed` 안내 수(= 종전 거부 수), python 연속 인터럽트 0, dash 문법 오류 0.
- **라이브 확인 (v10.91.2, 웹 방 g312ma)**: `background` 로 `nohup sh -c '…' > b.log 2>&1 &` → "Removed `nohup`, the trailing `&`"
  안내와 함께 job 으로 떴고 `b.log` 에 출력, 20초 뒤 rc=0 통지. 고친 것 하나: 작업 로그를 덧붙이기로 열었다 — 번호는 프로세스마다
  1 부터라 지난 세션의 `2.log` 가 남아 있었고, 출력을 다른 파일로 보낸 이 명령의 통지 꼬리에 지난 세션의 `4242`·`5151` 이 실렸다.
  `start` 는 로그를 비우고 연다.

## 7. 전경 명령이 남긴 그룹을 넘겨받는다 (v10.135.0)

사용자 머신에서 21일째 떠 있던 `python3 -m http.server 8877` 은 모델이 **전경** `shell` 로
`nohup python3 -m http.server 8877 > /dev/null 2>&1 & echo $!` 를 실행해 남긴 것이었다. 전경 명령은 자기 그룹으로 돌고
`communicate()` 로 끝을 기다리는데, 출력을 파이프 밖으로 돌린 `&` 자식은 `sh` 가 끝나도 같은 그룹에 남고 하니스는 그것을
몰랐다(`strip_detachers` 는 `background` true 에만). 사용자 결정(2026-11-14): 바로 죽이지 않고 **넘겨받는다** — 서버를 띄우고
다음 명령에서 쓰는 흐름이 있다.

- 판정: `communicate` 가 돌아온 뒤(시간 초과 경로가 아닐 때) 그룹에 신호 0 — 있으면 `ADOPT_SETTLE_S`(0.1 s) 뒤 한 번 더.
  남긴 것이 없는 명령은 신호 0 한 번(ESRCH)이 전부라 결과·시간이 종전과 같다(100개 실측: 넘겨받음 0, 0.87~0.89 s 같음).
- `JobRegistry.adopt(command, pgid, owner=)` — 소유자는 그 명령을 부른 루프(`ShellTool._run` 이 `ctx.owner` 를 넘긴다).
  핸들 `GroupHandle`: 그룹이 사라지면 끝(종료 코드는 모른다 — 보고·로그의 자리가 "(exit code unknown)"), 멈춤은 그룹에
  TERM → KILL, **한 번 사라졌다고 본 그룹에는 다시 신호를 보내지 않는다**(번호 재사용). 로그는 머리줄과 "output was
  redirected by the command; not captured" 한 줄. 꼬리·통지·세션 정리·소유자 release·SIGTERM 정리는 다른 작업과 같다.
- 결과에 한 줄(트리거 직후 교정): "[1 process kept running after this command; now tracked as job #K — stopped when the
  session ends, `kill -- -P` stops it now. Start long-running processes with `background` true.]"
- 못 잡는 것: `setsid`·`os.setsid()` 처럼 스스로 새 세션을 만든 프로세스(그룹 밖). 출력을 돌리지 않은 `&` 자식은 파이프를
  쥐어 시간 초과가 그룹째 끝낸다(종전과 같다).
