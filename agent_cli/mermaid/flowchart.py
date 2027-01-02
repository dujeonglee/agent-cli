"""flowchart 의 문법 — mermaid 13.0.0 의 `diagram-flowchart/src/parser/{parser,model}.ts` 와
`shared/parser/flow` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).

원본은 오류 뒤에도 이어 읽지만 여기서는 첫 오류에서 멈춘다. 그림을 그리는 데 쓰는 값은 모으지 않고,
뒤의 판정에 쓰이는 이름과 수만 든다.
"""

from __future__ import annotations

import math
import re
from typing import Any, NoReturn

from agent_cli.mermaid import small_yaml
from agent_cli.mermaid.flow_lexer import FlowLexer
from agent_cli.mermaid.reader import MAX_DEPTH, MAX_EDGES, MAX_NODES, Block, Reader
from agent_cli.mermaid.source import Source, view
from agent_cli.mermaid.text import (
    SPACE,
    SPACES,
    Names,
    Unreadable,
    clipped,
    expected,
    pattern,
    place,
)

#: ``@{ shape: … }`` 에 쓸 수 있는 이름.
_SHAPES = """
rect proc process rectangle note rounded event state stadium terminal pill fr-rect
subprocess subproc framed-rectangle subroutine cyl db database cylinder circle circ
diam decision diamond question hex hexagon prepare lean-r lean-right in-out lean-l
lean-left out-in trap-b priority trapezoid-bottom trapezoid trap-t manual
trapezoid-top inv-trapezoid dbl-circ double-circle doublecircle notch-rect card
notched-rectangle lin-rect lined-rectangle lined-process lin-proc shaded-process
sm-circ start small-circle fr-circ stop framed-circle fork join hourglass collate
brace comment brace-l bolt com-link lightning-bolt doc document delay
half-rounded-rectangle h-cyl das horizontal-cylinder lin-cyl disk lined-cylinder
curv-trap curved-trapezoid display div-rect div-proc divided-rectangle
divided-process tri extract triangle win-pane internal-storage window-pane f-circ
junction filled-circle notch-pent loop-limit notched-pentagon flip-tri manual-file
flipped-triangle sl-rect manual-input sloped-rectangle docs documents st-doc
stacked-document st-rect procs processes stacked-rectangle bow-rect stored-data
bow-tie-rectangle cross-circ summary crossed-circle tag-doc tagged-document tag-rect
tagged-rectangle tag-proc tagged-process flag paper-tape odd lin-doc lined-document
datastore data-store folder directory bucket console browser person bang cloud text
brace-r braces choice composite icon anchor bpmn-start bpmn-intermediate
bpmn-boundary bpmn-end bpmn-gateway bpmn-activity bpmn-data bpmn-data-store
bpmn-annotation
"""

_ID = [
    "Num",
    "NodeString",
    "Down",
    "Minus",
    "Default",
    "Comma",
    "Colon",
    "Amp",
    "Brkt",
    "Mult",
    "UnicodeText",
]
_ALPHANUM = [
    "Num",
    "UnicodeText",
    "NodeString",
    "Dir",
    "Down",
    "Minus",
    "Comma",
    "Colon",
    "Amp",
    "Brkt",
    "Mult",
]
_NO_TAGS = [
    *("Num", "NodeString", "Space", "Minus", "Amp", "UnicodeText", "Colon", "Mult"),
    *("Brkt", "Style", "LinkStyle", "ClassDef", "Class", "Click", "Graph", "Dir"),
    *("Subgraph", "End", "Down", "Up", "StartLink"),
]
_STYLE_PART = ["Num", "NodeString", "Colon", "Space", "Brkt", "Style"]
_TEXT_PART = ["Text", "TagStart", "TagEnd", "UnicodeText"]
_EDGE_PART = ["EdgeText", "UnicodeText"]
_LINE_END = ["Newline", "Semi", "Eof"]
#: 뒤에 아무것도 요구하지 않는 토큰.
_PASSED = [*_LINE_END, "Space", "Direction", "AccDescrMultilineValue"]
_STATEMENT = [
    *("Embed", "Style", "LinkStyle", "ClassDef", "Class", "Click", "Subgraph"),
    *("AccTitle", "AccDescr", "NodeString"),
]
_LINKS = ["Link", "StartLink", "LinkId"]
#: 한 괄호짜리 모양 — 여는 토큰: (닫는 토큰, 닫는 글자).
_SIMPLE_SHAPES = {
    "SQS": ("SQE", "`]`"),
    "DoubleCircleStart": ("DoubleCircleEnd", "`)))`"),
    "EllipseStart": ("EllipseEnd", "`-)`"),
    "StadiumStart": ("StadiumEnd", "`])`"),
    "SubroutineStart": ("SubroutineEnd", "`]]`"),
    "CylinderStart": ("CylinderEnd", "`)]`"),
    "TagEnd": ("SQE", "`]`"),
}
_SHAPE_KINDS = [
    *_SIMPLE_SHAPES,
    *("PS", "DiamondStart", "TrapStart", "InvTrapStart", "VertexWithPropsStart"),
]
_NAMES = Names(
    [
        ("`&`", ["Amp"]),
        ("a link number such as `0`", ["Num"]),
        ("a node id", _ID),
        ("a link such as `-->`", _LINKS),
        ("a node shape such as `[text]`", _SHAPE_KINDS),
        ("label text", ["Text", "TagStart", "EdgeText"]),
        ("a quoted string", ["Str", "MdStr"]),
        ("`]`", ["SQE"]),
        ("`)`", ["PE"]),
        ("`}`", ["DiamondStop"]),
        ("`|`", ["Pipe"]),
        ("`])`", ["StadiumEnd"]),
        ("`]]`", ["SubroutineEnd"]),
        ("`)]`", ["CylinderEnd"]),
        ("`)))`", ["DoubleCircleEnd"]),
        ("`-)`", ["EllipseEnd"]),
        ("`\\]`", ["TrapEnd"]),
        ("`/]`", ["InvTrapEnd"]),
        ("a line break or `;`", ["Newline", "Semi"]),
        ("a space", ["Space"]),
        ("a direction such as `TD` or `LR`", ["Dir", "NoDir"]),
        ("`graph` or `flowchart`", ["Graph"]),
        (
            "a statement such as `style`, `classDef`, `class`, `click` or `subgraph`",
            _STATEMENT,
        ),
        ("`default`", ["Default"]),
        ("`interpolate`", ["Interpolate"]),
        ("`href`", ["Href"]),
        ("a link target such as `_blank`", ["LinkTarget"]),
        ("`{` at the end of the line", ["EmbedOpen"]),
        ("`}`", ["ShapeDataEnd"]),
        ("the end of the text", ["Eof"]),
    ]
)
_HINTS = {
    "Style": "write it as `style <node id> <styles>`, e.g. `style A fill:#f9f,stroke:#333`",
    "ClassDef": "write it as `classDef <name> <styles>`, e.g. `classDef hot fill:#f96`",
    "Class": "write it as `class <node ids> <class name>`, e.g. `class A,B hot`",
    "LinkStyle": (
        "write it as `linkStyle <link numbers or default> <styles>`, "
        "e.g. `linkStyle 0,1 stroke:red`"
    ),
    "Click": (
        'write it as `click <node id> <callback>` or `click <node id> "<url>"`, '
        'e.g. `click A "https://example.com"`'
    ),
    "Embed": (
        'write it as `mermaid <id>["Title"] {`, then the diagram, then `}` on its own line'
    ),
    "Subgraph": (
        "write a subgraph as `subgraph id`, or `subgraph id [title]`, on its own line"
    ),
}
_LINK_HINT = "links are written like `-->`, `---`, `-.->`, `==>` or `~~~`"
_LINK_LIKE = pattern(r"\s*[-=.<>ox~]+\s*\Z")
_EDGE_NUMBER = re.compile(r"(?:0|[1-9][0-9]*)\Z")
_BREAK_IN_STRING = pattern(r"\n\s*")


class Flowchart(Reader):
    def __init__(self, source: Source) -> None:
        text = view(source, brace_break=True)
        super().__init__(source, text, FlowLexer(text, source.body).run())
        #: 아직 안 닫힌 괄호 — (토큰 번호, 무엇, 닫는 것).
        self._opens: list[tuple[int, str, str]] = []
        #: 열린 subgraph — (토큰 번호, 이름).
        self._frames: list[tuple[int, str | None]] = []
        self._vertices: set[str] = set()
        self._shaped: dict[str, int] = {}
        self._edge_ids: set[str] = set()
        self._pairs: dict[tuple[str, str], int] = {}
        self._named_edges = False
        self._subgraphs: set[str] = set()
        self._closed = 0
        self._folded: set[str] = set()

    def read(self) -> None:
        self._header()
        while self._kind() != "EOF":
            self._item()
        if self._frames:
            self._stop(
                "this subgraph has no `end`: add `end` to close it", self._frames[-1][0]
            )
        for block in self.blocks:
            block.folded = block.name in self._folded
            taken = block.name in self._subgraphs or block.name in self._shaped
            if taken:
                raise Unreadable(
                    f"`{block.name}` is the id of a `mermaid {block.name}` block, so "
                    "nothing else can have it",
                    self._shaped.get(block.name, block.at),
                )

    # -- 토큰과 오류 -----------------------------------------------------------------

    def _fail(self, want: list[str], hint: str | None = None) -> NoReturn:
        kind, raw = self._kind(), self._raw()
        if kind == "EOF" and self._kind(-1) in ("Str", "MdStr"):
            closer = '"' if self._kind(-1) == "Str" else '`"'
            self._stop(f"this string is never closed: add `{closer}`", self._i - 1)
        if self._opens:
            opener, what, closer = self._opens[-1]
            lines = [
                place(self._source.text, self._at(i)).partition(",")[0]
                for i in (opener, self._i)
            ]
            if kind == "EOF" or lines[0] != lines[1]:
                self._stop(f"this {what} is never closed: add {closer}", opener)
        if kind == "Error":
            hint = hint or self._link_hint(raw)
            self._stop(f"unexpected character `{raw}`" + (f"; {hint}" if hint else ""))
        self._stop(
            expected(_NAMES.of(want), self._found(raw), hint or self._why(raw, want))
        )

    def _found(self, raw: str) -> str:
        names = {
            "EOF": "the end of the text",
            "Eof": "the end of the text",
            "Newline": "a line break",
            "Space": "a space",
        }
        if self._i == len(self._tokens) - 3 and self._kind() == "Newline":
            return "the end of the text"
        return names.get(self._kind()) or clipped(raw.strip(SPACES))

    def _link_hint(self, raw: str) -> str | None:
        links = _LINK_LIKE.match(raw) and any(c in "-=.~" for c in raw)
        return _LINK_HINT if links else None

    def _why(self, raw: str, want: list[str]) -> str | None:
        """받은 것이 무엇이냐에 따른 고칠 길."""
        kind, word = self._kind(), raw.strip(SPACES)
        if self._opens and raw[:1] and raw[0] in "[](){}|":
            return "to use brackets in a label, put it in quotes"
        if self._opens and kind in ("Str", "MdStr"):
            return "to use quotes in a label, quote it all and write them as `#quot;`"
        if hint := self._link_hint(raw):
            return hint
        if kind in ("End", "Graph", "Subgraph"):
            return f"`{word}` is a keyword: use another node id"
        if want is _LINE_END and kind in _ID:
            return "put each statement on its own line, or separate them with `;`"
        return self._hint

    def _expect(self, *want: str) -> str:
        """첫 종류여야 한다 — 나머지는 오류에 함께 적을 것이다."""
        if self._kind() != want[0]:
            self._fail(list(want))
        return self._next()

    def _separator(self) -> None:
        if self._kind() not in _LINE_END:
            self._fail(_LINE_END)
        self._i += 1

    def _run(self, kinds: list[str]) -> str:
        """``kinds`` 가 이어지는 동안의 글 — 하나는 있어야 한다."""
        if self._kind() not in kinds:
            self._fail(["NodeString"])
        out = ""
        while self._kind() in kinds:
            out += self._next()
        return out

    def _label(self, kinds: list[str], want: str) -> str:
        """라벨 하나 — 따옴표로 시작할 수 있다."""
        if self._kind() not in ("Str", "MdStr", *kinds):
            self._fail([want, "Str"])
        out = self._next()
        while self._kind() in kinds:
            out += self._next()
        return out

    def _open(self, what: str, closer: str) -> None:
        self._opens.append((self._i, what, closer))
        self._i += 1

    def _close(self, kind: str) -> None:
        self._expect(kind, "Text")
        self._opens.pop()

    # -- 머리와 문장 -----------------------------------------------------------------

    def _header(self) -> None:
        while self._kind() in ("Space", "Newline"):
            self._i += 1
        if self._kind() != "Graph":
            self._fail(
                ["Graph"],
                "a flowchart starts with `flowchart` or `graph` and a direction",
            )
        self._i += 1
        if self._kind() == "NoDir":
            self._i += 1
            return
        if self._kind() == "Error":
            rest = self._source.text[self._at(self._i) :].split(None, 1)
            self._stop(
                f"unknown direction {clipped(rest[0] if rest else '')}: "
                "use TB, TD, BT, LR or RL"
            )
        self._expect("Dir", "NoDir")
        if self._kind() == "Space":
            while self._kind() == "Space":
                self._i += 1
            self._expect("Newline")
        elif self._kind() in ("Semi", "Newline"):
            self._i += 1
        else:
            self._fail(_LINE_END)

    def _item(self) -> None:
        kind = self._kind()
        self._hint = _HINTS.get(kind)
        if kind == "End":
            if not self._frames:
                self._stop("unexpected `end`: there is no open subgraph to close")
            self._i += 1
            self._close_subgraph()
        elif kind in _PASSED:
            self._i += 1
        elif kind == "Subgraph":
            self._subgraph()
        elif kind in ("AccTitle", "AccDescr"):
            self._i += 1
            self._expect(f"{kind}Value")
        else:
            self._statement(kind)
            self._separator()

    def _statement(self, kind: str) -> None:
        if kind in _ID:
            self._chain()
        elif kind == "Style":
            self._i += 1
            self._expect("Space")
            name = self._run(_ID)
            self._expect("Space")
            self._styles()
            self._add_vertex(name)
        elif kind == "ClassDef":
            self._i += 1
            self._expect("Space")
            self._run(_ID)
            self._expect("Space")
            self._styles()
        elif kind == "Class":
            self._i += 1
            self._expect("Space")
            self._run(_ID)
            self._expect("Space")
            self._run(_ID)
        elif kind == "LinkStyle":
            self._link_style()
        elif kind == "Click":
            self._click()
        elif kind == "Embed":
            self._embed()
        else:
            self._fail(_STATEMENT)

    def _styles(self) -> None:
        self._run(_STYLE_PART)
        while self._kind() == "Comma":
            self._i += 1
            self._run(_STYLE_PART)

    def _link_style(self) -> None:
        opener = self._i
        self._i += 1
        self._expect("Space")
        numbers = []
        if self._kind() == "Default":
            self._i += 1
        else:
            numbers.append(self._expect("Num", "Default"))
            while self._kind() == "Comma":
                self._i += 1
                numbers.append(self._expect("Num"))
        self._expect("Space")
        if self._kind() == "Interpolate":
            self._i += 1
            self._expect("Space")
            self._run(_ALPHANUM)
            if self._kind() == "Space":
                self._i += 1
                self._styles()
        else:
            self._styles()
        for number in numbers:
            if not _EDGE_NUMBER.match(number) or int(number) >= self.edges:
                known = (
                    f"the links above it are 0 to {self.edges - 1}"
                    if self.edges
                    else "there are no links above it"
                )
                self._stop(f"`linkStyle {number}` names no link: {known}", opener)

    def _click(self) -> None:
        self._i += 1
        kind = self._kind()
        if kind == "CallbackName":
            self._i += 1
            if self._kind() == "CallbackArgs":
                self._i += 1
        elif kind in ("Href", "Str"):
            self._i += kind == "Href"
            self._expect("Str")
            if self._kind() == "Space":
                self._i += 1
                if self._kind() == "LinkTarget":
                    self._i += 1
                    return
                self._expect("Str", "LinkTarget")
                if self._kind() == "Space":
                    self._i += 1
                    self._expect("LinkTarget")
            return
        else:
            self._run(_ALPHANUM)
        if self._kind() == "Space":
            self._i += 1
            self._expect("Str")

    # -- 마디와 선 -------------------------------------------------------------------

    def _chain(self) -> None:
        names = self._nodes()
        while self._kind() in _LINKS:
            at, edge = self._i, self._link()
            after = self._nodes()
            self._add_edges(names, after, edge, at)
            names = after

    def _nodes(self) -> list[str]:
        """``A & B`` — ``&`` 앞뒤에는 빈칸이 있어야 한다."""
        names = [self._styled_node()]
        while True:
            if self._kind() == "Space" and self._kind(1) == "ShapeData":
                self._i += 1
            at = self._i
            data = self._shape_data() if self._kind() == "ShapeData" else None
            more = self._ampersand()
            after = self._styled_node() if more else None
            if data is not None:
                self._add_vertex(names[-1], data, at)
            if after is None:
                return names
            names.append(after)

    def _ampersand(self) -> bool:
        if self._kind() != "Space":
            return False
        while self._kind() == "Space":
            self._i += 1
        if self._kind() != "Amp":
            return False
        self._i += 1
        self._expect("Space")
        while self._kind() == "Space":
            self._i += 1
        return True

    def _styled_node(self) -> str:
        at = self._i
        name = self._run(_ID)
        shaped = self._shape()
        self._add_vertex(name, at=at)
        if shaped and name not in self._shaped:
            self._shaped[name] = self._at(at)
        if self._kind() == "StyleSeparator":
            self._i += 1
            self._run(_ID)
        return name

    def _shape(self) -> bool:
        kind = self._kind()
        if kind in _SIMPLE_SHAPES:
            closer, sign = _SIMPLE_SHAPES[kind]
            self._open("node label", sign)
            self._label(_TEXT_PART, "Text")
            self._close(closer)
        elif kind in ("PS", "DiamondStart"):
            closer, sign = ("PE", "`)`") if kind == "PS" else ("DiamondStop", "`}`")
            self._open("node label", sign)
            doubled = self._kind() == kind
            if doubled:
                self._open("node label", sign)
            self._label(_TEXT_PART, "Text")
            self._close(closer)
            if doubled:
                self._close(closer)
        elif kind == "VertexWithPropsStart":
            self._open("node label", "`]`")
            self._expect("NodeString")
            self._expect("Colon")
            self._expect("NodeString")
            self._expect("Pipe")
            self._label(_TEXT_PART, "Text")
            self._close("SQE")
        elif kind in ("TrapStart", "InvTrapStart"):
            ends = ["TrapEnd", "InvTrapEnd"]
            self._open("node label", "`\\]` or `/]`")
            self._label(_TEXT_PART, "Text")
            if self._kind() not in ends:
                self._fail([*ends, "Text"])
            self._i += 1
            self._opens.pop()
        else:
            return False
        return True

    def _link(self) -> str:
        """선 하나 — 그 이름(``e1@``)을 돌려준다."""
        name = self._next() if self._kind() == "LinkId" else ""
        if self._kind() == "Link":
            self._i += 1
            if self._kind() == "Pipe":
                self._open("edge label", "`|`")
                self._label(_TEXT_PART, "Text")
                self._close("Pipe")
                if self._kind() == "Space":
                    self._i += 1
        elif self._kind() == "StartLink":
            self._open("edge label", "an arrow such as `-->`")
            self._label(_EDGE_PART, "EdgeText")
            self._expect("Link", "EdgeText")
            self._opens.pop()
        else:
            self._fail(["Link", "StartLink"])
        return name.replace("@", "", 1)

    def _add_edges(
        self, starts: list[str], ends: list[str], name: str, at: int
    ) -> None:
        if self.edges + len(starts) * len(ends) > MAX_EDGES:
            self._stop(f"the diagram has more than {MAX_EDGES} links, the limit", at)
        for start in starts:
            for end in ends:
                mine = start == starts[-1] and end == ends[0]
                count = self._pairs.get((start, end), 0)
                self._pairs[start, end] = count + 1
                self.edges += 1
                if mine and name and not self._is_edge(name):
                    self._named_edges = True
                    self._edge_ids.add(name)
                else:
                    number = count + 1 if count else 0
                    self._edge_ids.add(f"L_{start}_{end}_{number}")

    def _is_edge(self, name: str) -> bool:
        return (self._named_edges or name.startswith("L_")) and name in self._edge_ids

    def _add_vertex(
        self, name: str, data: dict[str, Any] | None = None, at: int | None = None
    ) -> None:
        """마디를 둔다 — 자료는 subgraph 와 선에도 붙을 수 있고, 그때 모양은 보지 않는다."""
        if not name.strip(SPACES):
            return
        if (data is not None and name in self._subgraphs) or self._is_edge(name):
            return
        if data and data.get("view") == "collapsed":
            self._folded.add(name)
        if name not in self._vertices and len(self._vertices) >= MAX_NODES:
            self._stop(f"the diagram has more than {MAX_NODES} nodes, the limit", at)
        self._vertices.add(name)
        shape = data.get("shape") if data else None
        if shape in (None, False, "", 0) or (
            isinstance(shape, float) and math.isnan(shape)
        ):
            return
        if not isinstance(shape, str) or shape not in _SHAPES.split():
            self._stop(f"there is no shape named `{shape}`", at)

    def _shape_data(self) -> dict[str, Any] | None:
        """``@{ … }`` 의 값 — 이름과 값의 모음이 아니면 없는 것과 같다."""
        opener, built, quoted = self._i, "", False
        last = opener
        while True:
            self._i += 1
            while self._kind() == "ShapeData":
                token = self._tokens[self._i]
                raw = self._next()
                if raw == '"' and token.end == token.start + 1:
                    quoted = not quoted
                    built += raw
                else:
                    built += _BREAK_IN_STRING.sub("<br/>", raw) if quoted else raw
            if self._kind() != "ShapeDataEnd":
                self._opens.append((last, "shape data", "`}`"))
                self._fail(["ShapeDataEnd"])
            close = self._at(self._i)
            self._i += 1
            if self._kind() != "ShapeData":
                break
            last = self._i
        value = self._yaml(built, opener, close)
        return value if isinstance(value, dict) else None

    def _yaml(self, built: str, token: int, close: int) -> Any:
        text, opener = self._source.text, self._at(token)
        inside = self._end(token)
        if text[inside:close] == built and "#" not in built:
            if "\n" in built:
                return small_yaml.read(text, inside, close)
            return small_yaml.read(text, opener + 1, close + 1)
        try:
            return small_yaml.read(
                built + "\n" if "\n" in built else f"{{\n{built}\n}}"
            )
        except Unreadable as e:
            raise Unreadable(e.message, opener) from None

    # -- subgraph 와 끼운 그림 ---------------------------------------------------------

    def _subgraph(self) -> None:
        opener, name = self._i, None
        self._i += 1
        if self._kind() not in _LINE_END:
            self._expect("Space", *_LINE_END)
            name = self._label(_NO_TAGS, "NodeString")
            if self._kind() == "SQS":
                self._open("subgraph title", "`]`")
                self._label(_TEXT_PART, "Text")
                self._close("SQE")
            elif any(c in SPACE for c in name):
                name = None
            if self._kind() not in _LINE_END:
                self._fail([*_LINE_END, "SQS"])
        self._i += 1
        self._frames.append((opener, name))
        if len(self._frames) > MAX_DEPTH:
            self._stop(f"subgraphs are nested more than {MAX_DEPTH} deep", opener)

    def _close_subgraph(self) -> None:
        _, name = self._frames.pop()
        self._subgraphs.add(
            f"subGraph{self._closed}" if name is None else name.strip(SPACES)
        )
        self._closed += 1

    def _embed(self) -> None:
        opener = self._i
        self._i += 1
        self._expect("Space")
        named = self._i
        name = self._run(_ID)
        if self._kind() == "SQS":
            self._open("block title", "`]`")
            self._label(_TEXT_PART, "Text")
            self._close("SQE")
        while self._kind() == "Space":
            self._i += 1
        self._expect("EmbedOpen")
        start = self._at(self._i)
        self._expect("EmbedBody")
        if self._kind() != "EmbedEnd":
            self._stop(
                f"the `mermaid {name}` block is never closed: add `}}` on its own line",
                opener,
            )
        end = self._end(self._i - 1)
        self._i += 1
        self._add_vertex(name, at=named)
        if any(b.name == name for b in self.blocks):
            self._stop(f"two `mermaid {name}` blocks have the same id", named)
        self.blocks.append(Block(name, start, self._source.text[start:end]))
