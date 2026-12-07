"""Dashboard backend, manifest and static page tests (temporary folders only)."""
from __future__ import annotations

import datetime
import importlib.util
import json
import re
import subprocess
import shutil
import sys
import unittest
from pathlib import Path

from helpers import PLUGIN, ROOT, TmpRoot

DASH = ROOT / "dashboard"
try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except Exception:  # pragma: no cover
    HAVE_FASTAPI = False


def load_api():
    name = "tcl_dash_api_under_test"
    sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(name, DASH / "plugin_api.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless(HAVE_FASTAPI, "FastAPI not installed (the Hermes dashboard venv has it)")
class Routes(TmpRoot):
    def setUp(self):
        super().setUp()
        (self.root / "config.yaml").write_text("plugins:\n  enabled: [loop-brake]\n")
        self.profile("alpha", "plugins:\n  enabled: [loop-brake]\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 2}\n")
        self.profile("beta", "plugins:\n  enabled: []\n")
        today = datetime.date.today().isoformat()
        self.write_log(today, [
            {"ts": f"{today}T10:00:00", "profile": "alpha", "event": "stop", "kind": "budget", "tool": "read_file", "detail": "the per-turn tool budget (2 calls) is used up."},
            {"ts": f"{today}T10:00:01", "profile": "alpha", "event": "refused", "kind": "budget", "tool": "read_file", "detail": "Not run"},
            {"ts": f"{today}T11:00:00", "profile": "gone", "event": "stop", "kind": "repeat", "tool": "web_search", "detail": "web_search was called 5 times in a row with the same arguments."},
        ])
        self.api = load_api()
        app = FastAPI()
        app.include_router(self.api.router, prefix=f"/api/plugins/{PLUGIN}")
        self.client = TestClient(app)

    def test_overview(self):
        r = self.client.get(f"/api/plugins/{PLUGIN}/overview")
        self.assertEqual(r.status_code, 200)
        o = r.json()
        self.assertTrue(o["ok"])
        self.assertEqual((o["plugin"], o["version"]), (PLUGIN, "0.2.0"))
        self.assertEqual(o["defaults"], {"max_calls_per_turn": 400, "repeat_limit": 5})
        rows = {p["profile"]: p for p in o["profiles"]}
        self.assertEqual(set(rows), {"default", "alpha", "beta", "gone"})
        self.assertEqual((rows["alpha"]["max_calls_per_turn"], rows["alpha"]["trips"], rows["alpha"]["refused"]), (2, 1, 1))
        self.assertEqual((rows["default"]["max_calls_per_turn"], rows["default"]["trips"]), (400, 0))
        self.assertIs(rows["beta"]["enabled"], False)
        self.assertIsNone(rows["gone"]["max_calls_per_turn"])  # trips of a removed profile stay visible
        self.assertEqual(o["total_trips"], 2)
        self.assertEqual(o["by_kind"], {"repeat": 1, "budget": 1})
        self.assertEqual([t["tool"] for t in o["recent"]], ["web_search", "read_file"])
        self.assertIn(o["mode"]["name"], ("core-halt", "refuse-only", "unknown"))

    def test_overview_is_read_only_and_has_no_arguments(self):
        before = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        text = self.client.get(f"/api/plugins/{PLUGIN}/overview").text
        self.assertEqual(before, sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")))
        self.assertNotIn(str(self.root), text)

    def test_empty_root(self):
        shutil.rmtree(self.root / "logs")
        o = self.client.get(f"/api/plugins/{PLUGIN}/overview?days=3").json()
        self.assertEqual((o["total_trips"], o["recent"], o["days"]), (0, [], 3))

    def test_days_is_bounded(self):
        self.assertEqual(self.client.get(f"/api/plugins/{PLUGIN}/overview?days=100000").json()["days"], 90)
        self.assertEqual(self.client.get(f"/api/plugins/{PLUGIN}/overview?days=0").json()["days"], 1)

    def test_health_and_banner(self):
        self.assertEqual(self.client.get(f"/api/plugins/{PLUGIN}/health").json()["version"], "0.2.0")
        banner = ROOT / "assets" / "banner.png"
        r = self.client.get(f"/api/plugins/{PLUGIN}/banner")
        self.assertEqual(r.status_code, 200 if banner.is_file() else 404)


class Static(unittest.TestCase):
    def test_card_and_banner_artwork_are_present(self):
        for name in ("card.png", "banner.png"):
            self.assertTrue((ROOT / "assets" / name).is_file(), name)

    def test_manifest_matches_plugin_yaml(self):
        man = json.loads((DASH / "manifest.json").read_text())
        yaml_text = (ROOT / "plugin.yaml").read_text()
        self.assertEqual(man["name"], PLUGIN)
        self.assertIn(f"version: {man['version']}\n", yaml_text)
        self.assertEqual(man["tab"]["path"], f"/{PLUGIN}")
        for key in ("entry", "css", "api"):
            self.assertTrue((DASH / man[key]).is_file(), man[key])

    def test_page_registers_under_the_plugin_name_and_calls_only_own_api(self):
        js = (DASH / "dist" / "index.js").read_text()
        self.assertIn(f'register("{PLUGIN}"', js)
        self.assertIn(f'"/api/plugins/{PLUGIN}"', js)
        self.assertIsNone(re.search(r"https?://", js))
        self.assertIsNone(re.search(r"https?://|@import|url\(", (DASH / "dist" / "style.css").read_text()))

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_js_parses(self):
        subprocess.run(["node", "--check", str(DASH / "dist" / "index.js")], check=True)


if __name__ == "__main__":
    unittest.main()
