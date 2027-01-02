"""그림 종류들이 함께 쓰는 것 — 상한, 토큰, 끼운 그림, 토큰을 따라가는 바탕.

mermaid 13.0.0 의 `core/parser-kit` 에서 옮긴 것.
Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn

from agent_cli.mermaid.source import Source, View
from agent_cli.mermaid.text import BLANK, BREAK, Unreadable, char, run_end

#: mermaid 13.0.0 의 기본 상한.
MAX_SOURCE = 50_000
MAX_EDGES = 5_000
MAX_NODES = 10_000
MAX_DEPTH = 100
MAX_EMBED_DEPTH = 4


@dataclass(frozen=True)
class Token:
    """종류와 :class:`View` 안의 범위."""

    kind: str
    start: int
    end: int


@dataclass
class Block:
    """그림 안에 끼운 그림(``mermaid 이름 { … }``)과 그 글이 시작하는 자리."""

    name: str
    at: int
    text: str
    #: 접어 두면 그리지 않는다.
    folded: bool = False


def brace_at_end(text: str, at: int, end: int) -> int:
    """끼운 그림을 여는 줄(``mermaid 이름 {``)이면 그 ``{`` 의 자리, 아니면 -1."""
    after = at + 7
    if not text.startswith("mermaid", at) or char(text, after) not in BLANK:
        return -1
    brace = end - 1
    while brace > after and text[brace] in BLANK:
        brace -= 1
    return brace if text[brace] == "{" and run_end(text, after, BLANK) < brace else -1


def closing_line(text: str, at: int, end: int, blank: frozenset[str] = BLANK) -> int:
    """끼운 그림을 닫는 ``}`` 로 시작하는 줄의 자리 — 없으면 -1."""
    depth = 1
    while at < end:
        stop = at
        while stop < end and text[stop] not in BREAK:
            stop += 1
        first = min(run_end(text, at, BLANK), stop)
        if char(text, first) == "}":
            depth -= 1
            if depth == 0:
                return at
        last, quoted = "", False
        inside = False
        for c in text[first:stop]:
            inside ^= c == '"'
            if c not in blank:
                last, quoted = c, inside
        if last == "{" and not quoted:
            depth += 1
        at = stop + (2 if text.startswith("\r\n", stop) else 1)
    return -1


class Reader:
    """한 번의 읽기. :meth:`read` 가 :class:`Unreadable` 을 내면 그릴 수 없다."""

    def __init__(self, source: Source, view: View, tokens: list[Token]) -> None:
        self._source, self._view, self._tokens = source, view, tokens
        self._i = 0
        #: 지금 문장을 쓰는 법.
        self._hint: str | None = None
        #: 끼운 그림까지 통틀어 세는 선의 수.
        self.edges = 0
        self.blocks: list[Block] = []

    def read(self) -> None:
        raise NotImplementedError

    def _kind(self, ahead: int = 0) -> str:
        at = self._i + ahead
        return self._tokens[at].kind if at < len(self._tokens) else "EOF"

    def _at(self, i: int) -> int:
        """토큰이 원래 글에서 시작하는 자리."""
        return self._view.at[self._tokens[min(i, len(self._tokens) - 1)].start]

    def _end(self, i: int) -> int:
        """토큰이 원래 글에서 끝나는 자리."""
        token = self._tokens[i]
        if token.end == token.start:
            return self._at(i)
        return self._view.at[token.end - 1] + 1

    def _raw(self) -> str:
        token = self._tokens[self._i]
        return self._view.read(token.start, token.end)

    def _next(self) -> str:
        raw = self._raw()
        self._i += 1
        return raw

    def _stop(self, message: str, i: int | None = None) -> NoReturn:
        raise Unreadable(message, self._at(self._i if i is None else i))
