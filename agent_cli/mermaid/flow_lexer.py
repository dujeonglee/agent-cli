"""flowchart 의 토큰 — mermaid 13.0.0 의 `diagram-flowchart/src/parser/lexer.ts` 와
`shared/parser/flow` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).
"""

from __future__ import annotations

import re

from agent_cli.mermaid.reader import Token, brace_at_end, closing_line
from agent_cli.mermaid.source import View
from agent_cli.mermaid.text import (
    BLANK,
    BREAK,
    DIGIT,
    SPACE,
    WORD,
    char,
    char_end,
    pattern,
    run_end,
)

#: jison 의 글자 표(36진수, 앞 범위의 끝에서 잰 거리와 길이). 지금의 유니코드와 달라 그대로 둔다.
_LETTERS = (
    "4q 0 b 0 5 0 6 m 2 u 2 cp 5 b f 4 8 0 2 0 3m 4 2 1 3 3 9 0 2 2 2 0 2 j 2 2a 2 3u "
    "9 4d a 11 3 0 8 12 21 q 6 2 1a 16 10 1 2 2q 2 0 g 1 8 1 b 2 3 0 h 0 2 t u 2g c 0 "
    "p w a 1 5 0 6 l 5 0 a 0 4 0 o o 20 0 2 a 2g 1h 4 0 j 0 8 9 g 6 2 6 6 7 3 1 3 l 2 "
    "6 2 0 4 3 4 0 h 0 e 1 2 2 f 1 k 5 5 1 3 l 2 6 2 1 2 1 2 1 w 3 2 0 k 2 h 8 2 2 2 "
    "l 2 6 2 1 2 4 4 0 j 0 g 1 10 7 3 1 3 l 2 6 2 1 2 4 4 0 v 1 2 2 g 0 i 0 2 5 4 2 2 "
    "3 4 1 2 0 2 1 4 1 4 2 4 b n 0 1h 7 2 2 2 m 2 9 2 4 4 0 r 1 7 1 10 7 2 2 2 m 2 9 "
    "2 4 4 0 x 0 2 1 g 1 j 7 2 2 2 14 3 0 h 0 i 1 p 5 6 h 4 n 2 8 2 0 3 6 1n 1b 2 1 d "
    "6 1n 1 2 0 3 1 2 0 3 0 7 3 2 6 2 2 2 0 2 0 3 1 2 3 2 1 a 0 3 4 2 0 m 3 x 0 1s 7 "
    "2 z s 4 38 16 l 0 h 5 5 3 4 0 4 1 8 2 5 c d 0 i 11 2 0 6 0 3 16 2 98 2 3 3 6 2 0 "
    "2 3 3 14 2 3 3 w 2 3 3 6 2 0 2 3 3 e 2 1k 2 3 3 1u 12 f h 2c d h7 3 g 2 p 6 22 m "
    "c 2 3 f h f h f c 2 2 g 1f 10 0 5 0 1w 2f 9 14 2 0 6 1x b s 1g t 3 4 c 17 m 6 1l "
    "m a 1g 2b 0 2m 1a i 6 1k t e 1 b 17 r z 16 2 b z 30 3 2 3 4 1 a 5b 1t 7p 3 5 3 "
    "11 3 5 3 7 2 0 2 0 2 0 2 u 3 1g 2 6 2 0 4 2 2 6 4 3 3 5 5 c 6 2 2 6 39 0 e 0 h c "
    "2u 0 5 0 3 9 2 0 4 4 7 0 2 0 2 0 2 3 2 a 3 3 6 4 5 0 1h 1 22k 1a 2 1a 2 3o 7 3 4 "
    "1 d 11 2 0 6 0 3 1j 8 0 h m a 6 2 6 2 6 2 6 2 6 2 6 2 6 2 6 29 0 d2 1 17 4 6 1 5 "
    "2d 7 2 2 2h 2 3 6 14 4 2l i q 1i f e9 52t 23 g5o 1g wc 1w 19 3 7g 4 f b 1 l 1a h "
    "o 9 1x 1e 8 3 2u 3 3 2 3 d a 26 9 2 2 2 3 2 m u 1f f 1d 1r 5 4 0 f r b m q s 8 "
    "1a t 0 1d 14 o 2 2 7 l m 4 0 6 1b 2 0 4 1 3 4 3 0 2 0 p 2 3 a 8 2 d 5 3 5 3 5 a "
    "6 2 6 42 y u 8mb d m 5 1c 6it a5 3 2x 13 6 d 4 6 0 2 9 2 c 2 4 2 0 2 1 2 1 2 2z "
    "y a2 j 1r 3 1h 15 b 39 4 2 3q 11 p 7 p c 2g 4 5 3 5 3 5 3 2 "
)


def _letter_ranges() -> list[tuple[int, int]]:
    numbers = [int(n, 36) for n in _LETTERS.split()]
    out, at = [], 0
    for gap, length in zip(numbers[::2], numbers[1::2]):
        start = at + gap
        at = start + length
        out.append((start, at))
    return out


_LETTER = re.compile(
    "[" + "".join(f"\\u{a:04x}-\\u{b:04x}" for a, b in _letter_ranges()) + "]"
)
_NODE = WORD | frozenset("!\"#$%&'*+.`?\\/")
_TEXT_STOP = frozenset("[](){}|")
_ELLIPSE_STOP = frozenset("()[]{}")
_TRAP_STOP = frozenset("\\[](){}/")
_PUNCTUATION = frozenset("0123456789#:&;,*^xo.<-=~[(|{>\\v")
#: 이 글자로 시작하는 예약어 — 적힌 순서로 본다.
_KEYWORDS = [
    ("style", "Style"),
    ("swimlane-beta", "Graph"),
    ("subgraph", "Subgraph"),
    ("default", "Default"),
    ("linkStyle", "LinkStyle"),
    ("interpolate", "Interpolate"),
    ("flowchart-elk", "Graph"),
    ("flowchart", "Graph"),
    ("graph", "Graph"),
    ("end", "End"),
]
_KEYWORD_START = frozenset('a@c"h_') | {word[0] for word, _ in _KEYWORDS}
_LINK_TARGETS = ("_self", "_blank", "_parent", "_top")
_SINGLE = {
    ":": "Colon",
    "&": "Amp",
    ";": "Semi",
    ",": "Comma",
    "*": "Mult",
    "^": "Up",
}

_ACC_TITLE = pattern(r"accTitle\s*:\s*")
_ACC_DESCR = pattern(r"accDescr\s*:\s*")
_ACC_DESCR_LINES = pattern(r"accDescr\s*\{\s*")
_CALL = pattern(r"call\s+")
_CLICK = pattern(r"click\s+")
_DIR = pattern(r"\s*(?:(?:LR|RL|TB|BT|TD|BR)\b|[<>^]|v\b)")
_DIRECTIONS = [
    pattern(rf".*direction\s+{way}[^\n\r]*") for way in ("TB", "BT", "RL", "LR", "TD")
]
_BREAK = re.compile("[\n\r\u2028\u2029]")
_NO_ARGS = pattern(r"\(\s*\)")
_ENTITY = pattern(r"#\w+;")
_SWIMLANE = pattern(r"swimlane(?=[\s;<>^]|\Z)")
_LINK = pattern(r"\s*[xo<]?--+[-xo>]\s*")
_THICK_LINK = pattern(r"\s*[xo<]?==+[=xo>]\s*")
_THICK_START = pattern(r"\s*[xo<]?==\s*")
_DOTTED_LINK = pattern(r"\s*[xo<]?-?\.+-[xo>]?\s*")
_DOTTED_START = pattern(r"\s*[xo<]?-\.\s*")
_INVISIBLE_LINK = pattern(r"\s*~~~+\s*")
#: 선 위의 글을 닫는 것 — (닫는 선, 그 선의 글자).
_EDGE_TEXT = {
    "edgeText": (_LINK, "-"),
    "thickEdgeText": (_THICK_LINK, "="),
    "dottedEdgeText": (_DOTTED_LINK, ".-"),
}
#: 글이 그 상태로 끝나면 빈 토큰이 하나 나온다.
_AT_END = {
    "acc_title": "AccTitleValue",
    "acc_descr": "AccDescrValue",
    "acc_descr_multiline": "AccDescrMultilineValue",
    "click": "Click",
    "callbackname": "CallbackName",
    "callbackargs": "CallbackArgs",
}


class FlowLexer:
    def __init__(self, view: View, start: int) -> None:
        self._view = view
        self._end = len(view.text)
        self._text = view.text + "\n"
        self._from = self._at = run_end(view.text, view.index(start), SPACE)
        self._state = "INITIAL"
        self._stack: list[str] = []
        self._tokens: list[Token] = []
        self._header_seen = False
        #: 끼운 그림을 여는 줄의 ``{``.
        self._brace = -1
        #: 이 자리까지는 ``direction …`` 이 없다.
        self._no_direction = 0
        self._run_end = 0
        self._run_at = -1

    def run(self) -> list[Token]:
        states = {
            "INITIAL": self._initial,
            "string": self._string,
            "md_string": self._markdown,
            "acc_title": self._acc_value,
            "acc_descr": self._acc_value,
            "acc_descr_multiline": self._acc_lines,
            "dir": self._dir,
            "text": self._label,
            "ellipseText": self._ellipse,
            "trapText": self._trapezoid,
            "edgeText": self._edge_text,
            "thickEdgeText": self._edge_text,
            "dottedEdgeText": self._edge_text,
            "click": self._click,
            "callbackname": self._callback_name,
            "callbackargs": self._callback_args,
            "shapeData": self._shape_data,
            "shapeDataStr": self._shape_data_string,
        }
        while self._at < len(self._text):
            at = self._at
            if not states[self._state](self._text[at]) or self._at == at:
                self._emit("Error", char_end(self._text, self._at))
                self._stack.clear()
                self._state = "INITIAL"
        if self._state in _AT_END:
            self._emit(_AT_END[self._state], self._at)
        if self._state == "INITIAL":
            self._emit("Eof", self._at)
        self._emit("EOF", self._at)
        return self._tokens

    # -- 토큰과 상태 -----------------------------------------------------------------

    def _emit(self, kind: str, end: int) -> bool:
        """지금 자리부터 ``end`` 까지를 토큰으로 — 덧붙인 줄바꿈은 빼고 적는다."""
        start = min(self._at, self._end)
        self._tokens.append(Token(kind, start, max(start, min(end, self._end))))
        self._at = end
        return True

    def _take(self, kind: str, length: int) -> bool:
        return self._emit(kind, self._at + length)

    def _push(self, state: str) -> None:
        self._stack.append(self._state)
        self._state = state

    def _pop(self) -> None:
        self._state = self._stack.pop() if self._stack else "INITIAL"

    def _open(self, state: str, kind: str, length: int) -> bool:
        self._push(state)
        return self._take(kind, length)

    def _close(self, kind: str, length: int) -> bool:
        self._pop()
        return self._take(kind, length)

    def _match(self, wanted: re.Pattern[str], at: int | None = None) -> int:
        m = wanted.match(self._text, self._at if at is None else at)
        return m.end() if m else -1

    def _next(self, ahead: int = 1) -> str:
        return char(self._text, self._at + ahead)

    def _quote_at(self, at: int) -> bool:
        return char(self._text, at) == '"' and at not in self._view.quotes

    def _find_quote(self, at: int) -> int:
        while at < len(self._text) and not self._quote_at(at):
            at += 1
        return at

    def _find(self, wanted: str) -> int:
        found = self._text.find(wanted, self._at)
        return len(self._text) if found < 0 else found

    def _word(self, word: str) -> bool:
        return (
            self._text.startswith(word, self._at) and self._next(len(word)) not in WORD
        )

    def _quote(self) -> bool:
        markdown = self._next() == "`"
        self._push("md_string" if markdown else "string")
        self._at += 2 if markdown else 1
        return True

    # -- 본문 -----------------------------------------------------------------------

    def _initial(self, c: str) -> bool:
        if self._brace >= 0 and self._at >= self._brace:
            if self._at == self._brace:
                return self._embed_body()
            self._brace = -1
        if not self._header_seen and self._match(_SWIMLANE) >= 0:
            return self._graph(8)
        if c == "m" and self._embed():
            return True
        return (
            (c in _KEYWORD_START and self._keyword(c))
            or self._direction()
            or self._link_id(c)
            or (c in _PUNCTUATION and self._punctuation(c))
            or (c in SPACE and self._space(c))
            or self._node(c)
        )

    def _embed(self) -> bool:
        text, before = self._text, self._at - 1
        while before >= self._from and text[before] in BLANK:
            before -= 1
        if before >= self._from and text[before] not in "\n\r;":
            return False
        end = self._at
        while text[end] not in BREAK:
            end += 1
        brace = brace_at_end(text, self._at, end)
        if brace < 0:
            return False
        self._brace = brace
        return self._take("Embed", 7)

    def _embed_body(self) -> bool:
        text, end = self._text, self._end
        self._brace = -1
        self._take("EmbedOpen", 1)
        body = self._at
        while body < end and text[body] not in BREAK:
            body += 1
        if text.startswith("\r\n", body):
            body += 1
        self._at = min(body + 1, end)
        line = closing_line(text, self._at, end)
        self._emit("EmbedBody", end if line < 0 else line)
        if line >= 0:
            self._at = run_end(text, line, BLANK)
            self._take("EmbedEnd", 1)
        return True

    def _keyword(self, c: str) -> bool:
        if c == "@":
            return self._next() == "{" and self._open("shapeData", "ShapeData", 2)
        if c == '"':
            return self._quote_at(self._at) and self._quote()
        if c == "h":
            space = self._next(4)
            if not self._text.startswith("href", self._at) or space not in SPACE:
                return False
            broken = self._text.startswith("\r\n", self._at + 4)
            return self._take("Href", 6 if broken else 5)
        if c == "_":
            return any(
                self._word(t) and self._take("LinkTarget", len(t))
                for t in _LINK_TARGETS
            )
        if c == "a":
            return self._acc()
        if c == "c":
            return self._class_or_click()
        for word, kind in _KEYWORDS:
            if self._word(word):
                if kind == "Graph":
                    return self._graph(len(word))
                end = self._at + len(word)
                return self._emit(
                    kind, run_end(self._text, end, SPACE) if kind == "End" else end
                )
        return False

    def _acc(self) -> bool:
        if (end := self._match(_ACC_TITLE)) >= 0:
            self._push("acc_title")
            return self._emit("AccTitle", end)
        if (end := self._match(_ACC_DESCR)) >= 0:
            self._push("acc_descr")
            return self._emit("AccDescr", end)
        if (end := self._match(_ACC_DESCR_LINES)) >= 0:
            self._push("acc_descr_multiline")
            self._at = end
            return True
        return False

    def _class_or_click(self) -> bool:
        if (end := self._match(_CALL)) >= 0:
            self._push("callbackname")
            self._at = end
            return True
        if self._word("classDef"):
            return self._take("ClassDef", 8)
        if self._word("class"):
            return self._take("Class", 5)
        if (end := self._match(_CLICK)) >= 0:
            self._push("click")
            self._at = end
            return True
        return False

    def _graph(self, length: int) -> bool:
        if not self._header_seen:
            self._header_seen = True
            self._push("dir")
        return self._take("Graph", length)

    def _direction(self) -> bool:
        """``direction TB`` 가 든 줄은 앞의 글까지 통째로 방향이다."""
        if self._at < self._no_direction:
            return False
        line = _BREAK.search(self._text, self._at).start()
        if self._text.find("direction", self._at, line) >= 0:
            for wanted in _DIRECTIONS:
                if (end := self._match(wanted)) >= 0:
                    return self._emit("Direction", end)
        self._no_direction = line
        return False

    def _run_break(self, at: int) -> bool:
        c = self._text[at]
        return c in _TEXT_STOP or c in SPACE or self._quote_at(at)

    def _link_id(self, c: str) -> bool:
        """``e1@-->`` 의 ``e1@`` — 한 덩어리의 마지막 ``@`` 까지다."""
        if self._run_break(self._at):
            return False
        if self._at >= self._run_end:
            end = self._at
            while end < len(self._text) and not self._run_break(end):
                end += 1
            self._run_end = end
            self._run_at = self._last_at(self._at, end)
        return self._run_at > self._at and self._emit("LinkId", self._run_at + 1)

    def _last_at(self, start: int, end: int) -> int:
        for at in range(min(end, len(self._text) - 1) - 1, start - 1, -1):
            if (
                self._text[at] == "@"
                and self._text[at + 1] != "{"
                and not self._quote_at(at + 1)
            ):
                return at
        return -1

    def _punctuation(self, c: str) -> bool:
        if c in DIGIT:
            return self._emit("Num", run_end(self._text, self._at, DIGIT))
        if c == "#":
            return self._match(_ENTITY) < 0 and self._take("Brkt", 1)
        if c == ":" and self._text.startswith(":::", self._at):
            return self._take("StyleSeparator", 3)
        if c in _SINGLE:
            return self._take(_SINGLE[c], 1)
        if c in "xo.":
            return self._link(c) or self._node_string()
        if c == "<":
            return self._link(c) or self._take("TagStart", 1)
        if c == "-":
            return self._link(c) or self._node_string() or self._take("Minus", 1)
        if c in "=~":
            return self._link(c)
        if c == "[" and self._next() == "|":
            return self._take("VertexWithPropsStart", 2)
        if c == ">":
            return self._open("text", "TagEnd", 1)
        if c == "\\":
            return self._take("Sep", 2) if self._next() == "|" else self._node_string()
        if c == "v":
            return (
                self._node_string() if self._next() in WORD else self._take("Down", 1)
            )
        return self._opener(c)

    def _opener(self, c: str) -> bool:
        after = self._next()
        if c == "(":
            if after == "-":
                return self._open("ellipseText", "EllipseStart", 2)
            if after == "[":
                return self._open("text", "StadiumStart", 2)
            if after == "(" and self._next(2) == "(":
                return self._open("text", "DoubleCircleStart", 3)
            return self._open("text", "PS", 1)
        if c == "[":
            if after == "[":
                return self._open("text", "SubroutineStart", 2)
            if after == "(":
                return self._open("text", "CylinderStart", 2)
            if after == "/":
                return self._open("trapText", "TrapStart", 2)
            if after == "\\":
                return self._open("trapText", "InvTrapStart", 2)
            return self._open("text", "SQS", 1)
        if c == "|":
            return self._open("text", "Pipe", 1)
        if c == "{":
            return self._open("text", "DiamondStart", 1)
        return False

    def _node(self, c: str) -> bool:
        if c < "\x80":
            return self._node_string()
        return bool(_LETTER.match(c)) and self._take("UnicodeText", 1)

    def _node_string(self) -> bool:
        text, at = self._text, self._at
        while at < len(text):
            c = text[at]
            if c == "#" and self._match(_ENTITY, at) >= 0:
                break
            dash = c == "-" and at + 1 < len(text) and text[at + 1] not in ">-."
            if c not in _NODE and not dash:
                break
            at += 1
        return at > self._at and self._emit("NodeString", at)

    # -- 선 ------------------------------------------------------------------------

    def _space(self, c: str) -> bool:
        text, at = self._text, self._at
        if char(text, at - 1) == "}" and at > self._from:
            end = run_end(text, at, SPACE)
            last = max(text.rfind("\n", at, end), text.rfind("\r", at, end))
            if last > at:
                if text[last - 1 : last + 1] == "\r\n":
                    last -= 1
                self._at = last
                c = text[last]
        if self._link(c):
            return True
        end = run_end(text, self._at, BREAK)
        if end > self._at:
            return self._emit("Newline", end)
        return self._emit("Space", run_end(text, self._at + 1, SPACE - BREAK))

    def _link(self, c: str) -> bool:
        text, at = self._text, self._at
        line = run_end(text, at, SPACE)
        first = text[line] if line < len(text) else ""
        if first and first in "xo<":
            line += 1
        stroke = char(text, line)
        if stroke == "-":
            return self._dash_link(line)
        if stroke == "=":
            if (end := self._match(_THICK_LINK)) >= 0:
                return self._emit("Link", end)
            if (end := self._match(_THICK_START)) >= 0:
                return self._start_link("thickEdgeText", end)
        elif stroke == "." and (end := self._match(_DOTTED_LINK)) >= 0:
            return self._emit("Link", end)
        return first == "~" and c not in "-=." and self._invisible()

    def _dash_link(self, line: int) -> bool:
        text, end = self._text, line
        while char(text, end) == "-":
            end += 1
        length = end - line
        if length >= 2:
            tail = char(text, end)
            if tail and tail in ">xo":
                return self._emit("Link", run_end(text, end + 1, SPACE))
            after = run_end(text, end, SPACE)
            if length >= 3:
                return self._emit("Link", after)
            return self._start_link("edgeText", after)
        if (end := self._match(_DOTTED_LINK)) >= 0:
            return self._emit("Link", end)
        if (end := self._match(_DOTTED_START)) >= 0:
            return self._start_link("dottedEdgeText", end)
        return False

    def _start_link(self, state: str, end: int) -> bool:
        self._push(state)
        return self._emit("StartLink", end)

    def _invisible(self) -> bool:
        end = self._match(_INVISIBLE_LINK)
        return end >= 0 and self._emit("Link", end)

    def _edge_text(self, c: str) -> bool:
        link, strokes = _EDGE_TEXT[self._state]
        at, stroke = self._at, strokes[0]
        if self._quote_at(at):
            return self._quote()
        if self._closes(at, link, strokes):
            self._pop()
            return self._emit("Link", self._match(link, at))
        doubled = stroke != "-"
        if c == stroke and (doubled or self._next() == "-"):
            return False
        at += 1
        while at < len(self._text):
            c = self._text[at]
            if self._quote_at(at):
                break
            if c == stroke:
                if doubled or char(self._text, at + 1) == "-":
                    break
            elif c in "xo<" or c in strokes or c in SPACE:
                if self._closes(at, link, strokes):
                    break
                if c in SPACE:
                    at = run_end(self._text, at, SPACE) - 1
            at += 1
        return self._emit("EdgeText", at)

    def _closes(self, at: int, link: re.Pattern[str], strokes: str) -> bool:
        line = run_end(self._text, at, SPACE)
        if (c := char(self._text, line)) and c in "xo<":
            c = char(self._text, line + 1)
        return c != "" and c in strokes and self._match(link, at) >= 0

    # -- 따옴표와 접근성 글 -----------------------------------------------------------

    def _string(self, c: str) -> bool:
        if not self._quote_at(self._at):
            return self._emit("Str", self._find_quote(self._at))
        if self._next() == "`":
            return self._quote()
        self._pop()
        self._at += 1
        return True

    def _markdown(self, c: str) -> bool:
        if c == "`":
            if not self._quote_at(self._at + 1):
                return False
            self._pop()
            self._at += 2
            return True
        if self._quote_at(self._at):
            return self._quote()
        end = self._at + 1
        while (
            end < len(self._text) and self._text[end] != "`" and not self._quote_at(end)
        ):
            end += 1
        return self._emit("MdStr", end)

    def _acc_value(self, c: str) -> bool:
        kind = _AT_END[self._state]
        end = self._at
        while self._text[end] not in BREAK:
            end += 1
        self._pop()
        return self._emit(kind, end)

    def _acc_lines(self, c: str) -> bool:
        if c != "}":
            return self._emit("AccDescrMultilineValue", self._find("}"))
        self._pop()
        self._at += 1
        return True

    # -- 라벨 -----------------------------------------------------------------------

    def _invisible_in_label(self, c: str) -> bool:
        return (c == "~" or c in SPACE) and self._invisible()

    def _dir(self, c: str) -> bool:
        if self._quote_at(self._at):
            return self._quote()
        text, last = self._text, -1
        for at in range(self._at, run_end(text, self._at, SPACE)):
            if text[at] == "\n" or (text[at] == "\r" and char(text, at + 1) != "\n"):
                last = at
        if last >= 0:
            self._pop()
            return self._emit("NoDir", last + 1)
        if (end := self._match(_DIR)) >= 0:
            self._pop()
            return self._emit("Dir", end)
        return self._invisible_in_label(c) or self._opener(c)

    def _run(self, stops: frozenset[str], quotes: bool) -> bool:
        end = self._at + 1
        while (
            end < len(self._text)
            and self._text[end] not in stops
            and not (quotes and self._quote_at(end))
        ):
            end += 1
        return self._emit("Text", end)

    def _label(self, c: str) -> bool:
        after = self._next()
        if c in "([{":
            return self._opener(c)
        if c == "]":
            kinds = {")": "StadiumEnd", "]": "SubroutineEnd"}
            return (
                self._close(kinds[after], 2)
                if after in kinds
                else self._close("SQE", 1)
            )
        if c == ")":
            if after == "]":
                return self._close("CylinderEnd", 2)
            if after == ")" and self._next(2) == ")":
                return self._close("DoubleCircleEnd", 3)
            return self._close("PE", 1)
        if c == "|":
            return self._close("Pipe", 1)
        if c == "}":
            return self._close("DiamondStop", 1)
        if self._quote_at(self._at):
            return self._quote()
        return self._invisible_in_label(c) or self._run(_TEXT_STOP, True)

    def _ellipse(self, c: str) -> bool:
        if self._quote_at(self._at):
            return self._quote()
        if self._invisible_in_label(c):
            return True
        if c in "-/)" and self._next() == ")":
            return self._close("EllipseEnd", 2)
        if c in "([{":
            return self._opener(c)
        if c in ")]}":
            return False
        text, end = self._text, self._at + 1
        while end < len(text):
            c = text[end]
            if c in _ELLIPSE_STOP or self._quote_at(end):
                break
            if c in "-/" and char(text, end + 1) == ")":
                break
            if c == "~" or c in SPACE:
                if self._match(_INVISIBLE_LINK, end) >= 0:
                    break
                if c in SPACE:
                    end = run_end(text, end, SPACE) - 1
            end += 1
        return self._emit("Text", end)

    def _trapezoid(self, c: str) -> bool:
        if self._quote_at(self._at):
            return self._quote()
        if self._invisible_in_label(c):
            return True
        closes = self._next() == "]"
        if closes and c in "(\\])?=":
            return self._close("TrapEnd", 2)
        if closes and c == "/":
            return self._close("InvTrapEnd", 2)
        if c in "([{":
            return self._opener(c)
        if c in "\\/":
            return self._take("Text", 1)
        if c in "])}":
            return False
        return self._run(_TRAP_STOP, False)

    # -- 누르기와 모양 자료 ------------------------------------------------------------

    def _click(self, c: str) -> bool:
        if self._quote_at(self._at):
            return self._quote()
        if c in SPACE:
            self._pop()
            self._at += 2 if self._text.startswith("\r\n", self._at) else 1
            return True
        end = self._at + 1
        while self._text[end] not in SPACE:
            end += 1
        return self._emit("Click", end)

    def _callback_name(self, c: str) -> bool:
        if c != "(":
            return self._emit("CallbackName", self._find("("))
        self._pop()
        end = self._match(_NO_ARGS)
        if end < 0:
            self._push("callbackargs")
            end = self._at + 1
        self._at = end
        return True

    def _callback_args(self, c: str) -> bool:
        if c != ")":
            return self._emit("CallbackArgs", self._find(")"))
        self._pop()
        self._at += 1
        return True

    def _shape_data(self, c: str) -> bool:
        if self._quote_at(self._at):
            return self._open("shapeDataStr", "ShapeData", 1)
        if c == "}":
            return self._close("ShapeDataEnd", 1)
        if c == "^":
            return False
        end = self._at + 1
        while (
            end < len(self._text)
            and self._text[end] not in "}^"
            and not self._quote_at(end)
        ):
            end += 1
        return self._emit("ShapeData", end)

    def _shape_data_string(self, c: str) -> bool:
        if self._quote_at(self._at):
            return self._close("ShapeData", 1)
        return self._emit("ShapeData", self._find_quote(self._at))
