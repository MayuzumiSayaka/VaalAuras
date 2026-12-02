import unittest
from copy import deepcopy
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import vaal_hotkeys
from vaal_app import VaalAurasApp
from vaal_config import DEFAULT_SETTINGS
from vaal_hotkeys import DEFAULT_HOTKEYS, hotkey_from_event, hotkey_label, normalize_hotkeys
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, select_layout_settings
from vaal_linux import MOD1_MASK, SHIFT_MASK


class HotkeyTests(unittest.TestCase):
    def test_bindings_round_trip_with_ordered_modifiers_and_unique_defaults(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        settings = app._settings_with_presets({"hotkeys": {
            "overlay": "Alt + Ctrl + f", "activate": "F5", "visibility": "Ctrl+Shift+Alt+S",
        }})
        self.assertEqual(settings["hotkeys"], {**DEFAULT_HOTKEYS, "overlay": "Ctrl+Alt+F", "activate": "F5"})
        self.assertEqual(hotkey_label(settings["hotkeys"]["overlay"]), "Ctrl + Alt + F")
        self.assertEqual(normalize_hotkeys({"overlay": "Ctrl+2"}), DEFAULT_HOTKEYS)
        self.assertEqual(normalize_hotkeys({"overlay": "Ctrl+2", "visibility": "Ctrl+1"}), {
            **DEFAULT_HOTKEYS, "overlay": "Ctrl+2", "visibility": "Ctrl+1",
        })

    def test_previous_visibility_default_moves_to_ctrl_2_and_test_binding_is_removed(self):
        upgraded = normalize_hotkeys({"test_overlay": "Ctrl+2", "visibility": "Ctrl + s", "activate": "F5"})
        self.assertEqual(upgraded, {**DEFAULT_HOTKEYS, "visibility": "Ctrl+2", "activate": "F5"})
        self.assertEqual(normalize_hotkeys({"test_overlay": "Ctrl+2", "visibility": "F6"})["visibility"], "F6")
        self.assertEqual(normalize_hotkeys({"visibility": "Ctrl+S"})["visibility"], "Ctrl+S")

    def test_ctrl_2_registers_the_visibility_action(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app._toggle_overlay_visibility = Mock()
        with patch("vaal_app.create_global_hotkeys") as register:
            app._start_hotkeys(DEFAULT_HOTKEYS)

        self.assertEqual(register.call_args.kwargs["bindings"]["visibility"], "Ctrl+2")
        register.call_args.kwargs["visibility_action"]()
        app._toggle_overlay_visibility.assert_called_once_with()

    def test_ctrl_4_starts_or_requests_recalibration(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.stop_event = None
        app.start = Mock()
        app._hide_overlay = Mock()
        app.calibration_requested = Event()
        app.detection_note = Mock()
        with patch("vaal_app.create_global_hotkeys") as register:
            app._start_hotkeys(DEFAULT_HOTKEYS)

        (name, chord, action), = vaal_hotkeys._configured_actions(
            {"calibration": register.call_args.args[0]["calibration"]}, register.call_args.kwargs["bindings"], None, None,
        )
        self.assertEqual((name, chord), ("calibration", (("Ctrl",), "4")))
        action()
        app.start.assert_called_once_with(calibration_only=True)

        app.stop_event = Event()
        action()
        self.assertTrue(app.calibration_requested.is_set())
        app._hide_overlay.assert_called_once_with()

    def test_recalibration_does_not_override_an_existing_ctrl_4_binding(self):
        bindings = normalize_hotkeys({"activate": "Ctrl+4"})
        self.assertEqual(bindings["activate"], "Ctrl+4")
        self.assertEqual(bindings["calibration"], "Ctrl+5")
        self.assertEqual(normalize_hotkeys(bindings), bindings)

    def test_ctrl_y_applies_and_resets_the_temporary_skill_cooldown_modifier(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.settings["skills"]["enabled"] = True
        slot = app.settings["skills"]["slots"][0]
        slot.update(name="Fortifying Cry", cooldown=4.73)
        app.overlay = Mock()
        app.layout_editor = None
        app._layout_version = 0
        app._skill_cooldown_modifier_percent = 0.0
        app._skill_cooldown_multiplier = 1.0
        app._skill_cooldown_states = {}
        app._show_cooldown_modifier_input = Mock()
        app._show_hotkey_notice = Mock()
        with patch("vaal_app.create_global_hotkeys") as register:
            app._start_hotkeys(DEFAULT_HOTKEYS)
        self.assertEqual(register.call_args.kwargs["bindings"]["cooldown_modifier"], "Ctrl+Y")
        toggle = register.call_args.args[0]["cooldown_modifier"]
        with patch("vaal_app.is_poe2_in_foreground", return_value=True), \
                patch("vaal_app.get_foreground_window", return_value=42):
            toggle()
        game_window, apply = app._show_cooldown_modifier_input.call_args.args
        self.assertEqual(game_window, 42)
        for invalid in ("", "0", "-30", "100", "101", "nan", "inf"):
            self.assertIsNotNone(apply(invalid))
        self.assertEqual(app._layout_version, 0)

        monitor = {"width": 1920, "height": 1080}
        self.assertIsNone(apply("26"))
        layout = app._compute_scan_layout(monitor)
        self.assertAlmostEqual(layout["active_slots"][0][2], 6.39189189)
        self.assertTrue(layout["defer_skill_ready_glow"])
        self.assertEqual(slot["cooldown"], 4.73)
        toggle()
        self.assertEqual(app._skill_cooldown_modifier_percent, 0.0)
        layout = app._compute_scan_layout(monitor)
        self.assertEqual(layout["active_slots"][0][2], 4.73)
        self.assertFalse(layout["defer_skill_ready_glow"])
        self.assertEqual(app._layout_version, 2)
        app._show_hotkey_notice.assert_called_once_with("Skill cooldown modifier off")

    def test_cooldown_modifier_does_not_override_an_existing_ctrl_y_binding(self):
        bindings = normalize_hotkeys({"activate": "Ctrl+Y"})
        self.assertEqual(bindings["activate"], "Ctrl+Y")
        self.assertEqual(bindings["cooldown_modifier"], "Ctrl+Shift+Y")
        self.assertEqual(normalize_hotkeys(bindings), bindings)

    def test_live_tracking_hotkey_announces_only_successful_tracking_changes(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.stop_event = None
        app._calibration_only = False
        app._show_hotkey_notice = Mock()
        app.start = Mock()
        app.stop = Mock(side_effect=lambda: app.stop_event.set())

        app._toggle_overlay(notify=True)  # The previous worker is still stopping.
        app._show_hotkey_notice.assert_not_called()
        app.start.side_effect = lambda: setattr(app, "stop_event", Event())
        with patch("vaal_app.create_global_hotkeys") as register:
            app._start_hotkeys(DEFAULT_HOTKEYS)
        toggle = register.call_args.args[0]["overlay"]
        toggle()
        toggle()
        self.assertEqual(app._show_hotkey_notice.call_args_list,
                         [call("Live tracking enabled"), call("Live tracking disabled")])

        app._show_hotkey_notice.reset_mock()
        app._toggle_overlay()
        app._toggle_overlay()
        app._show_hotkey_notice.assert_not_called()

    def test_unlock_hotkey_announces_opening_the_layout_editor(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.layout_editor = None
        editor = Mock(visible=True)
        app._open_layout_editor = Mock(side_effect=lambda: setattr(app, "layout_editor", editor))
        app._show_hotkey_notice = Mock()
        with patch("vaal_app.is_poe2_in_foreground", side_effect=[False, True]):
            app._toggle_layout_editor_shortcut()
            app._toggle_layout_editor_shortcut()
            app._toggle_layout_editor_shortcut()
        app._open_layout_editor.assert_called_once_with()
        app._show_hotkey_notice.assert_called_once_with("Unlocked layout")
        editor.close.assert_called_once_with(True)

    def test_windows_capture_uses_the_unshifted_key_and_supports_alt(self):
        with patch.object(vaal_hotkeys.sys, "platform", "win32"):
            self.assertEqual(hotkey_from_event(SimpleNamespace(keysym="exclam", keycode=49, state=5)), "Ctrl+Shift+1")
            self.assertEqual(hotkey_from_event(SimpleNamespace(keysym="F4", keycode=0x73, state=0x20004)), "Ctrl+Alt+F4")
            self.assertIsNone(hotkey_from_event(SimpleNamespace(keysym="F4", keycode=0x73, state=0x20005)))
            self.assertIsNone(hotkey_from_event(SimpleNamespace(keysym="Control_L", keycode=0x11, state=0)))

    def test_windows_unlock_requires_exact_modifiers(self):
        native = Mock()
        held = {0x73, 0x10, 0x12}
        native.GetAsyncKeyState.side_effect = lambda code: 0x8000 if code in held else 0
        with patch.object(vaal_hotkeys, "_user32", native, create=True):
            self.assertTrue(vaal_hotkeys.windows_hotkey_pressed("Shift+Alt+F4"))
            self.assertFalse(vaal_hotkeys.windows_hotkey_pressed("Alt+F4"))
            self.assertFalse(vaal_hotkeys.windows_hotkey_pressed("Shift+Alt+F3"))

    def test_unavailable_rebind_restores_the_old_listener_and_binding(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = {"hotkeys": DEFAULT_HOTKEYS.copy()}
        old_listener = app._hotkeys = Mock(unavailable=())
        conflicting_listener = Mock(unavailable=("overlay",))
        restored_listener = Mock(unavailable=())
        new_listener = Mock(unavailable=())
        app._schedule_save = Mock()
        with patch("vaal_app.create_global_hotkeys", side_effect=[conflicting_listener, restored_listener, new_listener]):
            app._begin_hotkey_capture()
            old_listener.close.assert_called_once_with()
            self.assertIn("unavailable", app._finish_hotkey_capture("overlay", "Ctrl+F4"))
            conflicting_listener.close.assert_called_once_with()
            self.assertIs(app._hotkeys, restored_listener)
            self.assertEqual(app.settings["hotkeys"], DEFAULT_HOTKEYS)
            app._schedule_save.assert_not_called()
            app._begin_hotkey_capture()
            self.assertIsNone(app._finish_hotkey_capture("overlay", "Shift+Alt+F6"))
            self.assertEqual(app.settings["hotkeys"]["overlay"], "Shift+Alt+F6")
            self.assertIs(app._hotkeys, new_listener)
            app._schedule_save.assert_called_once_with()

    def test_x11_registers_the_configured_key_with_both_modifiers(self):
        x11 = Mock()
        x11.XStringToKeysym.return_value = 0xFFC6
        x11.XKeysymToKeycode.return_value = 75
        bindings = {**DEFAULT_HOTKEYS, "unlock": "Shift+Alt+F9"}
        with (patch.object(vaal_hotkeys, "load_x11", return_value=(x11, None)),
              patch.object(vaal_hotkeys.select, "select", side_effect=OSError)):
            listener = vaal_hotkeys.X11Hotkeys({}, bindings=bindings, unlock_action=Mock())
            listener.close()

        self.assertEqual(listener.unavailable, ())
        x11.XStringToKeysym.assert_called_once_with(b"F9")
        self.assertEqual({call.args[2] for call in x11.XGrabKey.call_args_list},
                         {SHIFT_MASK | MOD1_MASK | mask for mask in vaal_hotkeys._X11_LOCK_MASKS})
        self.assertEqual(x11.XUngrabKey.call_count, 4)

    def test_hotkey_customizations_remain_local_when_sharing_layouts(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["hotkeys"]["activate"] = "F9"
        app = VaalAurasApp.__new__(VaalAurasApp)
        app._layout_share_settings = Mock(return_value=deepcopy(settings))
        menu = Mock()
        app._open_layout_export(menu, None)
        incoming = decode_layout(menu.share_layout.call_args.kwargs["code"])
        self.assertNotIn("hotkeys", incoming)
        incoming["hotkeys"] = DEFAULT_HOTKEYS
        self.assertEqual(select_layout_settings(settings, incoming, IMPORT_SECTIONS)["hotkeys"], settings["hotkeys"])


if __name__ == "__main__":
    unittest.main()
