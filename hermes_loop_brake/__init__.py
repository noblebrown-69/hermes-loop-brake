"""Loop Brake: Hermes hooks around the pure Limiter (pre_tool_call + transform_tool_result)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import capability, trips
from .limits import DEFAULTS, Limiter, merged

__version__ = "0.2.1"
PLUGIN_ID = trips.PLUGIN_ID
_LIMITER = Limiter()
_CTX: Any = None  # the PluginContext Hermes hands to register(); settings are read through it
_CFG: dict[str, tuple[Any, dict[str, Any]]] = {}  # config path -> (config.yaml mtime, effective settings)
_UNSET = object()


def _home() -> Path:
    """The running profile's home (``hermes_constants.get_hermes_home()``)."""
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def _read_via_ctx(ctx: Any) -> dict[str, Any] | None:
    """Plugin settings through ``ctx.get_config(key, default)`` (``plugins.entries.loop-brake.settings.<key>``
    of the active profile). None when the context cannot answer, so the caller falls back to the file."""
    out: dict[str, Any] = {}
    try:
        for key in DEFAULTS:
            value = ctx.get_config(key, _UNSET)
            if value is not _UNSET:
                out[key] = value
    except Exception:
        return None
    return out


def settings() -> dict[str, Any]:
    """Defaults merged with plugins.entries.loop-brake.settings (re-read when config.yaml changes)."""
    path = _home() / "config.yaml"
    try:
        stamp: Any = path.stat().st_mtime
    except OSError:
        stamp = None
    hit = _CFG.get(str(path))
    if hit is None or hit[0] != stamp:
        entry = _read_via_ctx(_CTX) if _CTX is not None else None
        if entry is None:
            entry, _ = trips.read_settings(path.parent)
        hit = (stamp, merged(entry))
        _CFG[str(path)] = hit
    return hit[1]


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
    global _CTX
    _CTX = ctx
    _CFG.clear()
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("transform_tool_result", on_transform_tool_result)
