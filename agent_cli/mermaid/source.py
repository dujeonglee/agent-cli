"""그림 글의 앞처리 — 앞머리·``%%{…}%%``·주석, 그림의 종류, 그것들을 뺀 글.

mermaid 13.0.0 의 `core/preprocess` 와 `core/parser-kit` 에서 옮긴 것.
Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass

from agent_cli.mermaid import small_yaml
from agent_cli.mermaid.text import (
    BREAK,
    SPACE,
    SPACES,
    WORD,
    Unreadable,
    break_length,
    char,
    line_end,
    pattern,
    run_end,
)

#: 이름으로 쓴 글자(``#quot;``) 중 원본이 아는 것. 앞의 스물은 뒤에 글자가 더 붙어도 안다.
_ENTITIES = """
amp lt gt quot nbsp shy copy reg deg plusmn times divide middot sect para pound yen cent
laquo raquo apos trade bull hellip ndash mdash lsquo rsquo ldquo rdquo euro larr rarr
uarr darr harr rArr lArr hArr ne le ge infin check hearts colon semi vert verbar lpar
rpar lsqb rsqb lcub rcub num excl quest commat equals plus comma period sol bsol grave
lowbar percnt dollar ast
"""
_ENTITY = re.compile(r"[A-Za-z][A-Za-z0-9]*\Z")

_ANY_BREAK = re.compile("[\n\r\u2028\u2029]")
_LINE_BREAK = re.compile("[\n\r]")

#: 그림의 종류 — 먼저 맞는 것이 이긴다.
_KINDS = [
    (name, pattern(r"\s*" + source, flags))
    for name, source, flags in [
        ("flowchart", "flowchart-elk", 0),
        ("mindmap", "mindmap", 0),
        ("architecture", "architecture", 0),
        ("agentflow", r"agentflow(?:-beta)?(?=\s|;|\Z)", 0),
        ("c4", r"c4-beta(?![\w-])", 0),
        ("c4", r"C4(Context|Container|Component|Dynamic|Deployment)\b", 0),
        ("kanban", "kanban", 0),
        ("classDiagram", "classDiagram", 0),
        ("erDiagram", "erDiagram", 0),
        ("gantt", "gantt", 0),
        ("info", "info", 0),
        ("pie", "pie", 0),
        ("requirementDiagram", "requirement", 0),
        ("sequenceDiagram", "sequenceDiagram", 0),
        ("flowchart", r"swimlane(?:-beta\b|(?![\w-]))", 0),
        ("flowchart", "graph|\\s*flowchart", 0),
        ("timeline", "timeline", 0),
        ("gitGraph", "gitGraph", 0),
        ("stateDiagram", "stateDiagram", 0),
        ("journey", "journey", 0),
        ("quadrantChart", "quadrantChart", 0),
        ("sankey", "sankey", 0),
        ("packet", "packet", 0),
        ("xychart", "xychart", 0),
        ("block", "block", 0),
        ("eventmodeling", "eventmodeling", 0),
        ("treeView", r"treeView(?:-beta|(?![\w-]))", 0),
        ("radar", r"radar(?:-beta|(?![\w-]))", 0),
        ("ishikawa", r"ishikawa(-beta)?\b", re.IGNORECASE),
        ("treemap", "treemap", 0),
        ("railroad", r"railroad(?:-beta|(?![\w-]|%%\{))", re.IGNORECASE),
        (
            "railroad",
            r"railroad-(?:ebnf|abnf|peg)(?:-beta|(?![\w-]))",
            re.IGNORECASE,
        ),
        ("venn", r"venn(?:-beta|(?![\w-]))", 0),
        ("wardley", r"wardley(?:-beta|(?![\w-]))", re.IGNORECASE),
        ("cynefin", r"cynefin(?:-beta)?(?:[\s:]|\Z)", 0),
        ("usecase", r"usecase(?:-beta)?(?:\s|\Z)", 0),
        ("json", r"json(?:-beta)?(?![\w-])", 0),
        ("yaml", r"yaml(?:-beta)?(?![\w-])", 0),
        ("zenuml", r"zenuml(?![\w-])", 0),
    ]
]


@dataclass(frozen=True)
class Source:
    """앞처리를 마친 글 — 본문이 시작하는 곳과 ``%%{…}%%`` 의 범위."""

    text: str
    body: int
    directives: list[tuple[int, int]]


def preprocess(text: str) -> Source:
    """앞머리를 읽는다. 닫히지 않았거나 YAML 이 아니면 :class:`Unreadable`."""
    body, fence = _front_matter(text)
    found: list[tuple[int, int]] = []
    for m in _BEFORE_FENCE.finditer(text[:fence]):
        found += _directives(text[: m.end()], m.start())
    return Source(text, body, found + _directives(text, body))


_BEFORE_FENCE = pattern("(?:\\A|(?<=[\n\r\u2028\u2029]))\\s*%%\\{.*")


def _directives(text: str, start: int) -> list[tuple[int, int]]:
    """``%%{이름…}%%`` 의 범위 — 닫히지 않으면 한 낱말(또는 그 줄)까지."""
    out = []
    at = text.find("%%{", start)
    while at != -1:
        name = run_end(text, at + 3, SPACE)
        after = run_end(text, name, WORD)
        if after == name:
            at = text.find("%%{", at + 3)
            continue
        close = text.find("}%%", at + 3)
        if close >= 0:
            end = close + 3
        else:
            value = run_end(text, after, SPACE)
            if char(text, value) == ":":
                value = run_end(text, value + 1, SPACE)
            end = run_end(text, value, WORD)
            if end == value:
                while end < len(text) and text[end] not in "\u2028\u2029":
                    end += 1
            end = run_end(text, end, SPACE)
        out.append((at, end))
        at = text.find("%%{", end)
    return out


def _blank_end(text: str, at: int) -> int:
    return run_end(text, at, SPACE - BREAK)


def _next_line(text: str, at: int) -> int:
    return at + break_length(text, at)


def _fence(text: str, at: int, end: int, indent: str = "") -> bool:
    after = at + len(indent)
    return (
        text.startswith(indent, at)
        and text.startswith("---", after)
        and _blank_end(text, after + 3) == end
    )


def _skipped_line(text: str, at: int) -> int:
    """앞머리 앞에 올 수 있는 줄(빈 줄·주석)이면 다음 줄, 아니면 -1."""
    first, end = _blank_end(text, at), line_end(text, at)
    if end >= len(text):
        return -1
    if end > first:
        if not text.startswith("%%", first):
            return -1
        if char(text, first + 2) == "{":
            close = text.find("}%%", first + 3)
            if close == -1 or close >= end or _blank_end(text, close + 3) != end:
                return -1
    return _next_line(text, end)


def _front_matter(text: str) -> tuple[int, int]:
    """(본문의 시작, 앞머리의 시작)."""
    at = 1 if text.startswith("\ufeff") else 0
    while (after := _skipped_line(text, at)) != -1:
        at = after
    first = _blank_end(text, at)
    end = line_end(text, first)
    if not _fence(text, first, end):
        return 0, 0
    indent = text[at:first]
    start = blank = _next_line(text, end)
    close = other = -1
    i = start
    while i < len(text) and close <= blank:
        end = line_end(text, i)
        if _fence(text, i, end, indent):
            close = i
        elif i == blank and not text[i:end].strip(" \t\n\r"):
            blank = _next_line(text, end)
        elif other == -1 and indent and _fence(text, i, end):
            other = i
        i = _next_line(text, end)
    if close != -1:
        stop = close
        if stop > start and text[stop - 1] == "\n":
            stop -= 1
        if stop > start and text[stop - 1] == "\r":
            stop -= 1
        small_yaml.read(text, start, stop, indent)
        return _next_line(text, line_end(text, close)), at
    if other != -1:
        return _next_line(text, line_end(text, other)), at
    raise Unreadable("the front matter is never closed: add a line with `---`", first)


def _second_fence(text: str, at: int) -> int:
    """본문이 다시 ``---`` 로 시작하면 그것이 닫힌 다음 줄, 아니면 -1."""
    first = line_end(text, at)
    if not _fence(text, at, first):
        return -1
    i = _next_line(text, first)
    while first < i < len(text):
        end = line_end(text, i)
        if _fence(text, i, end):
            after = _next_line(text, end)
            return -1 if after == end else after
        i = _next_line(text, end)
    return -1


def _diagram_start(source: Source) -> int:
    text = source.text
    starts = {start for start, _ in source.directives}

    def past_comments(at: int) -> int:
        while True:
            at = run_end(text, at, SPACE)
            if not text.startswith("%%", at) or (
                char(text, at + 2) == "{" and at in starts
            ):
                return at
            at = text.find("\n", at)
            if at == -1:
                return len(text)

    def past_all(at: int) -> int:
        at = past_comments(at)
        for start, end in source.directives:
            if end > at:
                if start > at:
                    break
                at = past_comments(end)
        return at

    at = past_all(source.body)
    again = _second_fence(text, at)
    return at if again == -1 else past_all(again)


def _cleaned(source: Source, start: int) -> str:
    """종류를 볼 때의 글 — 지시와 주석을 뺀 것(마지막 줄의 주석은 남는다)."""
    kept, at = "", start
    for left, right in source.directives:
        if right > at:
            kept += source.text[at : max(at, left)]
            at = right
    kept += source.text[at:]
    out, at = "", 0
    while (comment := kept.find("%%", at)) >= 0:
        end = kept.find("\n", comment)
        if end < 0:
            break
        out += kept[at:comment].rstrip(SPACES)
        at = end
    return out + kept[at:]


_ERROR = pattern(r"\s*error\s*\Z", re.IGNORECASE)


def kind_of(source: Source) -> str:
    """그림의 종류 — 모르면 :class:`Unreadable`."""
    start = _diagram_start(source)
    rest = source.text[start:]
    if rest.lstrip(SPACES).startswith("---"):
        raise Unreadable("a diagram cannot begin with `---`", start)
    if not rest.strip(SPACES):
        raise Unreadable("the diagram is empty", start)
    texts = [rest] + ([_cleaned(source, start)] if "%%" in rest else [])
    if not _ERROR.match(rest):
        for name, found in _KINDS:
            if any(found.match(text) for text in texts):
                return name
    first = rest.lstrip(SPACES).split(None, 1)[0][:24]
    raise Unreadable(f"`{first}` is not a kind of diagram", start)


class View:
    """주석과 지시를 뺀 글 — 글자마다 원래 자리를 안다.

    :param quotes: 태그 안의 따옴표(``<a href="…">``)라 글자로만 읽는 것의 자리.
    """

    def __init__(
        self, text: str, at: list[int], quotes: set[int], brace_break: bool
    ) -> None:
        self.text, self.at, self.quotes = text, at, quotes
        self._brace_break = brace_break

    def index(self, source_at: int) -> int:
        """원래 자리 → 이 글의 자리."""
        return bisect_left(self.at, source_at)

    def read(self, start: int, end: int) -> str:
        """토큰의 글 — 이름으로 쓴 글자와 줄바꿈을 푼 것."""
        text, out, i = self.text, "", start
        while i < end:
            c = text[i]
            if i in self.quotes:
                out += "'"
            elif c == "\r":
                out += "\n"
                if char(text, i + 1) == "\n" and self.at[i + 1] == self.at[i] + 1:
                    i += 1
            elif c == "#" and (stop := self._entity_end(i, end)) > 0:
                out += _entity(text[i + 1 : stop])
                i = stop
            elif self._brace_break and (after := self._after_brace(i, start, end)) != i:
                out += "}" if c == "}" else ""
                out += "" if after >= len(text) else "\n"
                i = after - 1
            else:
                out += c
            i += 1
        return out

    def _entity_end(self, at: int, end: int) -> int:
        i = at + 1
        while i < end and self.text[i] in WORD:
            i += 1
        return i if at + 1 < i < end and self.text[i] == ";" else -1

    def _after_brace(self, at: int, start: int, end: int) -> int:
        """``}`` 뒤의 빈칸을 줄바꿈 하나로 줄인다 — 줄일 것이 없으면 ``at``."""
        text, c = self.text, self.text[at]
        if c != "}" and (at != start or char(text, at - 1) != "}" or c not in SPACE):
            return at
        first = at + 1 if c == "}" else at
        stop = first
        while stop < end and text[stop] in SPACE:
            stop += 1
        if stop >= len(text):
            return stop
        last = max(text.rfind("\n", first, stop), text.rfind("\r", first, stop))
        return last + 1 if last >= 0 else at


def _entity(name: str) -> str:
    if name.isascii() and name.isdigit():
        return f"&#{name};"
    names = _ENTITIES.split()
    known = _ENTITY.match(name) and (
        name in names or any(name.startswith(e) for e in names[:20])
    )
    return f"&{name};" if known else f"#{name};"


def view(
    source: Source,
    *,
    tag_quotes: bool = True,
    style_semicolons: bool = True,
    brace_break: bool = False,
) -> View:
    """본문에서 주석과 지시를 뺀다."""
    text, body = source.text, source.body
    masked = _tag_quotes(text, body) if tag_quotes else set()
    holes = _holes(source)
    if style_semicolons and ";" in text[body:]:
        cut, at = _cut(text, holes)
        for i in _style_semicolons(cut, body):
            if not any(start <= at[i] < end for start, end in holes):
                holes.append((at[i], at[i] + 1))
        holes.sort()
    cut, at = _cut(text, holes)
    quotes = {i for i, where in enumerate(at) if where in masked}
    return View(cut, [*at, len(text)], quotes, brace_break)


def _cut(text: str, holes: list[tuple[int, int]]) -> tuple[str, list[int]]:
    out, at, here = "", [], 0
    for start, end in [*holes, (len(text), len(text))]:
        if start > here:
            out += text[here:start]
            at += range(here, start)
        here = max(here, end)
    return out, at


def _tag_quotes(text: str, start: int) -> set[int]:
    """``<이름 …="…">`` 안의 따옴표 자리."""
    out: set[int] = set()
    at = text.find("<", start)
    while at != -1 and at + 1 < len(text):
        if text[at + 1] not in WORD:
            at = text.find("<", at + 1)
            continue
        close = text.find(">", at)
        if close == -1:
            break
        i = at + 1
        while i < close:
            if text[i] == "=" and text[i + 1] == '"':
                end = text.find('"', i + 2, close)
                if end < 0:
                    break
                out |= {i + 1, end}
                i = end
            i += 1
        at = text.find("<", close + 1)
    return out


def _holes(source: Source) -> list[tuple[int, int]]:
    """주석 줄과 지시의 범위."""
    text, body = source.text, source.body
    ends = dict(source.directives)

    def past(at: int) -> int:
        while at in ends:
            at = ends[at]
        return at

    def finder(wanted: re.Pattern[str]) -> Callable[[int], int]:
        def find(at: int) -> int:
            while True:
                m = wanted.search(text, at)
                found = m.start() if m else len(text)
                cut = next((d for d in source.directives if d[1] > found), None)
                if cut is None or cut[0] > found:
                    return found
                at = cut[1]

        return find

    def comment(at: int) -> int:
        """빈칸 뒤에 ``%%`` 주석이 있으면 그 글의 자리, 아니면 -1."""
        nonlocal seen
        if at < seen:
            return -1
        at = past(at)
        while at < len(text) and text[at] in SPACE:
            at = past(at + 1)
        seen = at
        for _ in range(2):
            if char(text, at) != "%":
                return -1
            at = past(at + 1)
        return -1 if at >= len(text) or text[at] in "{\n\r" else at

    line_break, any_break = finder(_LINE_BREAK), finder(_ANY_BREAK)
    comments: list[tuple[int, int]] = []
    #: 이 자리까지는 빈칸뿐이라 주석이 없다.
    seen = -1
    at = body
    while at < len(text):
        if (found := comment(at)) >= 0:
            end = _next_line(text, line_break(found))
            comments.append((at, end))
        else:
            end = any_break(at)
            if end >= len(text):
                break
            end += break_length(text, end) or 1
        at = end
    return _merged(comments, [d for d in source.directives if d[0] >= body])


def _merged(
    comments: list[tuple[int, int]], directives: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """둘을 한 줄로 — 주석 안의 지시는 주석에 든 것이다."""
    out, i = [], 0
    for start, end in directives:
        while i < len(comments) and comments[i][1] <= start:
            out.append(comments[i])
            i += 1
        if i < len(comments) and comments[i][0] <= start:
            if end <= comments[i][1]:
                continue
            out.append(comments[i])
            i += 1
        out.append((start, end))
    return out + comments[i:]


def _style_semicolons(text: str, start: int) -> list[int]:
    """``style``·``classDef`` 줄에서 색(``:#…``) 뒤의 마지막 ``;`` — 원본이 버린다."""
    dropped: list[int] = []
    at = start
    while at <= len(text):
        m = _ANY_BREAK.search(text, at)
        end = m.start() if m else len(text)
        for word in ("style", "classDef"):
            found = text.find(word, at, end)
            if found < 0:
                continue
            color = _color(text, found + len(word), end, dropped)
            if color < 0:
                continue
            for i in range(end - 1, color, -1):
                if text[i] == ";" and i not in dropped:
                    dropped.append(i)
                    break
        if end >= len(text):
            break
        at = end + (break_length(text, end) or 1)
    return dropped


def _color(text: str, start: int, end: int, dropped: list[int]) -> int:
    named = False
    for i in range(start, end):
        if i in dropped:
            continue
        if text[i] == ":":
            named = True
        elif text[i] == "#" and named:
            return i
        elif text[i] in SPACE:
            named = False
    return -1
