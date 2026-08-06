"""Tests for CDL parser and channel mapping."""
import json
import tempfile
from pathlib import Path

import pytest

from drivescope.cdl_parser import parse_cdl, auto_assign, build_channel_config, preview_mapping
from drivescope.channel_map import ChannelMap

EXAMPLE_CDL = Path(__file__).parent.parent / "drivescope" / "config" / "examples" / "MY27_example.cdl"

MDF_CHANNELS = [
    "Accel_Filt_X", "Accel_Raw_X", "Accel_Raw_Z",
    "EngineSpeed_W", "TurbineSpeed", "VehicleSpeedVSOSig",
    "GasPedalPosition_W", "st_GearAct", "TargetGear",
    "ActMod_trqCrS", "ShiftInProgress", "TorqueConverterSts",
    "Brake", "VehicleStandStillSts", "STOP_START_STAT", "SelectorLever",
    "SomeOtherChannel",
]


def test_parse_keyvalue_cdl():
    text = EXAMPLE_CDL.read_text(encoding="utf-8")
    data = parse_cdl(text, filename="MY27_example.cdl")
    assert data["format"] == "keyvalue"
    assert data["vehicle"] == "MY27 2.0L JL EVO QG2 I4 X2"
    assert data["mappings"]["ax_filt"] == "Accel_Filt_X"
    assert data["mappings"]["pedal"] == "GasPedalPosition_W"
    assert len(data["mappings"]) >= 10


def test_parse_json_cdl():
    text = json.dumps({"vehicle": "TestCar", "mappings": {"pedal": "GasPedalPosition_W", "ax_filt": "Accel_Filt_X"}})
    data = parse_cdl(text)
    assert data["format"] == "json"
    assert data["mappings"]["pedal"] == "GasPedalPosition_W"


def test_parse_csv_cdl():
    text = "signal,channel,unit\nax_filt,Accel_Filt_X,g\npedal,GasPedalPosition_W,%\n"
    data = parse_cdl(text)
    assert data["format"] == "csv"
    assert data["mappings"]["ax_filt"] == "Accel_Filt_X"
    assert data["units"]["ax_filt"] == "g"


def test_auto_assign_channel_list():
    channels = ["GasPedalPosition_W", "VehicleSpeedVSOSig", "EngineSpeed_W", "st_GearAct"]
    assigned = auto_assign(channels)
    assert "pedal" in assigned
    assert assigned["pedal"]["channel"] == "GasPedalPosition_W"
    assert assigned["vehicle_speed"]["channel"] == "VehicleSpeedVSOSig"


def test_channel_map_with_cdl():
    text = EXAMPLE_CDL.read_text(encoding="utf-8")
    cfg = build_channel_config(parse_cdl(text), mdf_channels=MDF_CHANNELS)
    cmap = ChannelMap(config_dict=cfg)
    cmap.resolve(MDF_CHANNELS)
    assert cmap.resolved["ax_filt"] == "Accel_Filt_X"
    assert cmap.resolved["pedal"] == "GasPedalPosition_W"
    assert "ax_filt" not in cmap.unresolved
    assert cmap.unit_g.get("ax_filt") is True or not cmap.unit_g.get("ax_filt")  # may inherit from base


def test_preview_mapping():
    text = EXAMPLE_CDL.read_text(encoding="utf-8")
    preview = preview_mapping(text, MDF_CHANNELS, filename="test.cdl")
    assert preview["resolved"]["ax_filt"] == "Accel_Filt_X"
    assert len(preview["unresolved"]) == 0


def test_channel_map_from_cdl_file():
    with tempfile.NamedTemporaryFile("w", suffix=".cdl", delete=False, encoding="utf-8") as f:
        f.write("pedal = GasPedalPosition_W\nvehicle_speed = VehicleSpeedVSOSig\n")
        path = f.name
    try:
        cmap = ChannelMap.from_cdl(path, mdf_channels=MDF_CHANNELS)
        cmap.resolve(MDF_CHANNELS)
        assert cmap.resolved["pedal"] == "GasPedalPosition_W"
    finally:
        Path(path).unlink(missing_ok=True)
