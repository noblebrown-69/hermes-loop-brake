"""Integration: load the plugin through Hermes' own loader in a throwaway HERMES_HOME and drive the
real hook dispatchers and the core guardrail controller. No model, no gateway, no real profile.

The Hermes core is found, in order, from HERMES_AGENT_DIR, the interpreter's own ``hermes_cli``, or
~/.hermes/hermes-agent. Set HERMES_STOCK_DIR to a second, unmodified checkout to run the same
checks against stock Hermes as well (the clean-room test needs it). What each core is expected to
do is read from its source, not from the plugin: a core whose guardrail source mentions the
terminal-stop marker must halt the turn; one that does not must be handled by refusing calls.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def find_core(env: str, *fallbacks: Path) -> Path | None:
    cands = [Path(os.environ[env])] if os.environ.get(env) else []
    cands += list(fallbacks)
    for c in cands:
        if (c / "hermes_cli" / "plugins.py").is_file():
            return c
    return None


def interpreter_core() -> Path | None:
    try:
        spec = importlib.util.find_spec("hermes_cli")
    except (ImportError, ValueError):
        return None
    return Path(spec.origin).parent.parent if spec and spec.origin else None


CORE = find_core("HERMES_AGENT_DIR", *([interpreter_core()] if interpreter_core() else []),
                 Path.home() / ".hermes" / "hermes-agent")
STOCK = find_core("HERMES_STOCK_DIR")


def core_has_marker(core: Path) -> bool:
    src = (core / "agent" / "tool_guardrails.py").read_text()
    return "terminal-stop" in src


_CHILD = r'''
import json, sys
from hermes_cli.plugins import discover_plugins, _dispatch_pre_tool_call_hooks, get_plugin_manager
from tools.calls import _apply_transform_tool_result_hook
from tools.context import CallIds
from agent.tool_guardrails import ToolCallGuardrailController

discover_plugins(force=True)
plugins = get_plugin_manager()._plugins
loaded = sorted(k for k, p in plugins.items() if not p.error)
mode = None
for name, mod in list(sys.modules.items()):
    if name.endswith("hermes_loop_brake.capability"):
        mode = mod.probe(force=True)["mode"]
out = {"loaded": loaded, "mode": mode, "runs": {}}
for name, calls in json.loads(sys.argv[1]).items():
    ctl = ToolCallGuardrailController()
    rows = []
    for i, (tool, args) in enumerate(calls):
        ids = CallIds(task_id="task", session_id="sess", tool_call_id=f"{name}-{i}", turn_id=f"turn-{name}",
                      api_request_id="", conversation_id="")
        block, _ = _dispatch_pre_tool_call_hooks(tool, args, **ids.hook_kwargs())
        if block:
            rows.append({"ran": False, "block": block[:300]})
            continue
        res = _apply_transform_tool_result_hook(tool, args, json.dumps({"ok": True, "n": i}), 1, ids)
        d = ctl.after_call(tool, args, res)
        rows.append({"ran": True, "action": d.action, "code": d.code, "tail": res[-400:]})
    out["runs"][name] = rows
print("RESULT " + json.dumps(out))
'''


def make_home(config: str, profile: str | None = None) -> Path:
    """A throwaway Hermes home; with ``profile`` it is ``<tmp>/profiles/<profile>`` (a named profile)."""
    base = Path(tempfile.mkdtemp(prefix="tcl-test-profile-"))
    home = base / "profiles" / profile if profile else base
    home.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT, home / "plugins" / "loop-brake",
                    ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache", ".git", "scripts"))
    (home / "config.yaml").write_text(config)
    return home


def run_child(core: Path, home: Path, calls: dict) -> dict:
    env = {**os.environ, "HERMES_HOME": str(home), "PYTHONPATH": str(core)}
    # Hermes ships no PyYAML: block it so configured limits can only arrive through ctx.get_config.
    code = "import sys; sys.modules['yaml'] = None\n" + _CHILD
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run([sys.executable, "-c", code, json.dumps(calls)], cwd=cwd, env=env,
                           capture_output=True, text=True, timeout=300)
    line = next((l for l in r.stdout.splitlines() if l.startswith("RESULT ")), None)
    if line is None:
        raise AssertionError(f"child failed rc={r.returncode}\n{r.stderr[-3000:]}")
    return json.loads(line[7:])


class _Behaviour:
    """Same assertions for every core; only the expectation about the turn-end differs."""
    core: Path

    @classmethod
    def setUpClass(cls):
        loop = [["web_search", {"query": "same", "request_id": f"r{i}"}] for i in range(8)]
        budget = [["read_file", {"path": f"/tmp/f{i}"}] for i in range(5)]
        cls.expect_halt = core_has_marker(cls.core)
        cls.home_a = make_home("plugins:\n  enabled:\n    - loop-brake\n  entries:\n"
                               "    loop-brake: {settings: {max_calls_per_turn: 3}}\n")
        cls.home_b = make_home("plugins:\n  enabled:\n    - loop-brake\n")
        cls.home_c = make_home("plugins:\n  enabled:\n    - loop-brake\n  entries:\n"
                               "    loop-brake: {settings: {max_calls_per_turn: 3}}\n", profile="alpha")
        cls.profile_run = run_child(cls.core, cls.home_c, {"budget": budget})
        cls.budget = run_child(cls.core, cls.home_a, {"budget": budget})
        cls.loop = run_child(cls.core, cls.home_b, {"loop": loop})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.home_a, ignore_errors=True)
        shutil.rmtree(cls.home_b, ignore_errors=True)
        shutil.rmtree(cls.home_c.parent.parent, ignore_errors=True)

    def test_plugin_loaded_by_hermes(self):
        self.assertTrue(any("loop-brake" in k for k in self.loop["loaded"]), self.loop["loaded"])

    def test_capability_matches_the_core(self):
        self.assertEqual(self.loop["mode"], "core-halt" if self.expect_halt else "refuse-only")

    def test_repeat_stop_ends_the_bot_s_tools_on_the_fifth_call(self):
        rows = self.loop["runs"]["loop"]
        self.assertEqual([r["ran"] for r in rows], [True] * 5 + [False] * 3)
        self.assertTrue(all(r["action"] != "halt" for r in rows[:4]))
        self.assertIn("identical call 4", rows[3]["tail"])  # the warning before the stop
        self.assertIn("STOP: web_search was called 5 times in a row", rows[4]["tail"])
        for r in rows[5:]:
            self.assertIn("Not run", r["block"])
            self.assertIn("short report", r["block"])
        if self.expect_halt:
            self.assertEqual((rows[4]["action"], rows[4]["code"]), ("halt", "terminal_stop_marker"))
        else:  # stock: the core does not end the turn; the refusals and the report request do the work
            self.assertNotEqual(rows[4]["action"], "halt")
            self.assertNotIn("terminal-stop", rows[4]["tail"])

    def test_profile_budget_override_trips(self):
        rows = self.budget["runs"]["budget"]
        self.assertEqual([r["ran"] for r in rows], [True, True, True, False, False])
        self.assertIn("budget (3 calls)", rows[2]["tail"] + rows[3]["block"])
        if self.expect_halt:
            self.assertEqual((rows[2]["action"], rows[2]["code"]), ("halt", "terminal_stop_marker"))
        else:
            self.assertNotEqual(rows[2]["action"], "halt")

    def test_named_profile_config_and_log_use_its_own_home(self):
        rows = self.profile_run["runs"]["budget"]  # limit 3 came from the profile's config via ctx.get_config
        self.assertEqual([r["ran"] for r in rows], [True, True, True, False, False])
        own = self.home_c / "logs" / "loop-brake"
        recs = [json.loads(l) for f in own.glob("*.jsonl") for l in f.read_text().splitlines()]
        self.assertEqual(recs[0]["event"], "stop")
        self.assertTrue(all(r["profile"] == "alpha" for r in recs))
        self.assertFalse((self.home_c.parent.parent / "logs").exists(), "nothing may land in the root above the profile")

    def test_trips_were_logged_under_the_throwaway_home_only(self):
        d = self.home_b / "logs" / "loop-brake"
        recs = [json.loads(l) for f in d.glob("*.jsonl") for l in f.read_text().splitlines()]
        self.assertEqual(sum(r["event"] == "stop" for r in recs), 1)
        self.assertTrue(all(r["profile"] == "default" for r in recs))


@unittest.skipUnless(CORE, "Hermes core not found (set HERMES_AGENT_DIR)")
class ConfiguredCore(_Behaviour, unittest.TestCase):
    core = CORE


@unittest.skipUnless(STOCK, "set HERMES_STOCK_DIR to an unmodified Hermes checkout")
class StockCore(_Behaviour, unittest.TestCase):
    core = STOCK

    def test_stock_really_has_no_marker(self):
        self.assertFalse(core_has_marker(self.core), "HERMES_STOCK_DIR must be an unmodified checkout")
        self.assertEqual(self.loop["mode"], "refuse-only")


if __name__ == "__main__":
    unittest.main()
