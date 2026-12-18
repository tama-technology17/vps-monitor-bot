"""Monitor suhu & kecepatan fan dari sensor hardware (psutil + fallback thermal_zone Linux)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import psutil


@dataclass(frozen=True)
class TempReading:
    chip: str
    label: str
    current_c: float


@dataclass(frozen=True)
class FanReading:
    chip: str
    label: str
    rpm: int


@dataclass(frozen=True)
class SensorInfo:
    temps: list[TempReading] = field(default_factory=list)
    fans: list[FanReading] = field(default_factory=list)


def _read_thermal_zones() -> list[TempReading]:
    readings: list[TempReading] = []
    base = Path("/sys/class/thermal")
    try:
        zones = sorted(base.glob("thermal_zone*"))
    except OSError:
        return readings
    for zone in zones:
        try:
            ztype = (zone / "type").read_text().strip() or zone.name
            raw = (zone / "temp").read_text().strip()
            value = float(raw)
        except (OSError, ValueError):
            continue
        if value > 1000:  # nilai dalam milidegree Celsius
            value /= 1000.0
        if -40.0 <= value <= 200.0:
            readings.append(TempReading(chip="thermal", label=ztype, current_c=value))
    return readings


def _collect_sensors_sync() -> SensorInfo:
    temps: list[TempReading] = []
    fans: list[FanReading] = []
    try:
        temp_map = psutil.sensors_temperatures() or {}
    except Exception:
        temp_map = {}
    for chip, entries in temp_map.items():
        for entry in entries:
            current = getattr(entry, "current", None)
            if current is None:
                continue
            label = getattr(entry, "label", "") or chip
            temps.append(TempReading(chip=str(chip), label=str(label), current_c=float(current)))
    if not temps:
        seen: set[tuple[str, float]] = set()
        for reading in _read_thermal_zones():
            key = (reading.label, reading.current_c)
            if key in seen:
                continue
            seen.add(key)
            temps.append(reading)
    try:
        fan_map = psutil.sensors_fans() or {}
    except Exception:
        fan_map = {}
    for chip, entries in fan_map.items():
        for entry in entries:
            current = getattr(entry, "current", None)
            if current is None:
                continue
            label = getattr(entry, "label", "") or chip
            fans.append(FanReading(chip=str(chip), label=str(label), rpm=int(current)))
    return SensorInfo(temps=temps, fans=fans)


async def collect_sensors() -> SensorInfo:
    """Baca sensor suhu & fan tanpa memblokir event loop."""
    return await asyncio.to_thread(_collect_sensors_sync)
