from copy import deepcopy
from queue import SimpleQueue
import threading
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import numpy as np

from vaal_capture import _SkillRosterScan
from vaal_config import DEFAULT_SETTINGS, FILL_TEXTURES, STAT_NAMES, clean_resource_textures
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_overlay import ImageTk, _animate_resource_textures, _create_resource_bar, _resource_overflow_color, _update_resource_bar
from vaal_preview_layer import PreviewOpacityLayer
from vaal_resources import Stat, _HudLabel, _parse_number_pair, _read_labeled_resource, _read_native_resource_pair
from test_app_themes import _make_minimal_app, _walk_widgets
from test_resource_ink import _render_native_poe_strip


class CharacterSkillTests(unittest.TestCase):
    def test_live_scan_waits_for_repeated_reading(self):
        scan = _SkillRosterScan(0)
        self.assertFalse(scan.due(1, new_hud=False, request=None))
        self.assertTrue(scan.due(8, new_hud=False, request=None))
        first = {"Q": "Wrong skill", "E": "Raise Shield"}
        corrected = {"Q": "Blink", "E": "Raise Shield"}
        self.assertIsNone(scan.observe(first, 8))
        self.assertIsNone(scan.observe(corrected, 8.25))
        self.assertEqual(scan.observe(corrected, 8.5), corrected)
        request = object()
        self.assertFalse(scan.due(9, new_hud=False, request=request))
        self.assertTrue(scan.due(9.25, new_hud=False, request=request))
        self.assertIsNone(scan.observe({"Q": "Leap Slam"}, 9.25))
        self.assertEqual(scan.observe({"Q": "Leap Slam"}, 9.5), {"Q": "Leap Slam"})

    def test_live_scan_confirms_empty_slots_on_consecutive_frames(self):
        scan = _SkillRosterScan(0)
        self.assertIsNone(scan.observe({"E": ""}, 8))
        self.assertIsNone(scan.observe({}, 8.25))
        self.assertIsNone(scan.observe({"E": ""}, 8.5))
        self.assertEqual(scan.observe({"E": ""}, 8.75), {"E": ""})

    def test_focus_change_discards_pending_blanks_and_delays_rescan(self):
        scan = _SkillRosterScan(0)
        blank = {"E": ""}
        self.assertIsNone(scan.observe(blank, 8))
        scan.pause_for_focus(8.1)
        scan.pause_for_focus(9)
        request = object()
        self.assertFalse(scan.due(9, new_hud=True, request=request))
        self.assertFalse(scan.due(10.99, new_hud=False, request=request))
        self.assertTrue(scan.due(11, new_hud=False, request=request))
        self.assertIsNone(scan.observe(blank, 11))
        self.assertEqual(scan.observe(blank, 11.25), blank)

    def test_live_scan_waits_for_cooldowns_without_blocking_a_manual_rescan(self):
        scan = _SkillRosterScan(0)
        blank = {"E": ""}
        self.assertTrue(scan.due(8, new_hud=False, request=None))
        self.assertIsNone(scan.observe(blank, 8))
        self.assertFalse(scan.due(8.25, new_hud=False, request=None, cooldown_active=True))
        self.assertTrue(scan.due(9, new_hud=False, request=None))
        self.assertIsNone(scan.observe(blank, 9))
        self.assertEqual(scan.observe(blank, 9.25), blank)
        request = object()
        self.assertFalse(scan.due(10, new_hud=False, request=request, cooldown_active=True))
        self.assertTrue(scan.due(10.25, new_hud=False, request=request, cooldown_active=True))

    def test_confirmed_empty_slot_prompts_to_clear_only_its_assignment(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = _make_minimal_app(root)
        app.stop_event = threading.Event()
        e_slot = next(slot for slot in app.settings["skills"]["slots"] if slot["key"] == "E")
        q_slot = next(slot for slot in app.settings["skills"]["slots"] if slot["key"] == "Q")
        app._skill_name_vars[e_slot["id"]].set("Barrage")
        app._skill_cd_vars[e_slot["id"]].set("5")
        app._skill_name_vars[q_slot["id"]].set("Blink")
        app._skill_cd_vars[q_slot["id"]].set("4")
        q_key = q_slot.get("detect_id") or "Q"
        e_key = e_slot.get("detect_id") or "E"

        with patch("vaal_app.is_poe2_in_foreground", return_value=False):
            app._review_detected_skills(app.stop_event, {q_key: "Blink"})
            self.assertIsNone(getattr(app, "_skill_switch_prompt", None))
            empty = {q_key: "Blink", e_key: ""}
            app._review_detected_skills(app.stop_event, empty)
            prompt = app._skill_switch_prompt
            self.assertEqual(prompt.title(), "Empty skill slots detected")
            self.assertEqual((e_slot["name"], e_slot["cooldown"]), ("Barrage", 5.0))
            app._review_detected_skills(app.stop_event, {q_key: "Blink", e_key: "Barrage"})
            self.assertIsNone(app._skill_switch_prompt)
            app._review_detected_skills(app.stop_event, empty)
            reset = next(widget for widget in _walk_widgets(app._skill_switch_prompt)
                         if isinstance(widget, tk.Button) and widget.cget("text") == "Reset empty slots")
            reset.invoke()
            app._review_detected_skills(app.stop_event, empty)

        self.assertEqual((e_slot["key"], e_slot["name"], e_slot["icon"], e_slot["cooldown"]), ("E", "", "", 0.0))
        self.assertEqual((q_slot["name"], q_slot["cooldown"]), ("Blink", 4.0))
        self.assertIsNone(app._skill_switch_prompt)

    def test_character_prompt_keep_rescan_and_switch_layout(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = _make_minimal_app(root)
        app.stop_event = threading.Event()
        slot = app.settings["skills"]["slots"][0]
        slot.update(name="Blink", cooldown=4.0)
        key = slot.get("detect_id") or slot["key"]
        current = {key: "Blink"}
        detected = {key: "Leap Slam"}

        def press(window, label):
            next(widget for widget in _walk_widgets(window)
                 if isinstance(widget, tk.Button) and widget.cget("text") == label).invoke()

        with patch("vaal_app.is_poe2_in_foreground", return_value=False):
            app._review_detected_skills(app.stop_event, detected)
            prompt = app._skill_switch_prompt
            self.assertEqual(slot["name"], "Blink")
            app._review_detected_skills(app.stop_event, detected)
            self.assertIs(app._skill_switch_prompt, prompt)
            press(prompt, "Keep current")
            app._review_detected_skills(app.stop_event, detected)
            self.assertIsNone(app._skill_switch_prompt)

            app.messages = SimpleQueue()
            app.overlay = None
            app._update_status = Mock()
            app._cd_anim_sig = Mock(return_value=())
            app._effect_views = Mock(return_value=())
            app._update_perf_display = Mock()
            app.messages.put(("character_relogged", threading.Event()))
            app.messages.put(("skill_assignments", (app.stop_event, detected)))
            with patch.multiple("vaal_app", is_poe2_in_foreground=lambda: True, get_foreground_window=lambda: None):
                app._tick()
            self.assertIsNone(app._skill_switch_prompt)
            app.messages.put(("skill_assignments", (app.stop_event, {key: ""})))
            app._tick()
            self.assertIsNone(app._skill_switch_prompt)
            app.messages.put(("character_relogged", app.stop_event))
            app.messages.put(("skill_assignments", (app.stop_event, detected)))
            with patch.multiple("vaal_app", is_poe2_in_foreground=lambda: True, get_foreground_window=lambda: None):
                app._tick()
            self.assertIsNotNone(app._skill_switch_prompt)
            press(app._skill_switch_prompt, "Rescan abilities")
            request = app._skill_rescan_request
            self.assertIsNotNone(request)
            self.assertEqual(slot["name"], "Blink")
            with patch.object(app, "_prompt_reset_changed_cooldowns") as reset_prompt:
                app._accept_skill_rescan(request, detected)
                reset_prompt.assert_called_once()
            self.assertEqual(slot["name"], "Leap Slam")
            self.assertEqual(slot["cooldown"], 4.0)

            app.settings["layout_presets"]["1"] = {"name": "Other character"}
            app._apply_saved_layout = Mock()
            app._review_detected_skills(app.stop_event, current)
            press(app._skill_switch_prompt, "Switch layout")
            app._apply_saved_layout.assert_called_once_with({"name": "Other character"})


class OverflowControlTests(unittest.TestCase):
    def test_orb_fill_textures_animate_and_respect_the_fill_width(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        canvas = tk.Canvas(root)
        settings = deepcopy(DEFAULT_SETTINGS)
        for name, material in [(name, material) for name in STAT_NAMES for material in FILL_TEXTURES[1:]]:
            with self.subTest(name=name, material=material):
                settings["bar_styles"][name]["fill_texture"] = material
                settings["colors"][name] = "#3dd274"
                bar = _create_resource_bar(canvas, name, (2, 2, 180, 24), settings, 1, 1)
                _update_resource_bar(canvas, name, bar, {name: (50, 100)}, settings)
                bars = {name: bar}
                self.assertTrue(_animate_resource_textures(canvas, bars, 0))
                texture = bar["fill_texture"]
                photo = texture["photo"]
                first = ImageTk.getimage(photo)
                pixels = np.asarray(first)
                red, green, blue = pixels[pixels[:, :, 3] == 255, :3].mean(axis=0)
                self.assertGreater(green, max(red, blue))
                self.assertEqual(first.getchannel("A").getbbox()[2], bar["fill_rect"][2] // 2)
                items = canvas.find_all()
                if bar["overflow_id"] is not None:
                    self.assertLess(items.index(texture["item"]), items.index(bar["overflow_id"]))
                self.assertLess(items.index(texture["item"]), items.index(bar["text_id"]))
                self.assertTrue(_animate_resource_textures(canvas, bars, 1))
                self.assertNotEqual(first.tobytes(), ImageTk.getimage(photo).tobytes())
                _update_resource_bar(canvas, name, bar, {name: (0, 100)}, settings)
                self.assertFalse(_animate_resource_textures(canvas, bars, 2))
                settings["bar_styles"][name]["fill_texture"] = "Solid"
                solid = _create_resource_bar(canvas, name, (2, 2, 180, 24), settings, 1, 1)
                self.assertIsNone(solid["fill_texture"])

    def test_bars_controls_pick_and_reset_the_overflow_color(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = _make_minimal_app(root)
        app._select_settings_tab("Bars")
        self.assertFalse(app.bar_preview_overflow.get())
        with patch("vaal_controls.ask_themed_color", return_value="#123456"):
            app._pick_overflow_color()
        self.assertTrue(app.bar_preview_overflow.get())
        self.assertEqual(app.bar_overflow_color.cget("text"), "#123456")
        self.assertEqual(app.settings["bar_styles"]["life"]["overflow_color"], "#123456")
        app._reset_overflow_color()
        self.assertEqual(app.bar_overflow_color.cget("text"), "#CB170F")
        self.assertEqual(_resource_overflow_color(app.settings, "life"), "#cb170f")
        app.bar_overflow_texture.set("Still Flow")
        app._commit_overflow_texture()
        self.assertEqual(app.settings["bar_styles"]["life"]["overflow_texture"], "Still Flow")
        self.assertEqual(app.settings["bar_styles"]["mana"]["overflow_texture"], "Flowing")
        self.assertEqual(_resource_overflow_color(app.settings, "mana"), "#00b0ff")
        app._selected_bars = ("shield",)
        app._sync_bar_editor()
        self.assertFalse(app.bar_overflow_controls.winfo_manager())
        self.assertFalse(app.bar_preview_overflow.get())
        app._selected_bars = ("mana",)
        app._sync_bar_editor()
        self.assertEqual(app.bar_overflow_controls.winfo_manager(), "pack")
        self.assertEqual(app.bar_overflow_color.cget("text"), "#00B0FF")

    def test_other_resource_bars_cap_the_fill_and_do_not_create_overflow_items(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        canvas = tk.Canvas(root)
        settings = deepcopy(DEFAULT_SETTINGS)
        for name in ("shield", "ward", "spirit", "rage", "darkness"):
            with self.subTest(name=name):
                bar = _create_resource_bar(canvas, name, (2, 2, 180, 24), settings, 1, 1)
                _update_resource_bar(canvas, name, bar, {name: (150, 100)}, settings)
                self.assertIsNone(bar["overflow_id"])
                self.assertIsNone(bar["overflow_texture"])
                self.assertEqual(bar["last_state"][0], bar["fill_rect"][2])
                self.assertEqual(canvas.itemcget(bar["text_id"], "text"), "150 / 100")

    def test_texture_animates_on_a_translucent_preview_without_painting_below_maximum(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        preview = tk.Canvas(root)
        canvas = PreviewOpacityLayer(preview, 75)
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["show_text"] = False
        settings["bar_styles"]["life"]["overflow_texture"] = "Flowing"
        settings["bar_styles"]["life"]["fill_texture"] = "Solid"
        bar = _create_resource_bar(canvas, "life", (2, 2, 180, 18), settings, 1, 1)
        texture = bar["overflow_texture"]
        bars = {"life": bar}
        _update_resource_bar(canvas, "life", bar, {"life": (125, 100)}, settings)
        self.assertTrue(_animate_resource_textures(canvas, bars, 0))
        self.assertEqual(canvas.itemcget(texture["item"], "state"), "normal")
        photo = texture["photo"]
        pixels = ImageTk.getimage(photo)
        self.assertEqual(pixels.getpixel((0, pixels.height // 2))[3], 0)
        self.assertEqual(pixels.getpixel((pixels.width * 3 // 4, pixels.height // 2))[3], 255)
        canvas.paint(200, 40)
        before = ImageTk.getimage(canvas._photo).tobytes()
        self.assertTrue(_animate_resource_textures(canvas, bars, 1))
        self.assertIs(texture["photo"], photo)
        canvas.paint(200, 40)
        self.assertNotEqual(ImageTk.getimage(canvas._photo).tobytes(), before)
        _update_resource_bar(canvas, "life", bar, {"life": (95, 100)}, settings)
        self.assertFalse(_animate_resource_textures(canvas, bars, 2))
        self.assertEqual(canvas.itemcget(texture["item"], "state"), "hidden")

    def test_mana_overflow_starts_at_the_left_in_every_style(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["show_text"] = False
        canvas = tk.Canvas(root)
        for style in ("Solid", "Still Flow", "Flowing"):
            with self.subTest(style=style):
                settings["bar_styles"]["mana"]["overflow_texture"] = style
                bar = _create_resource_bar(canvas, "mana", (2, 2, 180, 18), settings, 1, 1)
                _update_resource_bar(canvas, "mana", bar, {"mana": (125, 100)}, settings)
                x, _, width, _ = bar["fill_rect"]
                xs = canvas.coords(bar["overflow_id"])[::2]
                self.assertEqual((min(xs), max(xs)), (x, x + width // 2))
                if bar["overflow_texture"] is not None:
                    _animate_resource_textures(canvas, {"mana": bar}, 0)
                    pixels = ImageTk.getimage(bar["overflow_texture"]["photo"])
                    self.assertEqual(pixels.getpixel((width // 4, pixels.height // 2))[3], 255)
                    self.assertEqual(pixels.getpixel((width * 3 // 4, pixels.height // 2))[3], 0)


class ResourceOverflowTests(unittest.TestCase):
    def test_ocr_and_confirmed_values_preserve_overflow(self):
        self.assertEqual(_parse_number_pair("1,500 / 1,000"), (1500, 1000))
        self.assertEqual(_parse_number_pair("3750 1000", prev_max=1000), (3750, 1000))
        self.assertIsNone(_parse_number_pair("5 / 0"))
        stat = Stat()
        self.assertTrue(stat.feed((1000, 1000), now=0))
        self.assertFalse(stat.feed((1500, 1000), now=0.1))
        self.assertTrue(stat.feed((1500, 1000), now=0.2))
        self.assertEqual((stat.cur, stat.max), (1500, 1000))

        bg = np.full((26, 128, 3), 23, dtype=np.uint8)
        full = _render_native_poe_strip("675/675", bg)
        _, _, _, _, digits, _ = _read_native_resource_pair(full, prev_max=675)
        label = _HudLabel("life", 13, 20, 12, digits)
        pair, (top, bottom, left, right), _ = _read_labeled_resource(None, full, label, [label], 128, 675)
        self.assertEqual(pair, (675, 675))
        overflow = _render_native_poe_strip("2,025/675", bg)
        pair, *_ = _read_native_resource_pair(overflow[top:bottom, left:right], prev_max=675)
        self.assertEqual(pair, (2025, 675))

    def test_single_fill_grows_from_right_and_displays_actual_percentage(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        style = settings["bar_styles"]["life"]
        style["text_format"] = "Both"
        canvas = Mock()
        info = {"rect": (0, 0, 100, 15), "fill_rect": (0, 0, 100, 15), "radius": 0,
                "fill_id": 1, "overflow_id": 2, "text_id": 3, "shadow_id": 4,
                "last_state": None, "last_label": None, "label_fit": None, "glyph_bounds": {}}

        def update(current):
            canvas.reset_mock()
            _update_resource_bar(canvas, "life", info, {"life": (current, 100)}, settings)

        update(125)
        canvas.itemconfigure.assert_any_call(1, fill="#d34f49", state="normal")
        canvas.itemconfigure.assert_any_call(2, fill="#cb170f", state="normal")
        coords = canvas.coords.call_args.args
        self.assertEqual(coords[0], 2)
        self.assertEqual((min(coords[1::2]), max(coords[1::2])), (50, 100))
        canvas.itemconfigure.assert_any_call(3, text="125 / 100 (125%)")
        style["overflow_color"] = "#806040"
        update(150)
        canvas.itemconfigure.assert_any_call(2, fill="#806040", state="normal")
        coords = canvas.coords.call_args.args
        self.assertEqual((min(coords[1::2]), max(coords[1::2])), (0, 100))
        update(200)
        self.assertEqual(info["last_state"], (100, "#d34f49", 100, "#806040"))
        canvas.itemconfigure.assert_any_call(3, text="200 / 100 (200%)")
        update(90)
        canvas.itemconfigure.assert_any_call(2, state="hidden")

    def test_custom_colors_follow_the_existing_bars_layout_switch(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_specific_config"]["bars"] = True
        settings["bar_styles"]["life"]["overflow_color"] = "#123456"
        settings["bar_styles"]["life"]["overflow_texture"] = "Still Flow"
        settings["bar_styles"]["life"]["fill_texture"] = "Nebula"
        preset = layout_snapshot(settings)
        target = deepcopy(DEFAULT_SETTINGS)
        apply_layout(target, preset)
        self.assertEqual(target["bar_styles"]["life"]["overflow_color"], "#cb170f")
        self.assertEqual(target["bar_styles"]["life"]["overflow_texture"], "Flowing")
        self.assertEqual(target["bar_styles"]["life"]["fill_texture"], "Currents")
        target["layout_specific_config"]["bars"] = True
        apply_layout(target, preset)
        self.assertEqual(target["bar_styles"]["life"]["overflow_color"], "#123456")
        self.assertEqual(target["bar_styles"]["life"]["overflow_texture"], "Still Flow")
        self.assertEqual(target["bar_styles"]["life"]["fill_texture"], "Nebula")

    def test_legacy_settings_keep_only_the_first_color_and_preserve_motion_preference(self):
        self.assertEqual(clean_resource_textures({
            "overflow_colors": {"1": "#ABCDEF", "2": "#123456"}, "overflow_texture": "Animated Facets",
            "fill_texture": "Animated Orb",
        }, "mana"), {"overflow_color": "#abcdef", "overflow_texture": "Flowing", "fill_texture": "Nebula"})
        self.assertEqual(clean_resource_textures({"overflow_colors": {"2": "#123456"}, "overflow_texture": "Faceted"}, "life"),
                         {"overflow_texture": "Still Flow"})
        self.assertEqual(clean_resource_textures({
            "overflow_color": "#123456", "overflow_texture": "Flowing", "fill_texture": "Nebula",
        }, "shield"), {"fill_texture": "Nebula"})
