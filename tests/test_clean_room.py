"""Clean-room install on a stock Hermes: a fresh throwaway HERMES_HOME, the plugin installed the way
a user would (``hermes plugins install <git URL>``), validated, listed, then driven through the
real hook dispatch. Needs HERMES_STOCK_DIR (an unmodified Hermes checkout) and git; skipped without.
Never touches a real profile: HERMES_HOME points at a temp folder for every child process."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_hermes_integration import ROOT, STOCK, core_has_marker, run_child

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


@unittest.skipUnless(STOCK and shutil.which("git"), "set HERMES_STOCK_DIR to a stock Hermes checkout (and have git)")
class CleanRoom(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="tcl-cleanroom-"))
        cls.repo, cls.home = cls.work / "repo", cls.work / "home"
        shutil.copytree(ROOT, cls.repo, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git",
                                                                      "scrub-local.txt"))
        env = {**os.environ, **GIT_ENV}
        for cmd in (["init", "-q", "."], ["add", "-A"], ["commit", "-qm", "clean-room"]):
            subprocess.run(["git", *cmd], cwd=cls.repo, env=env, check=True, capture_output=True)
        cls.home.mkdir()
        cls.env = {**os.environ, "HERMES_HOME": str(cls.home), "PYTHONPATH": str(STOCK)}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def hermes(self, *args, timeout=300):
        with tempfile.TemporaryDirectory() as cwd:
            return subprocess.run([sys.executable, "-m", "hermes_cli.main", *args], cwd=cwd, env=self.env,
                                  capture_output=True, text=True, timeout=timeout)

    def test_1_core_is_stock(self):
        self.assertFalse(core_has_marker(STOCK))

    def test_2_validate_passes(self):
        r = self.hermes("plugins", "validate", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout[-2500:] + r.stderr[-1500:])
        self.assertIn("Validation passed", r.stdout)
        self.assertNotIn("✗", r.stdout)

    def test_3_install_enable_and_list(self):
        r = self.hermes("plugins", "install", f"file://{self.repo}", "--enable", "--yes-deps")
        self.assertEqual(r.returncode, 0, r.stdout[-2500:] + r.stderr[-1500:])
        self.assertTrue((self.home / "plugins" / "loop-brake" / "plugin.yaml").is_file())
        listed = json.loads(self._list_json())
        row = next(p for p in listed if p["name"] == "loop-brake")
        self.assertEqual((row["status"], row["version"]), ("enabled", "0.2.0"))

    def _list_json(self) -> str:
        out = self.hermes("plugins", "list", "--json").stdout
        return out[out.index("["):]

    def test_4_runs_on_stock_by_refusing(self):
        self.assertTrue((self.home / "plugins" / "loop-brake").is_dir(), "run after test_3 (installed plugin)")
        calls = {"loop": [["web_search", {"query": "same", "page_token": f"p{i}"}] for i in range(7)]}
        out = run_child(STOCK, self.home, calls)
        self.assertEqual(out["mode"], "refuse-only")
        rows = out["runs"]["loop"]
        self.assertEqual([r["ran"] for r in rows], [True] * 5 + [False] * 2)
        self.assertIn("STOP:", rows[4]["tail"])
        self.assertTrue(all("short report" in r["block"] for r in rows[5:]))
        self.assertTrue(all(r["action"] != "halt" for r in rows[:5]))

    def test_5_trips_are_logged_inside_the_throwaway_home(self):
        logs = self.home / "logs" / "loop-brake"
        self.assertTrue(logs.is_dir() and list(logs.glob("*.jsonl")), "run after test_4")


if __name__ == "__main__":
    unittest.main()
