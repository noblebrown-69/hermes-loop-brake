"""capability.py: runtime detection of a core that ends the turn on a terminal-stop marker.

Fake ``agent.tool_guardrails`` modules stand in for the three kinds of core; nothing real is
patched or imported from Hermes."""
from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from helpers import sub

MARK = "[hermes:" "terminal-stop]"


def fake_core(marker=MARK, halts=True, boom=False):
    mod = types.ModuleType("agent.tool_guardrails")
    if marker is not None:
        mod.TERMINAL_STOP_MARKER = marker

    class Decision:
        def __init__(self, action):
            self.action = action

    class Controller:
        def after_call(self, tool, args, result):
            if boom:
                raise RuntimeError("controller exploded")
            return Decision("halt" if halts and marker and marker in (result or "") else "allow")

    mod.ToolCallGuardrailController = Controller
    agent = types.ModuleType("agent")
    agent.tool_guardrails = mod
    return {"agent": agent, "agent.tool_guardrails": mod}


class Probe(unittest.TestCase):
    def setUp(self):
        self.cap = sub("capability")
        self.cap.reset_for_tests()

    def tearDown(self):
        self.cap.reset_for_tests()

    def test_core_that_halts_on_marker(self):
        with mock.patch.dict(sys.modules, fake_core()):
            r = self.cap.probe(force=True)
            self.assertEqual((r["mode"], r["marker"]), ("core-halt", MARK))
            self.assertEqual(self.cap.halt_marker(), MARK)

    def test_stock_core_has_no_marker(self):
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            r = self.cap.probe(force=True)
            self.assertEqual((r["mode"], r["marker"]), ("refuse-only", None))
            self.assertIsNone(self.cap.halt_marker())

    def test_marker_known_but_no_halt_is_refuse_only(self):
        with mock.patch.dict(sys.modules, fake_core(halts=False)):
            r = self.cap.probe(force=True)
            self.assertEqual((r["mode"], r["marker"]), ("refuse-only", None))
            self.assertIn("did not halt", r["reason"])

    def test_probe_error_is_refuse_only_not_a_crash(self):
        with mock.patch.dict(sys.modules, fake_core(boom=True)):
            r = self.cap.probe(force=True)
            self.assertEqual((r["mode"], r["marker"]), ("refuse-only", None))

    def test_core_not_importable_is_unknown_and_not_cached(self):
        with mock.patch.dict(sys.modules, {"agent": None, "agent.tool_guardrails": None}):
            r = self.cap.probe(force=True)
            self.assertEqual((r["mode"], r["marker"]), ("unknown", None))
        with mock.patch.dict(sys.modules, fake_core()):
            self.assertEqual(self.cap.probe()["mode"], "core-halt")  # not stuck on the earlier miss

    def test_result_is_cached_once_known(self):
        with mock.patch.dict(sys.modules, fake_core()):
            self.assertEqual(self.cap.probe(force=True)["mode"], "core-halt")
        with mock.patch.dict(sys.modules, fake_core(marker=None)):
            self.assertEqual(self.cap.probe()["mode"], "core-halt")  # cached
            self.assertEqual(self.cap.probe(force=True)["mode"], "refuse-only")

    def test_probe_leaves_core_untouched(self):
        mods = fake_core()
        before = dict(vars(mods["agent.tool_guardrails"]))
        with mock.patch.dict(sys.modules, mods):
            self.cap.probe(force=True)
        self.assertEqual(before, dict(vars(mods["agent.tool_guardrails"])))


if __name__ == "__main__":
    unittest.main()
