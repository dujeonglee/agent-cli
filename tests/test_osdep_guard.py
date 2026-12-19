"""osdep 가드 — OS 마다 다른 일은 ``agent_cli/osdep`` 한 곳에서만 한다 (docs/ARCHITECTURE.md §2).

``agent_cli/osdep`` 밖에서 아래 표의 POSIX 이름을 쓰면 실패한다. AST 로만 본다. 이음매를 하나 옮길
때마다 그 이음매의 이름을 표에 더한다(1단계 순서: 3 잠금 → 2 셸 → 5 터미널 → 6 경로 → 4 신호 → 1 묶음).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "agent_cli"
OSDEP = PKG / "osdep"

#: osdep 밖에서 import 하지 않는 모듈 — 이음매 3(파일 잠금), 이음매 5(터미널 입력)
FORBIDDEN_MODULES = frozenset({"fcntl", "termios", "select"})
#: osdep 밖에서 쓰지 않는 ``모듈.이름`` — 이음매 3(파일 잠금), 이음매 2(``shell=True`` 없이 셸을 부르는 길),
#: 이음매 5(터미널의 전경 프로세스 그룹), 이음매 4(스레드에 신호 보내기·기본 동작), 이음매 1(프로세스 묶음·끝내라는
#: 신호), 바꿔 넣기(``osdep.replace`` — Windows 는 동시에 덮으면 Access is denied). ``signal.signal`` 은 SIGINT 다루기(``main.py``·``loop/core.py``)에 남아 있어 금지하지 않는다.
FORBIDDEN_ATTRS = frozenset(
    {
        ("os", "pread"),
        ("asyncio", "create_subprocess_shell"),
        ("os", "system"),
        ("os", "popen"),
        ("os", "tcgetpgrp"),
        ("os", "getpgrp"),
        ("signal", "pthread_kill"),
        ("signal", "SIG_DFL"),
        ("os", "killpg"),
        ("signal", "SIGTERM"),
        ("signal", "SIGKILL"),
        ("os", "replace"),
    }
)
#: osdep 밖의 호출에 주지 않는 키워드 — 이음매 1(묶음으로 띄우기는 ``osdep.group_popen_kwargs``)
FORBIDDEN_KEYWORDS = frozenset({"start_new_session"})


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
    거짓 아닌 값으로 주는 호출은 ``executable=`` 을 함께 준다(띄우는 인자는 ``osdep.shell_args`` 에서)."""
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


def _keyword_violations(path: Path) -> list[str]:
    """`FORBIDDEN_KEYWORDS` — 호출에 그 키워드를 주는 곳."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [
        f"{node.lineno}: {k.arg}="
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for k in node.keywords
        if k.arg in FORBIDDEN_KEYWORDS
    ]


_MODE = re.compile(r"[rwxabt+]+")  # 파일 모드의 글자
_OPEN_KWS = frozenset(
    {"mode", "buffering", "encoding", "errors", "newline"}
)  # Path.open 의 인자


def _mode_str(node) -> str | None:
    """파일 모드로 읽히는 문자열 상수(``"r"``·``"wb"``…) — 아니면 None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value if _MODE.fullmatch(node.value) else None
    return None


def _file_open(node: ast.Call) -> str | None:
    """파일 열기면 그 모드(없으면 ``"r"``), 아니면 None. 파일 열기로 보는 것: 내장 ``open(…)``, ``os.fdopen(fd, mode)``,
    그리고 ``X.open(…)`` 가운데 첫 위치 인자가 파일 모드 문자열이거나 위치 인자 없이 ``Path.open`` 의 키워드만 주는 것.
    그 밖의 ``.open(x)`` 는 다른 메서드다. ``open(os.devnull, …)`` 는 글자를 담지 않아 None."""
    kws = {k.arg: k.value for k in node.keywords}
    fn = node.func
    name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
    mode: str | None = None
    if isinstance(fn, ast.Name) and name == "open":
        first = node.args[0] if node.args else None
        if (
            isinstance(first, ast.Attribute)
            and isinstance(first.value, ast.Name)
            and (first.value.id, first.attr) == ("os", "devnull")
        ):
            return None
        mode = _mode_str(node.args[1]) if len(node.args) > 1 else None
    elif isinstance(fn, ast.Attribute) and name == "fdopen":
        mode = _mode_str(node.args[1]) if len(node.args) > 1 else None
    elif (
        isinstance(fn, ast.Attribute)
        and name == "open"
        and not (isinstance(fn.value, ast.Name) and fn.value.id == "os")
    ):
        if node.args and _mode_str(node.args[0]) is not None:
            mode = _mode_str(node.args[0])
        elif not (not node.args and set(kws) <= _OPEN_KWS):
            return None
    else:
        return None
    if "mode" in kws:
        mode = _mode_str(kws["mode"])
    return mode or "r"


def _newline_violations(path: Path) -> list[str]:
    """3단계 — 글자 모드로 쓰는 곳은 모두 ``newline="\\n"``(OS 와 무관 — `osdep` 을 거치지 않는다). ``X.write_text(…)``, 그리고
    쓰기·덧붙이기·만들기 모드(``w``·``a``·``x``·``+``)의 글자 모드 파일 열기(:func:`_file_open`)에 ``newline`` 이 없으면."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if any(k.arg == "newline" for k in node.keywords):
            continue
        fn = node.func
        if isinstance(fn, ast.Attribute) and fn.attr == "write_text":
            found.append((node.lineno, "write_text() without newline"))
            continue
        mode = _file_open(node)
        if mode is not None and "b" not in mode and set(mode) & set("wax+"):
            found.append(
                (node.lineno, f"{ast.unparse(fn)}() writes text without newline")
            )
    return [f"{line}: {what}" for line, what in sorted(found)]


def _encoding_violations(path: Path) -> list[str]:
    """2단계 — 글자 입출력은 인코딩을 적는다(우리가 쓴 파일은 ``"utf-8"``, 그 밖은 ``osdep.TEXT_ENCODING``).

    - ``X.read_text(…)``·``X.write_text(…)``: ``encoding`` 이 없으면(키워드로도 자리로도).
    - 파일 열기: 내장 ``open(…)``, ``os.fdopen(fd, mode)``, 그리고 ``X.open(…)`` 가운데 첫 위치 인자가 파일 모드 문자열이거나,
      위치 인자 없이 ``Path.open`` 의 키워드(``mode``·``buffering``·``encoding``·``errors``·``newline``)만 주는 것(없어도 된다). 그 밖의 ``.open(x)`` 는 다른 메서드다(``actor.open``·``kind.open``·
      ``session.open``·``self._book.open``·``Image.open``·``webbrowser.open``·``os.open``). 모드에 ``b`` 가 없으면 글자 —
      ``encoding`` 이 있어야 한다. ``open(os.devnull, …)`` 는 글자를 담지 않아 넘긴다.
    - ``subprocess.<함수>(…)`` 가 ``text=``·``universal_newlines=`` 를 참으로 주면 ``encoding`` 이 있어야 한다(다른 함수의
      ``text=`` 인자는 글이지 모드가 아니다)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        kws = {k.arg: k.value for k in node.keywords}
        has_enc = "encoding" in kws
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
        if isinstance(fn, ast.Attribute) and name in ("read_text", "write_text"):
            slot = 0 if name == "read_text" else 1  # 자리로 준 encoding
            if not has_enc and len(node.args) <= slot:
                found.append((node.lineno, f"{name}() without encoding"))
            continue
        mode = _file_open(node)
        if mode is not None:
            if "b" not in mode and not has_enc:
                found.append(
                    (node.lineno, f"{ast.unparse(fn)}() in text mode without encoding")
                )
            continue
        text = kws.get("text", kws.get("universal_newlines"))
        if (
            isinstance(fn, ast.Attribute)
            and isinstance(fn.value, ast.Name)
            and fn.value.id == "subprocess"
            and text is not None
            and not (isinstance(text, ast.Constant) and not text.value)
            and not has_enc
        ):
            found.append((node.lineno, "text= without encoding"))
    return [f"{line}: {what}" for line, what in sorted(found)]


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
            + _keyword_violations(path)
            + _encoding_violations(path)
            + _newline_violations(path)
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
        "os.pread(0, 1, 0)\n"
        "os.replace('a', 'b')\n",
        encoding="utf-8",
    )
    assert _violations(sample) == [
        "1: import fcntl",
        "2: from fcntl import …",
        "4: from os import pread",
        "5: os.pread",
        "6: os.replace",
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
    assert _confine._writes_a_file(f"x > {fake}")
    monkeypatch.setattr(osdep, "is_device", lambda written, resolved: written == fake)
    assert not _confine._writes_a_file(f"x > {fake}")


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


def test_the_guard_sees_each_signal_shape(tmp_path):
    """이음매 4·1 — 스레드에 신호 보내기, 끝내라는 신호와 기본 동작, 묶음 신호는 어느 파일에서나. ``signal.signal``
    자체는 SIGINT 다루기에 남아 있어 잡지 않는다."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os, signal\n"
        "signal.pthread_kill(1, 15)\n"
        'getattr(signal, "pthread_kill", None)\n'
        "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
        "os.killpg(7, signal.SIGKILL)\n"
        'getattr(os, "killpg", None)\n'
        "signal.signal(signal.SIGINT, None)\n",
        encoding="utf-8",
    )
    assert sorted(_violations(sample)) == [
        "2: signal.pthread_kill",
        "3: signal.pthread_kill",
        "4: signal.SIGTERM",
        "4: signal.SIG_DFL",
        "5: os.killpg",
        "5: signal.SIGKILL",
        "6: os.killpg",
    ]


def test_the_guard_sees_a_process_group_keyword(tmp_path):
    """이음매 1 — 호출의 ``start_new_session=`` 키워드(묶음으로 띄우기는 osdep 의 것)."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import subprocess\n"
        'subprocess.Popen("x", shell=True, executable=None, start_new_session=True)\n'
        'subprocess.Popen("x", shell=True, executable=None)\n',
        encoding="utf-8",
    )
    assert _keyword_violations(sample) == ["2: start_new_session="]


def test_the_guard_sees_each_text_io_shape(tmp_path):
    """2단계 — 모양마다 하나씩, 그리고 지나가는 것(인코딩을 적은 것·이진·다른 open 메서드·os.devnull)."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os, subprocess\n"
        "from pathlib import Path\n"
        "p = Path('x')\n"
        "p.read_text()\n"  # 4
        "p.read_text(errors='replace')\n"  # 5
        "p.write_text('a')\n"  # 6
        "open('f')\n"  # 7
        "open('f', 'w')\n"  # 8
        "p.open('a')\n"  # 9
        "p.open()\n"  # 10
        "os.fdopen(3, 'w')\n"  # 11
        "subprocess.run(['x'], text=True)\n"  # 12
        "subprocess.run(['x'], universal_newlines=True)\n"  # 13
        "p.read_text(encoding='utf-8')\n"
        "p.read_text('utf-8')\n"
        "p.write_text('a', encoding=None)\n"
        "open('f', 'rb')\n"
        "p.open('wb')\n"
        "p.open(mode='rb')\n"
        "os.fdopen(3, 'wb')\n"
        "open(os.devnull, 'w')\n"
        "open('f', 'w', encoding='utf-8')\n"
        "subprocess.run(['x'], text=True, encoding=None)\n"
        "subprocess.run(['x'], text=False)\n"
        "subprocess.run(['x'], capture_output=True)\n"
        "actor.open(got)\n"
        "deliver('main', text='report')\n"
        "session.open('http://x', budget=1)\n"
        "os.open('f', os.O_RDONLY)\n"
        "p.open(encoding='utf-8')\n"
        "p.open(errors='replace')\n",
        encoding="utf-8",
    )
    assert (
        _encoding_violations(sample)
        == [
            "4: read_text() without encoding",
            "5: read_text() without encoding",
            "6: write_text() without encoding",
            "7: open() in text mode without encoding",
            "8: open() in text mode without encoding",
            "9: p.open() in text mode without encoding",
            "10: p.open() in text mode without encoding",
            "11: os.fdopen() in text mode without encoding",
            "12: text= without encoding",
            "13: text= without encoding",
            "31: p.open() in text mode without encoding",  # 위치 인자 없는 Path.open 의 errors= 만
        ]
    )


def test_the_guard_sees_each_text_write_shape(tmp_path):
    """3단계 — 글자 모드로 쓰는 모양마다 하나씩, 그리고 지나가는 것(newline 을 적은 것·읽기·이진·os.devnull·다른 open)."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "p = Path('x')\n"
        "p.write_text('a', encoding='utf-8')\n"  # 4
        "open('f', 'w', encoding='utf-8')\n"  # 5
        "open('f', 'a', encoding='utf-8')\n"  # 6
        "p.open('x', encoding='utf-8')\n"  # 7
        "os.fdopen(3, 'w', encoding='utf-8')\n"  # 8
        "open('f', 'r+', encoding='utf-8')\n"  # 9
        "p.open(mode='w', encoding='utf-8')\n"  # 10
        "p.write_text('a', encoding='utf-8', newline='\\n')\n"
        "open('f', 'w', encoding='utf-8', newline='\\n')\n"
        "open('f', encoding='utf-8')\n"
        "p.open(encoding='utf-8')\n"
        "open('f', 'wb')\n"
        "os.fdopen(3, 'ab')\n"
        "open(os.devnull, 'w')\n"
        "actor.open(got)\n",
        encoding="utf-8",
    )
    assert _newline_violations(sample) == [
        "4: write_text() without newline",
        "5: open() writes text without newline",
        "6: open() writes text without newline",
        "7: p.open() writes text without newline",
        "8: os.fdopen() writes text without newline",
        "9: open() writes text without newline",
        "10: p.open() writes text without newline",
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
