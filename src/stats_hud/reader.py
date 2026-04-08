from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple


MARKER = b"Sensors@SensorsReader"
DEFAULT_DB = Path.home() / "Library/Application Support/Stats/lldb"


@dataclass
class Sensor:
    key: str
    name: str
    sensor_type: str
    group: str
    value: float
    is_computed: bool
    average: bool

    @classmethod
    def from_payload(cls, payload: Dict[str, object]) -> "Sensor":
        return cls(
            key=str(payload.get("key", "")),
            name=str(payload.get("name", payload.get("key", ""))),
            sensor_type=str(payload.get("type", "")),
            group=str(payload.get("group", "")),
            value=float(payload.get("value", 0.0)),
            is_computed=bool(payload.get("isComputed", False)),
            average=bool(payload.get("average", False)),
        )

    def formatted_value(self) -> str:
        if self.sensor_type == "Temperature":
            return f"{self.value:.1f} C"
        if self.sensor_type == "Power":
            return f"{self.value:.2f} W"
        if self.sensor_type == "Voltage":
            return f"{self.value:.3f} V"
        if self.sensor_type == "Current":
            return f"{self.value:.3f} A"
        if self.sensor_type == "Energy":
            return f"{self.value:.2f} Wh"
        if self.sensor_type == "Fans":
            return f"{int(self.value)} RPM"
        return f"{self.value}"

    def short_label(self) -> str:
        labels = {
            "Average CPU": "CPU",
            "Hottest CPU": "Hot",
            "Average GPU": "GPU",
            "Hottest GPU": "GPU Hot",
            "CPU Power": "CPU",
            "GPU Power": "GPU",
            "RAM Power": "RAM",
            "Average System Total": "SYS",
        }
        return labels.get(self.name, self.name)

    def to_dict(self) -> Dict[str, object]:
        data = asdict(self)
        data["type"] = data.pop("sensor_type")
        data["isComputed"] = data.pop("is_computed")
        return data


class SensorCacheError(RuntimeError):
    pass


def _extract_json_blob(data: bytes, start: int) -> Optional[bytes]:
    open_brace = data.find(b"{", start)
    if open_brace == -1:
        return None

    depth = 0
    in_string = False
    escape = False

    for i in range(open_brace, len(data)):
        ch = data[i]
        if in_string:
            if escape:
                escape = False
            elif ch == 0x5C:
                escape = True
            elif ch == 0x22:
                in_string = False
            continue

        if ch == 0x22:
            in_string = True
        elif ch == 0x7B:
            depth += 1
        elif ch == 0x7D:
            depth -= 1
            if depth == 0:
                return data[open_brace : i + 1]

    return None


def _iter_payloads(db_path: Path) -> Iterator[Tuple[float, int, Dict[str, object]]]:
    if not db_path.exists():
        return

    files = sorted(
        [p for p in db_path.iterdir() if p.is_file() and p.suffix in {".log", ".ldb"}],
        key=lambda p: (p.stat().st_mtime, p.name),
    )

    for file in files:
        raw = file.read_bytes()
        offset = 0
        while True:
            idx = raw.find(MARKER, offset)
            if idx == -1:
                break

            blob = _extract_json_blob(raw, idx + len(MARKER))
            if blob is not None:
                try:
                    yield (file.stat().st_mtime, idx, json.loads(blob.decode("utf-8")))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
            offset = idx + len(MARKER)


def read_payload(db_path: Path = DEFAULT_DB) -> Dict[str, object]:
    latest: Optional[Tuple[float, int, Dict[str, object]]] = None

    for item in _iter_payloads(db_path):
        if latest is None or (item[0], item[1]) > (latest[0], latest[1]):
            latest = item

    if latest is None:
        raise SensorCacheError(f"No Sensors@SensorsReader payload found in {db_path}")

    return latest[2]


def read_sensors(db_path: Path = DEFAULT_DB) -> List[Sensor]:
    payload = read_payload(db_path)
    sensors: List[Sensor] = []
    for item in payload.get("sensors", []):
        if not isinstance(item, dict):
            continue
        inner = item.get("payload")
        if isinstance(inner, dict):
            sensors.append(Sensor.from_payload(inner))
    return sensors


def sensor_index(sensors: Iterable[Sensor]) -> Dict[str, Sensor]:
    index: Dict[str, Sensor] = {}
    for sensor in sensors:
        index[sensor.key] = sensor
        index[sensor.name] = sensor
    return index


def pick_sensors(sensors: Sequence[Sensor], keys: Optional[Sequence[str]]) -> List[Sensor]:
    if not keys:
        return list(sensors)

    index = sensor_index(sensors)
    return [index[key] for key in keys if key in index]


def default_summary_sensors(sensors: Sequence[Sensor]) -> List[Sensor]:
    preferred = [
        "Average CPU",
        "Hottest CPU",
        "Average GPU",
        "Hottest GPU",
        "CPU Power",
        "GPU Power",
        "RAM Power",
        "Average System Total",
        "Total System Consumption",
    ]
    index = sensor_index(sensors)
    result = [index[key] for key in preferred if key in index]

    if result:
        return result

    return [sensor for sensor in sensors if sensor.group != "Unknown"][:12]


def grouped_sensors(sensors: Sequence[Sensor], include_unknown: bool) -> Dict[str, List[Sensor]]:
    groups: Dict[str, List[Sensor]] = {}
    for sensor in sensors:
        if not include_unknown and sensor.group == "Unknown":
            continue
        groups.setdefault(sensor.group, []).append(sensor)

    for group in groups:
        groups[group].sort(key=lambda sensor: (sensor.sensor_type, sensor.name.lower()))

    return dict(sorted(groups.items(), key=lambda item: item[0].lower()))
