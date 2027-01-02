"""mermaid 그림이 그려지는지 — 진짜 mermaid(13.0.0)의 문법을 Python 으로 옮긴 검사.

보는 종류는 flowchart·sequenceDiagram·stateDiagram 이다. mermaid 의 MIT 라이선스 전문은 이
폴더의 ``LICENSE`` 에 있다. 판정은 ``tests/data/mermaid_corpus.json`` 의 기록과 견준다.
"""

from __future__ import annotations

from dataclasses import replace

from agent_cli.mermaid.flowchart import Flowchart
from agent_cli.mermaid.reader import MAX_EDGES, MAX_EMBED_DEPTH, MAX_SOURCE, Reader
from agent_cli.mermaid.sequence import Sequence
from agent_cli.mermaid.source import Source, kind_of, preprocess
from agent_cli.mermaid.state import State
from agent_cli.mermaid.text import SPACES, Unreadable, joined, place, units

_READERS: dict[str, type[Reader]] = {
    "flowchart": Flowchart,
    "sequenceDiagram": Sequence,
    "stateDiagram": State,
}


class OtherKind(str):
    """보지 않는 종류의 이름."""


def problem(text: str, first_line: int = 1) -> str | OtherKind | None:
    """그릴 수 있으면 ``None``, 없으면 그 이유 한 문장. 보지 않는 종류면 :class:`OtherKind`.

    :param first_line: 그림의 첫 줄이 그것이 든 문서에서 몇째 줄인가 — 이유가 말하는 줄 번호에 쓴다.
    """
    source = units(text)
    try:
        other, _ = _check(source, 0, 0)
    except Unreadable as e:
        return joined(f"{place(source, e.at, first_line)}: {e.message}")
    return other


def _check(text: str, depth: int, edges: int) -> tuple[OtherKind | None, int]:
    """(끼운 것까지 통틀어 처음 만난 보지 않는 종류, 그때까지의 선의 수)."""
    if len(text) > MAX_SOURCE:
        raise Unreadable(f"the diagram is over {MAX_SOURCE:,} characters", 0)
    source = preprocess(text)
    kind = kind_of(source)
    if kind not in _READERS:
        return OtherKind(kind), edges
    reader = _read(kind, source)
    edges += reader.edges
    if depth and edges > MAX_EDGES:
        raise Unreadable(f"the diagram has more than {MAX_EDGES} links, the limit", 0)
    other = None
    for block in reader.blocks:
        if block.folded:
            continue
        if depth == MAX_EMBED_DEPTH:
            raise Unreadable(
                f"blocks are nested more than {MAX_EMBED_DEPTH} deep", block.at
            )
        inner, width = _dedented(block.text)
        try:
            found, edges = _check(inner, depth + 1, edges)
        except Unreadable as e:
            at = min(e.at, len(inner.rstrip(SPACES)))
            line = inner.count("\n", 0, at) + 1
            raise Unreadable(e.message, block.at + at + width * line) from None
        other = other or found
    return other, edges


def _read(kind: str, source: Source) -> Reader:
    """끼운 그림 안의 ``%%{…}%%`` 는 그 그림의 것이라, 있으면 빼고 다시 읽는다."""
    reader, stopped = _READERS[kind](source), None
    try:
        reader.read()
    except Unreadable as e:
        stopped = e
    own = [
        (start, end)
        for start, end in source.directives
        if not any(b.at <= start < b.at + len(b.text) for b in reader.blocks)
    ]
    if own != source.directives:
        return _read(kind, replace(source, directives=own))
    if stopped:
        raise stopped
    return reader


def _dedented(text: str) -> tuple[str, int]:
    """모든 줄에서 함께 들여 쓴 만큼 뺀 글과 그 폭."""
    lines = text.split("\n")
    widths = [
        len(line) - len(line.lstrip(" \t")) for line in lines if line.strip(SPACES)
    ]
    width = min(widths, default=0)
    return "\n".join(
        line[min(width, len(line) - len(line.lstrip(" \t"))) :] for line in lines
    ), width
