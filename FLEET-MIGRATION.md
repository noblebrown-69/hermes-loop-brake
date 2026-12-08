# Migrating a live fleet from `tool-call-limits` to `loop-brake`

This note is for a later cutover. It does **not** change anything by itself. Do not
run these steps until the operator has approved one gateway restart. The publish
tree is this repository; leave every live `tool-call-limits` install and every
profile `config.yaml` alone until then.

This fleet has 26 profiles (the default home plus `~/.hermes/profiles/*`).

## What changes

| | Old (`0.1.0` / early `0.2.0`) | New (`loop-brake` `0.2.1`) |
|---|---|---|
| Plugin id and `plugins.enabled` entry | `tool-call-limits` | `loop-brake` |
| Settings key | `plugins.entries.tool-call-limits` | `plugins.entries.loop-brake` |
| Install directory, each home | `<home>/plugins/tool-call-limits/` | `<home>/plugins/loop-brake/` |
| Dashboard tab / API | `/tool-call-limits`, `/api/plugins/tool-call-limits/` | `/loop-brake`, `/api/plugins/loop-brake/` |
| Trip log | `<hermes root>/logs/tool-call-limits/` (shared) | `<home>/logs/loop-brake/` (each profile's own home, since 0.2.1) |

Settings themselves (`max_calls_per_turn`, `repeat_limit`, `repeat_exempt`,
`use_core_halt`, `log_retention_days`) are unchanged. Per-profile overrides
copy across as-is under the new key.

## Steps (one window, then one restart)

1. **Get the operator's OK** for a single gateway restart at the end. Do not
   restart earlier, and do not touch the model server.
2. **Backup every `config.yaml`** that will change, next to the file, with a
   dated suffix, for example `config.yaml.bak-YYYYMMDD-loop-brake`. There are 26
   homes: `$HOME/.hermes` and each `$HOME/.hermes/profiles/<name>`.
3. **Install the new copy** into every home that already has
   `plugins/tool-call-limits/`, as `plugins/loop-brake/` (leave the old copy in
   place until the restart has been confirmed healthy). Use this publish tree,
   not a mixed or half-edited checkout.
4. **Swap the config keys** in each of those 26 `config.yaml` files:
   - In `plugins.enabled`, replace the list entry `tool-call-limits` with
     `loop-brake` (keep list position).
   - Under `plugins.entries`, rename the mapping key `tool-call-limits` to
     `loop-brake`. Keep the existing `settings` block.
   - Do not change any other plugin entries.
5. **Logs.** New trips go to each profile's own `<home>/logs/loop-brake/`. Leave
   `<hermes root>/logs/tool-call-limits/` in place (it is historical). The
   dashboard for Loop Brake shows only the profile it serves (the all-profiles
   view is the opt-in setting `dashboard_all_profiles`) and only the new folder,
   so recent-trip history starts fresh unless those files are copied across on purpose.
6. **Restart the gateway once**, only after the operator says go. Do not restart the model server. Confirm the gateway comes back healthy,
   that `hermes plugins list` shows `loop-brake` enabled, and that the Loop Brake
   dashboard tab loads.
7. **Remove the old copies** only after that check: each
   `<home>/plugins/tool-call-limits/` directory. Do not delete the
   `config.yaml.bak-*` files.

A `config.yaml` reload alone is not enough: the plugin id and the on-disk folder
name both change, so the gateway (or a new session after a plugin reload that
sees the new folder) has to pick the new plugin up.

## Rollback

1. Restore every `config.yaml` from its `config.yaml.bak-YYYYMMDD-loop-brake`
   copy (this puts `tool-call-limits` back on `plugins.enabled` and under
   `plugins.entries`).
2. Make sure each home still has `plugins/tool-call-limits/` (it should, if step 7
   was not done yet). If it was already removed, copy it back from the backup or
   from the previous install.
3. Optionally remove `plugins/loop-brake/` so it cannot be loaded by a stale
   enable list.
4. Restart the gateway once, again only with the operator's OK.
5. Trip records written to `logs/loop-brake/` after the cutover stay there;
   they are not moved back automatically.

## What this note does not do

It does not migrate logs, restart the gateway, or edit any live file. The
publish repository can be renamed and tested on its own without a fleet change.
