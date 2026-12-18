"""Test monitor sensor suhu & fan."""

from __future__ import annotations

from types import SimpleNamespace

from bot.monitors import sensors


def test_collect_sensors_reads_psutil(monkeypatch):
    monkeypatch.setattr(
        sensors.psutil,
        "sensors_temperatures",
        lambda: {
            "coretemp": [
                SimpleNamespace(label="Package id 0", current=61.0),
                SimpleNamespace(label="", current=55.5),
            ]
        },
    )
    monkeypatch.setattr(
        sensors.psutil,
        "sensors_fans",
        lambda: {"it87": [SimpleNamespace(label="fan1", current=1200)]},
    )
    monkeypatch.setattr(sensors, "_read_thermal_zones", lambda: [])
    info = sensors._collect_sensors_sync()
    assert [t.current_c for t in info.temps] == [61.0, 55.5]
    assert info.temps[0].label == "Package id 0"
    assert info.temps[1].label == "coretemp"
    assert len(info.fans) == 1
    assert (info.fans[0].label, info.fans[0].rpm) == ("fan1", 1200)


def test_collect_sensors_falls_back_to_thermal_zones_and_handles_errors(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("sensor tidak tersedia")

    monkeypatch.setattr(sensors.psutil, "sensors_temperatures", boom)
    monkeypatch.setattr(sensors.psutil, "sensors_fans", boom)
    monkeypatch.setattr(
        sensors,
        "_read_thermal_zones",
        lambda: [sensors.TempReading(chip="thermal", label="x86_pkg_temp", current_c=48.0)],
    )
    info = sensors._collect_sensors_sync()
    assert len(info.temps) == 1 and info.temps[0].label == "x86_pkg_temp"
    assert info.fans == []


def test_collect_sensors_empty(monkeypatch):
    monkeypatch.setattr(sensors.psutil, "sensors_temperatures", lambda: {})
    monkeypatch.setattr(sensors.psutil, "sensors_fans", lambda: {})
    monkeypatch.setattr(sensors, "_read_thermal_zones", lambda: [])
    info = sensors._collect_sensors_sync()
    assert info.temps == [] and info.fans == []
