"""앞머리와 ``@{ … }`` 의 작은 YAML — mermaid 13.0.0 의 `core/preprocess` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).

표준 YAML 이 아니다. 태그·앵커를 받지 않고 거절하는 모양도 달라서, 다른 파서로 대신하면 판정이
어긋난다.
"""

from __future__ import annotations

import math
import re
from itertools import pairwise
from typing import Any

from agent_cli.mermaid.text import Unreadable, break_length, char, line_end, units

_MAX_DEPTH = 64
#: 원본이 경고만 하고 버리는 이름.
_UNSAFE = ("__proto__", "constructor", "prototype")
_WS = frozenset(" \t\n\r")
_WS_TEXT = " \t\n\r"
_FLOW_END = frozenset(",[]{}")
_AFTER_COLON = frozenset(" \t\n\r,[]{}")
_NOT_A_KEY = frozenset(" \t\n\r#:,[]{}&*!|>'\"%@`")
_BLOCK_SCALAR = re.compile(r"[|>][-+0-9]*[ \t]*(?:#.*)?\Z", re.DOTALL)
_ANCHOR = re.compile(r"&[^ \t\n\r]+\Z")
_NO_TAGS = "tags, anchors and aliases (`!`, `&`, `*`) are not supported"
_BAD_INDENT = "bad indentation of a mapping entry"
_INT = re.compile(r"[-+]?(?:0|[1-9][0-9]*)\Z")
_BASED = re.compile(r"([-+]?)(0x[0-9a-fA-F]+|0o[0-7]+|0b[01]+)\Z")
_FLOAT = re.compile(r"[-+]?(?:[0-9][0-9]*(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?\Z")
_INF = re.compile(r"[-+]?\.(?:inf|Inf|INF)\Z")
_NAN = re.compile(r"\.(?:nan|NaN|NAN)\Z")
_HEX_LENGTH = {"x": 2, "u": 4, "U": 8}
_ESCAPES = {
    "0": "\0",
    "a": "\x07",
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}


def read(src: str, start: int = 0, end: int | None = None, indent: str = "") -> Any:
    """``src[start:end]`` 의 값 — 읽을 수 없으면 :class:`Unreadable`."""
    try:
        return _Reader(src, start, len(src) if end is None else end, indent).run()
    except Unreadable as e:
        raise Unreadable(f"invalid YAML: {e.message}", e.at) from None


def _dash(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _quoted_end(text: str, at: int, end: int) -> int:
    """``at`` 의 따옴표가 닫힌 다음 자리 — 안 닫히면 -1."""
    quote, i = text[at], at + 1
    while i < end:
        escaped = text[i] == "\\" if quote == '"' else text.startswith("''", i)
        if escaped:
            i += 1
        elif text[i] == quote:
            return i + 1
        i += 1
    return -1


def _key(text: str) -> tuple[str, int] | None:
    """``이름: `` 으로 시작하면 (이름, 값까지의 길이)."""
    first = char(text, 0)
    if first in ('"', "'") and first:
        end = _quoted_end(text, 0, len(text))
        if end < 0:
            return None
        i = end
        while char(text, i) in _WS and i < len(text):
            i += 1
        if char(text, i) != ":":
            return None
    else:
        if not first:
            return None
        marker = first in "-?:"
        if not marker and first in _NOT_A_KEY:
            return None
        if marker and (len(text) < 2 or text[1] in _WS or text[1] in ":#"):
            return None
        i = 1
        while i < len(text):
            if text[i] == ":" and (i + 1 >= len(text) or text[i + 1] in _WS):
                break
            if text[i] == "#" and text[i - 1] in _WS:
                return None
            i += 1
        if char(text, i) != ":":
            return None
        end = len(text[:i].rstrip(_WS_TEXT))
    after = i + 1
    if after < len(text) and text[after] not in _WS:
        return None
    while after < len(text) and text[after] in _WS:
        after += 1
    return text[:end], after


def _folded(text: str) -> str:
    """여러 줄에 걸친 값을 한 줄로 — 빈 줄은 줄바꿈으로 남는다."""
    text = re.sub(r"\r\n?", "\n", text)
    if "\n" not in text:
        return text
    lines = text.split("\n")
    last = len(lines) - 1
    for i, line in enumerate(lines):
        if i < last:
            line = line.rstrip(_WS_TEXT) if i == 0 else line.strip(_WS_TEXT)
        else:
            line = line.lstrip(_WS_TEXT)
        lines[i] = line
    return re.sub(
        r"\n+",
        lambda m: " " if len(m[0]) == 1 else "\n" * (len(m[0]) - 1),
        "\n".join(lines),
    )


def _uncommented(text: str) -> str:
    """따옴표 밖의 `` #`` 앞까지."""
    quote, i = "", 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in _WS):
            return text[:i]
        i += 1
    return text


def _colon(text: str, skip_quoted: bool) -> int:
    """``: `` 의 자리."""
    if skip_quoted and char(text, 0) in ('"', "'", "{", "["):
        return -1
    for i, c in enumerate(text):
        if c == ":" and (i + 1 == len(text) or text[i + 1] in _WS):
            return i
    return -1


def _lead(text: str) -> int:
    return len(text) - len(text.lstrip(_WS_TEXT))


def _number(text: str) -> float | int | None:
    if _INT.match(text):
        return int(text)
    if based := _BASED.match(text):
        value = int(based[2], 0)
        return -value if based[1] == "-" else value
    if _FLOAT.match(text):
        return float(text)
    if _INF.match(text):
        return float("-inf") if text.startswith("-") else float("inf")
    return float("nan") if _NAN.match(text) else None


def _name(value: Any) -> str:
    """이름으로 쓰인 값 — 같은 이름인지 견주는 데만 쓴다."""
    if isinstance(value, str):
        return value
    if value is None or isinstance(value, bool):
        return {None: "null", True: "true", False: "false"}[value]
    if isinstance(value, list):
        return ",".join("" if v is None else _name(v) for v in value)
    if isinstance(value, dict):
        return "[object Object]"
    return str(int(value)) if math.isfinite(value) and value % 1 == 0 else str(value)


class _Reader:
    def __init__(self, src: str, start: int, end: int, indent: str) -> None:
        self.src, self.start, self.end = src, start, end
        self.lines: list[str] = []
        self.at: list[int] = []
        self.raw: list[int] = []
        self.i = 0
        at = start
        while True:
            stop = min(line_end(src, at), end)
            line, line_at = src[at:stop], at
            if indent and line.startswith(indent):
                line, line_at = line[len(indent) :], at + len(indent)
            self.lines.append(line)
            self.at.append(line_at)
            self.raw.append(at)
            if stop >= end:
                break
            at = stop + (break_length(src, stop) or 1)

    def run(self) -> Any:
        if (null := self.src.find("\0", self.start, self.end)) >= 0:
            self.fail("null byte is not allowed in input", null)
        at = self.skip(self.start, self.end)
        line = self.line_of(at, 0)
        if at == self.at[line] and self.lines[line].strip(_WS_TEXT) == "---":
            at = self.skip(at + 3, self.end)
        if at < self.end and self.src[at] in "{[":
            value, after = self.flow(at, self.end, "", 0)
            if self.skip(after, self.end) >= self.end:
                return value
        value = self.block(0, 0)
        self.skip_blank()
        if self.i < len(self.lines) and self.lines[self.i].strip(_WS_TEXT) != "...":
            self.fail(
                "end of the stream or a document separator is expected",
                self.line_start(),
            )
        return value

    def fail(self, message: str, at: int) -> Any:
        raise Unreadable(message, at)

    def line_start(self) -> int:
        """지금 줄의 첫 글자."""
        return self.at[self.i] + _lead(self.lines[self.i])

    def line_of(self, at: int, line: int) -> int:
        while line + 1 < len(self.raw) and self.raw[line + 1] <= at:
            line += 1
        return line

    def skip_blank(self) -> None:
        while self.i < len(self.lines):
            line = self.lines[self.i]
            text = line.strip(_WS_TEXT)
            if (
                text
                and not text.startswith("#")
                and (text != "---" or not line.startswith("-"))
            ):
                return
            self.i += 1

    def indent(self, top: bool = False) -> int:
        line = self.lines[self.i]
        width = len(line) - len(line.lstrip(" "))
        if char(line, width) == "\t":
            lead = _lead(line)
            rest = line[lead:]
            if (
                top
                and not _dash(rest)
                and _key(rest) is None
                and not _BLOCK_SCALAR.match(rest)
            ):
                return lead
            self.fail("tabs are not allowed for indentation", self.at[self.i] + width)
        return width

    def depth(self, depth: int, at: int) -> None:
        if depth > _MAX_DEPTH:
            self.fail(f"nesting is deeper than {_MAX_DEPTH} levels", at)

    def put(self, to: dict[str, Any], key: str, value: Any, at: int) -> None:
        if key in _UNSAFE:
            return
        if key in to:
            self.fail(f"duplicated mapping key `{key}`", at)
        to[key] = value

    def scalar(self, text: str, at: int) -> Any:
        text = text.strip(_WS_TEXT)
        if text in ("", "~", "null", "Null", "NULL"):
            return None
        if text in ("true", "True", "TRUE"):
            return True
        if text in ("false", "False", "FALSE"):
            return False
        if text[0] in "!&*":
            self.fail(_NO_TAGS, at)
        if text[0] in "@`":
            self.fail(f"`{text[0]}` is reserved and cannot start a plain value", at)
        number = _number(text)
        return text if number is None else number

    def unquoted(self, text: str, at: int) -> str:
        """큰따옴표 안의 글."""
        if "\\" not in text:
            return _folded(text)
        text = _folded(re.sub(r"\\\n[ \t]*", "", re.sub(r"\r\n?", "\n", text)))
        out, i = "", 0
        while i < len(text):
            if text[i] != "\\":
                out += text[i]
                i += 1
                continue
            code = char(text, i + 1)
            i += 2
            if code in _HEX_LENGTH and code:
                length = _HEX_LENGTH[code]
                digits = text[i : i + length]
                if (
                    not re.fullmatch(r"[0-9a-fA-F]+", digits)
                    or len(digits) != length
                    or int(digits, 16) > 0x10FFFF
                ):
                    self.fail("invalid escape sequence in a double quoted value", at)
                out += units(chr(int(digits, 16)))
                i += length
            elif code in _ESCAPES:
                out += _ESCAPES[code]
            else:
                self.fail("unknown escape sequence in a double quoted value", at)
        return out

    def plain_start(self, text: str, at: int, in_mapping: bool) -> None:
        first = text[0]
        if first in "|>":
            self.fail("a line break is expected", at)
        if first in "]{},%":
            self.fail(_BAD_INDENT, at)
        if first in "-?" and (
            char(text, 1) in _WS or ((first == "-" or in_mapping) and len(text) == 1)
        ):
            self.fail(_BAD_INDENT, at)

    def printable(self, start: int, end: int) -> None:
        i = start
        while i < end:
            c = self.src[i]
            high = "\ud800" <= c <= "\udbff"
            paired = high and i + 1 < end and "\udc00" <= self.src[i + 1] <= "\udfff"
            if (
                (c < " " and c not in "\t\n\r")
                or ("\x7f" <= c <= "\x9f" and c != "\x85")
                or c in "\ufffe\uffff"
                or ("\ud800" <= c <= "\udfff" and not paired)
            ):
                self.fail("the stream contains non-printable characters", i)
            i += 2 if paired else 1

    def skip(self, at: int, end: int) -> int:
        """빈칸과 주석을 지난 자리."""
        src = self.src
        while at < end:
            if src[at] in _WS:
                at += 1
            elif src[at] == "#" and (at == self.start or src[at - 1] in _WS):
                at = min(line_end(src, at), end)
            else:
                break
        return at

    def flow_entry(
        self,
        to: dict[str, Any] | list[Any],
        at: int,
        end: int,
        depth: int,
        parted: bool,
    ) -> int:
        src = self.src
        if not parted:
            self.fail("missed comma between flow collection entries", at)
        if src[at] == ",":
            self.fail("expected the node content, but found ','", at)
        if isinstance(to, list):
            value, at = self.flow(at, end, ",]", depth + 1)
            to.append(value)
            return at
        key_at = at
        key, at = self.flow(at, end, ":,}", depth + 1)
        at = self.skip(at, end)
        value = None
        if char(src, at) == ":":
            value, at = self.flow(at + 1, end, ",}", depth + 1)
        self.put(to, _name(key), value, key_at)
        return at

    def flow(self, at: int, end: int, stops: str, depth: int) -> tuple[Any, int]:
        """한 값 — 이어지는 블록이 아니라 ``{…}``·``[…]``·따옴표·맨글."""
        src = self.src
        at = self.skip(at, end)
        first, opened = char(src, at), at
        if at < end and first in "{[":
            self.depth(depth + 1, at)
            closer = "}" if first == "{" else "]"
            to: dict[str, Any] | list[Any] = {} if first == "{" else []
            at, parted = at + 1, True
            while True:
                at = self.skip(at, end)
                if at >= end:
                    self.fail(f"this `{first}` is never closed with `{closer}`", opened)
                if src[at] == closer:
                    return to, at + 1
                at = self.skip(self.flow_entry(to, at, end, depth, parted), end)
                parted = char(src, at) == ","
                if parted:
                    at += 1
        if first in ('"', "'") and first:
            close = _quoted_end(src, at, end)
            double = first == '"'
            if close < 0:
                kind = "double" if double else "single"
                self.fail(f"this {kind} quoted value is never closed", at)
            text = src[at + 1 : close - 1]
            for i, c in enumerate(text, at + 1):
                if c < " " and c not in "\t\n\r":
                    self.fail("expected valid JSON character", i)
            if double:
                return self.unquoted(text, at), close
            return _folded(text).replace("''", "'"), close
        nested = stops != ""
        if nested and first in (">", "|", "%"):
            self.fail(
                f"`{first}` cannot start a plain value inside `{{…}}` or `[…]`", at
            )
        if nested and first in ("-", "?"):
            after = char(src, at + 1)
            if at + 1 >= end or after in _FLOW_END or (first == "-" and after in _WS):
                self.fail("missed comma between flow collection entries", at)
        i = at
        while i < end:
            c = src[i]
            ends = c in stops or (
                nested and ((c == ":" and "}" in stops) or c in _FLOW_END)
            )
            if ends and (c != ":" or i + 1 >= end or char(src, i + 1) in _AFTER_COLON):
                break
            if c == "#" and i > at and src[i - 1] in _WS:
                self.printable(at, i)
                value = self.scalar(_folded(src[at:i].strip(_WS_TEXT)), at)
                return value, min(line_end(src, i), end)
            i += 1
        self.printable(at, i)
        return self.scalar(_folded(src[at:i].strip(_WS_TEXT)), at), i

    def block_scalar(self, head: str, indent: int) -> str:
        """``|`` 와 ``>`` 의 글."""
        keep = "-" if "-" in head else "+" if "+" in head else ""
        digit = re.search("[1-9]", head)
        width = indent + int(digit[0]) if digit else -1
        lines: list[str] = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if not line.strip(_WS_TEXT):
                lines.append("")
                self.i += 1
                continue
            lead = _lead(line)
            if width == -1:
                if lead <= indent:
                    break
                width = lead
            if lead < width:
                break
            self.printable(self.at[self.i], self.at[self.i] + len(line))
            lines.append(line[width:])
            self.i += 1
        blank = 0
        while lines and lines[-1] == "":
            lines.pop()
            blank += 1
        if not lines:
            return "\n" * blank if keep == "+" else ""
        if head.startswith(">"):
            out = lines[0]
            for before, line in pairwise(lines):
                if line == "":
                    out += "\n"
                elif before != "":
                    out += "\n" if before[0] in " \t" or line[0] in " \t" else " "
                out += line
        else:
            out = "\n".join(lines)
        return out + {"-": "", "+": "\n" * (blank + 1), "": "\n"}[keep]

    def anchors_mapping(self, text: str, indent: int) -> bool:
        if not _ANCHOR.match(text):
            return False
        i = self.i
        while i < len(self.lines) and not self.lines[i].strip(_WS_TEXT):
            i += 1
        line = self.lines[i] if i < len(self.lines) else ""
        return _lead(line) > indent and _key(line.strip(_WS_TEXT)) is not None

    def inline(
        self, text: str, at: int, indent: int, depth: int, in_mapping: bool = False
    ) -> Any:
        """줄 안에서 시작한 값 — 맨글은 더 들여 쓴 다음 줄로 이어진다."""
        if text[0] in "|>" and _BLOCK_SCALAR.match(text):
            return self.block_scalar(text, indent)
        if text[0] in "{[\"'":
            return self.end_flow(*self.flow(at, self.end, "", depth))
        kept = _uncommented(text)
        out = kept.strip(_WS_TEXT)
        self.printable(at, at + len(out))
        if self.anchors_mapping(out, indent):
            self.fail(_NO_TAGS, at)
        if out:
            self.plain_start(out, at, in_mapping)
        colon = _colon(out, True)
        if colon >= 0:
            self.fail(_BAD_INDENT, at + colon)
        commented, broken = len(kept) < len(text), False
        loose = indent < 0 and not self.lines[self.i - 1].startswith(" ")
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if not line.strip(_WS_TEXT):
                i = self.i
                while i < len(self.lines) and not self.lines[i].strip(_WS_TEXT):
                    i += 1
                if i >= len(self.lines) or _lead(self.lines[i]) <= indent:
                    break
                out += "\n" * (i - self.i)
                broken, self.i = True, i
                continue
            lead = _lead(line)
            if lead <= indent:
                break
            start = self.line_start()
            if line[lead] == "#":
                commented = True
                self.i += 1
                continue
            if not loose and line.startswith("\t"):
                self.fail("tab characters must not be used in indentation", start - 1)
            if commented:
                self.fail(_BAD_INDENT, start)
            kept = _uncommented(line)
            more = kept.strip(_WS_TEXT)
            commented = len(kept) < len(line)
            colon = _colon(more, False)
            if colon >= 0:
                self.fail(
                    _BAD_INDENT, start if _key(more) is not None else start + colon
                )
            self.printable(start, start + len(more))
            out += ("" if broken else " ") + more
            broken = False
            self.i += 1
        return self.scalar(out.rstrip("\n"), at)

    def end_flow(self, value: Any, at: int) -> Any:
        line = self.line_of(at, self.i - 1)
        rest = _uncommented(self.src[at : min(line_end(self.src, at), self.end)])
        if rest.strip(_WS_TEXT):
            self.fail("unexpected content after a value", at + _lead(rest))
        self.i = line + 1
        return value

    def block(self, indent: int, depth: int) -> Any:
        self.skip_blank()
        if self.i >= len(self.lines):
            return None
        width = self.indent(depth == 0)
        if width < indent:
            return None
        at = self.at[self.i] + width
        self.depth(depth + 1, at)
        line = self.lines[self.i]
        rest = line[width:]
        if _dash(rest):
            return self.sequence(width, depth)
        if _key(rest) is None:
            self.i += 1
            return self.inline(
                rest.strip(_WS_TEXT),
                at,
                max(indent, line[:width].find("\t")) - 1,
                depth,
            )
        return self.mapping(width, depth)

    def sequence(self, width: int, depth: int) -> list[Any]:
        out: list[Any] = []
        while True:
            self.skip_blank()
            if self.i >= len(self.lines) or self.indent() != width:
                return out
            rest = self.lines[self.i][width:]
            if not _dash(rest):
                return out
            item = rest[1:]
            lead = _lead(item) + 1
            at = self.at[self.i] + width + lead
            kept = _uncommented(item).strip(_WS_TEXT)
            if kept == "":
                self.i += 1
                out.append(self.block(width + 1, depth + 1))
            elif _key(kept) is not None or _dash(kept):
                self.lines[self.i] = " " * (width + lead) + item[lead - 1 :]
                out.append(self.block(width + lead, depth + 1))
            else:
                self.i += 1
                out.append(self.inline(item.strip(_WS_TEXT), at, width, depth + 1))

    def mapping(self, width: int, depth: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while True:
            self.skip_blank()
            if self.i >= len(self.lines):
                return out
            lead = self.indent()
            if lead < width:
                return out
            if lead > width:
                self.fail(_BAD_INDENT, self.line_start())
            rest = self.lines[self.i][width:]
            key = _key(rest)
            if key is None:
                self.fail("can not read a block mapping entry", self.line_start())
            name, length = key
            at = self.at[self.i] + width
            parsed = _name(self.flow(at, at + len(name), "", depth)[0])
            text = rest[length:]
            self.i += 1
            value = None
            if _uncommented(text).strip(_WS_TEXT):
                value = self.inline(
                    text.strip(_WS_TEXT), at + length, width, depth + 1, True
                )
            else:
                self.skip_blank()
                if self.i < len(self.lines):
                    below = self.indent()
                    dashed = _dash(self.lines[self.i][below:])
                    if below > width or (dashed and below == width):
                        value = self.block(width if dashed else width + 1, depth + 1)
            self.put(out, parsed, value, at)
