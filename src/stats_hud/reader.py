from __future__ import annotations

import json
import socket
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence


DEFAULT_SOCKET = Path.home() / "Library/Application Support/Stats/stats.sock"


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
            "Average System Total": "SYS",
            "Hottest CPU": "Hot",
            "Average GPU": "GPU",
            "CPU Power": "CPU",
            "GPU Power": "GPU",
            "RAM Power": "RAM",
        }
        return labels.get(self.name, self.name)

    def to_dict(self) -> Dict[str, object]:
        data = asdict(self)
        data["type"] = data.pop("sensor_type")
        data["isComputed"] = data.pop("is_computed")
        return data


class SensorSourceError(RuntimeError):
    pass


def _sensor_items(payload: Dict[str, object]) -> List[object]:
    sensors = payload.get("sensors")
    if isinstance(sensors, list):
        return sensors

    modules = payload.get("modules")
    if not isinstance(modules, dict):
        return []

    sensors_module = modules.get("Sensors")
    if not isinstance(sensors_module, dict):
        return []

    reader = sensors_module.get("SensorsReader")
    if not isinstance(reader, dict):
        return []

    sensors = reader.get("sensors")
    if isinstance(sensors, list):
        return sensors

    return []


def read_payload(socket_path: Path = DEFAULT_SOCKET, timeout: float = 10.0) -> Dict[str, object]:
    path = socket_path.expanduser()
    if not path.exists():
        raise SensorSourceError(f"Stats socket not found at {path}")

    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)

    try:
        client.connect(str(path))

        payload = b""
        while b"\n" not in payload:
            chunk = client.recv(65536)
            if not chunk:
                break
            payload += chunk
    except (OSError, TimeoutError) as exc:
        raise SensorSourceError(f"Failed to read Stats socket at {path}: {exc}") from exc
    finally:
        client.close()

    if not payload:
        raise SensorSourceError(f"Stats socket at {path} returned no data")

    frame = payload.split(b"\n", 1)[0]
    try:
        return json.loads(frame.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SensorSourceError(f"Invalid JSON frame from Stats socket at {path}: {exc}") from exc


def sensors_from_payload(payload: Dict[str, object]) -> List[Sensor]:
    sensors: List[Sensor] = []
    for item in _sensor_items(payload):
        if not isinstance(item, dict):
            continue
        inner = item.get("payload")
        if isinstance(inner, dict):
            sensors.append(Sensor.from_payload(inner))
    return sensors


def read_sensors(socket_path: Path = DEFAULT_SOCKET, timeout: float = 10.0) -> List[Sensor]:
    payload = read_payload(socket_path, timeout=timeout)
    return sensors_from_payload(payload)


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


def default_line_sensors(sensors: Sequence[Sensor]) -> List[Sensor]:
    preferred = [
        "Average CPU",
        "Average System Total",
    ]
    index = sensor_index(sensors)
    result = [index[key] for key in preferred if key in index]

    if result:
        return result

    return [sensor for sensor in sensors if sensor.group != "Unknown"][:8]
