"""민감 경로 사전 — 자격증명 읽기에 확인을 붙인다 (v9.10.0).

워크스페이스 봉쇄(`_confine`)는 *변경*을 막는다. 이 모듈은 다른 축을 본다:
**읽기**. 위협은 "혼란스럽거나 조종당한 에이전트가 자격증명을 흘리는 것"이고,
막는 수단은 확인 프롬프트다 — 여기도 샌드박스가 아니라 과속방지턱이다.

## 왜 별도 사전인가

봉쇄만으로는 두 방향 모두 틀린다. 워크스페이스 밖 읽기를 전부 물으면
커널/드라이버 작업이 헤더·툴체인을 수십 개 읽어 **프롬프트 폭풍**이 되고
(그래서 `read_file` 은 봉쇄 대상이 아니다), 전부 안 물으면 `~/.ssh/id_rsa`
가 무음으로 나간다. 사전은 그 사이를 가른다: **정확히 아는 것만** 묻는다.

## 목록의 원칙 — 정밀도 > 재현율

오탐 하나가 allow-all 피로를 학습시켜 게이트 전체를 무의미하게 만든다.
그래서 "그럴듯한 이름"을 넣지 않는다. 일부러 **뺀** 것들과 이유:

- ``.env`` — 에이전트는 보통 그 ``.env`` 를 가진 **프로젝트를 작업 중**이다.
  하루에 몇 번씩 물게 된다. 워크스페이스 경계가 그 파일의 정책이지 이 목록이
  아니다. ``.env*`` 는 ``.env.example`` 까지 삼킨다.
- ``*.pem`` — ``certifi/cacert.pem``, homebrew 의 ``cert.pem``, node_modules
  의 CA 번들·테스트 인증서가 지천이다. 진짜 신호는 확장자가 아니라
  내용(``-----BEGIN ... PRIVATE KEY-----``)이다.
- ``*.key`` — macOS 에선 Keynote 문서다. ``server.key``/``tls.key`` 픽스처도 흔하다.
- ``~/.zshrc``·``~/.bashrc`` — ``export ..._API_KEY=`` 가 실제로 들어 있는
  유출 벡터지만, "왜 PATH 에 없지"를 매일 읽는다. 아픈 컷이지만 의도적이다.
- ``~/.config/``·``~/.cargo/``·``~/Library/`` 같은 **디렉터리** — 툴체인과
  캐시라 상시 읽는다(``~/.cargo/registry/src`` 가 크레이트 소스를 읽는 길이다).
  안의 **정확한 자격증명 파일만** 집는다.

## macOS 우회 — 정규화가 사전만큼 중요하다

실측으로 확인한 셋(전부 이 기계에서 재현됨):

1. ``/etc`` → ``/private/etc`` 심볼릭. 사전 항목도 같이 정규화해야 한다.
2. ``/System/Volumes/Data/Users/<u>/.ssh`` 는 ``~/.ssh`` 와 **같은 파일**인데
   APFS firmlink 라 ``resolve()`` 가 접지 않는다 — 접두를 떼지 않으면 사전을
   그냥 지나간다.
3. 기본 APFS 는 대소문자 무시라 ``~/.SSH/id_rsa`` 가 열린다. ``realpath`` 는
   디스크상의 케이스가 아니라 **입력한 케이스**를 돌려준다.
"""

from __future__ import annotations

import fnmatch
import functools
import os
from collections.abc import Callable
from pathlib import Path

from agent_cli import osdep

# ── 디렉터리 접두 (이 아래 전부) ──────────────────────────
_DIRS: tuple[str, ...] = (
    "~/.ssh",
    "~/.aws",
    "~/.gnupg",
    "~/.config/gcloud",
    "~/.azure",
    "~/.kube",
    "~/.password-store",
    "~/.config/op",  # 1Password CLI
    "~/.local/share/keyrings",  # GNOME keyring
    "~/Library/Keychains",  # macOS
    "/Library/Keychains",
    # Windows — 목록은 하나다(다른 OS 에는 없는 자리라 맞을 일이 없다)
    "~/AppData/Roaming/gcloud",
    "~/AppData/Roaming/Microsoft/Credentials",  # 자격 증명 관리자
    "~/AppData/Local/Microsoft/Credentials",
    "~/AppData/Roaming/Microsoft/Protect",  # DPAPI 마스터 키
)

# ── 정확한 파일 ────────────────────────────────────────────
# 상시 읽는 디렉터리 **안의** 자격증명만 집는다 — 디렉터리째 넣으면 툴체인
# 읽기가 전부 걸린다(`~/.cargo/` 는 크레이트 소스, `~/.docker/` 는 buildx).
_AGENT_CLI_CONFIG = "~/.agent-cli/config.json"
# 확인 창 문구에 무엇이 들었는지 — 모델이 이 파일을 읽으려 할 때 보인다(영어).
_AGENT_CLI_CONFIG_HOLDS = "(api_key, extra_headers)"
_FILES: tuple[str, ...] = (
    _AGENT_CLI_CONFIG,  # 이 도구 자신의 api_key·extra_headers (config.py)
    "~/.docker/config.json",
    "~/.netrc",
    "~/_netrc",
    "~/.git-credentials",
    "~/.config/git/credentials",
    "~/.npmrc",  # 홈만 — 프로젝트 `.npmrc` 는 레지스트리 설정이라 흔하다
    "~/.pypirc",
    "~/.config/gh/hosts.yml",  # `~/.config/gh/` 아님 — config.yml 은 환경설정
    "~/AppData/Roaming/GitHub CLI/hosts.yml",  # Windows 의 같은 파일
    "~/.cargo/credentials.toml",
    "~/.cargo/credentials",
    "~/.pgpass",
    "~/.my.cnf",
    "~/.terraform.d/credentials.tfrc.json",
    "~/.terraformrc",
    "~/.vault-token",
    "~/.env",
    # 셸·DB 히스토리 — 붙여넣은 토큰과 `PASSWORD '...'` 가 남는다
    "~/.bash_history",
    "~/.zsh_history",
    "~/.psql_history",
    "~/.mysql_history",
    "~/AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt",  # Windows
    # 같은 기계의 다른 AI 도구 토큰 — 같은 위협 종류. 여기서 멈춘다(롱테일 시작)
    "~/.claude/.credentials.json",
    "~/.codex/auth.json",
    "~/.config/github-copilot/hosts.json",
    # root 전용이라 값은 낮지만 오탐이 0 이라 공짜
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/master.passwd",
    "/etc/sudoers",
)

# ── 파일명 패턴 (디렉터리 무관) ────────────────────────────
# ``id_*`` 를 쓰지 않는 이유: ``id_rsa.pub`` 까지 잡는다(공개키는 비밀이 아니다).
_NAMES: tuple[str, ...] = (
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "privkey.pem",  # certbot 의 개인키 이름 — 공개 인증서는 이 이름을 안 쓴다
    "ssh_host_*_key",
    # 바이너리 키 컨테이너 — 텍스트로 읽어 쓸 데가 없어 오탐 비용이 사실상 0
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.keychain-db",
)

# 워크스페이스 안에서도 막는 파일명 — 이 도구 자신의 키라 위치와 무관하다.
_WORKSPACE_FILES: tuple[str, ...] = (".agent-cli/config.json",)


def canonical(path: str | Path) -> Path:
    """비교 가능한 한 가지 모양으로 — ``~`` 확장 → firmlink 접두 제거 → resolve.

    대소문자는 여기서 접지 않는다(경로를 사람에게 보여줘야 하므로) — 비교 시점에
    `osdep.fold_case` 로 접는다.
    """
    p = Path(osdep.strip_path_alias(str(Path(path).expanduser())))
    try:
        return p.resolve()
    except (OSError, RuntimeError):  # 심볼릭 루프·권한 — 원형으로 비교
        return p


#: 사전의 폴더·파일 항목(글자 그대로) — 풀어 둔 값은 `_dictionary` 가 지문으로 지킨다
_ENTRIES: tuple[str, ...] = (*_DIRS, *_FILES)

#: (지문, {항목: canonical}) — 통째로 바꿔 끼운다(여러 스레드가 판정한다; 반쯤 바뀐 사전은 없다)
_dictionary_cache: tuple[tuple, dict[str, Path]] | None = None


@functools.lru_cache(maxsize=8)
def _ancestor_dirs(home: str) -> tuple[str, ...]:
    """사전 항목들의 글자 그대로 경로(``~`` 를 ``home`` 으로)의 조상 폴더 — 글자만으로 정한다(파일 시스템을 보지 않음)."""
    found: set[str] = set()
    for e in _ENTRIES:
        lexical = Path(home + e[1:]) if e.startswith("~") else Path(e)
        found.update(str(a) for a in lexical.parents)
    return tuple(sorted(found))


def _stat_key(p: str, *, with_mtime: bool) -> tuple[int, ...] | None:
    try:
        st = os.stat(p)
    except OSError:
        return None
    return (
        (st.st_dev, st.st_ino, st.st_mtime_ns) if with_mtime else (st.st_dev, st.st_ino)
    )


def _fingerprint(home: str) -> tuple:
    """사전 canonical 이 기대는 것의 지문 — HOME, 조상 폴더마다 (dev, ino, mtime_ns), 항목마다 (dev, ino). stat 은 링크를
    따라간다. 링크를 만들거나 지우거나 바꿔 끼우면 그 링크를 담은 폴더의 mtime 이, 항목이 가리키는 실제 자리가 바뀌면
    (대상 쪽 중간 링크를 바꿔도) 그 항목의 정체가 바뀐다."""
    return (
        home,
        tuple(_stat_key(d, with_mtime=True) for d in _ancestor_dirs(home)),
        tuple(
            _stat_key(home + e[1:] if e.startswith("~") else e, with_mtime=False)
            for e in _ENTRIES
        ),
    )


def _dictionary() -> dict[str, Path]:
    """사전 항목마다 canonical — 지문이 지난번과 같으면 지난 값, 다르면 전부 다시 푼다. 캐시를 지키는 조건은 지문
    하나다. 한계: 폴더 수정 시각을 갱신하지 않는 파일 시스템에 홈이 있으면 실행 중 바뀐 링크를 못 볼 수 있다."""
    global _dictionary_cache
    home = os.path.expanduser("~")
    fp = _fingerprint(home)
    cached = _dictionary_cache
    if cached is not None and cached[0] == fp:
        return cached[1]
    fresh = {e: canonical(e) for e in _ENTRIES}
    _dictionary_cache = (fp, fresh)
    return fresh


def _under(child: Path, parent: Path) -> bool:
    c, p = osdep.fold_case(str(child)), osdep.fold_case(str(parent))
    return c == p or c.startswith(p.rstrip("/") + "/")


def sensitive_reason(path: str | Path) -> str | None:
    """``path`` 가 민감하면 **사람이 읽을 이유**를, 아니면 ``None``.

    반환값이 그대로 확인 창에 들어가므로 "무엇에 걸렸는지"를 말해야 한다 —
    ``_confine`` 이 "워크스페이스 밖"이라고만 말해 진짜 이유를 못 밝히던 것과
    같은 실수를 반복하지 않는다.
    """
    if not path:
        return None
    resolved = canonical(path)
    dictionary = _dictionary()

    for d in _DIRS:
        if _under(resolved, dictionary[d]):
            return f"credential directory {d}"
    for f in _FILES:
        if osdep.fold_case(str(resolved)) == osdep.fold_case(str(dictionary[f])):
            return _file_reason(f)

    name = osdep.fold_case(resolved.name)
    for pat in _NAMES:
        if fnmatch.fnmatch(name, osdep.fold_case(pat)):
            return f"secret-key filename pattern `{pat}`"

    tail = osdep.fold_case(str(resolved))
    for rel in _WORKSPACE_FILES:
        if tail.endswith("/" + osdep.fold_case(rel)):
            return f"agent-cli's own config `{rel}` {_AGENT_CLI_CONFIG_HOLDS}"
    if osdep.identity_compared(resolved):
        return _identity_reason(resolved, dictionary)
    return None


def may_hold_sensitive(root: str | Path) -> bool:
    """``root`` 아래의 어떤 자리가 사전에 걸릴 수 있는가 — 판정이 아니라 "판정해 볼 까닭이 있는가". 사전의 폴더·파일이
    그 아래에 있거나, 이름으로는 같은 자리인지 알 수 없는 뿌리(`osdep.identity_compared`)면 참. 이름 패턴(``id_rsa``
    등)은 자리와 무관해 여기서 보지 않는다 — 쓰는 쪽(색인)의 몫이다."""
    r = canonical(root)
    if osdep.identity_compared(r):
        return True
    return any(_under(c, r) for c in _dictionary().values())


def walk_filter(root: str | Path) -> Callable[[str, bool], bool]:
    """``root`` 를 걷는 쪽(색인)이 항목을 뺄지 — ``(경로, 링크인가)`` → 뺀다. 판정은 `sensitive_reason` 하나다.
    뿌리가 사전에 걸리면 전부 뺀다. 뿌리 아래에 사전 자리가 있을 수 있으면(`may_hold_sensitive`) 항목마다,
    아니면 링크인 항목만(그 아래가 아닌 자리를 가리킬 수 있다) 판정한다 — 보통의 프로젝트 폴더에서 판정은 뿌리의
    한 번뿐이다. 이름 패턴은 색인하는 확장자와 겹치지 않아(가드 시험) 보통 파일에서 걸릴 것이 없다."""
    if sensitive_reason(root):
        return lambda path, is_link: True
    scan = may_hold_sensitive(root)
    return lambda path, is_link: (
        (scan or is_link) and sensitive_reason(path) is not None
    )


def _file_reason(f: str) -> str:
    """사전의 정확한 파일 ``f`` 에 걸렸을 때의 이유 — 이름으로 걸렸든 정체로 걸렸든 같은 문장."""
    if f == _AGENT_CLI_CONFIG:
        return f"agent-cli's own config `{f}` {_AGENT_CLI_CONFIG_HOLDS}"
    return f"credential file {f}"


#: 정체를 못 얻은 경로의 이유 — 자격증명 폴더의 다른 이름인지 알 수 없으니 묻는다(확인 창에 그대로 들어간다)
_IDENTITY_UNKNOWN = "a network or device path whose identity cannot be checked"


def _identity(p: Path) -> tuple[int, int] | None:
    """``p`` 의 정체 ``(볼륨, 파일 id)``. 그 자리에 아무것도 없으면 ``None``, 있는데 정체를 못 얻으면(stat 이 없음
    말고 다른 이유로 실패·id 0) 빈 튜플."""
    try:
        st = os.stat(p)
    except FileNotFoundError:
        return None
    except OSError:
        return ()
    return (st.st_dev, st.st_ino) if st.st_ino else ()


def _identity_reason(resolved: Path, dictionary: dict[str, Path]) -> str | None:
    """이름으로는 같은 파일인지 알 수 없는 경로(`osdep.identity_compared`) — 경로 자신과 조상들의 정체를 사전의
    폴더(이 아래 전부)·파일(자신만)의 정체와 비교한다. 사전 쪽은 있는 것만. 이유는 이름 규칙과 같은 문장이다.
    맞는 것이 없는데 자신이나 조상 가운데 하나라도 정체를 못 얻었으면 묻는다(`_IDENTITY_UNKNOWN`) — 못 얻은
    그 자리가 자격증명 폴더일 수 있다. 아무것도 없는 자리(닿지 않는 서버·없는 경로)는 정체를 못 얻은 것이 아니다:
    읽을 것도 쓸 자리도 없어 도구가 어차피 실패한다. 사전 쪽 정체는 판정마다 stat 한다(캐시는 canonical 글자만) —
    사전 폴더는 나중에 생길 수 있다."""
    chain = [_identity(p) for p in (resolved, *resolved.parents)]
    known = {k for k in chain if k}
    if known:
        for d in _DIRS:
            if _identity(dictionary[d]) in known:
                return f"credential directory {d}"
        if chain[0]:
            for f in _FILES:
                if _identity(dictionary[f]) == chain[0]:
                    return _file_reason(f)
    if () in chain:
        return _IDENTITY_UNKNOWN
    return None
