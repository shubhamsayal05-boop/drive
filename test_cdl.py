"""Tests for CDL parser and channel map integration."""
import json
import tempfile
import unittest
from pathlib import Path

from drivescope.cdl_parser import parse_cdl, auto_assign, summarize, CANONICAL_SIGNALS
from drivescope.channel_map import ChannelMap


SAMPLE_CHANNELS = [
    "Accel_Filt_X", "Accel_Raw_X", "EngineSpeed_W", "VehicleSpeedVSOSig",
    "GasPedalPosition_W", "st_GearAct", "TargetGear", "Brake",
]


class TestCdlParser(unittest.TestCase):
    def test_keyvalue_format(self):
        text = "ax_filt = Accel_Filt_X\nengine_speed=EngineSpeed_W\n"
        m = parse_cdl(text)
        self.assertEqual(m["ax_filt"], "Accel_Filt_X")
        self.assertEqual(m["engine_speed"], "EngineSpeed_W")

    def test_json_assignments(self):
        text = json.dumps({"assignments": {"pedal": "GasPedalPosition_W", "brake": "Brake"}})
        m = parse_cdl(text)
        self.assertEqual(m["pedal"], "GasPedalPosition_W")
        self.assertEqual(m["brake"], "Brake")

    def test_csv_with_roles(self):
        text = "role,channel,unit\nax_filt,Accel_Filt_X,g\npedal,GasPedalPosition_W,%\n"
        m = parse_cdl(text)
        self.assertEqual(m["ax_filt"], "Accel_Filt_X")
        self.assertEqual(m["pedal"], "GasPedalPosition_W")

    def test_plain_channel_list_auto_assign(self):
        text = "\n".join(SAMPLE_CHANNELS)
        m = parse_cdl(text)
        self.assertIn("ax_filt", m)
        self.assertIn("engine_speed", m)
        self.assertIn("pedal", m)

    def test_auto_assign_heuristics(self):
        m = auto_assign(SAMPLE_CHANNELS)
        self.assertEqual(m.get("ax_filt"), "Accel_Filt_X")
        self.assertEqual(m.get("engine_speed"), "EngineSpeed_W")

    def test_summarize(self):
        s = summarize({"ax_filt": "Accel_Filt_X"})
        self.assertEqual(s["n_assigned"], 1)
        self.assertIn("ax_raw", s["missing"])

    def test_example_cdl_file(self):
        path = Path(__file__).parent / "drivescope" / "config" / "examples" / "vehicle_example.cdl"
        m = parse_cdl(path.read_text())
        self.assertGreaterEqual(len(m), 10)
        self.assertEqual(m["ax_filt"], "Accel_Filt_X")


class TestChannelMapCdl(unittest.TestCase):
    def test_cdl_overrides_regex(self):
        cmap = ChannelMap(cdl_assignments={"pedal": "MyCustomPedalSignal"})
        cmap.resolve(["MyCustomPedalSignal", "GasPedalPosition_W"])
        self.assertEqual(cmap.resolved["pedal"], "MyCustomPedalSignal")
        self.assertIn("pedal", cmap.cdl_used)

    def test_cdl_plus_regex_fallback(self):
        cmap = ChannelMap(cdl_assignments={"ax_filt": "Accel_Filt_X"})
        cmap.resolve(SAMPLE_CHANNELS)
        self.assertEqual(cmap.resolved["ax_filt"], "Accel_Filt_X")
        self.assertIn("engine_speed", cmap.resolved)  # regex fallback


if __name__ == "__main__":
    unittest.main()
