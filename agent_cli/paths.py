"""`.agent-cli` 경로의 단일 소스 — **설정의 집은 하나** (v9.0.0).

종전(v8.40.0~)엔 ``scoped_paths()`` 가 [프로젝트, 사용자] 쌍을 돌려주고
7개 모듈이 각자 병합했다(config 는 필드별, mcp 는 이름별, hooks 는 누적,
DIRECTIVE 는 연결). "둘 다 읽고 프로젝트 우선"은 말하기는 쉬웠지만 결과가
헷갈렸다 — 어느 파일이 이겼는지 매번 따져야 했고, ``Path.cwd()`` 기준이라
하위 디렉토리에서 실행하면 조용히 달라졌다.

v9.0.0 부터 각 설정은 **정확히 한 곳**에 산다 (docs/config-scopes/DESIGN.md):

    유저 (~/.agent-cli)     config.json · models.json · wikis/  ← 머신 사실
    프로젝트 (.agent-cli)   mcp · skills · agents · hooks · DIRECTIVE
    sessions_dir()          sessions                         ← 트리 밖으로 뺄 수 있는 것

쌍을 원하는 소비자가 없어졌으므로 ``scoped_paths()`` 는 은퇴했다. 소비
모듈은 ``project_dir() / "mcp.json"`` 처럼 조립하고, 종전대로 **모듈-레벨
상수**로 import 시점에 고정한다(``Path.cwd()`` 고정 + 테스트 monkeypatch seam).

설정 경로 말고 **모델에게 보이는 경로 표기**(``display_path`` — cwd 아래면 상대)도 여기 있다.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePath

_DIR_NAME = ".agent-cli"
_SESSIONS_ENV = "AGENT_CLI_SESSIONS_DIR"


def project_dir() -> Path:
    """``cwd/.agent-cli`` — 프로젝트 설정 (mcp.json · skills/ · agents/ ·
    hooks/ · hooks.json · DIRECTIVE.md). 저장소가 필요로 하는 것."""
    return Path.cwd() / _DIR_NAME


def user_dir() -> Path:
    """``~/.agent-cli`` — 유저(머신) 설정 (config.json · models.json).
    이 컴퓨터의 환경: provider·API 키·모델 capability 캐시."""
    return Path.home() / _DIR_NAME


def wikis_dir() -> Path:
    """``~/.agent-cli/wikis`` — 이름 붙은 wiki 들의 집 (`agent_cli/wiki.py`). 여러 프로젝트의 방이 한 wiki 를 함께
    쓰므로 프로젝트가 아니라 유저 쪽에 산다."""
    return user_dir() / "wikis"


def sessions_dir() -> Path:
    """세션 루트 (v8.50.0) — 종전 3개 모듈(context/session·tools/history·
    main web 인스턴스 파일)이 각자 `.agent-cli/sessions` 를 손으로 조립하던
    것의 단일 소스. ``AGENT_CLI_SESSIONS_DIR`` 가 설정되면 그 경로
    (``~`` 확장) — 작업 트리에 세션을 남기지 않을 곳(헤드리스/CI 자동화,
    읽기 전용·공유 체크아웃, 벤치 컨테이너)용. 미설정 시 종전과 동일한
    cwd 상대 ``.agent-cli/sessions`` (상대경로 유지 — 소비자가 기록·표시하는
    경로 형태가 바뀌지 않게). 소비 모듈은 이 값을 모듈-레벨 상수
    ``_SESSIONS_DIR`` 로 import 시점에 고정한다(테스트 monkeypatch seam)."""
    raw = os.environ.get(_SESSIONS_ENV, "")
    return Path(raw).expanduser() if raw else Path(_DIR_NAME) / "sessions"


def media_dir() -> Path:
    """``.agent-cli/media`` — 기록된 매체의 보관본 ``<sha256>.<ext>`` (v10.101.0 그림,
    ``media.make_ref`` 가 쓴다). ``tmp`` 밖인 이유: 모델이 임시 파일 자리로 안내받는
    곳이라 통째로 지울 수 있다. 지워도 안전하다 — 보관본이 없으면 해시가 맞는 원본을
    읽는다. cwd 상대(``scratch_dir`` 와 같은 이유)."""
    return Path(_DIR_NAME) / "media"


def scratch_dir() -> Path:
    """``.agent-cli/tmp`` — 모델의 임시 파일(중간 결과·보조 스크립트·백업본)과
    하니스 하위 디렉토리(``jobs/``·``downloads/``·``uploads/``)의
    집. 세션을 조립할 때(main ``_build_context``) 만들어 둔다 (v10.90.0) —
    종전엔 프롬프트가 "없으면 만들라" 고만 했고, 벤치 27 트라이얼 중 5 에서
    모델이 잊은 채 거기에 쓰다 "Directory nonexistent" 로 한 턴씩 잃었다
    (`savefig` 두 건 포함). cwd 상대 — 세션 경로와 같은 이유로 표시 형태를
    바꾸지 않는다."""
    return Path(_DIR_NAME) / "tmp"


def display_path(path: str | Path) -> str:
    """A path as the MODEL should see it: relative to the working directory when
    it lives under it, absolute otherwise.

    Every path the loop hands back becomes an argument the model echoes into its
    next call, and an ``action_input`` is re-fed on every turn after it — so a
    nudge that points at
    ``/Users/…/data/ws/b5rztq/.agent-cli/sessions/…/oversized/shell-3f9ac2.txt``
    teaches the model to spend that prefix repeatedly, while the identical
    ``.agent-cli/sessions/…/oversized/shell-3f9ac2.txt`` resolves to the same
    file (nothing in the process ever changes cwd). The headless temp-dir
    fallback lives outside the working directory and correctly stays absolute.
    """
    try:
        return path_text(Path(path).resolve().relative_to(Path.cwd().resolve()))
    except (ValueError, OSError):
        return str(path)


def path_text(path: PurePath) -> str:
    """보이고 기록되는 경로의 글자 — 상대 경로는 어느 OS 에서나 ``/``(``src/a.py``), 절대 경로는 이 OS 의 글자.

    Windows 의 ``str(Path)`` 는 ``src\\a.py`` 라 같은 출력 안에서 ``/``(하니스가 고정으로 쓰는 곳)와 섞였고, 따옴표 없이
    셸에 옮기면 bash 가 ``\\`` 를 먹었다. POSIX 에서는 ``str`` 과 같은 글자다."""
    return str(path) if path.is_absolute() else path.as_posix()
