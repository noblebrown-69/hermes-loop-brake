# Loop Brake

![Loop Brake — a stuck bot stops, then reports.](assets/card.png)

> **A stuck bot stops, then reports.**
>
> FIVE IDENTICAL CALLS · THEN A REPORT · NEVER SILENCE

A local model can get stuck and call the same tool hundreds of times in one turn. Hermes' built-in
guardrails steer the model, but nothing caps the total number of tool calls in a turn, and a repeat
whose arguments differ only by a timestamp or a page token slips past. Loop Brake adds two
limits in one runner-wide hook plugin:

1. **Repeat stop.** The 5th identical call in a row ends the turn. "Identical" means the same tool
   name and the same arguments after normalizing: keys sorted, strings trimmed and whitespace
   collapsed, timestamps blanked, request-ID / page-token / cursor keys dropped, and batch or counter suffixes ignored (`Batch 1` vs `Batch 2`, `r1` vs `r13`, `#1` vs `#2`). Numbers inside queries, file paths, and read offsets stay distinct. The 4th call
   gets a "change approach" warning. A different *successful* call resets the streak. Pollers
   (`process_manage`, `*_poll`, `*_get_result`) are exempt, plus any tool in `repeat_exempt`.
2. **Per-turn budget.** Every tool call counts, whatever the tool. The Nth call (default 400) runs
   and ends the turn.

When either trips, the tripping call's result says what broke and what was tried and asks the bot
for a short report. Every later call in that turn is refused with the same instruction, so the bot
is never left silent. No model calls, no network, pure stdlib.

## What happens on your Hermes (stop behavior)

The plugin checks at runtime what the running Hermes does with a terminal-stop marker. It never
patches or wraps core code.

| Your Hermes | Mode | What a trip does |
|---|---|---|
| **Stock Hermes (0.23.6 and later releases without a turn-end marker)** | `refuse-only` | The tripping call runs and its result carries a plain STOP note. Every further tool call this turn is refused with "do not call any tool, write a short report". The core does not end the turn itself, so how quickly the bot stops depends on the model obeying; Hermes' iteration budget (`agent.max_turns`) is the backstop. |
| A Hermes build whose guardrail halts on the marker | `core-halt` | The plugin appends the core's own marker, the core ends the turn at once, and refusals still cover any stray call. What the core says next (a model-written report or its own stop message) is the core's behavior; the plugin's STOP note in the last tool result states the real reason. |

If a core's own fallback stop line mentions a different limit (for example a daily cap), that text
comes from the core, not from this plugin. The dashboard shows the current mode. Set
`use_core_halt: false` to force refuse-only everywhere.

## Install

```bash
hermes plugins install <owner>/<repo>     # or the catalog name once listed
hermes plugins enable loop-brake
```

Start a new session (or restart the gateway) so the hooks load.

## Configuration

Defaults apply to every profile; override per profile in that profile's `config.yaml`. Hermes hands the
plugin these values through its own settings API (`ctx.get_config`), so nothing else needs installing:

```yaml
plugins:
  enabled: [loop-brake]
  entries:
    loop-brake:
      settings:
        max_calls_per_turn: 400   # 0 = budget off
        repeat_limit: 5           # 0 = repeat stop off
        repeat_exempt: []         # tools allowed to repeat, e.g. [my_poll_tool]
        use_core_halt: true       # false = never append the turn-end marker
        log_retention_days: 30    # 0 = keep logs
        dashboard_all_profiles: false   # true = the dashboard also shows every other profile (see Dashboard)
```

A tiny demo profile, for example: `settings: {max_calls_per_turn: 2}`. Settings are re-read when
`config.yaml` changes.

## Dashboard

![Loop Brake dashboard: limits per profile, trip counts, recent trips.](assets/screenshot-dashboard.png)

Open **Loop Brake** in `hermes dashboard`: the effective limits of the profile the dashboard serves,
its trip and refusal counts, recent trips with tool, reason and time, and the current stop mode.
Read-only. By default it shows only that one profile and never opens another profile's files.

An all-profiles view (a row per profile, each profile's `config.yaml` limits and trip log) is
**opt-in**: set `dashboard_all_profiles: true` in the serving profile's settings. It is off by default.
The screenshot above shows that opt-in view with sample data.

## What it stores and reads (disclosure)

- Writes one JSON line per trip to `<profile home>/logs/loop-brake/YYYY-MM-DD.jsonl` (the home of the
  profile that is running, `get_hermes_home()`): time, profile name, event, kind, tool name, short turn
  tag, one-line reason. Never arguments, results or message text. Day files older than
  `log_retention_days` are deleted from that folder only.
- The hooks read their settings through `ctx.get_config` (Hermes' plugin settings API).
- The dashboard reads that profile's log and the plugin's own settings and enabled flag from that
  profile's `config.yaml` (parsed with Hermes' `hermes_yaml`). Only if `dashboard_all_profiles` is turned
  on does it also read the other profiles' logs and `config.yaml`. It reads no credentials.
- Imports `agent.tool_guardrails` read-only to detect the stop marker. No network, subprocesses,
  telemetry or self-updater.

## Develop

```bash
python -m unittest discover -s tests -v            # use Hermes' own Python
HERMES_STOCK_DIR=/path/to/unmodified/hermes python -m unittest discover -s tests   # + stock + clean-room
scripts/scrub-check.sh
hermes plugins validate --install-deps .
```

`HERMES_AGENT_DIR` points the integration tests at another Hermes checkout. All tests use
throwaway `HERMES_HOME` folders, never a real profile.

## License

MIT
