"""osdep 의 두 구현은 같은 이름·같은 인자 모양을 갖는다 (Windows 3단계).

`osdep/__init__.py` 는 OS 에 따라 `posix` 나 `windows` 를 고르고 같은 이름들을 재수출한다. 한쪽에만 이름을 더하거나
인자 모양을 바꾸면 다른 OS 에서 import·호출이 깨진다. **import 하지 않고 AST 로 읽는다** — Linux 에서 `windows.py`
를, Windows 에서 `posix.py` 를 import 하지 않기 위해서다.
"""

from __future__ import annotations

import ast
from pathlib import Path

OSDEP = Path(__file__).resolve().parent.parent / "agent_cli" / "osdep"


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _shape(args: ast.arguments) -> tuple:
    """인자 모양 — 이름과 종류(위치 전용·위치·*args·키워드 전용·**kwargs), 기본값이 있는 자리. 주석은 보지 않는다."""
    return (
        tuple(a.arg for a in args.posonlyargs),
        tuple(a.arg for a in args.args),
        args.vararg.arg if args.vararg else None,
        tuple(a.arg for a in args.kwonlyargs),
        args.kwarg.arg if args.kwarg else None,
        len(args.defaults),
        tuple(d is not None for d in args.kw_defaults),
    )


def public(path: Path) -> dict[str, tuple | None]:
    """모듈 수준의 공개 이름 → 함수면 인자 모양, 상수면 None. ``_`` 로 시작하는 이름은 뺀다."""
    out: dict[str, tuple | None] = {}
    for node in _tree(path).body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            out[node.name] = _shape(node.args)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and not t.id.startswith("_"):
                    out[t.id] = None
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and not node.target.id.startswith("_")
        ):
            out[node.target.id] = None
    return out


def exported(path: Path) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """`__init__` 의 ``__all__`` 과, 구현에서 가져오는 ``from agent_cli.osdep.<구현> import …`` 마다 (구현, 이름들)."""
    names: list[str] = []
    imports: list[tuple[str, list[str]]] = []
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
        ):
            names = [e.value for e in node.value.elts]
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
            "agent_cli.osdep."
        ):
            imports.append((node.module, [a.name for a in node.names]))
    return names, imports


def parity_problems(osdep: Path) -> list[str]:
    posix, windows = public(osdep / "posix.py"), public(osdep / "windows.py")
    names, imports = exported(osdep / "__init__.py")
    problems = [f"only in posix.py: {n}" for n in sorted(posix.keys() - windows.keys())]
    problems += [
        f"only in windows.py: {n}" for n in sorted(windows.keys() - posix.keys())
    ]
    problems += [
        f"{n}: posix.py {posix[n]} / windows.py {windows[n]}"
        for n in sorted(posix.keys() & windows.keys())
        if posix[n] != windows[n]
    ]
    if sorted(names) != sorted(posix.keys()):
        problems.append(f"__all__ is not the names of posix.py: {sorted(names)}")
    for module, got in imports:
        if sorted(got) != sorted(names):
            problems.append(f"__init__ imports from {module} other names than __all__")
    if sorted(m for m, _ in imports) != [
        "agent_cli.osdep.posix",
        "agent_cli.osdep.windows",
    ]:
        problems.append(f"__init__ imports from {sorted(m for m, _ in imports)}")
    return problems


def test_both_implementations_have_the_same_names_and_shapes():
    assert parity_problems(OSDEP) == []
    assert len(exported(OSDEP / "__init__.py")[0]) == 22


def _copy(tmp_path: Path) -> Path:
    dest = tmp_path / "osdep"
    dest.mkdir()
    for name in ("__init__.py", "posix.py", "windows.py"):
        (dest / name).write_text(
            (OSDEP / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    return dest


def test_a_name_in_one_implementation_only_is_caught(tmp_path):
    osdep = _copy(tmp_path)
    with (osdep / "windows.py").open("a", encoding="utf-8") as f:
        f.write("\n\ndef extra(x):\n    raise NotImplementedError\n")
    assert parity_problems(osdep) == ["only in windows.py: extra"]


def test_a_different_argument_shape_is_caught(tmp_path):
    osdep = _copy(tmp_path)
    path = osdep / "windows.py"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace(
            "def try_lock(fd: int, *, shared: bool)", "def try_lock(fd, shared)"
        ),
        encoding="utf-8",
    )
    (problem,) = parity_problems(osdep)
    assert problem.startswith("try_lock: posix.py")


def test_an_import_list_that_drifts_from_all_is_caught(tmp_path):
    osdep = _copy(tmp_path)
    path = osdep / "__init__.py"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("        try_lock,\n    )", "    )", 1), encoding="utf-8"
    )
    assert parity_problems(osdep) == [
        "__init__ imports from agent_cli.osdep.windows other names than __all__"
    ]
