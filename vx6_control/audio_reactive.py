"""PipeWire-based Music-Lighting (audio reactive LED) engine for Linux."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import threading
import time
from typing import Callable, Optional

from .hid_protocol import VX6Device


def _default_sink_monitor() -> Optional[str]:
    """Return the PipeWire/PulseAudio monitor source name for system audio."""
    if not shutil.which("pactl"):
        return None
    try:
        sink = subprocess.check_output(["pactl", "get-default-sink"], text=True, timeout=2).strip()
        if sink:
            return f"{sink}.monitor"
    except Exception:
        pass
    return None


class AudioReactiveEngine:
    """Streams live audio energy from PipeWire to the VX6 LEDs."""

    def __init__(
        self,
        device: VX6Device,
        on_level: Optional[Callable[[float], None]] = None,
    ):
        self.device = device
        self.on_level = on_level
        self.mode = 2  # 0=Wave, 1=Flicker, 2=Starlight
        self.source = "speaker"  # "speaker" or "mic"
        self.brightness = 4
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, mode: int = 2, source: str = "speaker", brightness: int = 4) -> tuple[bool, str]:
        if self.running:
            self.stop()
        if not shutil.which("pw-record"):
            return False, "pw-record (PipeWire) not found in PATH."
        self.mode = mode
        self.source = source
        self.brightness = max(1, min(4, brightness))
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True, "Music-Lighting started."

    def stop(self) -> None:
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except OSError:
                pass
            self._proc = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _run(self) -> None:
        cmd = ["pw-record", "--format", "s16", "--rate", "16000", "--channels", "1"]
        if self.source == "speaker":
            mon = _default_sink_monitor()
            if mon:
                cmd.extend(["--target", mon])
        cmd.append("-")

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return

        assert self._proc.stdout is not None
        chunk_bytes = 1600  # 50ms @ 16kHz 16-bit mono (~20 Hz)
        hue_step = 0.0
        try:
            while not self._stop.is_set():
                data = self._proc.stdout.read(chunk_bytes)
                if not data or len(data) < 4:
                    break
                count = len(data) // 2
                samples = struct.unpack(f"<{count}h", data[: count * 2])
                rms = math.sqrt(sum(s * s for s in samples) / count) / 32768.0
                level = min(1.0, rms * 4.5)
                if self.on_level:
                    self.on_level(level)

                if self.device.connected:
                    hue_step = (hue_step + 0.04 + level * 0.12) % 1.0
                    r4, g4, b4 = _hsv_to_rgb4(hue_step, 1.0, max(0.15, level))
                    bright = max(0, min(4, int(round(level * self.brightness))))
                    try:
                        self.device.set_led_color_live(0, r4, g4, b4)
                        # Mode 3 = Constantly On for direct color/brightness modulation
                        led_mode = 9 if (self.mode == 1 and level > 0.4) else 3
                        self.device.set_led_live(led_mode, bright, 3)
                    except Exception:
                        pass
                time.sleep(0.01)
        finally:
            if self._proc is not None:
                try:
                    self._proc.terminate()
                except OSError:
                    pass
                self._proc = None


def _hsv_to_rgb4(h: float, s: float, v: float) -> tuple[int, int, int]:
    i = int(h * 6.0)
    f = h * 6.0 - i
    p = v * (1.0 - s)
    q = v * (1.0 - f * s)
    t = v * (1.0 - (1.0 - f) * s)
    r, g, b = [
        (v, t, p),
        (q, v, p),
        (p, v, t),
        (p, q, v),
        (t, p, v),
        (v, p, q),
    ][i % 6]
    return int(r * 15), int(g * 15), int(b * 15)
