# Changelog

## 0.2.0 — public release candidate

- **Renamed to Loop Brake** (`loop-brake`). The plugin id, package (`hermes_loop_brake`),
  dashboard route, settings key and log folder (`<root>/logs/loop-brake/`) all use the new name.
  A previous install named `tool-call-limits` is a different plugin id and needs a config-key swap
  (see `FLEET-MIGRATION.md`).
- **Works on stock Hermes.** The plugin now detects at runtime whether the running Hermes ends a
  turn on a terminal-stop marker (it asks the core's own guardrail controller; nothing is patched
  or rebound). With such a core it appends the marker and the core ends the turn. On stock Hermes
  it refuses every further tool call with a "write your report" message instead.
- **Dashboard tab.** Limits per profile, recent trips (tool, reason, time) and a trip count per bot.
  Read-only.
- **Trip log moved under the Hermes root** (`<root>/logs/loop-brake/`), shared by all
  profiles of one install, with 30-day retention (`log_retention_days`). Records now carry a
  `kind` (repeat or budget). Only the first 3 refusals per turn are logged. No arguments or
  results are ever stored.
- New settings: `use_core_halt`, `log_retention_days`.
- Stop text no longer names anyone; it asks for a report "for the user".
- Packaging: MIT license, namespaced package with relative imports, no `sys.path` edits,
  `test_no_shadowing.py`, scrub script, clean-room install test on a stock Hermes.

## 0.1.0

- Per-turn tool-call budget (default 400) and repeat stop after 5 identical calls in a row, per-profile
  overrides, terminal-stop marker on a trip.
