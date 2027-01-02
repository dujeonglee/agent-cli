"""sequenceDiagram 의 토큰 — mermaid 13.0.0 의 `diagram-sequence/src/parser/lexer.ts` 와
`shared/parser/state-helpers` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).
"""

from __future__ import annotations

import re

from agent_cli.mermaid.reader import Token
from agent_cli.mermaid.source import View
from agent_cli.mermaid.text import (
    SPACE,
    char,
    char_end,
    masked_entities,
    pattern,
    run_end,
)

_I = re.IGNORECASE
_LINE_BLANK = SPACE - {"\n"}

#: 낱말: (토큰, 들어갈 상태). 적힌 순서로 본다.
_KEYWORDS = [
    (pattern(rf"{word}(?!\w)", _I), kind, state)
    for word, kind, state in [
        ("box", "Box", "line"),
        ("participant", "Participant", "id"),
        ("actor", "Participant", "id"),
        ("create", "Create", None),
        ("destroy", "Destroy", "id"),
        ("loop", "Loop", "line"),
        ("rect", "Rect", "line"),
        ("opt", "Opt", "line"),
        ("alt", "Alt", "line"),
        ("else", "Else", "line"),
        ("par", "Par", "line"),
        ("par_over", "Par", "line"),
        ("and", "And", "line"),
        ("critical", "Critical", "line"),
        ("option", "Option", "line"),
        ("break", "Break", "line"),
        ("end", "End", None),
        ("left of", "Side", None),
        ("right of", "Side", None),
    ]
]
_KEYWORDS += [
    (pattern(rf"{word}(?=[ \t]+[^\s/\\+()<>:\n,;-])", _I), kind, None)
    for word, kind in [
        ("links", "Links"),
        ("link", "Link"),
        ("properties", "Properties"),
        ("details", "Details"),
    ]
]
_KEYWORDS += [
    (pattern(rf"{word}(?!\w)", _I), kind, state)
    for word, kind, state in [
        ("over", "Over", None),
        ("note", "Note", None),
        ("activate", "Activate", "id"),
        ("deactivate", "Deactivate", "id"),
    ]
]
#: 제목과 접근성 글 다음에 보는 낱말.
_LATE_KEYWORDS = [
    (pattern(rf"{word}(?!\w)", _I), kind, None)
    for word, kind in [
        ("sequencediagram", "Header"),
        ("autonumber", "Autonumber"),
        ("off", "Off"),
    ]
]
_ARROW = pattern(
    "|".join(
        [
            *("->>", "<<->>", "-->>", "<<-->>", "->", "-->", "-x", "--x", r"-\)"),
            *(r"--\)", r"--\|\\", r"--\|/", r"--\\\\", "--//", r"/\|--", r"\\\|--"),
            *("//--", r"\\\\--", r"-\|\\", r"-\|/", r"-\\\\", "-//", r"/\|-"),
            *(r"\\\|-", "//-", r"\\\\-"),
        ]
    ),
    _I,
)
#: 이름을 끊는 화살표의 앞부분.
_ARROW_START = pattern(r"-[x)\\/-]|-\|[\\/]|/\|-|\\\|-|//-|\\\\-|\(\)", _I)
_COMMENT = pattern(r"#[^\n]*|%(?!\{)[^\n]*|[^}]%%[^\n]*")
_NUMBER = pattern(r"(?:[0-9]+(?:\.[0-9]{1,2})?|\.[0-9]{1,2})(?=[ \n])")
_TITLE = pattern(r"title:?(?=\s)", _I)
_ACC = pattern(r"acc(title|descr)\s*:\s*", _I)
_ACC_LINES = pattern(r"accdescr\s*\{\s*", _I)
_NAME_FIRST = pattern(r"[^/\\+()<>:\n,;-]+")
_NAME_REST = pattern(r"-*[^+<>:\n,;-]+")
_LINE = pattern(r"[^#\n;]*")
_REST = pattern(r"[^\n]*")
_ID_WORD = pattern(r"[^\s<>:\n,;@]+(?:(?=\s*@\{)|(?=\s+as\s))", _I)
_DATA_NEXT = pattern(r"\s*@\{")
_ID = pattern(r"[^<>:\n,;@]*")
_AS_NEXT = pattern(r"\s+as\s", _I)
_AS = pattern(r"as(?!\w)", _I)
#: 글이 그 상태로 끝나면 빈 토큰이 하나 나온다.
_AT_END = {
    "initial": "Eof",
    "alias": "AliasEnd",
    "line": "RestOfLine",
    "acc_value": "AccValue",
    "acc_lines": "AccLines",
}


class SequenceLexer:
    """주석과 ``accDescr { }`` 의 괄호는 토큰으로 내지 않는다 — 문법이 보지 않는다."""

    def __init__(self, view: View, start: int) -> None:
        self._view = view
        self._end = len(view.text)
        self._text = masked_entities(view.text.replace("\r", "\n")) + "\n"
        self._at = run_end(view.text, view.index(start), SPACE)
        self._state = "initial"
        self._stack: list[str] = []
        self._tokens: list[Token] = []

    def run(self) -> list[Token]:
        states = {
            "initial": self._initial,
            "id": self._id,
            "alias": self._alias,
            "line": self._line,
            "data": self._data,
            "acc_value": self._acc_value,
            "acc_lines": self._acc_lines,
            "arrow_end": self._arrow_end,
        }
        while self._at < len(self._text):
            c = self._text[self._at]
            if not states[self._state](c):
                at = self._at
                self._emit("Error", at if c == "\n" else char_end(self._text, at))
                self._stack.clear()
                self._state = "initial"
        if self._state in _AT_END:
            self._emit(_AT_END[self._state], self._at)
        self._emit("EOF", self._at)
        return self._tokens

    def _emit(self, kind: str, end: int) -> bool:
        start = min(self._at, self._end)
        self._tokens.append(Token(kind, start, max(start, min(end, self._end))))
        self._at = end
        return True

    def _trimmed(self, kind: str, end: int) -> bool:
        """뒤의 빈칸을 뺀 토큰 — 읽기는 ``end`` 에서 잇는다."""
        last = end
        while last > self._at and self._text[last - 1] in SPACE:
            last -= 1
        self._emit(kind, last)
        self._at = end
        return True

    def _push(self, state: str) -> None:
        self._stack.append(self._state)
        self._state = state

    def _pop(self) -> None:
        self._state = self._stack.pop() if self._stack else "initial"

    def _match(self, wanted: re.Pattern[str], at: int | None = None) -> int:
        m = wanted.match(self._text, self._at if at is None else at)
        return m.end() if m else -1

    def _skip(self, chars: frozenset[str]) -> bool:
        self._at = run_end(self._text, self._at, chars)
        return True

    def _skip_line(self) -> bool:
        self._at = self._match(_REST)
        return True

    # -- 본문 -----------------------------------------------------------------------

    def _initial(self, c: str) -> bool:
        if c == "\n":
            return self._emit("Newline", run_end(self._text, self._at, frozenset("\n")))
        if c in SPACE:
            return self._skip(SPACE)
        if (end := self._match(_COMMENT)) >= 0:
            self._at = end
            return True
        if (end := self._match(_NUMBER)) >= 0:
            return self._emit("Num", end)
        return (
            self._keyword(_KEYWORDS)
            or self._title()
            or self._acc()
            or self._keyword(_LATE_KEYWORDS)
            or (c == "," and self._emit("Comma", self._at + 1))
            or (c == ";" and self._emit("Semi", self._at + 1))
            or self._name()
            or self._arrow()
            or self._sign(c)
        )

    def _keyword(self, words: list[tuple[re.Pattern[str], str, str | None]]) -> bool:
        for wanted, kind, state in words:
            if (end := self._match(wanted)) >= 0:
                if state:
                    self._push(state)
                return self._emit(kind, end)
        return False

    def _title(self) -> bool:
        space = self._match(_TITLE)
        if space < 0:
            return False
        after = space + (2 if char(self._view.text, space) == "\r" else 1)
        end = self._match(_LINE, after)
        return end > after and self._emit("Title", end)

    def _acc(self) -> bool:
        if (end := self._match(_ACC)) >= 0:
            self._push("acc_value")
            return self._emit("Acc", end)
        if (end := self._match(_ACC_LINES)) >= 0:
            self._push("acc_lines")
            self._at = end
            return True
        return False

    def _name(self) -> bool:
        end = self._match(_NAME_FIRST)
        if end < 0:
            return False
        while self._match(_ARROW_START, end) < 0:
            more = self._match(_NAME_REST, end)
            if more < 0:
                break
            end = more
        return self._trimmed("Name", min(end, len(self._text)))

    def _arrow(self) -> bool:
        end = self._match(_ARROW)
        if end < 0:
            return False
        self._push("arrow_end")
        return self._emit("Arrow", end)

    def _sign(self, c: str) -> bool:
        if c == ":":
            return self._emit("Text", self._match(_LINE, self._at + 1))
        if c in "+-":
            return self._emit("Sign", self._at + 1)
        if self._text.startswith("()", self._at):
            return self._emit("Parens", self._at + 2)
        return self._emit("Invalid", self._at + 1)

    def _arrow_end(self, c: str) -> bool:
        """화살표 바로 뒤의 ``+``·``-`` 는 활성 표시다 — 다른 화살표의 시작이 아니다."""
        if c in _LINE_BLANK:
            return self._skip(SPACE)
        self._pop()
        return c not in "+-" or self._emit("Sign", self._at + 1)

    # -- 이름과 줄 -------------------------------------------------------------------

    def _blank_or_comment(self, c: str) -> bool:
        if c in _LINE_BLANK:
            return self._skip(_LINE_BLANK)
        return c == "#" and self._skip_line()

    def _id(self, c: str) -> bool:
        if self._blank_or_comment(c):
            return True
        text, at = self._text, self._at
        if text.startswith("@{", at):
            self._push("data")
            return self._emit("DataStart", at + 2)
        if (end := self._match(_ID_WORD)) >= 0:
            if self._match(_DATA_NEXT, end) < 0:
                self._push("alias")
            return self._emit("Name", end)
        end = self._match(_ID)
        stop = char(text, end)
        if end > at:
            name = end if stop in ("\n", ";", "") else text.rfind("#", at + 1, end)
            if name >= 0:
                self._pop()
                return self._trimmed("Name", name)
        if stop == "<":
            self._pop()
            return self._emit("Invalid", self._match(_REST, end))
        if c == "\n":
            return False
        self._pop()
        return self._trimmed("Invalid", self._match(_REST))

    def _alias(self, c: str) -> bool:
        if self._blank_or_comment(c):
            return True
        self._pop()
        self._pop()
        if (end := self._match(_AS)) >= 0:
            self._push("line")
            return self._emit("As", end)
        return self._emit("AliasEnd", self._at)

    def _line(self, c: str) -> bool:
        if self._blank_or_comment(c):
            return True
        self._pop()
        return self._emit("RestOfLine", self._match(_LINE))

    def _data(self, c: str) -> bool:
        if c != "}":
            return self._emit("Data", self._close_brace())
        self._emit("DataEnd", self._at + 1)
        self._pop()
        if self._match(_AS_NEXT) >= 0:
            self._push("alias")
        else:
            self._pop()
        return True

    def _acc_value(self, c: str) -> bool:
        self._pop()
        return self._emit("AccValue", self._match(_REST))

    def _acc_lines(self, c: str) -> bool:
        if c != "}":
            return self._emit("AccLines", self._close_brace())
        self._pop()
        self._at += 1
        return True

    def _close_brace(self) -> int:
        found = self._text.find("}", self._at)
        return len(self._text) if found < 0 else found
