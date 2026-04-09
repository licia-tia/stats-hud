from __future__ import annotations

import argparse
from collections import deque
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Deque, Dict, List, Optional, Sequence, Tuple

from .config import AppConfig, ConfigError, load_config
from .reader import (
    DEFAULT_SOCKET,
    Sensor,
    SensorSourceError,
    default_line_sensors,
    pick_sensors,
    read_payload,
    read_sensors,
    sensors_from_payload,
)


class TuiDependencyError(RuntimeError):
    pass


_BOOT_TIME: Optional[float] = None
_SERIES_HISTORY: Dict[str, Deque[float]] = {
    "temp": deque(maxlen=64),
    "power": deque(maxlen=64),
}

ANSI_RESET = "\x1b[0m"
ANSI_BOLD = "\x1b[1m"
ANSI_DIM = "\x1b[2m"
ANSI_CYAN = "\x1b[38;5;81m"
ANSI_MAGENTA = "\x1b[38;5;213m"
ANSI_ORANGE = "\x1b[38;5;208m"
ANSI_GREEN = "\x1b[38;5;114m"
ANSI_YELLOW = "\x1b[38;5;220m"
ANSI_WHITE = "\x1b[38;5;255m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _ansi(style: str, text: str) -> str:
    return style + text + ANSI_RESET


def _import_prompt_toolkit():
    try:
        from prompt_toolkit.application import Application
        from prompt_toolkit.formatted_text import ANSI
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import Layout
        from prompt_toolkit.layout.containers import Window
        from prompt_toolkit.layout.controls import FormattedTextControl
    except ImportError as exc:
        raise TuiDependencyError(
            "The prompt_toolkit TUI requires the 'prompt_toolkit' package. Install dependencies with 'pip install -e .' or 'pip install prompt_toolkit'."
        ) from exc

    return Application, ANSI, KeyBindings, Layout, Window, FormattedTextControl


def _read(args: argparse.Namespace) -> List[Sensor]:
    return read_sensors(Path(args.socket).expanduser(), timeout=args.timeout)


def _snapshot(args: argparse.Namespace) -> Tuple[Dict[str, object], List[Sensor]]:
    payload = read_payload(Path(args.socket).expanduser(), timeout=args.timeout)
    return payload, sensors_from_payload(payload)


def _line_output(sensors: Sequence[Sensor], keys: Optional[Sequence[str]] = None) -> str:
    selected = pick_sensors(sensors, keys) if keys else default_line_sensors(sensors)
    parts = [f"{sensor.short_label()} {sensor.formatted_value()}" for sensor in selected]
    return " | ".join(parts)


def _find_sensor(
    sensors: Sequence[Sensor],
    name: str,
    sensor_type: Optional[str] = None,
    group: Optional[str] = None,
) -> Optional[Sensor]:
    for sensor in sensors:
        if sensor.name != name:
            continue
        if sensor_type and sensor.sensor_type != sensor_type:
            continue
        if group and sensor.group != group:
            continue
        return sensor
    return None


def _find_first_sensor(
    sensors: Sequence[Sensor],
    names: Sequence[str],
    sensor_type: Optional[str] = None,
    group: Optional[str] = None,
) -> Optional[Sensor]:
    for name in names:
        match = _find_sensor(sensors, name, sensor_type=sensor_type, group=group)
        if match is not None:
            return match
    return None


def _module_reader(payload: Dict[str, object], module_name: str, reader_name: str) -> Dict[str, object]:
    modules = payload.get("modules")
    if not isinstance(modules, dict):
        return {}

    module = modules.get(module_name)
    if not isinstance(module, dict):
        return {}

    reader = module.get(reader_name)
    if not isinstance(reader, dict):
        return {}

    return reader


def _float_value(value: object) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _format_number(value: object, digits: int = 1, unit: str = "") -> str:
    number = _float_value(value)
    if number is None:
        return "n/a"
    if digits == 0:
        text = str(int(round(number)))
    else:
        text = f"{number:.{digits}f}"
    return f"{text}{unit}"


def _format_percent(value: object, digits: int = 1) -> str:
    number = _float_value(value)
    if number is None:
        return "n/a"
    return f"{number * 100:.{digits}f}%"


def _format_bool(value: object, true_text: str = "yes", false_text: str = "no") -> str:
    if isinstance(value, bool):
        return true_text if value else false_text
    return "n/a"


def _format_label_value(label: str, value: str, width: int) -> str:
    return _fit(f"{label}: {value}", width)


def _visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def _truncate_ansi(text: str, width: int) -> str:
    if width <= 0:
        return ""

    plain_length = _visible_len(text)
    if plain_length <= width:
        return text

    limit = width if width == 1 else width - 1
    visible = 0
    index = 0
    parts: List[str] = []

    while index < len(text) and visible < limit:
        match = ANSI_RE.match(text, index)
        if match:
            parts.append(match.group(0))
            index = match.end()
            continue

        parts.append(text[index])
        visible += 1
        index += 1

    if width == 1:
        result = "…"
    else:
        result = "".join(parts) + "…"

    if "\x1b[" in text and not result.endswith(ANSI_RESET):
        result += ANSI_RESET

    return result


def _fit_ansi(text: str, width: int, align: str = "left") -> str:
    if width <= 0:
        return ""

    visible = _visible_len(text)
    if visible > width:
        return _truncate_ansi(text, width)

    padding = width - visible
    if align == "right":
        return (" " * padding) + text
    if align == "center":
        left = padding // 2
        right = padding - left
        return (" " * left) + text + (" " * right)
    return text + (" " * padding)


def _panel_block(title: str, rows: Sequence[str], width: int, color: str = ANSI_WHITE) -> List[str]:
    width = max(12, width)
    inner_width = width - 2
    body = list(rows) if rows else ["n/a"]

    title_width = max(1, inner_width - 3)
    title_text = title if len(title) <= title_width else _fit(title, title_width)
    top_fill = max(0, inner_width - len(title_text) - 3)
    top = (
        _ansi(ANSI_DIM, "┌─ ")
        + _ansi(ANSI_BOLD + color, title_text)
        + _ansi(ANSI_DIM, " " + ("─" * top_fill) + "┐")
    )
    bottom = _ansi(ANSI_DIM, "└" + ("─" * inner_width) + "┘")
    body = [
        _ansi(ANSI_DIM, "│") + _fit_ansi(row, inner_width) + _ansi(ANSI_DIM, "│")
        for row in body
    ]
    return [top, *body, bottom]


def _grid_columns(width: int) -> int:
    return 2 if width >= 76 else 1


def _grid_text(blocks: Sequence[List[str]], width: int, gap: int = 3) -> str:
    if not blocks:
        return ""

    columns = _grid_columns(width)
    block_width = width if columns == 1 else max(28, (width - gap) // 2)
    lines: List[str] = []

    for start in range(0, len(blocks), columns):
        group = list(blocks[start : start + columns])
        max_height = max(len(block) for block in group)
        padded_blocks = [block + [" " * block_width] * (max_height - len(block)) for block in group]
        while len(padded_blocks) < columns:
            padded_blocks.append([" " * block_width] * max_height)

        for row_index in range(max_height):
            if columns == 1:
                lines.append(padded_blocks[0][row_index].rstrip())
                continue
            lines.append(padded_blocks[0][row_index] + (" " * gap) + padded_blocks[1][row_index])
        lines.append("")

    return "\n".join(lines).rstrip()


def _terminal_size() -> Tuple[int, int]:
    size = shutil.get_terminal_size((80, 24))
    return size.columns, size.lines


def _fit(text: str, width: int, align: str = "left") -> str:
    if width <= 0:
        return ""
    if len(text) > width:
        if width <= 1:
            return text[:width]
        return text[: width - 1] + "…"
    if align == "right":
        return text.rjust(width)
    if align == "center":
        return text.center(width)
    return text.ljust(width)


def _meter_bar(ratio: float, width: int) -> str:
    width = max(1, width)
    clamped = max(0.0, min(ratio, 1.0))
    filled = round(clamped * width)
    return "|" * filled + " " * (width - filled)


def _core_meter(label: str, ratio: float, width: int) -> str:
    percent = f"{ratio * 100:4.1f}%"
    bar_width = max(1, width - len(label) - len(percent) - 3)
    bar = _meter_bar(ratio, bar_width)
    return _fit(f"{label}[{bar} {percent}]", width)


def _resource_meter(label: str, ratio: float, suffix: str, width: int) -> str:
    bar_width = max(1, width - len(label) - len(suffix) - 3)
    bar = _meter_bar(ratio, bar_width)
    return _fit(f"{label}[{bar} {suffix}]", width)


def _format_bytes_short(value: object) -> str:
    if not isinstance(value, (int, float)):
        return "n/a"
    size = float(value)
    units = ["B", "K", "M", "G", "T", "P"]
    unit = units[0]
    for candidate in units:
        unit = candidate
        if abs(size) < 1024 or candidate == units[-1]:
            break
        size /= 1024.0
    if unit == "B":
        return f"{int(size)}{unit}"
    return f"{size:.1f}{unit}"


def _format_usage_pair(used: object, total: object) -> str:
    return f"{_format_bytes_short(used)}/{_format_bytes_short(total)}"


def _series_stats(values: Sequence[float]) -> Tuple[float, float, float]:
    if not values:
        return 0.0, 0.0, 0.0
    minimum = min(values)
    maximum = max(values)
    average = sum(values) / len(values)
    return minimum, maximum, average


def _system_uptime_seconds() -> Optional[float]:
    global _BOOT_TIME
    if _BOOT_TIME is None:
        try:
            output = subprocess.check_output(["sysctl", "-n", "kern.boottime"], text=True)
        except (OSError, subprocess.CalledProcessError):
            return None
        match = re.search(r"sec = (\d+)", output)
        if not match:
            return None
        _BOOT_TIME = float(match.group(1))
    return max(0.0, time.time() - _BOOT_TIME)


def _format_uptime_compact(seconds: Optional[float]) -> str:
    if seconds is None:
        return "n/a"
    total = int(seconds)
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days}d{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _efficiency_core_count(sensors: Sequence[Sensor], total_cores: int) -> int:
    count = sum(1 for sensor in sensors if sensor.name.startswith("CPU efficiency core "))
    return min(count, total_cores)


def _infer_efficiency_core_count(cpu_load: object, sensors: Sequence[Sensor], total_cores: int) -> int:
    if isinstance(cpu_load, dict):
        usage = cpu_load.get("usagePerCore")
        usage_e = cpu_load.get("usageECores")
        usage_p = cpu_load.get("usagePCores")
        if (
            isinstance(usage, list)
            and len(usage) == total_cores
            and isinstance(usage_e, (int, float))
            and isinstance(usage_p, (int, float))
        ):
            best_split = None
            best_error = None
            for split in range(1, total_cores):
                first = usage[:split]
                rest = usage[split:]
                if not first or not rest:
                    continue
                first_avg = sum(float(v) for v in first) / len(first)
                rest_avg = sum(float(v) for v in rest) / len(rest)
                error = abs(first_avg - float(usage_e)) + abs(rest_avg - float(usage_p))
                if best_error is None or error < best_error:
                    best_error = error
                    best_split = split
            if best_split is not None:
                return best_split

    return _efficiency_core_count(sensors, total_cores)


def _gpu_info(payload: Dict[str, object]) -> Optional[Dict[str, object]]:
    info = _module_reader(payload, "GPU", "InfoReader")
    values = info.get("list")
    if not isinstance(values, list):
        return None
    for item in values:
        if isinstance(item, dict):
            return item
    return None


def _chart_scale(values: Sequence[float], width: int) -> Tuple[List[float], float, float]:
    clipped = list(values)[-width:]
    if len(clipped) < width:
        clipped = [0.0] * (width - len(clipped)) + clipped

    minimum = min(clipped)
    maximum = max(clipped)
    if maximum - minimum < 1e-9:
        if maximum <= 0:
            floor = 0.0
            ceiling = 1.0
            scaled = [0.0 for _ in clipped]
        else:
            floor = maximum * 0.9
            ceiling = maximum * 1.1
            scaled = [0.5 for _ in clipped]
    else:
        padding = (maximum - minimum) * 0.1
        floor = minimum - padding
        ceiling = maximum + padding
        scaled = [(value - floor) / (ceiling - floor) for value in clipped]

    return scaled, floor, ceiling


def _block_chart_lines(values: Sequence[float], width: int, height: int) -> Tuple[List[str], float, float]:
    width = max(8, width)
    height = max(4, height)
    scaled, floor, ceiling = _chart_scale(values, width)

    partials = " ▁▂▃▄▅▆▇█"
    rows: List[str] = []
    total_levels = height * 8
    for row in range(height):
        baseline = (height - row - 1) * 8
        chars: List[str] = []
        for value in scaled:
            levels = round(value * total_levels)
            cell = levels - baseline
            if cell <= 0:
                chars.append(" ")
            elif cell >= 8:
                chars.append("█")
            else:
                chars.append(partials[cell])
        rows.append("".join(chars))
    return rows, floor, ceiling


def _update_series_history(sensors: Sequence[Sensor]) -> None:
    avg_cpu = _find_sensor(sensors, "Average CPU", sensor_type="Temperature")
    system_power = _find_first_sensor(
        sensors,
        ["System Total", "Average System Total"],
        sensor_type="Power",
    )

    temp_value = avg_cpu.value if avg_cpu is not None else 0.0
    power_value = system_power.value if system_power is not None else 0.0

    _SERIES_HISTORY["temp"].append(temp_value)
    _SERIES_HISTORY["power"].append(power_value)


def _core_panel_lines(payload: Dict[str, object], sensors: Sequence[Sensor], width: int) -> List[str]:
    gap = 3
    half = max(24, (width - gap) // 2)

    cpu_load = _module_reader(payload, "CPU", "LoadReader")
    usage_per_core = cpu_load.get("usagePerCore")
    if not isinstance(usage_per_core, list):
        usage_per_core = []

    e_count = _infer_efficiency_core_count(cpu_load, sensors, len(usage_per_core))
    e_entries = [(str(index), float(value)) for index, value in enumerate(usage_per_core[:e_count])]
    p_entries = [(str(index + e_count), float(value)) for index, value in enumerate(usage_per_core[e_count:])]
    lines = [
        _ansi(ANSI_BOLD + ANSI_CYAN, _fit("E-Cores", half)) + (" " * gap) + _ansi(ANSI_BOLD + ANSI_ORANGE, _fit("P-Cores", half))
    ]
    e_lines = [_core_meter(label, value, half) for label, value in e_entries]
    p_lines = [_core_meter(label, value, half) for label, value in p_entries]
    rows = max(len(e_lines), len(p_lines))
    for index in range(rows):
        left = e_lines[index] if index < len(e_lines) else ""
        right = p_lines[index] if index < len(p_lines) else ""
        lines.append(_ansi(ANSI_CYAN, _fit(left, half)) + (" " * gap) + _ansi(ANSI_ORANGE, _fit(right, half)))

    if rows == 0:
        lines.append(_ansi(ANSI_DIM, _fit("No per-core usage data", width)))

    return lines


def _overview_lines(payload: Dict[str, object], sensors: Sequence[Sensor], width: int) -> List[str]:
    gap = 3
    cpu_avg = _module_reader(payload, "CPU", "AverageLoadReader")
    cpu_load = _module_reader(payload, "CPU", "LoadReader")
    ram = _module_reader(payload, "RAM", "UsageReader")
    swap = ram.get("swap", {}) if isinstance(ram, dict) else {}
    gpu = _gpu_info(payload) or {}

    mem_used = ram.get("used", 0) if isinstance(ram, dict) else 0
    mem_total = ram.get("total", 0) if isinstance(ram, dict) else 0
    swp_used = swap.get("used", 0) if isinstance(swap, dict) else 0
    swp_total = swap.get("total", 0) if isinstance(swap, dict) else 0
    gpu_ratio = float(gpu.get("utilization", 0.0)) if isinstance(gpu.get("utilization"), (int, float)) else 0.0

    mem_ratio = (float(mem_used) / float(mem_total)) if isinstance(mem_total, (int, float)) and mem_total else 0.0
    swp_ratio = (float(swp_used) / float(swp_total)) if isinstance(swp_total, (int, float)) and swp_total else 0.0

    avg_cpu_sensor = _find_sensor(sensors, "Average CPU", sensor_type="Temperature")
    hottest_gpu_sensor = _find_sensor(sensors, "Hottest GPU", sensor_type="Temperature")
    avg_system_sensor = _find_first_sensor(
        sensors,
        ["System Total", "Average System Total"],
        sensor_type="Power",
    )

    right_lines = [
        "Load {0:.1f} {1:.1f} {2:.1f}".format(
            float(cpu_avg.get("load1", 0.0)) if isinstance(cpu_avg, dict) else 0.0,
            float(cpu_avg.get("load5", 0.0)) if isinstance(cpu_avg, dict) else 0.0,
            float(cpu_avg.get("load15", 0.0)) if isinstance(cpu_avg, dict) else 0.0,
        ),
        "Up {0}".format(_format_uptime_compact(_system_uptime_seconds())),
        "CPU {0:.1f}C  GPU {1:.1f}C  SYS {2}".format(
            avg_cpu_sensor.value if avg_cpu_sensor else 0.0,
            hottest_gpu_sensor.value if hottest_gpu_sensor else 0.0,
            avg_system_sensor.formatted_value() if avg_system_sensor else "n/a",
        ),
    ]
    right_width = max(len(line) for line in right_lines)
    left_width = max(24, width - right_width - gap)

    left_lines = [
        _resource_meter("Mem", mem_ratio, _format_usage_pair(mem_used, mem_total), left_width),
        _resource_meter("Swp", swp_ratio, _format_usage_pair(swp_used, swp_total), left_width),
        _resource_meter("GPU", gpu_ratio, "{0:.0f}%".format(gpu_ratio * 100.0), left_width),
    ]
    meter_colors = [ANSI_GREEN, ANSI_YELLOW, ANSI_MAGENTA]
    lines: List[str] = []
    for idx, (left, right) in enumerate(zip(left_lines, right_lines)):
        lines.append(_ansi(meter_colors[idx], _fit(left, left_width)) + (" " * gap) + _ansi(ANSI_WHITE, _fit(right, right_width, "right")))

    return lines


def _charts_lines(sensors: Sequence[Sensor], width: int, height: int) -> List[str]:
    _update_series_history(sensors)
    gap = 3
    panel_width = max(28, (width - gap) // 2)
    inner_width = max(20, panel_width - 2)
    plot_width = inner_width - 2
    available_height = max(8, height)
    plot_height = max(4, min(18, available_height - 4))

    avg_cpu = _find_sensor(sensors, "Average CPU", sensor_type="Temperature")
    system_power = _find_first_sensor(
        sensors,
        ["System Total", "Average System Total"],
        sensor_type="Power",
    )

    def _stats_text(values: Sequence[float], unit: str) -> str:
        minimum, maximum, average = _series_stats(values)
        if unit == "C":
            return f"min {minimum:.1f} max {maximum:.1f} avg {average:.1f}{unit}"
        return f"min {minimum:.3f} max {maximum:.3f} avg {average:.3f}{unit}"

    def plot_block(title: str, current: str, values: Sequence[float], color: str, unit: str) -> List[str]:
        chart_lines, _floor, _ceiling = _block_chart_lines(values, plot_width, plot_height)
        result = [_fit(_stats_text(values, unit), inner_width - 2)]
        for line in chart_lines:
            result.append(_fit(line, inner_width - 2))
        return _panel_block(f"{title} {current}", result, panel_width, color)

    left_values = list(_SERIES_HISTORY["temp"])
    right_values = list(_SERIES_HISTORY["power"])
    temp_current = "{0:.1f} C".format(avg_cpu.value) if avg_cpu else "n/a"
    power_current = "{0:.3f} W".format(system_power.value) if system_power else "n/a"
    left = plot_block("CPU Avg Temp", temp_current, left_values, ANSI_GREEN, "C")
    right = plot_block("System Total Power", power_current, right_values, ANSI_YELLOW, "W")

    lines: List[str] = []
    for index in range(max(len(left), len(right))):
        l = left[index] if index < len(left) else " " * panel_width
        r = right[index] if index < len(right) else " " * panel_width
        lines.append(l + (" " * gap) + r)
    return lines


def _combined_overview_sections(
    payload: Dict[str, object],
    sensors: Sequence[Sensor],
    width: int,
    height: int,
) -> str:
    top_rows = _core_panel_lines(payload, sensors, max(12, width - 2))
    top_rows.append("")
    top_rows.extend(_overview_lines(payload, sensors, max(12, width - 2)))
    overview_block = _panel_block("Overview", top_rows, width, ANSI_WHITE)
    available_chart_height = max(8, height - len(overview_block) - 1)
    chart_block = _charts_lines(sensors, width, available_chart_height)
    return "\n".join(overview_block + [""] + chart_block)


def _root_disk(payload: Dict[str, object]) -> Optional[Dict[str, object]]:
    capacity = _module_reader(payload, "Disk", "CapacityReader")
    values = capacity.get("array")
    if not isinstance(values, list):
        return None
    for item in values:
        if isinstance(item, dict) and item.get("root") is True:
            return item
    for item in values:
        if isinstance(item, dict):
            return item
    return None


def _render_power_panel(sensors: Sequence[Sensor], width: int) -> List[str]:
    row_width = max(1, width - 2)
    specs = [
        ("System", "System Total", "Power", None),
        ("CPU", "CPU Power", "Power", None),
        ("GPU", "GPU Power", "Power", None),
        ("RAM", "RAM Power", "Power", None),
        ("Battery", "Battery", "Power", "Sensors"),
        ("DC In", "DC In", "Power", "Sensors"),
    ]
    rows = []
    for label, name, sensor_type, group in specs:
        sensor = _find_sensor(sensors, name, sensor_type=sensor_type, group=group)
        rows.append(_format_label_value(label, sensor.formatted_value() if sensor else "n/a", row_width))
    return _panel_block("Power", rows, width, ANSI_YELLOW)


def _render_thermals_panel(sensors: Sequence[Sensor], width: int) -> List[str]:
    row_width = max(1, width - 2)
    specs = [
        ("CPU Avg", "Average CPU"),
        ("CPU Hot", "Hottest CPU"),
        ("GPU Hot", "Hottest GPU"),
        ("Airport", "Airport"),
        ("NAND", "NAND"),
        ("Battery 1", "Battery 1"),
        ("Battery 2", "Battery 2"),
    ]
    rows = []
    for label, name in specs:
        sensor = _find_sensor(sensors, name, sensor_type="Temperature")
        rows.append(_format_label_value(label, sensor.formatted_value() if sensor else "n/a", row_width))
    return _panel_block("Thermals", rows, width, ANSI_ORANGE)


def _render_electrical_panel(sensors: Sequence[Sensor], width: int) -> List[str]:
    row_width = max(1, width - 2)
    specs = [
        ("DC In W", "DC In", "Power"),
        ("DC In V", "DC In", "Voltage"),
        ("DC In A", "DC In", "Current"),
        ("12V rail", "12V rail", "Voltage"),
        ("Total Wh", "Total System Consumption", "Energy"),
    ]
    rows = []
    for label, name, sensor_type in specs:
        sensor = _find_sensor(sensors, name, sensor_type=sensor_type)
        rows.append(_format_label_value(label, sensor.formatted_value() if sensor else "n/a", row_width))
    return _panel_block("Electrical", rows, width, ANSI_CYAN)


def _render_unknown_panel(sensors: Sequence[Sensor], width: int) -> List[str]:
    row_width = max(1, width - 2)
    unknown = [sensor for sensor in sensors if sensor.group == "Unknown"]
    temp_count = sum(1 for sensor in unknown if sensor.sensor_type == "Temperature")
    power_count = sum(1 for sensor in unknown if sensor.sensor_type == "Power")
    current_count = sum(1 for sensor in unknown if sensor.sensor_type == "Current")
    voltage_count = sum(1 for sensor in unknown if sensor.sensor_type == "Voltage")
    rows = [
        _format_label_value("Total", str(len(unknown)), row_width),
        _format_label_value("Temp", str(temp_count), row_width),
        _format_label_value("Power", str(power_count), row_width),
        _format_label_value("Current", str(current_count), row_width),
        _format_label_value("Voltage", str(voltage_count), row_width),
    ]
    return _panel_block("Unknown", rows, width, ANSI_DIM)


def _render_battery_panel(payload: Dict[str, object], width: int) -> List[str]:
    row_width = max(1, width - 2)
    battery = _module_reader(payload, "Battery", "UsageReader")
    rows = [
        _format_label_value("Source", str(battery.get("powerSource", "n/a")), row_width),
        _format_label_value("Battery power", _format_bool(battery.get("isBatteryPowered"), "battery", "AC"), row_width),
        _format_label_value("Charging", _format_bool(battery.get("isCharging")), row_width),
        _format_label_value("Charged", _format_bool(battery.get("isCharged")), row_width),
        _format_label_value("Level", _format_percent(battery.get("level"), 0), row_width),
        _format_label_value("Health", _format_number(battery.get("health"), 0, "%"), row_width),
        _format_label_value("Cycles", _format_number(battery.get("cycles"), 0), row_width),
        _format_label_value("Temp", _format_number(battery.get("temperature"), 2, " C"), row_width),
        _format_label_value("Voltage", _format_number(battery.get("voltage"), 3, " V"), row_width),
        _format_label_value("Amperage", _format_number(battery.get("amperage"), 0, " mA"), row_width),
    ]
    return _panel_block("Battery", rows, width, ANSI_GREEN)


def _render_cpu_panel(payload: Dict[str, object], width: int) -> List[str]:
    row_width = max(1, width - 2)
    avg = _module_reader(payload, "CPU", "AverageLoadReader")
    load = _module_reader(payload, "CPU", "LoadReader")
    freq = _module_reader(payload, "CPU", "FrequencyReader")
    rows = [
        _format_label_value(
            "Load",
            "{0} {1} {2}".format(
                _format_number(avg.get("load1"), 2),
                _format_number(avg.get("load5"), 2),
                _format_number(avg.get("load15"), 2),
            ),
            row_width,
        ),
        _format_label_value("Usage", _format_percent(load.get("totalUsage")), row_width),
        _format_label_value("User", _format_percent(load.get("userLoad")), row_width),
        _format_label_value("System", _format_percent(load.get("systemLoad")), row_width),
        _format_label_value("E-Cores", _format_percent(load.get("usageECores")), row_width),
        _format_label_value("P-Cores", _format_percent(load.get("usagePCores")), row_width),
        _format_label_value("Freq Avg", _format_number(freq.get("value"), 0, " MHz"), row_width),
        _format_label_value("Freq E", _format_number(freq.get("eCore"), 0, " MHz"), row_width),
        _format_label_value("Freq P", _format_number(freq.get("pCore"), 0, " MHz"), row_width),
    ]
    return _panel_block("CPU", rows, width, ANSI_CYAN)


def _render_ram_panel(payload: Dict[str, object], width: int) -> List[str]:
    row_width = max(1, width - 2)
    ram = _module_reader(payload, "RAM", "UsageReader")
    swap = ram.get("swap", {}) if isinstance(ram.get("swap"), dict) else {}
    pressure = ram.get("pressure", {}) if isinstance(ram.get("pressure"), dict) else {}
    rows = [
        _format_label_value("Used", _format_usage_pair(ram.get("used"), ram.get("total")), row_width),
        _format_label_value("Free", _format_bytes_short(ram.get("free")), row_width),
        _format_label_value("Active", _format_bytes_short(ram.get("active")), row_width),
        _format_label_value("Wired", _format_bytes_short(ram.get("wired")), row_width),
        _format_label_value("Compressed", _format_bytes_short(ram.get("compressed")), row_width),
        _format_label_value("Pressure", str(pressure.get("value", "n/a")), row_width),
        _format_label_value("Swap", _format_usage_pair(swap.get("used"), swap.get("total")), row_width),
        _format_label_value("Swapins", _format_number(ram.get("swapins"), 0), row_width),
        _format_label_value("Swapouts", _format_number(ram.get("swapouts"), 0), row_width),
    ]
    return _panel_block("RAM", rows, width, ANSI_MAGENTA)


def _render_network_panel(payload: Dict[str, object], width: int) -> List[str]:
    row_width = max(1, width - 2)
    connectivity = _module_reader(payload, "Network", "ConnectivityReader")
    usage = _module_reader(payload, "Network", "UsageReader")
    bandwidth = usage.get("bandwidth", {}) if isinstance(usage.get("bandwidth"), dict) else {}
    total = usage.get("total", {}) if isinstance(usage.get("total"), dict) else {}
    laddr = usage.get("laddr", {}) if isinstance(usage.get("laddr"), dict) else {}
    raddr = usage.get("raddr", {}) if isinstance(usage.get("raddr"), dict) else {}
    rows = [
        _format_label_value("Status", _format_bool(usage.get("status"), "online", "offline"), row_width),
        _format_label_value("Latency", _format_number(connectivity.get("latency"), 1, " ms"), row_width),
        _format_label_value("Jitter", _format_number(connectivity.get("jitter"), 1, " ms"), row_width),
        _format_label_value("Down", f"{_format_bytes_short(bandwidth.get('download'))}/s", row_width),
        _format_label_value("Up", f"{_format_bytes_short(bandwidth.get('upload'))}/s", row_width),
        _format_label_value("Total Down", _format_bytes_short(total.get("download")), row_width),
        _format_label_value("Total Up", _format_bytes_short(total.get("upload")), row_width),
        _format_label_value("Local", str(laddr.get("v4", laddr.get("v6", "n/a"))), row_width),
        _format_label_value("Remote", str(raddr.get("v4", "n/a")), row_width),
    ]
    return _panel_block("Network", rows, width, ANSI_GREEN)


def _render_disk_panel(payload: Dict[str, object], width: int) -> List[str]:
    row_width = max(1, width - 2)
    disk = _root_disk(payload) or {}
    smart = disk.get("smart", {}) if isinstance(disk.get("smart"), dict) else {}
    rows = [
        _format_label_value("Model", str(disk.get("model", "n/a")), row_width),
        _format_label_value("FS", str(disk.get("fileSystem", "n/a")), row_width),
        _format_label_value("Used", _format_usage_pair((disk.get("size", 0) or 0) - (disk.get("free", 0) or 0), disk.get("size")), row_width),
        _format_label_value("Free", _format_bytes_short(disk.get("free")), row_width),
        _format_label_value("SSD Temp", _format_number(smart.get("temperature"), 0, " C"), row_width),
        _format_label_value("SSD Life", _format_number(smart.get("life"), 0, "%"), row_width),
        _format_label_value("Read Total", _format_bytes_short(smart.get("totalRead")), row_width),
        _format_label_value("Write Total", _format_bytes_short(smart.get("totalWritten")), row_width),
    ]
    return _panel_block("Disk", rows, width, ANSI_YELLOW)


def _render_gpu_panel(payload: Dict[str, object], sensors: Sequence[Sensor], width: int) -> List[str]:
    row_width = max(1, width - 2)
    gpu = _gpu_info(payload) or {}
    hottest_gpu = _find_sensor(sensors, "Hottest GPU", sensor_type="Temperature")
    gpu_power = _find_sensor(sensors, "GPU Power", sensor_type="Power")
    rows = [
        _format_label_value("Model", str(gpu.get("model", "n/a")), row_width),
        _format_label_value("Cores", _format_number(gpu.get("cores"), 0), row_width),
        _format_label_value("Util", _format_percent(gpu.get("utilization")), row_width),
        _format_label_value("Render", _format_percent(gpu.get("renderUtilization")), row_width),
        _format_label_value("Tiler", _format_percent(gpu.get("tilerUtilization")), row_width),
        _format_label_value("Temp", hottest_gpu.formatted_value() if hottest_gpu else "n/a", row_width),
        _format_label_value("Power", gpu_power.formatted_value() if gpu_power else "n/a", row_width),
    ]
    return _panel_block("GPU", rows, width, ANSI_MAGENTA)


def _render_panel(panel_id: str, payload: Dict[str, object], sensors: Sequence[Sensor], width: int, height: int) -> List[str]:
    if panel_id == "cores":
        return _panel_block("Cores", _core_panel_lines(payload, sensors, width - 2), width, ANSI_WHITE)
    if panel_id == "overview":
        inner_width = width - 2
        rows = _overview_lines(payload, sensors, inner_width)
        rows.append("")
        rows.extend(_charts_lines(sensors, inner_width, height))
        return _panel_block("Overview", rows, width, ANSI_WHITE)
    if panel_id == "power":
        return _render_power_panel(sensors, width)
    if panel_id == "thermals":
        return _render_thermals_panel(sensors, width)
    if panel_id == "electrical":
        return _render_electrical_panel(sensors, width)
    if panel_id == "unknown":
        return _render_unknown_panel(sensors, width)
    if panel_id == "battery":
        return _render_battery_panel(payload, width)
    if panel_id == "cpu":
        return _render_cpu_panel(payload, width)
    if panel_id == "ram":
        return _render_ram_panel(payload, width)
    if panel_id == "network":
        return _render_network_panel(payload, width)
    if panel_id == "disk":
        return _render_disk_panel(payload, width)
    if panel_id == "gpu":
        return _render_gpu_panel(payload, sensors, width)
    return _panel_block(panel_id, ["Unsupported panel"], width, ANSI_DIM)


def _tui_panel_ids(args: argparse.Namespace, config: AppConfig) -> List[str]:
    panels = list(config.tui_panels)
    if args.unknown and "unknown" not in panels:
        panels.append("unknown")
    return panels


def _tui_text(args: argparse.Namespace, config: AppConfig) -> str:
    payload, sensors = _snapshot(args)
    width, height = _terminal_size()
    full_width_panels = {"cores", "overview"}
    grid_columns = _grid_columns(width)
    sections: List[str] = []
    grid_blocks: List[List[str]] = []
    panel_ids = _tui_panel_ids(args, config)

    if "overview" in panel_ids or "cores" in panel_ids:
        sections.append(_combined_overview_sections(payload, sensors, width, height))

    for panel_id in panel_ids:
        if panel_id in full_width_panels:
            continue

        block_width = width if grid_columns == 1 else max(28, (width - 3) // 2)
        grid_blocks.append(_render_panel(panel_id, payload, sensors, block_width, height))

    if grid_blocks:
        sections.append(_grid_text(grid_blocks, width))

    return "\n\n".join(section for section in sections if section)


def _run_tui(args: argparse.Namespace) -> int:
    Application, ANSI, KeyBindings, Layout, Window, FormattedTextControl = _import_prompt_toolkit()
    config = load_config(Path(args.config).expanduser() if args.config else None)

    body = FormattedTextControl(text=lambda: ANSI(_tui_text(args, config)))
    root = Window(content=body, wrap_lines=False, always_hide_cursor=True)
    kb = KeyBindings()

    @kb.add("c-c")
    @kb.add("q")
    def _exit(event) -> None:
        event.app.exit()

    app = Application(
        layout=Layout(root),
        full_screen=True,
        key_bindings=kb,
        refresh_interval=args.interval if args.watch else None,
    )

    try:
        app.run()
        return 0
    except SensorSourceError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _json_output(args: argparse.Namespace) -> str:
    if args.keys:
        sensors = _read(args)
        selected = pick_sensors(sensors, args.keys)
        return json.dumps([sensor.to_dict() for sensor in selected], ensure_ascii=True, indent=2)

    payload = read_payload(Path(args.socket).expanduser(), timeout=args.timeout)
    return json.dumps(payload, ensure_ascii=True, indent=2)


def _run_once(args: argparse.Namespace) -> int:
    try:
        if args.command == "tui":
            return _run_tui(args)
        if args.command == "json":
            print(_json_output(args))
            return 0

        sensors = _read(args)
        if args.command == "line":
            print(_line_output(sensors, args.keys))
            return 0
    except (ConfigError, SensorSourceError, TuiDependencyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print("Unknown command", file=sys.stderr)
    return 1


def _run_loop(args: argparse.Namespace) -> int:
    while True:
        rc = _run_once(args)
        if rc != 0:
            return rc
        if not args.watch:
            return 0
        if args.command == "tui":
            return 0
        time.sleep(args.interval)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stats-hud",
        description="HUD and terminal monitor for Stats.app local socket export",
    )
    parser.add_argument("--config", help="Path to the stats-hud JSON config file")
    parser.add_argument("--socket", default=str(DEFAULT_SOCKET), help="Path to the Stats Unix socket")
    parser.add_argument("--timeout", type=float, default=10.0, help="Socket read timeout in seconds")

    subparsers = parser.add_subparsers(dest="command", required=True)

    line = subparsers.add_parser("line", help="Print a compact single-line HUD")
    line.add_argument("--keys", nargs="+", help="Only print specific sensors by name or key")
    line.add_argument("--watch", action="store_true", help="Refresh continuously")
    line.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds")
    line.set_defaults(watch=False)

    tui = subparsers.add_parser("tui", help="Run the fullscreen terminal HUD")
    tui.add_argument("--unknown", action="store_true", help="Append the unknown sensor count panel")
    tui.add_argument("--interval", type=float, default=0.5, help="Refresh interval in seconds")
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
