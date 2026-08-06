#!/usr/bin/env python3
"""Tests for vehicle .cdl channel auto-assignment."""
import json
from pathlib import Path

from drivescope import cdl_loader
from drivescope.channel_map import ChannelMap

EXAMPLE = Path(__file__).parent / "drivescope" / "config" / "example_vehicle.cdl"


def test_parse_key_value_cdl():
    data = EXAMPLE.read_bytes()
    assignments = cdl_loader.parse_cdl_bytes(data, filename="example_vehicle.cdl")
    assert assignments["pedal"]["channel"] == "GasPedalPosition_W"
    assert assignments["vehicle_speed"]["channel"] == "VehicleSpeedVSOSig"
    assert assignments["ax_filt"]["channel"] == "Accel_Filt_X"
    assert assignments["selector"]["channel"] == "SelectorLever"
    assert len(assignments) >= 12


def test_parse_csv_cdl():
    text = "signal,channel,unit\npedal,MyPedal_X,%\nvehicle_speed,VSO,kph\nax_filt,AxFilt,g\n"
    a = cdl_loader.parse_cdl_text(text)
    assert a["pedal"]["channel"] == "MyPedal_X"
    assert a["vehicle_speed"]["channel"] == "VSO"
    assert a["ax_filt"]["unit_g"] is True


def test_parse_json_flat():
    text = json.dumps({
        "Accelerator pedal position": "OEM_APS",
        "Vehicle speed": "OEM_VSPEED",
        "engine_speed": "OEM_NE",
    })
    a = cdl_loader.parse_cdl_text(text)
    assert a["pedal"]["channel"] == "OEM_APS"
    assert a["vehicle_speed"]["channel"] == "OEM_VSPEED"
    assert a["engine_speed"]["channel"] == "OEM_NE"


def test_parse_xml_cdl():
    text = """<?xml version="1.0"?>
    <ChannelList>
      <Channel quantity="pedal" name="APS_1" unit="%"/>
      <Channel quantity="Vehicle speed" measurement="VS_CAN" unit="km/h"/>
    </ChannelList>"""
    a = cdl_loader.parse_cdl_text(text)
    assert a["pedal"]["channel"] == "APS_1"
    assert a["vehicle_speed"]["channel"] == "VS_CAN"


def test_fuzzy_match_against_mdf_names():
    avail = [
        r"ETK\GasPedalPosition_W",
        "GasPedalPosition_W",
        "VehicleSpeedVSOSig",
        "CAN1\\VehicleSpeedVSOSig",
        "EngineSpeed_W",
    ]
    assert cdl_loader.fuzzy_match_channel("GasPedalPosition_W", avail) == "GasPedalPosition_W"
    assert cdl_loader.fuzzy_match_channel("vehiclespeedvsosig", avail) == "VehicleSpeedVSOSig"
    assert cdl_loader.fuzzy_match_channel(r"Device\EngineSpeed_W", avail) == "EngineSpeed_W"


def test_channel_map_prefers_cdl_over_regex(tmp_path, monkeypatch):
    # OEM names that bundled regexes would miss / mis-order
    cdl = (
        "pedal = OEM_Weird_APS\n"
        "vehicle_speed = OEM_Weird_V\n"
        "ax_filt = OEM_Weird_AX\n"
        "engine_speed = OEM_Weird_NE\n"
        "gear_act = OEM_Weird_Gear\n"
    )
    channels_json, meta = cdl_loader.load_from_bytes(cdl.encode(), filename="oem.cdl")
    cfg_path = tmp_path / "active_channels.json"
    cfg_path.write_text(json.dumps(channels_json), encoding="utf-8")

    # also plant a tempting wrong pedal that regex might catch first without CDL
    available = [
        "GasPedalPosition_W",          # would match default regex
        "OEM_Weird_APS",
        "OEM_Weird_V",
        "OEM_Weird_AX",
        "OEM_Weird_NE",
        "OEM_Weird_Gear",
        "VehicleSpeedVSOSig",
    ]
    cmap = ChannelMap(cfg_path)
    cmap.resolve(available)
    assert cmap.resolved["pedal"] == "OEM_Weird_APS"
    assert cmap.match_source["pedal"] == "cdl"
    assert cmap.resolved["vehicle_speed"] == "OEM_Weird_V"
    assert cmap.resolved["ax_filt"] == "OEM_Weird_AX"


def test_save_and_status(tmp_path, monkeypatch):
    monkeypatch.setattr(cdl_loader, "USER_DIR", tmp_path)
    monkeypatch.setattr(cdl_loader, "ACTIVE_CHANNELS", tmp_path / "active_channels.json")
    monkeypatch.setattr(cdl_loader, "ACTIVE_CDL", tmp_path / "active.cdl")
    monkeypatch.setattr(cdl_loader, "ACTIVE_META", tmp_path / "active_cdl_meta.json")
    cdl_loader._loaded_meta = None
    cdl_loader._loaded_path = None

    data = EXAMPLE.read_bytes()
    channels_json, meta = cdl_loader.load_from_bytes(data, filename="example_vehicle.cdl")
    cdl_loader.save_active(channels_json, raw=data, meta=meta)
    st = cdl_loader.status()
    assert st["bundled"] is False
    assert st["n_assigned"] >= 12
    assert "pedal" in st["assignments"]

    cdl_loader.clear_active()
    st2 = cdl_loader.status()
    assert st2["bundled"] is True


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
