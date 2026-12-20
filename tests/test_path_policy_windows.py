"""Windows 의 경로 정책 (Windows 3단계 차례 3-4·3-4b) — Windows 에서만 돈다.

한 규칙: ``/`` 로 시작하는 경로는 어디서든 Git Bash 의 뜻이다 — 셸 명령의 단어도, 파일 도구의 인자도 같은
`osdep.native_path` 로 풀고, 판정과 여는 자리가 같은 값을 본다. 번역의 마운트 뿌리와 ``/dev/null`` 의 자리는 그 bash
의 ``cygpath`` 에게 한 번 묻는다. 민감 경로 비교는 대소문자와 구분자를 접는다. 장치는 Git Bash 의 ``/dev/*`` 이름과
``\\\\.\\NUL`` 이고, 적힌 글자로만 본다. GitHub 의 ``windows-latest`` 에는 Git for Windows 가 깔려 있다.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import uuid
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

    def test_devices_are_git_bash_names_written(self):
        null = osdep.native_path("/dev/null")
        for written in ("/dev/null", "/dev/tty", "/dev/fd/1", null):
            assert osdep.is_device(written, Path(written))
        assert null == r"\\.\NUL"

    def test_is_device_does_not_look_at_the_resolved_path(self):
        assert not osdep.is_device("C:/other/NUL", Path(r"\\.\NUL"))
        assert not osdep.is_device("NUL", Path(r"\\.\NUL"))

    def test_a_bare_nul_for_a_file_tool_is_refused(self, workspace, monkeypatch):
        """폴더 없는 ``NUL`` 은 장치로 보지 않는다. 판정은 작업 폴더에 붙여 풀고(``<ws>\\NUL`` — Windows 11 은 폴더가
        붙은 ``NUL`` 을 보통 경로로 푼다) 안이라 묻지 않는다. 파일 도구는 맨 ``NUL`` 을 이 OS 가 파일 이름으로 쓸 수 없는
        이름으로 거절한다(v10.190.23 — 종전엔 NUL 장치로 열었다). null 장치는 ``/dev/null`` 이다. 아무것도 남지 않는다."""
        from agent_cli.tools import _confine
        from agent_cli.tools.registry import TOOLS

        monkeypatch.chdir(workspace)
        assert _confine.guard(["NUL"], "write_file") is None
        r = TOOLS["write_file"].run({"path": "NUL", "content": "x"})
        assert not r.success and '"NUL"' in r.error
        assert "is a reserved device name" in r.error
        assert [p.name for p in workspace.iterdir() if p.name.lower() == "nul"] == []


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
        assert osdep.native_path("/dev/null") == "/dev/null"
        assert osdep.native_path("/c/x") == r"C:\x"  # 드라이브는 고정 규칙

    def test_dev_null_is_the_null_device(self):
        assert osdep.native_path("/dev/null") == r"\\.\NUL"

    @pytest.mark.parametrize(
        "path", ["/tmp/x", "/c/x", "/dev/null", "/etc/passwd", "~/x", "rel", "C:/x"]
    )
    def test_translating_twice_is_the_same(self, path):
        once = osdep.native_path(path)
        assert osdep.native_path(once) == once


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

    def test_a_unc_path_in_a_command_is_outside(self, workspace):
        """``//server/share/x`` 는 네트워크 경로로 읽혀(Git Bash 도 같다) 작업 폴더 밖이다."""
        from agent_cli.tools import _confine

        word = "//127.0.0.1/no-such-share/x"
        cmd = f"cp a {word}"
        assert _confine.extract_shell_paths(cmd) == [word]
        assert osdep.native_path(word) == word
        denial = _confine.guard([word], "shell", command=cmd)
        assert denial is not None and "outside the workspace" in denial.error

    def test_a_drive_path_in_a_command_is_a_candidate(self):
        from agent_cli.tools import _confine

        assert _confine.extract_shell_paths("touch C:/elsewhere/x") == [
            "C:/elsewhere/x"
        ]

    def test_temp_targets_only_reads_bash_form(self, workspace):
        from agent_cli.tools import _confine

        assert _confine.temp_targets_only("rm -rf /tmp/build", {"rm"})


# 경로를 받는 도구의 입구 열 개 — POSIX 고정(`tests/test_tool_path_args_now.py`)의 Windows 쪽
CASES = [
    ("read_file", {"path": "/tmp/a"}, "path"),
    (
        "edit_file",
        {"path": "/tmp/a", "op": "replace", "pos": "1#AA", "lines": ["b"]},
        "path",
    ),
    ("write_file", {"path": "/tmp/a", "content": "c"}, "path"),
    ("view_image", {"path": "/tmp/a.png"}, "path"),
    ("view_video", {"path": "/tmp/a.mp4"}, "path"),
    ("fetch", {"url": "https://example.com", "download_to": "/tmp/a"}, "download_to"),
    ("browser", {"mode": "open", "url": "/tmp/a.html"}, "url"),
    ("monitor", {"mode": "add", "file": "/tmp/a.log", "pattern": "x"}, "file"),
    ("snapshot", {"mode": "list", "path": "/tmp/a"}, "path"),
    ("code_index", {"mode": "file", "path": "/tmp/a"}, "path"),
]


class TestFileTools:
    @pytest.mark.parametrize(("name", "args", "key"), CASES, ids=[c[0] for c in CASES])
    def test_the_path_reaches_the_tool_translated(self, monkeypatch, name, args, key):
        from agent_cli.tools.registry import TOOLS
        from agent_cli.tools.result import ToolResult

        seen: list[dict] = []

        def spy(std, *, ctx=None):
            seen.append(std)
            return ToolResult(True)

        monkeypatch.setattr(TOOLS[name], "_run", spy)
        assert TOOLS[name].run(dict(args)).success
        assert seen[0][key] == osdep.native_path(args[key])
        assert (
            Path(seen[0][key]).parent.resolve() == Path(tempfile.gettempdir()).resolve()
        )

    def test_write_then_read_the_same_tmp_file(self, workspace):
        from agent_cli.tools.registry import TOOLS

        name = f"agent-cli-test-{uuid.uuid4().hex}.txt"
        real = Path(tempfile.gettempdir()) / name
        try:
            assert (
                TOOLS["write_file"]
                .run({"path": f"/tmp/{name}", "content": "hi\n"})
                .success
            )
            assert real.read_bytes() == b"hi\n"
            r = TOOLS["read_file"].run({"path": f"/tmp/{name}"})
            assert r.success and "hi" in r.output
        finally:
            real.unlink(missing_ok=True)

    def test_a_drive_form_path_lands_on_that_drive(self, workspace):
        from agent_cli.tools.registry import TOOLS

        assert (
            TOOLS["write_file"]
            .run({"path": _bash_form(workspace / "a.txt"), "content": "x"})
            .success
        )
        assert (workspace / "a.txt").read_bytes() == b"x"

    def test_writing_dev_null_leaves_no_file(self, workspace):
        from agent_cli.tools.registry import TOOLS

        drive = Path(workspace.drive + "\\")
        r = TOOLS["write_file"].run({"path": "/dev/null", "content": "x"})
        assert r.success, r.error
        assert not (drive / "dev" / "null").exists()
        assert not (Path(osdep.bash_path()).parent.parent / "dev" / "null").exists()
