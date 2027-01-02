"""wiki 의 점검 — 목차와 문서와 링크가 서로 맞는지 모델 없이 본다 (`agent-cli wiki check <이름>`).

정리(`wiki_tidy`)의 저장 검사도 여기 있는 판정을 쓴다. 빈 문서는 지운 것이라 어디서나 문서로 치지 않는다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from agent_cli import wiki

_FENCE = re.compile(r"\s*`{3,}[^`]*$")
#: 줄 안의 코드 — 연 만큼의 백틱으로 닫힌다.
_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
#: 마크다운 인라인 링크의 대상 — 뒤에 제목이 붙을 수 있다.
_LINK = re.compile(r"\]\(([^\s()]+)(?:\s[^()]*)?\)")


def page_texts(folder: Path) -> dict[str, str]:
    """목차와 문서의 글 — 빈 문서는 지운 것이라 없고, 목차는 없어도 빈 글로 있다."""

    def read(path: Path) -> str:
        return path.read_bytes().decode("utf-8", errors="replace")

    out = {p.name: text for p in wiki.pages(folder) if (text := read(p)).strip()}
    index = folder / wiki.INDEX
    out[wiki.INDEX] = read(index) if index.exists() else ""
    return out


def mismatches(folder: Path) -> list[str]:
    """목차와 문서가 어긋난 것 전부."""
    out = []
    for path in sorted(folder.rglob("*.md")):
        parts = path.relative_to(folder).parts
        if (
            len(parts) > 1
            and parts[0] not in (wiki.INBOX, ".agent-cli")
            and path.read_bytes().strip()
        ):
            out.append(f"{'/'.join(parts)} is in a subfolder")
    pages = page_texts(folder)
    named = re.findall(r"^- `([^`]+\.md)`", pages.pop(wiki.INDEX), re.MULTILINE)
    out += [f"{wiki.INDEX} has no line for {p}" for p in pages if p not in named]
    out += [
        f"{wiki.INDEX} names {p}, which is not a page"
        for p in dict.fromkeys(named)
        if p not in pages
    ]
    return out


def broken_links(texts: dict[str, str]) -> dict[tuple[str, str], str]:
    """없는 문서를 가리키는 링크 — (문서, 대상)마다 그것을 말하는 문구."""
    return {
        (page, target): f"{page} links to {target}, which is not a page"
        for page, targets in _links(texts).items()
        for target in targets
        if target not in texts or target == wiki.INDEX
    }


def _links(texts: dict[str, str]) -> dict[str, list[str]]:
    """문서마다 링크가 가리키는 ``.md`` 이름(나온 순서, 한 번씩). 목차의 줄은 링크로 치지 않는다."""
    return {
        page: list(dict.fromkeys(_targets(text)))
        for page, text in texts.items()
        if page != wiki.INDEX
    }


def _targets(text: str) -> list[str]:
    """다른 폴더나 웹 주소가 아닌 ``.md`` 대상 — 코드(울타리와 줄 안의 것) 안은 보지 않는다."""
    out, fenced = [], False
    for line in text.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            found = _LINK.findall(_CODE.sub("", line))
            out += [target.partition("#")[0] for target in found]
    return [t for t in out if t.endswith(".md") and "/" not in t]


def check(folder: Path) -> tuple[list[str], list[str]]:
    """(고칠 것, 참고) — 한 줄에 하나."""
    texts = page_texts(folder)
    problems = []
    index = wiki.index_lines(folder)
    if hidden := len(index) - len(wiki.shown_lines(index)):
        last = "line is" if hidden == 1 else f"{hidden:,} lines are"
        problems.append(
            f"{wiki.INDEX} is {wiki.index_size(index):,} characters. A session reads "
            f"the first {wiki.INDEX_MAX:,}, so its last {last} not seen"
        )
    problems += mismatches(folder)
    problems += broken_links(texts).values()
    problems += [
        f"{p.name} is empty" for p in wiki.pages(folder) if p.name not in texts
    ]

    links = _links(texts)
    linked = {t for page, targets in links.items() for t in targets if t != page}
    alone = [page for page in links if page not in linked]
    notes = []
    if alone and len(links) > 1:
        notes.append(f"No other page links to {', '.join(alone)}")
    return [f"{p}." for p in problems], [f"{n}." for n in notes]


def check_wiki(name: str, as_json: bool, say: Callable[[str], None]) -> int:
    """`agent-cli wiki check` — 찾은 것을 말하고 종료 코드를 돌려준다."""
    if name not in wiki.names():
        say(f"There is no wiki named {name!r}.")
        return 2
    problems, notes = check(wiki.folder_of(name))
    if as_json:
        say(json.dumps({"problems": problems, "notes": notes}))
    else:
        for line in [*problems, *notes] or ["Nothing to fix."]:
            say(line)
    return 1 if problems else 0
