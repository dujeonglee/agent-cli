"""사용자 표면은 영어 하나 (v10.62.0).

웹 정적 파일의 **코드 안** 문자열(라벨·툴팁·placeholder·상태 줄)에 한글이 다시
섞이는 것을 막는다. 주석은 작업 언어라 한글 그대로 둔다 — 검사는 주석을
벗긴 뒤의 본문에만 건다. 검사기는 거칠다(문자열 안의 ``//`` 를 주석으로
오인할 수 있다) — 그 경우 실제 코드가 아니라 문구를 고쳐 피한다.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "agent_cli" / "web" / "static"
# v10.116.0: 프런트가 js/ 모듈로 나뉘었다 — 정적 파일 전부를 본다(새 모듈이 생겨도 빠지지 않게).
_STATIC_FILES = ["index.html", "style.css", "app.js"] + sorted(
    f"js/{p.name}" for p in (STATIC / "js").glob("*.js")
)
HANGUL = re.compile(r"[가-힣]")


def strip_js_comments(text: str) -> list[str]:
    """줄마다 ``//``·``/* */`` 주석을 벗긴 본문."""
    out: list[str] = []
    in_block = False
    for line in text.splitlines():
        code = ""
        j = 0
        while j < len(line):
            if in_block:
                k = line.find("*/", j)
                if k < 0:
                    j = len(line)
                else:
                    in_block = False
                    j = k + 2
                continue
            if line.startswith("/*", j):
                in_block = True
                j += 2
                continue
            if line.startswith("//", j):
                break
            code += line[j]
            j += 1
        out.append(code)
    return out


def strip_html_comments(text: str) -> list[str]:
    stripped = re.sub(
        r"<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.DOTALL
    )
    return stripped.splitlines()


def _hangul_lines(lines: list[str]) -> list[str]:
    return [
        f"{i}: {ln.strip()[:120]}" for i, ln in enumerate(lines, 1) if HANGUL.search(ln)
    ]


def test_static_file_list_covers_modules():
    assert len(_STATIC_FILES) > 4 and "js/channels.js" in _STATIC_FILES


@pytest.mark.parametrize("name", _STATIC_FILES)
def test_web_static_has_no_korean_outside_comments(name):
    stripper = strip_html_comments if name.endswith(".html") else strip_js_comments
    hits = _hangul_lines(stripper((STATIC / name).read_text(encoding="utf-8")))
    assert not hits, f"{name}: Korean in user-facing code — " + "; ".join(hits[:5])


def test_strippers_keep_comments_out_and_code_in():
    js = 'a = "ok"; // 주석\n/* 블록\n 주석 */ b = "본문";\n'
    assert _hangul_lines(strip_js_comments(js)) == ['3: b = "본문";']
    html = "<!-- 주석 -->\n<p>본문</p>\n<!--\n 여러 줄\n-->\n"
    assert _hangul_lines(strip_html_comments(html)) == ["2: <p>본문</p>"]


# ── CLI 도움말 (v10.127.5) ────────────────────────────────────────────
# `agent-cli mcp --help` 에 한글 docstring 이 그대로 나왔다. 정적으로 docstring 을 긁지
# 않고 typer 가 실제로 보여 주는 `--help` 출력을 명령 트리 전부에서 뽑아 본다 —
# 숨긴 명령·하위 그룹·옵션 help 까지(typer 가 무엇을 고르는지가 기준이다).


def _cli_command_paths() -> list[list[str]]:
    from typer.main import get_command

    from agent_cli.main import app

    def walk(cmd, path):
        yield path
        for name, sub in sorted((getattr(cmd, "commands", None) or {}).items()):
            yield from walk(sub, [*path, name])

    return list(walk(get_command(app), []))


def test_cli_command_tree_is_walked():
    paths = {" ".join(p) for p in _cli_command_paths()}
    assert {"", "run", "web", "sessions", "mcp", "mcp add", "mcp remove"} <= paths


@pytest.mark.parametrize(
    "path", _cli_command_paths(), ids=lambda p: " ".join(p) or "(root)"
)
def test_cli_help_has_no_korean(path, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from agent_cli.main import app

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    r = CliRunner().invoke(app, [*path, "--help"])
    assert r.exit_code == 0, r.output
    # typer 는 GITHUB_ACTIONS 가 있으면 도움말에 색을 강제한다 — `--help` 가
    # `-` 와 `-help` 로 따로 칠해져 평문 비교가 CI 에서만 빗나간다.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", r.output)
    assert "--help" in plain
    hits = [ln.strip() for ln in plain.splitlines() if HANGUL.search(ln)]
    assert not hits, f"agent-cli {' '.join(path)} --help: " + "; ".join(hits[:5])
    # 프런트엔드가 없던 때의 문단("Phase A scope … Phase B")이 web --help 에 남아 있었다.
    flat = " ".join(plain.split())
    assert "Phase A" not in flat and "Phase B" not in flat, flat


# ── 서버 파이썬 문자열 (v10.177.18) ────────────────────────────────────
# 서버가 SSE 로 화면에 보내는 글(`note_next` 배지 등)은 정적 파일도 CLI 도움말도 아니라 위 두 검사 밖이었다 —
# `shell` 의 🔓 배지가 한글로 샜다. 독스트링·맨 문자열 문장(주석 대용)을 뺀 문자열 상수 전부를 본다.
# 사람 표면이 아닌 한글은 아래 허용 목록 넷만 — (파일, 그 문자열을 품은 이름) 으로 좁힌다.

PACKAGE = Path(__file__).resolve().parents[1] / "agent_cli"

#: (agent_cli 아래 파일, 품은 이름들) → 사람 표면이 아닌 까닭
PY_HANGUL_ALLOWED = {
    (
        "browser.py",
        ("CHALLENGE_MARKERS",),
    ): "bot-check patterns matched against page text",
    ("monitor/registry.py", ("_log_delivery_failure",)): "debug log line",
    (
        "render/web.py",
        ("REPLAY_CONTRACT", "REPLAY_LIVE_ONLY"),
    ): "replay contract table notes",
    ("code_index/builder.py", ("SQLITE_SCHEMA",)): "SQL comments in the index schema",
}


def _py_hangul_strings(path: Path) -> list[tuple[str, int]]:
    """(품은 이름, 줄) — 독스트링·맨 문자열 문장 밖의 한글 문자열 상수. 품은 이름은 가장 안쪽의
    함수·클래스·대입 대상(맨 위면 "")."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[tuple[str, int]] = []

    def visit(node: ast.AST, owner: str) -> None:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return  # 독스트링·맨 문자열 문장
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            owner = node.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            owner = names[0] if names else owner
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and HANGUL.search(node.value)
        ):
            out.append((owner, node.lineno))
        for child in ast.iter_child_nodes(node):
            visit(child, owner)

    visit(tree, "")
    return out


def _py_hangul_hits() -> list[str]:
    hits = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        allowed = {
            name for (f, names) in PY_HANGUL_ALLOWED if f == rel for name in names
        }
        hits += [
            f"{rel}:{line} ({owner or 'module'})"
            for owner, line in _py_hangul_strings(path)
            if owner not in allowed
        ]
    return hits


def test_python_strings_have_no_korean_outside_the_allowed():
    hits = _py_hangul_hits()
    assert hits == [
        "tools/shell.py:165 (confirm_dangerous)",
        "tools/shell.py:165 (confirm_dangerous)",
    ]


def test_python_allowed_entries_still_hold_korean():
    """허용 목록이 낡으면 지운다 — 각 항목의 이름이 아직 한글을 품는다."""
    for rel, names in PY_HANGUL_ALLOWED:
        owners = {owner for owner, _ in _py_hangul_strings(PACKAGE / rel)}
        assert set(names) <= owners, (rel, names, owners)


def test_python_scan_skips_docstrings_and_comment_strings(tmp_path):
    src = tmp_path / "m.py"
    src.write_text(
        '"""모듈 설명"""\n'
        "def f():\n"
        '    """함수 설명"""\n'
        '    "맨 문장"\n'
        '    return "본문"\n'
        'X = ("a", "값")\n',
        encoding="utf-8",
    )
    assert _py_hangul_strings(src) == [("f", 5), ("X", 6)]
