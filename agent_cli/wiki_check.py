"""wiki 의 점검 — 목차와 문서와 링크가 서로 맞는지, 그림이 그려지는지 모델 없이 본다 (`agent-cli wiki check <이름>`).

정리(`wiki_tidy`)의 저장 검사도 여기 있는 판정을 쓴다. 빈 문서는 지운 것이라 어디서나 문서로 치지 않는다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path

from agent_cli import mermaid, wiki

#: 그림과 코드 블록에 대해 하는 말 — 그릴 수 없는 그림, 검사하지 않는 종류의 그림, 닫히지 않은 블록.
UNDRAWABLE = "{page} has a diagram that cannot be drawn: {reason}"
NOT_CHECKED = "{page} has a {kind} diagram, which is not checked"
UNCLOSED = "{page} has a code block that is not closed"

#: 울타리 — 백틱이나 물결 셋 이상. 목록 안에도 있으므로 얼마나 들여 썼는지는 보지 않는다.
#: 여는 것은 목록 표시(``- ``·``1. ``)나 인용 표시(``>``)와 같은 줄에도 온다.
#: 백틱 울타리의 나머지 글에는 백틱이 없다.
_FENCE = re.compile(
    r"((?:\s*(?:>|(?:[-*+]|\d{1,9}[.)])(?=\s)))*\s*)(`{3,}(?=[^`]*$)|~{3,})(.*)$"
)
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


def undrawable(texts: dict[str, str]) -> dict[tuple[str, str], str]:
    """그릴 수 없는 그림 — (문서, 그림의 글)마다 그것을 말하는 문구."""
    return {
        (page, text): UNDRAWABLE.format(page=page, reason=found)
        for page, text, found in _judged(texts)
        if found and not isinstance(found, mermaid.OtherKind)
    }


def faults(texts: dict[str, str]) -> dict[tuple[str, str], str]:
    """문서 안의 잘못 전부 — 정리는 이 가운데 이번에 새로 생긴 것만 문제로 친다."""
    return broken_links(texts) | undrawable(texts) | unclosed(texts)


def unclosed(texts: dict[str, str]) -> dict[tuple[str, str], str]:
    """열고 닫지 않은 코드 블록이 있는 문서 — 문서마다 하나다."""
    return {
        (page, UNCLOSED): UNCLOSED.format(page=page)
        for page, text in texts.items()
        if page != wiki.INDEX and not _split(text)[2]
    }


def _judged(texts: dict[str, str]) -> Iterator[tuple[str, str, str | None]]:
    """문서의 ```` ```mermaid ```` 블록마다 (문서, 그림의 글, 검사기의 답). 목차의 것은 보지 않는다."""
    for page, text in texts.items():
        if page == wiki.INDEX:
            continue
        for info, number, lines in _split(text)[1]:
            if info.split()[:1] == ["mermaid"]:
                diagram = "\n".join(lines)
                yield page, diagram, mermaid.problem(diagram, number)


def _split(text: str) -> tuple[list[str], list[tuple[str, int, list[str]]], bool]:
    """(울타리 밖의 줄, 울타리마다 (여는 줄의 글, 첫 줄의 번호, 안의 줄), 모두 닫혔는가).

    울타리는 연 것과 같은 글자가 그만큼이나 더 길게 있는 줄에서 닫히고, 인용문 안에서 연 것은 인용문이
    끝나도 닫힌다. 닫히지 않으면 글 끝까지다. 안의 줄은 인용 표시와 울타리를 들여 쓴 만큼의 빈칸을 뺀다.
    """
    outside: list[str] = []
    blocks: list[tuple[str, int, list[str]]] = []
    fence, indent, quote = "", 0, _quote(0)
    for number, line in enumerate(text.rstrip().split("\n"), 1):
        if fence and (quoted := quote.match(line)):
            inside = line[quoted.end() :]
            end = _FENCE.match(inside)
            if end and end[2].startswith(fence) and not (end[1] + end[3]).strip():
                fence = ""
            else:
                blank = len(inside) - len(inside.lstrip(" \t"))
                blocks[-1][2].append(inside[min(blank, indent) :])
        elif found := _FENCE.match(line):
            before, fence, info = found.groups()
            quote = _quote(before.count(">"))
            after = before.rpartition(">")[2]
            indent = len(after.removeprefix(" ") if ">" in before else after)
            blocks.append((info, number + 1, []))
        else:
            fence = ""
            outside.append(line)
    return outside, blocks, not fence


def _quote(depth: int) -> re.Pattern[str]:
    """인용 표시 ``depth`` 겹과 그 뒤의 빈칸 하나."""
    return re.compile(rf"(?:\s*>){{{depth}}} ?" if depth else "")


def _links(texts: dict[str, str]) -> dict[str, list[str]]:
    """문서마다 링크가 가리키는 ``.md`` 이름(나온 순서, 한 번씩). 목차의 줄은 링크로 치지 않는다."""
    return {
        page: list(dict.fromkeys(_targets(text)))
        for page, text in texts.items()
        if page != wiki.INDEX
    }


def _targets(text: str) -> list[str]:
    """다른 폴더나 웹 주소가 아닌 ``.md`` 대상 — 코드(울타리와 줄 안의 것) 안은 보지 않는다."""
    found = [t for line in _split(text)[0] for t in _LINK.findall(_CODE.sub("", line))]
    out = [target.partition("#")[0] for target in found]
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
    problems += faults(texts).values()
    problems += [
        f"{p.name} is empty" for p in wiki.pages(folder) if p.name not in texts
    ]

    links = _links(texts)
    linked = {t for page, targets in links.items() for t in targets if t != page}
    alone = [page for page in links if page not in linked]
    notes = []
    if alone and len(links) > 1:
        notes.append(f"No other page links to {', '.join(alone)}")
    notes += dict.fromkeys(
        NOT_CHECKED.format(page=page, kind=found)
        for page, _, found in _judged(texts)
        if isinstance(found, mermaid.OtherKind)
    )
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
