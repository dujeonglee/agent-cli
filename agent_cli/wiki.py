"""LLM wiki — 앞선 일이 코드에 대해 알게 된 것을 모아 두는 이름 붙은 폴더.

    ~/.agent-cli/wikis/<이름>/
      index.md       목차 — 문서마다 한 줄. 시스템 프롬프트의 `## Wiki` 절이 이 줄들을 싣는다
      <주제>.md       문서 — 정리(`agent-cli wiki tidy`)와 사람이 고친다
      log.md         정리의 기록
      inbox/<날짜>-<해시>.md   메모 — `wiki_note` 가 남기고 정리가 문서에 녹인 뒤 지운다
      inbox/<묶음>/   한 건의 메모들 — `decisions.md` 가 생기면 다음 정리에 들어간다
      wiki.json      정리에 쓸 모델 (보드나 사람이 적는다)
      .git/          문서와 목차의 이력 — 문서를 쓰는 쪽이 쓴 뒤 커밋한다 (`wiki_git`)

묶음은 사람이 결론을 내는 일(보드의 흐름의 건)의 메모다. 방은 환경 변수 ``AGENT_CLI_WIKI_BUNDLE`` 로 이름을 받고, 보드가 건이
닫히고 그 방들이 내려간 뒤 사람이 한 결정을 ``decisions.md`` 에 적는다. 정리는 그 글을 풀어 읽지 않고 메모 앞에 그대로 놓는다.

폴더는 처음 쓰는 것(첫 메모, 보드의 `wiki.json`)이 만든다 — 세션을 띄우는 것만으로는 생기지 않는다.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from agent_cli import osdep
from agent_cli.fsio import atomic_write_text
from agent_cli.paths import wikis_dir

#: 이름의 규칙 — 대문자를 받지 않아 대소문자를 가리지 않는 디스크에서 두 이름이 한 폴더가 되지 않는다.
_LETTERS = "[a-z0-9][a-z0-9-]"
NAME_PATTERN = _LETTERS + "{0,39}"
INDEX = "index.md"
LOG = "log.md"
INBOX = "inbox"
DECISIONS = "decisions.md"
BUNDLE_ENV = "AGENT_CLI_WIKI_BUNDLE"
#: 묶음 이름의 길이 상한 — 흐름 이름(40자까지)에 건 번호와 때가 붙는다.
_BUNDLE_MAX = 80
#: 메모 하나의 글자 수 상한.
NOTE_MAX = 4000
#: 시스템 프롬프트에 싣는 목차의 글자 수 상한 — 넘는 줄은 어디서 읽는지만 말한다.
INDEX_MAX = 12000


def check_name(name: str, longest: int = 40) -> str:
    """쓸 수 있는 이름이면 그대로, 아니면 까닭을 말하는 ``ValueError``."""
    if (
        not re.fullmatch(f"{_LETTERS}*", name)
        or len(name) > longest
        or osdep.file_name_problem(name)
    ):
        raise ValueError(
            f'use 1-{longest} lowercase letters, digits or "-", starting with a letter or '
            f"digit; got {name!r}"
        )
    return name


def bundle() -> str:
    """이 프로세스의 메모가 들어갈 묶음의 이름, 없으면 빈 글 — 쓸 수 없는 이름이면 ``ValueError``(뜰 때
    `knobs.knob_options` 가 먼저 본다)."""
    name = os.environ.get(BUNDLE_ENV, "")
    return check_name(name, _BUNDLE_MAX) if name else ""


def folder_of(name: str) -> Path:
    return wikis_dir() / name


def names() -> list[str]:
    """있는 wiki 의 이름 — 규칙에 맞는 폴더만."""
    try:
        entries = sorted(p for p in wikis_dir().iterdir() if p.is_dir())
    except OSError:
        return []
    return [p.name for p in entries if re.fullmatch(NAME_PATTERN, p.name)]


def pages(folder: Path) -> list[Path]:
    """문서 — 폴더 바로 아래의 ``*.md``. 목차와 기록은 문서가 아니다."""
    return sorted(
        p
        for p in folder.glob("*.md")
        if p.name not in (INDEX, LOG) and not p.name.startswith(".")
    )


def notes(folder: Path) -> list[Path]:
    """다음 정리에 들어갈 메모(낱개와, 닫힌 묶음의 것), 남긴 때의 순서로."""
    inbox = folder / INBOX
    closed = (p.parent for p in inbox.glob(f"*/{DECISIONS}"))
    found = [note for place in (inbox, *closed) for note in _notes_in(place)]
    return sorted(found, key=lambda p: (_left_at(p), p))


def read_note(path: Path) -> tuple[dict[str, str], str]:
    """(메모의 머리, 글) — 손으로 쓴 메모에는 머리가 없을 수 있다."""
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    if not m:
        return {}, text.strip()
    facts = dict(ln.split(": ", 1) for ln in m[1].splitlines() if ": " in ln)
    return facts, text[m.end() :].strip()


def _left_at(path: Path) -> str:
    """순서를 견줄 글 — 메모의 ``at``, 없으면 날짜로 시작하는 파일 이름."""
    try:
        return read_note(path)[0].get("at") or path.name
    except OSError:
        return path.name


def _notes_in(place: Path) -> list[Path]:
    return sorted(
        p
        for p in place.glob("*.md")
        if p.name != DECISIONS and not p.name.startswith(".")
    )


def delete_note(note: Path) -> None:
    """정리한 메모를 지운다. 묶음의 마지막 메모였으면 폴더째 — 그때까지는 ``decisions.md`` 가 남아 다음 메모와 함께 읽힌다."""
    note.unlink(missing_ok=True)
    place = note.parent
    if (place / DECISIONS).exists() and not _notes_in(place):
        shutil.rmtree(place, ignore_errors=True)


def index_lines(folder: Path) -> list[str]:
    """목차의 줄(빈 줄은 뺀다) — 목차가 없으면 빈 목록."""
    try:
        text = (folder / INDEX).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def index_size(lines: list[str]) -> int:
    """목차의 줄들이 시스템 프롬프트에서 차지하는 글자 수 — 상한(`INDEX_MAX`)과 견주는 수."""
    return sum(len(line) + 1 for line in lines)


def shown_lines(lines: list[str]) -> list[str]:
    """세션이 읽는 목차의 줄 — 앞에서부터 상한에 들어가는 줄까지."""
    n = len(lines)
    while index_size(lines[:n]) > INDEX_MAX:
        n -= 1
    return lines[:n]


def last_tidy(folder: Path) -> str:
    """마지막 정리의 때(``2026-12-27 10:42``) — 기록의 마지막 머리줄에서, 없으면 빈 글."""
    try:
        text = (folder / LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    heads = re.findall(r"^## (\d{4}-\d\d-\d\d \d\d:\d\d)", text, re.MULTILINE)
    return heads[-1] if heads else ""


def leave_note(folder: Path, text: str, *, session: str) -> bool:
    """메모를 `inbox/` 나 이 프로세스의 묶음에 남긴다. 같은 글이 거기 이미 기다리면(언제 남겼든) 새로 만들지 않고 거짓.

    있는 파일을 고치지 않으므로 여러 방이 함께 남겨도 잠금이 필요 없다."""
    text = text.strip()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    place = folder / INBOX / bundle()
    if any(place.glob(f"*-{digest}.md")):
        return False
    now = datetime.now().astimezone()
    atomic_write_text(
        place / f"{now:%Y-%m-%d}-{digest}.md",
        f"---\nat: {now.isoformat(timespec='seconds')}\nsession: {session}\n"
        f"folder: {Path.cwd()}\n---\n{text}\n",
    )
    return True
