"""GTK4 + libadwaita GUI and CLI for Fantech Phantom II VX6 on Linux."""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .audio_reactive import AudioReactiveEngine
from .config_model import (
    BUTTON_ACTIONS,
    BUTTON_LABELS,
    LED_MODES,
    REACT_TYPES,
    ButtonConfig,
    Macro,
    MacroEvent,
    MacroGroup,
    VX6Config,
)
from .hid_protocol import DPI_STEPS, VX6Device, find_vx6_devices

UDEV_RULE_CONTENT = (
    'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="30fa", ATTRS{idProduct}=="1040", MODE="0660", TAG+="uaccess"\n'
    'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="30fa", ATTRS{idProduct}=="1201", MODE="0660", TAG+="uaccess"\n'
)


def _rgba_from_rgb4(r4: int, g4: int, b4: int) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    rgba.red = max(0.0, min(1.0, r4 / 15.0))
    rgba.green = max(0.0, min(1.0, g4 / 15.0))
    rgba.blue = max(0.0, min(1.0, b4 / 15.0))
    rgba.alpha = 1.0
    return rgba


def _rgb4_from_rgba(rgba: Gdk.RGBA) -> tuple[int, int, int]:
    return (
        max(0, min(15, round(rgba.red * 15))),
        max(0, min(15, round(rgba.green * 15))),
        max(0, min(15, round(rgba.blue * 15))),
    )


class VX6Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Fantech Phantom II VX6 Control")
        self.set_default_size(1040, 720)

        self.cfg = VX6Config.load()
        self.device = VX6Device()
        self.audio_engine = AudioReactiveEngine(self.device, on_level=self._on_audio_level)
        self._recording_macro = False
        self._last_record_ts = 0.0
        self._selected_group_idx = 0
        self._selected_macro_idx = 0
        self._rebuilding = False

        self._action_ids = sorted(
            BUTTON_ACTIONS.keys(),
            key=lambda aid: (BUTTON_ACTIONS[aid][0], aid),
        )

        self._dpi_stage_dirty = False
        self._build_ui()
        self._refresh_device_status()
        self._sync_ui_from_config()

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_content(root)

        header = Adw.HeaderBar()
        root.append(header)

        # Profile switcher in header
        prof_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        prof_box.append(Gtk.Label(label="Profile:"))
        self.profile_dropdown = Gtk.DropDown.new_from_strings([p.name for p in self.cfg.profiles])
        self.profile_dropdown.connect("notify::selected", self._on_profile_changed)
        prof_box.append(self.profile_dropdown)
        header.pack_start(prof_box)

        # Connection status & udev helper
        self.status_btn = Gtk.Button(label="Checking USB...")
        self.status_btn.connect("clicked", self._on_status_clicked)
        header.pack_start(self.status_btn)

        # Right side actions: Import, Export, Reset, Apply
        apply_btn = Gtk.Button(label="Apply to Mouse")
        apply_btn.add_css_class("suggested-action")
        apply_btn.connect("clicked", self._on_apply_clicked)
        header.pack_end(apply_btn)

        reset_btn = Gtk.Button(label="Reset")
        reset_btn.connect("clicked", self._on_reset_clicked)
        header.pack_end(reset_btn)

        export_btn = Gtk.Button(label="Export")
        export_btn.connect("clicked", self._on_export_clicked)
        header.pack_end(export_btn)

        import_btn = Gtk.Button(label="Import")
        import_btn.connect("clicked", self._on_import_clicked)
        header.pack_end(import_btn)

        # ViewSwitcher + ToastOverlay
        self.toast_overlay = Adw.ToastOverlay()
        root.append(self.toast_overlay)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.toast_overlay.set_child(main_box)

        self.stack = Adw.ViewStack()
        self.stack.set_vexpand(True)

        switcher = Adw.ViewSwitcherBar()
        switcher.set_stack(self.stack)
        switcher.set_reveal(True)

        top_switcher = Adw.ViewSwitcher()
        top_switcher.set_stack(self.stack)
        header.set_title_widget(top_switcher)

        main_box.append(self.stack)

        self.stack.add_titled_with_icon(
            self._build_basic_tab(), "basic", "Basic Setting", "input-mouse-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_advanced_tab(), "advanced", "Advanced Setting", "preferences-system-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_led_tab(), "led", "LED & Music", "weather-clear-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_macro_tab(), "macro", "Macro Setting", "input-keyboard-symbolic"
        )

    def _toast(self, msg: str) -> None:
        self.toast_overlay.add_toast(Adw.Toast.new(msg))

    # --- Device status ---
    def _refresh_device_status(self) -> None:
        ok, msg = self.device.open()
        if ok:
            self.status_btn.set_label("Connected (VX6)")
            self.status_btn.remove_css_class("destructive-action")
            self.status_btn.add_css_class("accent")
        else:
            devs = find_vx6_devices()
            target = next((d for d in devs if d.has_vendor_feature), devs[0]) if devs else None
            if target and not target.accessible:
                self.status_btn.set_label("Permission Needed (udev)")
            else:
                self.status_btn.set_label("Mouse Not Found")
            self.status_btn.remove_css_class("accent")
            self.status_btn.add_css_class("destructive-action")
        self.status_btn.set_tooltip_text(msg)

    def _on_status_clicked(self, _btn: Gtk.Button) -> None:
        self._refresh_device_status()
        if self.device.connected:
            self._toast("Fantech Phantom II VX6 connected.")
            return
        devs = find_vx6_devices()
        target = next((d for d in devs if d.has_vendor_feature), devs[0]) if devs else None
        if target and not target.accessible:
            dlg = Adw.MessageDialog(
                transient_for=self,
                heading="USB HID Permission Required",
                body=(
                    f"Detected {target.name} on {target.hidraw_path}, but current user lacks read/write access.\n\n"
                    "Run this command in a terminal to grant access:\n"
                    "sudo rm -f /etc/udev/rules.d/99-fantech-vx6.rules && "
                    "sudo cp 60-fantech-vx6.rules /etc/udev/rules.d/ && "
                    "sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=hidraw"
                ),
            )
            dlg.add_response("ok", "OK")
            dlg.present()
        else:
            self._toast("Plug in Fantech Phantom II VX6 (30FA:1040) and click again.")

    # --- Tab 1: Basic Setting (9 programmable buttons) ---
    def _build_basic_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        page = Adw.PreferencesPage()
        scroll.set_child(page)

        group = Adw.PreferencesGroup(
            title="Programmable Buttons",
            description="Configure all 9 buttons for the selected profile. At least one button must remain Left Button.",
        )
        page.add(group)

        self.button_rows: list[Adw.ComboRow] = []
        action_labels = [
            f"[{BUTTON_ACTIONS[aid][0]}] {BUTTON_ACTIONS[aid][1]}" for aid in self._action_ids
        ]
        for idx, label in enumerate(BUTTON_LABELS):
            row = Adw.ComboRow(title=label)
            row.set_model(Gtk.StringList.new(action_labels))
            row.connect("notify::selected", self._on_button_action_changed, idx)
            group.add(row)
            self.button_rows.append(row)

        return scroll

    # --- Tab 2: Advanced Setting (DPI & Speed) ---
    def _build_advanced_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        page = Adw.PreferencesPage()
        scroll.set_child(page)

        # Speed settings
        speed_grp = Adw.PreferencesGroup(title="Pointer, Wheel & Rapid Fire")
        page.add(speed_grp)

        self.ptr_scale = self._add_scale_row(
            speed_grp, "Pointer Precision (1 - 11)", 1, 11, 1, self._on_speed_changed
        )
        self.wheel_scale = self._add_scale_row(
            speed_grp, "Wheel Speed (1 - 11)", 1, 11, 1, self._on_speed_changed
        )
        self.fire_scale = self._add_scale_row(
            speed_grp, "Rapid Fire Interval (ms, 1 - 300)", 1, 300, 1, self._on_speed_changed
        )

        # 6 DPI stages
        dpi_grp = Adw.PreferencesGroup(
            title="DPI Control (6 Stages, 200 - 12800 DPI)",
            description="Enable/disable stages, pick active stage, DPI value, and indicator RGB color.",
        )
        page.add(dpi_grp)

        dpi_labels = [f"{dpi} DPI" for _, dpi in DPI_STEPS]
        self.dpi_enable_switches: list[Gtk.Switch] = []
        self.dpi_active_checks: list[Gtk.CheckButton] = []
        self.dpi_step_dropdowns: list[Gtk.DropDown] = []
        self.dpi_color_btns: list[Gtk.ColorDialogButton] = []

        color_dialog = Gtk.ColorDialog()
        first_radio: Optional[Gtk.CheckButton] = None

        for i in range(6):
            row = Adw.ActionRow(title=f"DPI Stage {i + 1}")
            dpi_grp.add(row)

            active_chk = Gtk.CheckButton(label="Active")
            if first_radio is None:
                first_radio = active_chk
            else:
                active_chk.set_group(first_radio)
            active_chk.connect("toggled", self._on_dpi_active_toggled, i)
            row.add_prefix(active_chk)
            self.dpi_active_checks.append(active_chk)

            en_sw = Gtk.Switch(valign=Gtk.Align.CENTER)
            en_sw.connect("notify::active", self._on_dpi_changed, i)
            row.add_suffix(en_sw)
            self.dpi_enable_switches.append(en_sw)

            dd = Gtk.DropDown.new_from_strings(dpi_labels)
            dd.set_valign(Gtk.Align.CENTER)
            dd.connect("notify::selected", self._on_dpi_changed, i)
            row.add_suffix(dd)
            self.dpi_step_dropdowns.append(dd)

            cbtn = Gtk.ColorDialogButton(dialog=color_dialog)
            cbtn.set_valign(Gtk.Align.CENTER)
            cbtn.connect("notify::rgba", self._on_dpi_color_changed, i)
            row.add_suffix(cbtn)
            self.dpi_color_btns.append(cbtn)

        return scroll

    def _add_scale_row(
        self,
        group: Adw.PreferencesGroup,
        title: str,
        low: float,
        high: float,
        step: float,
        cb,
    ) -> Gtk.Scale:
        row = Adw.ActionRow(title=title)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        scale.set_size_request(260, -1)
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.connect("value-changed", cb)
        row.add_suffix(scale)
        group.add(row)
        return scale

    # --- Tab 3: LED & Music Lighting ---
    def _build_led_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        page = Adw.PreferencesPage()
        scroll.set_child(page)

        led_grp = Adw.PreferencesGroup(title="Lighting Mode & Parameters")
        page.add(led_grp)

        self.led_mode_dd = Adw.ComboRow(title="LED Effect Mode")
        self.led_mode_dd.set_model(Gtk.StringList.new([name for _, name in LED_MODES]))
        self.led_mode_dd.connect("notify::selected", self._on_led_changed)
        led_grp.add(self.led_mode_dd)

        self.led_bright_scale = self._add_scale_row(
            led_grp, "Brightness (0 - 4)", 0, 4, 1, self._on_led_changed
        )
        self.led_speed_scale = self._add_scale_row(
            led_grp, "Speed (0 - 5)", 0, 5, 1, self._on_led_changed
        )

        self.led_dir_dd = Adw.ComboRow(title="Flow Direction")
        self.led_dir_dd.set_model(Gtk.StringList.new(["Clockwise", "Anti-Clockwise", "Two-Way"]))
        self.led_dir_dd.connect("notify::selected", self._on_led_changed)
        led_grp.add(self.led_dir_dd)

        self.led_sym_sw = Adw.SwitchRow(title="Symmetry")
        self.led_sym_sw.connect("notify::active", self._on_led_changed)
        led_grp.add(self.led_sym_sw)

        self.led_over_sw = Adw.SwitchRow(title="Overwrite")
        self.led_over_sw.connect("notify::active", self._on_led_changed)
        led_grp.add(self.led_over_sw)

        # 7 Custom Cycle Colors
        col_grp = Adw.PreferencesGroup(
            title="Custom Cycle Colors (7 Slots)",
            description="Enable colors used in Cycle / Breathing / Rainbow modes.",
        )
        page.add(col_grp)
        col_row = Adw.ActionRow(title="Palette")
        col_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        col_box.set_valign(Gtk.Align.CENTER)
        self.user_color_checks: list[Gtk.CheckButton] = []
        self.user_color_btns: list[Gtk.ColorDialogButton] = []
        dlg = Gtk.ColorDialog()
        for i in range(7):
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            cbtn = Gtk.ColorDialogButton(dialog=dlg)
            cbtn.connect("notify::rgba", self._on_user_color_changed, i)
            chk = Gtk.CheckButton()
            chk.set_halign(Gtk.Align.CENTER)
            chk.connect("toggled", self._on_user_color_changed, i)
            vbox.append(cbtn)
            vbox.append(chk)
            col_box.append(vbox)
            self.user_color_btns.append(cbtn)
            self.user_color_checks.append(chk)
        col_row.add_suffix(col_box)
        col_grp.add(col_row)

        # Per-button Reactive LED
        react_grp = Adw.PreferencesGroup(title="Button Response (Reactive LED)")
        page.add(react_grp)
        self.react_switches: list[Gtk.Switch] = []
        self.react_types_dd: list[Gtk.DropDown] = []
        for i in range(8):
            rrow = Adw.ActionRow(title=BUTTON_LABELS[i])
            sw = Gtk.Switch(valign=Gtk.Align.CENTER)
            sw.connect("notify::active", self._on_react_changed, i)
            dd = Gtk.DropDown.new_from_strings(REACT_TYPES)
            dd.set_valign(Gtk.Align.CENTER)
            dd.connect("notify::selected", self._on_react_changed, i)
            rrow.add_suffix(sw)
            rrow.add_suffix(dd)
            react_grp.add(rrow)
            self.react_switches.append(sw)
            self.react_types_dd.append(dd)

        # Music-Lighting (PipeWire)
        music_grp = Adw.PreferencesGroup(
            title="Music-Lighting (PipeWire Audio Reactive)",
            description="Sync mouse RGB lighting with system audio or microphone in real time.",
        )
        page.add(music_grp)

        self.sound_mode_dd = Adw.ComboRow(title="Visualizer Mode")
        self.sound_mode_dd.set_model(Gtk.StringList.new(["Wave", "Flicker", "Starlight"]))
        music_grp.add(self.sound_mode_dd)

        self.sound_src_dd = Adw.ComboRow(title="Audio Source")
        self.sound_src_dd.set_model(Gtk.StringList.new(["System Audio (Speaker)", "Microphone"]))
        music_grp.add(self.sound_src_dd)

        ctrl_row = Adw.ActionRow(title="Audio Level & Control")
        self.audio_bar = Gtk.ProgressBar()
        self.audio_bar.set_size_request(220, -1)
        self.audio_bar.set_valign(Gtk.Align.CENTER)
        self.audio_toggle_btn = Gtk.Button(label="Start Music-Lighting")
        self.audio_toggle_btn.set_valign(Gtk.Align.CENTER)
        self.audio_toggle_btn.connect("clicked", self._on_toggle_audio)
        ctrl_row.add_suffix(self.audio_bar)
        ctrl_row.add_suffix(self.audio_toggle_btn)
        music_grp.add(ctrl_row)

        return scroll

    # --- Tab 4: Macro Setting ---
    def _build_macro_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        # Left column: Groups + Macros
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        left.set_size_request(280, -1)
        box.append(left)

        left.append(Gtk.Label(label="Macro Groups", xalign=0))
        self.group_list = Gtk.ListBox()
        self.group_list.connect("row-selected", self._on_group_selected)
        sc1 = Gtk.ScrolledWindow(vexpand=True)
        sc1.set_child(self.group_list)
        left.append(sc1)

        grp_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for lbl, cb in [("+ Group", self._on_add_group), ("- Group", self._on_del_group)]:
            b = Gtk.Button(label=lbl)
            b.connect("clicked", cb)
            grp_btns.append(b)
        left.append(grp_btns)

        left.append(Gtk.Label(label="Macros in Group", xalign=0))
        self.macro_list = Gtk.ListBox()
        self.macro_list.connect("row-selected", self._on_macro_selected)
        sc2 = Gtk.ScrolledWindow(vexpand=True)
        sc2.set_child(self.macro_list)
        left.append(sc2)

        mac_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for lbl, cb in [("+ Macro", self._on_add_macro), ("- Macro", self._on_del_macro)]:
            b = Gtk.Button(label=lbl)
            b.connect("clicked", cb)
            mac_btns.append(b)
        left.append(mac_btns)

        # Right column: Events + Recorder + Repeat Mode
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        right.set_hexpand(True)
        box.append(right)

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.record_btn = Gtk.ToggleButton(label="Record Keys")
        self.record_btn.connect("toggled", self._on_record_toggled)
        top_bar.append(self.record_btn)

        ins_delay_btn = Gtk.Button(label="+ Delay (50ms)")
        ins_delay_btn.connect("clicked", lambda _: self._insert_macro_event("delay", "50ms", 50))
        top_bar.append(ins_delay_btn)

        ins_click_btn = Gtk.Button(label="+ Left Click")
        ins_click_btn.connect("clicked", lambda _: self._insert_click_sequence())
        top_bar.append(ins_click_btn)

        del_evt_btn = Gtk.Button(label="Delete Selected Event")
        del_evt_btn.connect("clicked", self._on_del_event)
        top_bar.append(del_evt_btn)
        right.append(top_bar)

        self.event_list = Gtk.ListBox()
        sc3 = Gtk.ScrolledWindow(vexpand=True)
        sc3.set_child(self.event_list)
        right.append(sc3)

        rep_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        rep_box.append(Gtk.Label(label="Repeat Mode:"))
        self.repeat_dd = Gtk.DropDown.new_from_strings(
            ["Run Until Release", "Run Until Click", "Repeat N Times"]
        )
        self.repeat_dd.connect("notify::selected", self._on_repeat_changed)
        rep_box.append(self.repeat_dd)
        self.repeat_spin = Gtk.SpinButton.new_with_range(1, 999, 1)
        self.repeat_spin.connect("value-changed", self._on_repeat_changed)
        rep_box.append(self.repeat_spin)
        right.append(rep_box)

        # Key event controller for macro recording
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_macro_key_pressed)
        key_ctrl.connect("key-released", self._on_macro_key_released)
        self.add_controller(key_ctrl)

        return box

    # --- Sync UI <-> Config ---
    def _sync_ui_from_config(self) -> None:
        self._rebuilding = True
        try:
            self.profile_dropdown.set_selected(self.cfg.current_profile)
            prof = self.cfg.profiles[self.cfg.current_profile]
            for idx, row in enumerate(self.button_rows):
                aid = prof.buttons[idx].action_id
                if aid in self._action_ids:
                    row.set_selected(self._action_ids.index(aid))

            self.ptr_scale.set_value(self.cfg.pointer_speed)
            self.wheel_scale.set_value(self.cfg.wheel_speed)
            self.fire_scale.set_value(self.cfg.fire_speed_ms)

            for i, stage in enumerate(self.cfg.dpi_stages):
                self.dpi_enable_switches[i].set_active(stage.enabled)
                self.dpi_active_checks[i].set_active(i == self.cfg.active_dpi_stage)
                self.dpi_step_dropdowns[i].set_selected(stage.step_index)
                self.dpi_color_btns[i].set_rgba(_rgba_from_rgb4(stage.r4, stage.g4, stage.b4))

            mode_ids = [m[0] for m in LED_MODES]
            if self.cfg.led.mode in mode_ids:
                self.led_mode_dd.set_selected(mode_ids.index(self.cfg.led.mode))
            self.led_bright_scale.set_value(self.cfg.led.brightness)
            self.led_speed_scale.set_value(self.cfg.led.speed)
            self.led_dir_dd.set_selected(self.cfg.led.direction)
            self.led_sym_sw.set_active(self.cfg.led.symmetry)
            self.led_over_sw.set_active(self.cfg.led.overwrite)

            for i in range(7):
                r4, g4, b4 = self.cfg.led.user_colors[i]
                self.user_color_btns[i].set_rgba(_rgba_from_rgb4(r4, g4, b4))
                self.user_color_checks[i].set_active(bool((self.cfg.led.cycle_color_mask >> i) & 1))

            for i in range(8):
                self.react_switches[i].set_active(prof.buttons[i].react_en)
                self.react_types_dd[i].set_selected(prof.buttons[i].react_type)

            self._rebuild_macro_lists()
        finally:
            self._rebuilding = False

    def _rebuild_macro_lists(self) -> None:
        while (child := self.group_list.get_first_child()) is not None:
            self.group_list.remove(child)
        for g in self.cfg.macro_groups:
            self.group_list.append(Gtk.Label(label=g.name, xalign=0))

        if self._selected_group_idx >= len(self.cfg.macro_groups):
            self._selected_group_idx = max(0, len(self.cfg.macro_groups) - 1)

        while (child := self.macro_list.get_first_child()) is not None:
            self.macro_list.remove(child)
        if self.cfg.macro_groups:
            grp = self.cfg.macro_groups[self._selected_group_idx]
            for m in grp.macros:
                self.macro_list.append(Gtk.Label(label=m.name, xalign=0))
            if self._selected_macro_idx >= len(grp.macros):
                self._selected_macro_idx = max(0, len(grp.macros) - 1)

        self._rebuild_event_list()

    def _rebuild_event_list(self) -> None:
        while (child := self.event_list.get_first_child()) is not None:
            self.event_list.remove(child)
        mac = self._current_macro()
        if mac is None:
            return
        self.repeat_dd.set_selected(mac.repeat_mode)
        self.repeat_spin.set_value(mac.repeat_count)
        for evt in mac.events:
            self.event_list.append(Gtk.Label(label=f"[{evt.kind}] {evt.value}", xalign=0))

    def _current_macro(self) -> Optional[Macro]:
        if not self.cfg.macro_groups:
            return None
        grp = self.cfg.macro_groups[self._selected_group_idx]
        if not grp.macros:
            return None
        return grp.macros[self._selected_macro_idx]

    # --- Event handlers ---
    def _on_profile_changed(self, dd: Gtk.DropDown, _pspec) -> None:
        if self._rebuilding:
            return
        self.cfg.current_profile = dd.get_selected()
        self._sync_ui_from_config()

    def _on_button_action_changed(self, row: Adw.ComboRow, _pspec, btn_idx: int) -> None:
        if self._rebuilding:
            return
        aid = self._action_ids[row.get_selected()]
        prof = self.cfg.profiles[self.cfg.current_profile]
        old_aid = prof.buttons[btn_idx].action_id
        prof.buttons[btn_idx].action_id = aid
        prof.buttons[btn_idx].hw_code = BUTTON_ACTIONS[aid][2]
        # Ensure at least one button remains Left Click (aid == 1)
        if not any(b.action_id == 1 for b in prof.buttons):
            prof.buttons[btn_idx].action_id = old_aid
            prof.buttons[btn_idx].hw_code = BUTTON_ACTIONS[old_aid][2]
            self._sync_ui_from_config()
            self._toast("At least one button must remain configured as Left Button!")

    def _on_speed_changed(self, _widget) -> None:
        if self._rebuilding:
            return
        self.cfg.pointer_speed = int(self.ptr_scale.get_value())
        self.cfg.wheel_speed = int(self.wheel_scale.get_value())
        self.cfg.fire_speed_ms = int(self.fire_scale.get_value())

    def _on_dpi_active_toggled(self, chk: Gtk.CheckButton, idx: int) -> None:
        if self._rebuilding or not chk.get_active():
            return
        self.cfg.active_dpi_stage = idx
        self._dpi_stage_dirty = True
        if self.device.connected:
            en_mask = sum((1 << i) for i, s in enumerate(self.cfg.dpi_stages) if s.enabled)
            try:
                self.device.set_dpi_live(self.cfg.current_profile, idx, en_mask)
            except Exception:
                pass

    def _on_dpi_changed(self, _w, _pspec, idx: int) -> None:
        if self._rebuilding:
            return
        self.cfg.dpi_stages[idx].enabled = self.dpi_enable_switches[idx].get_active()
        self.cfg.dpi_stages[idx].step_index = self.dpi_step_dropdowns[idx].get_selected()

    def _on_dpi_color_changed(self, cbtn: Gtk.ColorDialogButton, _pspec, idx: int) -> None:
        if self._rebuilding:
            return
        r4, g4, b4 = _rgb4_from_rgba(cbtn.get_rgba())
        self.cfg.dpi_stages[idx].r4 = r4
        self.cfg.dpi_stages[idx].g4 = g4
        self.cfg.dpi_stages[idx].b4 = b4

    def _on_led_changed(self, *_args) -> None:
        if self._rebuilding:
            return
        self.cfg.led.mode = LED_MODES[self.led_mode_dd.get_selected()][0]
        self.cfg.led.brightness = int(self.led_bright_scale.get_value())
        self.cfg.led.speed = int(self.led_speed_scale.get_value())
        self.cfg.led.direction = self.led_dir_dd.get_selected()
        self.cfg.led.symmetry = self.led_sym_sw.get_active()
        self.cfg.led.overwrite = self.led_over_sw.get_active()
        if self.device.connected:
            try:
                self.device.set_led_live(
                    self.cfg.led.mode,
                    self.cfg.led.brightness,
                    self.cfg.led.speed,
                    self.cfg.led.direction,
                    1 if self.cfg.led.symmetry else 0,
                    1 if self.cfg.led.overwrite else 0,
                    self.cfg.led.cycle_color_mask,
                )
            except Exception:
                pass

    def _on_user_color_changed(self, _w, *_args) -> None:
        if self._rebuilding:
            return
        mask = 0
        for i in range(7):
            r4, g4, b4 = _rgb4_from_rgba(self.user_color_btns[i].get_rgba())
            self.cfg.led.user_colors[i] = [r4, g4, b4]
            if self.user_color_checks[i].get_active():
                mask |= 1 << i
            if self.device.connected:
                try:
                    self.device.set_led_color_live(i, r4, g4, b4)
                except Exception:
                    pass
        self.cfg.led.cycle_color_mask = mask

    def _on_react_changed(self, _w, _pspec, idx: int) -> None:
        if self._rebuilding:
            return
        prof = self.cfg.profiles[self.cfg.current_profile]
        prof.buttons[idx].react_en = self.react_switches[idx].get_active()
        prof.buttons[idx].react_type = self.react_types_dd[idx].get_selected()

    def _on_audio_level(self, level: float) -> None:
        GLib.idle_add(self.audio_bar.set_fraction, max(0.0, min(1.0, level)))

    def _on_toggle_audio(self, _btn: Gtk.Button) -> None:
        if self.audio_engine.running:
            self.audio_engine.stop()
            self.audio_toggle_btn.set_label("Start Music-Lighting")
            self.audio_bar.set_fraction(0.0)
        else:
            mode = self.sound_mode_dd.get_selected()
            src = "speaker" if self.sound_src_dd.get_selected() == 0 else "mic"
            ok, msg = self.audio_engine.start(mode=mode, source=src, brightness=self.cfg.led.brightness)
            if ok:
                self.audio_toggle_btn.set_label("Stop Music-Lighting")
            self._toast(msg)

    # --- Macro handlers ---
    def _on_group_selected(self, _lb, row: Optional[Gtk.ListBoxRow]) -> None:
        if row is not None:
            self._selected_group_idx = row.get_index()
            self._selected_macro_idx = 0
            self._rebuild_macro_lists()

    def _on_macro_selected(self, _lb, row: Optional[Gtk.ListBoxRow]) -> None:
        if row is not None:
            self._selected_macro_idx = row.get_index()
            self._rebuild_event_list()

    def _on_add_group(self, _b) -> None:
        if len(self.cfg.macro_groups) >= 12:
            self._toast("Maximum 12 macro groups allowed.")
            return
        n = len(self.cfg.macro_groups) + 1
        self.cfg.macro_groups.append(MacroGroup(name=f"Group {n}", macros=[Macro(name="New Macro")]))
        self._rebuild_macro_lists()

    def _on_del_group(self, _b) -> None:
        if len(self.cfg.macro_groups) > 1:
            self.cfg.macro_groups.pop(self._selected_group_idx)
            self._selected_group_idx = 0
            self._rebuild_macro_lists()

    def _on_add_macro(self, _b) -> None:
        grp = self.cfg.macro_groups[self._selected_group_idx]
        grp.macros.append(Macro(name=f"Macro {len(grp.macros) + 1}"))
        self._rebuild_macro_lists()

    def _on_del_macro(self, _b) -> None:
        grp = self.cfg.macro_groups[self._selected_group_idx]
        if grp.macros:
            grp.macros.pop(self._selected_macro_idx)
            self._selected_macro_idx = 0
            self._rebuild_macro_lists()

    def _on_record_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._recording_macro = btn.get_active()
        self._last_record_ts = time.monotonic()
        btn.set_label("Stop Recording" if self._recording_macro else "Record Keys")

    def _on_macro_key_pressed(self, _ctrl, keyval: int, keycode: int, _state) -> bool:
        if not self._recording_macro:
            return False
        now = time.monotonic()
        delay_ms = int((now - self._last_record_ts) * 1000)
        self._last_record_ts = now
        if delay_ms >= 5:
            self._insert_macro_event("delay", f"{delay_ms}ms", delay_ms)
        name = Gdk.keyval_name(keyval) or f"Key({keycode})"
        self._insert_macro_event("key_down", name, keycode)
        return True

    def _on_macro_key_released(self, _ctrl, keyval: int, keycode: int, _state) -> None:
        if not self._recording_macro:
            return
        now = time.monotonic()
        delay_ms = int((now - self._last_record_ts) * 1000)
        self._last_record_ts = now
        if delay_ms >= 5:
            self._insert_macro_event("delay", f"{delay_ms}ms", delay_ms)
        name = Gdk.keyval_name(keyval) or f"Key({keycode})"
        self._insert_macro_event("key_up", name, keycode)

    def _insert_macro_event(self, kind: str, value: str, param: int) -> None:
        mac = self._current_macro()
        if mac is None:
            return
        mac.events.append(MacroEvent(kind=kind, value=value, param=param))
        self._rebuild_event_list()

    def _insert_click_sequence(self) -> None:
        self._insert_macro_event("mouse_down", "Left Button", 0)
        self._insert_macro_event("delay", "25ms", 25)
        self._insert_macro_event("mouse_up", "Left Button", 0)

    def _on_del_event(self, _b) -> None:
        mac = self._current_macro()
        row = self.event_list.get_selected_row()
        if mac and row is not None:
            mac.events.pop(row.get_index())
            self._rebuild_event_list()

    def _on_repeat_changed(self, *_args) -> None:
        mac = self._current_macro()
        if mac is None or self._rebuilding:
            return
        mac.repeat_mode = self.repeat_dd.get_selected()
        mac.repeat_count = int(self.repeat_spin.get_value())

    # --- Apply / Reset / Import / Export ---
    def _on_apply_clicked(self, _btn: Gtk.Button) -> None:
        saved_path = self.cfg.save()
        if not self.device.connected:
            self._refresh_device_status()
        if self.device.connected:
            try:
                self.device.apply_full_config(self.cfg, preserve_dpi=not self._dpi_stage_dirty)
                self._dpi_stage_dirty = False
                self._toast(f"Applied to mouse and saved to {saved_path}")
            except Exception as exc:
                self._toast(f"USB write failed: {exc}")
        else:
            self._toast(f"Saved locally ({saved_path}). Mouse not connected/writable.")

    def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
        self.cfg = VX6Config.default()
        self._sync_ui_from_config()
        self._toast("Reset to factory defaults (click Apply to write to mouse).")

    def _on_export_clicked(self, _btn: Gtk.Button) -> None:
        dlg = Gtk.FileDialog(title="Export VX6 Profile")
        dlg.set_initial_name("vx6_profile.json")
        dlg.save(self, None, self._finish_export)

    def _finish_export(self, dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            f = dlg.save_finish(res)
            if f:
                self.cfg.save(f.get_path())
                self._toast(f"Exported to {f.get_path()}")
        except Exception:
            pass

    def _on_import_clicked(self, _btn: Gtk.Button) -> None:
        dlg = Gtk.FileDialog(title="Import VX6 Profile (.json or Windows config.ini)")
        dlg.open(self, None, self._finish_import)

    def _finish_import(self, dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            f = dlg.open_finish(res)
            if f and f.get_path():
                p = f.get_path()
                if p.lower().endswith(".ini"):
                    self.cfg = VX6Config.import_ini(p)
                else:
                    self.cfg = VX6Config.load(p)
                self._sync_ui_from_config()
                self._toast(f"Imported {os.path.basename(p)}")
        except Exception as exc:
            self._toast(f"Import failed: {exc}")


class VX6Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id="com.fantech.vx6control")

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = VX6Window(self)
        win.present()


def run_cli(args: argparse.Namespace) -> int:
    cfg = VX6Config.load()
    if args.list_devices:
        devs = find_vx6_devices()
        if not devs:
            print("No Fantech Phantom II VX6 devices found.")
            return 1
        for d in devs:
            print(
                f"{d.hidraw_path}: {d.name} ({d.vid:04X}:{d.pid:04X}) "
                f"vendor_feature={d.has_vendor_feature} accessible={d.accessible}"
            )
        return 0

    dev = VX6Device()
    ok, msg = dev.open()
    print(msg)
    if not ok:
        return 1
    try:
        if args.profile is not None:
            cfg.current_profile = max(0, min(3, args.profile))
        if args.dpi_stage is not None:
            cfg.active_dpi_stage = max(0, min(5, args.dpi_stage))
        if args.led_mode is not None:
            cfg.led.mode = args.led_mode
        if args.brightness is not None:
            cfg.led.brightness = max(0, min(4, args.brightness))
        if args.apply:
            if (args.led_mode is not None or args.brightness is not None) and args.dpi_stage is None and args.profile is None:
                dev.apply_led_only(cfg)
            else:
                dev.apply_full_config(cfg, preserve_dpi=(args.dpi_stage is None))
            cfg.save()
            print("Configuration applied to mouse.")
        elif args.dpi_stage is not None:
            mask = sum((1 << i) for i, s in enumerate(cfg.dpi_stages) if s.enabled)
            dev.set_dpi_live(cfg.current_profile, cfg.active_dpi_stage, mask)
            cfg.save()
            print(f"DPI stage set to {cfg.active_dpi_stage + 1}.")
        elif args.led_mode is not None or args.brightness is not None:
            dev.set_led_live(cfg.led.mode, cfg.led.brightness, cfg.led.speed)
            cfg.save()
            print("LED updated.")
    finally:
        dev.close()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fantech Phantom II VX6 Linux Control")
    parser.add_argument("--cli", action="store_true", help="Run in headless CLI mode")
    parser.add_argument("--list-devices", action="store_true", help="List detected VX6 hidraw devices")
    parser.add_argument("--profile", type=int, help="Select profile (0=Office..3=Game III)")
    parser.add_argument("--dpi-stage", type=int, help="Select active DPI stage (0..5)")
    parser.add_argument("--led-mode", type=int, help="Set LED mode (1..16)")
    parser.add_argument("--brightness", type=int, help="Set LED brightness (0..4)")
    parser.add_argument("--apply", action="store_true", help="Write full saved config to mouse flash")
    ns, remaining = parser.parse_known_args(argv)

    if ns.cli or ns.list_devices:
        return run_cli(ns)

    app = VX6Application()
    return app.run([sys.argv[0], *remaining])


if __name__ == "__main__":
    raise SystemExit(main())
