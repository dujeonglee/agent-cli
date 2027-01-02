"""stateDiagram 의 문법 — mermaid 13.0.0 의 `diagram-state/src/parser/{parser,cursor,fold,
model}.ts` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).

원본은 오류 뒤에도 이어 읽지만 여기서는 첫 오류에서 멈춘다. 상태마다 뒤의 판정에 쓰이는 것(설명의
줄 수, 겹 상태인가, 끼운 그림인가)만 든다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn

from agent_cli.mermaid import small_yaml
from agent_cli.mermaid.reader import MAX_DEPTH, MAX_EDGES, MAX_NODES, Block, Reader
from agent_cli.mermaid.source import Source, view
from agent_cli.mermaid.state_lexer import StateLexer, state_view
from agent_cli.mermaid.text import SPACES, Names, Unreadable, clipped, expected, pattern

_LINE_END = ["Newline", "EndOfInput"]
_ID = ["Id", "EdgeState"]
#: 뒤에 아무것도 요구하지 않는 문장.
_ALONE = ["Direction", "AccLines", "HideEmpty"]
#: 정해진 토큰이 차례로 와야 하는 문장.
_SEQUENCES = {
    "ClassDef": ["ClassDefName", "Styles"],
    "Class": ["StateIds", "ClassName"],
    "Style": ["StateIds", "Styles"],
    "Acc": ["AccValue"],
    "Scale": ["Width"],
}
_STATEMENT = [
    *("StateName", "StateText", "Fork", "Note", "Click", "Embed"),
    *(*_ALONE, *_SEQUENCES),
]
_NAMES = Names(
    [
        ("`stateDiagram` or `stateDiagram-v2`", ["Header"]),
        ("a state such as `A` or `[*]`", _ID),
        ("an arrow `-->`", ["Arrow"]),
        ("`as` and a state id", ["As"]),
        ("a class name", ["ClassDefName", "ClassName"]),
        ("state ids such as `A,B`", ["StateIds"]),
        ("styles such as `fill:#f96`", ["Styles"]),
        ("`left of` or `right of`", ["Side"]),
        ("note text", ["NoteText"]),
        ("a quoted string", ["String"]),
        ("`href`", ["Href"]),
        ("a width such as `200`", ["Width"]),
        ("text", ["AccValue"]),
        ("`--` between regions", ["Divider"]),
        ("a block id", ["EmbedId"]),
        ('a block title such as `["Title"]`', ["EmbedTitle"]),
        ("`{` at the end of the line", ["EmbedOpen"]),
        (
            "a statement such as `state`, `note`, `classDef`, `class` or `style`",
            _STATEMENT,
        ),
        ("`}`", ["Close"]),
        ("a line break", _LINE_END),
        ("the end of the text", ["EOF"]),
    ]
)
_HINTS = {
    "ClassDef": (
        "write it as `classDef <name> <styles>`, e.g. `classDef hot fill:#f96`"
    ),
    "Class": "write it as `class <state ids> <class name>`, e.g. `class A,B hot`",
    "Style": "write it as `style <state ids> <styles>`, e.g. `style A fill:#f96`",
    "Note": (
        "write it as `note left of <state> : <text>`, or `note right of <state>`, the "
        "text on the lines after it, then `end note`"
    ),
    "Click": (
        'write it as `click <state> "<url>" "<tooltip>"` or `click <state> href "<url>"`'
    ),
    "StateText": 'write it as `state "<description>" as <id>`',
    "Scale": "write it as `scale <number> width`",
    "Embed": (
        'write it as `mermaid <id>["Title"] {`, then the diagram, then `}` on its own line'
    ),
    # 문장을 시작할 수 없는 것들.
    "Open": "a composite state is written `state <id> {`",
    "Description": "a description follows a state id, e.g. `A : waiting`",
    "String": 'quoted text is a description, e.g. `state "Waiting" as W`',
    "Default": "`default` is a keyword: use another state id",
    "Href": "`href` is a keyword: use another state id",
    "Arrow": "a transition starts at a state, e.g. `A --> B`",
}
_BLANKS = pattern(r"\s+")


@dataclass
class _Item:
    """상태를 말한 곳 하나 — 상태를 말하지 않는 문장은 이름이 빈다."""

    name: str
    at: int
    #: 설명의 줄 수.
    lines: int = 0
    #: 선의 끝 쪽인가 — ``[*]`` 가 끝점이 된다.
    ends: bool = False
    embed: bool = False
    #: 겹 상태의 본문 — ``None`` 은 구역을 나누는 ``--`` 다.
    body: list[_Item | None] | None = None
    #: 구역들의 번호 — 비면 나누지 않는다.
    regions: list[int] | None = None


@dataclass
class _State:
    """같은 이름을 말한 곳들을 모은 상태 하나."""

    at: int
    lines: int = 0
    group: bool = False
    region: bool = False
    embed: bool = False
    content: bool = False


class State(Reader):
    def __init__(self, source: Source) -> None:
        text = state_view(view(source), source.body)
        super().__init__(source, text, StateLexer(text).run())
        self._folds: list[tuple[str, int]] = []
        #: 겹 상태의 이름마다 나눠 준 구역의 수.
        self._region_count: dict[str, int] = {}
        self._states: dict[str, _State] = {}
        self._drawn = 0

    def read(self) -> None:
        while self._kind() in _LINE_END:
            self._i += 1
        self._expect("Header")
        items = self._document(0)
        for name, at in self._folds:
            block = next((b for b in self.blocks if b.name == name), None)
            if block is None:
                raise Unreadable(
                    f"`@{{ view: collapsed }}` folds a `mermaid` block, and `{name}` is "
                    "not one",
                    at,
                )
            block.folded = True
        self._collect(items, "root")
        for name, state in self._states.items():
            if name and state.group and not state.region and state.lines > 1:
                raise Unreadable(
                    f"a composite state takes one description, and `{name}` has "
                    f"{state.lines}: remove the extra ones",
                    state.at,
                )

    # -- 토큰과 오류 -----------------------------------------------------------------

    def _fail(self, want: list[str]) -> NoReturn:
        kind, raw = self._kind(), self._raw().strip(SPACES)
        if kind == "ManyWords":
            name = _BLANKS.sub("_", raw)
            self._stop(
                f"a state name must be a single word, got `{raw}`: write "
                f'`state "{raw}" as {name} {{` to show the words'
            )
        if kind == "DefaultClass":
            self._stop(
                "`classDef default` is not supported in state diagrams: give the class "
                "another name and apply it with `class`"
            )
        if kind in ("Error", "Invalid"):
            arrow = "a transition is written `A --> B`" if raw[:1] == "-" else None
            hint = self._hint or arrow
            got = f"character `{raw}`" if raw else "line break"
            self._stop(f"unexpected {got}" + (f"; {hint}" if hint else ""))
        got = {
            "EOF": "the end of the text",
            "EndOfInput": "the end of the text",
            "Newline": "a line break",
        }.get(kind) or clipped(raw or "nothing")
        self._stop(expected(_NAMES.of(want), got, self._hint))

    def _expect(self, *want: str) -> str:
        if self._kind() not in want:
            self._fail(list(want))
        return self._next()

    # -- 문장 -----------------------------------------------------------------------

    def _document(self, depth: int) -> list[_Item | None]:
        """글 끝까지, 겹 상태 안이면 그 ``}`` 앞까지."""
        items: list[_Item | None] = []
        while True:
            kind = self._kind()
            if kind in _LINE_END:
                self._i += 1
            elif kind == "EOF" or (kind == "Close" and depth):
                return items
            else:
                self._statement(kind, depth, items)

    def _statement(self, kind: str, depth: int, items: list[_Item | None]) -> None:
        if kind != "Error" or self._raw():
            # 빈 오류 토큰은 앞 문장이 덜 끝난 것이라 그 문장의 쓰는 법을 말한다.
            self._hint = _HINTS.get(kind)
        at = self._at(self._i)
        if kind in _ID:
            self._state_or_transition(items)
        elif kind in _SEQUENCES:
            self._i += 1
            for want in _SEQUENCES[kind]:
                self._expect(want)
            items.append(_Item("", at))
        elif kind in _ALONE:
            self._i += 1
            items.append(_Item("", at))
        elif kind == "Fork":
            items.append(_Item(self._next().strip(SPACES), at))
        elif kind == "Divider":
            self._i += 1
            items.append(None)
        elif kind == "StateName":
            name = self._next()
            if self._kind() == "Open":
                items.append(self._composite(name, at, 0, depth))
            else:
                items.append(_Item("", at))
        elif kind == "StateText":
            self._described(depth, items)
        elif kind == "Note":
            self._note(items)
        elif kind == "Click":
            self._click()
            items.append(_Item("", at))
        elif kind == "Embed":
            self._embed(items)
        else:
            inside = ["Divider", "Close"] if depth else ["EOF"]
            self._fail([*_ID, *_STATEMENT, *_LINE_END, *inside])

    def _mention(self, ends: bool = False) -> _Item:
        """``A``·``[*]``·``A:::cls``."""
        at = self._at(self._i)
        item = _Item(self._expect(*_ID), at, ends=ends)
        if self._kind() == "StyleSeparator":
            self._i += 1
            self._expect("Id")
        return item

    def _state_or_transition(self, items: list[_Item | None]) -> None:
        item = self._mention()
        if self._kind() == "Fold":
            self._fold(item)
            return
        items.append(item)
        if self._kind() == "Description":
            item.lines = int(_described(self._next()))
        elif self._kind() == "Arrow":
            self._i += 1
            items.append(self._mention(ends=True))
            self.edges += 1
            if self.edges > MAX_EDGES:
                self._stop(
                    f"the diagram has more than {MAX_EDGES} transitions, the limit",
                    self._i - 1,
                )
            if self._kind() == "Description":
                self._i += 1

    def _fold(self, item: _Item) -> None:
        data = self._raw()
        try:
            value = small_yaml.read(data[1:]) if data.endswith("}") else None
        except Unreadable:
            value = None
        if value != {"view": "collapsed"}:
            self._stop(
                "`@{ … }` in a state diagram takes only `view: collapsed`, which folds a "
                "`mermaid` block"
            )
        self._i += 1
        self._folds.append((item.name, item.at))

    def _described(self, depth: int, items: list[_Item | None]) -> None:
        """``state "…" as X`` — 본문이 이어질 수 있다."""
        at = self._at(self._i)
        text = self._next()
        self._expect("As")
        name = self._expect("Id")
        if self._kind() == "Open":
            items.append(
                self._composite(name.strip(SPACES), at, int(text != ""), depth)
            )
        elif ":" in name:
            items.append(_Item(name.split(":")[0], at, lines=2))
        else:
            items.append(_Item(name, at, lines=int(text.strip(SPACES) != "")))

    def _composite(self, name: str, at: int, lines: int, depth: int) -> _Item:
        opener = self._i
        self._i += 1
        if depth == MAX_DEPTH:
            self._stop(
                f"composite states are nested more than {MAX_DEPTH} deep", opener
            )
        body = self._document(depth + 1)
        if self._kind() != "Close":
            self._stop(
                f"the `{{` of the composite state `{name}` is never closed: add `}}` "
                "after its last statement",
                opener,
            )
        self._i += 1
        regions = []
        if None in body and body[-1] is not None:
            first = self._region_count.get(name, 0) + 1
            regions = list(range(first, first + body.count(None) + 1))
            self._region_count[name] = regions[-1]
        return _Item(name, at, lines=lines, body=body, regions=regions)

    def _note(self, items: list[_Item | None]) -> None:
        opener = self._i
        self._i += 1
        if self._kind() == "NoteText":
            self._i += 1
            self._expect("As")
            self._expect("Id")
            items.append(_Item("", self._at(opener)))
            return
        if self._kind() != "Side":
            self._fail(["Side", "NoteText"])
        self._i += 1
        at = self._at(self._i)
        name = self._expect("Id").strip(SPACES)
        if self._kind() == "Error":
            self._stop(
                f"the note on `{name}` has no text: write it after `:` on the same line, "
                "or on the lines after it and end it with `end note`",
                opener,
            )
        self._expect("NoteText")
        items.append(_Item(name, at))

    def _click(self) -> None:
        self._i += 1
        self._expect(*_ID)
        if self._kind() == "Href":
            self._i += 1
        else:
            self._expect("String", "Href")
        self._expect("String")
        self._expect(*_LINE_END)

    def _embed(self, items: list[_Item | None]) -> None:
        opener = self._i
        self._i += 1
        at = self._at(self._i)
        name = self._expect("EmbedId")
        self._i += self._kind() == "EmbedTitle"
        self._expect("EmbedOpen")
        start = self._after_line(self._tokens[self._i].start)
        self._expect("EmbedBody")
        if self._kind() != "EmbedEnd":
            self._stop(
                f"the `mermaid {name}` block is never closed: add `}}` on its own line",
                opener,
            )
        end = self._view.at[self._tokens[self._i - 1].end]
        self._i += 1
        items.append(_Item(name, at, embed=True))
        self.blocks.append(Block(name, start, self._source.text[start:end]))

    def _after_line(self, at: int) -> int:
        """앞 줄바꿈의 바로 뒤 — 사이에 뺀 주석 줄이 있으면 그것도 본문이다."""
        before = self._view.at[at - 1]
        return before + (2 if self._source.text.startswith("\r\n", before) else 1)

    # -- 상태 모으기 -----------------------------------------------------------------

    def _collect(self, items: list[_Item | None], scope: str) -> None:
        """말한 곳들을 이름으로 모은다 — ``[*]`` 는 그것이 적힌 곳의 시작점이나 끝점이다."""
        for item in items:
            if item is None:
                continue
            name = item.name.strip(SPACES)
            if item.name == "[*]":
                name = f"{scope}_{'end' if item.ends else 'start'}"
            self._merge(name, item, False)
            if item.body is None:
                continue
            if not item.regions:
                self._collect(item.body, name)
                continue
            rest = [*item.body, None]
            for number in item.regions:
                cut = rest.index(None)
                region = f"{name}:region{number}"
                part, rest = rest[:cut], rest[cut + 1 :]
                self._merge(region, _Item(region, item.at, body=part), True)
                self._collect(part, region)

    def _merge(self, name: str, item: _Item, region: bool) -> None:
        state = self._states.get(name)
        new = state is None
        if state is None:
            state = self._states[name] = _State(item.at)
        content = item.body is not None or item.lines > 0
        if (item.embed and (state.embed or state.content)) or (state.embed and content):
            raise Unreadable(
                f"`{name}` is the id of a `mermaid {name}` block, so nothing else can "
                "have it",
                item.at,
            )
        state.embed |= item.embed
        state.content |= content
        state.lines += item.lines
        if item.body is not None and not state.group:
            state.group, state.region = True, region
        if new and name and not state.region:
            self._drawn += 1
            if self._drawn > MAX_NODES:
                raise Unreadable(
                    f"the diagram has more than {MAX_NODES} states, the limit", item.at
                )


def _described(text: str) -> bool:
    """``: 글`` 에 글이 있는가."""
    return text.strip(SPACES).removeprefix(":").strip(SPACES) != ""
