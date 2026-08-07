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


def test_turbo_slope_analysis():
    from drivescope.pedal_benchmark.compute import _turbo_slope_analysis
    grid = np.arange(0, 5, 0.02)
    # ramp then peak
    ax_g = np.clip((grid - 1.0) * 0.3, 0, 0.5)
    ax_g[grid < 1.0] = 0
    i0 = int(np.argmin(np.abs(grid - 1.0)))
    na, boost, delay = _turbo_slope_analysis(ax_g, grid, i0)
    assert na is not None
    assert na > 0


def test_accel_dip_metrics():
    from drivescope.pedal_benchmark.compute import _accel_dip_metrics
    grid = np.arange(0, 4, 0.02)
    ax_g = np.zeros_like(grid)
    # rise to peak, dip, then recover
    ax_g[10:40] = np.linspace(0, 0.5, 30)
    ax_g[40:55] = np.linspace(0.5, 0.25, 15)
    ax_g[55:80] = 0.48
    dip_area, g_dip = _accel_dip_metrics(ax_g, grid, 10)
    assert g_dip is not None
    assert g_dip > 0.1
    assert dip_area is not None
    assert dip_area > 0


def test_catalog_has_new_metrics():
    metrics = list_metrics()
    ids = {m["id"] for m in metrics}
    assert "accel_dip_area" in ids
    assert "accel_g_dip" in ids
    assert "stabilization_point_value" in ids
    assert "boost_delay" in ids
    assert len(metrics) >= 52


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
