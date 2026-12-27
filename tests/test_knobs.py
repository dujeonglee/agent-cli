"""세션 노브는 한 번 선언되고 표면들이 파생한다 (agent_cli/knobs.py, v10.43.0).

종전엔 같은 노브가 env 읽기·CLI 플래그·web API 에 손으로 따로 배선돼 셋(사고·
문법·자동 승인)과 감사는 `run` 에 플래그가 없었다. 여기서 고정하는 것은 **표에서
파생된 대칭**이다: `run`/`web` 둘 다 표의 플래그 전부를 노출하고, env 는 표가
적은 이름만 읽히며(소스 어디에도 표 밖의 노브 env 읽기가 없다), 각 노브의 set 이
자기 소유자를 실제로 바꾸고, 우선순위는 CLI > env > 기본값이다. docs/REFERENCE.md 의 env
표도 표를 다 싣는다.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from agent_cli import knobs as K
from agent_cli.context.manager import ContextManager
from agent_cli.dialects import get as get_dialect
from agent_cli.knobs import KNOB_BY_NAME, KNOBS, KnobSession, apply_all, resolve_all
from tests.endpoint_files import point_models

_PKG = Path(__file__).resolve().parent.parent / "agent_cli"


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _registered_options(command: str) -> set[str]:
    """등록된 click 파라미터의 옵션 이름 집합 (help 렌더를 파싱하지 않는다 —
    Rich 색상이 켜진 CI 에서 리터럴 `--x` 가 사라진다, tests/test_stream_idle)."""
    from typer.main import get_command

    from agent_cli.main import app

    cmd = get_command(app).commands[command]
    return {
        o
        for p in cmd.params
        for o in getattr(p, "opts", []) + getattr(p, "secondary_opts", [])
    }


class TestTableIsTheSingleDefinition:
    def test_names_flags_envs_are_unique(self):
        assert len({k.name for k in KNOBS}) == len(KNOBS)
        assert len({k.flag for k in KNOBS}) == len(KNOBS)
        assert len({k.env for k in KNOBS}) == len(KNOBS)
        assert all(
            k.flag.startswith("--") and k.env.startswith("AGENT_CLI_") for k in KNOBS
        )

    def test_run_and_web_expose_every_flag(self):
        for cmd in ("run", "web"):
            opts = _registered_options(cmd)
            for k in KNOBS:
                assert k.flag in opts, (cmd, k.flag)
                if k.kind.is_flag:
                    assert f"--no-{k.flag[2:]}" in opts, (cmd, k.flag)

    def test_no_knob_env_is_read_outside_the_table(self):
        """표 밖에서 노브 env 를 읽는 코드가 생기면 그 표면만 다른 값을 본다 —
        종전의 비대칭이 정확히 그 모양이었다."""
        offenders = []
        for path in _PKG.rglob("*.py"):
            if path.name == "knobs.py":
                continue
            text = path.read_text(encoding="utf-8")
            for k in KNOBS:
                if re.search(rf"environ(?:\.get)?\s*[\[(]\s*[\"']{k.env}[\"']", text):
                    offenders.append((path.relative_to(_PKG).as_posix(), k.env))
        assert offenders == []

    def test_reference_env_table_lists_every_knob_env(self):
        ref = (_PKG.parent / "docs" / "REFERENCE.md").read_text(encoding="utf-8")
        for k in KNOBS:
            assert f"| `{k.env}` |" in ref, k.env
            assert f"`{k.flag}`" in ref, k.flag


class TestKinds:
    def test_choice(self):
        kind = K.Choice("off", "on", "auto")
        assert kind.parse(" ON ") == "on" and kind.choices() == ("off", "on", "auto")
        with pytest.raises(ValueError):
            kind.parse("maybe")

    def test_bool(self):
        kind = K.Bool()
        assert kind.parse(True) is True and kind.parse("off") is False
        assert kind.parse("1") is True and kind.parse("no") is False
        with pytest.raises(ValueError):
            kind.parse("sometimes")

    def test_number_and_duration(self):
        assert K.Number(int).parse("3") == 3 and K.Number(float).parse("0.6") == 0.6
        assert K.Number(int).parse(7) == 7
        with pytest.raises(ValueError):
            K.Number(int).parse("abc")
        assert K.Duration().parse("600") == 600 and K.Duration().parse("10m") == 600
        assert K.Duration().parse("0") == 0 and K.Duration().parse(120) == 120
        with pytest.raises(ValueError):
            K.Duration().parse("soon")


class TestResolution:
    """CLI 인자 > env > 기본값. 잘못된 env 는 플래그와 같이 거절(``ValueError``)."""

    @pytest.mark.parametrize(
        "name,env,expected",
        [
            ("thinking", None, "off"),  # v9.24.8: 미설정은 끔
            ("thinking", "ON", "on"),
            ("grammar", None, "auto"),
            ("grammar", "off", "off"),
            ("max_agents", None, 10),
            ("max_agents", "3", 3),
            ("compaction_ratio", "0.6", 0.6),
            ("compaction_ratio", "", 1.0),
            ("stall", "900", 900),
            ("stall", None, 600),
            ("stall_attempts", "2", 2),
            ("auto_approve", "1", True),
            ("auto_approve", None, False),
            ("auditor", "yes", True),
            ("auditor", "0", False),
        ],
    )
    def test_env_then_default(self, name, env, expected):
        knob = KNOB_BY_NAME[name]
        environ = {} if env is None else {knob.env: env}
        assert knob.resolve(None, environ) == expected

    @pytest.mark.parametrize(
        "name,env",
        [
            ("thinking", "auto"),  # v10.72.0: auto 는 없다
            ("thinking", "bogus"),
            ("max_agents", "abc"),
            ("auto_approve", "maybe"),
        ],
    )
    def test_bad_env_is_refused(self, name, env):
        knob = KNOB_BY_NAME[name]
        with pytest.raises(ValueError):
            knob.resolve(None, {knob.env: env})

    def test_cli_beats_env(self):
        knob = KNOB_BY_NAME["max_agents"]
        assert knob.resolve(7, {knob.env: "3"}) == 7
        assert knob.resolve(0, {knob.env: "3"}) == 0  # 명시적 무제한 ≠ 미지정

    def test_resolve_all_covers_every_knob(self, monkeypatch):
        for k in KNOBS:
            monkeypatch.delenv(k.env, raising=False)
        values = resolve_all({"grammar": "off"})
        assert set(values) == {k.name for k in KNOBS}
        assert values["grammar"] == "off" and values["thinking"] == "off"


def _renderer():
    import io

    from rich.console import Console

    from agent_cli.render.minimal import MinimalRenderer

    return MinimalRenderer(Console(file=io.StringIO(), force_terminal=False))


class _Registry:
    def __init__(self):
        self.max_agents = 10
        self.tools_off = ()
        self.wiki = ""

    def set_max_agents(self, v):
        self.max_agents = max(0, int(v))
        return self.max_agents


class TestApplyReachesTheOwners:
    def _session(self, tmp_path):
        from tests.binding_support import make_binding

        return KnobSession(
            ctx=ContextManager(tmp_path / "s"),
            registry=_Registry(),
            renderer=_renderer(),
            auditor=SimpleNamespace(enabled=False),
            binding=make_binding(model="m"),
        )

    def test_every_knob_round_trips_through_its_owner(self, tmp_path):
        s = self._session(tmp_path)
        values = {
            "thinking": "on",
            "grammar": "off",
            "max_agents": 3,
            "compaction_ratio": 0.8,
            "stall": 300,
            "stall_attempts": 6,
            "auto_approve": True,
            "auditor": True,
        }
        apply_all(s, values)
        for k in KNOBS:
            if k.name in values:
                assert k.get(s) == values[k.name], k.name
        assert KNOB_BY_NAME["model"].get(s) == "m"  # 값 없음 → 손대지 않는다
        assert s.ctx.thinking is True
        assert s.ctx.grammar_override is False
        assert s.ctx.stream_idle_timeout_s == 300 and s.ctx.stream_max_attempts == 6
        assert s.renderer.auto_approve is True and s.auditor.enabled is True

    def test_thinking_is_a_plain_switch(self, tmp_path):
        """v10.72.0: 🧠 는 on/off 둘뿐 — `auto` 도, 정도(reasoning_effort) 노브도
        없다(사용자 결정: 모델마다 정도의 키·어휘·접는 방향이 달라 하니스가 번역하면
        조용히 틀린다 — 정도는 서버 기본값의 몫)."""
        s = self._session(tmp_path)
        assert KNOB_BY_NAME["thinking"].kind.choices() == ("off", "on")
        assert "reasoning_effort" not in KNOB_BY_NAME
        KNOB_BY_NAME["thinking"].set(s, "on")
        assert s.ctx.thinking is True
        KNOB_BY_NAME["thinking"].set(s, "off")
        assert s.ctx.thinking is False
        with pytest.raises(ValueError):
            KNOB_BY_NAME["thinking"].parse("auto")

    def test_defaults_match_the_owners_fresh_state(self, tmp_path, monkeypatch):
        """표의 기본값 = 소유자가 아무 노브 없이 시작한 값 — 둘이 어긋나면 "기본값"
        이 두 개가 된다."""
        for k in KNOBS:
            monkeypatch.delenv(k.env, raising=False)
        s = self._session(tmp_path)
        for k in KNOBS:
            if k.default is not None:  # 모델의 기본은 config/프로바이더가 정한다
                assert k.get(s) == k.default, k.name

    def test_missing_owners_are_skipped_not_crashed(self, tmp_path):
        """headless 부트(세션 없음)·테스트는 소유자 일부가 None — 표는 그 노브를
        건너뛰고 나머지는 적용한다."""
        s = self._session(tmp_path)
        s.auditor = None
        s.ctx = None
        assert not KNOB_BY_NAME["auditor"].available(s)
        assert not KNOB_BY_NAME["thinking"].available(s)
        apply_all(s, {"auditor": True, "thinking": "on", "max_agents": 2})
        assert s.registry.max_agents == 2


class TestCliSurface:
    def _app(self):
        app = typer.Typer()
        seen = {}

        @app.command()
        @K.knob_options
        def go(query: str = typer.Argument(...), knob_args: dict | None = None):
            seen.update(knob_args)
            print("ok")

        return app, seen

    def test_only_given_flags_are_passed_parsed(self):
        app, seen = self._app()
        r = CliRunner().invoke(
            app,
            [
                "q",
                "--thinking",
                "ON",
                "--max-agents",
                "3",
                "--stall",
                "5m",
                "--auditor",
            ],
        )
        assert r.exit_code == 0, r.output
        assert seen == {
            "thinking": "on",
            "max_agents": 3,
            "stall": 300,
            "auditor": True,
        }

    def test_no_flag_pair_for_bools(self):
        app, seen = self._app()
        r = CliRunner().invoke(app, ["q", "--no-auto-approve", "--no-auditor"])
        assert r.exit_code == 0 and seen == {"auto_approve": False, "auditor": False}

    def test_bad_value_fails_before_the_session_starts(self):
        app, seen = self._app()
        r = CliRunner().invoke(app, ["q", "--grammar", "maybe"])
        # Rich 가 CI(색상 on)에서 옵션명을 글자 단위로 스타일링한다 — ANSI 를 벗겨 본다
        assert r.exit_code != 0 and "grammar" in _plain(r.output) and seen == {}


class TestModelKnob:
    """모델 노브 — 바인딩을 바꾸면 **다음 LLM 호출**부터 새 모델·능력이 실린다
    (복사본 없음). models.json 에 있고 이 세션의 방언에 묶인 모델만."""

    @pytest.fixture
    def models(self, tmp_path, monkeypatch):
        import json

        import agent_cli.dialects as _dialects

        target = tmp_path / "models.json"
        target.write_text(
            json.dumps(
                {
                    "endpoints": {
                        "t": {
                            "models": {
                                "a": {"context_window": 80000, "dialect": "json_fc"},
                                "b": {"context_window": 20000, "dialect": "json_fc"},
                                "x": {"context_window": 8000, "dialect": "xml_fc"},
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        point_models(monkeypatch, target)
        monkeypatch.setattr(_dialects, "_override", None)

    def test_switch_applies_to_the_next_call_without_copies(self, tmp_path, models):
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.binding_support import make_binding
        from tests.loopkit import make_config

        b = make_binding(
            model="a",
            capabilities=ModelCapabilities(80000, 1000, False),
            dialect="json_fc",
        )
        cfg = make_config(binding=b)
        ctx = ContextManager(tmp_path / "s", binding=b)
        s = KnobSession(binding=b)
        assert cfg.model == "a" and ctx.binding.capabilities.context_window == 80000
        assert KNOB_BY_NAME["model"].set(s, "b") == "b"
        assert cfg.model == "b" and cfg.capabilities.context_window == 20000
        assert ctx.binding.capabilities.context_window == 20000  # 창도 따라간다
        assert KNOB_BY_NAME["model"].get(s) == "b"

    def test_unknown_or_foreign_dialect_models_are_refused(self, models):
        from tests.binding_support import make_binding

        b = make_binding(model="a", dialect="json_fc")
        with pytest.raises(ValueError, match="not in models.json"):
            KNOB_BY_NAME["model"].set(KnobSession(binding=b), "nope")
        with pytest.raises(ValueError, match="dialect 'xml_fc'"):
            KNOB_BY_NAME["model"].set(KnobSession(binding=b), "x")
        assert b.model == "a"  # 거부는 아무것도 바꾸지 않는다
        assert b.switch("a") == ""  # 같은 이름은 no-op

    def test_pinned_copy_is_not_followed_by_switch(self, models):
        from tests.binding_support import make_binding

        b = make_binding(model="a", dialect="json_fc")
        child = b.pinned("b")
        assert child.model == "b" and child is not b
        assert b.switch("a") == "" and child.model == "b"

    def test_cli_short_alias(self):
        app, seen = TestCliSurface()._app()
        r = CliRunner().invoke(app, ["q", "-m", "zeta"])
        assert r.exit_code == 0 and seen == {"model": "zeta"}


class TestSubagentsInheritTheSessionValues:
    def test_child_ctx_copies_thinking_and_grammar_from_parent(self, tmp_path):
        """종전엔 ctx 마다 env 를 다시 읽어 web 🧠·📐 노브가 팀원·delegate 에
        닿지 않았다 — 이제 부모의 현재 값을 물려받는다."""
        from agent_cli.subagent.runner import create_subagent_ctx

        parent = ContextManager(tmp_path / "s")
        parent.set_thinking(True)
        parent.set_grammar_override(False)
        child, err = create_subagent_ctx("none", parent, tmp_path / "s" / "run_x")
        assert err == "" and child is not None
        assert child.thinking is True
        assert child.grammar_override is False
        child.set_thinking(False)
        assert parent.thinking is True  # 복사본


class TestRunBootApplies:
    def test_apply_knobs_helper_orders_cli_over_env(self, tmp_path, monkeypatch):
        from agent_cli.runtime import apply_knobs

        monkeypatch.setenv("AGENT_CLI_MAX_AGENTS", "3")
        monkeypatch.setenv("AGENT_CLI_THINKING", "on")
        ctx = ContextManager(tmp_path / "s")
        reg = _Registry()
        auditor = SimpleNamespace(enabled=False)
        apply_knobs(
            {"max_agents": 7},
            ctx=ctx,
            registry=reg,
            renderer=_renderer(),
            auditor=auditor,
        )
        assert reg.max_agents == 7  # CLI
        assert ctx.thinking is True  # env
        assert auditor.enabled is False  # 기본값

    def test_minimal_renderer_auto_approve_answers_without_asking(self):
        """v10.120.0: 판정은 confirm 밖 `auto_approved` — 안전 확인이 confirm 전에 부른다."""
        r = _renderer()
        assert r.auto_approved("rm -rf build") is False  # 기본 OFF — 기록도 없다
        assert "Auto-approved" not in r.con.file.getvalue()
        r.set_auto_approve(True)
        assert r.auto_approved("rm -rf build") is True
        assert "⚡ Auto-approved (no confirmation): rm -rf build" in (
            r.con.file.getvalue()
        )


class TestChipShapeIsDeclaredInTheTable:
    """3단계 (v10.45.0, docs/knobs/DESIGN.md §5.2): 칩의 모양도 표에 있다. 프런트의
    렌더러 하나가 `ui`·`badge`·`note`·`on`·`group` 으로 그리므로, 여기서 고정하는
    것은 "모든 노브가 그려질 수 있는 선언을 가진다" 와 "묶음·배지는 서버의 말" 이다."""

    def _session(self, tmp_path, **caps):
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.binding_support import make_binding

        kw = {"supports_grammar": True}
        kw.update(caps)
        return KnobSession(
            ctx=ContextManager(tmp_path / "s"),
            registry=_Registry(),
            renderer=SimpleNamespace(auto_approve=False),
            auditor=SimpleNamespace(enabled=False, in_flight=0),
            binding=make_binding(
                model="m", capabilities=ModelCapabilities(32768, 4096, True, **kw)
            ),
        )

    def test_every_knob_has_an_icon_or_a_group(self):
        for k in KNOBS:
            assert (k.ui.icon or k.ui.group) and k.ui.placement in ("chip", "header"), (
                k.name
            )
            if k.ui.group:
                assert k.ui.group in K.KNOB_GROUPS, k.name
            if k.ui.placement == "header":
                assert isinstance(k.kind, K.Bool), k.name  # 헤더 자리는 토글만

    def test_groups_have_at_least_two_members_and_chip_names_do_not_collide(self):
        chips = []
        for k in KNOBS:
            if k.ui.placement != "chip":
                continue
            name = k.ui.group or k.name
            if name not in chips:
                chips.append(name)
        # 묶음 이름이 묶음 밖 노브 이름과 같으면 두 칩이 같은 id 를 다툰다
        for g in K.KNOB_GROUPS:
            members = [k.name for k in KNOBS if k.ui.group == g]
            assert len(members) >= 2, g
            assert all(k.ui.group == g for k in KNOBS if k.name == g), g
        assert len(chips) == len(set(chips))

    def test_state_carries_badge_note_on_group_and_scaled_bounds(self, tmp_path):
        s = self._session(tmp_path)
        by = {st["name"]: st for st in K.web_states(s)}
        assert (
            by["compaction_ratio"]["badge"] == "100%"
            and by["compaction_ratio"]["ui"]["scale"] == 100
        )
        assert by["max_agents"]["badge"] == "10"
        s.registry.max_agents = 0
        assert K.web_state(KNOB_BY_NAME["max_agents"], s)["badge"] == "∞"
        assert by["grammar"]["badge"] == "enforced" and by["grammar"]["on"] is True
        assert by["auditor"]["badge"] == "off" and by["auditor"]["on"] is False
        assert (
            by["auto_approve"]["badge"] == "no confirmations"
            and by["auto_approve"]["ui"]["placement"] == "header"
        )
        assert by["model"]["badge"] == "m" and "json_fc" in by["model"]["note"]
        assert by["thinking"]["badge"] == "off" and by["thinking"]["group"] is None
        for st in by.values():
            assert st["group"] is None or st["group"]["name"] == st["ui"]["group"]

    def test_group_badge_is_the_product_of_both_axes(self, tmp_path):
        s = self._session(tmp_path)
        g = K.web_group("stall", s)
        assert g["badge"] == "10m×4" and "at most 40 min" in g["note"]
        assert g["members"] == ["stall", "stall_attempts"] and g["icon"] == "⏳"
        s.ctx.set_stream_idle_timeout(0)
        g = K.web_group("stall", s)
        assert g["badge"] == "off" and "is off" in g["note"]
        assert KNOB_BY_NAME["stall_attempts"].locked(s)
        s.ctx.set_stream_idle_timeout(180)
        s.ctx.set_stream_max_attempts(2)
        assert K.web_group("stall", s)["badge"] == "3m×2"
        # 🧠 (v10.72.0: 묶음 아님, 노브 하나) — off / on / 미지원 모델이면 "unsupported"
        s.ctx.set_thinking(True)
        st = K.web_state(KNOB_BY_NAME["thinking"], s)
        assert st["badge"] == "on" and st["group"] is None and st["ui"]["icon"] == "🧠"
        assert "server's default" in st["note"]
        s2 = self._session(tmp_path)
        s2.binding.capabilities = s2.binding.capabilities.__class__(
            32768, 4096, False, supports_grammar=True
        )
        st2 = K.web_state(KNOB_BY_NAME["thinking"], s2)
        assert st2["badge"] == "unsupported" and st2["locked"]
        assert "thinking" not in K.KNOB_GROUPS

    def test_unavailable_group_member_hides_the_group(self):
        s = KnobSession()  # 소유자 없음
        st = K.web_state(KNOB_BY_NAME["stall"], s)
        assert st["available"] is False and st["group"] is None and st["badge"] is None

    def test_grammar_badges_say_the_fact(self, tmp_path):
        for supported, badge in (
            (True, "enforced"),
            (False, "unsupported"),
            (None, "unknown"),
        ):
            s = self._session(tmp_path, supports_grammar=supported)
            st = K.web_state(KNOB_BY_NAME["grammar"], s)
            assert st["badge"] == badge, supported
            assert st["note"]
        s = self._session(tmp_path)
        s.ctx.set_grammar_override(False)
        assert K.web_state(KNOB_BY_NAME["grammar"], s)["badge"] == "off"

    def test_grammar_knob_of_a_server_parsed_dialect(self, tmp_path):
        """호출을 서버가 파싱하는 방언에는 문법이 없다 — 지원 기록이 무엇이든 꺼져 있고 그
        사유로 잠긴다(v10.193.0). 텍스트 방언은 그대로다."""
        for supported in (True, False, None):
            s = self._session(tmp_path, supports_grammar=supported)
            s.binding.dialect = get_dialect("native_fc")
            s.ctx.set_grammar_override(True)
            st = K.web_state(KNOB_BY_NAME["grammar"], s)
            assert st["active"] is False and st["on"] is False, supported
            assert st["locked"] == (
                "this dialect has no decoding grammar — the server parses tool calls"
            )
            assert st["badge"] == "unsupported" and "server parses" in st["note"]
        for dialect in ("json_fc", "xml_fc", "hermes_json", "glm_argkey"):
            s = self._session(tmp_path)
            s.binding.dialect = get_dialect(dialect)
            st = K.web_state(KNOB_BY_NAME["grammar"], s)
            assert st["active"] is True and st["on"] is True, dialect
            assert st["locked"] is None and st["badge"] == "enforced", dialect

    def test_model_options_are_bound_to_the_session_dialect(
        self, tmp_path, monkeypatch
    ):
        import json

        import agent_cli.dialects as _dialects

        target = tmp_path / "models.json"
        target.write_text(
            json.dumps(
                {
                    "endpoints": {
                        "t": {
                            "models": {
                                "a": {"context_window": 80000, "dialect": "json_fc"},
                                "x": {"context_window": 8000, "dialect": "xml_fc"},
                            }
                        }
                    }
                }
            )
        )
        point_models(monkeypatch, target)
        monkeypatch.setattr(_dialects, "_override", None)
        s = self._session(tmp_path)
        assert K.web_state(KNOB_BY_NAME["model"], s)["options"] == ["a"]
        monkeypatch.setattr(_dialects, "_override", "json_fc")  # --dialect 강제
        assert K.web_state(KNOB_BY_NAME["model"], s)["options"] == [
            "a",
            "x",
        ]  # 강제면 전부


class TestKnobsCommand:
    """`agent-cli knobs [--json]` — 표의 정적 선언을 바깥(agent-board)에 준다."""

    def test_json_is_the_table(self):
        import json

        from agent_cli.main import app

        r = CliRunner().invoke(app, ["knobs", "--json"])
        assert r.exit_code == 0, r.output
        spec = json.loads(r.output)
        assert spec == K.table_spec()
        assert [k["name"] for k in spec] == [k.name for k in KNOBS]
        for row in spec:
            assert {
                "name",
                "label",
                "help",
                "flag",
                "short",
                "env",
                "kind",
                "choices",
                "choice_groups",
                "default",
                "min",
                "max",
                "off",
                "pattern",
                "ui",
            } == set(row)
            assert row["kind"] in (
                *("text", "choice", "bool", "number", "duration", "list"),
            )
        by = {k["name"]: k for k in spec}
        assert (
            by["model"]["short"] == "-m" and by["model"]["ui"]["control"] == "options"
        )
        # 묶음 노브도 아이콘을 든다 — 보드 칩이 ⚙ 로 떨어지지 않게 (v10.46.1)
        assert by["thinking"]["ui"]["icon"] == "🧠"
        assert by["stall"]["ui"]["icon"] == "⏳" == by["stall_attempts"]["ui"]["icon"]
        assert by["grammar"]["ui"]["icon"] == "📐"
        assert all(k["ui"]["icon"] for k in spec)
        # v10.72.0: 🧠 는 on/off 둘뿐이고 묶음이 아니다; reasoning_effort 는 표에 없다
        assert by["thinking"]["choices"] == ["off", "on"]
        assert by["thinking"]["ui"]["group"] == "" and "reasoning_effort" not in by
        assert by["stall"]["kind"] == "duration" and by["stall"]["default"] == 600

    def test_the_table_carries_the_ranges(self):
        """보드가 글을 만들 때 이 범위로 검사한다 — 방이 거절할 값을 저장하지 않게 (v10.194.0)."""
        got = {
            r["name"]: (r["min"], r["max"], r["off"])
            for r in K.table_spec()
            if (r["min"], r["max"], r["off"]) != (None, None, None)
        }
        assert got == {
            "temperature": (0.0, 2.0, None),
            "top_p": (0.0, 1.0, None),
            "compaction_ratio": (0.5, 1.0, None),
            "stall": (60, 3600, 0),
            "stall_attempts": (1, 10, None),
        }

    def test_plain_lists_every_knob(self):
        from agent_cli.main import app

        r = CliRunner().invoke(app, ["knobs"])
        assert r.exit_code == 0, r.output
        out = _plain(r.output)
        for k in KNOBS:
            assert k.name[:8] in out, k.name  # 좁은 터미널은 열을 줄임표로 접는다


class TestReferenceFollowsTheTable:
    def test_cli_table_rows_carry_env_and_chip_icon(self):
        """docs/REFERENCE.md 의 CLI 표 한 줄에 그 노브의 env 와 칩 아이콘(묶음은 묶음 아이콘)이
        함께 적혀 있다 — 세 표면이 한 노브라는 사실이 문서에서도 한 줄이다."""
        ref = (_PKG.parent / "docs" / "REFERENCE.md").read_text(encoding="utf-8")
        for k in KNOBS:
            row = next(
                (ln for ln in ref.splitlines() if ln.startswith(f"| `{k.flag}`")),
                None,
            )
            assert row, k.flag
            assert k.env in row, (k.flag, k.env)
            icon = k.ui.icon or K.KNOB_GROUPS[k.ui.group].icon
            assert icon in row, (k.flag, icon)
        assert "agent-cli knobs" in ref


class TestSamplingKnobs:
    """🎲 temperature·top_p (v10.69.0, docs/knobs/DESIGN.md §7): 값이 **없음**(auto)이
    뜻을 가지는 첫 숫자 노브. 세션 노브 > models.json 엔트리 > 보내지 않음 — 여기서
    고정하는 것은 "auto 는 키를 지운다", 범위 clamp, 묶음 배지·설명이 출처를 말한다,
    서브에이전트가 복사로 물려받는다, CLI 가 `auto` 를 받는다."""

    def _session(self, tmp_path, **caps):
        from agent_cli.providers.capabilities import ModelCapabilities
        from tests.binding_support import make_binding

        return KnobSession(
            ctx=ContextManager(tmp_path / "s"),
            registry=_Registry(),
            renderer=SimpleNamespace(auto_approve=False),
            auditor=SimpleNamespace(enabled=False, in_flight=0),
            binding=make_binding(
                model="m",
                capabilities=ModelCapabilities(
                    32768, 4096, False, supports_grammar=True, **caps
                ),
            ),
        )

    def test_optional_number_parses_auto_to_none(self):
        kind = K.Number(float, unit="0-2", optional=True)
        for text in ("auto", "", "  AUTO ", None, "none"):
            assert kind.parse(text) is None, text
        assert kind.parse("0.2") == 0.2 and kind.parse(1) == 1.0
        with pytest.raises(ValueError):
            kind.parse("warm")
        assert "auto" in kind.describe()
        # 보통 숫자는 그대로 — None·빈 값은 오류
        with pytest.raises(ValueError):
            K.Number(float).parse("")

    def test_default_is_auto_and_sends_nothing(self, tmp_path):
        s = self._session(tmp_path)
        for name in ("temperature", "top_p"):
            k = KNOB_BY_NAME[name]
            assert k.default is None and k.get(s) is None
            assert isinstance(k.kind, K.Number) and k.kind.optional
        assert s.ctx.sampling == {}
        from agent_cli.providers.base import resolve_sampling

        assert resolve_sampling(s.binding.capabilities, s.ctx.sampling) == {}

    def test_out_of_range_is_refused_and_auto_removes_the_key(self, tmp_path):
        s = self._session(tmp_path)
        t, p = KNOB_BY_NAME["temperature"], KNOB_BY_NAME["top_p"]
        assert t.set(s, 0.2) == 0.2 and s.ctx.sampling == {"temperature": 0.2}
        with pytest.raises(ValueError, match="must be between 0 and 2; got 3"):
            t.parse(3)
        with pytest.raises(ValueError, match="must be between 0 and 1; got -1"):
            p.parse(-1)
        assert t.set(s, t.parse(2)) == 2.0 and p.set(s, p.parse(0)) == 0.0  # 양 끝
        assert s.ctx.sampling == {"temperature": 2.0, "top_p": 0.0}
        assert t.set(s, None) is None
        assert s.ctx.sampling == {"top_p": 0.0}  # 서로를 지우지 않는다
        assert p.set(s, t.parse("auto")) is None and s.ctx.sampling == {}

    def test_group_badge_and_note_say_the_source(self, tmp_path):
        s = self._session(tmp_path, temperature=0.3)
        g = K.web_group("sampling", s)
        assert g["icon"] == "🎲" and g["members"] == ["temperature", "top_p"]
        assert (
            g["badge"] == "auto"
        )  # 세션이 정한 값이 없다 — 엔트리 값은 설명 줄이 말한다
        assert "temperature 0.3 from models.json" in g["note"]
        assert "top_p: server default" in g["note"]
        st = K.web_state(KNOB_BY_NAME["temperature"], s)
        assert (st["min"], st["max"], st["step"]) == (0.0, 2.0, 0.05)
        assert st["effective"] == 0.3 and st["source"] == "models.json"
        assert st["pick"] == 0.3 and st["on"] is False and st["badge"] == "auto"
        assert st["ui"]["control"] == "optional" and st["ui"]["group"] == "sampling"
        # auto 를 풀 때 먹일 값 — 실효값이 없으면 1.0(효과 없음)
        assert K.web_state(KNOB_BY_NAME["top_p"], s)["pick"] == 1.0

        KNOB_BY_NAME["temperature"].set(s, 0.2)
        assert K.web_group("sampling", s)["badge"] == "T 0.2"
        st = K.web_state(KNOB_BY_NAME["temperature"], s)
        assert st["source"] == "session" and st["on"] is True and st["badge"] == "0.2"
        KNOB_BY_NAME["top_p"].set(s, 0.9)
        g = K.web_group("sampling", s)
        assert g["badge"] == "T 0.2 · p 0.9"
        assert "temperature 0.2 (this session)" in g["note"]
        assert "top_p 0.9 (this session)" in g["note"]

    def test_child_ctx_copies_sampling_from_parent(self, tmp_path):
        from agent_cli.subagent.runner import create_subagent_ctx

        parent = ContextManager(tmp_path / "s")
        parent.set_sampling("temperature", 0.2)
        child, err = create_subagent_ctx("none", parent, tmp_path / "s" / "run_x")
        assert err == "" and child.sampling == {"temperature": 0.2}
        child.set_sampling("temperature", None)
        assert parent.sampling == {"temperature": 0.2}  # 복사본

    def test_cli_accepts_numbers_and_auto(self):
        app = typer.Typer()
        seen: dict = {}

        @app.command()
        @K.knob_options
        def q(knob_args: dict | None = None):
            seen.update(knob_args or {})

        r = CliRunner().invoke(app, ["--temperature", "0.2", "--top-p", "auto"])
        assert r.exit_code == 0, r.output
        assert seen == {"temperature": 0.2, "top_p": None}
        # auto 는 "주지 않음" 과 같다 — 부팅값은 env → 기본값(None)으로
        assert resolve_all(seen, environ={})["top_p"] is None
        assert (
            resolve_all({}, environ={"AGENT_CLI_TEMPERATURE": "0.6"})["temperature"]
            == 0.6
        )
        r = CliRunner().invoke(app, ["--temperature", "warm"])
        assert r.exit_code != 0
