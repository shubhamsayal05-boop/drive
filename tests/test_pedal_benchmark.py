"""Tests for PedalBenchmark metric computation."""
import json
import numpy as np
import pytest

from drivescope.pedal_benchmark.compute import (
    load_catalog,
    list_metrics,
    _find_tip_ins,
    _time_to_distance,
    _bin_curve,
)


def test_catalog_loads():
    cat = load_catalog()
    assert "categories" in cat
    metrics = list_metrics()
    assert len(metrics) >= 40
    ids = {m["id"] for m in metrics}
    assert "time_to_5_yards" in ids
    assert "peak_acceleration" in ids
    assert "accel_gear_1" in ids
    assert "stumble_metric" in ids


def test_find_tip_ins():
    grid = np.arange(0, 10, 0.02)
    ped = np.zeros_like(grid)
    ped[100:200] = 20
    ped[400:500] = 50
    events = _find_tip_ins(ped, grid)
    assert len(events) >= 1


def test_time_to_distance():
    grid = np.arange(0, 5, 0.02)
    veh = np.linspace(0, 50, len(grid))  # kph ramp
    t = _time_to_distance(veh, grid, 0, 5)  # 5 yards
    assert t is not None
    assert t > 0


def test_bin_curve():
    events = [
        {"pedal": 20, "metrics": {"peak_acceleration": 0.3}},
        {"pedal": 22, "metrics": {"peak_acceleration": 0.35}},
        {"pedal": 50, "metrics": {"peak_acceleration": 0.5}},
    ]
    curves = _bin_curve(events)
    assert "peak_acceleration" in curves
    assert len(curves["peak_acceleration"]["pedal"]) >= 2
