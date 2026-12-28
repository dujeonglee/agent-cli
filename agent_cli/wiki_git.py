"""wiki 의 이력 — wiki 폴더는 git 저장소이고, 문서를 쓰는 쪽이 쓴 뒤 커밋한다.

커밋하는 길은 :func:`commit` 하나다. 정리(`wiki_tidy`)가 메모마다 부르고, 문서를 직접 쓴 쪽은 `agent-cli wiki commit`
으로 부른다. 담는 것은 문서와 목차뿐이다. 정리의 기록(``log.md``)은 늘 끝에 덧붙으므로, 담으면 앞선 커밋을 되돌릴 때마다
거기서 충돌한다.

사용자의 git 설정은 보지 않는다(서명·훅·작성자) — 어느 컴퓨터에서나 같은 커밋이 된다. git 이 없으면 이력만 없다.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from agent_cli import osdep, wiki

NO_GIT = "git is not installed, so no history is kept."
_LOCK = ".tidy.lock"
_PAGES = ("--", ":(glob)*.md", f":(exclude){wiki.LOG}")
_AUTHOR = ("agent-cli", "agent-cli@localhost")


def installed() -> bool:
    return shutil.which("git") is not None


@contextmanager
def locked(folder: Path):
    """이 wiki 의 문서를 혼자 다룬다 — 다른 프로세스가 쥐고 있으면 거짓. 프로세스가 죽으면 OS 가 푼다."""
    fd = os.open(folder / _LOCK, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            osdep.try_lock(fd, shared=False)
        except OSError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def commit(folder: Path, message: str) -> tuple[str, list[str]] | None:
    """아직 커밋되지 않은 문서를 커밋한다 → (짧은 해시, 바뀐 파일), 바뀐 것이 없거나 git 이 없으면 None.
    저장소가 아니면 만든다. git 이 실패하면 그 말을 담은 ``OSError``."""
    if not installed():
        return None
    if not (folder / ".git").exists():
        _git(folder, "init", "-q")
        # Windows 의 git 은 흔히 되돌린 파일을 CRLF 로 쓴다 — 다음 커밋에 문서 전체가 바뀐 것으로 남는다
        _git(folder, "config", "core.autocrlf", "false")
    if not _git(folder, "status", "--porcelain", *_PAGES):
        return None
    _git(folder, "add", "-A", *_PAGES)
    _git(folder, "commit", "-q", "-F", "-", *_PAGES, text=message)
    shown = _git(folder, "show", "--format=%h", "--name-only", "--no-renames", "HEAD")
    head, *files = shown.split("\n")
    return head, [f for f in files if f]


def commit_pages(name: str, message: str, say: Callable[[str], None]) -> int:
    """`agent-cli wiki commit` — 결과를 한 줄로 말하고 종료 코드를 돌려준다."""
    folder = wiki.folder_of(name)
    if name not in wiki.names():
        say(f"There is no wiki named {name!r}.")
        return 2
    if not installed():
        say(NO_GIT)
        return 0
    with locked(folder) as mine:
        if not mine:
            say(f"{name} is being tidied by another process.")
            return 1
        try:
            done = commit(folder, message)
        except OSError as e:
            say(f"Could not commit {name}: {e}")
            return 1
    if done:
        head, files = done
        say(f"Committed {head} in {name}: {', '.join(f'`{f}`' for f in files)}.")
    else:
        say(f"Nothing to commit in {name}: no page changed.")
    return 0


def _git(folder: Path, *args: str, text: str = "") -> str:
    """``.git`` 을 못 박아 부른다 — git 이 스스로 찾으면 위쪽 폴더의 저장소에 커밋할 수 있다."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    for who in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{who}_NAME"], env[f"GIT_{who}_EMAIL"] = _AUTHOR
    where = ("-c", "core.quotePath=false")
    if args[0] != "init":
        where += (f"--git-dir={folder / '.git'}", f"--work-tree={folder}")
    r = subprocess.run(
        ["git", *where, *args],
        cwd=folder,
        env=env,
        input=text.encode("utf-8"),
        capture_output=True,
        check=False,
    )
    if r.returncode:
        why = " ".join(r.stderr.decode("utf-8", errors="replace").split())
        raise OSError(f"git {args[0]} failed: {why}")
    return r.stdout.decode("utf-8", errors="replace")
