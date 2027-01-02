"""stateDiagram 의 토큰 — mermaid 13.0.0 의 `diagram-state/src/parser/{lexer,view,terminals}.ts`
에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).
"""

from __future__ import annotations

import re

from agent_cli.mermaid.reader import Token, brace_at_end, closing_line
from agent_cli.mermaid.source import View
from agent_cli.mermaid.text import (
    BLANK,
    DIGIT,
    SPACE,
    WORD,
    char,
    char_end,
    masked_entities,
    pattern,
    run_end,
)

_I = re.IGNORECASE
_LINE_BLANK = SPACE - {"\n"}
_COMMENT = pattern(r"#[^\n]*|%%(?!\{)[^\n]*")
_REST = pattern(r"[^\n]*")
_STRING = pattern(r'"[^"]*"')
#: 그림 맨 위에서만 낱말인 것.
_TOP_WORDS = [
    (pattern(r"click(?!\w)", _I), "Click"),
    (pattern(r"href(?!\w)", _I), "Href"),
    (_STRING, "String"),
    (pattern(r"default(?!\w)", _I), "Default"),
]
_HEADER = pattern(r"stateDiagram(?:-v2)?\s+", _I)
_HIDE = pattern(r"hide empty description(?!\w)", _I)
#: 낱말: (토큰, 들어갈 상태).
_ACC = [
    (pattern(r"scale\s+", _I), "Scale", "scale"),
    (pattern(r"acc(?:Title|Descr)\s*:\s*", _I), "Acc", "AccValue"),
]
_ACC_LINES = pattern(r"accDescr\s*\{\s*", _I)
_STYLES = [
    (pattern(r"classDef\s+", _I), "ClassDef", "classdef"),
    (pattern(r"class\s+", _I), "Class", "class"),
    (pattern(r"style\s+", _I), "Style", "style"),
]
_STATE = pattern(r"state\s+", _I)
_NOTE = pattern(r"note\s+", _I)
_DIRECTION = pattern(r"direction\s+(TB|BT|RL|LR)", _I)
_ID = pattern(r"(?:[^\s:\n{@-]|@(?!\{))+")
_DESCRIPTION = pattern(r"\s*:(?:[^:\n;]|:[^:\n;])+")
_FOLD = pattern(r"@\{[^}\n]*\}?")
_MARKERS = (
    *("<<fork>>", "<<join>>", "<<choice>>"),
    *("[[fork]]", "[[join]]", "[[choice]]"),
)
_AS = pattern(r"\s*as\s+", _I)
_FLOATING_AS = pattern(r"\s*as\s*", _I)
_TWO_WORDS = pattern(r"\w+\s+(?=\w)")
_NAME = pattern(r"[^\s{]+")
_BEFORE_BRACE = pattern(r"[^\n{]*")
_WIDTH_WORD = pattern(r"\s+width(?!\w)", _I)
_DEFAULT = pattern(r"default\s+", _I)
_CLASS_NAME = pattern(r"\w+\s+")
_CLASS_IDS = pattern(r"\w+(?:,\s*\w+)*")
_STYLE_IDS = pattern(r"[\w,]+\s+")
_SIDE = pattern(r"(?:left|right) of(?!\w)", _I)
_NOTE_ID = pattern(r"\s*[^\s:\n-]+")
_NOTE_LINE = pattern(r"\s*:[^:\n;]+")
_DOT_END = re.compile("[\n\r\u2028\u2029]")
#: 줄의 나머지를 읽고 나오는 상태 — 이름이 곧 토큰이다.
_LINE_VALUES = ("AccValue", "Styles", "ClassName")
#: 글이 그 상태로 끝나면 빈 토큰이 하나 나온다.
_AT_END = {
    **{state: state for state in _LINE_VALUES},
    "top": "EndOfInput",
    "state_id": "Id",
    "floating_id": "Id",
    "state_string": "StateText",
    "acc_lines": "AccLines",
    "floating": "NoteText",
}


def state_view(seen: View, start: int) -> View:
    """앞의 빈칸을 떼고 줄바꿈을 ``\\n`` 하나로, 태그 안의 따옴표를 ``'`` 로 바꾼 글."""
    text, out, at = seen.text, "", []
    i = run_end(text, seen.index(start), SPACE)
    while i < len(text):
        c = text[i]
        at.append(seen.at[i])
        if c == "\r":
            c = "\n"
            i += text.startswith("\n", i + 1)
        out += "'" if i in seen.quotes else c
        i += 1
    return View(out, [*at, seen.at[-1]], set(), False)


class StateLexer:
    """문법이 보지 않는 것(주석·``state``·따옴표·``<<fork>>``)은 토큰으로 내지 않는다."""

    def __init__(self, view: View) -> None:
        self._end = len(view.text)
        self._text = masked_entities(view.text) + "\n"
        self._lower = re.sub("[A-Z]+", lambda m: m[0].lower(), self._text)
        self._at = 0
        self._stack = ["top"]
        self._tokens: list[Token] = []
        #: 다음 ``direction …`` 의 자리, 이 자리까지는 ``<<fork>>`` 같은 것이 없다.
        self._direction_at = -1
        self._no_marker = 0
        self._dot_end_at = -1

    def run(self) -> list[Token]:
        states = {
            "top": self._top,
            "struct": self._struct,
            "state": self._state,
            "state_id": self._state_id,
            "state_string": self._state_string,
            "scale": self._scale,
            "acc_lines": self._acc_lines,
            "classdef": self._classdef,
            "class": self._class,
            "style": self._style,
            "note": self._note_side,
            "note_id": self._note_id,
            "note_text": self._note_text,
            "floating": self._floating,
            "floating_id": self._floating_id,
            **dict.fromkeys(_LINE_VALUES, self._line_value),
        }
        while self._at < len(self._text):
            state = self._stack[-1]
            if states[state](self._text[self._at]):
                continue
            if state in ("top", "struct", "state"):
                self._emit("Error", char_end(self._text, self._at))
            else:
                self._emit("Error", self._at)
                self._pop()
        if self._stack[-1] in _AT_END:
            self._emit(_AT_END[self._stack[-1]], self._at)
        self._emit("EOF", self._at)
        return self._tokens

    def _emit(self, kind: str, end: int) -> bool:
        start = min(self._at, self._end)
        self._tokens.append(Token(kind, start, max(start, min(end, self._end))))
        self._at = end
        return True

    def _skip_to(self, end: int) -> bool:
        self._at = end
        return True

    def _pop(self) -> None:
        if len(self._stack) > 1:
            self._stack.pop()

    def _become(self, state: str) -> None:
        self._pop()
        self._stack.append(state)

    def _match(self, wanted: re.Pattern[str]) -> int:
        m = wanted.match(self._text, self._at)
        return m.end() if m else -1

    def _enter(self, words: list[tuple[re.Pattern[str], str, str]]) -> bool:
        for wanted, kind, state in words:
            if (end := self._match(wanted)) >= 0:
                self._stack.append(state)
                return self._emit(kind, end)
        return False

    def _find(self, wanted: str) -> int:
        found = self._text.find(wanted, self._at)
        return len(self._text) if found < 0 else found

    def _dot_end(self, at: int) -> int:
        """``at`` 부터 정규식의 ``.`` 이 닿는 끝.

        뒤쪽을 먼저 물었으면 그 답이 그대로 남아 다음 줄까지 닿는다 — 원본이 그렇게 읽는다.
        """
        if self._dot_end_at < at:
            m = _DOT_END.search(self._text, at)
            self._dot_end_at = m.start() if m else len(self._text)
        return self._dot_end_at

    def _comment(self) -> bool:
        end = self._match(_COMMENT)
        return end >= 0 and self._skip_to(end)

    def _named(self, end: int) -> bool:
        """이름 — ``%%`` 앞에서 끝나고, ``%%`` 로 시작하면 버린다(그때 거짓)."""
        cut = self._text.find("%%", self._at, end + 1)
        if cut == self._at and end > cut:
            self._at = end
            return False
        return self._emit("Id", cut if 0 <= cut < end else end)

    # -- 그림과 겹 상태 --------------------------------------------------------------

    def _top(self, c: str) -> bool:
        if c == "m" and self._embed():
            return True
        for wanted, kind in _TOP_WORDS:
            if (end := self._match(wanted)) >= 0:
                return self._emit(kind, end)
        if self._direction():
            return True
        if c == "\n":
            return self._emit("Newline", run_end(self._text, self._at, frozenset("\n")))
        if c in SPACE:
            return self._skip_to(run_end(self._text, self._at, SPACE))
        if self._comment() or self._enter(_ACC):
            return True
        if (end := self._match(_ACC_LINES)) >= 0:
            self._stack.append("acc_lines")
            return self._skip_to(end)
        if self._enter(_STYLES) or self._state_word():
            return True
        if c == "{":
            self._become("struct")
            return self._emit("Open", self._at + 1)
        if self._note():
            return True
        for wanted, kind in ((_HEADER, "Header"), (_HIDE, "HideEmpty")):
            if (end := self._match(wanted)) >= 0:
                return self._emit(kind, end)
        return self._edge(False) or self._emit("Invalid", self._at + 1)

    def _struct(self, c: str) -> bool:
        if c in _LINE_BLANK:
            return self._skip_to(run_end(self._text, self._at, _LINE_BLANK))
        if self._comment() or (c == "m" and self._embed()):
            return True
        if self._enter(_STYLES) or self._state_word() or self._direction():
            return True
        if c == "}":
            self._pop()
            return self._emit("Close", self._at + 1)
        if c == "\n":
            return self._skip_to(self._at + 1)
        return self._note() or self._edge(True)

    def _state_word(self) -> bool:
        end = self._match(_STATE)
        if end < 0:
            return False
        self._stack.append("state")
        return self._skip_to(end)

    def _note(self) -> bool:
        return self._enter([(_NOTE, "Note", "note")])

    def _direction(self) -> bool:
        """``direction TB`` 가 든 줄은 앞의 글까지 통째로 방향이다."""
        if self._direction_at < self._at:
            m = _DIRECTION.search(self._text, self._at)
            self._direction_at = m.start() if m else len(self._text)
        line = self._dot_end(self._at)
        if self._direction_at >= line:
            return False
        last = {}
        for m in _DIRECTION.finditer(self._text, self._direction_at):
            if m.start() >= line:
                break
            last[m[1].upper()] = m.end()
        way = next(way for way in ("TB", "BT", "RL", "LR") if way in last)
        return self._emit("Direction", self._text.index("\n", last[way]))

    def _edge(self, inside: bool) -> bool:
        text, at = self._text, self._at
        if text.startswith("[*]", at):
            return self._emit("EdgeState", at + 3)
        if (end := self._match(_ID)) >= 0:
            self._named(end)
            return True
        if (end := self._match(_DESCRIPTION)) >= 0:
            return self._emit("Description", end)
        if text.startswith("-->", at):
            return self._emit("Arrow", at + 3)
        if inside and text.startswith("--", at):
            return self._emit("Divider", at + 2)
        if text.startswith(":::", at):
            return self._emit("StyleSeparator", at + 3)
        end = self._match(_FOLD)
        return end >= 0 and self._emit("Fold", end)

    def _embed(self) -> bool:
        text, before = self._text, self._at - 1
        while before >= 0 and text[before] in BLANK:
            before -= 1
        if before >= 0 and text[before] != "\n":
            return False
        line = self._find("\n")
        brace = brace_at_end(text, self._at, line)
        if brace < 0:
            return False
        self._emit("Embed", self._at + 7)
        self._embed_head(brace)
        self._at = brace
        self._emit("EmbedOpen", brace + 1)
        self._at = min(line + 1, self._end)
        close = closing_line(text, self._at, len(text), SPACE)
        self._emit("EmbedBody", len(text) if close < 0 else close)
        if close >= 0:
            self._at = run_end(text, close, BLANK)
            self._emit("EmbedEnd", self._at + 1)
        return True

    def _embed_head(self, brace: int) -> None:
        text = self._text
        at = self._at = run_end(text, self._at, BLANK)
        while at < brace and text[at] != "[" and text[at] not in BLANK:
            at += 1
        if at > self._at:
            self._emit("EmbedId", at)
        if text[at] == "[":
            close = at + 1
            if text[close] == '"':
                close = text.find('"', close + 1, brace)
                close = brace if close < 0 else close + 1
            close = text.find("]", close, brace)
            if close >= 0:
                self._emit("EmbedTitle", close + 1)
        self._at = run_end(text, self._at, BLANK)
        if self._at < brace:
            self._emit("Error", brace)

    # -- `state` 뒤 -----------------------------------------------------------------

    def _state(self, c: str) -> bool:
        text, at = self._text, self._at
        if c in _LINE_BLANK:
            return self._skip_to(run_end(text, at, _LINE_BLANK))
        if self._comment() or self._marked():
            return True
        if c == '"':
            self._stack.append("state_string")
            return self._skip_to(at + 1)
        if (end := self._match(_AS)) >= 0:
            self._stack.append("state_id")
            return self._emit("As", end)
        if (end := self._match(_TWO_WORDS)) >= 0:
            brace = text.find("{", end + 1)
            if 0 <= brace < self._dot_end(end):
                return self._emit("ManyWords", brace)
        if (end := self._match(_NAME)) >= 0:
            return self._emit("StateName", end)
        if c == "\n":
            self._pop()
            return self._skip_to(at + 1)
        self._become("struct")
        return self._emit("Open", at + 1)

    def _marked(self) -> bool:
        """``A <<fork>>`` — 줄에서 마지막 것까지가 이름이다."""
        if self._at < self._no_marker:
            return False
        line = self._dot_end(self._at)
        for marker in _MARKERS:
            found = self._lower.rfind(marker, self._at, line)
            if found >= 0:
                self._emit("Fork", found)
                self._pop()
                return self._skip_to(found + len(marker))
        self._no_marker = line
        return False

    def _state_id(self, c: str) -> bool:
        if self._named(self._match(_BEFORE_BRACE)):
            self._pop()
        return True

    def _state_string(self, c: str) -> bool:
        if c != '"':
            return self._emit("StateText", self._find('"'))
        self._pop()
        return self._skip_to(self._at + 1)

    # -- 값 하나를 읽는 상태 -----------------------------------------------------------

    def _line_value(self, c: str) -> bool:
        kind = self._stack[-1]
        self._pop()
        return self._emit(kind, self._match(_REST))

    def _acc_lines(self, c: str) -> bool:
        if c != "}":
            return self._emit("AccLines", self._find("}"))
        self._pop()
        return self._skip_to(self._at + 1)

    def _scale(self, c: str) -> bool:
        if c in DIGIT:
            return self._emit("Width", run_end(self._text, self._at, DIGIT))
        end = self._match(_WIDTH_WORD)
        if end < 0:
            return False
        self._pop()
        return self._skip_to(end)

    def _value(self, wanted: re.Pattern[str], kind: str, then: str) -> bool:
        end = self._match(wanted)
        if end < 0:
            return False
        self._become(then)
        return self._emit(kind, end)

    def _classdef(self, c: str) -> bool:
        return self._value(_DEFAULT, "DefaultClass", "Styles") or self._value(
            _CLASS_NAME, "ClassDefName", "Styles"
        )

    def _class(self, c: str) -> bool:
        return self._value(_CLASS_IDS, "StateIds", "ClassName")

    def _style(self, c: str) -> bool:
        return self._value(_STYLE_IDS, "StateIds", "Styles")

    # -- 메모 -----------------------------------------------------------------------

    def _note_side(self, c: str) -> bool:
        if c == '"':
            self._become("floating")
            return self._skip_to(self._at + 1)
        return self._value(_SIDE, "Side", "note_id")

    def _note_id(self, c: str) -> bool:
        end = self._match(_NOTE_ID)
        if end < 0:
            return False
        if self._named(end):
            self._become("note_text")
        return True

    def _note_text(self, c: str) -> bool:
        if (end := self._match(_NOTE_LINE)) >= 0:
            self._pop()
            return self._emit("NoteText", end)
        end = self._end_note()
        if end < 0:
            return False
        self._pop()
        self._emit("NoteText", end)
        return self._skip_to(end + len("end note"))

    def _end_note(self) -> int:
        """줄 첫머리의 ``end note`` — 없으면 -1."""
        text, lower = self._text, self._lower
        found = lower.find("end note", self._at)
        while found >= 0:
            before = found
            while before > self._at and text[before - 1] in SPACE:
                before -= 1
            if "\n" in text[before:found] and char(text, found + 8) not in WORD:
                return found
            found = lower.find("end note", found + 1)
        return -1

    def _floating(self, c: str) -> bool:
        if (end := self._match(_FLOATING_AS)) >= 0:
            self._become("floating_id")
            return self._emit("As", end)
        if c == '"':
            return self._skip_to(self._at + 1)
        return self._emit("NoteText", self._find('"'))

    def _floating_id(self, c: str) -> bool:
        if self._named(self._match(_REST)):
            self._pop()
        return True
