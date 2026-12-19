"""osdep 가드 — OS 마다 다른 일은 ``agent_cli/osdep`` 한 곳에서만 한다 (docs/ARCHITECTURE.md §2).

``agent_cli/osdep`` 밖에서 아래 표의 POSIX 이름을 쓰면 실패한다. AST 로만 본다. 이음매를 하나 옮길
때마다 그 이음매의 이름을 표에 더한다(1단계 순서: 3 잠금 → 2 셸 → 5 터미널 → 6 경로 → 4 신호 → 1 묶음).
"""

from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "agent_cli"
OSDEP = PKG / "osdep"

#: osdep 밖에서 import 하지 않는 모듈 — 이음매 3(파일 잠금), 이음매 5(터미널 입력)
FORBIDDEN_MODULES = frozenset({"fcntl", "termios", "select"})
#: osdep 밖에서 쓰지 않는 ``모듈.이름`` — 이음매 3(파일 잠금), 이음매 2(``shell=True`` 없이 셸을 부르는 길),
#: 이음매 5(터미널의 전경 프로세스 그룹), 이음매 4(스레드에 신호 보내기)
FORBIDDEN_ATTRS = frozenset(
    {
        ("os", "pread"),
        ("asyncio", "create_subprocess_shell"),
        ("os", "system"),
        ("os", "popen"),
        ("os", "tcgetpgrp"),
        ("os", "getpgrp"),
        ("signal", "pthread_kill"),
    }
)
#: 파일 하나 안에서만 쓰지 않는 ``모듈.이름`` — 이음매 4(끝내라는 신호). ``signal.SIGTERM`` 은 이음매 1(프로세스
#: 묶음)의 지점이 ``jobs.py``·``tools/shell.py`` 에 남아 있어 전체 금지는 이음매 1 에서 건다 — 그때까지 이 파일만.
FILE_FORBIDDEN_ATTRS: dict[str, frozenset[tuple[str, str]]] = {
    "terminate.py": frozenset(
        {("signal", "SIGTERM"), ("signal", "SIG_DFL"), ("signal", "signal")}
    ),
}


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
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in ("getattr", "hasattr")
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and isinstance(node.args[1], ast.Constant)
            and (node.args[0].id, node.args[1].value) in FORBIDDEN_ATTRS
        ):
            # 이름을 글자로 꺼내는 모양 — `getattr(os, "tcgetpgrp", None)`
            found.append(f"{node.lineno}: {node.args[0].id}.{node.args[1].value}")
    return found


def _shell_violations(path: Path) -> list[str]:
    """이음매 2 — 셸을 고르는 일은 osdep 의 것이다: ``shutil.which("bash")`` 를 부르지 않고, ``shell=`` 을
    거짓 아닌 값으로 주는 호출은 ``executable=`` 을 함께 준다(값은 ``osdep.shell_executable`` 에서)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
        if (
            name == "which"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "bash"
        ):
            found.append(f'{node.lineno}: which("bash")')
        kws = {k.arg: k.value for k in node.keywords}
        shell = kws.get("shell")
        if (
            shell is not None
            and not (isinstance(shell, ast.Constant) and not shell.value)
            and "executable" not in kws
        ):
            found.append(f"{node.lineno}: shell= without executable=")
    return sorted(found, key=lambda s: int(s.split(":")[0]))


#: OS 를 묻는 식 — 이음매 6. osdep 밖에서 0건이어야 한다(허용 목록의 자리만 빼고).
OS_QUERIES = frozenset({("sys", "platform"), ("os", "name"), ("platform", "system")})
#: OS 를 묻지만 분기하지 않고 **보여 주기만** 하는 자리 — ``파일(패키지 기준) → 식``. Environment 절의
#: ``- Platform:`` 줄이 OS 이름을 모델에게 보여 준다.
OS_QUERY_ALLOWED = frozenset({("prompts/system_prompt.py", "platform.system")})


def _os_query_violations(path: Path) -> list[str]:
    """이음매 6 — ``sys.platform``·``os.name``·``platform.system`` (속성으로든 ``from … import`` 로든)."""
    rel = path.relative_to(PKG).as_posix() if PKG in path.parents else path.name
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and (node.value.id, node.attr) in OS_QUERIES
        ):
            found.append((node.lineno, f"{node.value.id}.{node.attr}"))
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for alias in node.names:
                if (node.module, alias.name) in OS_QUERIES:
                    found.append((node.lineno, f"{node.module}.{alias.name}"))
    return [
        f"{line}: {expr}"
        for line, expr in sorted(found)
        if (rel, expr) not in OS_QUERY_ALLOWED
    ]


def _file_violations(path: Path) -> list[str]:
    """`FILE_FORBIDDEN_ATTRS` — 그 파일 안의 ``모듈.이름`` (속성으로든 ``from … import`` 로든)."""
    rel = path.relative_to(PKG).as_posix() if PKG in path.parents else path.name
    banned = FILE_FORBIDDEN_ATTRS.get(rel)
    if not banned:
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and (node.value.id, node.attr) in banned
        ):
            found.append((node.lineno, f"{node.value.id}.{node.attr}"))
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for alias in node.names:
                if (node.module, alias.name) in banned:
                    found.append((node.lineno, f"{node.module}.{alias.name}"))
    return [f"{line}: {expr}" for line, expr in sorted(found)]


def test_os_specific_names_live_only_in_osdep():
    bad = []
    for path in sorted(PKG.rglob("*.py")):
        if OSDEP in path.parents:
            continue
        bad += [
            f"{path.relative_to(PKG.parent)}:{v}"
            for v in _violations(path)
            + _shell_violations(path)
            + _os_query_violations(path)
            + _file_violations(path)
        ]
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


def test_the_guard_sees_each_shell_shape(tmp_path):
    """이음매 2 의 모양마다 하나씩 — 그리고 ``executable=`` 을 준 것·``shell=False`` 는 지나간다."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import asyncio, os, shutil, subprocess\n"
        'shutil.which("bash")\n'
        'subprocess.run("x", shell=True)\n'
        'subprocess.run("x", shell=True, executable=None)\n'
        'subprocess.run(["x"], shell=False)\n'
        'os.system("x")\n'
        'os.popen("x")\n'
        'asyncio.create_subprocess_shell("x")\n',
        encoding="utf-8",
    )
    assert _shell_violations(sample) + _violations(sample) == [
        '2: which("bash")',
        "3: shell= without executable=",
        "6: os.system",
        "7: os.popen",
        "8: asyncio.create_subprocess_shell",
    ]


def test_the_guard_sees_each_os_query(tmp_path):
    """이음매 6 의 모양마다 하나씩 — 허용 목록 밖의 파일이면 ``platform.system`` 도 잡는다."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os, platform, sys\n"
        "from sys import platform as p\n"
        'sys.platform == "darwin"\n'
        'os.name == "nt"\n'
        "platform.system()\n",
        encoding="utf-8",
    )
    assert _os_query_violations(sample) == [
        "2: sys.platform",
        "3: sys.platform",
        "4: os.name",
        "5: platform.system",
    ]


def test_path_policy_values_come_from_osdep(monkeypatch, tmp_path):
    """`_confine` 의 임시 폴더 후보와 장치 의사파일 값은 osdep 의 것을 부를 때 읽는다(글자 가드 대신)."""
    from agent_cli import osdep
    from agent_cli.tools import _confine

    monkeypatch.setattr(osdep, "system_temp_dirs", lambda: (str(tmp_path),))
    assert _confine.temp_roots() == frozenset({tmp_path.resolve()})
    fake = "/nowhere/fake-device"
    assert not _confine._device_pass(fake, Path(fake))
    monkeypatch.setattr(osdep, "DEVICE_PATHS", frozenset({fake}))
    assert _confine._device_pass(fake, Path(fake))


def test_the_guard_sees_each_terminal_shape(tmp_path):
    """이음매 5 의 모양마다 하나씩."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os\n"
        "import select\n"
        "import termios\n"
        "from select import select as s\n"
        "os.tcgetpgrp(0) == os.getpgrp()\n"
        'getattr(os, "tcgetpgrp", None)\n',
        encoding="utf-8",
    )
    assert sorted(_violations(sample)) == [
        "2: import select",
        "3: import termios",
        "4: from select import …",
        "5: os.getpgrp",
        "5: os.tcgetpgrp",
        "6: os.tcgetpgrp",
    ]


def test_the_guard_sees_each_terminate_shape(tmp_path):
    """이음매 4 — ``signal.pthread_kill`` 은 어느 파일에서나, SIGTERM 다루기는 ``terminate.py`` 안에서."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import signal\n"
        "signal.pthread_kill(1, 15)\n"
        'getattr(signal, "pthread_kill", None)\n'
        "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n",
        encoding="utf-8",
    )
    assert sorted(_violations(sample)) == [
        "2: signal.pthread_kill",
        "3: signal.pthread_kill",
    ]
    assert _file_violations(sample) == []  # 파일 단위 금지는 terminate.py 에만
    term = tmp_path / "terminate.py"
    term.write_text(sample.read_text(encoding="utf-8"), encoding="utf-8")
    assert _file_violations(term) == [
        "4: signal.SIGTERM",
        "4: signal.SIG_DFL",
        "4: signal.signal",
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
