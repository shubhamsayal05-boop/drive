"""Tests for vehicle registry and benchmark sessions."""
import json
import tempfile
from pathlib import Path
from unittest import mock

import pytest

from drivescope import vehicles as veh_reg
from drivescope import benchmark as bench


@pytest.fixture
def isolated_storage(tmp_path, monkeypatch):
    reg = tmp_path / "vehicles"
    ben = tmp_path / "benchmarks"
    cfg = tmp_path / "vehicle_config.json"
    monkeypatch.setattr(veh_reg, "REGISTRY_DIR", reg)
    monkeypatch.setattr(bench, "BENCHMARK_DIR", ben)
    monkeypatch.setattr(veh_reg.veh_cfg, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(veh_reg.veh_cfg, "CONFIG_PATH", cfg)
    return tmp_path


def test_create_vehicle(isolated_storage):
    v = veh_reg.create_vehicle("Test SUV", notes="unit test")
    assert v["id"]
    assert v["name"] == "Test SUV"
    loaded = veh_reg.get_vehicle(v["id"])
    assert loaded["name"] == "Test SUV"
    assert loaded["config"]["vehicle"]["name"] == "Test SUV"


def test_save_cdl(isolated_storage):
    v = veh_reg.create_vehicle("CDL Car")
    cdl_content = b"pedal = GasPedalPosition_W\nvehicle_speed = VehicleSpeedVSOSig\n"
    veh_reg.save_cdl(v["id"], cdl_content, "test.cdl")
    assert veh_reg.cdl_path(v["id"]).exists()


def test_benchmark_session_lifecycle(isolated_storage):
    s = bench.create_session("Q1 Study")
    assert s["status"] == "draft"
    assert s["id"].startswith("bench-")

    s = bench.add_vehicle_to_session(s["id"], name="Vehicle A")
    vid = s["vehicles"][0]["id"]
    assert len(s["vehicles"]) == 1

    # add a fake recording file
    rec_path = isolated_storage / "test.dat"
    rec_path.write_bytes(b"fake mdf placeholder")
    rec = bench.add_recording(s["id"], vid, "run001.dat", rec_path)
    assert rec["status"] == "pending"
    assert rec["filename"] == "run001.dat"

    s = bench.get_session(s["id"])
    assert s["progress"]["total"] == 1

    bench.delete_session(s["id"])
    with pytest.raises(KeyError):
        bench._load_manifest(s["id"])


def test_benchmark_requires_recordings(isolated_storage):
    s = bench.create_session("Empty")
    bench.add_vehicle_to_session(s["id"], name="V1")
    with pytest.raises(RuntimeError, match="No recordings"):
        bench.start_processing(s["id"])


def test_summarize_import():
    from drivescope.engine import summarize
    result = {
        "file": "test.dat",
        "duration": [0, 10],
        "n_events": 1,
        "by_type": {"kickdown_downshift": 1},
        "channels_resolved": {"pedal": "GasPedalPosition_W"},
        "channels_unresolved": [],
        "events": [{"type": "kickdown_downshift", "label": "KD", "verdict": "warn",
                    "metrics": {"tot_ms": 120, "exec_ms": 80}}],
    }
    s = summarize(result)
    assert s["n_events"] == 1
    assert s["verdict_counts"]["warn"] == 1
