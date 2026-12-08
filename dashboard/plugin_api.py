"""Loop Brake dashboard backend, mounted at /api/plugins/loop-brake/.

The hooks fire in the gateway / agent process, not in this web process, so the page reads what
they persist: the trip log under ``<profile home>/logs/loop-brake/`` and that profile's
``config.yaml`` (only the plugin's own settings and enabled flag). By default it shows only the
profile this dashboard serves; the ``dashboard_all_profiles`` setting (off by default) opts in to
reading every profile's log and ``config.yaml``. Everything here is read-only.
FastAPI ships with the dashboard process; the plugin does not declare it as a dependency. The
dashboard host gates every request behind dashboard auth.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Dict

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter()

_ROOT = Path(__file__).resolve().parents[1]


def _load_library() -> ModuleType:
    """Import this install's ``hermes_loop_brake`` package by path, under a private name.

    The dashboard imports this file on its own, outside the plugin package, so a relative import is
    not available. Putting the plugin folder on ``sys.path`` would let its folders shadow Hermes' own
    top-level modules for the rest of the process, so the package is loaded from its path instead,
    under a name unique to this install.
    """
    pkg_dir = _ROOT / "hermes_loop_brake"
    name = "_hermes_loop_brake_" + hashlib.sha1(str(pkg_dir).encode()).hexdigest()[:12]
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, pkg_dir / "__init__.py", submodule_search_locations=[str(pkg_dir)])
    if spec is None or spec.loader is None:  # pragma: no cover - broken install
        raise ImportError(f"cannot load {pkg_dir}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


_lib = _load_library()
__version__ = _lib.__version__
PLUGIN_ID = _lib.PLUGIN_ID
trips = importlib.import_module(".trips", _lib.__name__)
capability = importlib.import_module(".capability", _lib.__name__)
limits = importlib.import_module(".limits", _lib.__name__)

BANNER_PATH = _ROOT / "assets" / "banner.png"
_MODE_TEXT = {
    "core-halt": "Ends the turn: this Hermes halts on the stop marker, then asks for a report.",
    "refuse-only": "Refuses further calls: this Hermes has no turn-end marker, so the bot is told to write its report.",
    "unknown": "Not determined from the dashboard process; the agent process decides at its first trip.",
}


def overview(days: int = 7) -> Dict[str, Any]:
    home = _lib._home()  # the profile this dashboard serves
    cap = capability.probe()
    own_settings, _ = trips.read_settings(home)
    all_profiles = limits.merged(own_settings)["dashboard_all_profiles"] is True
    if all_profiles:  # opt-in: also reads the other profiles' config.yaml and trip logs
        root = trips.hermes_root(home)
        homes = [h for h in trips.profile_homes(root) if h == root or (h / "config.yaml").is_file()]
        summary = trips.summarize(homes, days=days)
        profiles = trips.limits_per_profile(root)
    else:
        summary = trips.summarize(home, days=days)
        profiles = [trips.limits_for(home)]
    counts = {r["profile"]: r for r in summary["per_profile"]}
    for p in profiles:
        c = counts.get(p["profile"], {})
        p["trips"], p["refused"], p["last_trip"] = c.get("trips", 0), c.get("refused", 0), c.get("last")
    return {
        "ok": True, "plugin": PLUGIN_ID, "version": __version__, "days": days,
        "scope": "all-profiles" if all_profiles else "this-profile",
        "defaults": {k: limits.DEFAULTS[k] for k in ("max_calls_per_turn", "repeat_limit")},
        "mode": {"name": cap["mode"], "reason": cap["reason"], "text": _MODE_TEXT.get(cap["mode"], "")},
        "profiles": profiles,
        "total_trips": summary["total_trips"],
        "by_kind": {k: sum(r[k] for r in summary["per_profile"]) for k in ("repeat", "budget")},
        "recent": summary["recent"],
    }


@router.get("/overview")
def overview_route(days: int = 7) -> Dict[str, Any]:
    return overview(max(1, min(int(days), 90)))


@router.get("/banner")
def banner():
    """Plugin artwork at assets/banner.png, served unchanged."""
    if not BANNER_PATH.is_file():
        raise HTTPException(status_code=404, detail="assets/banner.png is not in the plugin")
    return FileResponse(BANNER_PATH, media_type="image/png", content_disposition_type="inline")


@router.get("/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "plugin": PLUGIN_ID, "label": "Loop Brake", "version": __version__}
