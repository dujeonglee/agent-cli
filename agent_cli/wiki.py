"""LLM wiki — 앞선 일이 코드에 대해 알게 된 것을 모아 두는 이름 붙은 폴더.

    ~/.agent-cli/wikis/<이름>/
      index.md       목차 — 문서마다 한 줄. 시스템 프롬프트의 `## Wiki` 절이 이 줄들을 싣는다
      <주제>.md       문서 — 정리(`agent-cli wiki tidy`)와 사람이 고친다
      log.md         정리의 기록
      inbox/<날짜>-<해시>.md   메모 — `wiki_note` 가 남기고 정리가 문서에 녹인 뒤 지운다
      wiki.json      정리에 쓸 모델 (보드나 사람이 적는다)

폴더는 처음 쓰는 것(첫 메모, 보드의 `wiki.json`)이 만든다 — 세션을 띄우는 것만으로는 생기지 않는다.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path

from agent_cli import osdep
from agent_cli.fsio import atomic_write_text
from agent_cli.paths import wikis_dir

#: 이름의 규칙 — 대문자를 받지 않아 대소문자를 가리지 않는 디스크에서 두 이름이 한 폴더가 되지 않는다.
NAME_PATTERN = "[a-z0-9][a-z0-9-]{0,39}"
INDEX = "index.md"
LOG = "log.md"
INBOX = "inbox"
#: 메모 하나의 글자 수 상한.
NOTE_MAX = 4000
#: 시스템 프롬프트에 싣는 목차의 글자 수 상한 — 넘는 줄은 어디서 읽는지만 말한다.
INDEX_MAX = 4000


def check_name(name: str) -> str:
    """쓸 수 있는 이름이면 그대로, 아니면 까닭을 말하는 ``ValueError``."""
    if not re.fullmatch(NAME_PATTERN, name) or osdep.file_name_problem(name):
        raise ValueError(
            'use 1-40 lowercase letters, digits or "-", starting with a letter or '
            f"digit; got {name!r}"
        )
    return name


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
    """아직 문서에 들어가지 않은 메모 — 이름이 날짜로 시작하므로 날짜 순서다."""
    return sorted(
        p for p in (folder / INBOX).glob("*.md") if not p.name.startswith(".")
    )


def index_lines(folder: Path) -> list[str]:
    """목차의 줄(빈 줄은 뺀다) — 목차가 없으면 빈 목록."""
    try:
        text = (folder / INDEX).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def last_tidy(folder: Path) -> str:
    """마지막 정리의 때(``2026-12-27 10:42``) — 기록의 마지막 머리줄에서, 없으면 빈 글."""
    try:
        text = (folder / LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    heads = re.findall(r"^## (\d{4}-\d\d-\d\d \d\d:\d\d)", text, re.MULTILINE)
    return heads[-1] if heads else ""


def leave_note(folder: Path, text: str, *, session: str) -> bool:
    """메모를 남긴다. 같은 글이 이미 기다리면(언제 남겼든) 새로 만들지 않고 거짓.

    있는 파일을 고치지 않으므로 여러 방이 함께 남겨도 잠금이 필요 없다."""
    text = text.strip()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    inbox = folder / INBOX
    if any(inbox.glob(f"*-{digest}.md")):
        return False
    now = datetime.now().astimezone()
    atomic_write_text(
        inbox / f"{now:%Y-%m-%d}-{digest}.md",
        f"---\nat: {now.isoformat(timespec='seconds')}\nsession: {session}\n"
        f"folder: {Path.cwd()}\n---\n{text}\n",
    )
    return True
