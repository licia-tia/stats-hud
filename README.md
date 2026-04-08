# stats-hud

`stats-hud` is a small terminal companion for [Stats.app](https://github.com/exelban/stats).

It reads the latest sensor snapshot that Stats.app already writes to its local cache and turns it into:

- a compact one-line HUD for Codex CLI and Claude-style terminal assistants
- a JSON output for automation
- a refreshable terminal monitor for temperature, power, voltage, current, and fan data

It does not patch or inject into Stats.app. Stats.app keeps collecting the sensor data. `stats-hud` only reads the exported cache.

## What it supports

- CPU / GPU average and hottest temperatures
- CPU / GPU / RAM / system power
- voltage, current, fan RPM, energy totals
- one-line HUD mode for agent CLI surfaces
- full terminal monitor mode with auto-refresh
- raw JSON mode for scripts and integrations

## Requirements

- macOS
- [Stats.app](https://github.com/exelban/stats) installed and running
- Python 3.9+

By default the tool reads:

`~/Library/Application Support/Stats/lldb`

That is the LevelDB cache used by Stats.app for reader snapshots.

## Install

### Run from source

```bash
git clone git@github.com:licia-tia/stats-hud.git
cd stats-hud
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### Quick local run

```bash
./bin/stats-hud summary
```

## Commands

### Summary

Good default for humans:

```bash
./bin/stats-hud summary
```

### HUD line

Good for Codex CLI / Claude terminal overlays:

```bash
./bin/stats-hud line
./bin/stats-hud line --keys "Average CPU" "CPU Power" "Average System Total"
./bin/stats-hud line --watch
```

Example output:

```text
CPU 44.9 C | Hot 45.4 C | GPU 40.1 C | CPU 0.04 W | SYS 5.15 W
```

### Terminal monitor

Refreshable full-screen style output:

```bash
./bin/stats-hud tui
./bin/stats-hud tui --interval 1
./bin/stats-hud tui --unknown
```

### JSON

For scripts or custom UIs:

```bash
./bin/stats-hud json
./bin/stats-hud json --keys "Average CPU" "CPU Power"
```

## Claude / Codex integration

For terminal HUD usage, the most practical mode is:

```bash
./bin/stats-hud line --watch --interval 1
```

Or a more targeted line:

```bash
./bin/stats-hud line --keys "Average CPU" "Average GPU" "CPU Power" "Average System Total" --watch
```

This keeps the output compact and stable enough to embed in a CLI status area.

## Notes

- Stats.app must be running, otherwise the cache may be stale or missing.
- The exact available sensor names depend on your Mac model and Stats.app sensor mappings.
- Unknown sensors are hidden by default in the full monitor view.

## Why this exists

Stats.app has excellent sensor collection on macOS, but most agent CLIs and terminal assistants want a lightweight text surface instead of a menu bar popup.

`stats-hud` bridges that gap.

## Development note

If `pip install -e .` installs the package but your shell cannot find the `stats-hud` command, use the repository wrapper:

```bash
./bin/stats-hud summary
```

That wrapper injects `src/` into `PYTHONPATH` and works without shell PATH changes.
