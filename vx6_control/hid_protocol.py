"""USB HID Feature Report & Flash EEPROM protocol for Fantech Phantom II VX6.

Reverse-engineered from Gaming Mouse 3.0.exe (VID 0x30FA, PID 0x1040 / 0x1201).
Uses Linux /dev/hidraw* ioctls (HIDIOCSFEATURE / HIDIOCGFEATURE) with zero
external dependencies.
"""

from __future__ import annotations

import fcntl
import glob
import os
import time
from dataclasses import dataclass
from typing import Optional

VENDOR_ID = 0x30FA
PRODUCT_IDS = (0x1040, 0x1201)
REPORT_ID = 0x07
REPORT_LEN = 8

# Linux <linux/hidraw.h> ioctls: _IOC(_IOC_READ|_IOC_WRITE, 'H', nr, size)
def _hidiocsfeature(length: int) -> int:
    return 0xC0004806 | (length << 16)


def _hidiocgfeature(length: int) -> int:
    return 0xC0004807 | (length << 16)


# 23 hardware DPI steps reverse-engineered from Gaming Mouse 3.0.exe (0x662060 & 0x419327)
DPI_STEPS: list[tuple[int, int]] = [
    (0x01, 200),
    (0x02, 400),
    (0x03, 600),
    (0x04, 800),
    (0x05, 1000),
    (0x06, 1200),
    (0x07, 1400),
    (0x08, 1600),
    (0x09, 1800),
    (0x0A, 2000),
    (0x0C, 2400),
    (0x0D, 3200),
    (0x0E, 4000),
    (0x0F, 4800),
    (0x10, 5600),
    (0x11, 6400),
    (0x12, 7200),
    (0x13, 8000),
    (0x14, 8800),
    (0x15, 9600),
    (0x16, 10400),
    (0x17, 11200),
    (0x18, 12800),
]

# HID Consumer / Media usage IDs from 0x427180
MEDIA_USAGE_IDS: dict[str, int] = {
    "Browser": 0x0223,
    "Player": 0x0183,
    "Mail": 0x018A,
    "Vol+": 0x00E9,
    "Vol-": 0x00EA,
    "Previous Track": 0x00B6,
    "Next Track": 0x00B5,
    "Mute": 0x00E2,
    "Play/Pause": 0x00CD,
    "Calculator": 0x0192,
    "Stop": 0x00B7,
}


@dataclass
class HidDeviceInfo:
    hidraw_path: str
    sysfs_path: str
    vid: int
    pid: int
    name: str
    accessible: bool
    has_vendor_feature: bool


def find_vx6_devices() -> list[HidDeviceInfo]:
    """Scan /sys/class/hidraw for Fantech Phantom II VX6 interfaces."""
    results: list[HidDeviceInfo] = []
    for sys_dir in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent_path = os.path.join(sys_dir, "device", "uevent")
        if not os.path.exists(uevent_path):
            continue
        vid = pid = 0
        name = "Unknown"
        try:
            with open(uevent_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith("HID_ID="):
                        parts = line.strip().split("=", 1)[1].split(":")
                        if len(parts) == 3:
                            vid = int(parts[1], 16)
                            pid = int(parts[2], 16)
                    elif line.startswith("HID_NAME="):
                        name = line.strip().split("=", 1)[1]
        except OSError:
            continue

        if vid != VENDOR_ID or pid not in PRODUCT_IDS:
            continue

        rdesc_path = os.path.join(sys_dir, "device", "report_descriptor")
        has_vendor = False
        try:
            with open(rdesc_path, "rb") as f:
                rdesc = f.read()
            # Usage Page 0xFF01 (06 01 ff) and Report ID 0x07 (85 07)
            has_vendor = b"\x06\x01\xff" in rdesc and b"\x85\x07" in rdesc
        except OSError:
            pass

        dev_path = os.path.join("/dev", os.path.basename(sys_dir))
        accessible = os.access(dev_path, os.R_OK | os.W_OK)
        results.append(
            HidDeviceInfo(
                hidraw_path=dev_path,
                sysfs_path=sys_dir,
                vid=vid,
                pid=pid,
                name=name,
                accessible=accessible,
                has_vendor_feature=has_vendor,
            )
        )
    return results


class VX6Device:
    """Low-level USB HID Feature Report interface for Fantech Phantom II VX6."""

    def __init__(self, dev_path: Optional[str] = None, pid: int = 0x1040):
        self.dev_path = dev_path
        self.pid = pid
        self._fd: Optional[int] = None

    @property
    def connected(self) -> bool:
        return self._fd is not None

    def open(self) -> tuple[bool, str]:
        if self._fd is not None:
            return True, f"Connected ({self.dev_path})"
        devices = find_vx6_devices()
        if not devices:
            return False, "Fantech Phantom II VX6 not detected on USB."
        target = next((d for d in devices if d.has_vendor_feature), devices[0])
        self.dev_path = target.hidraw_path
        self.pid = target.pid
        if not target.accessible:
            return (
                False,
                f"Permission denied on {target.hidraw_path}. Install 99-fantech-vx6.rules to /etc/udev/rules.d/.",
            )
        try:
            self._fd = os.open(target.hidraw_path, os.O_RDWR)
            return True, f"Connected: {target.name} ({target.vid:04X}:{target.pid:04X} on {target.hidraw_path})"
        except OSError as exc:
            self._fd = None
            return False, f"Failed to open {target.hidraw_path}: {exc}"

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def set_feature(self, report: bytes) -> None:
        if len(report) != REPORT_LEN:
            raise ValueError(f"Expected {REPORT_LEN}-byte report, got {len(report)}")
        if self._fd is None:
            raise RuntimeError("Device is not open")
        buf = bytearray(report)
        fcntl.ioctl(self._fd, _hidiocsfeature(REPORT_LEN), buf)

    def get_feature(self, report_id: int = REPORT_ID) -> bytes:
        if self._fd is None:
            raise RuntimeError("Device is not open")
        buf = bytearray(REPORT_LEN)
        buf[0] = report_id
        fcntl.ioctl(self._fd, _hidiocgfeature(REPORT_LEN), buf)
        return bytes(buf)

    def _send_cmd18(
        self,
        b2: int,
        b3: int,
        addr: int,
        b6: int,
        b7: int,
    ) -> None:
        pkt = bytes([
            REPORT_ID,
            0x18,
            b2 & 0xFF,
            b3 & 0xFF,
            addr & 0xFF,
            (addr >> 8) & 0xFF,
            b6 & 0xFF,
            b7 & 0xFF,
        ])
        self.set_feature(pkt)

    def write_flash_block(self, addr: int, data: bytes) -> None:
        """Write up to 8 bytes to onboard flash at `addr` (cmd 0x18 protocol)."""
        length = len(data)
        if length == 0:
            return
        last = length - 1
        for i, byte in enumerate(data):
            self._send_cmd18(0x03, i, addr, byte, last)
        time.sleep(0.004)
        self._send_cmd18(0x09, 0x00, addr, 0x00, last)
        time.sleep(0.002)
        self._send_cmd18(0x00, 0x00, addr, 0x00, 0x00)

    def read_flash_block(self, addr: int, length: int = 8) -> bytes:
        """Read `length` bytes from onboard flash at `addr` (cmd 0x18 protocol)."""
        out = bytearray()
        last = length - 1
        for i in range(length):
            self._send_cmd18(0x04, i, addr, 0x00, last)
            time.sleep(0.002)
            resp = self.get_feature(REPORT_ID)
            out.append(resp[6] if i == 0 else resp[6])
        return bytes(out)

    def reset_flash_controller(self) -> None:
        """Reset/erase command (0x413cc0)."""
        self._send_cmd18(0x10, 0, 0, 0, 0)
        time.sleep(0.005)
        self._send_cmd18(0x00, 0, 0, 0, 0)

    def commit_apply(self) -> None:
        """Send 0x07 0x20 apply/commit report (0x43fcc0)."""
        self.reset_flash_controller()
        self.set_feature(bytes([REPORT_ID, 0x20, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00]))

    def set_dpi_live(self, profile_idx: int, active_stage: int, enable_mask: int) -> None:
        """Live DPI stage & mask update (0x4147a6: cmd 0x21 + (profile << 6))."""
        cmd = (0x21 + ((profile_idx & 0x03) << 6)) & 0xFF
        pkt = bytes([
            REPORT_ID,
            cmd,
            active_stage & 0xFF,
            (active_stage + 0x40) & 0xFF,
            enable_mask & 0x3F,
            0x00,
            0x00,
            0x00,
        ])
        self.set_feature(pkt)
        time.sleep(0.002)

    def set_led_live(
        self,
        led_type: int,
        brightness: int,
        speed: int,
        direction: int = 0,
        symmetry: int = 0,
        overwrite: int = 0,
        cycle_color_mask: int = 0x7F,
    ) -> None:
        """Live LED mode/brightness/speed update (0x429d60 / 0x47ecd0: cmd 0x13)."""
        b2 = 0x80 | (cycle_color_mask & 0x7F)
        b3 = 0x80 | ((led_type & 0x07) << 4) | (speed & 0x07)
        b4 = ((symmetry & 0x01) << 7) | ((direction & 0x01) << 6) | ((overwrite & 0x03) << 4)
        b5 = brightness & 0x07
        b6 = ((led_type >> 3) & 0x01) << 7
        pkt = bytes([REPORT_ID, 0x13, b2, b3, b4, b5, b6, 0x02])
        self.set_feature(pkt)

    def set_led_color_live(self, slot_idx: int, r4: int, g4: int, b4: int) -> None:
        """Live 4-bit RGB color update (0x42a320: cmd 0x14)."""
        b2 = ((slot_idx & 0x07) << 5) | (g4 & 0x0F)
        b3 = ((r4 & 0x0F) << 4) | (b4 & 0x0F)
        pkt = bytes([REPORT_ID, 0x14, b2, b3, 0x00, 0x00, 0x00, 0x00])
        self.set_feature(pkt)

    def get_current_dpi_stage(self) -> Optional[int]:
        """Read live active DPI stage (0..3) from mouse via HidD_GetFeature(0x07) (0x446dae)."""
        try:
            resp = self.get_feature(REPORT_ID)
            return (resp[6] >> 2) & 0x03
        except Exception:
            return None

    def apply_led_only(self, cfg: "VX6Config") -> None:
        """Update LED mode, brightness, speed, and colors without changing DPI."""
        led = cfg.led
        en_mask = sum((1 << i) for i, s in enumerate(cfg.dpi_stages[:6]) if s.enabled)
        dpi_stage = self.get_current_dpi_stage()
        if dpi_stage is None:
            dpi_stage = cfg.active_dpi_stage
        led_blk = bytes([
            0x00,
            en_mask & 0x3F,
            0x00,
            0x00,
            0x80 | ((led.mode & 0x07) << 4) | (((led.mode >> 3) & 0x01) << 3) | (led.speed & 0x07),
            led.cycle_color_mask & 0x7F,
            0x07,
            (dpi_stage & 0x03) << 2,
        ])
        self.write_flash_block(0x18, led_blk)
        for idx, col in enumerate(led.user_colors[:7]):
            self.set_led_color_live(idx, col[0], col[1], col[2])
        self.set_led_live(
            led.mode,
            led.brightness,
            led.speed,
            led.direction,
            1 if led.symmetry else 0,
            1 if led.overwrite else 0,
            led.cycle_color_mask,
        )
        self.commit_apply()
        self.set_dpi_live(cfg.current_profile, dpi_stage, en_mask)

    def apply_full_config(self, cfg: "VX6Config", preserve_dpi: bool = False) -> None:
        """Write complete configuration (profiles, buttons, DPI, LED, macros) to mouse flash."""
        from .config_model import K_MAP_SLOTS, action_to_hw_code

        active_dpi = cfg.active_dpi_stage
        if preserve_dpi:
            cur = self.get_current_dpi_stage()
            if cur is not None:
                active_dpi = cur

        # Block 0x00 / 0x01: header + active profile
        if self.pid == 0x1040:
            self.write_flash_block(0x01, bytes([(cfg.current_profile & 0x03) << 5]))
        else:
            hdr = bytes([
                0x5A,
                (cfg.current_profile & 0x03) << 5,
                0xA5,
                self.pid & 0xFF,
                (self.pid >> 8) & 0xFF,
                VENDOR_ID & 0xFF,
                (VENDOR_ID >> 8) & 0xFF,
                0x00,
            ])
            self.write_flash_block(0x00, hdr)

        # Helper to encode a profile's 9 buttons into hardware slots 0..10
        def encode_profile_slots(prof) -> list[int]:
            slots = [0] * 11
            for btn_idx, btn in enumerate(prof.buttons[:9]):
                hw_slot = K_MAP_SLOTS[btn_idx]
                hw_code = action_to_hw_code(btn.action_id)
                slots[hw_slot] = (
                    ((btn.react_type & 0x03) << 6)
                    | ((1 if btn.react_en else 0) << 5)
                    | (hw_code & 0x1F)
                )
            return slots

        # Block 0x08: Profile 0 hardware slots 0..7
        p0_slots = encode_profile_slots(cfg.profiles[0])
        self.write_flash_block(0x08, bytes(p0_slots[:8]))

        # Block 0x10: DPI stages & values (8 bytes)
        dpi_regs = [stage.hw_reg for stage in cfg.dpi_stages[:6]]
        hi_bits = (
            ((dpi_regs[0] >> 4) & 1)
            | (((dpi_regs[1] >> 4) & 1) << 1)
            | (((dpi_regs[2] >> 4) & 1) << 2)
            | (((dpi_regs[3] >> 4) & 1) << 3)
            | (((dpi_regs[4] >> 4) & 1) << 4)
            | (((dpi_regs[5] >> 4) & 1) << 5)
        )
        dpi_blk = bytes([
            0x00,
            0x00,
            0x00,
            hi_bits,
            0x08,
            ((dpi_regs[0] & 0x0F) << 4) | (dpi_regs[1] & 0x0F),
            ((dpi_regs[2] & 0x0F) << 4) | (dpi_regs[3] & 0x0F),
            ((dpi_regs[4] & 0x0F) << 4) | (dpi_regs[5] & 0x0F),
        ])
        self.write_flash_block(0x10, dpi_blk)

        # Block 0x18: LED mode, speed, cycle color mask, active DPI stage (0x41bac9..0x41bb70)
        led = cfg.led
        en_mask = sum((1 << i) for i, s in enumerate(cfg.dpi_stages[:6]) if s.enabled)
        led_blk = bytes([
            0x00,
            en_mask & 0x3F,
            0x00,
            0x00,
            0x80 | ((led.mode & 0x07) << 4) | (((led.mode >> 3) & 0x01) << 3) | (led.speed & 0x07),
            led.cycle_color_mask & 0x7F,
            0x07,
            (active_dpi & 0x03) << 2,
        ])
        self.write_flash_block(0x18, led_blk)

        # Blocks 0x20 & 0x28: DPI RGB colors (6 stages)
        for blk_addr, pair in [(0x20, (0, 1)), (0x28, (3, 4))]:
            s0 = cfg.dpi_stages[pair[0]]
            s1 = cfg.dpi_stages[pair[1]]
            s2 = cfg.dpi_stages[pair[1] + 1]
            c_blk = bytes([
                0x00, 0x00, 0x00, 0x00, 0x00,
                ((s0.r4 & 0x0F) << 4) | (s0.g4 & 0x0F),
                ((s1.r4 & 0x0F) << 4) | (s1.g4 & 0x0F),
                ((s2.r4 & 0x0F) << 4) | (s2.g4 & 0x0F),
            ])
            self.write_flash_block(blk_addr, c_blk)

        # Block 0x30: Profile 0 slots 8..10
        self.write_flash_block(0x30, bytes([p0_slots[8], p0_slots[9], p0_slots[10], 0, 0, 0, 0, 0]))

        # Profiles 1..3 at 0x38/0x40, 0x48/0x50, 0x58/0x60
        for p_idx, base_addr in [(1, 0x38), (2, 0x48), (3, 0x58)]:
            pslots = encode_profile_slots(cfg.profiles[p_idx])
            self.write_flash_block(base_addr, bytes(pslots[:8]))
            self.write_flash_block(base_addr + 8, bytes([pslots[8], pslots[9], pslots[10], 0, 0, 0, 0, 0]))

        # Live apply DPI & LED
        for idx, col in enumerate(led.user_colors[:7]):
            self.set_led_color_live(idx, col[0], col[1], col[2])

        self.set_led_live(
            led.mode,
            led.brightness,
            led.speed,
            led.direction,
            1 if led.symmetry else 0,
            1 if led.overwrite else 0,
            led.cycle_color_mask,
        )
        self.commit_apply()
        self.set_dpi_live(cfg.current_profile, active_dpi, en_mask)
