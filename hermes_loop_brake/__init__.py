"""Loop Brake: Hermes hooks around the pure Limiter (pre_tool_call + transform_tool_result)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import capability, trips
from .limits import DEFAULTS, Limiter, merged

__version__ = "0.2.0"
PLUGIN_ID = trips.PLUGIN_ID
_LIMITER = Limiter()
_CFG: dict[str, Any] = {"mtime": None, "path": None, "settings": dict(DEFAULTS)}


def _home() -> Path:
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def settings() -> dict[str, Any]:
    """Defaults merged with plugins.entries.loop-brake.settings (re-read when config.yaml changes)."""
    path = _home() / "config.yaml"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return merged({})
    if _CFG["path"] != path or _CFG["mtime"] != mtime:
        entry, _ = trips.read_settings(path.parent)
        _CFG.update(path=path, mtime=mtime, settings=merged(entry))
    return _CFG["settings"]


def _turn_key(kw: dict[str, Any]) -> str:
    return str(kw.get("turn_id") or f"{kw.get('session_id', '')}:{kw.get('task_id', '')}")


def on_pre_tool_call(tool_name: str = "", args: Any = None, **kw: Any):
    try:
        cfg = settings()
        turn = _turn_key(kw)
        msg = _LIMITER.before(turn, str(kw.get("tool_call_id") or ""), tool_name, args, cfg)
    except Exception:
        return None  # fail open: a limiter bug must never block real work
    if msg:
        # Log the first few refusals of a turn; a model that keeps calling must not flood the log.
        if _LIMITER.refused(turn) <= 3:
            trips.record(_home(), "refused", tool_name, turn, _LIMITER.tripped(turn) or "refused", _LIMITER.kind(turn),
                         cfg["log_retention_days"])
        return {"action": "block", "message": msg}
    return None


def on_transform_tool_result(tool_name: str = "", args: Any = None, result: Any = None, **kw: Any):
    try:
        cfg = settings()
        turn = _turn_key(kw)
        failed = str(kw.get("status") or "ok").lower() not in ("ok", "success", "")
        marker = capability.halt_marker() if cfg["use_core_halt"] else None
        note = _LIMITER.after(turn, str(kw.get("tool_call_id") or ""), tool_name, args, failed, marker)
    except Exception:
        return None
    if not note:
        return None
    if "STOP:" in note:
        trips.record(_home(), "stop", tool_name, turn, note.split("STOP:", 1)[1].split(" Tools are off")[0],
                     _LIMITER.kind(turn), cfg["log_retention_days"])
    return f"{result}{note}" if isinstance(result, str) else None


def register(ctx) -> None:
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("transform_tool_result", on_transform_tool_result)
