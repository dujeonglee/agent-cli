"""글자 판정과 위치 — mermaid 13.0.0 의 `core/parser-kit` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).

원본은 JavaScript 라 글을 UTF-16 단위로 센다. 길이 상한과 글자 판정이 같아지도록 입구에서 글을
그 단위로 펴고(:func:`units`), 사람에게 보일 때 되돌린다(:func:`joined`).
"""

from __future__ import annotations

import re

#: JavaScript 의 ``\s`` — Python 의 것과 다르다.
SPACES = (
    "\t\n\x0b\x0c\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008"
    "\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
SPACE = frozenset(SPACES)
BLANK = frozenset(" \t")
BREAK = frozenset("\n\r")
DIGIT = frozenset("0123456789")
WORD = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")


class Unreadable(Exception):
    """그릴 수 없는 이유와 그 자리(글의 몇 번째 글자)."""

    def __init__(self, message: str, at: int) -> None:
        super().__init__(message)
        self.message = message
        self.at = at


def pattern(source: str, flags: int = 0) -> re.Pattern[str]:
    """JavaScript 정규식 — ``\\s`` 와 ``.`` 를 그쪽 뜻으로 바꾼다."""
    for opener in ("[", "[^"):
        source = source.replace(opener + r"\s", opener + re.escape(SPACES))
    source = source.replace(r"\s", "[" + re.escape(SPACES) + "]")
    source = re.sub(r"(?<!\\)\.(?=[*+])", "[^\\\\n\\\\r\u2028\u2029]", source)
    return re.compile(source, flags | re.ASCII)


_ENTITY = re.compile(r"#(\w+);", re.ASCII)


def masked_entities(text: str) -> str:
    """이름으로 쓴 글자(``#quot;``)의 ``#`` 와 ``;`` 를 문법에 없는 글자로 — 길이는 그대로다."""
    return _ENTITY.sub("\ufb02\\1\xb6", text)


def units(text: str) -> str:
    """글을 UTF-16 단위마다 한 글자로 편다."""
    return "".join(
        c
        if c <= "\uffff"
        else chr(0xD800 + (ord(c) - 0x10000 >> 10)) + chr(0xDC00 + (ord(c) & 0x3FF))
        for c in text
    )


def joined(text: str) -> str:
    """:func:`units` 를 되돌린다 — 짝 없는 반쪽은 대체 글자가 된다."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def char(text: str, at: int) -> str:
    """``at`` 의 글자 — 글 밖이면 빈 글."""
    return text[at] if 0 <= at < len(text) else ""


def run_end(text: str, at: int, chars: frozenset[str]) -> int:
    """``at`` 부터 ``chars`` 만 이어지는 곳의 끝."""
    while at < len(text) and text[at] in chars:
        at += 1
    return at


def line_end(text: str, at: int) -> int:
    """``at`` 이 있는 줄의 끝(줄바꿈 앞)."""
    while at < len(text) and text[at] not in BREAK:
        at += 1
    return at


def break_length(text: str, at: int) -> int:
    """``at`` 의 줄바꿈 글자 수 — 줄바꿈이 아니면 0."""
    if char(text, at) == "\r":
        return 2 if char(text, at + 1) == "\n" else 1
    return 1 if char(text, at) == "\n" else 0


def char_end(text: str, at: int) -> int:
    """``at`` 의 글자 하나의 끝 — 두 단위짜리면 둘."""
    pair = (
        "\ud800" <= text[at] <= "\udbff" and "\udc00" <= char(text, at + 1) <= "\udfff"
    )
    return at + 2 if pair else at + 1


def place(text: str, at: int, first_line: int = 1) -> str:
    """사람에게 말할 자리. 글 끝이면 마지막 글자가 있는 줄의 끝이다."""
    if at >= len(text):
        at = len(text.rstrip(SPACES))
    before = re.split(r"\r\n|\n|\r", text[:at])
    return f"line {first_line + len(before) - 1}, column {len(before[-1]) + 1}"


def either(names: list[str]) -> str:
    """ "a, b or c" """
    if len(names) < 2:
        return names[0] if names else "something else"
    return f"{', '.join(names[:-1])} or {names[-1]}"


def expected(names: list[str], got: str, hint: str | None) -> str:
    return f"expected {either(names)}, got {got}" + (f"; {hint}" if hint else "")


def clipped(text: str) -> str:
    """따옴표에 넣은 글 — 길면 자른다."""
    return f"`{text[:24]}…`" if len(text) > 24 else f"`{text}`"


class Names:
    """토큰 종류를 사람의 말로 — 앞의 다섯까지, 표의 순서로."""

    def __init__(self, groups: list[tuple[str, list[str]]]) -> None:
        self._groups = groups

    def of(self, kinds: list[str]) -> list[str]:
        wanted, seen, out = set(kinds), set(), []
        for name, members in self._groups:
            if any(k in wanted and k not in seen for k in members):
                out.append(name)
            seen.update(members)
        return out[:5]
