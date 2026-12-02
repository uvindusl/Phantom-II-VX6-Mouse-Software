"""Data model, presets, and INI/JSON persistence for Fantech Phantom II VX6."""

from __future__ import annotations

import configparser
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from .hid_protocol import DPI_STEPS

BUTTON_LABELS = [
    "Button 1 (Left Click)",
    "Button 2 (Middle Click)",
    "Button 3 (Right Click)",
    "Button 4 (Forward)",
    "Button 5 (Backward)",
    "Button 6 (DPI +)",
    "Button 7 (DPI -)",
    "Button 8 (Rapid Fire)",
    "Button 9 (LED Switch)",
]

# Hardware slot mapping from skins/config/config.ini [KEYMAP] (1-based -> 0-based)
# K1=1(0), K2=3(2), K3=2(1), K4=5(4), K5=4(3), K6=8(7), K7=6(5), K8=9(8), K9=9(8)
K_MAP_SLOTS = [0, 2, 1, 4, 3, 7, 5, 8, 8]


def action_to_hw_code(action_id: int) -> int:
    """Translate UI/INI action_id to VX6 firmware keycode (from 0x41a530..0x41a720)."""
    if 1 <= action_id <= 6:
        return action_id
    if action_id == 15:
        return 0x15
    if action_id == 18:
        return 0x14
    if action_id == 19:
        return 0x17
    if action_id in (20, 21, 22):
        # Note: 20..22 in profile-switch range vs media range
        return 0x18 + (action_id - 20)
    if 7 <= action_id <= 17:
        return action_id - 5  # 12->7, 13->8, 14(Fire)->9, 16(DPI+)->11, 17(DPI-)->12
    if 23 <= action_id <= 29:
        return 0x0F  # Media key
    if 33 <= action_id <= 50:
        return 0x0E  # Shortcut / macro
    if 51 <= action_id <= 54:
        return 0x18 + (action_id - 51)
    return 0

# Action IDs matching config.ini K0..K8 and LanguageText.ini / skin_main.ini
BUTTON_ACTIONS: dict[int, tuple[str, str, int]] = {
    # id: (category, label, hw_code)
    1: ("Mouse", "Left Button", 1),
    2: ("Mouse", "Right Button", 2),
    3: ("Mouse", "Mid Button", 3),
    4: ("Mouse", "Backward", 4),
    5: ("Mouse", "Forward", 5),
    6: ("Mouse", "DPI Loop", 6),
    12: ("Extend", "Show Desktop", 12),
    13: ("Extend", "Double Click", 13),
    14: ("Extend", "Rapid Fire", 14),
    15: ("Extend", "LED Loop", 15),
    16: ("Extend", "DPI +", 16),
    17: ("Extend", "DPI -", 17),
    18: ("Extend", "Fn Function", 18),
    19: ("Extend", "LED Switch", 19),
    20: ("Media", "Browser", 20),
    21: ("Media", "Player", 21),
    22: ("Media", "Mail", 22),
    23: ("Media", "Vol+", 23),
    24: ("Media", "Vol-", 24),
    25: ("Media", "Previous Track", 25),
    26: ("Media", "Next Track", 26),
    27: ("Media", "Mute", 27),
    28: ("Media", "Play/Pause", 28),
    29: ("Media", "Calculator", 29),
    33: ("Shortcut", "Copy (Ctrl+C)", 30),
    34: ("Shortcut", "Paste (Ctrl+V)", 30),
    35: ("Shortcut", "My Computer", 30),
    36: ("Shortcut", "Undo (Ctrl+Z)", 30),
    37: ("Shortcut", "Lock PC", 30),
    38: ("Shortcut", "Close Window (Alt+F4)", 30),
    39: ("Shortcut", "Select All (Ctrl+A)", 30),
    40: ("Shortcut", "Search (Ctrl+F)", 30),
    41: ("Shortcut", "Mode Loop", 30),
    50: ("Shortcut", "Custom Shortcut", 30),
    51: ("Profile", "Switch to Office", 31),
    52: ("Profile", "Switch to Game I", 31),
    53: ("Profile", "Switch to Game II", 31),
    54: ("Profile", "Switch to Game III", 31),
    0: ("Other", "No Function (Disable)", 0),
}

LED_MODES: list[tuple[int, str]] = [
    (1, "DPI Breath"),
    (2, "Cycle Breath"),
    (3, "Constantly On"),
    (4, "Flowing Water"),
    (5, "Single Water"),
    (6, "Comet Tail"),
    (7, "Neon"),
    (8, "Ambilight"),
    (9, "Flicker"),
    (10, "Star Trek"),
    (11, "Water"),
    (12, "Enraptured"),
    (13, "Button Response"),
    (14, "Off (Mute)"),
    (15, "Single Color Breathing"),
    (16, "Cycle Color"),
]

REACT_TYPES = ["Off", "Flash", "Fade", "Ripple"]


@dataclass
class ButtonConfig:
    action_id: int = 1
    hw_code: int = 1
    react_en: bool = True
    react_type: int = 0
    shortcut_key: str = ""
    shortcut_mods: list[str] = field(default_factory=list)
    macro_name: str = ""
    macro_repeat_mode: int = 0  # 0=until release, 1=until click, 2=repeat N
    macro_repeat_count: int = 1


@dataclass
class ProfileConfig:
    name: str
    buttons: list[ButtonConfig] = field(default_factory=list)


@dataclass
class DpiStage:
    enabled: bool = True
    step_index: int = 3  # index into DPI_STEPS (default 800)
    r4: int = 0
    g4: int = 15
    b4: int = 15

    @property
    def dpi(self) -> int:
        idx = max(0, min(len(DPI_STEPS) - 1, self.step_index))
        return DPI_STEPS[idx][1]

    @property
    def hw_reg(self) -> int:
        idx = max(0, min(len(DPI_STEPS) - 1, self.step_index))
        return DPI_STEPS[idx][0]

    @property
    def rgb8(self) -> tuple[int, int, int]:
        return (self.r4 * 17, self.g4 * 17, self.b4 * 17)


@dataclass
class LedConfig:
    mode: int = 7  # Neon
    brightness: int = 4  # 0..4
    speed: int = 3  # 0..5
    direction: int = 0  # 0=CW, 1=CCW, 2=Two-way
    symmetry: bool = False
    overwrite: bool = False
    cycle_color_mask: int = 0x7F  # 7 bits
    user_colors: list[list[int]] = field(
        default_factory=lambda: [
            [0, 1, 15],
            [15, 8, 0],
            [0, 15, 8],
            [15, 0, 11],
            [0, 15, 15],
            [15, 0, 0],
            [8, 15, 0],
        ]
    )


@dataclass
class MacroEvent:
    kind: str  # "key_down", "key_up", "mouse_down", "mouse_up", "delay", "xy", "dpi", "led"
    value: str = ""
    param: int = 0


@dataclass
class Macro:
    name: str
    repeat_mode: int = 0  # 0=until release, 1=until click, 2=repeat N
    repeat_count: int = 1
    events: list[MacroEvent] = field(default_factory=list)


@dataclass
class MacroGroup:
    name: str
    macros: list[Macro] = field(default_factory=list)


@dataclass
class VX6Config:
    current_profile: int = 0
    profiles: list[ProfileConfig] = field(default_factory=list)
    active_dpi_stage: int = 1
    dpi_stages: list[DpiStage] = field(default_factory=list)
    led: LedConfig = field(default_factory=LedConfig)
    pointer_speed: int = 6  # 1..11
    wheel_speed: int = 6  # 1..11
    fire_speed_ms: int = 51  # 1..300
    sound_mode: int = 2  # 0=Wave, 1=Flicker, 2=Starlight
    sound_source: str = "speaker"  # "speaker" or "mic"
    sound_brightness: int = 2
    macro_groups: list[MacroGroup] = field(default_factory=list)

    @classmethod
    def default(cls) -> "VX6Config":
        default_k = [1, 3, 2, 5, 4, 16, 17, 14, 19]
        names = ["Office", "Game I", "Game II", "Game III"]
        profiles = []
        for idx, pname in enumerate(names):
            btns = []
            for k_idx, aid in enumerate(default_k):
                hw = BUTTON_ACTIONS.get(aid, ("Other", "", 1))[2]
                btns.append(
                    ButtonConfig(
                        action_id=aid,
                        hw_code=hw,
                        react_en=True,
                        react_type=3 if (idx == 0 and k_idx == 8) else 0,
                    )
                )
            profiles.append(ProfileConfig(name=pname, buttons=btns))

        # Default 6 DPI stages matching config.ini [ShareData]
        dpi_stages = [
            DpiStage(enabled=True, step_index=1, r4=0, g4=15, b4=15),   # 400
            DpiStage(enabled=True, step_index=3, r4=15, g4=15, b4=0),   # 800
            DpiStage(enabled=True, step_index=7, r4=15, g4=0, b4=15),   # 1600
            DpiStage(enabled=True, step_index=10, r4=0, g4=15, b4=0),   # 2400
            DpiStage(enabled=True, step_index=14, r4=15, g4=0, b4=0),   # 5600
            DpiStage(enabled=False, step_index=18, r4=7, g4=15, b4=15), # 8800
        ]

        return cls(
            current_profile=0,
            profiles=profiles,
            active_dpi_stage=1,
            dpi_stages=dpi_stages,
            led=LedConfig(),
            macro_groups=[
                MacroGroup(
                    name="Default Group",
                    macros=[
                        Macro(
                            name="Quick Tap",
                            events=[
                                MacroEvent("mouse_down", "Left Button", 0),
                                MacroEvent("delay", "25ms", 25),
                                MacroEvent("mouse_up", "Left Button", 0),
                            ],
                        )
                    ],
                )
            ],
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, raw: str) -> "VX6Config":
        data: dict[str, Any] = json.loads(raw)
        profiles = [
            ProfileConfig(
                name=p["name"],
                buttons=[ButtonConfig(**b) for b in p["buttons"]],
            )
            for p in data.get("profiles", [])
        ]
        dpi_stages = [DpiStage(**d) for d in data.get("dpi_stages", [])]
        led = LedConfig(**data.get("led", {}))
        macro_groups = [
            MacroGroup(
                name=g["name"],
                macros=[
                    Macro(
                        name=m["name"],
                        repeat_mode=m.get("repeat_mode", 0),
                        repeat_count=m.get("repeat_count", 1),
                        events=[MacroEvent(**e) for e in m.get("events", [])],
                    )
                    for m in g.get("macros", [])
                ],
            )
            for g in data.get("macro_groups", [])
        ]
        cfg = cls(
            current_profile=data.get("current_profile", 0),
            profiles=profiles,
            active_dpi_stage=data.get("active_dpi_stage", 1),
            dpi_stages=dpi_stages,
            led=led,
            pointer_speed=data.get("pointer_speed", 6),
            wheel_speed=data.get("wheel_speed", 6),
            fire_speed_ms=data.get("fire_speed_ms", 51),
            sound_mode=data.get("sound_mode", 2),
            sound_source=data.get("sound_source", "speaker"),
            sound_brightness=data.get("sound_brightness", 2),
            macro_groups=macro_groups,
        )
        if len(cfg.profiles) < 4 or len(cfg.dpi_stages) < 6:
            return cls.default()
        return cfg

    def save(self, path: str | None = None) -> str:
        if path is None:
            cfg_dir = os.path.expanduser("~/.config/fantech-vx6")
            os.makedirs(cfg_dir, exist_ok=True)
            path = os.path.join(cfg_dir, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.to_json())
        return path

    @classmethod
    def load(cls, path: str | None = None) -> "VX6Config":
        if path is None:
            path = os.path.expanduser("~/.config/fantech-vx6/config.json")
        if not os.path.exists(path):
            return cls.default()
        try:
            with open(path, "r", encoding="utf-8") as f:
                return cls.from_json(f.read())
        except Exception:
            return cls.default()

    @classmethod
    def import_ini(cls, ini_path: str) -> "VX6Config":
        """Import a Windows Gaming Mouse 3.0 config.ini file."""
        cp = configparser.ConfigParser(inline_comment_prefixes=("//", ";"), strict=False)
        for enc in ("utf-8-sig", "gb18030", "latin-1"):
            try:
                with open(ini_path, "r", encoding=enc) as f:
                    cp.read_file(f)
                break
            except UnicodeDecodeError:
                continue
        cfg = cls.default()
        if "Init" in cp:
            cfg.current_profile = int(cp["Init"].get("CurConfig", "0"))
            for i in range(4):
                en_name = cp["Init"].get(f"ConfigName{i+1}_EN")
                if en_name:
                    cfg.profiles[i].name = en_name.strip()
        for p_idx in range(4):
            sec = f"Config{p_idx}"
            if sec not in cp:
                continue
            for k_idx in range(9):
                aid = int(cp[sec].get(f"K{k_idx}", str(cfg.profiles[p_idx].buttons[k_idx].action_id)))
                hw = BUTTON_ACTIONS.get(aid, ("Other", "", aid & 0x1F))[2]
                cfg.profiles[p_idx].buttons[k_idx].action_id = aid
                cfg.profiles[p_idx].buttons[k_idx].hw_code = hw
                cfg.profiles[p_idx].buttons[k_idx].react_en = cp[sec].get(f"LED_REACT_EN{k_idx}", "1") == "1"
                cfg.profiles[p_idx].buttons[k_idx].react_type = int(cp[sec].get(f"LED_REACT_TYPE{k_idx}", "0"))
        if "ShareData" in cp:
            sd = cp["ShareData"]
            cfg.active_dpi_stage = int(sd.get("DPI_LEVEL", "1"))
            for i in range(6):
                cfg.dpi_stages[i].step_index = int(sd.get(f"DPI_SET{i}", str(cfg.dpi_stages[i].step_index)))
                cfg.dpi_stages[i].enabled = sd.get(f"DPI_SET_EN{i}", "1") == "1"
                cfg.dpi_stages[i].r4 = int(sd.get(f"DPI{i}_R", str(cfg.dpi_stages[i].r4)))
                cfg.dpi_stages[i].g4 = int(sd.get(f"DPI{i}_G", str(cfg.dpi_stages[i].g4)))
                cfg.dpi_stages[i].b4 = int(sd.get(f"DPI{i}_B", str(cfg.dpi_stages[i].b4)))
            cfg.led.mode = int(sd.get("LED_TYPE", "7"))
            cfg.led.brightness = int(sd.get("LED_BRIGHT", "4"))
            cfg.led.speed = int(sd.get("LED_CYC_TIME", "3"))
            cfg.led.cycle_color_mask = int(sd.get("CYC_7COL_EN", "127"))
            cfg.led.symmetry = sd.get("LED_FEATURE_SYMMETRY", "0") == "1"
            cfg.led.direction = int(sd.get("LED_FEATURE_DIREC", "0"))
            for i in range(7):
                cfg.led.user_colors[i] = [
                    int(sd.get(f"LED_USER{i}_R", "0")),
                    int(sd.get(f"LED_USER{i}_G", "0")),
                    int(sd.get(f"LED_USER{i}_B", "0")),
                ]
            cfg.pointer_speed = int(sd.get("DPI_SPEED", "6"))
            cfg.wheel_speed = int(sd.get("WHEEL_SPEED", "6"))
            cfg.fire_speed_ms = int(sd.get("FIRE_TIME", "51"))
        return cfg
