from copy import deepcopy
from pathlib import Path
import re
import tkinter as tk
import unittest
from unittest.mock import Mock

from PIL import Image

from vaal_app import VaalAurasApp
from vaal_brand import logo_with_gaze
from vaal_config import (
    APP_DIR,
    APP_THEMES as CONFIG_APP_THEMES,
    DEFAULT_APP_THEME,
    DEFAULT_OVERLAY_THEME,
    DEFAULT_SETTINGS,
    OVERLAY_GRAPHICS,
    OVERLAY_THEME_MODULES,
    STAT_NAMES,
    app_theme_name,
    overlay_theme,
)
from vaal_debuff_tracking import DebuffTracker
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, encode_layout, select_layout_settings
from vaal_resources import Stat
from vaal_skills import _SkillCatalog
from vaal_theme import (
    APP_THEMES,
    APP_THEME_NAMES,
    get_app_theme,
    hex_to_rgba,
    render_header_backdrop,
    render_modern_canvas_backdrop,
    render_ornament_rail,
)


HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _luminance(hex_color: str) -> float:
    r, g, b, _ = hex_to_rgba(hex_color)
    channels = []
    for c in (r / 255.0, g / 255.0, b / 255.0):
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _walk_widgets(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk_widgets(child)


def _make_minimal_app(root):
    app = VaalAurasApp.__new__(VaalAurasApp)
    app.root = root
    app.settings = deepcopy(DEFAULT_SETTINGS)
    app.skill_catalog = _SkillCatalog("", (), "")
    app.stats = {name: Stat() for name in STAT_NAMES}
    app.status = "stopped"
    app._effect_trackers = {"buffs": DebuffTracker(), "debuffs": DebuffTracker()}
    app._effect_ui = {}
    app._effect_catalog_icons = {}
    app._effect_sound_names = {}
    app._effect_add_buttons = {}
    app.swatches = {}
    app.monitor_options = [{"left": 0, "top": 0, "width": 1920, "height": 1080}]
    app._cached_monitor = app.monitor_options[0]
    app.gpu_options = ()
    app.stop_event = None
    app._calibration_only = False
    app.overlay_test_mode = False
    app.save_job = None
    app._layout_controls = {}
    app._skill_cooldown_states = {}
    app._skill_counts = {}
    app._skill_glory = {}
    app._charm_views = ()
    app._flask_views = ()
    app._skill_slot_rects = {}
    app._drag_source = None
    app._drag_target = None
    app._bar_drag = None
    app._selected_bars = ("life",)
    app._inspected_bar = "life"
    app._selected_skill_elements = ()
    app._selected_effect_slots = ()
    app._preview_transform = (0, 0, 1.0)
    app._preview_fit_key = None
    app._preview_bars = {}
    app._preview_skill_rows = {}
    app._preview_hidden_bars = ()
    app._preview_effects = {}
    app._effect_slot_rects = {}
    app._icon_cache = {}
    app._swipe_cache = {}
    app._glow_cache = {}
    app._effect_glow_photos = {}
    app._effect_glow_layer = None
    app._effect_glow_failed = False
    app._sample_glow_start = 0.0
    app._cd_font_cache = {}
    app._skill_name_vars = {}
    app._skill_cd_vars = {}
    app._skill_key_labels = {}
    app._ui_dirty_counter = 0
    app._layout_version = 0
    app._last_ui_status = None
    app._last_preview_sig = None
    app._hotkeys = None
    app._schedule_save = Mock()
    app._apply_overlay_geometry = Mock()
    app._style()
    app._build_ui()
    app._sync_monitor_controls()
    return app


class AppThemeTests(unittest.TestCase):
    def test_five_themes_with_vaal_app_and_overlay_defaults(self):
        expected = ("Vaal", "Divinity", "Abyssal", "Kalguuran", "Modern")
        self.assertEqual(OVERLAY_GRAPHICS, expected)
        self.assertEqual(APP_THEME_NAMES, expected)
        self.assertEqual(CONFIG_APP_THEMES, expected)
        self.assertEqual(tuple(APP_THEMES), expected)
        self.assertIn("Modern", OVERLAY_GRAPHICS)
        self.assertIn("Modern", APP_THEMES)
        self.assertEqual(DEFAULT_OVERLAY_THEME, "Vaal")
        self.assertEqual(DEFAULT_APP_THEME, "Vaal")
        self.assertEqual(DEFAULT_SETTINGS["overlay_graphics"], "Vaal")
        self.assertEqual(DEFAULT_SETTINGS["app_theme"], "Vaal")

        color_fields = (
            "bg", "panel", "panel_2", "panel_3", "line", "panel_border", "panel_glow",
            "text", "muted", "accent", "accent_hi",
            "primary", "primary_hover", "primary_border", "primary_fg",
            "btn_hover", "btn_border", "green", "red", "blue", "ink",
            "grid_minor", "grid_major", "grid_axis",
            "reticle_outer", "reticle_mid", "reticle_inner", "corner_accent",
            "handle_light", "handle_outline", "grid_dim", "cursor_ring",
            "rail_bar", "rail_edge",
        )
        seen_signatures = set()
        for name, theme in APP_THEMES.items():
            with self.subTest(theme=name):
                self.assertEqual(theme.name, name)
                for field in color_fields:
                    self.assertRegex(getattr(theme, field), HEX_RE, f"{name}.{field}")
                seen_signatures.add((theme.bg, theme.panel, theme.accent, theme.primary))
                self.assertGreaterEqual(_contrast_ratio(theme.text, theme.panel), 7.0)
                self.assertGreaterEqual(_contrast_ratio(theme.text, theme.bg), 7.0)
                self.assertGreaterEqual(_contrast_ratio(theme.muted, theme.panel), 4.5)
                self.assertGreaterEqual(_contrast_ratio(theme.primary_fg, theme.primary), 4.5)
                self.assertGreaterEqual(_contrast_ratio(theme.accent, theme.panel), 4.5)
        self.assertEqual(len(seen_signatures), len(expected))
        for name in ("Vaal", "Divinity", "Abyssal", "Kalguuran"):
            self.assertEqual(APP_THEMES[name].title_font, "Georgia")
        self.assertEqual(APP_THEMES["Modern"].title_font, "Segoe UI")

    def test_ornament_rails_header_backdrops_and_themed_brand_art(self):
        rails = {}
        backdrops = {}
        orig_logo = Image.open(Path(APP_DIR) / "vaalauras_logo.png").convert("RGBA")
        orig_alpha = orig_logo.getchannel("A").tobytes()
        logos = {}
        wordmarks = {}

        for name, theme in APP_THEMES.items():
            with self.subTest(theme=name):
                banner = render_ornament_rail(theme, 320, 9)
                if name == "Modern":
                    self.assertIsNone(banner)
                else:
                    self.assertIsNotNone(banner)
                    self.assertEqual(banner.size, (320, 9))
                    rails[name] = banner.tobytes()

                header_bg = render_header_backdrop(theme, 720, 78)
                self.assertIsNotNone(header_bg)
                self.assertEqual(header_bg.size, (720, 78))
                wide_bg = render_header_backdrop(theme, 1800, 78)
                self.assertEqual(wide_bg.size, (1800, 78))
                if name == "Vaal":
                    # Wide Vaal header mirrors cleanly on pillar centers so the middle seam pillar matches the rest.
                    import numpy as np
                    band = np.asarray(wide_bg.convert("RGB"))[30:44, 900:1360, 0].mean(axis=0)
                    dark = band < 34
                    runs = []
                    start = None
                    for idx, val in enumerate(dark):
                        if val and start is None:
                            start = idx
                        elif not val and start is not None:
                            if idx - start >= 10:
                                runs.append(idx - start)
                            start = None
                    self.assertEqual(len(runs), 3)
                    self.assertLessEqual(max(runs) - min(runs), 2)
                backdrops[name] = header_bg.tobytes()

                logo = Image.open(Path(APP_DIR) / theme.logo_file).convert("RGBA")
                self.assertEqual(logo.size, (256, 256))
                # Exact outer silhouette shape preserved across every themed logo.
                self.assertEqual(logo.getchannel("A").tobytes(), orig_alpha)
                # Eye gaze (normal and full-circle twitch) and blink animations work cleanly on every themed logo.
                for gx, gy in ((8, -5), (-20, 0), (0, 19)):
                    gazed = logo_with_gaze(logo, gx, gy)
                    self.assertEqual(gazed.size, logo.size)
                    self.assertEqual(gazed.getchannel("A").tobytes(), orig_alpha)
                    self.assertNotEqual(gazed.tobytes(), logo.tobytes())
                blinked = logo_with_gaze(logo, -20, 0, blink=1.0)
                self.assertEqual(blinked.size, logo.size)
                self.assertEqual(blinked.getchannel("A").tobytes(), orig_alpha)
                self.assertNotEqual(blinked.tobytes(), gazed.tobytes())
                logos[name] = logo.tobytes()

                wordmark = Image.open(Path(APP_DIR) / theme.wordmark_file).convert("RGBA")
                self.assertEqual(wordmark.size, (800, 300))
                self.assertGreater(wordmark.getchannel("A").getextrema()[1], 200)
                wordmarks[name] = wordmark.tobytes()

        self.assertEqual(len(set(rails.values())), 4)
        self.assertEqual(len(set(backdrops.values())), 5)
        self.assertEqual(len(set(logos.values())), 5)
        self.assertEqual(len(set(wordmarks.values())), 5)

        modern_canvas = render_modern_canvas_backdrop(get_app_theme("Modern"), 320, 200)
        self.assertIsNotNone(modern_canvas)
        self.assertEqual(modern_canvas.size, (320, 200))
        self.assertGreater(len(set(modern_canvas.tobytes())), 8)

    def test_app_theme_settings_round_trip_including_modern(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        self.assertEqual(app._settings_from_data({})["app_theme"], "Vaal")
        self.assertEqual(app._settings_from_data({})["overlay_graphics"], "Vaal")
        self.assertEqual(app._settings_from_data({"app_theme": "Modern"})["app_theme"], "Modern")
        self.assertEqual(app._settings_from_data({"app_theme": "Unknown"})["app_theme"], "Vaal")
        self.assertEqual(app._settings_from_data({"overlay_graphics": "Modern"})["overlay_graphics"], "Modern")
        self.assertEqual(app._settings_from_data({"overlay_graphics": "Unknown"})["overlay_graphics"], "Vaal")
        for name in OVERLAY_GRAPHICS:
            self.assertEqual(app._settings_from_data({"app_theme": name})["app_theme"], name)
        self.assertEqual(app_theme_name({"app_theme": "Kalguuran"}), "Kalguuran")
        self.assertEqual(app_theme_name({"app_theme": "Modern"}), "Modern")
        self.assertEqual(app_theme_name({"app_theme": "Unknown"}), "Vaal")

        legacy = deepcopy(DEFAULT_SETTINGS)
        del legacy["app_theme"]
        decoded = decode_layout(encode_layout(legacy))
        self.assertNotIn("app_theme", decoded)

        current = deepcopy(DEFAULT_SETTINGS)
        incoming = deepcopy(DEFAULT_SETTINGS)
        current["app_theme"] = "Abyssal"
        incoming["app_theme"] = "Divinity"
        merged = select_layout_settings(current, incoming, IMPORT_SECTIONS)
        self.assertEqual(merged["app_theme"], "Abyssal")

    def test_wing_toggle_hidden_unless_divinity_and_live_theme_switching(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)

            self.assertEqual(app._settings_page, "Setup")
            self.assertEqual(app._settings_pages["Setup"].winfo_manager(), "pack")

            # Non-Setup tabs must no longer have a "Theme" label.
            for tab_name in ("Bars", "Skills", "Buffs", "Debuffs", "Utility", "Sounds"):
                labels = [
                    w.cget("text")
                    for w in _walk_widgets(app._settings_pages[tab_name])
                    if isinstance(w, tk.Label)
                ]
                self.assertNotIn("Theme", labels, f"Unexpected Theme picker still in {tab_name}")
                self.assertNotIn("Overlay theme", labels)

            # Setup tab exposes Overlay theme and App Theme with all 4 PoE2 themes.
            setup_labels = [
                w.cget("text")
                for w in _walk_widgets(app._settings_pages["Setup"])
                if isinstance(w, tk.Label)
            ]
            self.assertIn("Overlay theme", setup_labels)
            self.assertIn("App Theme", setup_labels)
            self.assertEqual(tuple(app.overlay_theme_combo["values"]), OVERLAY_GRAPHICS)
            self.assertEqual(tuple(app.app_theme_combo["values"]), OVERLAY_GRAPHICS)

            # Show wing ornaments is HIDDEN (unpacked) when overlay theme is not Divinity.
            app._select_settings_tab("Setup")
            self.assertEqual(app.divinity_wings_check.winfo_manager(), "")

            app.overlay_theme_combo.set("Divinity")
            app.overlay_theme_combo.event_generate("<<ComboboxSelected>>")
            self.assertEqual(app.settings["overlay_graphics"], "Divinity")
            self.assertEqual(app.settings["overlay_themes"], {})
            self.assertTrue(all(overlay_theme(app.settings, m) == "Divinity" for m in OVERLAY_THEME_MODULES))
            self.assertEqual(app.divinity_wings_check.winfo_manager(), "pack")

            app.overlay_theme_combo.set("Kalguuran")
            app.overlay_theme_combo.event_generate("<<ComboboxSelected>>")
            self.assertTrue(all(overlay_theme(app.settings, m) == "Kalguuran" for m in OVERLAY_THEME_MODULES))
            self.assertEqual(app.divinity_wings_check.winfo_manager(), "")

            wm_geometry = set()
            for target_theme in ("Modern", "Divinity", "Abyssal", "Kalguuran", "Vaal"):
                with self.subTest(app_theme=target_theme):
                    app.app_theme_combo.set(target_theme)
                    app.app_theme_combo.event_generate("<<ComboboxSelected>>")
                    expected = get_app_theme(target_theme)
                    self.assertEqual(app.settings["app_theme"], target_theme)
                    self.assertEqual(app._settings_page, "Setup")
                    self.assertEqual(app.root.cget("bg"), expected.bg)
                    self.assertEqual(app._settings_panel.cget("bg"), expected.panel)
                    self.assertEqual(len(app._settings_tab_dividers), 5)
                    for divider in app._settings_tab_dividers:
                        self.assertEqual(divider.cget("bg"), expected.panel_border)
                    self.assertEqual(app.preview.cget("bg"), expected.ink)
                    self.assertEqual(app.overlay_btn.cget("bg"), expected.primary)
                    for checkbox in (app._perf_enabled_chk, app._perf_overlay_chk):
                        self.assertEqual(checkbox.cget("bg"), expected.panel)
                        self.assertEqual(checkbox.cget("fg"), expected.text)
                        self.assertEqual(checkbox.cget("selectcolor"), expected.panel_2)
                        self.assertEqual(checkbox.cget("activeforeground"), expected.accent_hi)
                    # Social link buttons mount directly on the header canvas with no opaque backdrop bar between them.
                    for btn in (app.website_button, app.patreon_button, app.twitch_button, app.discord_button):
                        self.assertIs(btn.master, app._header_canvas)
                    # Every theme renders the logo and wordmark at the exact same size and aligned position.
                    fg_items = app._header_canvas.find_withtag("header_fg")
                    self.assertEqual(len(fg_items), 2)
                    wm_geometry.add((
                        tuple(tuple(app._header_canvas.coords(item)) for item in fg_items),
                        app._header_wordmark.width(),
                        app._header_wordmark.height(),
                    ))
                    self.assertEqual(app.app_theme_combo.get(), target_theme)
                    self.assertEqual(app._window_icons_theme, target_theme)
                    self.assertEqual(len(app._window_icons), 7)
                    self.assertEqual(len(app.monitor_combo["values"]), 1)

                    globe = app._website_icon(20, color=expected.text)
                    pixels = globe.get_flattened_data() if hasattr(globe, "get_flattened_data") else globe.getdata()
                    opaque = [px[:3] for px in pixels if px[3] > 200]
                    self.assertIn(hex_to_rgba(expected.text)[:3], opaque)
            self.assertEqual(len(wm_geometry), 1)

        finally:
            root.destroy()

    def test_unlock_mode_toolbar_uses_painted_theme_header_backdrop(self):
        from vaal_layout_editor import LayoutEditor

        root = tk.Tk()
        root.withdraw()
        try:
            monitor = {"left": 0, "top": 0, "width": 960, "height": 540}
            wm_geometry = set()
            for name in APP_THEME_NAMES:
                with self.subTest(theme=name):
                    theme = get_app_theme(name)
                    logo = Image.open(Path(APP_DIR) / theme.logo_file).convert("RGBA")
                    wordmark = Image.open(Path(APP_DIR) / theme.wordmark_file).convert("RGBA")
                    editor = LayoutEditor(
                        root, monitor, 1.0, 1.0, {}, {"life": "Life"},
                        lambda _anchors: ({"life": (100, 100, 180, 24)}, {}),
                        lambda _name: [], lambda _anchors: None, lambda _anchors: [],
                        set_icon_geometry=lambda *_a: None, logo=logo, wordmark=wordmark, theme=theme,
                    )
                    editor.window.update()
                    self.assertIs(editor.apply_button.master, editor.toolbar_header)
                    self.assertIs(editor.cancel_button.master, editor.toolbar_header)
                    self.assertIsNotNone(getattr(editor, "_toolbar_backdrop_photo", None))
                    self.assertIsNotNone(getattr(editor, "toolbar_logo", None))
                    self.assertIsNotNone(getattr(editor, "toolbar_wordmark", None))
                    wm_items = editor.toolbar_header.find_withtag("toolbar_wordmark")
                    self.assertEqual(len(wm_items), 1)
                    header_texts = {
                        editor.toolbar_header.itemcget(item, "text")
                        for item in editor.toolbar_header.find_all()
                        if editor.toolbar_header.type(item) == "text"
                    }
                    self.assertEqual(header_texts, set())
                    wm_geometry.add((
                        tuple(editor.toolbar_header.coords(wm_items[0])),
                        editor.toolbar_wordmark.width(),
                        editor.toolbar_wordmark.height(),
                    ))
                    editor.finish_intro()
                    editor.window.destroy()
            self.assertEqual(len(wm_geometry), 1)
        finally:
            root.destroy()

    def test_themed_color_picker_matches_all_app_themes_and_round_trips_colors(self):
        from vaal_color_picker import ThemedColorPicker, parse_hex_color

        self.assertEqual(parse_hex_color("#c83b35"), (200, 59, 53))
        self.assertEqual(parse_hex_color("2db7c4"), (45, 183, 196))
        self.assertEqual(parse_hex_color("not-a-color", "#112233"), (17, 34, 51))

        root = tk.Tk()
        root.withdraw()
        try:
            for name in APP_THEME_NAMES:
                with self.subTest(theme=name):
                    theme = get_app_theme(name)
                    picker = ThemedColorPicker(root, initial_color="#c83b35", title="Choose life color", theme=theme)
                    picker.window.update()
                    self.assertEqual(picker.window.cget("bg"), theme.bg)
                    self.assertEqual(picker.apply_btn.cget("bg"), theme.primary)
                    self.assertEqual(picker.hex_var.get(), "#C83B35")
                    self.assertEqual(picker.rgb_vars["r"].get(), "200")
                    self.assertEqual(picker.rgb_vars["g"].get(), "59")
                    self.assertEqual(picker.rgb_vars["b"].get(), "53")

                    picker.set_hex("#3d78d8")
                    self.assertEqual(picker.new_swatch.cget("bg"), "#3d78d8")
                    self.assertEqual(picker.rgb_vars["r"].get(), "61")
                    self.assertEqual(picker.rgb_vars["g"].get(), "120")
                    self.assertEqual(picker.rgb_vars["b"].get(), "216")

                    picker.confirm()
                    self.assertEqual(picker.result, "#3d78d8")

            cancel_picker = ThemedColorPicker(root, initial_color="#c83b35", theme=get_app_theme("Divinity"))
            cancel_picker.set_hex("#ffffff")
            cancel_picker.cancel()
            self.assertIsNone(cancel_picker.result)
        finally:
            root.destroy()

    def test_smooth_canvas_scroller_and_wide_slider_track(self):
        from vaal_theme import SmoothCanvasScroller

        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)
            self.assertGreaterEqual(app._scale_art[0].width(), 200)
            self.assertIsInstance(app._scroll_controller, SmoothCanvasScroller)
            self.assertIs(app._scroll_controller.canvas, app.scroll_canvas)

            # Rapid moveto calls coalesce cleanly and converge to the latest position.
            app._select_settings_tab("Skills")
            root.update_idletasks()
            scroller = app._scroll_controller
            scroller.yview("moveto", 0.25)
            scroller.yview("moveto", 0.45)
            scroller.yview("moveto", 0.60)
            self.assertIsNotNone(scroller._job)
            scroller._flush()
            lo, _hi = scroller.yview()
            self.assertGreater(lo, 0.3)

            # Switching tabs cancels any pending scroll timer and resets to top.
            scroller.scroll(3, "units")
            app._select_settings_tab("Bars")
            self.assertIsNone(scroller._job)
            self.assertEqual(scroller.yview()[0], 0.0)

            # Theme switch cleanly replaces the scroll controller without dangling timers.
            old_scroller = app._scroll_controller
            old_eye_anim = app._logo_eye_anim
            self.assertFalse(old_eye_anim._allow_twitch_lock)
            scroller.scroll(2, "units")
            app.settings["app_theme"] = "Abyssal"
            app._apply_app_theme()
            self.assertIsNone(old_scroller._job)
            self.assertTrue(old_eye_anim._stopped)
            self.assertIsNot(app._logo_eye_anim, old_eye_anim)
            self.assertIsNot(app._scroll_controller, old_scroller)
            self.assertIs(app._scroll_controller.canvas, app.scroll_canvas)
        finally:
            root.destroy()

    def test_eye_blink_and_unlock_mode_twitch_lock_controller(self):
        from vaal_brand import (
            BLINK_DURATION, TWITCH_BLINK_DURATION, TWITCH_INTERVAL_RANGE, TWITCH_LOCK_DURATION,
            TWITCH_PHASE_DURATION, TWITCH_TOTAL_DURATION, EyeAnimationController, blink_amount, build_twitch_sequence,
        )
        import math
        import random

        self.assertEqual(blink_amount(0.0), 0.0)
        self.assertEqual(blink_amount(1.0), 0.0)
        self.assertEqual(blink_amount(0.40), 1.0)
        self.assertGreater(blink_amount(0.15), 0.0)
        self.assertGreater(blink_amount(0.80), 0.0)
        self.assertGreaterEqual(TWITCH_INTERVAL_RANGE[0], 60.0)
        self.assertEqual(TWITCH_PHASE_DURATION, 2.0)
        self.assertEqual(TWITCH_BLINK_DURATION, 1.0)
        self.assertEqual(TWITCH_LOCK_DURATION, 2.0)
        self.assertEqual(TWITCH_TOTAL_DURATION, 5.0)

        # Twitch offsets must dart across the entire eye circle (including outer rim & all quadrants).
        seq = build_twitch_sequence(40, rng=random.Random(42))
        radii = [math.hypot(dx, dy) for dx, dy in seq]
        self.assertGreaterEqual(max(radii), 16.0)
        quadrants = {(dx >= 0, dy >= 0) for dx, dy in seq}
        self.assertEqual(len(quadrants), 4)

        root = tk.Tk()
        root.withdraw()
        try:
            rendered = []
            anim = EyeAnimationController(
                root,
                lambda dx, dy, b: rendered.append((dx, dy, b)),
                allow_twitch_lock=True,
                lock_target_fn=lambda: (4, 8),
            )
            anim.set_pointer_gaze(-6, 3)
            self.assertEqual(rendered[-1], (-6, 3, 0.0))

            # Natural blink preserves gaze and reaches full closure cleanly.
            anim.trigger_blink(now=10.0)
            self.assertEqual(anim.sample_state(BLINK_DURATION * 0.40), (-6, 3, 1.0, False))
            self.assertEqual(anim.sample_state(BLINK_DURATION + 0.01), (-6, 3, 0.0, True))

            # Very rare 5s sequence: 2s twitch -> 1s blink -> 2s dead-lock onto screen center.
            anim.trigger_twitch_lock(now=20.0)
            twitch_samples = [anim.sample_state(t)[:2] for t in (0.02, 0.45, 0.95, 1.45, 1.92)]
            self.assertGreaterEqual(len(set(twitch_samples)), 4)
            # Peak blink closes completely and switches aim to screen center.
            bx, by, bval, bdone = anim.sample_state(TWITCH_PHASE_DURATION + TWITCH_BLINK_DURATION * 0.45)
            self.assertEqual((bx, by, bval, bdone), (4, 8, 1.0, False))
            # During the 2-second uncomfortable lock, pointer movement is ignored.
            anim.set_pointer_gaze(-9, -9)
            self.assertEqual(
                anim.sample_state(TWITCH_PHASE_DURATION + TWITCH_BLINK_DURATION + 0.10),
                (4, 8, 0.0, False),
            )
            self.assertEqual(
                anim.sample_state(TWITCH_PHASE_DURATION + TWITCH_BLINK_DURATION + 1.90),
                (4, 8, 0.0, False),
            )
            # Once the 5s sequence completes, it releases cleanly back to live pointer gaze.
            self.assertEqual(anim.sample_state(TWITCH_TOTAL_DURATION + 0.01), (-9, -9, 0.0, True))
            anim.stop()
            self.assertTrue(anim._stopped)
            self.assertIsNone(anim._anim_job)
            self.assertIsNone(anim._blink_job)
            self.assertIsNone(anim._twitch_job)
            self.assertIsNone(anim._render_fn)
            self.assertIsNone(anim._lock_target_fn)
            self.assertIsNone(anim._widget)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
