"""Windows 에서 명령을 돌리는 셸 (Windows 3단계 차례 3-3) — Windows 에서만 돈다.

Windows 의 ``shell=True`` 는 ``<셸> /c "명령"`` 을 만들어 bash 에 맞지 않는다. 그래서 `osdep.shell_args` 는
``[bash, "-c", 명령]`` 을 ``shell=False`` 로 돌려준다. bash 는 ``AGENT_CLI_BASH`` → 표준 설치 자리 셋 → PATH 의 ``git``
옆 순서로 찾고, PATH 의 ``bash``(``System32`` 의 WSL)는 믿지 않는다. 못 찾으면 기본 설치 자리를 돌려주고(None 은
``cmd.exe`` 로 돈다) 시작할 때 한 문장으로 알린다. GitHub 의 ``windows-latest`` 에는 Git for Windows 가 깔려 있어 실제
Git Bash 로 돌려 본다.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from agent_cli import jobs, osdep

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 구현")


def _run(command: str, shell: str | None = None) -> subprocess.CompletedProcess:
    cmd_args, shell_kw = osdep.shell_args(command, shell)
    return subprocess.run(
        cmd_args, **shell_kw, capture_output=True, timeout=60, check=False
    )


class TestRealGitBash:
    def test_jobs_shell_is_a_git_bash_not_wsl(self):
        assert os.path.isfile(jobs.SHELL)
        assert "system32" not in jobs.SHELL.lower()
        assert osdep.startup_problem() is None

    def test_the_arguments_are_bash_dash_c(self):
        cmd_args, shell_kw = osdep.shell_args("echo hi", jobs.SHELL)
        assert cmd_args == [jobs.SHELL, "-c", "echo hi"]
        assert shell_kw == {"shell": False, "executable": None}

    def test_the_default_shell_is_bash_too(self):
        cmd_args, _ = osdep.shell_args("echo hi", None)
        assert cmd_args[0] == jobs.SHELL

    def test_echo(self):
        r = _run("echo hi", jobs.SHELL)
        assert r.returncode == 0 and r.stdout == b"hi\n"

    def test_exit_code(self):
        assert _run("exit 3").returncode == 3

    def test_single_and_double_quotes(self):
        r = _run("""echo 'a  b' "c  d" "it's" 'say "x"'""")
        assert r.stdout.decode() == """a  b c  d it's say "x"\n"""

    def test_bash_syntax(self):
        r = _run("[[ 1 == 1 ]] && diff <(echo a) <(echo a) && echo ok")
        assert r.stdout == b"ok\n"

    def test_korean_output(self):
        r = _run("echo 한글")
        assert r.stdout.decode("utf-8") == "한글\n"

    def test_run_sh_returns_the_commands_exit_code(self):
        from agent_cli import main

        assert main._run_shell_inline("exit 3") == 3


class TestFindingBash:
    @pytest.fixture
    def env(self, monkeypatch, tmp_path):
        """찾는 자리를 모두 빈 임시 폴더로 — 각 테스트가 하나씩 채운다."""
        from agent_cli.osdep import windows

        for var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            d = tmp_path / var
            d.mkdir()
            monkeypatch.setenv(var, str(d))
        monkeypatch.delenv("AGENT_CLI_BASH", raising=False)
        monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
        windows._found_bash.cache_clear()
        yield tmp_path
        windows._found_bash.cache_clear()

    @staticmethod
    def _file(path) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return str(path)

    def test_not_found_names_the_default_place_and_explains(self, env):
        assert osdep.bash_path() == str(
            env / "ProgramFiles" / "Git" / "bin" / "bash.exe"
        )
        why = osdep.startup_problem()
        assert "Git for Windows" in why and "AGENT_CLI_BASH" in why

    def test_the_environment_variable_comes_first(self, env, monkeypatch):
        self._file(env / "ProgramFiles" / "Git" / "bin" / "bash.exe")
        mine = self._file(env / "mine" / "bash.exe")
        monkeypatch.setenv("AGENT_CLI_BASH", mine)
        assert osdep.bash_path() == mine

    def test_a_missing_environment_path_is_skipped(self, env, monkeypatch):
        std = self._file(env / "ProgramFiles" / "Git" / "bin" / "bash.exe")
        monkeypatch.setenv("AGENT_CLI_BASH", str(env / "missing" / "bash.exe"))
        assert osdep.bash_path() == std

    @pytest.mark.parametrize(
        "parts",
        [
            ("ProgramFiles", "Git", "bin", "bash.exe"),
            ("ProgramFiles(x86)", "Git", "bin", "bash.exe"),
            ("LocalAppData", "Programs", "Git", "bin", "bash.exe"),
        ],
    )
    def test_each_standard_place(self, env, parts):
        path = self._file(env.joinpath(*parts))
        assert osdep.bash_path() == path
        assert osdep.startup_problem() is None

    def test_next_to_git_on_path(self, env, monkeypatch):
        self._file(env / "Tools" / "Git" / "cmd" / "git.exe")
        bash = self._file(env / "Tools" / "Git" / "bin" / "bash.exe")
        monkeypatch.setenv("PATH", str(env / "Tools" / "Git" / "cmd"))
        assert osdep.bash_path() == bash

    def test_bash_on_path_is_not_trusted(self, env, monkeypatch):
        wsl = env / "System32"
        self._file(wsl / "bash.exe")
        monkeypatch.setenv("PATH", str(wsl))
        assert osdep.startup_problem() is not None
