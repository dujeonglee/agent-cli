"""LINUX_VERSION_CODE defaults to the newest kernel (v9.24.9).

Before, with no ``.agent-cli/defconfig`` both branches of every
``#if LINUX_VERSION_CODE …`` stayed in the parse. Two real losses came out of
that (measured on an out-of-tree Wi-Fi driver, 1146 C/H files):

* a function whose body carries a branch that opens a block in each arm
  (``#if … if (a) { #else if (b) { #endif … }``) is unbalanced for
  tree-sitter — 96 such functions were missing from the index entirely;
* the compat idiom that splits only the SIGNATURE across the branches, body
  after ``#endif``, was indexed as two bodiless declarations.

Now the newest branch is taken unless the defconfig says otherwise.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_cli.code_index import build
from agent_cli.code_index import preproc as P
from tests.code_index.helpers import close_handed, handed_index

DRV_C = """\
#include <linux/version.h>

/* 1. a whole function per branch */
#if (LINUX_VERSION_CODE >= KERNEL_VERSION(5, 10, 0))
static int setup_new(struct device *dev)
{
	return helper_new(dev);
}
#else
static int setup_old(struct device *dev)
{
	return helper_old(dev);
}
#endif

/* 2. only the signature branches, shared body */
#if (LINUX_VERSION_CODE >= KERNEL_VERSION(6, 1, 0))
static int drv_probe(struct platform_device *pdev, const struct of_device_id *id)
#else
static int drv_probe(struct platform_device *pdev)
#endif
{
	int ret = probe_common(pdev);
	return ret;
}

/* 3. a block opened in each arm (unbalanced when both stay) */
irqreturn_t wdog_isr(int irq, void *data)
{
	int ret = 0;
#if (LINUX_VERSION_CODE >= KERNEL_VERSION(5, 4, 0))
	if (recovery_disabled(data)) {
#else
	if (mxman_recovery_disabled()) {
#endif
		ret = 1;
	}
	return ret;
}

/* 4. an elif chain */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 6, 0)
#define DRV_API 3
#elif LINUX_VERSION_CODE >= KERNEL_VERSION(5, 4, 0)
#define DRV_API 2
#else
#define DRV_API 1
#endif

/* 5. a plain function after all of it */
int drv_after(void)
{
	return drv_probe(0) + setup_new(0);
}
"""


def _index(root: Path, defconfig: str | None = None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "drv.c").write_text(DRV_C)
    defs = None
    if defconfig is not None:
        defs = root / ".agent-cli" / "defconfig"
        defs.parent.mkdir(parents=True, exist_ok=True)
        defs.write_text(defconfig)
    db = root / ".agent-cli" / "code_index.db"
    close_handed(db)
    build(root, db, defs_path=defs, verbose=False)
    return handed_index(db)


def _defs(store) -> dict[str, list[tuple[int, int, bool]]]:
    out: dict = {}
    for s in store.find_symbols(file="drv.c"):
        out.setdefault(s["name"], []).append(
            (s["line"], s["end_line"], bool(s["is_definition"]))
        )
    return out


class TestNoDefconfigTakesTheNewestBranch:
    def test_signature_split_is_one_definition_with_its_body(self, tmp_path):
        d = _defs(_index(tmp_path))
        # 18: the `#if` signature … 25: the closing brace of the shared body
        assert d["drv_probe"] == [(18, 25, True)]

    def test_block_opened_in_each_arm_no_longer_swallows_the_function(self, tmp_path):
        d = _defs(_index(tmp_path))
        assert d["wdog_isr"] == [(28, 39, True)]

    def test_only_the_newest_variant_is_indexed(self, tmp_path):
        d = _defs(_index(tmp_path))
        assert "setup_new" in d and "setup_old" not in d
        assert [r[0] for r in d["DRV_API"]] == [43]  # the 6.6 arm only

    def test_line_numbers_of_later_code_are_unchanged(self, tmp_path):
        assert _defs(_index(tmp_path))["drv_after"] == [(51, 54, True)]

    def test_the_assumption_is_recorded_in_the_index(self, tmp_path):
        info = _index(tmp_path).meta["preprocessing"]
        assert info["linux_version_code"] == P.LINUX_VERSION_CODE_DEFAULT
        assert info["linux_version_code_source"] == "default"


class TestDefconfigWins:
    @pytest.mark.parametrize(
        "value",
        ["393472", "0x060100", "KERNEL_VERSION(6, 1, 0)", "KERNEL_VERSION(6,1,0)"],
        ids=["decimal", "hex", "macro", "macro-nospace"],
    )
    def test_6_1_0_in_any_notation(self, tmp_path, value):
        """`KERNEL_VERSION(6, 1, 0)` as a value used to prune NOTHING, silently."""
        store = _index(tmp_path, f"// target\n#define LINUX_VERSION_CODE {value}\n")
        d = _defs(store)
        assert d["drv_probe"] == [(18, 25, True)]  # 6.1 ≥ 6.1 → first arm
        assert [r[0] for r in d["DRV_API"]] == [45]  # 6.1: the 5.4 ≤ v < 6.6 arm
        info = store.meta["preprocessing"]
        assert info["linux_version_code_source"] == "defconfig"
        assert info["linux_version_code"] == P.resolve_kernel_version(value)

    def test_an_old_kernel_selects_the_old_arms(self, tmp_path):
        d = _defs(
            _index(tmp_path, "#define LINUX_VERSION_CODE KERNEL_VERSION(5, 0, 0)\n")
        )
        assert "setup_old" in d and "setup_new" not in d
        assert d["drv_probe"] == [(20, 25, True)]  # the #else signature + body
        assert [r[0] for r in d["DRV_API"]] == [47]
        assert d["wdog_isr"] == [(28, 39, True)]

    def test_config_only_defconfig_still_gets_the_default_version(self, tmp_path):
        store = _index(tmp_path, "#define CONFIG_PM 1\n")
        assert store.meta["preprocessing"]["linux_version_code_source"] == "default"
        assert _defs(store)["drv_probe"] == [(18, 25, True)]

    def test_undef_keeps_both_arms_like_before(self, tmp_path):
        """`#undef LINUX_VERSION_CODE` is an explicit choice — respected, no default."""
        store = _index(tmp_path, "#undef LINUX_VERSION_CODE\n")
        info = store.meta["preprocessing"]
        assert info["linux_version_code"] == "undef"
        assert info["linux_version_code_source"] == "defconfig"


class TestUnrelatedFilesAreNotTouched:
    def test_unifdef_is_not_run_on_files_without_the_symbol(
        self, tmp_path, monkeypatch
    ):
        """The default flag must not cost a unifdef run per C file of a
        project that has nothing to do with the kernel."""
        calls = []
        monkeypatch.setattr(P, "_apply_unifdef", lambda t, f: calls.append(f) or t)
        root = tmp_path / "plain"
        root.mkdir()
        (root / "a.c").write_text(
            "#ifdef DEBUG\nint dbg;\n#endif\nint main(void) { return 0; }\n"
        )
        # `LINUX_VERSION_CODE` mentioned only outside a conditional directive
        (root / "b.c").write_text(
            "/* LINUX_VERSION_CODE */\n#define V LINUX_VERSION_CODE\nint b;\n"
        )
        build(root, root / "db", defs_path=None, verbose=False)
        assert calls == []

    def test_pure_python_backend_gives_the_same_index(self, tmp_path, monkeypatch):
        """No system `unifdef` on PATH → the bundled implementation, same result."""
        system = _defs(_index(tmp_path / "sys"))
        monkeypatch.setattr(P, "UNIFDEF_BIN", None)
        assert _defs(_index(tmp_path / "pure")) == system


class TestTheToolSurfacesIt:
    @pytest.fixture
    def proj(self, tmp_path, monkeypatch):
        root = tmp_path / "proj"
        root.mkdir()
        (root / "drv.c").write_text(DRV_C)
        monkeypatch.chdir(root)
        return root

    def test_index_meta_records_the_assumption(self, proj):
        """v10.92.0: `build` 모드가 없어져 가정은 색인 메타에만 남는다 — 모델에겐
        선언만 잡힌 관찰의 defconfig 힌트가 같은 사실을 말한다."""
        from agent_cli.tools.code_index import _ensure_index

        with _ensure_index() as (store, _):
            pp = store.meta["preprocessing"]
        assert pp["linux_version_code_source"] == "default"
        assert pp["linux_version_code"] == "0xffffff"

    def test_index_meta_with_a_defconfig_version(self, proj):
        from agent_cli.tools.code_index import _ensure_index

        (proj / ".agent-cli").mkdir(exist_ok=True)
        (proj / ".agent-cli" / "defconfig").write_text(
            "#define LINUX_VERSION_CODE KERNEL_VERSION(6, 1, 0)\n"
        )
        with _ensure_index() as (store, _):
            pp = store.meta["preprocessing"]
        assert str(pp["linux_version_code"]) == "393472"
        assert pp["linux_version_code_source"] != "default"

    def test_on_demand_parse_outside_the_root_uses_the_same_default(
        self, tmp_path, monkeypatch
    ):
        from agent_cli.tools.code_index import _dispatch_one

        root = tmp_path / "root"
        root.mkdir()
        (root / "x.py").write_text("def x():\n    pass\n")
        outside = tmp_path / "elsewhere" / "drv.c"
        outside.parent.mkdir()
        outside.write_text(DRV_C)
        monkeypatch.chdir(root)
        out = _dispatch_one(
            {"mode": "fetch", "path": str(outside), "name": "drv_probe"}
        ).output
        # the NEWEST signature with the body — without the default the parser
        # happens to pair the `#else` (old) signature with the body instead
        assert out.startswith("# drv_probe (function) :18-25")
        assert "of_device_id" in out and "probe_common(pdev)" in out

    def test_the_model_is_told_how_to_set_it(self):
        """v10.76.1: 안내는 도구 가이드(매 요청)가 아니라 **선언만 잡힌 그 관찰**에
        붙는다 — C 를 안 다루는 요청에 ~180 tok 을 싣지 않는다. 가이드엔 없다."""
        from agent_cli import dialects
        from agent_cli.prompts.system_prompt import _build_tools_section
        from agent_cli.tools.code_index import DEFCONFIG_HINT

        guide = _build_tools_section(["code_index"], dialects.get("json_fc"))
        assert "defconfig" not in guide
        flat = " ".join(DEFCONFIG_HINT.split())
        assert ".agent-cli/defconfig" in flat
        assert "#define LINUX_VERSION_CODE" in flat
        assert "KERNEL_VERSION(6, 1, 0)" in flat
        assert ">= KERNEL_VERSION(...)" in flat and "ask the user" not in flat

    def test_hint_only_for_c_declarations_without_a_defconfig(self, tmp_path):
        from agent_cli.tools.code_index import DEFCONFIG_HINT, _defconfig_hint

        decl_c = [{"file": "drv.h", "is_definition": False}]
        assert _defconfig_hint(decl_c, tmp_path).strip() == DEFCONFIG_HINT
        # 정의가 하나라도 있으면 · C 가 아니면 · defconfig 가 이미 있으면 → 없음
        assert (
            _defconfig_hint(
                decl_c + [{"file": "drv.c", "is_definition": True}], tmp_path
            )
            == ""
        )
        assert (
            _defconfig_hint([{"file": "a.py", "is_definition": False}], tmp_path) == ""
        )
        assert _defconfig_hint([], tmp_path) == ""
        (tmp_path / ".agent-cli").mkdir()
        (tmp_path / ".agent-cli" / "defconfig").write_text("#define CONFIG_X 1\n")
        assert _defconfig_hint(decl_c, tmp_path) == ""


def test_lookup_of_a_declaration_only_c_symbol_carries_the_hint(tmp_path, monkeypatch):
    """끝에서 끝: 헤더 선언만 있는 C 심볼의 lookup 관찰 끝에 안내가 붙는다."""
    from agent_cli.tools.code_index import DEFCONFIG_HINT, _dispatch_one

    root = tmp_path / "root"
    root.mkdir()
    (root / "drv.h").write_text("int drv_probe(struct device *dev);\n")
    monkeypatch.chdir(root)
    out = _dispatch_one({"mode": "lookup", "name": "drv_probe"}).output
    assert "drv_probe" in out and out.endswith(DEFCONFIG_HINT)
