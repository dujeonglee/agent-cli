"""Workspace path confinement (default-on).

Gate the filesystem-MUTATING tools (write_file / edit_file) and shell to the
launch workspace: an op whose path resolves OUTSIDE the workspace root asks the
user for confirmation before proceeding. Reuses the same confirmation the
dangerous-command guard uses (a numbered ``c-N`` the call waits on —
``agent_cli.confirm``).

Threat model: accident prevention + a speed bump against an agent wandering out
of its workspace. This is NOT a sandbox — shell path extraction is best-effort
(it cannot see paths inside ``$(...)``, ``python -c "..."``, or shell variables);
true isolation requires an OS sandbox. ``read_file`` is intentionally NOT
workspace-gated: driver / kernel work reads toolchains and headers outside the
workspace by the dozen, so gating reads would be a prompt storm that just trains
allow-all fatigue. Only mutations and shell (which can write / exfiltrate) are
confined.

**민감 경로는 별개 축이다** (v9.10.0, `_sensitive`): 자격증명 사전에 걸리는
경로는 **읽기에도** 확인을 받는다 — `read_file` 과 `cat ~/.ssh/id_rsa` 가 같은
파일에 다르게 굴면 그건 일관성이 아니라 우연이다. 봉쇄는 워크스페이스 경계를,
사전은 "무엇을 읽느냐"를 본다. `guard(check_workspace=False)` 가 후자만 건다.

시스템 임시 디렉터리(`temp_roots`)는 안으로 친다 (v10.103.0) — 사용자의 것이
없고 유출 경로도 아니며, 비대화형 방에서 `/tmp` 한 토큰이 거절이 됐다. 민감
사전은 그대로 건다.

셸 판정의 세 규칙 (v10.135.1 — 과거 거절 재판정에서 남은 오탐 세 갈래):

- **명령 단어는 경로가 아니다** — `/usr/bin/python t.py` 의 실행 파일(대입·짧은 래퍼 뒤 포함)은
  워크스페이스 검사에서 뺀다. 같은 세그먼트의 다른 토큰은 그대로 보고, 민감 사전은 건다.
- **입력 리다이렉트 `<` 는 읽기다** — 대상은 워크스페이스 검사에서 뺀다(`<<`·`<<<`·`<>` 는
  아님). 민감 사전은 건다(`cat < ~/.ssh/id_rsa`).
- **리다이렉트는 따옴표 밖에서, 그 세그먼트에만** — 판정은 따옴표·이스케이프를 가린
  문자열(`_unquoted_mask`)에서 하고, 한 세그먼트의 `>` 가 다른 세그먼트를 "바꿀 수 있음"
  으로 올리지 않는다.

Root = the process cwd at call time, or ``AGENT_CLI_WORKSPACE_ROOT`` if set.
agent-board spawns each instance with cwd = its post workspace, so the default
lands exactly right. Disable entirely with ``AGENT_CLI_WORKSPACE_CONFINE=0``.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
import time
from pathlib import Path

from agent_cli import confirm, osdep
from agent_cli.tools._sensitive import sensitive_reason
from agent_cli.tools.result import ToolResult

_ENABLE_ENV = "AGENT_CLI_WORKSPACE_CONFINE"
_ROOT_OVERRIDE_ENV = "AGENT_CLI_WORKSPACE_ROOT"

# Session "always allow" roots: resolved directory subtrees the user has
# greenlit for the rest of this process (the path form of shell.py's
# keyword-based ``_session_allowlist``). A path passes the gate if it resolves
# under any allowlisted root. Cleared when the process exits.
_session_root_allowlist: set[str] = set()


def enabled() -> bool:
    """Default-on. Set ``AGENT_CLI_WORKSPACE_CONFINE=0`` to disable — for batch /
    CI runs with no human to answer, or deployments that confine another way."""
    return os.environ.get(_ENABLE_ENV, "1") != "0"


def workspace_root() -> Path:
    """The confinement root: ``AGENT_CLI_WORKSPACE_ROOT`` if set, else the
    process cwd. Resolved (``..`` collapsed, symlinks followed) so containment
    checks compare canonical paths."""
    root = os.environ.get(_ROOT_OVERRIDE_ENV) or os.getcwd()
    return Path(root).resolve()


def resolve_within(path: str, *, root: Path | None = None) -> tuple[Path, bool]:
    """Resolve ``path`` (relative → against ``root``) and report whether it lands
    inside the workspace root. ``resolve()`` collapses ``..`` and follows
    symlinks, so both traversal and symlink escapes are caught. A nonexistent
    target (writing a new file) still resolves — its would-be location is what
    gets checked.

    ``~`` 은 **셸이 확장한다** — `tool_shell` 은 ``shell=True`` 로 돌리므로
    ``cp x ~/.ssh/authorized_keys`` 는 실제 홈에 쓴다. 그런데 ``Path.resolve()``
    는 ``expanduser`` 를 하지 않아 ``<워크스페이스>/~/.ssh/...`` 로 풀렸고,
    **워크스페이스 안**으로 판정돼 게이트가 통째로 비켜갔다 (v9.10.0 수리).
    ``_path_candidate`` 가 ``~/`` 를 일부러 후보로 잡고 있었는데 그 다음 단계가
    무효화하던, 소리 없는 구멍이다."""
    r = root or workspace_root()
    p = Path(path).expanduser()
    resolved = (p if p.is_absolute() else r / p).resolve()
    inside = resolved == r or r in resolved.parents
    return resolved, inside


# 쓰기가 무의미한 장치 의사파일 — 밖이지만 묻지 않는다(v9.26.2). `>/dev/null`
# 하나가 "워크스페이스 밖" 확인을 띄워 상주 에이전트를 몇 분씩 세웠다(c28435
# 라이브; 사람이 눌러 줘야 풀렸다). 디스크 상태를 바꿀 수 없는 것만 — 블록
# 장치(`/dev/disk0`)·`/dev/mem` 류는 여전히 묻는다. 판정은 `osdep.is_device`(OS 마다 — Windows 는 적힌 글자로만).


# 시스템 임시 디렉터리는 묻지 않는다 (v10.103.0). 봉쇄의 위협 모델은 사고 방지와
# 워크스페이스 밖으로 새는 것의 속도 제한인데, 임시 디렉터리에는 사용자의 파일이
# 없고 유출 경로도 아니다. 모델이 고르지 않아도 컴파일러·pip·pytest·`mktemp` 가
# 명령줄에 `/tmp` 를 올리고, 클라이언트가 안 붙은 방·배치 런에서는 확인이 아니라
# **거절**이 되어 호출이 통째로 실패했다(A/B 런 기록). 장치 의사파일 통과와 같은 논리.
# 단 두 축은 그대로다: 비교는 resolve 결과라 `/tmp` 안에 심어 둔 바깥행 심링크는
# 여전히 밖이고, 민감 경로 사전(`/tmp/id_rsa`)은 `guard` 가 이 통과보다 먼저 본다.
# 범위는 이름이 "임시" 인 디렉터리 셋뿐 — `~/Downloads` 나 캐시 디렉터리까지
# 넓히면 봉쇄가 있는 의미가 없다.
def temp_roots() -> frozenset[Path]:
    """시스템 임시 루트(resolve 됨): ``tempfile.gettempdir()``(``$TMPDIR``·``%TEMP%``)
    ·``/tmp``·``/var/tmp`` 중 실제로 있는 것. 캐시하지 않는다 — ``guard`` 가 밖
    경로를 만났을 때만 부르므로 비용이 없고, 테스트가 바꿔 끼울 수 있다."""
    roots = set(osdep.system_temp_dirs())
    return frozenset(Path(r).resolve() for r in roots if os.path.isdir(r))


def _temp_pass(resolved: Path) -> bool:
    for root in temp_roots():
        if resolved == root or root in resolved.parents:
            return True
    return False


# 글로브 문자 — `rm -rf /tmp/build/*` 는 글로브 앞 디렉터리로 판정한다.
_GLOB = re.compile(r"[*?\[]")


def scratch_root() -> Path:
    """`.agent-cli/tmp` 의 resolve 경로 (워크스페이스 루트 기준)."""
    from agent_cli.paths import scratch_dir

    return (workspace_root() / scratch_dir()).resolve()


def temp_targets_only(cmd: str, keywords) -> bool:
    """`rm`·`rmdir`·`mv` 가 건드리는 것이 **전부** 임시 자리 안인가 — 위험 명령
    확인을 건너뛸 근거 (v10.104.0). 임시 자리 = 시스템 임시 루트(`temp_roots`)와
    `.agent-cli/tmp`. 사용자 결정: 임시 파일은 그야말로 임시라 지우는 데 확인이
    필요 없다 — 봉쇄가 임시 디렉터리를 묻지 않게 된 v10.103.0 과 같은 축.

    보수적으로 판정한다 — 애매하면 False(= 묻는다):
    - 키워드가 세그먼트의 **첫 토큰**이어야 한다. `xargs rm`·`find -exec rm`·
      `sudo rm` 은 대상을 알 수 없으니 묻는다.
    - 옵션(`-` 로 시작) 뒤의 토큰이 전부 대상이고, 대상이 하나는 있어야 한다.
    - 대상은 임시 루트 **아래**여야 한다 — 루트 자체(`rm -rf /tmp`)는 묻는다. 글로브는
      글로브 앞 디렉터리로 판정한다(`/tmp/build/*` 통과, `/tmp/*` 질문).
    - 상대 경로는 워크스페이스 루트 기준으로 푼다 — `.agent-cli/tmp/x` 는 통과,
      `src/a.c` 는 묻는다. 그래서 `mv src/a.c /tmp/` 처럼 워크스페이스 파일을
      밖으로 옮기는 것도 묻는다.
    - resolve 결과로 보므로 바깥행 심링크는 묻고, 민감 이름(`id_rsa`)도 묻는다.
    """
    try:
        tokens = shlex.split(cmd, posix=True)
    except ValueError:
        return False
    roots = set(temp_roots()) | {scratch_root()}
    seen = False
    for seg in _shell_segments(tokens):
        if not any(t in keywords for t in seg):
            continue
        seen = True
        if seg[0] not in keywords:
            return False
        targets = [t for t in seg[1:] if not t.startswith("-")]
        if not targets or not all(_temp_target(t, roots) for t in targets):
            return False
    return seen


def _temp_target(tok: str, roots: set[Path]) -> bool:
    m = _GLOB.search(tok)
    if m:
        prefix = tok[: m.start()]
        tok = prefix if prefix.endswith("/") else os.path.dirname(prefix)
        if not tok:
            return False
    resolved, _ = resolve_within(osdep.native_path(tok))
    if sensitive_reason(resolved):
        return False
    return any(root in resolved.parents for root in roots)


def _allowlisted(resolved: Path) -> bool:
    for root in _session_root_allowlist:
        rp = Path(root)
        if resolved == rp or rp in resolved.parents:
            return True
    return False


# A shell token that names a path we can meaningfully resolve against the
# workspace: an absolute path (``/…`` or ``~/…``) or an explicit ``..`` escape.
# Bare relative names (``foo.txt``, ``src/main.c``) resolve INSIDE the workspace
# so they never gate; we only pull out tokens that could point outside.
def _is_line_comment(t: str) -> bool:
    """``//`` 로 시작하는 **주석**인가 — 경로가 아니다 (v9.11.1, 사용자 제보).

    C/C++/Java/JS/Go 주석이 셸 명령에 섞이면(``echo '// note' >> x.c``,
    ``rm /tmp/x  // 주석``) 토큰이 ``/`` 로 시작해 경로 후보가 됐고, ``//`` 는
    POSIX 에서 ``/`` 로 풀려 **"워크스페이스 밖"** 확인이 떴다.

    **``//etc/passwd`` 는 제외하면 안 된다** — 셸이 실제로 ``/private/etc/passwd``
    로 풀어 쓰기 때문이다(실측). 그래서 ``//`` 접두를 통째로 버리지 않고 **둘만**
    거른다:

    1. 슬래시만 있는 토큰(``//``, ``///``) — 가리키는 대상이 없다. 맨 ``/`` 를
       후보에서 빼는 것과 같은 판단이다.
    2. ``//`` 바로 뒤가 공백 — 주석 표기이지 경로 구분자일 수 없다.

    남는 틈: ``//주석`` 처럼 공백 없이 붙여 쓴 주석은 ``//etc`` 와 문자열로
    구별되지 않아 여전히 후보다. 대부분의 주석 스타일이 ``//`` 뒤에 공백을
    두므로 실전 빈도가 낮고, 반대 방향(진짜 경로를 놓치는 것)이 더 나쁘다.
    """
    if not t.startswith("//"):
        return False
    rest = t[2:]
    return rest.strip("/") == "" or rest[:1].isspace()


def _path_candidate(tok: str) -> str | None:
    # ``2>/tmp/err.log`` — 숫자 fd 가 붙은 리다이렉션도 대상이 경로다. 종전엔
    # ``<>`` 만 벗겨 ``2>`` 토큰이 통째로 버려졌고, 밖으로 쓰는 stderr 리다이렉션이
    # 게이트를 비켜갔다(v9.26.2).
    t = re.sub(r"^\d*[<>]+", "", tok.strip("'\""))
    # --flag=/path  →  /path
    if t.startswith("--") and "=" in t:
        t = t.split("=", 1)[1]
    # short flag with attached value: -I/usr/include, -C/usr/src  →  the path.
    # A bare short flag (-rf, -C) has no path once stripped → skip.
    elif len(t) >= 2 and t[0] == "-" and t[1].isalpha():
        t = re.sub(r"^-[A-Za-z]+", "", t)
        if not t:
            return None
    if not t:
        return None
    if _is_line_comment(t):
        return None
    # Git Bash 의 ``//F`` 는 프로그램의 스위치다(``taskkill //F //PID …`` — 하니스의 멈추는 법 안내) — 경로가 아니다
    if osdep.is_switch_word(t):
        return None
    # 절대 경로 — `/…`·`~/…`, 그리고 그 OS 가 절대로 읽는 모양(Windows 의 `C:/x`·`//server/share`; POSIX 에서는
    # `/` 로 시작하는 것과 같아 더해지는 것이 없다)
    if t.startswith(("/", "~/")) or t == "~" or Path(t).is_absolute():
        return t
    if t == ".." or t.startswith("../") or "/../" in t:
        return t
    return None


# 경로로 보기 어려운 글자 — 정규식/awk 프로그램에 흔하고, 봉쇄할 가치가 있는
# 경로에는 사실상 안 나온다. **일부러 뺀 것**과 이유:
#   ``( )``      "Photo (1).jpg" 같은 실제 파일명
#   ``+``        /usr/include/c++/13
#   ``* ? [ ]``  글로브 — 경로를 가리키는 게 맞다
#   공백         "/Users/me/My Documents/f" (macOS 에 흔하다)
# 이 넷만으로 `/^start/…`(^) · `{print $2}`({,$) · `(users|posts)`(|) 가 걸린다.
# 셸 단어의 ``$`` 는 bash 규칙대로 뒤에 변수 이름·``{``·``(``·특수 인자가 올 때만 변수(정규식·awk 글자로 본다) —
# ``C$/``(Windows 관리 공유)의 ``$`` 는 글자라 판정까지 간다. here-doc 본문·줄 주석은 셸 단어가 아니라(셸이 펼치지
# 않는다) 지금 판정 그대로 — ``$`` 가 든 단어는 판정 전에 빠진다(본문의 정규식 ``/[0-9]*$/`` 가 경로로 잡히지 않게).
_IMPLAUSIBLE_IN_PATH = re.compile(r"[\^|{}]|\$(?=[A-Za-z_{(0-9$?!#@*-])")
_IMPLAUSIBLE_IN_TEXT = re.compile(r"[\^$|{}]")

# 세그먼트 경계 — 배칭된 명령을 명령별로 가른다.
_SEGMENT_OPS = {"&&", "||", "|", ";", "&", "\n", "(", ")", "{", "}"}

# 리다이렉션은 **셸**이 쓴다 — 명령이 무엇이든 그 줄은 파일을 만든다.
_REDIRECT = re.compile(r"(^|[^<>])>{1,2}")
# 리다이렉션의 **대상** — ``2>/dev/null``·``>&2``·``> out.txt`` 의 오른쪽.
_REDIRECT_TARGET = re.compile(r"(?:^|[^<>])\d*>{1,2}\s*(\S+)")

# 파일을 만들거나 지우지 **못하는** 명령. 여기 없으면 "바꿀 수 있음"으로
# 떨어져 지금까지와 똑같이 검사된다 — 목록이 불완전해도 구멍이 안 생긴다.
_READ_ONLY_CMDS = frozenset(
    (
        # 내용 보기
        "ls",
        "cat",
        "head",
        "tail",
        "wc",
        "diff",
        "cmp",
        "stat",
        "file",
        "du",
        "df",
        "ps",
        "echo",
        "printf",
        "date",
        # 경로/이름 계산
        "which",
        "type",
        "basename",
        "dirname",
        "realpath",
        "readlink",
        "pwd",
        # 텍스트·바이너리 훑기
        "cut",
        "tr",
        "uniq",
        "column",
        "jq",
        "yq",
        "xxd",
        "od",
        "strings",
        "nm",
        "objdump",
        "readelf",
        # 검색 — 정규식 오탐의 진원지였다
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ag",
        "ack",
    )
)

# 같은 이름이 **플래그로** 쓰기가 되는 것들 — 플래그가 있으면 읽기 판정 취소.
_WRITE_FLAGS: dict[str, frozenset[str]] = {
    "sed": frozenset({"-i", "--in-place"}),
    "sort": frozenset({"-o", "--output"}),
    "find": frozenset(
        {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fls"}
    ),
}


def _quote_kinds(cmd: str) -> list[str]:
    """글자마다 따옴표 종류 — 셸 명령의 단어 나누기는 이 하나로 한다(가림 문자열·펼침이 같이 쓴다).

    ``""`` 따옴표 밖 · ``"'"`` 홑따옴표 안 · ``'"'`` 쌍따옴표 안 · ``"q"`` 여닫는 따옴표 글자 · ``"\\"`` 역슬래시와
    그것이 가린 글자(따옴표 밖이나 쌍따옴표 안). 끼워 넣은 글(heredoc 본문)은 모른다 — 펼침이 따로 건너뛴다."""
    kinds: list[str] = []
    quote = ""
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if quote:
            if ch == quote:
                quote = ""
                kinds.append("q")
            elif ch == "\\" and quote == '"' and i + 1 < len(cmd):
                kinds += ['"\\', '"\\']
                i += 1
            else:
                kinds.append(quote)
        elif ch in ("'", '"'):
            quote = ch
            kinds.append("q")
        elif ch == "\\" and i + 1 < len(cmd):
            kinds += ["\\", "\\"]
            i += 1
        else:
            kinds.append("")
        i += 1
    return kinds


def _unquoted_mask(cmd: str) -> str:
    """같은 길이의 문자열 — 홑·쌍따옴표 안(과 이스케이프된 문자)은 ``x`` 로 가려
    정규식이 인용부 밖만 보게 한다(따옴표 글자와 따옴표 안의 줄바꿈은 그대로). 끼워 넣은 글(heredoc 본문)은
    가리지 못한다 — 종전 거부 판별도 같은 한계였고, 지운 것은 결과에 적으므로 모델이 본다.

    봉쇄의 리다이렉트·세그먼트 판정과 셸 도구의 데몬화 조각 지우기(`shell.py`)가 같이
    쓴다 (v10.135.1 에 `shell.py` 에서 옮겨 왔다 — 한 벌). 글자마다의 종류는 `_quote_kinds`."""
    return "".join(
        ch if kind in ("", "q") or (ch == "\n" and kind in ("'", '"')) else "x"
        for ch, kind in zip(cmd, _quote_kinds(cmd))
    )


# 따옴표 밖의 명령 구분자 — 원문을 세그먼트로 가른다(리다이렉트를 그 세그먼트에만
# 귀속시키려고). `>&2`·`<&0`·`&>f` 의 `&` 는 구분자가 아니다. 줄바꿈도 가른다 — shlex 는
# 줄바꿈을 공백으로 읽어 `ls /x` 줄과 다음 줄의 `rm` 이 한 세그먼트가 됐다.
# 괄호는 **가르지 않는다**: `rm $(echo /etc/x)` 의 안쪽을 따로 떼면 `echo` 세그먼트(읽기
# 전용)가 되어 `rm` 의 실제 인자가 빠진다. 종전처럼 바깥 명령과 한 세그먼트로 둔다.
_RAW_SEP = re.compile(r"&&|\|\||[;\n|]|(?<![<>])&(?!>)")


def _raw_segments(cmd: str) -> list[str]:
    """원문을 따옴표 밖 구분자로 가른 조각들 (빈 조각 제외)."""
    mask = _unquoted_mask(cmd)
    out: list[str] = []
    start = 0
    for m in _RAW_SEP.finditer(mask):
        out.append(cmd[start : m.start()])
        start = m.end()
    out.append(cmd[start:])
    return [s for s in out if s.strip()]


# 명령 단어 앞에 올 수 있는 변수 대입 (`FOO=1 cmd`).
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# 다음 토큰을 명령으로 실행하는 래퍼 — 그 다음 토큰도 명령 단어다. 짧게 둔다: 목록에
# 없는 래퍼(`nice -n 5` 의 값, `sudo`)는 뒤의 실행 파일이 경로 후보로 남을 뿐이다
# (= 종전 동작, 묻는 쪽으로 틀린다). `sudo` 는 일부러 뺐다 — 권한 상승은 묻는 게 맞다.
_COMMAND_WRAPPERS = frozenset({"env", "time", "nice", "command", "exec"})


def _command_word_indices(seg: list[str]) -> set[int]:
    """세그먼트에서 **실행 파일 자리**의 토큰 위치들 — 대입을 건너뛴 첫 토큰, 그리고
    래퍼(`_COMMAND_WRAPPERS`) 뒤라면 래퍼의 옵션(`-…`)과 대입을 건너뛴 다음 토큰."""
    idx: set[int] = set()
    i, n = 0, len(seg)
    while i < n:
        while i < n and _ASSIGNMENT.match(seg[i]):
            if "$(" in seg[i] or "`" in seg[i]:
                # `FOO=$(rm /etc/x)` — shlex 가 치환 안을 다음 토큰으로 흘린다. 그건
                # 실행 파일 자리가 아니다: 면제를 멈추고 종전처럼 전부 후보로 둔다.
                return idx
            i += 1
        if i >= n:
            break
        idx.add(i)
        if seg[i].rsplit("/", 1)[-1] not in _COMMAND_WRAPPERS:
            break
        i += 1
        while i < n and (seg[i].startswith("-") or _ASSIGNMENT.match(seg[i])):
            i += 1
    return idx


# 입력 리다이렉트 토큰 — ``<f``·``0<f``·맨 ``<``. ``<<``(heredoc)·``<<<``(here-string)·
# ``<>``(읽기쓰기)·``<&``(fd 복제)·``<(``(프로세스 치환)은 아니다.
_INPUT_REDIRECT = re.compile(r"^\d*<(?![<>&(])(.*)$", re.DOTALL)
# 같은 것을 따옴표를 가린 원문에서 — shlex 토큰은 따옴표를 잃어 `cp "<" /out` 의 글자
# ``<`` 와 진짜 리다이렉트를 구별 못 한다. 토큰 판정은 여기서 찾은 대상과 맞을 때만 쓴다.
_INPUT_REDIRECT_OP = re.compile(r"(?<!<)<(?![<>&(])")
_WORD_END = frozenset(" \t\n<>|&;()")


def _input_redirect_targets(raw: str, mask: str) -> list[str]:
    """``raw`` 의 따옴표 밖 입력 리다이렉트 ``<`` 들의 대상 글자(따옴표 벗김)."""
    out: list[str] = []
    for m in _INPUT_REDIRECT_OP.finditer(mask):
        start = m.end()
        while start < len(mask) and mask[start] in " \t":
            start += 1
        end = start
        while end < len(mask) and mask[end] not in _WORD_END:
            end += 1
        word = raw[start:end]
        try:
            word = "".join(shlex.split(word, posix=True))
        except ValueError:
            pass
        if word:
            out.append(word)
    return out


def _shell_segments(tokens: list[str]) -> list[list[str]]:
    """배칭된 명령줄을 명령 단위로 가른다 (``a && b | c; d``).

    ``shlex`` 는 ``&&``/``|`` 는 별도 토큰으로 주지만 ``;`` 는 앞 토큰에
    붙여 준다(``cd /tmp;``) — 둘 다 본다. 세그먼트를 잘못 나누면 곧 누락이라
    **애매하면 나누지 않는다**: 한 덩어리로 남으면 읽기 판정이 안 걸려
    모든 토큰이 후보가 된다(= 지금까지의 동작).
    """
    seg: list[str] = []
    out: list[list[str]] = []
    for tok in tokens:
        if tok in _SEGMENT_OPS:
            out.append(seg)
            seg = []
            continue
        if tok.endswith(";") and len(tok) > 1:
            seg.append(tok[:-1])
            out.append(seg)
            seg = []
            continue
        seg.append(tok)
    out.append(seg)
    return [s for s in out if s]


def _writes_a_file(cmd: str, mask: str | None = None) -> bool:
    """리다이렉션 중 **파일에 쓰는 것**이 하나라도 있나. ``2>/dev/null`` 과
    ``2>&1`` 은 쓰기가 아니다 — 종전엔 ``>`` 만 보고 세그먼트 전체를 "바꿀 수
    있음"으로 올려, ``cat /tmp/a.log 2>/dev/null`` 의 **읽기** 대상 ``/tmp/a.log``
    에 "워크스페이스 밖" 확인을 물었다(c28435 라이브, v9.26.2).

    ``mask`` (``_unquoted_mask(cmd)``)가 오면 리다이렉트는 그 위에서 찾고 대상 글자는
    같은 자리의 원문에서 읽는다 — 따옴표 안의 ``->`` 는 리다이렉트가 아니다."""
    scan = cmd if mask is None else mask
    if not _REDIRECT.search(scan):
        return False
    for m in _REDIRECT_TARGET.finditer(scan):
        target = cmd[m.start(1) : m.end(1)].strip("'\";)")
        if target.startswith("&"):
            continue  # fd 복제 — 파일이 아니다
        if osdep.is_device(target, Path(target).expanduser().resolve()):
            continue
        return True
    return False


def _can_mutate(seg: list[str], redirect_writes: bool) -> bool:
    """이 세그먼트가 파일을 만들/지울 수 있나 — **모르면 True**.

    봉쇄는 *변경*을 막는 장치다(읽기는 `read_file` 과 같은 이유로 게이트하지
    않는다). 그래서 읽기 전용이 확실한 세그먼트는 워크스페이스 검사를 건너뛴다
    — 정규식이 경로로 오인되던 오탐이 여기서 대부분 사라진다.

    ``redirect_writes`` — 이 세그먼트(따옴표 밖)에 파일로 가는 리다이렉션이 있나.
    """
    if not seg:
        return False
    if redirect_writes:
        return True  # 파일로 가는 셸 리다이렉션은 명령 판정을 이긴다
    name = seg[0].rsplit("/", 1)[-1]
    flags = _WRITE_FLAGS.get(name)
    if flags is not None:
        return any(
            t in flags or any(t.startswith(f + "=") for f in flags) for t in seg[1:]
        )
    return name not in _READ_ONLY_CMDS


#: 펼친 경로 단어(중괄호 결과·글롭이 맞은 파일)의 상한 — 명령 하나 전체에. 넘으면 버리지 않고 묻는다
SHELL_EXPANSION_LIMIT = 256
#: 글롭 조회 시간의 상한(초) — 명령 하나 전체에. 넘으면 개수를 넘은 것과 같은 길(묻는다)
SHELL_GLOB_SECONDS = 1.0
#: 확인 창의 사유 — 펼침이 상한을 넘어 그 단어를 판정하지 못했다(시간·개수 어느 쪽이든 같은 문장)
TOO_MANY_TO_CHECK = "the pattern matches too many files to check"
#: 중괄호 펼침의 글자 상한 — 경로가 아닌 단어(``echo {1..100000}``)를 펼치다 멈추지 않게
_BRACE_HARD_LIMIT = 4096
#: here-doc 의 여는 표시 — ``<<EOF``·``<<-'EOF'``·``<< "EOF"`` (``<<<`` here-string 은 아님)
_HEREDOC = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
#: 같은 명령 안에서 HOME 을 바꾸는가 — 그러면 그 명령의 ``$HOME`` 은 모르는 변수다
_HOME_CHANGED = re.compile(r"(?<![\w$])HOME=|\bunset\s+HOME\b")
#: 단어를 끊는 따옴표 밖 글자(공백 말고)
_WORD_BREAK = frozenset("|&;()<>")


class _Budget:
    """명령 하나의 펼침 상한 — 펼친 경로 단어 수와 글롭 조회 시간. 하나라도 넘으면 그 단어는 판정하지 못한 것."""

    def __init__(self) -> None:
        self.left = SHELL_EXPANSION_LIMIT
        self.deadline = time.monotonic() + SHELL_GLOB_SECONDS

    def take(self) -> bool:
        self.left -= 1
        return self.left >= 0 and time.monotonic() < self.deadline


def _shell_words(
    cmd: str,
) -> tuple[list[tuple[int, int, list[str]]], list[tuple[int, int]]]:
    """펼칠 단어들의 ``(시작, 끝, 글자마다 따옴표 종류)`` — 따옴표 밖 공백·연산자 글자에서 끊는다. here-doc 본문과
    줄 주석은 셸이 펼치지 않으므로 단어로 내놓지 않고(본문은 판정 단계가 지금처럼 글자 그대로 훑는다), 그 뒤에서
    따옴표 종류를 새로 센다 — 본문·주석의 ``'``(``don't``)가 뒤의 명령을 따옴표 안으로 만들지 않게. 둘째 값은
    here-doc 본문과 줄 주석의 ``(시작, 끝)`` 들 — 셸이 보지 않는 글(판정 단계가 그 줄에 지금 거름을 쓴다)."""
    words: list[tuple[int, int, list[str]]] = []
    bodies: list[tuple[int, int]] = []
    n = len(cmd)
    base = 0
    while base < n:
        kinds = _quote_kinds(cmd[base:])
        pending: list[tuple[str, bool]] = []
        start = None
        resume = n
        i = base
        while i < n:
            ch, kind = cmd[i], kinds[i - base]
            if kind == "" and ch == "#" and start is None:
                j = cmd.find("\n", i)
                resume = n if j < 0 else j
                bodies.append((i, resume))
                break
            if kind == "" and cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
                m = _HEREDOC.match(cmd, i)
                if m:
                    if start is not None:
                        words.append((start, i, kinds[start - base : i - base]))
                        start = None
                    pending.append((m.group(3), bool(m.group(1))))
                    i = m.end()
                    continue
            if kind == "" and ch == "\n" and pending:
                j = i + 1
                body_start = j
                for delim, dash in pending:
                    while j < n:
                        k = cmd.find("\n", j)
                        line = cmd[j : n if k < 0 else k]
                        j = n if k < 0 else k + 1
                        if (line.lstrip("\t") if dash else line) == delim:
                            break
                bodies.append((body_start, j))
                resume = j
                break
            if kind == "" and (ch.isspace() or ch in _WORD_BREAK):
                if start is not None:
                    words.append((start, i, kinds[start - base : i - base]))
                    start = None
            elif start is None:
                start = i
            i += 1
        if start is not None:
            words.append((start, i, kinds[start - base : i - base]))
        base = resume
    return words, bodies


def _expand_home(
    chars: list[tuple[str, str]], home: str, home_known: bool
) -> tuple[list[tuple[str, str]], bool]:
    """단어 맨 앞의 ``~``(따옴표 밖)와 ``$HOME``·``${HOME}``(따옴표 밖·쌍따옴표 안)을 홈으로 — ``(글자들, $HOME 을
    펼쳤나)``. ``~`` 만이면 판정이 지금처럼 `expanduser` 로 본다."""
    out: list[tuple[str, str]] = []
    used = False
    # bash: 맨 앞 ``~`` 부터 첫 따옴표 밖 ``/`` 까지가 물결 접두 — 그 사이가 따옴표 안이면(``~"/x"``) 펼치지 않는다
    if chars and chars[0] == ("~", "") and (len(chars) == 1 or chars[1] == ("/", "")):
        out += [(c, "") for c in home]
        chars = chars[1:]
    i = 0
    while i < len(chars):
        ch, kind = chars[i]
        if home_known and ch == "$" and kind in ("", '"'):
            rest = "".join(c for c, _ in chars[i + 1 : i + 7])
            m = re.match(r"\{HOME\}|HOME(?![A-Za-z0-9_])", rest)
            if m:
                out += [(c, kind) for c in home]
                i += 1 + len(m.group(0))
                used = True
                continue
        out.append((ch, kind))
        i += 1
    return out, used


def _split_commas(body: list[tuple[str, str]]) -> list[list[tuple[str, str]]] | None:
    parts: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    depth = 0
    for ch, kind in body:
        if kind == "" and ch == "{":
            depth += 1
        elif kind == "" and ch == "}":
            depth -= 1
        if kind == "" and ch == "," and depth == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append((ch, kind))
    if not parts:
        return None
    parts.append(cur)
    return parts


def _expand_braces(chars: list[tuple[str, str]]) -> list[list[tuple[str, str]]] | None:
    """bash 의 중괄호 펼침(따옴표 밖) — 쉼표 목록·중첩·``{a..b}`` 범위. 펼칠 것이 아닌 중괄호(``{}``·``{x}``)는
    글자 그대로. 결과가 `_BRACE_HARD_LIMIT` 를 넘으면 ``None``."""
    depth = 0
    open_at = 0
    for i, (ch, kind) in enumerate(chars):
        if kind != "":
            continue
        if ch == "{":
            if depth == 0:
                open_at = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth:
                continue
            body = chars[open_at + 1 : i]
            pre, post = chars[:open_at], chars[i + 1 :]
            parts = _split_commas(body)
            if parts is None:
                text = "".join(c for c, _ in body)
                rng = re.fullmatch(r"(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])", text)
                if not rng:
                    rest = _expand_braces(post)
                    return (
                        None
                        if rest is None
                        else [pre + chars[open_at : i + 1] + r for r in rest]
                    )
                a, b = rng.groups()
                numeric = a.lstrip("-").isdigit()
                if numeric != b.lstrip("-").isdigit():
                    rest = _expand_braces(post)
                    return (
                        None
                        if rest is None
                        else [pre + chars[open_at : i + 1] + r for r in rest]
                    )
                lo, hi = (int(a), int(b)) if numeric else (ord(a), ord(b))
                if abs(hi - lo) >= _BRACE_HARD_LIMIT:
                    return None
                step = 1 if hi >= lo else -1
                seq = [
                    str(x) if numeric else chr(x) for x in range(lo, hi + step, step)
                ]
                parts = [[(c, "") for c in v] for v in seq]
            out: list[list[tuple[str, str]]] = []
            for part in parts:
                sub = _expand_braces(pre + part + post)
                if sub is None:
                    return None
                out += sub
                if len(out) > _BRACE_HARD_LIMIT:
                    return None
            return out
    return [chars]


def _glob_pattern(chars: list[tuple[str, str]]) -> str | None:
    """따옴표 밖 ``* ? [`` 가 있으면 글롭 패턴(따옴표 친 글자는 가린다, bash 의 ``[^…]`` 은 ``[!…]`` 로), 없으면 None."""
    if not any(kind == "" and ch in "*?[" for ch, kind in chars):
        return None
    out = []
    for i, (ch, kind) in enumerate(chars):
        if kind != "":
            out.append(glob.escape(ch))
        elif ch == "^" and i and chars[i - 1] == ("[", ""):
            out.append("!")
        else:
            out.append(ch)
    return "".join(out)


#: 쌍따옴표 안에서 역슬래시가 가리는 글자(bash) — 그 밖의 글자 앞의 역슬래시는 글자로 남는다
_DQ_ESCAPABLE = frozenset('$`"\\\n')


def _unquote(word: str, kinds: list[str]) -> list[tuple[str, str]]:
    """셸 단어를 ``(글자, 구간 종류)`` 들로 — 따옴표 글자와 가리는 역슬래시를 떼고(셸의 따옴표 제거), 남은 글자마다
    그것이 있던 구간의 종류(``""`` 밖·``'"'`` 큰따옴표·``"'"`` 작은따옴표·``"\\\\"`` 역슬래시로 가린 글자)를 단다.
    펼침의 규칙은 구간마다다 — 밖은 전부, 큰따옴표 안은 ``$HOME`` 만, 나머지는 글자."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(word):
        ch, kind = word[i], kinds[i]
        if kind == "q":
            i += 1
        elif kind in ("\\", '"\\') and ch == "\\" and i + 1 < len(word):
            nxt = word[i + 1]
            if kind == "\\" or nxt in _DQ_ESCAPABLE:
                out.append((nxt, "\\"))
            else:
                out += [(ch, '"'), (nxt, '"')]
            i += 2
        else:
            out.append((ch, kind))
            i += 1
    return out


def _expand_word(
    word: str, kinds: list[str], home: str, home_known: bool, budget: _Budget
) -> tuple[list[str] | None, bool]:
    """셸 단어 하나를 셸처럼 펼친 결과 — ``(펼친 단어들 | 상한을 넘어 None, 펼친 것이 있나)``. 따옴표를 뗀 구간들의
    이어 붙임에(`_unquote`) ``~``·``$HOME`` → 중괄호 → 글롭 순으로. 글롭·중괄호 글자는 따옴표 밖 구간의 것만 뜻을
    가진다. 경로 모양이 아닌 결과는 세지도 조회하지도 않는다. "펼친 것이 없다" 는 ``~`` 만인 경우를 포함한다 — 그
    단어는 판정이 지금처럼 원래 글자로 본다."""
    chars, home_used = _expand_home(_unquote(word, kinds), home, home_known)
    braced = _expand_braces(chars)
    if braced is None:
        return None, True
    changed = home_used or len(braced) > 1 or any(_glob_pattern(b) for b in braced)
    if not changed:
        return ["".join(c for c, _ in braced[0])], False  # 상한에 세지 않는다
    results: list[str] = []
    for b in braced:
        text = "".join(c for c, _ in b)
        pattern = _glob_pattern(b)
        if _path_candidate(text) is None:
            results.append(text)
            continue
        if pattern is None:
            if not budget.take():
                return None, True
            results.append(text)
            continue
        hits = []
        for hit in glob.iglob(pattern):
            if not budget.take():
                return None, True
            hits.append(hit)
        results += sorted(hits) or [text]
    return results, True


def _expand_shell_words(cmd: str) -> tuple[str, list[str]]:
    """셸이 실행 전에 펼치는 것 가운데 하니스가 같은 값을 아는 것만 펼친 명령과, 상한을 넘어 판정하지 못한 단어들.

    펼치는 것: 단어 맨 앞의 ``~``·``$HOME``·``${HOME}``(같은 명령에서 HOME 을 바꾸면 펼치지 않는다), 중괄호(쉼표
    목록·중첩·``{a..b}``), 글롭(``* ? […]`` — 맞는 것이 없으면 글자 그대로, ``*`` 는 점 파일에 맞지 않는다).
    따옴표는 bash 와 같다 — 홑따옴표 안은 아무것도, 쌍따옴표 안은 ``$HOME`` 만. 그 밖의 변수·``$(…)``·백틱·
    인터프리터 안·here-doc 본문·줄 주석은 펼치지 않는다. 펼친 단어는 셸 따옴표를 입혀 제자리에 넣고, 펼칠 것이
    없던 단어는 글자 그대로 둔다. 글롭은 경로 모양 단어만 조회한다. 펼친 경로 단어가 명령 하나에서
    `SHELL_EXPANSION_LIMIT` 를 넘거나 글롭 조회가 `SHELL_GLOB_SECONDS` 를 넘으면 그 단어는 판정하지 못한 것이다."""
    home = os.path.expanduser("~")
    home_known = not _HOME_CHANGED.search(_unquoted_mask(cmd))
    budget = _Budget()
    unchecked: list[str] = []
    pieces: list[str] = []
    last = 0
    for start, end, kinds in _shell_words(cmd)[0]:
        word = cmd[start:end]
        results, changed = _expand_word(word, kinds, home, home_known, budget)
        if results is None:
            if "/" in word or word.startswith("~"):
                unchecked.append(word)
            continue
        if not changed:
            continue  # 펼칠 것이 없다 — 판정이 원래 글자로 본다(``~`` 만이면 `expanduser`)
        pieces.append(cmd[last:start])
        pieces.append(" ".join(shlex.quote(r) for r in results))
        last = end
    pieces.append(cmd[last:])
    return "".join(pieces), unchecked


def shell_command_paths(cmd: str) -> tuple[list[str], list[str]]:
    """셸 명령의 ``(경로들, 판정하지 못한 단어들)`` — 셸처럼 펼친 뒤(`_expand_shell_words`) 경로를 뽑는다. 판정하지
    못한 단어는 `guard` 의 ``unchecked`` 로 넘겨 묻는다(`TOO_MANY_TO_CHECK`)."""
    expanded, unchecked = _expand_shell_words(cmd)
    return _extract_paths(expanded), unchecked


def extract_shell_paths(cmd: str) -> list[str]:
    """셸 명령의 경로들 — `shell_command_paths` 의 경로 쪽(펼친 뒤 뽑는다)."""
    return shell_command_paths(cmd)[0]


def _extract_paths(cmd: str) -> list[str]:
    """Best-effort: pull absolute paths and ``../`` escapes out of a shell
    command (already expanded by `_expand_shell_words`) so :func:`guard` can check
    them. Deliberately narrow — it sees only literal path tokens, NOT paths inside
    ``$(...)``, ``python -c "..."``, or variables other than ``$HOME``. Those are
    a documented blind spot (they need an OS sandbox, not a string matcher); the
    gate is a speed bump, not a jail.

    **2단계 (v9.10.0)**: ① 세그먼트가 파일을 바꿀 수 있는지 먼저 보고
    ② 바꿀 수 있는 것에서만 경로를 뽑는다. 종전엔 ②만 있어 ``sed -n
    '/^start/,/^end/p'`` 의 **주소 정규식**이 경로로 잡혀 엉뚱한 확인을
    물었다(사용자 제보). 오탐은 allow-all 피로를 학습시켜 게이트 전체를
    무의미하게 만들므로, 이 위협 모델에서는 정밀도가 재현율보다 값지다 —
    `read_file` 을 게이트하지 않기로 한 것과 같은 판단이다.

    단 **민감 경로(`_sensitive`)는 읽기 전용 세그먼트에서도 뽑는다.** 건너뛰기가
    사전보다 먼저 걸리면 `cat ~/.ssh/id_rsa` 가 조용해진다 — 오탐을 없애려다
    유출을 여는 정반대의 실수다.
    """
    shell_words = _shell_word_candidates(cmd)
    try:
        shlex.split(cmd, posix=True)
    except ValueError:
        # Unbalanced quotes — fall back to whitespace split over the whole line
        # with the raw-text redirect check (the pre-v10.135.1 behavior, no
        # exemptions). Better to over-extract (an extra prompt) than to miss a
        # path silently; the shell will reject the line anyway.
        tokens = cmd.split()
        writes = _writes_a_file(cmd)
        found: list[str] = []
        for seg in _shell_segments(tokens):
            mutating = _can_mutate(seg, writes)
            for tok in seg:
                _collect(_path_candidate(tok), mutating, found, shell_words)
        return found
    found = []
    for raw in _raw_segments(cmd):
        try:
            tokens = shlex.split(raw, posix=True)
        except ValueError:
            tokens = raw.split()
        # 리다이렉트는 이 조각의 따옴표 밖에서만 (v10.135.1) — 종전엔 원문 전체에
        # 정규식을 돌려 `python3 -c "print('a -> b')"` 의 `->` 가 쓰기로 읽혔고, 한 조각의
        # `>` 가 줄 전체를 "바꿀 수 있음"으로 올렸다(읽기 전용 `grep -v "/.bk/"` 까지).
        mask = _unquoted_mask(raw)
        writes = _writes_a_file(raw, mask)
        reads = _input_redirect_targets(raw, mask)
        for seg in _shell_segments(tokens):
            mutating = _can_mutate(seg, writes)
            command_words = _command_word_indices(seg)
            read_next = False
            for i, tok in enumerate(seg):
                if read_next:
                    # 맨 ``<`` 다음 토큰 — 입력 리다이렉트의 대상(읽기).
                    read_next = False
                    _collect(_path_candidate(tok), False, found, shell_words)
                    continue
                if i in command_words and tok.startswith(("/", "~/")):
                    # 실행 파일 자리 — 실행은 그 파일을 바꾸지 않는다(v10.135.1).
                    # `/usr/bin/python t.py` 가 "밖을 건드린다" 로 물었다. 사전만 건다.
                    _collect(_path_candidate(tok), False, found, shell_words)
                    continue
                m = _INPUT_REDIRECT.match(tok)
                if m:
                    # 입력 리다이렉트 ``<`` 는 읽기다 (v10.135.1). 사전만 건다. 같은 토큰에
                    # 붙은 출력 리다이렉트(``</a>/out``)는 셸이 그대로 쓰므로 쓰기로 본다.
                    # 따옴표 안의 글자 ``<`` 는 리다이렉트가 아니다 — 원문에서 찾은 대상과
                    # 맞을 때만 읽기로 친다(아니면 종전대로).
                    rest = m.group(1)
                    if not rest:
                        nxt = seg[i + 1] if i + 1 < len(seg) else None
                        if nxt is not None and nxt in reads:
                            reads.remove(nxt)
                            read_next = True
                            continue
                    else:
                        read_part, gt, write_part = rest.partition(">")
                        if read_part in reads:
                            reads.remove(read_part)
                            _collect(
                                _path_candidate(read_part), False, found, shell_words
                            )
                            if gt:
                                _collect(
                                    _path_candidate(">" + write_part),
                                    mutating,
                                    found,
                                    shell_words,
                                )
                            continue
                _collect(_path_candidate(tok), mutating, found, shell_words)
    return found


def _shell_word_candidates(cmd: str) -> set[str] | None:
    """셸 단어 쪽(here-doc 본문·줄 주석 밖)에서 나올 수 있는 경로 후보들 — 본문·주석이 없으면 ``None``(전부 셸 단어).
    이 집합 밖의 후보는 셸이 보지 않는 글에서 온 것으로 보고 지금 거름(`_IMPLAUSIBLE_IN_TEXT`)을 쓴다. 세그먼트
    나누기는 그대로 두고 후보마다 고른다 — 가림 문자열은 본문·주석을 모르므로 세그먼트로는 가를 수 없고, 어느 쪽인지
    모르는 후보는 지금 판정 그대로가 된다."""
    texts = _shell_words(cmd)[1]
    if not texts:
        return None
    words: set[str] = set()
    at = 0
    for b0, b1 in texts:
        words |= _candidates_in(cmd[at:b0])
        at = b1
    return words | _candidates_in(cmd[at:])


def _candidates_in(text: str) -> set[str]:
    """``text`` 에서 나올 수 있는 경로 후보 — 판정 단계의 토큰화(공백 나누기·줄마다 shlex·통째 shlex) 어느 것으로
    나오든."""
    tokens = text.split()
    for chunk in (text, *text.splitlines()):
        try:
            tokens += shlex.split(chunk, posix=True)
        except ValueError:
            pass
    return {c for c in map(_path_candidate, tokens) if c}


def _collect(
    cand: str | None,
    mutating: bool,
    found: list[str],
    shell_words: set[str] | None,
) -> None:
    """경로 후보 하나를 ``found`` 에 — 바꿀 수 없는 자리면 민감 경로만. 거름은 셸 단어(`_shell_word_candidates`)면
    `_IMPLAUSIBLE_IN_PATH`, 아니면(here-doc 본문·줄 주석) `_IMPLAUSIBLE_IN_TEXT`."""
    if cand is None or cand == "/":
        # 맨 ``/`` 는 awk ``-F/`` 나 정규식 구분자이지 대상이 아니다.
        # 루트를 진짜로 건드리는 명령은 위험 키워드 가드가 본다.
        return
    in_words = shell_words is None or cand in shell_words
    implausible = _IMPLAUSIBLE_IN_PATH if in_words else _IMPLAUSIBLE_IN_TEXT
    if implausible.search(cand):
        return
    # 읽기 자리라도 **민감 경로는 통과시킨다** — 안 그러면 `cat ~/.ssh/id_rsa` 가
    # 조용해진다. 오탐을 없애려다 자격증명 유출을 열어 주는 것이라 정반대의
    # 실수다. 봉쇄(워크스페이스)만 건너뛰고 사전은 모든 자리에 건다.
    if not mutating and not sensitive_reason(osdep.native_path(cand)):
        return
    found.append(cand)


# A path-continuation char: if a path literal is FOLLOWED by one of these it is
# NOT the whole token (``/tmp/x`` inside ``/tmp/x.c``), so a highlight span needs
# a trailing boundary. No LEADING boundary is required — a flag-attached path
# (``-I/usr/inc``) glues the path to a letter and we still want the path part lit.
_PATH_BOUND = r"[^\s'\"|&;()<>`]"


def _outside_spans(command: str, literals: list[str]) -> list[tuple[int, int]]:
    """Character ranges in ``command`` of the literal path tokens that resolved
    OUTSIDE the workspace — the spans the confine confirm highlights (same
    ``command``/``danger_spans`` contract the dangerous-keyword guard uses).
    Trailing-boundary matched so a short path can't match inside a longer one;
    overlapping ranges are merged. Best-effort, mirroring the guard's tolerance —
    empty when nothing lines up (the confirm then shows the command unhighlighted
    rather than marking the wrong span)."""
    if not command:
        return []
    spans: list[tuple[int, int]] = []
    for lit in literals:
        if not lit:
            continue
        for m in re.finditer(re.escape(lit) + r"(?!" + _PATH_BOUND + r")", command):
            spans.append((m.start(), m.end()))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def guard(
    paths,
    action: str,
    *,
    command: str | None = None,
    check_workspace: bool = True,
    owner: str = "main",
    stopped=None,
    unchecked=(),
) -> ToolResult | None:
    """Gate ``paths`` for tool ``action`` (e.g. ``"write_file"``). Returns
    ``None`` when the gate is disabled, or every path is inside the workspace /
    already allowlisted — the zero-overhead common case (no renderer import, no
    lock). Otherwise prompts ONCE for the flagged paths and returns ``None`` on
    allow, or the call's failed result on deny / when no prompt can be shown
    (``stopped`` when the run stopped while waiting). 답에 남긴
    말은 반환이 아니라 ``human_note`` 에 기록된다 (v10.120.2 — 결과에 붙이는 건
    tool_bridge 한 곳).

    **두 축을 본다** (v9.10.0):

    1. **워크스페이스 이탈** — 변경(write/edit/shell)이 루트 밖을 건드리나.
    2. **민감 경로** — 경로가 자격증명 사전(`_sensitive`)에 걸리나. 이쪽은
       *읽기에도* 적용된다: `cat ~/.ssh/id_rsa` 와 `read_file` 이 같은 파일에
       대해 다르게 굴면 그건 일관성이 아니라 우연이다.

    ``check_workspace=False`` — 축 2만 본다. `read_file` 이 이걸로 부른다:
    읽기를 봉쇄하면 커널/드라이버 작업이 밖 헤더를 수십 개 읽어 프롬프트
    폭풍이 되므로(그래서 원래 게이트 대상이 아니었다), 읽기에는 **사전만** 건다.

    ``a=always`` adds each flagged path's directory subtree to the session
    allowlist so later ops there don't re-prompt (mirrors the dangerous-command
    guard's ``a``, keyed on resolved paths instead of a keyword).

    ``command`` (shell only): the raw command line. When given, the offending
    path tokens are highlighted within it in the confirm dialog — the same
    treatment the dangerous-keyword guard gives ``rm``. Omit it (write
    /edit_file) for a prompt-only dialog. 경로는 셸의 단어든 파일 도구의 인자든 `osdep.native_path` 로 푼다
    (Windows 는 Git Bash 의 뜻, POSIX 는 그대로).

    ``owner``·``stopped`` — 묻는 루프의 소유자와 그 런의 정지(`RunContext`, 6d). 확인을 기다리는 동안 런이 멈추면
    그 호출은 돌지 않고 그 사실을 돌려준다.

    ``unchecked`` (shell 만) — 셸 펼침이 상한을 넘어 판정하지 못한 단어들(`shell_command_paths`). 무엇에 맞는지 모르므로
    민감 경로처럼 묻는다(사유 `TOO_MANY_TO_CHECK`). "always" 는 이 단어들을 허용 목록에 넣지 않는다."""
    if not enabled():
        return None
    root = workspace_root()
    outside: list[Path] = []
    lit_of: dict[str, str] = {}  # resolved-str → literal token (for highlighting)
    why: dict[str, str] = {}  # resolved-str → 왜 걸렸는지 (확인 창 문구)
    for path in paths:
        if not path:
            continue
        # 경로는 언제나 Git Bash 의 뜻으로 푼다(Windows; POSIX 는 그대로) — 파일 도구는 이미 푼 값을 넘기고, 두 번
        # 풀어도 같다. 장치 판정은 적힌 글자로
        word = osdep.native_path(path)
        resolved, inside = resolve_within(word, root=root)
        if _allowlisted(resolved) or osdep.is_device(path, resolved):
            continue
        secret = sensitive_reason(resolved)
        if (inside or _temp_pass(resolved)) and not secret:
            continue
        if not check_workspace and not secret:
            continue
        if resolved not in outside:
            outside.append(resolved)
            lit_of.setdefault(str(resolved), path)
            why[str(resolved)] = secret or "outside the workspace"
    for word in unchecked:
        key = Path(word)
        if key not in outside:
            outside.append(key)
            lit_of.setdefault(str(key), word)
            why[str(key)] = TOO_MANY_TO_CHECK
    if not outside:
        return None

    from agent_cli.render import get_renderer

    renderer = get_renderer()
    joined = ", ".join(str(p) for p in outside)
    # 민감 경로가 섞여 있으면 그쪽이 헤드라인이다 — "워크스페이스 밖"보다
    # 구체적이고, 사용자가 판단하는 데 실제로 쓰이는 정보다.
    secrets = [p for p in outside if why[str(p)] != "outside the workspace"]
    head = (
        "⚠ Touches sensitive path(s)"
        if secrets
        else f"⚠ {action} touches path(s) outside the workspace"
    )
    # ⚡ 자동 승인 (v10.120.0 부터 확인 밖 — 정책은 안전 확인의 것): 묻지 않고 once.
    # 기록 이름은 종전과 같다(명령, 없으면 머리 한 줄). 답할 사람이 있는지 보기 **전에** —
    # 켜져 있으면 확인은 열리지 않으므로 물을 수 없는 자리(비대화형 `run`)도 같다.
    if renderer.auto_approved(command or head):
        return None
    if not confirm.answerable():
        what = (
            f"reads/touches sensitive path(s) ({joined})"
            if secrets
            else f"touches path(s) outside the workspace ({joined})"
        )
        return ToolResult(
            False,
            error=(
                f"Refused: {action} {what} and no one can be asked to confirm it "
                "right now (non-interactive shell, or no connected client). Only the "
                "user can allow it — if the task needs it, say so in your answer."
            ),
        )
    listing = "\n".join(f"  {p}\n    ↳ {why[str(p)]}" for p in outside)
    # Highlight the offending path tokens inside the command (shell only).
    danger_spans = (
        _outside_spans(command, [lit_of[str(p)] for p in outside if str(p) in lit_of])
        if command
        else None
    )
    cid, decision = confirm.ask_person(
        head.removeprefix("⚠ "),
        f"  (workspace: {root}):\n{listing}",
        confirm.safety_choices(
            "once (allow this op)", "always allow these locations this session"
        ),
        owner=owner,
        stopped=stopped,
        command=command,
        danger_spans=danger_spans,
    )
    if decision.action == confirm.STOPPED:
        return ToolResult(False, error=confirm.stopped_while_waiting(cid), stopped=True)
    # 사람이 남긴 말은 이 호출의 결과 끝에 한 줄로 간다 (v10.120.2) — 붙이는 건
    # `loop/tool_bridge.py` 한 곳(`human_note`), 도구가 실패해도.
    from agent_cli.tools import human_note

    human_note.record(
        "denying" if decision.action == confirm.DENY else "approving", decision.note
    )
    if decision.action == confirm.DENY:
        kind = "sensitive path" if secrets else "outside workspace"
        return ToolResult(False, error=f"User denied {action} — {kind}: {joined}")
    if decision.action == confirm.ALLOW:
        for p in outside:
            if why[str(p)] == TOO_MANY_TO_CHECK:
                continue  # 판정하지 못한 셸 단어 — 자리가 아니다
            # Allowlist the directory subtree: a file → its parent dir, a
            # directory → itself. Sibling ops there then pass without a
            # re-prompt (the header-storm mitigation).
            d = p if p.is_dir() else p.parent
            _session_root_allowlist.add(str(d))
        # 워크스페이스 경계가 세션 내내 열린다 — 기록한다 (v9.8.0, shell 과
        # 같은 판단). 이후 그 서브트리는 재확인 없이 통과한다.
        dirs = ", ".join(sorted({str(p if p.is_dir() else p.parent) for p in outside}))
        renderer.note_next(
            f"🔓 User approved paths outside the workspace — allowed for the rest of this session: {dirs}"
        )
    return None
