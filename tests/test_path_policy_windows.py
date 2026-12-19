"""Windows 의 경로 정책 (Windows 3단계 차례 3-4) — Windows 에서만 돈다.

한 규칙: 셸 명령의 단어는 그 셸(Git Bash)이 여는 자리로 풀어 판정하고, 파일 도구의 경로는 Python 이 여는 그대로
푼다. 번역의 마운트 뿌리는 그 bash 의 ``cygpath`` 에게 한 번 묻는다. 민감 경로 비교는 대소문자와 구분자를 접는다.
장치는 Git Bash 의 ``/dev/*`` 이름이다. GitHub 의 ``windows-latest`` 에는 Git for Windows 가 깔려 있다.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from agent_cli import osdep

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 의 구현")


@pytest.fixture
def windows():
    from agent_cli.osdep import windows

    windows._mount_roots.cache_clear()
    yield windows
    windows._mount_roots.cache_clear()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("AGENT_CLI_WORKSPACE_CONFINE", raising=False)
    return tmp_path.resolve()


def _bash_form(p: Path) -> str:
    """``C:\\a\\b`` → ``/c/a/b`` — Git Bash 가 같은 자리를 적는 모양."""
    drive, rest = p.drive, p.as_posix()[len(p.drive) :]
    return "/" + drive[0].lower() + rest


class TestValues:
    def test_fold_case_folds_case_and_separators(self):
        assert osdep.fold_case(r"C:\Users\A\.SSH") == "c:/users/a/.ssh"

    def test_strip_path_alias_keeps_the_path(self):
        assert osdep.strip_path_alias(r"C:\Users\a") == r"C:\Users\a"

    def test_temp_is_the_user_temp(self):
        assert osdep.system_temp_dirs() == (tempfile.gettempdir(),)

    def test_devices_are_git_bash_names_as_python_reads_them(self):
        assert str(Path("/dev/null")) in osdep.DEVICE_PATHS
        assert osdep.DEVICE_FD.match(str(Path("/dev/fd/1")))
        assert "NUL" not in osdep.DEVICE_PATHS


class TestNativePath:
    def test_drive_mounts(self):
        assert osdep.native_path("/c/Users/x") == r"C:\Users\x"
        assert osdep.native_path("/d") == "D:\\"

    def test_words_that_are_not_rooted_stay(self):
        for word in ("~", "~/x", "rel/x", "C:/x", "//server/share"):
            assert osdep.native_path(word) == word

    def test_tmp_is_the_user_temp(self):
        got = Path(osdep.native_path("/tmp/x")).resolve()
        assert got == Path(tempfile.gettempdir()).resolve() / "x"

    def test_other_roots_are_under_the_git_install(self):
        bash = Path(osdep.bash_path())  # <Git>\bin\bash.exe
        git_root = bash.parent.parent
        assert Path(osdep.native_path("/etc/passwd")) == git_root / "etc" / "passwd"
        assert Path(osdep.native_path("/bin/ls")) == git_root / "usr" / "bin" / "ls"
        assert Path(osdep.native_path("/tmpx")) == git_root / "tmpx"

    def test_no_translation_when_cygpath_cannot_be_asked(self, windows, monkeypatch):
        def refuse(*a, **kw):
            raise subprocess.TimeoutExpired("cygpath", 10)

        monkeypatch.setattr(subprocess, "run", refuse)
        assert osdep.native_path("/tmp/x") == "/tmp/x"
        assert osdep.native_path("/c/x") == r"C:\x"  # 드라이브는 고정 규칙


class TestSensitive:
    def test_a_credential_directory_covers_its_files(self):
        from agent_cli.tools._sensitive import sensitive_reason

        home = Path.home()
        assert (
            sensitive_reason(home / ".ssh" / "config") == "credential directory ~/.ssh"
        )
        assert sensitive_reason(str(home / ".SSH" / "config").upper()) is not None

    def test_the_workspace_config_tail(self, tmp_path):
        from agent_cli.tools._sensitive import sensitive_reason

        assert sensitive_reason(tmp_path / ".agent-cli" / "config.json") is not None

    @pytest.mark.parametrize(
        "rel",
        [
            "AppData/Roaming/Microsoft/Credentials/abc",
            "AppData/Local/Microsoft/Credentials/abc",
            "AppData/Roaming/Microsoft/Protect/S-1-5/key",
            "AppData/Roaming/gcloud/credentials.db",
            "AppData/Roaming/GitHub CLI/hosts.yml",
            "AppData/Roaming/Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt",
        ],
    )
    def test_windows_entries(self, rel):
        from agent_cli.tools._sensitive import sensitive_reason

        assert sensitive_reason(Path.home() / rel) is not None

    def test_a_shell_read_of_a_credential_in_bash_form_is_seen(self):
        from agent_cli.tools import _confine

        cmd = f"cat {_bash_form(Path.home())}/.ssh/config"
        assert _confine.extract_shell_paths(cmd) == [
            f"{_bash_form(Path.home())}/.ssh/config"
        ]


class TestConfine:
    def test_a_bash_form_path_inside_the_workspace_passes(self, workspace):
        from agent_cli.tools import _confine

        word = _bash_form(workspace / "out.txt")
        assert _confine.guard([word], "shell", command=f"touch {word}") is None

    def test_tmp_passes_as_the_temp_folder(self, workspace):
        from agent_cli.tools import _confine

        assert _confine.guard(["/tmp/x"], "shell", command="touch /tmp/x") is None

    def test_dev_null_passes(self, workspace):
        from agent_cli.tools import _confine

        assert not _confine._writes_a_file("ls 2>/dev/null")
        assert _confine.guard(["/dev/null"], "shell", command="x > /dev/null") is None

    def test_a_drive_path_in_a_command_is_a_candidate(self):
        from agent_cli.tools import _confine

        assert _confine.extract_shell_paths("touch C:/elsewhere/x") == [
            "C:/elsewhere/x"
        ]

    def test_temp_targets_only_reads_bash_form(self, workspace):
        from agent_cli.tools import _confine

        assert _confine.temp_targets_only("rm -rf /tmp/build", {"rm"})
