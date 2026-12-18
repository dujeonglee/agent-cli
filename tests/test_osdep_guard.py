"""osdep 가드 — OS 마다 다른 일은 ``agent_cli/osdep`` 한 곳에서만 한다 (docs/ARCHITECTURE.md §2).

``agent_cli/osdep`` 밖에서 아래 표의 POSIX 이름을 쓰면 실패한다. AST 로만 본다. 이음매를 하나 옮길
때마다 그 이음매의 이름을 표에 더한다(1단계 순서: 3 잠금 → 2 셸 → 5 터미널 → 6 경로 → 4 신호 → 1 묶음).
"""

from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "agent_cli"
OSDEP = PKG / "osdep"

#: osdep 밖에서 import 하지 않는 모듈 — 이음매 3(파일 잠금)
FORBIDDEN_MODULES = frozenset({"fcntl"})
#: osdep 밖에서 쓰지 않는 ``모듈.이름`` — 이음매 3(파일 잠금)
FORBIDDEN_ATTRS = frozenset({("os", "pread")})


def _violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_MODULES:
                    found.append(f"{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if (
                node.level == 0
                and (node.module or "").split(".")[0] in FORBIDDEN_MODULES
            ):
                found.append(f"{node.lineno}: from {node.module} import …")
            for alias in node.names:
                if (node.module, alias.name) in FORBIDDEN_ATTRS:
                    found.append(
                        f"{node.lineno}: from {node.module} import {alias.name}"
                    )
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and (node.value.id, node.attr) in FORBIDDEN_ATTRS
        ):
            found.append(f"{node.lineno}: {node.value.id}.{node.attr}")
    return found


def test_os_specific_names_live_only_in_osdep():
    bad = []
    for path in sorted(PKG.rglob("*.py")):
        if OSDEP in path.parents:
            continue
        bad += [f"{path.relative_to(PKG.parent)}:{v}" for v in _violations(path)]
    assert not bad, (
        "OS 고유 이름은 agent_cli/osdep 안에서만 쓴다 — osdep 의 함수를 불러라:\n"
        + "\n".join(bad)
    )


def test_the_guard_sees_each_forbidden_shape(tmp_path):
    """가드가 실제로 잡는가 — 모양마다 하나씩."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import fcntl\n"
        "from fcntl import flock\n"
        "import os\n"
        "from os import pread\n"
        "os.pread(0, 1, 0)\n",
        encoding="utf-8",
    )
    assert _violations(sample) == [
        "1: import fcntl",
        "2: from fcntl import …",
        "4: from os import pread",
        "5: os.pread",
    ]


def test_osdep_imports_nothing_else_from_agent_cli():
    """osdep 은 맨 아래다 — ``agent_cli`` 의 다른 모듈을 import 하지 않는다(순환이 생길 수 없게)."""
    bad = []
    for path in sorted(OSDEP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                mod = node.module or ""
                if mod.startswith("agent_cli") and not mod.startswith(
                    "agent_cli.osdep"
                ):
                    bad.append(f"{path.name}:{node.lineno}: from {mod}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name
                    if name.startswith("agent_cli") and not name.startswith(
                        "agent_cli.osdep"
                    ):
                        bad.append(f"{path.name}:{node.lineno}: import {name}")
    assert not bad, "\n".join(bad)
