from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence

from .reader import (
    DEFAULT_DB,
    Sensor,
    SensorCacheError,
    default_summary_sensors,
    grouped_sensors,
    pick_sensors,
    read_payload,
    read_sensors,
)


def _clear_screen() -> None:
    print("\033[2J\033[H", end="")


def _read(args: argparse.Namespace) -> List[Sensor]:
    return read_sensors(Path(args.db).expanduser())


def _summary_lines(sensors: Sequence[Sensor], keys: Optional[Sequence[str]] = None) -> List[str]:
    selected = pick_sensors(sensors, keys) if keys else default_summary_sensors(sensors)
    return [f"{sensor.name}: {sensor.formatted_value()}" for sensor in selected]


def _line_output(sensors: Sequence[Sensor], keys: Optional[Sequence[str]] = None) -> str:
    selected = pick_sensors(sensors, keys) if keys else default_summary_sensors(sensors)
    parts = [f"{sensor.short_label()} {sensor.formatted_value()}" for sensor in selected]
    return " | ".join(parts)


def _tui_output(sensors: Sequence[Sensor], include_unknown: bool) -> str:
    width = shutil.get_terminal_size((100, 30)).columns
    rule = "=" * min(width, 100)
    groups = grouped_sensors(sensors, include_unknown=include_unknown)

    lines = ["stats-hud", rule]
    for group, values in groups.items():
        lines.append(f"[{group}]")
        for sensor in values:
            lines.append(f"{sensor.name:<28} {sensor.formatted_value():>12}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _json_output(args: argparse.Namespace) -> str:
    if args.keys:
        sensors = _read(args)
        selected = pick_sensors(sensors, args.keys)
        return json.dumps([sensor.to_dict() for sensor in selected], ensure_ascii=True, indent=2)

    payload = read_payload(Path(args.db).expanduser())
    return json.dumps(payload, ensure_ascii=True, indent=2)


def _run_once(args: argparse.Namespace) -> int:
    try:
        if args.command == "json":
            print(_json_output(args))
            return 0

        sensors = _read(args)
        if args.command == "summary":
            print("\n".join(_summary_lines(sensors, args.keys)))
            return 0
        if args.command == "line":
            print(_line_output(sensors, args.keys))
            return 0
        if args.command == "tui":
            print(_tui_output(sensors, include_unknown=args.unknown), end="")
            return 0
    except SensorCacheError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print("Unknown command", file=sys.stderr)
    return 1


def _run_loop(args: argparse.Namespace) -> int:
    first = True
    while True:
        if not first:
            _clear_screen()
        rc = _run_once(args)
        if rc != 0:
            return rc
        if not args.watch:
            return 0
        first = False
        time.sleep(args.interval)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stats-hud",
        description="HUD and terminal monitor for Stats.app sensor cache",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="Path to the Stats LevelDB directory")

    subparsers = parser.add_subparsers(dest="command", required=True)

    summary = subparsers.add_parser("summary", help="Print the default multi-line summary")
    summary.add_argument("--keys", nargs="+", help="Only print specific sensors by name or key")
    summary.add_argument("--watch", action="store_true", help="Refresh continuously")
    summary.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds")
    summary.set_defaults(watch=False)

    line = subparsers.add_parser("line", help="Print a compact single-line HUD")
    line.add_argument("--keys", nargs="+", help="Only print specific sensors by name or key")
    line.add_argument("--watch", action="store_true", help="Refresh continuously")
    line.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds")
    line.set_defaults(watch=False)

    tui = subparsers.add_parser("tui", help="Print a grouped terminal monitor view")
    tui.add_argument("--unknown", action="store_true", help="Include unknown sensors")
    tui.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds")
    tui.set_defaults(watch=True)

    json_cmd = subparsers.add_parser("json", help="Print the raw payload or selected sensors as JSON")
    json_cmd.add_argument("--keys", nargs="+", help="Only print specific sensors by name or key")
    json_cmd.set_defaults(watch=False)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _run_loop(args)
    except KeyboardInterrupt:
        print("", file=sys.stderr)
        return 130
