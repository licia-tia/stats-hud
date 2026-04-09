from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence


DEFAULT_CONFIG_PATH = Path.home() / ".config" / "stats-hud" / "config.json"

DEFAULT_TUI_PANELS = [
    "cores",
    "overview",
    "power",
    "thermals",
    "electrical",
    "battery",
    "cpu",
    "ram",
    "network",
    "disk",
    "gpu",
]

TUI_PANEL_DESCRIPTIONS: Dict[str, str] = {
    "cores": "Per-core usage bars with E-core and P-core labels",
    "overview": "CPU/GPU temperatures and average system power",
    "power": "CPU/GPU/RAM/Battery/DC input power",
    "thermals": "Airport, NAND, and battery temperatures",
    "electrical": "DC input voltage/current, 12V rail, and energy total",
    "unknown": "Unknown sensor count",
    "battery": "Battery state such as source, charge, health, and voltage",
    "cpu": "CPU load averages, usage, and frequencies",
    "ram": "RAM usage, pressure, and swap",
    "network": "Network status, latency, throughput, and addresses",
    "disk": "Disk size, free space, SSD health, and lifetime IO totals",
    "gpu": "GPU model, cores, and utilization",
}


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class AppConfig:
    tui_panels: List[str]
    source: Optional[Path] = None


def _dedupe(values: Sequence[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _parse_tui_panels(raw: object) -> List[str]:
    if raw is None:
        return list(DEFAULT_TUI_PANELS)
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ConfigError("Config field 'tui.panels' must be a JSON array of strings")

    panels = _dedupe([item.strip() for item in raw if item.strip()])
    unknown = [panel for panel in panels if panel not in TUI_PANEL_DESCRIPTIONS]
    if unknown:
        valid = ", ".join(sorted(TUI_PANEL_DESCRIPTIONS))
        raise ConfigError(f"Unknown TUI panels in config: {', '.join(unknown)}. Valid panels: {valid}")

    return panels


def load_config(path: Optional[Path] = None) -> AppConfig:
    config_path = path.expanduser() if path else DEFAULT_CONFIG_PATH
    if not config_path.exists():
        return AppConfig(tui_panels=list(DEFAULT_TUI_PANELS), source=None)

    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Failed to read config at {config_path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON config at {config_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"Config at {config_path} must be a JSON object")

    tui = data.get("tui", {})
    if tui is None:
        tui = {}
    if not isinstance(tui, dict):
        raise ConfigError(f"Config field 'tui' at {config_path} must be a JSON object")

    return AppConfig(
        tui_panels=_parse_tui_panels(tui.get("panels")),
        source=config_path,
    )
