"""import 지도 가드 (docs/ARCHITECTURE.md §3) — AST 로만 본다.

1. 모듈 수준(top) import 그래프에 순환이 없다.
2. 순환을 피하려고 함수 안에 둔 import(대상이 top 간선만으로 출발 모듈에 닿는 lazy 간선)는
   아래 `CYCLE_AVOIDING_LAZY` 와 정확히 같다 — 늘어도 줄어도 실패한다.
3. docs/ARCHITECTURE.md §3.1 의 층 표는 이 그래프의 계산 결과와 같다(항목·묶음·층).

정의는 `tests/import_graph.py`. 실제 콜드 스타트 순서는 `tests/test_import_cycles.py` 가 본다.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

from tests.import_graph import _sccs, build_graph

REPO = Path(__file__).resolve().parent.parent

# 순환 회피용 lazy 간선 — (출발 모듈, 대상 모듈). `agent_cli.` 접두는 뺐다.
CYCLE_AVOIDING_LAZY: set[tuple[str, str]] = {
    # 재귀 — 종류가 엔진을 돌리고 엔진은 `agent`·`run_skill` 도구로 다시 종류를 만든다.
    # 기본 엔진은 호출 시점에 읽는다(테스트 패치 자리이기도 하다).
    ("loop.kind", "loop.run"),
}


def _short(m: str) -> str:
    return m.removeprefix("agent_cli.")


def _graph():
    return build_graph(REPO, "agent_cli")


def test_no_module_level_import_cycle():
    cycles = _graph().top_cycles()
    assert not cycles, (
        "모듈 수준 import 순환 — 한쪽 방향을 고친다(아래층이 위층을 모듈 수준에서 import 하지 않는다). "
        "피할 수 없으면 함수 안 import 로 내리고 CYCLE_AVOIDING_LAZY 에 이유와 함께 올린다:\n"
        + "\n".join("  " + " ↔ ".join(_short(m) for m in c) for c in cycles)
    )


def test_cycle_avoiding_lazy_imports_are_the_named_list():
    found = {(_short(u), _short(v)) for u, v in _graph().cycle_avoiding_lazy()}
    added = sorted(found - CYCLE_AVOIDING_LAZY)
    gone = sorted(CYCLE_AVOIDING_LAZY - found)
    assert not added, (
        "새 순환 회피용 지연 import — 대상이 모듈 수준 import 만으로 출발 모듈에 닿는다. "
        "방향을 고치거나, 이유와 함께 tests/test_import_graph.py 의 CYCLE_AVOIDING_LAZY 에 올린다:\n"
        + "\n".join(f"  {u} -> {v}" for u, v in added)
    )
    assert not gone, (
        "더는 순환 회피용이 아닌 간선(지연 import 가 없어졌거나 대상이 더는 출발 모듈에 닿지 않는다) — "
        "CYCLE_AVOIDING_LAZY 에서 지운다:\n"
        + "\n".join(f"  {u} -> {v}" for u, v in gone)
    )


# ── 층 표 (docs/ARCHITECTURE.md §3.1) ─────────────────────────

DOC = REPO / "docs" / "ARCHITECTURE.md"
BUNDLE_MARK = "(한 묶음)"
_ROW = re.compile(r"^\| (\d+) \| (.+) \|$")


def _item(root: Path, package: str, module: str) -> str | None:
    """모듈 → 항목(``package`` 바로 아래의 패키지 ``이름/`` 또는 모듈 ``이름``). 패키지 자신은 None."""
    parts = module.split(".")
    if len(parts) == 1:
        return None
    name = parts[1]
    return f"{name}/" if (root / package / name).is_dir() else name


def computed_layers(root: Path, package: str) -> dict[frozenset[str], int]:
    """항목 묶음(혼자인 항목은 크기 1) → 층. 간선은 모듈 수준 import 를 항목 단위로 접은 것, 묶음은 그
    그래프의 강결합 성분, 층은 묶음 그래프에서 아래로 가장 긴 경로의 길이(아무것도 import 하지 않으면 0)."""
    graph = build_graph(root, package)
    items = {_item(root, package, m) for m in graph.modules} - {None}
    edges: dict[str, set[str]] = {}
    for u, vs in graph.top.items():
        a = _item(root, package, u)
        for v in vs:
            b = _item(root, package, v)
            if a and b and a != b:
                edges.setdefault(a, set()).add(b)
    groups = [frozenset(c) for c in _sccs(items, edges)]
    group_of = {x: g for g in groups for x in g}
    below = {g: set() for g in groups}
    for a, bs in edges.items():
        for b in bs:
            if group_of[a] != group_of[b]:
                below[group_of[a]].add(group_of[b])

    @functools.cache
    def layer(g: frozenset[str]) -> int:
        return 1 + max((layer(d) for d in below[g]), default=-1)

    return {g: layer(g) for g in groups}


def documented_layers(text: str) -> tuple[dict[frozenset[str], int], list[str]]:
    """§3.1 표 → (항목 묶음 → 층, 두 번 적힌 항목). 행 하나가 층 하나이고, 끝이 ``(한 묶음)`` 인 행은 묶음
    하나, 아니면 항목마다 혼자다. 같은 층이 여러 행이어도 된다."""
    section = text[text.index("### 3.1 층") : text.index("### 3.2")]
    out: dict[frozenset[str], int] = {}
    seen: set[str] = set()
    twice: list[str] = []
    for line in section.splitlines():
        m = _ROW.match(line.strip())
        if not m:
            continue
        level, cell = int(m.group(1)), m.group(2).strip()
        names = re.findall(r"`([^`]+)`", cell)
        twice += [n for n in names if n in seen]
        seen.update(names)
        if cell.endswith(BUNDLE_MARK):
            out[frozenset(names)] = level
        else:
            out.update({frozenset({n}): level for n in names})
    return out, twice


def _fmt(group: frozenset[str]) -> str:
    return " · ".join(f"`{n}`" for n in sorted(group))


def layer_table_problems(
    documented: dict[frozenset[str], int], computed: dict[frozenset[str], int]
) -> list[str]:
    """표와 계산의 차이를 종류별 문장으로 — 빠진 항목·없는 항목·묶음 다름·층 다름."""
    doc_group = {n: g for g in documented for n in g}
    calc_group = {n: g for g in computed for n in g}
    problems = [
        f"표에 없는 항목: `{n}` (계산 {computed[calc_group[n]]}층)"
        for n in sorted(calc_group.keys() - doc_group.keys())
    ]
    problems += [
        f"표에만 있는 항목(agent_cli 에 없다): `{n}`"
        for n in sorted(doc_group.keys() - calc_group.keys())
    ]
    both = sorted(doc_group.keys() & calc_group.keys())
    bundles = {
        (doc_group[n], calc_group[n])
        for n in both
        if doc_group[n] != calc_group[n]
        and (len(doc_group[n]) > 1 or len(calc_group[n]) > 1)
    }
    problems += [
        f"묶음이 다르다: 표 {_fmt(d)} / 계산 {_fmt(c)}"
        for d, c in sorted(bundles, key=lambda dc: (sorted(dc[1]), sorted(dc[0])))
    ]
    problems += [
        f"층이 다르다: `{n}` 표 {documented[doc_group[n]]}층 / 계산 {computed[calc_group[n]]}층"
        for n in both
        if doc_group[n] == calc_group[n]
        and documented[doc_group[n]] != computed[calc_group[n]]
    ]
    return problems


def test_layer_table_matches_the_import_graph():
    documented, twice = documented_layers(DOC.read_text(encoding="utf-8"))
    assert not twice, f"docs/ARCHITECTURE.md §3.1 표에 두 번 적힌 항목: {twice}"
    problems = layer_table_problems(documented, computed_layers(REPO, "agent_cli"))
    assert not problems, (
        "docs/ARCHITECTURE.md §3.1 층 표가 모듈 수준 import 그래프와 다르다 — 표를 계산 결과로 고친다"
        "(정의는 표 위 문장):\n" + "\n".join("  " + p for p in problems)
    )


def test_layer_table_check_names_each_kind_of_mismatch():
    computed = {
        frozenset({"a"}): 0,
        frozenset({"b/", "c"}): 1,
        frozenset({"d"}): 2,
        frozenset({"e"}): 0,
    }
    documented = {
        frozenset({"a"}): 1,
        frozenset({"b/"}): 1,
        frozenset({"c"}): 1,
        frozenset({"d"}): 2,
        frozenset({"gone"}): 0,
    }
    assert layer_table_problems(documented, computed) == [
        "표에 없는 항목: `e` (계산 0층)",
        "표에만 있는 항목(agent_cli 에 없다): `gone`",
        "묶음이 다르다: 표 `b/` / 계산 `b/` · `c`",
        "묶음이 다르다: 표 `c` / 계산 `b/` · `c`",
        "층이 다르다: `a` 표 1층 / 계산 0층",
    ]


def test_documented_layers_reads_rows_and_bundles():
    text = (
        "### 3.1 층\n\n| 층 | 항목 |\n|----|------|\n"
        "| 1 | `x` · `y/` (한 묶음) |\n| 1 | `z` |\n| 0 | `w` · `z` |\n### 3.2\n"
    )
    assert documented_layers(text) == (
        {frozenset({"x", "y/"}): 1, frozenset({"z"}): 0, frozenset({"w"}): 0},
        ["z"],
    )


def test_computed_layers_on_a_small_package(tmp_path):
    _write(
        tmp_path,
        {
            "pk/__init__.py": "",
            "pk/leaf.py": "",
            "pk/one/__init__.py": "",
            "pk/one/a.py": "from pk import leaf\nfrom pk.two import b\n",
            "pk/two/__init__.py": "",
            "pk/two/b.py": "def f():\n    pass\n",
            "pk/two/c.py": "from pk.one import a\n",
            "pk/top.py": "import pk.one.a\n\ndef g():\n    from pk import later\n",
            "pk/later.py": "from pk import top\n",
        },
    )
    # one/ 과 two/ 는 패키지 단위로 서로 물린다(모듈 단위로는 a → b, c → a 라 순환이 없다) — 한 묶음.
    # later → top 은 모듈 수준, top → later 는 함수 안이라 간선이 아니다.
    assert computed_layers(tmp_path, "pk") == {
        frozenset({"leaf"}): 0,
        frozenset({"one/", "two/"}): 1,
        frozenset({"top"}): 2,
        frozenset({"later"}): 3,
    }


# ── 도우미 자체 ──────────────────────────────────────────────


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, src in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")


def test_helper_detects_module_level_cycle(tmp_path):
    _write(
        tmp_path,
        {
            "pk/__init__.py": "",
            "pk/a.py": "from pk import b\n",
            "pk/b.py": "try:\n    import pk.a\nexcept ImportError:\n    pass\n",
            "pk/c.py": "class K:\n    from pk.a import x\n",
        },
    )
    g = build_graph(tmp_path, "pk")
    assert g.top_cycles() == [["pk.a", "pk.b"]]
    assert g.top["pk.c"] == {"pk.a"}


def test_helper_skips_type_checking_block(tmp_path):
    _write(
        tmp_path,
        {
            "pk/__init__.py": "",
            "pk/a.py": "from pk import b\n",
            "pk/b.py": (
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    from pk import a\n"
                "else:\n"
                "    from pk import c\n"
            ),
            "pk/c.py": "",
        },
    )
    g = build_graph(tmp_path, "pk")
    assert g.top_cycles() == []
    assert g.top["pk.b"] == {"pk.c"}


def test_helper_tells_cycle_avoiding_lazy_from_others(tmp_path):
    _write(
        tmp_path,
        {
            "pk/__init__.py": "",
            "pk/low.py": "def f():\n    from pk import high\n    from pk import leaf\n",
            "pk/high.py": "from pk import low\n",
            "pk/leaf.py": "",
            "pk/both.py": "from pk import leaf\n\ndef g():\n    from pk import leaf\n",
        },
    )
    g = build_graph(tmp_path, "pk")
    assert g.lazy_edges() == {("pk.low", "pk.high"), ("pk.low", "pk.leaf")}
    assert g.cycle_avoiding_lazy() == {("pk.low", "pk.high")}
    assert g.top["pk.both"] == {"pk.leaf"} and g.lazy["pk.both"] == set()


def test_helper_parent_package_edges(tmp_path):
    _write(
        tmp_path,
        {
            "pk/__init__.py": "",
            "pk/sub/__init__.py": "",
            "pk/sub/deep.py": "from pk.sub import sibling\nfrom . import other\n",
            "pk/sub/sibling.py": "",
            "pk/sub/other.py": "",
            "pk/user.py": "import pk.sub.deep\nfrom pk.sub import NAME\n",
        },
    )
    g = build_graph(tmp_path, "pk")
    # 부모 패키지로 가는 간선은 넣고, 자기 조상 패키지로 가는 간선은 뺀다
    assert g.top["pk.user"] == {"pk.sub", "pk.sub.deep"}
    assert g.top["pk.sub.deep"] == {"pk.sub.sibling", "pk.sub.other"}
