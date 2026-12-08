"""Trip log + read-only reports for the dashboard (stdlib only).

The hooks run in the gateway / agent process and the dashboard in its own web process, so trips
are written as JSON lines to ``<profile home>/logs/loop-brake/YYYY-MM-DD.jsonl`` (the home of the
profile that is running, ``get_hermes_home()``) and read back from there. By default the dashboard
shows only the profile it serves. Reading the other profiles' logs and ``config.yaml`` is an opt-in
setting (``dashboard_all_profiles``, off by default). A record holds the time, profile name, event,
tool name, a short turn tag and a one-line reason. It never holds arguments, results or message text.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from .limits import DEFAULTS, merged

PLUGIN_ID = "loop-brake"
LOG_SUBDIR = Path("logs") / PLUGIN_ID
_DAY_FILE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.jsonl$")
_MAX_TAIL_BYTES = 768 * 1024
_MAX_CONFIG_BYTES = 2 * 1024 * 1024
_pruned: dict[str, str] = {}
_lock = threading.Lock()


def hermes_root(home: Path) -> Path:
    """The folder holding the default profile and ``profiles/<name>`` (the home itself for the default).
    Used to name the profile and, only when the opt-in all-profiles view is on, to list the others."""
    try:
        from hermes_constants import get_default_hermes_root
        return Path(get_default_hermes_root(home=home))
    except Exception:
        return home.parent.parent if home.parent.name == "profiles" else home


def profile_name(home: Path, root: Path | None = None) -> str:
    root = root or hermes_root(home)
    try:
        return "default" if home.resolve() == root.resolve() else home.name
    except OSError:
        return home.name


def log_dir(home: Path) -> Path:
    """This profile's own trip-log folder: ``<home>/logs/loop-brake``."""
    return home / LOG_SUBDIR


def _clip(text: Any, n: int = 200) -> str:
    return " ".join(str(text).split())[:n]


def kind_of(rec: dict[str, Any]) -> str:
    """"repeat" | "budget" | "other"; older records carry only the reason text."""
    if rec.get("kind") in ("repeat", "budget"):
        return rec["kind"]
    d = str(rec.get("detail") or "")
    if "in a row" in d:
        return "repeat"
    if "budget" in d:
        return "budget"
    return "other"


def prune(directory: Path, retention_days: int, today: datetime.date | None = None) -> int:
    """Delete day files older than ``retention_days`` (0 keeps everything). Only touches our own
    ``YYYY-MM-DD.jsonl`` files in the plugin's log folder."""
    if retention_days <= 0 or not directory.is_dir():
        return 0
    today = today or datetime.date.today()
    removed = 0
    for p in directory.iterdir():
        m = _DAY_FILE.match(p.name)
        if not m:
            continue
        try:
            age = (today - datetime.date(int(m[1]), int(m[2]), int(m[3]))).days
        except ValueError:
            continue
        if age > retention_days:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def record(home: Path, event: str, tool: str, turn: str, detail: str, kind: str | None = None,
           retention_days: int = DEFAULTS["log_retention_days"]) -> None:
    """Append one trip record. Never raises: logging must not break a tool call."""
    try:
        d = log_dir(home)
        d.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now()
        rec = {"ts": now.isoformat(timespec="seconds"), "profile": profile_name(home),
               "event": event, "kind": kind, "tool": _clip(tool, 80), "turn": str(turn)[-40:],
               "detail": _clip(detail)}
        with open(d / f"{now.date().isoformat()}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        with _lock:
            if _pruned.get(str(d)) != now.date().isoformat():
                _pruned[str(d)] = now.date().isoformat()
                prune(d, retention_days, now.date())
    except Exception:
        pass


def read_events(home: Path, days: int = 7, max_events: int = 5000) -> list[dict[str, Any]]:
    """Newest-last list of records from the last ``days`` day files of one profile (bounded reads)."""
    d = log_dir(home)
    if not d.is_dir():
        return []
    today = datetime.date.today()
    files = []
    for p in d.iterdir():
        m = _DAY_FILE.match(p.name)
        if m:
            try:
                age = (today - datetime.date(int(m[1]), int(m[2]), int(m[3]))).days
            except ValueError:
                continue
            if 0 <= age < max(1, days):
                files.append(p)
    out: list[dict[str, Any]] = []
    for p in sorted(files):
        try:
            with open(p, "rb") as f:
                size = f.seek(0, os.SEEK_END)
                f.seek(max(0, size - _MAX_TAIL_BYTES))
                chunk = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        lines = chunk.splitlines()
        if size > _MAX_TAIL_BYTES:
            lines = lines[1:]  # first line is probably cut
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("ts") and rec.get("event"):
                out.append(rec)
    return out[-max_events:]


def read_events_of(homes: list[Path], days: int = 7, max_events: int = 5000) -> list[dict[str, Any]]:
    """Records of several profile homes, merged oldest-first (only used by the opt-in all-profiles view)."""
    out: list[dict[str, Any]] = []
    for home in homes:
        out += read_events(home, days, max_events)
    out.sort(key=lambda r: str(r.get("ts")))
    return out[-max_events:]


def summarize(homes: Path | list[Path], days: int = 7, recent: int = 25) -> dict[str, Any]:
    """Trip counts per profile and the newest trips. A "trip" is the call that ended the turn
    (event ``stop``); ``refused`` counts later calls that were turned away in the same turn.
    ``homes`` is the one profile the dashboard serves, or the list of homes of the opt-in all-profiles view."""
    events = read_events_of(homes if isinstance(homes, list) else [homes], days)
    per: dict[str, dict[str, Any]] = {}
    for e in events:
        who = str(e.get("profile") or "?")
        row = per.setdefault(who, {"profile": who, "trips": 0, "repeat": 0, "budget": 0, "refused": 0, "last": None})
        if e["event"] == "stop":
            row["trips"] += 1
            k = kind_of(e)
            if k in ("repeat", "budget"):
                row[k] += 1
            row["last"] = e["ts"]
        elif e["event"] == "refused":
            row["refused"] += 1
    trips = [e for e in events if e["event"] == "stop"]
    newest = [{"ts": e["ts"], "profile": e.get("profile"), "tool": e.get("tool"), "kind": kind_of(e),
               "reason": _clip(e.get("detail"), 160)} for e in reversed(trips[-recent:])]
    return {"days": days, "total_trips": len(trips),
            "per_profile": sorted(per.values(), key=lambda r: (-r["trips"], r["profile"])),
            "recent": newest}


def _plugin_entry(cfg: Any) -> tuple[dict[str, Any], bool | None]:
    if not isinstance(cfg, dict):
        return {}, None
    plugins = cfg.get("plugins") if isinstance(cfg.get("plugins"), dict) else {}
    entries = plugins.get("entries") if isinstance(plugins.get("entries"), dict) else {}
    entry = entries.get(PLUGIN_ID) if isinstance(entries.get(PLUGIN_ID), dict) else {}
    settings = entry.get("settings") if isinstance(entry.get("settings"), dict) else {}
    enabled = plugins.get("enabled")
    on = (PLUGIN_ID in enabled) if isinstance(enabled, list) else None
    if isinstance(entry.get("enabled"), bool):
        on = entry["enabled"]
    return settings, on


def _safe_load(text: str) -> Any:
    """Parse YAML with Hermes' own ``hermes_yaml`` (a core module; the plugin declares no YAML dependency).
    Without it (no Hermes importable) the file is treated as unreadable and the defaults apply."""
    import hermes_yaml
    return hermes_yaml.safe_load(text)


def read_settings(home: Path) -> tuple[dict[str, Any], bool | None]:
    """(plugin settings from ``home/config.yaml``, enabled flag or None when unknown).

    The hooks read their settings through ``ctx.get_config``; this file read serves the dashboard
    process (which has no plugin context) and is the fallback when no context is available."""
    path = home / "config.yaml"
    try:
        if path.stat().st_size > _MAX_CONFIG_BYTES:
            return {}, None
        return _plugin_entry(_safe_load(path.read_text(encoding="utf-8")) or {})
    except Exception:
        return {}, None


def profile_homes(root: Path) -> list[Path]:
    homes = [root]
    pdir = root / "profiles"
    try:
        homes += sorted(p for p in pdir.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        pass
    return homes


def limits_for(home: Path, root: Path | None = None) -> dict[str, Any]:
    """Effective limits row for one profile home (read-only)."""
    settings, enabled = read_settings(home)
    eff = merged(settings)
    return {
        "profile": profile_name(home, root), "enabled": enabled,
        "max_calls_per_turn": eff["max_calls_per_turn"], "repeat_limit": eff["repeat_limit"],
        "repeat_exempt": eff["repeat_exempt"], "use_core_halt": eff["use_core_halt"],
        "override": sorted(k for k in settings if k in DEFAULTS),
    }


def limits_per_profile(root: Path) -> list[dict[str, Any]]:
    """Effective limits for the default profile and every ``profiles/<name>`` (read-only). Only used
    by the opt-in all-profiles view; it reads every profile's ``config.yaml``."""
    rows = []
    for home in profile_homes(root):
        if not (home / "config.yaml").is_file() and home != root:
            continue
        rows.append(limits_for(home, root))
    return rows
