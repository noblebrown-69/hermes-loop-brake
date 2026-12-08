"""The two Hermes hooks end to end against a throwaway HERMES_HOME (no Hermes core needed)."""
from __future__ import annotations

import json
import sys
import types
import unittest
from unittest import mock

from helpers import PLUGIN, ROOT, TmpRoot, load_package, needs_hermes_yaml, sub
from test_capability import MARK, fake_core


class _Base(TmpRoot):
    def setUp(self):
        super().setUp()
        self.pkg = load_package()
        self.cap = sub("capability")
        self.cap.reset_for_tests()
        self.pkg._LIMITER = sub("limits").Limiter()
        self.pkg._CFG.clear()
        self.pkg._CTX = None

    def tearDown(self):
        self.cap.reset_for_tests()
        super().tearDown()

    def drive(self, n, tool="web_search", args=None, turn="turn-1", **extra):
        """Run n calls through both hooks; returns [(blocked_message | None, final_result)]."""
        out = []
        for i in range(n):
            a = args if args is not None else {"query": "secret-query-text", "request_id": f"r{i}"}
            kw = dict(turn_id=turn, tool_call_id=f"c{i}", session_id="s", task_id="t", **extra)
            block = self.pkg.on_pre_tool_call(tool_name=tool, args=a, **kw)
            if block:
                assert block["action"] == "block"
                out.append((block["message"], None))
                continue
            res = self.pkg.on_transform_tool_result(tool_name=tool, args=a, result='{"ok": true}', status="ok", **kw)
            out.append((None, res or '{"ok": true}'))
        return out

    def events(self, home=None):
        d = (home or self.root) / "logs" / PLUGIN
        return [json.loads(l) for f in sorted(d.glob("*.jsonl")) for l in f.read_text().splitlines()] if d.is_dir() else []


class Hooks(_Base):
    def test_stock_core_refuses_and_logs(self):
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            out = self.drive(9)
        self.assertEqual([b is None for b, _ in out], [True] * 5 + [False] * 4)
        self.assertNotIn("terminal-stop", out[4][1])
        self.assertIn("STOP: web_search was called 5 times in a row", out[4][1])
        ev = self.events()
        self.assertEqual([e["event"] for e in ev], ["stop", "refused", "refused", "refused"])  # refusals capped at 3 per turn
        self.assertTrue(all(e["kind"] == "repeat" and e["profile"] == "default" for e in ev))
        self.assertTrue(all(len(e["detail"]) < 100 for e in ev))
        self.assertNotIn("secret-query-text", json.dumps(ev))  # arguments never reach the log

    def test_marker_core_gets_the_marker_on_the_tripping_call_only(self):
        with mock.patch.dict(sys.modules, fake_core()):
            out = self.drive(7)
        self.assertIn(MARK, out[4][1])
        self.assertTrue(all(MARK not in (r or "") for _, r in out[:4]))
        self.assertTrue(all(b is not None and MARK not in b for b, _ in out[5:]))

    @needs_hermes_yaml
    def test_use_core_halt_false_never_appends_marker(self):
        (self.root / "config.yaml").write_text(
            "plugins:\n  entries:\n    loop-brake:\n      settings: {use_core_halt: false}\n")
        with mock.patch.dict(sys.modules, fake_core()):
            out = self.drive(6)
        self.assertNotIn(MARK, out[4][1])
        self.assertIsNotNone(out[5][0])

    @needs_hermes_yaml
    def test_profile_budget_override_and_config_reload(self):
        cfg = self.root / "config.yaml"
        cfg.write_text("plugins:\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 3}\n")
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            out = self.drive(5, tool="read_file", args=None)  # distinct request ids: only the budget can trip
        self.assertEqual([b is None for b, _ in out], [True] * 3 + [False] * 2)
        self.assertIn("budget (3 calls)", out[2][1])
        self.assertEqual(self.events()[0]["kind"], "budget")

    def test_named_profile_logs_to_its_own_home(self):
        home = self.profile("alpha")
        with mock.patch.dict(sys.modules, fake_core(marker=None)), \
                mock.patch.object(self.pkg, "_home", lambda: home):
            self.drive(5)
        ev = self.events(home)
        self.assertEqual([e["event"] for e in ev][:1], ["stop"])
        self.assertTrue(all(e["profile"] == "alpha" for e in ev))
        self.assertFalse((self.root / "logs").exists(), "nothing may land in the default root")

    def test_failed_result_status_keeps_the_streak(self):
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            outs = []
            for i in range(5):
                kw = dict(turn_id="t", tool_call_id=f"c{i}", session_id="s", task_id="t")
                self.pkg.on_pre_tool_call(tool_name="terminal", args={"command": "x"}, **kw)
                outs.append(self.pkg.on_transform_tool_result(tool_name="terminal", args={"command": "x"},
                                                              result="boom", status="error", **kw))
        self.assertIn("STOP:", outs[4])

    def test_hook_errors_fail_open(self):
        with mock.patch.object(self.pkg._LIMITER, "before", side_effect=RuntimeError("bug")):
            self.assertIsNone(self.pkg.on_pre_tool_call(tool_name="x", args={}, turn_id="t"))
        with mock.patch.object(self.pkg._LIMITER, "after", side_effect=RuntimeError("bug")):
            self.assertIsNone(self.pkg.on_transform_tool_result(tool_name="x", args={}, result="r", turn_id="t"))

    def test_non_string_result_is_left_alone(self):
        self.assertIsNone(self.pkg.on_transform_tool_result(tool_name="x", args={}, result={"a": 1}, turn_id="t"))

    def test_register_declares_exactly_the_manifest_hooks(self):
        names = []
        ctx = types.SimpleNamespace(register_hook=lambda n, fn: names.append(n))
        self.pkg.register(ctx)
        self.assertEqual(sorted(names), ["pre_tool_call", "transform_tool_result"])


class FakeCtx:
    """The slice of Hermes' PluginContext the plugin uses: get_config(key, default) reads
    ``plugins.entries.loop-brake.settings.<key>``; register_hook records the hooks."""

    def __init__(self, settings=None):
        self.settings = dict(settings or {})
        self.asked = []
        self.hooks = []

    def get_config(self, key, default=None):
        self.asked.append(key)
        return self.settings.get(key, default)

    def register_hook(self, name, fn):
        self.hooks.append(name)


class ConfiguredLimits(_Base):
    """Settings arrive through ``ctx.get_config``. No config.yaml exists and PyYAML is blocked, so the
    limits below can only have come from the context (Hermes' runtime ships no PyYAML)."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(sys.modules, {"yaml": None})  # `import yaml` raises ImportError
        patch.start()
        self.addCleanup(patch.stop)
        self.assertFalse((self.root / "config.yaml").exists())

    def register(self, **settings):
        ctx = FakeCtx(settings)
        self.pkg.register(ctx)
        return ctx

    def test_configured_budget_loads_from_ctx_and_trips(self):
        ctx = self.register(max_calls_per_turn=3)
        self.assertEqual(self.pkg.settings()["max_calls_per_turn"], 3)
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            out = self.drive(5, tool="read_file", args=None)
        self.assertEqual([b is None for b, _ in out], [True] * 3 + [False] * 2)
        self.assertIn("budget (3 calls)", out[2][1])
        self.assertEqual(self.events()[0]["kind"], "budget")
        self.assertIn("max_calls_per_turn", ctx.asked)

    def test_configured_repeat_limit_exempt_and_halt_flag_load(self):
        self.register(repeat_limit=3, repeat_exempt=["web_search"], use_core_halt=False)
        s = self.pkg.settings()
        self.assertEqual((s["repeat_limit"], s["repeat_exempt"], s["use_core_halt"]), (3, ["web_search"], False))
        self.register(repeat_limit=3)
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            out = self.drive(5, tool="terminal", args={"command": "same"})
        self.assertEqual([b is None for b, _ in out], [True] * 3 + [False] * 2)

    def test_only_plugin_relative_keys_are_requested(self):
        ctx = self.register()
        self.pkg.settings()
        self.assertEqual(sorted(ctx.asked), sorted(self.pkg.DEFAULTS))
        self.assertTrue(all("." not in k and not k.startswith("plugins") for k in ctx.asked))

    def test_unset_keys_keep_their_defaults(self):
        self.register(max_calls_per_turn=7)
        s = self.pkg.settings()
        self.assertEqual((s["max_calls_per_turn"], s["repeat_limit"], s["log_retention_days"]), (7, 5, 30))

    def test_settings_are_re_read_when_config_yaml_changes(self):
        ctx = self.register(max_calls_per_turn=3)
        self.assertEqual(self.pkg.settings()["max_calls_per_turn"], 3)
        ctx.settings["max_calls_per_turn"] = 9
        self.assertEqual(self.pkg.settings()["max_calls_per_turn"], 3)  # unchanged file: cached
        cfg = self.root / "config.yaml"
        cfg.write_text("# edited\n")
        import os
        os.utime(cfg, (cfg.stat().st_atime, cfg.stat().st_mtime + 5))
        self.assertEqual(self.pkg.settings()["max_calls_per_turn"], 9)

    def test_junk_values_fall_back_to_defaults(self):
        self.register(max_calls_per_turn="lots", repeat_limit=None, use_core_halt="yes", repeat_exempt="a")
        s = self.pkg.settings()
        self.assertEqual((s["max_calls_per_turn"], s["repeat_limit"], s["use_core_halt"], s["repeat_exempt"]),
                         (400, 5, True, []))

    @needs_hermes_yaml
    def test_a_broken_ctx_falls_back_to_the_file(self):
        (self.root / "config.yaml").write_text(
            "plugins:\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 4}\n")

        class Broken(FakeCtx):
            def get_config(self, key, default=None):
                raise RuntimeError("no config API")

        self.pkg.register(Broken())
        self.assertEqual(self.pkg.settings()["max_calls_per_turn"], 4)

    def test_without_ctx_or_file_the_defaults_apply(self):
        self.assertEqual(self.pkg.settings()["max_calls_per_turn"], 400)

    def test_dashboard_view_is_off_by_default(self):
        self.assertIs(self.pkg.DEFAULTS["dashboard_all_profiles"], False)
        self.register()
        self.assertIs(self.pkg.settings()["dashboard_all_profiles"], False)
        self.register(dashboard_all_profiles=True)
        self.pkg._CFG.clear()
        self.assertIs(self.pkg.settings()["dashboard_all_profiles"], True)
        self.register(dashboard_all_profiles="true")  # only a real boolean opts in
        self.pkg._CFG.clear()
        self.assertIs(self.pkg.settings()["dashboard_all_profiles"], False)

    def test_register_still_declares_exactly_the_manifest_hooks(self):
        ctx = self.register()
        self.assertEqual(sorted(ctx.hooks), ["pre_tool_call", "transform_tool_result"])


class NoPyYAML(unittest.TestCase):
    def test_shipped_code_never_imports_pyyaml(self):
        import re
        offenders = []
        for py in ROOT.rglob("*.py"):
            rel = py.relative_to(ROOT)
            if rel.parts[0] in ("tests", "scripts") or any(p.startswith(".") for p in rel.parts):
                continue
            if re.search(r"^\s*(import yaml|from yaml\b)", py.read_text(), re.M):
                offenders.append(str(rel))
        self.assertEqual(offenders, [])

    def test_plugin_yaml_declares_no_python_dependencies(self):
        text = (ROOT / "plugin.yaml").read_text()
        self.assertIn("python_dependencies: []", text)


if __name__ == "__main__":
    unittest.main()
