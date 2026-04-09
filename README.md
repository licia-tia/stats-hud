# stats-hud

`stats-hud` is a small terminal companion for [Stats.app](https://github.com/exelban/stats).

It reads the local Unix socket export from Stats.app and turns it into:

- a compact one-line HUD for Codex CLI and Claude-style terminal assistants
- a JSON output for automation
- a refreshable terminal monitor for temperature, power, voltage, current, and fan data

It does not patch or inject into Stats.app. Stats.app keeps collecting the sensor data. `stats-hud` only reads the exported socket stream.

## Useful data to keep

After scanning the current `stats.sock` payload, the data worth keeping for humans falls into these groups:

- Thermal
  - `Average CPU`
  - `Hottest CPU`
  - `Hottest GPU`
  - `Airport`
  - `NAND`
  - `Battery 1`
  - `Battery 2`
- Power and electrical
  - `Average System Total`
  - `CPU Power`
  - `GPU Power`
  - `RAM Power`
  - `Battery` power
  - `DC In` power
  - `DC In` voltage
  - `DC In` current
  - `12V rail`
  - `Total System Consumption`
- Battery state
  - `powerSource`
  - `isBatteryPowered`
  - `isCharging`
  - `isCharged`
  - `level`
  - `health`
  - `cycles`
  - `temperature`
  - `voltage`
- CPU state
  - load averages: `load1`, `load5`, `load15`
  - `totalUsage`
  - `userLoad`
  - `systemLoad`
  - `usageECores`
  - `usagePCores`
  - `usagePerCore`
  - CPU frequency: `value`, `eCore`, `pCore`
- RAM state
  - `used`
  - `free`
  - `active`
  - `wired`
  - `compressed`
  - memory pressure
  - swap `used`, `free`, `total`
- Network state
  - connectivity `status`
  - `latency`
  - `jitter`
  - bandwidth `download`, `upload`
  - transfer totals `download`, `upload`
  - local / remote address
- Disk state
  - disk `size`
  - disk `free`
  - SSD `temperature`
  - SSD `life`
  - `totalRead`
  - `totalWritten`
- GPU state
  - `model`
  - `cores`
  - `utilization`
  - `renderUtilization`
  - `tilerUtilization`

Data that exists in the socket but is not useful as a primary display by default:

- giant raw payload dumps
- hundreds of `Unknown` sensor rows
- battery capacity / charging raw counters shown without unit context
- duplicated low-level values that repeat the same state in multiple places

## Requirements

- macOS
- the forked [Stats.app](https://github.com/licia-tia/stats) installed and running
- Python 3.9+

By default the tool reads:

`~/Library/Application Support/Stats/stats.sock`

That socket is exported by the forked Stats.app build:

`https://github.com/licia-tia/stats`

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
./bin/stats-hud line
```

## Commands

### HUD line

Good for Codex CLI / Claude terminal overlays:

```bash
./bin/stats-hud line
./bin/stats-hud line --keys "Average CPU" "CPU Power" "Average System Total"
./bin/stats-hud line --watch
```

Example output:

```text
CPU 44.9 C | SYS 5.15 W
```

### Terminal monitor

Refreshable `prompt_toolkit` fullscreen dashboard with htop-style core usage at the top and curated sensor panels below:

```bash
./bin/stats-hud tui
./bin/stats-hud tui --interval 1
./bin/stats-hud tui --unknown
./bin/stats-hud --config ~/.config/stats-hud/config.json tui
```

### TUI config

`tui` panel selection is controlled by a JSON config file.

Default config path:

`~/.config/stats-hud/config.json`

Example:

```json
{
  "tui": {
    "panels": [
      "cores",
      "overview",
      "power",
      "battery",
      "cpu",
      "ram",
      "network"
    ]
  }
}
```

Available panel ids:

- `cores`
- `overview`
- `power`
- `thermals`
- `electrical`
- `unknown`
- `battery`
- `cpu`
- `ram`
- `network`
- `disk`
- `gpu`

### JSON

For scripts or custom UIs:

```bash
./bin/stats-hud json
./bin/stats-hud json --keys "Average CPU" "Average System Total"
```

## Claude / Codex integration

For terminal HUD usage, the most practical mode is:

```bash
./bin/stats-hud line --watch --interval 1
```

Or a more targeted line:

```bash
./bin/stats-hud line --keys "Average CPU" "Average System Total" --watch
```

This keeps the output compact and stable enough to embed in a CLI status area.

## Socket structure

The current socket frame is shaped like this:

- top-level keys: `modules`, `ts`
- modules currently present:
  - `Battery`
  - `CPU`
  - `Disk`
  - `GPU`
  - `Network`
  - `RAM`
  - `Sensors`

Important note:

- `Battery UsageReader` contains a mix of power state, capacity counters, and voltage fields.
- Large numbers there are not necessarily watts.
- For actual live power, prefer the `Sensors` power entries such as `Battery`, `DC In`, and `Average System Total`.

## Notes

- The required Stats build is the fork at `https://github.com/licia-tia/stats`.
- That forked Stats.app must be running, with local Unix socket export enabled.
- The exact available sensor names depend on your Mac model and Stats.app sensor mappings.
- `tui` now renders panels selected by config, using the current socket payload and the panel ids listed above.
- `cores` uses `usagePerCore` and labels the top block as `E` cores first, then `P` cores.
- `--unknown` temporarily adds the `unknown` panel and unknown-sensor count even if your config does not include it.
- If you still have an older config with process panel ids, update it to the current panel list above.
- The most useful default HUD remains `Average CPU` plus `Average System Total`.

## Why this exists

Stats.app has excellent sensor collection on macOS, but most agent CLIs and terminal assistants want a lightweight text surface instead of a menu bar popup.

`stats-hud` bridges that gap.

## Development note

If `pip install -e .` installs the package but your shell cannot find the `stats-hud` command, use the repository wrapper:

```bash
./bin/stats-hud line
```

That wrapper injects `src/` into `PYTHONPATH` and works without shell PATH changes.
