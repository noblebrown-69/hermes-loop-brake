"""Runtime capability check: does the running Hermes end a turn on a terminal-stop marker?

Stock Hermes does not: a marker in a tool result is just text there. Some builds ship a guardrail
that halts the turn on it. This module asks the running core, read-only, by feeding its own
guardrail controller a sample result and looking at the decision. Nothing is patched, wrapped or
rebound. The answer is cached for the life of the process once the core module was importable.

Modes
  core-halt    the core ends the turn when a result carries the marker (the plugin appends it)
  refuse-only  the core ignores the marker: after a trip the plugin refuses every further tool
               call with a "write your report" message and the iteration budget is the backstop
  unknown      the core module could not be imported (unit tests, a bare interpreter); behaves
               like refuse-only and is not cached
"""
from __future__ import annotations

import importlib
from typing import Any

CORE_MODULE = "agent.tool_guardrails"
_PROBE_TOOL = "loop_brake_capability_probe"
_state: dict[str, Any] = {"done": False, "mode": "unknown", "marker": None, "reason": "not probed yet"}


def probe(force: bool = False) -> dict[str, Any]:
    """Return {"mode", "marker", "reason"}; cached once the core module could be imported."""
    if _state["done"] and not force:
        return dict(_state)
    try:
        mod = importlib.import_module(CORE_MODULE)
    except Exception as exc:  # core not importable here: do not cache, report unknown
        return {"done": False, "mode": "unknown", "marker": None,
                "reason": f"Hermes core not importable ({type(exc).__name__})"}
    marker = getattr(mod, "TERMINAL_STOP_MARKER", None)
    controller = getattr(mod, "ToolCallGuardrailController", None)
    result: dict[str, Any] = {"done": True, "mode": "refuse-only", "marker": None,
                              "reason": "this Hermes core has no terminal-stop marker"}
    if isinstance(marker, str) and marker and controller is not None:
        try:
            decision = controller().after_call(_PROBE_TOOL, {}, f"probe {marker}")
            if getattr(decision, "action", None) == "halt":
                result.update(mode="core-halt", marker=marker,
                              reason="the core guardrail halts the turn on the terminal-stop marker")
            else:
                result["reason"] = "the core knows the marker but did not halt on it"
        except Exception as exc:
            result["reason"] = f"capability probe failed ({type(exc).__name__}); refusing calls instead"
    _state.update(result)
    return dict(_state)


def halt_marker() -> str | None:
    """The core's own marker string when the core halts on it, else None."""
    return probe()["marker"]


def reset_for_tests() -> None:
    _state.update(done=False, mode="unknown", marker=None, reason="not probed yet")
