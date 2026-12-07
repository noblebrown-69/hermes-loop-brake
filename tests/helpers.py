"""Shared test helpers: load the plugin package by path (never via sys.path), temp Hermes roots."""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "loop-brake"


def load_package():
    """The ``hermes_loop_brake`` package, loaded by path under a private name."""
    pkg_dir = ROOT / "hermes_loop_brake"
    name = "_tcl_test_" + hashlib.sha1(str(pkg_dir).encode()).hexdigest()[:10]
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, pkg_dir / "__init__.py",
                                                  submodule_search_locations=[str(pkg_dir)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def sub(name: str):
    pkg = load_package()
    return importlib.import_module("." + name, pkg.__name__)


class TmpRoot(unittest.TestCase):
    """A throwaway Hermes root (the default home) with optional named profiles."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="tcl-test-root-")
        self.root = Path(self._tmp.name)
        self._env = {k: os.environ.get(k) for k in ("HERMES_HOME",)}
        os.environ["HERMES_HOME"] = str(self.root)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def profile(self, name: str, config: str = "") -> Path:
        home = self.root / "profiles" / name
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(config)
        return home

    def write_log(self, day: str, records: list[dict]) -> None:
        d = self.root / "logs" / PLUGIN
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{day}.jsonl", "a") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
