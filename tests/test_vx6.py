"""Unit tests for Fantech Phantom II VX6 Linux software."""

import os
import unittest

from vx6_control.config_model import VX6Config
from vx6_control.hid_protocol import DPI_STEPS, REPORT_ID, VX6Device, find_vx6_devices


class TestVX6ProtocolAndConfig(unittest.TestCase):
    def test_dpi_steps_count_and_bounds(self):
        self.assertEqual(len(DPI_STEPS), 23)
        self.assertEqual(DPI_STEPS[0], (0x01, 200))
        self.assertEqual(DPI_STEPS[-1], (0x18, 12800))

    def test_config_roundtrip_json(self):
        cfg = VX6Config.default()
        cfg.current_profile = 2
        cfg.active_dpi_stage = 4
        cfg.led.mode = 15
        cfg.fire_speed_ms = 120
        raw = cfg.to_json()
        restored = VX6Config.from_json(raw)
        self.assertEqual(restored.current_profile, 2)
        self.assertEqual(restored.active_dpi_stage, 4)
        self.assertEqual(restored.led.mode, 15)
        self.assertEqual(restored.fire_speed_ms, 120)
        self.assertEqual(len(restored.profiles), 4)
        self.assertEqual(len(restored.dpi_stages), 6)

    def test_hid_packet_encoding(self):
        sent = []

        class MockDev(VX6Device):
            def set_feature(self, report: bytes) -> None:
                sent.append(report)

        dev = MockDev(pid=0x1040)
        dev.set_dpi_live(profile_idx=1, active_stage=3, enable_mask=0x1F)
        self.assertEqual(sent[-1], bytes([REPORT_ID, 0x61, 0x03, 0x43, 0x1F, 0x00, 0x00, 0x00]))

        dev.set_led_live(led_type=7, brightness=4, speed=3, direction=1, symmetry=1, overwrite=0, cycle_color_mask=0x7F)
        self.assertEqual(sent[-1], bytes([REPORT_ID, 0x13, 0xFF, 0xF3, 0xC0, 0x04, 0x00, 0x02]))

        dev.set_led_color_live(slot_idx=2, r4=15, g4=8, b4=1)
        self.assertEqual(sent[-1], bytes([REPORT_ID, 0x14, 0x48, 0xF1, 0x00, 0x00, 0x00, 0x00]))

    def test_import_windows_ini_if_present(self):
        ini_path = "/tmp/vx6_extracted/skins/config/config.ini"
        if os.path.exists(ini_path):
            cfg = VX6Config.import_ini(ini_path)
            self.assertEqual(cfg.profiles[0].name, "Office")
            self.assertEqual(cfg.profiles[1].name, "Game I")
            self.assertEqual(cfg.dpi_stages[0].dpi, 400)
            self.assertEqual(cfg.led.mode, 7)

    def test_device_discovery_runs(self):
        devs = find_vx6_devices()
        self.assertIsInstance(devs, list)


if __name__ == "__main__":
    unittest.main()
