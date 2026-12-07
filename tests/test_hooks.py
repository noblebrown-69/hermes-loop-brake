"""The two Hermes hooks end to end against a throwaway HERMES_HOME (no Hermes core needed)."""
from __future__ import annotations

import json
import sys
import types
import unittest
from unittest import mock

from helpers import PLUGIN, TmpRoot, load_package, sub
from test_capability import MARK, fake_core


class Hooks(TmpRoot):
    def setUp(self):
        super().setUp()
        self.pkg = load_package()
        self.cap = sub("capability")
        self.cap.reset_for_tests()
        self.pkg._LIMITER = sub("limits").Limiter()
        self.pkg._CFG.update(mtime=None, path=None)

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

    def events(self):
        d = self.root / "logs" / PLUGIN
        return [json.loads(l) for f in sorted(d.glob("*.jsonl")) for l in f.read_text().splitlines()] if d.is_dir() else []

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

    def test_use_core_halt_false_never_appends_marker(self):
        (self.root / "config.yaml").write_text(
            "plugins:\n  entries:\n    loop-brake:\n      settings: {use_core_halt: false}\n")
        with mock.patch.dict(sys.modules, fake_core()):
            out = self.drive(6)
        self.assertNotIn(MARK, out[4][1])
        self.assertIsNotNone(out[5][0])

    def test_profile_budget_override_and_config_reload(self):
        cfg = self.root / "config.yaml"
        cfg.write_text("plugins:\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 3}\n")
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            out = self.drive(5, tool="read_file", args=None)  # distinct request ids: only the budget can trip
        self.assertEqual([b is None for b, _ in out], [True] * 3 + [False] * 2)
        self.assertIn("budget (3 calls)", out[2][1])
        self.assertEqual(self.events()[0]["kind"], "budget")

    def test_named_profile_logs_to_shared_root(self):
        home = self.profile("alpha")
        with mock.patch.dict(sys.modules, fake_core(marker=None)), \
                mock.patch.object(self.pkg, "_home", lambda: home):
            self.drive(5)
        ev = self.events()
        self.assertEqual([e["profile"] for e in ev], ["alpha"])
        self.assertFalse((home / "logs").exists())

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


if __name__ == "__main__":
    unittest.main()
