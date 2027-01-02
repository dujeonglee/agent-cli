"""sequenceDiagram 의 문법 — mermaid 13.0.0 의 `diagram-sequence/src/parser/{parser,rules,
builder}.ts` 에서 옮긴 것.

Copyright (c) 2014 - 2026 Knut Sveidqvist, MIT License (같은 폴더의 ``LICENSE``).

원본은 오류 뒤에도 이어 읽지만 여기서는 첫 오류에서 멈춘다. 그림을 그리는 데 쓰는 값은 모으지 않고,
뒤의 판정에 쓰이는 이름과 수만 든다.
"""

from __future__ import annotations

from typing import NoReturn

from agent_cli.mermaid import small_yaml
from agent_cli.mermaid.reader import MAX_DEPTH, MAX_EDGES, MAX_NODES, Reader
from agent_cli.mermaid.sequence_lexer import SequenceLexer
from agent_cli.mermaid.source import Source, view
from agent_cli.mermaid.text import SPACES, Names, Unreadable, clipped, expected

_LINE_END = ["Newline", "Semi", "AliasEnd", "Eof"]
_PARTICIPANT = ["Participant", "Destroy"]
_NAME = ["Name", "Link"]
#: 나누는 낱말과 그것이 나누는 것.
_SECTIONS = {
    "Else": ("`alt`", ["Alt"]),
    "And": ("`par` or `par_over`", ["Par"]),
    "Option": ("`critical`", ["Critical"]),
}
_BLOCKS = ["Loop", "Alt", "Opt", "Par", "Critical", "Break", "Rect", "Box"]
_MENUS = ["Links", "Link", "Properties", "Details"]
_STATEMENT = [
    *(*_PARTICIPANT, "Create", "Autonumber", "Activate", "Deactivate", "Note"),
    *(*_MENUS, "Title", "Acc", "AccLines", *_BLOCKS),
]
_NAMES = Names(
    [
        ("a participant id", _NAME),
        ("an arrow such as `->>`", ["Arrow"]),
        ("an activation sign such as `+`", ["Sign"]),
        ("a central connection `()`", ["Parens"]),
        ("a message text such as `: Hello`", ["Text"]),
        ("`as`", ["As"]),
        ("participant data `@{ … }`", ["DataStart"]),
        ("the participant data", ["Data"]),
        ("`}`", ["DataEnd"]),
        ("a note position such as `left of`", ["Side", "Over"]),
        ("`,`", ["Comma"]),
        ("a number", ["Num"]),
        ("a participant line such as `participant A`", _PARTICIPANT),
        ("a line break or `;`", ["Newline", "Semi", "AliasEnd"]),
        ("a statement such as `participant` or `loop`", _STATEMENT),
        ("`sequenceDiagram`", ["Header"]),
        ("text", ["RestOfLine", "AccValue"]),
        ("the end of the text", ["Eof"]),
    ]
)
_HINTS = {
    "Participant": "write it as `participant <id>` or `participant <id> as <label>`",
    "Destroy": "write it as `destroy <id>`",
    "Create": "write it as `create participant <id>` or `create actor <id>`",
    "Note": (
        "write it as `note left of <id>: <text>`, `note right of <id>: <text>` or "
        "`note over <id>,<id>: <text>`"
    ),
    "Activate": "write it as `activate <id>`",
    "Deactivate": "write it as `deactivate <id>`",
    "Autonumber": (
        "write it as `autonumber`, `autonumber <start>`, `autonumber <start> <step>` or "
        "`autonumber off`"
    ),
    "Name": (
        "write a message as `<from><arrow><to>: <text>`, e.g. `Alice->>Bob: Hello`"
    ),
    "Links": 'write it as `links <id>: {"label": "url"}`',
    "Link": "write it as `link <id>: <label> @ <url>`",
    "Properties": 'write it as `properties <id>: {"key": "value"}`',
    "Details": "write it as `details <id>: <element id>`",
}


class Sequence(Reader):
    def __init__(self, source: Source) -> None:
        text = view(source)
        super().__init__(source, text, SequenceLexer(text, source.body).run())
        #: 열린 블록 — (토큰 번호, 종류).
        self._frames: list[tuple[int, str]] = []
        #: 참가자 → 그가 든 상자(없으면 ``None``).
        self._participants: dict[str, int | None] = {}
        self._active: dict[str, int] = {}
        self._messages = 0
        #: 만들거나 없앤 뒤 아직 메시지가 없는 참가자와 그 자리.
        self._created: tuple[str, int] | None = None
        self._destroyed: tuple[str, int] | None = None

    def read(self) -> None:
        while self._kind() in _LINE_END:
            self._i += 1
        if self._kind() != "Header":
            self._fail(["Header"], "a sequence diagram starts with `sequenceDiagram`")
        self._i += 1
        while (kind := self._kind()) != "EOF":
            in_box = bool(self._frames) and self._frames[-1][1] == "Box"
            if kind in _LINE_END or (kind == "Invalid" and not in_box):
                self._i += 1
            elif kind == "End":
                self._close()
            elif in_box and kind not in _PARTICIPANT:
                self._stop(
                    "this `box` has no `end` before a line that is not a participant "
                    "line: add `end` after its participants",
                    self._frames[-1][0],
                )
            elif kind in _SECTIONS:
                self._section(kind)
            else:
                self._statement(kind)
        if self._frames:
            at, kind = self._frames[-1]
            word = self._word(at)
            self._stop(f"this `{word}` has no `end`: add `end` to close it", at)

    # -- 토큰과 오류 -----------------------------------------------------------------

    def _word(self, i: int) -> str:
        token = self._tokens[i]
        return self._view.read(token.start, token.end)

    def _fail(self, want: list[str], hint: str | None = None) -> NoReturn:
        kind, raw = self._kind(), self._raw()
        hint = hint or self._hint
        if kind == "Error" and raw:
            self._stop(f"unexpected character `{raw}`" + (f"; {hint}" if hint else ""))
        if kind in ("EOF", "Eof"):
            got = "the end of the text"
        elif kind in ("Newline", "AliasEnd", "Error"):
            got = "a line break"
        else:
            got = clipped(raw.strip(SPACES) or "nothing")
        if kind == "Invalid" and any(c in raw for c in "<>"):
            hint = (
                "a participant id cannot hold `<` or `>`: write the label with `as`, "
                "e.g. `participant A as <label>`"
            )
        self._stop(expected(_NAMES.of(want), got, hint))

    def _expect(self, *want: str) -> str:
        if self._kind() not in want:
            self._fail(list(want))
        return self._next()

    def _separator(self) -> None:
        self._expect(*_LINE_END)

    # -- 문장 -----------------------------------------------------------------------

    def _statement(self, kind: str) -> None:
        self._hint = _HINTS.get(kind)
        if kind in (*_PARTICIPANT, "Create"):
            self._participant()
        elif kind == "Name" or (
            kind == "Link" and self._kind(1) in ("Arrow", "Parens")
        ):
            self._message()
        elif kind == "Note":
            self._note()
        elif kind in _MENUS:
            self._i += 1
            name = self._expect(*_NAME)
            self._expect("Text")
            self._separator()
            self._add(name)
        elif kind in ("Activate", "Deactivate"):
            at = self._i
            self._i += 1
            name = self._expect(*_NAME)
            self._separator()
            self._activate(name, kind == "Activate", at)
        elif kind == "Autonumber":
            self._i += 1
            if self._kind() == "Off":
                self._i += 1
            else:
                for _ in range(2):
                    self._i += self._kind() == "Num"
            self._separator()
        elif kind in ("Title", "AccLines"):
            self._i += 1
        elif kind == "Acc":
            self._i += 1
            self._expect("AccValue")
        elif kind in _BLOCKS:
            self._open(kind)
        else:
            self._fail([*_STATEMENT, "Name"])

    def _participant(self) -> None:
        at = self._i
        created = self._kind() == "Create"
        self._i += created
        kind = self._kind()
        self._expect(*_PARTICIPANT)
        name = self._expect(*(_NAME if kind == "Destroy" else ["Name"]))
        data = None
        if kind != "Destroy":
            if self._kind() == "DataStart":
                data = self._i
                self._i += 1
                text = self._expect("Data").strip(SPACES)
                self._expect("DataEnd")
            if self._kind() == "As":
                self._i += 1
                self._expect("RestOfLine")
        self._separator()
        if data is not None:
            self._yaml(text, data)
        if created:
            if name in self._participants:
                self._stop(
                    f"`{name}` already exists, so it cannot be created here: give the "
                    "created participant another id and use `as` for its label",
                    at,
                )
            self._created = name, at
        elif kind == "Destroy":
            self._destroyed = name, at
            return
        self._add(name, at)

    def _yaml(self, text: str, opener: int) -> None:
        try:
            small_yaml.read(text + "\n" if "\n" in text else f"{{\n{text}\n}}")
        except Unreadable as e:
            self._stop(f"the participant data is {e.message}", opener)

    def _add(self, name: str, at: int | None = None) -> None:
        """참가자를 둔다 — 처음 보는 이름이면 열린 상자에 든다."""
        box = self._frames[-1][0] if self._frames else None
        if box is not None and self._frames[-1][1] != "Box":
            box = None
        old = self._participants.get(name)
        if box is not None and old is not None and old != box:
            self._stop(
                f"`{name}` is already in another box: a participant can be in one box "
                "only",
                at,
            )
        self._participants[name] = box if old is None else old
        if len(self._participants) > MAX_NODES:
            self._stop(
                f"the diagram has more than {MAX_NODES} participants, the limit", at
            )

    def _message(self) -> None:
        start = self._next()
        central = self._kind() == "Parens"
        self._i += central
        at, sign = self._i, ""
        if self._kind() != "Arrow":
            self._fail(["Arrow", *([] if central else ["Parens"])])
        self._i += 1
        if self._kind() == "Parens":
            self._i += 1
        elif not central and self._kind() == "Sign":
            sign = self._next()
        end = self._expect(*_NAME)
        self._expect("Text")
        self._separator()
        self._add(start)
        self._add(end)
        self._check_lifetime(start, end)
        self._messages += 1
        if self._messages > MAX_EDGES:
            self._stop(f"the diagram has more than {MAX_EDGES} messages, the limit", at)
        if sign:
            self._activate(end if sign == "+" else start, sign == "+", at)

    def _check_lifetime(self, start: str, end: str) -> None:
        """만든 참가자에게는 다음 메시지가 가야 하고, 없앤 참가자와는 오가야 한다."""
        if self._created:
            name, at = self._created
            self._created = None
            if end != name:
                self._stop(
                    f"`{name}` is created here, so the next message must go to it", at
                )
        elif self._destroyed:
            name, at = self._destroyed
            self._destroyed = None
            if name not in (start, end):
                self._stop(
                    f"`{name}` is destroyed here, so the next message must come from it "
                    "or go to it",
                    at,
                )

    def _activate(self, name: str, on: bool, at: int) -> None:
        count = self._active.get(name, 0)
        if not on and count < 1:
            self._stop(
                f"`{name}` is not active here, so it cannot be deactivated: activate it "
                f"first, with `activate {name}` or a `+` message",
                at,
            )
        self._active[name] = count + (1 if on else -1)

    def _note(self) -> None:
        self._i += 1
        over = self._kind() == "Over"
        self._expect("Side", "Over")
        names = [self._expect(*_NAME)]
        if over and self._kind() == "Comma":
            self._i += 1
            names.append(self._expect(*_NAME))
        self._expect("Text")
        self._separator()
        for name in names:
            self._add(name)

    # -- 블록 -----------------------------------------------------------------------

    def _open(self, kind: str) -> None:
        at = self._i
        self._i += 1
        self._expect("RestOfLine")
        self._frames.append((at, kind))
        if len(self._frames) > MAX_DEPTH:
            self._stop(f"blocks are nested more than {MAX_DEPTH} deep", at)

    def _section(self, kind: str) -> None:
        owner, kinds = _SECTIONS[kind]
        if not self._frames or self._frames[-1][1] not in kinds:
            inside = (
                f", and the innermost open block here is `{self._word(self._frames[-1][0])}`"
                if self._frames
                else ""
            )
            self._stop(f"`{kind.lower()}` divides {owner} blocks only{inside}")
        self._i += 1
        self._expect("RestOfLine")

    def _close(self) -> None:
        if not self._frames:
            self._stop(
                "unexpected `end`: there is no open block (`loop`, `alt`, `box`, …) to "
                "close here"
            )
        self._frames.pop()
        self._i += 1
