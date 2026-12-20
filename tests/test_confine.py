"""Workspace path confinement (agent_cli/tools/_confine.py).

Gate write_file / edit_file / shell to the launch workspace: a path resolving
OUTSIDE the workspace root opens a confirmation (`c-N`, 6d), the same one the
dangerous-command guard uses. read_file is NOT
gated (driver/kernel work reads outside by the dozen — a prompt storm). Shell
path extraction is best-effort and has a documented blind spot ($(...),
python -c, variables).
"""

from __future__ import annotations

import io
import pathlib

import pytest
from rich.console import Console

import agent_cli.render as render_mod
from agent_cli import osdep
from agent_cli.render.minimal import MinimalRenderer
from agent_cli.tools import _confine, shell
from agent_cli.tools.edit_file import tool_edit_file
from agent_cli.tools.result import ToolResult
from agent_cli.tools.shell import tool_shell
from agent_cli.tools.write_file import tool_write_file
from tests.confirm_support import answer_confirms


@pytest.fixture(autouse=True)
def _reset_allowlist():
    """Session root allowlist is module-level — clear between tests so one
    test's `a` answer doesn't bleed into the next."""
    _confine._session_root_allowlist.clear()
    yield
    _confine._session_root_allowlist.clear()


@pytest.fixture
def confined(tmp_path, monkeypatch):
    """Enable confinement with the workspace root pinned to ``<tmp>/ws``.
    Returns ``(ws, outside)`` — an inside dir and a sibling outside dir."""
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "1")
    monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(ws))
    # pytest 의 ``tmp_path`` 는 시스템 임시 디렉터리 아래다 — 바로 v10.103.0 부터
    # 묻지 않는 자리. 실제 루트를 쓰면 ``outside`` 가 전부 통과해 "밖이면 묻는다"
    # 테스트가 공허해지므로, 이 픽스처 안에서는 임시 루트를 ``<tmp>/systmp`` 하나로
    # 바꿔 끼운다. 실제 루트 계산은 ``TestSystemTempDirs`` 가 따로 본다.
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(_confine, "temp_roots", lambda: frozenset({systmp.resolve()}))
    return ws, outside


# ── resolve_within ─────────────────────────────────────────


class TestResolveWithin:
    def test_absolute_inside(self, tmp_path):
        root = tmp_path.resolve()
        _resolved, inside = _confine.resolve_within(
            str(tmp_path / "a/b.txt"), root=root
        )
        assert inside is True

    def test_absolute_outside(self, tmp_path):
        root = (tmp_path / "ws").resolve()
        (tmp_path / "ws").mkdir()
        _, inside = _confine.resolve_within("/etc/passwd", root=root)
        assert inside is False

    def test_relative_resolves_inside(self, tmp_path):
        root = tmp_path.resolve()
        _, inside = _confine.resolve_within("sub/file.py", root=root)
        assert inside is True  # relative → joined to root

    def test_dotdot_escape_is_outside(self, tmp_path):
        root = (tmp_path / "ws").resolve()
        (tmp_path / "ws").mkdir()
        _, inside = _confine.resolve_within("../outside/x", root=root)
        assert inside is False

    def test_root_itself_is_inside(self, tmp_path):
        root = tmp_path.resolve()
        _, inside = _confine.resolve_within(str(tmp_path), root=root)
        assert inside is True

    def test_symlink_escape_is_outside(self, tmp_path):
        root = (tmp_path / "ws").resolve()
        root.mkdir()
        target = tmp_path / "outside"
        target.mkdir()
        link = root / "link"
        link.symlink_to(target)  # inside-looking path → resolves outside
        _, inside = _confine.resolve_within(str(link / "f.txt"), root=root)
        assert inside is False


# ── guard: enable / inside / no-prompt ─────────────────────


class TestTildeIsExpanded:
    """``~`` 은 **셸이 확장한다** — 가드도 같은 것을 봐야 한다 (v9.10.0 수리).

    `tool_shell` 은 ``shell=True`` 로 돌리므로 ``cp x ~/.ssh/authorized_keys``
    는 실제 홈에 쓴다. 그런데 ``Path.resolve()`` 는 ``expanduser`` 를 하지
    않아 ``<워크스페이스>/~/.ssh/...`` 로 풀렸고, **워크스페이스 안**으로
    판정돼 게이트가 통째로 비켜갔다. ``_path_candidate`` 가 ``~/`` 를 일부러
    후보로 잡아 놓고도 그 다음 단계가 무효화하던, 소리 없는 구멍이다 —
    authorized_keys 쓰기가 확인 없이 통과했다."""

    def test_home_resolves_to_the_real_home_not_under_the_workspace(self, tmp_path):
        resolved, inside = _confine.resolve_within("~/.ssh/id_rsa", root=tmp_path)
        assert not inside, f"홈이 워크스페이스 안으로 판정됨: {resolved}"
        assert str(resolved).startswith(str(pathlib.Path.home()))
        assert "~" not in str(resolved)

    def test_bare_tilde_is_the_home_dir(self, tmp_path):
        resolved, inside = _confine.resolve_within("~", root=tmp_path)
        assert resolved == pathlib.Path.home().resolve() and not inside

    @pytest.mark.parametrize(
        "cmd",
        [
            "cp x ~/.ssh/authorized_keys",
            "rm -rf ~/Downloads/junk",
            "tee ~/.bashrc",
        ],
    )
    def test_home_writes_are_gated(self, confined, monkeypatch, cmd):
        """실제 사고 재현 — 이 셋은 전부 확인 없이 통과했다."""
        seen = answer_confirms(monkeypatch, "deny")
        paths = _confine.extract_shell_paths(cmd)
        err = _confine.guard(paths, "shell", command=cmd)
        assert seen, f"{cmd}: 확인을 묻지 않았다"
        assert err is not None

    def test_tilde_inside_the_workspace_still_passes(self, monkeypatch, tmp_path):
        """홈이 곧 워크스페이스인 배치(에이전트가 홈에서 돌 때)는 안 묻는다 —
        확장이 '무조건 밖'을 뜻하면 그 경우 프롬프트 폭풍이 된다."""
        home = pathlib.Path.home()
        monkeypatch.setenv("AGENT_CLI_WORKSPACE_ROOT", str(home))
        _, inside = _confine.resolve_within("~/proj/main.c")
        assert inside


class TestGuardGating:
    def test_disabled_returns_none(self, confined, monkeypatch):
        _, outside = confined
        monkeypatch.setenv("AGENT_CLI_WORKSPACE_CONFINE", "0")
        # Even an outside path passes untouched when the gate is off.
        assert _confine.guard([str(outside / "x")], "write_file") is None

    def test_inside_path_no_prompt(self, confined):
        ws, _ = confined
        # No renderer forced / input patched → if it prompted, it'd refuse or
        # hang. None means it passed without prompting.
        assert _confine.guard([str(ws / "deep/x.txt")], "write_file") is None

    def test_outside_cannot_prompt_refused(self, confined):
        _, outside = confined
        # pytest has no TTY → can_prompt False → refuse (not hang).
        denial = _confine.guard([str(outside / "x")], "write_file")
        assert denial is not None
        assert "outside the workspace" in denial.error
        # 1-11: 모델이 할 수 없는 일(하니스 프로세스의 환경 변수)은 권하지 않는다.
        assert denial.error.endswith(
            "and no one can be asked to confirm it right now (non-interactive shell, "
            "or no connected client). Only the user can allow it — if the task needs "
            "it, say so in your answer."
        )
        assert "AGENT_CLI_" not in denial.error


class TestDevicePseudoFiles:
    """`>/dev/null` 은 묻지 않는다 (v9.26.2).

    c28435 라이브: 셸 한 줄의 `2>/dev/null` 이 "워크스페이스 밖" 확인을 띄워
    상주 에이전트가 사람이 누를 때까지 몇 분씩 섰다. 디스크 상태를 바꿀 수
    없는 장치 의사파일은 밖이어도 통과 — 블록 장치는 여전히 걸린다."""

    @pytest.mark.parametrize(
        "dev",
        [
            "/dev/null",
            "/dev/zero",
            "/dev/stdin",
            "/dev/stdout",
            "/dev/stderr",
            "/dev/tty",
            "/dev/urandom",
            "/dev/fd/1",
        ],
    )
    def test_device_passes_without_prompt(self, confined, dev):
        # pytest 엔 TTY 가 없어 물으면 거절 문자열이 온다 — None 은 안 물은 것
        assert _confine.guard([dev], "shell", command=f"cmd >{dev}") is None

    @pytest.mark.parametrize(
        "cmd",
        [
            "cat /tmp/w1.log 2>/dev/null; echo done",
            "ps -p 28510 >/dev/null && echo STILL || echo EXITED",
            "ls /tmp/x 2>&1 | tail -1",
            "cat /tmp/w1.log > /dev/null",
        ],
    )
    def test_redirect_to_a_sink_keeps_a_read_segment_read_only(self, confined, cmd):
        """``2>/dev/null``·``2>&1`` 은 쓰기가 아니다 — 종전엔 ``>`` 만 보고
        세그먼트를 "바꿀 수 있음"으로 올려 읽기 대상 `/tmp/w1.log` 를 물었다."""
        paths = _confine.extract_shell_paths(cmd)
        assert "/tmp/w1.log" not in paths and "/tmp/x" not in paths
        assert _confine.guard(paths, "shell", command=cmd) is None

    def test_stderr_redirect_to_a_real_file_is_still_a_write(self, confined):
        """``2>/tmp/err.log`` — 종전엔 ``2>`` 토큰이 통째로 버려져 밖으로 쓰는
        stderr 리다이렉션이 게이트를 비켜갔다."""
        _, outside = confined
        cmd = f"make 2>{outside.as_posix()}/err.log"
        paths = _confine.extract_shell_paths(cmd)
        assert f"{outside.as_posix()}/err.log" in paths
        denial = _confine.guard(paths, "shell", command=cmd)
        assert denial is not None and "outside the workspace" in denial.error

    def test_file_redirect_still_makes_the_segment_mutating(self, confined, tmp_path):
        out = tmp_path / "outside" / "out.txt"
        cmd = f"cat /tmp/a.log > {out.as_posix()}"
        paths = _confine.extract_shell_paths(cmd)
        assert out.as_posix() in paths

    def test_block_device_still_gated(self, confined):
        denial = _confine.guard(["/dev/disk0"], "shell", command="dd of=/dev/disk0")
        assert denial is not None and "outside the workspace" in denial.error

    def test_write_file_to_dev_null_passes(self, confined):
        assert _confine.guard(["/dev/null"], "write_file") is None


class TestSystemTempDirs:
    """시스템 임시 디렉터리는 묻지 않는다 (v10.103.0).

    봉쇄는 사고 방지 + 워크스페이스 밖으로 새는 것의 속도 제한인데 임시
    디렉터리에는 사용자의 파일이 없고 유출 경로도 아니다. 모델이 고르지 않아도
    컴파일러·pip·pytest·mktemp 가 `/tmp` 를 명령줄에 올리고, 클라이언트가 안
    붙은 방·배치 런에서는 확인 대신 거절이 되어 호출이 실패했다. 민감 사전과
    심링크 탈출은 그대로 걸린다."""

    def test_temp_file_passes_without_prompt(self, confined, tmp_path):
        target = tmp_path / "systmp" / "build" / "x.log"
        assert _confine.guard([str(target)], "write_file") is None
        cmd = f"make 2>{target}"
        assert (
            _confine.guard(_confine.extract_shell_paths(cmd), "shell", command=cmd)
            is None
        )

    def test_temp_root_itself_passes(self, confined, tmp_path):
        root = tmp_path / "systmp"
        assert _confine.guard([str(root)], "shell", command=f"cd {root}; ls") is None

    def test_symlink_in_temp_pointing_outside_still_gated(self, confined, tmp_path):
        """resolve 결과로 비교한다 — `/tmp/link -> <밖>` 은 여전히 밖이다."""
        _, outside = confined
        link = tmp_path / "systmp" / "link"
        link.symlink_to(outside, target_is_directory=True)
        denial = _confine.guard([str(link / "x")], "write_file")
        assert denial is not None and "outside the workspace" in denial.error

    def test_sensitive_name_in_temp_still_asks(self, confined, tmp_path):
        """민감 경로 사전은 임시 통과보다 먼저 본다."""
        denial = _confine.guard(
            [str(tmp_path / "systmp" / "id_rsa")], "read_file", check_workspace=False
        )
        assert denial is not None and "sensitive" in denial.error

    def test_write_file_tool_into_temp_succeeds(self, confined, tmp_path):
        target = tmp_path / "systmp" / "a.txt"
        r = tool_write_file({"path": str(target), "content": "hi"})
        assert r.success and target.read_text(encoding="utf-8") == "hi"

    def test_real_roots_cover_tmp_and_tempfile(self):
        """픽스처 없이 — 실제 계산이 `/tmp` 와 `tempfile.gettempdir()` 을 품는지."""
        import tempfile
        from pathlib import Path

        roots = _confine.temp_roots()
        assert Path(tempfile.gettempdir()).resolve() in roots
        if Path("/tmp").is_dir():
            assert Path("/tmp").resolve() in roots
            assert _confine._temp_pass(Path("/tmp/x/y.log").resolve())
        assert _confine._temp_pass(Path(tempfile.gettempdir()).resolve() / "x")
        assert not _confine._temp_pass(Path.home().resolve() / "x")


# ── guard: prompt decisions ────────────────────────────────


class TestGuardPromptFlow:
    def test_outside_yes_allows(self, confined, monkeypatch):
        _, outside = confined
        asked = answer_confirms(monkeypatch, "approve")
        assert _confine.guard([str(outside / "x")], "write_file") is None
        assert asked[0].title == "write_file touches path(s) outside the workspace"
        assert asked[0].detail.endswith(
            f"  {outside / 'x'}\n    ↳ outside the workspace"
        )
        # approve does NOT allowlist — a second op asks again.
        assert not _confine._session_root_allowlist

    def test_outside_no_denies(self, confined, monkeypatch):
        _, outside = confined
        from agent_cli.tools import human_note

        human_note.clear()
        answer_confirms(monkeypatch, ("deny", "wrong place"))
        denial = _confine.guard([str(outside / "x")], "write_file")
        assert denial is not None
        assert "User denied" in denial.error
        # 말은 거절 문구가 아니라 보관함으로 — tool_bridge 가 결과 끝에 붙인다 (v10.120.2)
        assert "wrong place" not in denial.error
        assert human_note.take() == ["[User note when denying: wrong place]"]

    def test_outside_always_allowlists_subtree(self, confined, monkeypatch):
        _, outside = confined
        answer_confirms(monkeypatch, "allow")
        assert _confine.guard([str(outside / "hdr" / "a.h")], "shell") is None
        # Sibling under the same dir passes WITHOUT a second ask (no answer
        # left → would fail if it asked).
        assert _confine.guard([str(outside / "hdr" / "b.h")], "shell") is None


# ── shell path extraction (best-effort) ────────────────────


class TestExtractShellPaths:
    def test_absolute_path(self):
        assert _confine.extract_shell_paths("rm /etc/passwd") == ["/etc/passwd"]

    def test_flag_attached_path(self):
        # -C/usr/src and -I/usr/include: the path rides on the flag.
        assert _confine.extract_shell_paths("make -C /usr/src/linux") == [
            "/usr/src/linux"
        ]
        assert _confine.extract_shell_paths("gcc -I/usr/include a.c") == [
            "/usr/include"
        ]

    def test_long_flag_equals_path(self):
        assert _confine.extract_shell_paths("prog --dir=/opt/tool") == ["/opt/tool"]

    def test_home_path(self):
        assert _confine.extract_shell_paths("rm ~/secrets") == ["~/secrets"]

    def test_dotdot_escape(self):
        assert _confine.extract_shell_paths("rm ../../etc/x") == ["../../etc/x"]

    def test_bare_relative_not_extracted(self):
        # Resolves inside the workspace → never gates → not a candidate.
        assert _confine.extract_shell_paths("rm foo.txt src/main.c") == []

    def test_no_paths(self):
        assert _confine.extract_shell_paths("echo hello && ls -la") == []

    def test_redirect_target_extracted(self):
        assert _confine.extract_shell_paths("echo x > /etc/motd") == ["/etc/motd"]

    def test_blind_spot_python_c_not_caught(self):
        # DOCUMENTED LIMITATION: a path inside an interpreter string is opaque
        # to token extraction. Not caught — needs an OS sandbox, not a matcher.
        assert _confine.extract_shell_paths("python -c \"open('/etc/passwd')\"") == []

    def test_blind_spot_variable_not_caught(self):
        # DOCUMENTED LIMITATION: a path hidden behind a shell variable is
        # unknown at parse time. Not caught — needs an OS sandbox.
        assert _confine.extract_shell_paths("rm $SECRET_FILE") == []

    def test_command_substitution_leaks_token_safely(self):
        # $(...) is NOT a blind spot in the simple case: shlex spills the inner
        # absolute path as a token (with a trailing ')'), so it still gates.
        # Over-triggering is the safe side — we'd rather prompt than miss.
        assert _confine.extract_shell_paths("rm $(cat /etc/passwd)") == ["/etc/passwd)"]


# ── tool integration ───────────────────────────────────────


class TestToolIntegration:
    def test_write_inside_ok(self, confined):
        ws, _ = confined
        r = tool_write_file({"path": str(ws / "a.txt"), "content": "hi"})
        assert r.success
        assert (ws / "a.txt").read_text(encoding="utf-8") == "hi"

    def test_write_outside_refused_no_tty(self, confined):
        _, outside = confined
        target = outside / "evil.txt"
        r = tool_write_file({"path": str(target), "content": "x"})
        assert not r.success
        assert "outside the workspace" in (r.error or "")
        assert not target.exists()  # nothing written

    def test_write_outside_denied_by_user(self, confined, monkeypatch):
        _, outside = confined
        answer_confirms(monkeypatch, "deny")
        target = outside / "evil.txt"
        r = tool_write_file({"path": str(target), "content": "x"})
        assert not r.success
        assert not target.exists()

    def test_edit_outside_refused_no_tty(self, confined):
        _, outside = confined
        # Create the file directly (bypassing the gate) so the refusal is about
        # the edit path, not a missing file.
        target = outside / "f.txt"
        target.write_text("line1\nline2\n")
        r = tool_edit_file(
            {"path": str(target), "op": "append", "pos": None, "lines": ["x"]}
        )
        assert not r.success
        assert "outside the workspace" in (r.error or "")

    def test_shell_outside_path_refused_no_tty(self, confined):
        r = tool_shell({"command": "cp x /etc/passwd"})
        assert not r.success
        assert "outside the workspace" in (r.error or "")

    def test_shell_inside_path_runs(self, confined):
        ws, _ = confined
        (ws / "note.txt").write_text("hello-inside")
        r = tool_shell({"command": f"cat {ws / 'note.txt'}"})
        assert r.success
        assert "hello-inside" in (r.output or "")


class TestOutsideSpans:
    """``_outside_spans`` — char ranges of the offending path literals inside a
    shell command, for the confine confirm's highlight (same contract as the
    dangerous-keyword guard)."""

    def test_absolute_path_span(self):
        assert _confine._outside_spans("cat /tmp/a.c", ["/tmp/a.c"]) == [(4, 12)]

    def test_trailing_boundary_avoids_substring(self):
        # "/tmp/a" must NOT match inside "/tmp/a.c" (followed by ".").
        cmd = "rm /tmp/a && cat /tmp/a.c"
        assert _confine._outside_spans(cmd, ["/tmp/a"]) == [(3, 9)]

    def test_flag_attached_path(self):
        cmd = "gcc -I/usr/inc x.c"
        i = cmd.index("/usr/inc")
        assert _confine._outside_spans(cmd, ["/usr/inc"]) == [(i, i + len("/usr/inc"))]

    def test_duplicate_literal_spans_merged(self):
        # Same literal extracted twice → deduped/merged, not doubled.
        assert _confine._outside_spans("/tmp/a /tmp/a", ["/tmp/a", "/tmp/a"]) == [
            (0, 6),
            (7, 13),
        ]

    def test_empty_command(self):
        assert _confine._outside_spans("", ["/x"]) == []


class TestConfineHighlight:
    """The shell confine confirm passes the raw command + the offending path
    spans so the tray highlights them; write/edit_file (no command) carry
    none."""

    def test_shell_command_highlights_outside_path(self, confined, monkeypatch):
        _, outside = confined
        asked = answer_confirms(monkeypatch, "approve")
        p = str(outside / "a.c")
        cmd = f"cat > {p}"
        assert _confine.guard([p], "shell command", command=cmd) is None
        assert asked[0].command == cmd
        i = cmd.index(p)
        assert asked[0].danger_spans == [(i, i + len(p))]

    def test_write_file_prompt_only_no_command(self, confined, monkeypatch):
        _, outside = confined
        asked = answer_confirms(monkeypatch, "approve")
        assert _confine.guard([str(outside / "x")], "write_file") is None
        assert asked[0].command is None
        assert asked[0].danger_spans == []

    def test_tool_shell_passes_command_to_guard(self, confined, monkeypatch):
        # shell wires the raw command through so the confine confirm can
        # highlight the offending path. Deny to avoid running the command.
        from agent_cli.tools import shell as shell_mod

        seen = {}

        def fake_guard(
            paths, action, *, command=None, owner="main", stopped=None, unchecked=()
        ):
            seen["command"] = command
            return ToolResult(False, error="denied for test")

        monkeypatch.setattr(_confine, "guard", fake_guard)
        _, outside = confined
        p = str(outside / "z.txt")
        res = shell_mod.tool_shell({"command": f"echo hi > {p}"})
        assert res.success is False
        assert seen["command"] == f"echo hi > {p}"


class TestDangerousInTempDirs:
    """`rm`·`rmdir`·`mv` 의 대상이 전부 임시 자리면 위험 명령 확인도 묻지 않는다
    (v10.104.0). 임시 자리 = 시스템 임시 루트(픽스처에서 `<tmp>/systmp`) +
    `.agent-cli/tmp`. 애매하면 묻는다 — 루트 자체·글로브 루트·상대 경로·
    파이프 뒤 `rm`·바깥행 심링크·민감 이름."""

    @pytest.fixture(autouse=True)
    def _confirm_on(self, confined, monkeypatch):
        from agent_cli.tools import shell as shell_mod

        monkeypatch.setenv("AGENT_CLI_DANGEROUS_SHELL_CONFIRM", "1")
        shell_mod._session_allowlist.clear()
        yield
        shell_mod._session_allowlist.clear()

    @pytest.mark.parametrize(
        "cmd",
        [
            "rm -rf {t}/build",
            "rm {t}/a {t}/b",
            "rmdir {t}/d",
            "mv {t}/a {t}/b",
            "rm -- {t}/x",
            "rm -rf {t}/build/*",
            "rm -f {t}/build/*.o",
            "rm {t}/x; echo done",
            "rm .agent-cli/tmp/x",
            "rm -rf {ws}/.agent-cli/tmp/jobs",
        ],
    )
    def test_temp_targets_pass(self, tmp_path, cmd):
        from agent_cli.tools.shell import _DANGEROUS_KEYWORDS, confirm_dangerous

        cmd = cmd.format(
            t=(tmp_path / "systmp").as_posix(), ws=_confine.workspace_root().as_posix()
        )
        assert _confine.temp_targets_only(cmd, _DANGEROUS_KEYWORDS)
        assert (
            confirm_dangerous(cmd) is None
        )  # pytest 엔 TTY 가 없어 물었다면 거절 문자열

    @pytest.mark.parametrize(
        "cmd",
        [
            "rm -rf {t}",  # 루트 자체
            "rm -rf {t}/*",  # 글로브가 루트 바로 아래
            "rm {t}/a src/b",  # 하나라도 임시 밖
            "mv src/a.c {t}/",  # 워크스페이스 파일을 밖으로
            "mv {t}/a .",  # 임시 파일을 워크스페이스로
            "find {t} -name x | xargs rm",  # 대상을 알 수 없다
            "find {t} -exec rm {{}} \\;",
            "sudo rm -rf {t}/x",
            "cd {t} && rm x",  # 상대 경로는 워크스페이스 기준
            "rm .agent-cli/tmp",  # 스크래치 루트 자체
            "rm {t}/id_rsa",  # 민감 이름
            "rm -rf",  # 대상 없음
        ],
    )
    def test_ambiguous_or_outside_still_asks(self, tmp_path, cmd):
        from agent_cli.tools.shell import _DANGEROUS_KEYWORDS, confirm_dangerous

        cmd = cmd.format(t=(tmp_path / "systmp").as_posix())
        assert not _confine.temp_targets_only(cmd, _DANGEROUS_KEYWORDS)
        denied = confirm_dangerous(cmd)
        assert denied is not None and "confirm" in denied.error

    def test_symlink_in_temp_pointing_outside_still_asks(self, confined, tmp_path):
        from agent_cli.tools.shell import _DANGEROUS_KEYWORDS

        _, outside = confined
        link = tmp_path / "systmp" / "link"
        link.symlink_to(outside, target_is_directory=True)
        assert not _confine.temp_targets_only(
            f"rm -rf {link.as_posix()}/x", _DANGEROUS_KEYWORDS
        )

    def test_tool_shell_removes_a_temp_file_without_prompt(self, tmp_path):
        target = tmp_path / "systmp" / "gone.txt"
        target.write_text("x")
        r = tool_shell({"command": f"rm {target.as_posix()}"})
        assert r.success, r.error
        assert not target.exists()


# ── 셸 오탐 세 갈래 (v10.135.1) — 명령 단어 · 입력 리다이렉트 · 따옴표 안 `>` ──────


def _blocked(cmd: str, ws: pathlib.Path) -> list[str]:
    """`guard` 가 물을 경로들 — 밖(장치·임시 아님)이거나 민감."""
    from agent_cli.tools._sensitive import sensitive_reason

    out = []
    for p in _confine.extract_shell_paths(cmd):
        res, inside = _confine.resolve_within(p, root=ws)
        if sensitive_reason(res) or not (
            inside or osdep.is_device(p, res) or _confine._temp_pass(res)
        ):
            out.append(str(res))
    return out


#: 정당한 거절 — 이 변경 전에도 걸렸고 뒤에도 걸려야 한다.
_STILL_BLOCKED = [
    "echo x >> ~/.bash_profile",
    "cp a.txt /etc/hosts",
    "rm -rf /opt/x",
    "/usr/bin/tee /outside/f < in",
    "python3 gen.py > /outside/out.txt",
    "sed -i 's/a/b/' /outside/f",
    "mv build ../sibling/",
    "cat < ~/.ssh/id_rsa",  # 입력 리다이렉트도 민감 사전은 건다
    "/usr/bin/cat ~/.ssh/id_rsa",  # 명령 단어 면제가 사전을 비키지 않는다
    'echo "a > b" > /outside/f',  # 따옴표 밖 `>` 는 여전히 쓰기
    "env FOO=1 /usr/bin/python x.py > /outside/o",
    "FOO=1 /usr/bin/cp a /outside/b",
    "time /bin/cp a /outside/b",
    "/usr/bin/python x.py 2>/outside/err.log",
    "cat in </a>/outside/f",  # 붙은 출력 리다이렉트는 쓰기
    "cat < /a/b > /outside/o",
    "ls; echo hi > /outside/g",
    "echo 'q' && cp x /outside/h",
    "/usr/bin/env cp a /outside/i",
    "exec /bin/rm /outside/j",
    "cat <<EOF > /outside/k\nhi\nEOF",
    "tee /outside/l <<< 'x'",
    "cat 0< ~/.aws/credentials",
    "~/.ssh/id_rsa",  # 명령 단어 자리라도 민감
    "nice -n 5 /bin/cp a /outside/m",
    "echo a\\>b > /outside/n",
    'cp "<" /outside/q',  # 따옴표 안의 `<` 는 리다이렉트가 아니다
    "FOO=$(rm /etc/x) ls",  # 대입 안의 치환은 명령 단어가 아니다
    "rm $(echo /etc/x)",
    "ls /x\nrm -rf /outside/p",  # 줄바꿈도 세그먼트 경계 (종전엔 놓쳤다)
]

#: 오탐이었던 것 — 이제 묻지 않는다.
_NOW_PASSES = [
    "/usr/bin/python tests/test_parse.py",
    "/usr/local/bin/python3 tests/test_parse.py",
    "grep -rniE 'todo|fixme' --include='*.py' . </parameter> </invoke>",
    (
        "find . -name '*.py' | sort; echo \"---\"; "
        "grep -rniE 'todo|fixme' --include='*.py' . | wc -l </parameter> </invoke>"
    ),
    (
        'echo "=== c ==="; python3 -c "from s import m; print(\'import mean_of OK ->\', '
        'm.__name__)"; grep -rn "compute_mean" . --include="*.py" | grep -v "/.bk/"; '
        'echo "(empty)"'
    ),
    "/usr/bin/env python3 t.py",
    'grep -v "/x/" f | wc -l',
    "python3 -c \"print('a -> b')\"; ls",
    "sort < /usr/share/dict/words | head",
    "PYTHONPATH=. /usr/bin/python3 -m pytest -q",
    "time /usr/bin/make -j4",
    "echo 'a > /outside/q'",
    "wc -l < /etc/hosts",
    'cat < "/my dir/f" | wc -l',
]


class TestShellFalsePositives:
    @pytest.mark.parametrize("cmd", _STILL_BLOCKED)
    def test_legitimate_refusals_stay(self, confined, cmd):
        ws, _ = confined
        assert _blocked(cmd, ws), cmd

    @pytest.mark.parametrize("cmd", _NOW_PASSES)
    def test_former_false_positives_pass(self, confined, cmd):
        ws, _ = confined
        assert _blocked(cmd, ws) == [], cmd

    def test_other_tokens_of_an_exempt_command_are_still_checked(self):
        assert _confine.extract_shell_paths("/usr/bin/tee /outside/f") == ["/outside/f"]

    def test_redirect_is_attributed_to_its_own_segment(self):
        # 종전엔 앞 세그먼트의 `>` 가 줄 전체를 "바꿀 수 있음"으로 올려 grep 의 인자까지 뽑았다.
        assert _confine.extract_shell_paths("echo a > out.txt; grep /x/ f") == []

    def test_heredoc_and_readwrite_are_not_input_redirects(self):
        assert _confine.extract_shell_paths("cmd <>/outside/rw") == ["/outside/rw"]

    def test_unbalanced_quotes_fall_back_to_over_extracting(self):
        assert _confine.extract_shell_paths("/usr/bin/cp a /outside/x 'oops") == [
            "/usr/bin/cp",
            "/outside/x",
        ]

    def test_shell_tool_runs_an_absolute_executable(self, confined):
        r = tool_shell({"command": "/usr/bin/env echo hi-from-abs"})
        assert r.success, r.error
        assert "hi-from-abs" in (r.output or "")

    def test_refusal_wording_unchanged(self, confined):
        r = tool_shell({"command": "/bin/cp x /etc/passwd"})
        assert not r.success
        assert "Refused: shell command touches path(s) outside the workspace" in (
            r.error or ""
        )

    def test_shell_uses_the_one_unquoted_mask(self):
        from agent_cli.tools import shell

        assert shell._unquoted_mask is _confine._unquoted_mask


# ── 물을 사람이 없을 때의 자동 승인 (A1) ──────────────────────────


class _NoOneToAsk(MinimalRenderer):
    """답을 받을 수 없는 표면 — 비대화형 ``run`` (stdin·stdout 이 터미널이 아님)."""

    def can_prompt(self) -> bool:
        return False


class TestAutoApproveWhenNoOneCanBeAsked:
    """안전 확인(경로 `guard`·위험 셸 `confirm_dangerous`)의 순서 하나: 자동 승인이 켜져 있으면 확인은 열리지
    않는다. 열어야 하는데 답할 사람이 없으면 거절. 물을 수 없는 자리 × 자동 승인 켬/끔."""

    @pytest.fixture
    def surface(self, monkeypatch):
        r = _NoOneToAsk(Console(file=io.StringIO(), width=200))
        monkeypatch.setattr(render_mod, "get_renderer", lambda: r)
        monkeypatch.setattr(shell, "_session_allowlist", set())
        # 대상(`build`)이 임시 자리로 판정되지 않게 — 그 판정은 따로 본다
        monkeypatch.setattr(_confine, "temp_targets_only", lambda c, k: False)
        return r

    def test_guard_auto_approve_off_is_refused(self, confined, surface):
        _, outside = confined
        denial = _confine.guard([str(outside / "x")], "write_file")
        assert denial is not None and "no one can be asked" in denial.error

    def test_guard_auto_approve_on_is_allowed(self, confined, surface):
        _, outside = confined
        surface.set_auto_approve(True)
        assert _confine.guard([str(outside / "x")], "write_file") is None
        assert "⚡ Auto-approved (no confirmation)" in surface.con.file.getvalue()

    def test_shell_auto_approve_off_is_refused(self, surface):
        denial = shell.confirm_dangerous("rm -rf build")
        assert denial is not None and "no one can be asked" in denial.error

    def test_shell_auto_approve_on_is_allowed(self, surface):
        surface.set_auto_approve(True)
        assert shell.confirm_dangerous("rm -rf build") is None
        assert (
            "⚡ Auto-approved (no confirmation): rm -rf build"
            in surface.con.file.getvalue()
        )
