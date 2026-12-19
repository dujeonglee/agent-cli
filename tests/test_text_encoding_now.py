"""글자 입출력의 인코딩 — 지금 값 고정 (2단계 과제 10).

사용자의 소스와 다른 프로그램의 출력을 글자로 읽는 열두 곳은 인코딩을 정하지 않는다(로캘의 인코딩). POSIX 에서는
그 값이 바뀌지 않아야 한다 — 넘어가는 ``encoding`` 이 지금은 없고(``None`` 과 같다), `osdep` 으로 옮긴 뒤에도
``None`` 이다. 프로그램은 띄우지 않고 ``subprocess.run``·``Path.read_text`` 에 넘어간 인자만 본다.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest
from typer.testing import CliRunner

from agent_cli import osdep
from agent_cli.code_index import preproc
from agent_cli.code_index.slice import cmd_slice
from agent_cli.main import app
from agent_cli.skills.executor import substitute_arguments
from agent_cli.snapshot import GitSnapshot, _probe_git


@pytest.fixture
def runs(monkeypatch) -> list[dict]:
    """``subprocess.run`` 에 넘어간 키워드들 — 답은 성공(빈 출력)."""
    seen: list[dict] = []

    def run(argv, **kw):
        seen.append(kw)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    return seen


@pytest.fixture
def reads(monkeypatch) -> list[dict]:
    """``Path.read_text`` 에 넘어간 키워드들."""
    seen: list[dict] = []
    real = pathlib.Path.read_text

    def read_text(self, *args, **kw):
        seen.append(kw)
        return real(self, *args, **kw)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)
    return seen


def _unspecified(kws: list[dict]) -> bool:
    return bool(kws) and all(kw.get("encoding") is None for kw in kws)


# ── 사용자의 소스 ──


def test_a_defs_file_is_read_without_an_encoding(tmp_path, reads):
    f = tmp_path / "defs.h"
    f.write_text("#define CONFIG_X 1\n", encoding="utf-8")
    assert preproc.parse_defs_file(f) == ["-DCONFIG_X=1"]
    assert _unspecified(reads)


def test_sources_are_scanned_without_an_encoding(tmp_path, reads):
    (tmp_path / "a.c").write_text("int CONFIG_Y;\n", encoding="utf-8")
    assert preproc.collect_unknown_configs(tmp_path, set()) == ["CONFIG_Y"]
    assert _unspecified(reads)
    assert all(kw.get("errors") == "replace" for kw in reads)


def test_a_slice_reads_the_source_without_an_encoding(tmp_path, reads):
    (tmp_path / "a.c").write_text("int f(void)\n{\n}\n", encoding="utf-8")
    target = {"name": "f", "kind": "function", "file": "a.c", "line": 1, "end_line": 3}
    out = cmd_slice(
        {"root": str(tmp_path)},
        "f",
        False,
        False,
        False,
        False,
        0,
        10_000,
        target=target,
    )
    assert "int f(void)" in out
    assert _unspecified(reads)
    assert all(kw.get("errors") == "replace" for kw in reads)


# ── 다른 프로그램의 출력 ──


def test_unifdef_output_is_read_without_an_encoding(monkeypatch, runs):
    monkeypatch.setattr(preproc, "UNIFDEF_BIN", "unifdef")
    preproc._apply_unifdef("int x;\n", ["-DX"])
    assert len(runs) == 1 and runs[0]["text"] is True and _unspecified(runs)


def test_gh_output_is_read_without_an_encoding(monkeypatch):
    seen: list[dict] = []

    def run(argv, **kw):
        seen.append(kw)
        if argv[:3] == ["gh", "release", "view"]:
            return subprocess.CompletedProcess(argv, 0, stdout="v999.0.0\n", stderr="")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no")  # download

    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", run)
    res = CliRunner().invoke(app, ["update", "--yes", "--force"])
    assert res.exit_code == 1 and "download failed" in res.output.lower()
    assert len(seen) == 2 and all(kw["text"] is True for kw in seen)
    assert _unspecified(seen)


def test_skill_injection_output_is_read_without_an_encoding(runs):
    substitute_arguments("x !`true` y", "")
    assert len(runs) == 1 and runs[0]["text"] is True and _unspecified(runs)


def test_git_output_is_read_without_an_encoding(tmp_path, monkeypatch, runs):
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/git")
    _probe_git()  # git --version
    snap = GitSnapshot(tmp_path)
    snap._git("status")  # 그림자 저장소의 git
    snap._nested.sub("sub", "status")  # 하위 저장소의 git
    assert len(runs) == 3

    def fail_init(argv, **kw):
        runs.append(kw)
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no")

    monkeypatch.setattr(subprocess, "run", fail_init)
    snap.init()  # git --version, git init --bare(실패해 멈춘다)
    assert len(runs) == 5
    assert all(kw["text"] is True for kw in runs) and _unspecified(runs)


def test_ps_output_is_read_without_an_encoding(runs):
    assert osdep.group_size(4242) == 1
    assert len(runs) == 1 and runs[0]["text"] is True and _unspecified(runs)
