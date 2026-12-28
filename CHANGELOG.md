# Changelog

## 0.2.2 — batch and counter repeats

- **Repeat stop catches loops that only change a counter.** A stuck turn that re-runs the same
  `execute_code` while bumping a batch label (`Batch 1`, `batch_2`, `attempt 3`), a generated
  variable (`r1`, `r13`, `result_2`), or a comment counter (`#1`, `#2`) is now treated as the same
  call, so the repeat stop trips at the configured repeat limit instead of running on until the
  per-turn budget.
- Labeled counters are ignored inside strings as well. Variable suffixes and comment counters are
  ignored only outside quoted strings, so different search queries, `read_file` offsets, and paths
  such as `report1.md` / `report2.md` or `/f1` / `/f2` stay distinct. Bare numbers are never blanked.
- Tests cover those counter loops and the cases that must stay distinct.

## 0.2.1 — review fixes (catalog PR feedback)

- **Settings now take effect on a stock Hermes.** The hooks read `plugins.entries.loop-brake.settings`
  through `ctx.get_config(...)` (Hermes' own settings API) instead of parsing `config.yaml` with
  PyYAML, which the plugin never declared and Hermes does not ship, so configured limits were silently
  ignored. The dashboard process, which has no plugin context, and a context-less fallback read the
  file with Hermes' `hermes_yaml`. No new dependency; `python_dependencies` stays empty.
- **Trip log is per profile.** Trips are written to the running profile's own home,
  `<profile home>/logs/loop-brake/` (`get_hermes_home()`), no longer to the shared default root.
- **Dashboard shows only the profile it serves by default.** It no longer reads other profiles'
  `config.yaml` or logs unless the new `dashboard_all_profiles` setting is turned on (opt-in, default
  `false`). Rows for profiles whose trips live elsewhere are gone with the shared log.
- Tests: configured limits load through `ctx.get_config` with PyYAML blocked (unit and real Hermes
  loader), logs land in the profile home, and the all-profiles view is off by default and opt-in.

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
- **Trip log moved under the Hermes root** (`<root>/logs/loop-brake/`; per profile home since 0.2.1), with 30-day retention (`log_retention_days`). Records now carry a
  `kind` (repeat or budget). Only the first 3 refusals per turn are logged. No arguments or
  results are ever stored.
- New settings: `use_core_halt`, `log_retention_days`.
- Stop text no longer names anyone; it asks for a report "for the user".
- Packaging: MIT license, namespaced package with relative imports, no `sys.path` edits,
  `test_no_shadowing.py`, scrub script, clean-room install test on a stock Hermes.

## 0.1.0

- Per-turn tool-call budget (default 400) and repeat stop after 5 identical calls in a row, per-profile
  overrides, terminal-stop marker on a trip.
