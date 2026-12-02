from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

import numpy as np

from vaal_app import VaalAurasApp
from vaal_config import DEFAULT_SETTINGS, FLASK_SLOT_KEYS, OVERLAY_GRAPHICS
from vaal_flasks import (
    FlaskDetector, FlaskView, _FILL_BOTTOM_Y, _FILL_SPAN, _NATIVE_BOX, _SLOT_H, _SLOT_W,
    _flask_catalog, flask_capture_box, sample_flasks,
)
from vaal_hud_layout import _editable_layout, _flask_slots, _set_effect_geometry, divinity_wing_layout
from vaal_layout_editor import LayoutEditor
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, encode_layout, select_layout_settings
from vaal_overlay import OverlayRenderer
from vaal_overlay_style import overlay_frame


def _paint_flask(frame, slot, template, fill):
    ox = 4 if slot == 0 else 53
    oy = 4
    spr = template.bgr.copy()
    cut_y = int(round(_FILL_BOTTOM_Y - fill * _FILL_SPAN))
    liq_mask = np.zeros((_SLOT_H, _SLOT_W), dtype=bool)
    for ry, mask, _ in template.row_ref:
        liq_mask[ry] = mask
    empty_liq = liq_mask.copy()
    empty_liq[max(0, cut_y):, :] = False
    spr[empty_liq] = (27, 28, 29)
    alpha = template.full_mask > 0
    patch = frame[oy:oy + _SLOT_H, ox:ox + _SLOT_W]
    patch[alpha] = spr[alpha]


class FlaskTests(unittest.TestCase):
    def test_catalog_contains_all_24_poe2_flasks_and_detects_fill_accurately(self):
        catalog = _flask_catalog()
        self.assertEqual(len(catalog["life"]), 12)
        self.assertEqual(len(catalog["mana"]), 12)

        width, height = _NATIVE_BOX[2] - _NATIVE_BOX[0], _NATIVE_BOX[3] - _NATIVE_BOX[1]
        for life_tmpl, mana_tmpl in zip(catalog["life"], catalog["mana"]):
            for fill in (0.0, 0.25, 0.50, 0.75, 1.0):
                frame = np.full((height, width, 3), (28, 25, 27), dtype=np.uint8)
                _paint_flask(frame, 0, life_tmpl, fill)
                _paint_flask(frame, 1, mana_tmpl, fill)
                detector = FlaskDetector()
                life_view, mana_view = detector.detect(frame)
                for tmpl, view in ((life_tmpl, life_view), (mana_tmpl, mana_view)):
                    with self.subTest(flask=tmpl.name, fill=fill):
                        self.assertIsNotNone(view)
                        self.assertEqual(view.name, tmpl.name)
                        cut_y = int(round(_FILL_BOTTOM_Y - fill * _FILL_SPAN))
                        expected = 1.0 if cut_y <= tmpl.vis_top else (0.0 if cut_y > tmpl.vis_bot else fill)
                        self.assertAlmostEqual(view.fill, expected, delta=0.05)
                        self.assertEqual(view.usable, view.fill > 0.0)

    def test_empty_slot_cache_reuse_and_cursor_resilience(self):
        catalog = _flask_catalog()
        life_tmpl = next(item for item in catalog["life"] if item.name == "Ultimate Life Flask")
        mana_tmpl = next(item for item in catalog["mana"] if item.name == "Ultimate Mana Flask")
        width, height = _NATIVE_BOX[2] - _NATIVE_BOX[0], _NATIVE_BOX[3] - _NATIVE_BOX[1]
        frame = np.full((height, width, 3), (28, 25, 27), dtype=np.uint8)
        _paint_flask(frame, 0, life_tmpl, 1.0)
        _paint_flask(frame, 1, mana_tmpl, 0.40)

        detector = FlaskDetector()
        first = detector.detect(frame)
        self.assertEqual(first[0].name, "Ultimate Life Flask")
        self.assertEqual(first[0].fill, 1.0)
        self.assertEqual(first[1].name, "Ultimate Mana Flask")
        self.assertAlmostEqual(first[1].fill, 0.40, delta=0.03)

        # Steady state must not re-run template matching when hardware is unchanged.
        with patch("vaal_flasks._identify_flask") as identify:
            second = detector.detect(frame)
            self.assertEqual(second, first)
            identify.assert_not_called()

        # Paint a white mouse cursor over the right edge of the Mana flask.
        hovered = frame.copy()
        hovered[48:74, 80:94] = 235
        hovered_view = detector.detect(hovered)[1]
        self.assertIsNotNone(hovered_view)
        self.assertEqual(hovered_view.name, "Ultimate Mana Flask")
        self.assertAlmostEqual(hovered_view.fill, 0.40, delta=0.04)

        # A dark tooltip covering the top half of the Life flask holds its previous reading.
        occluded = frame.copy()
        occluded[:45, :48] = 8
        self.assertEqual(detector.detect(occluded)[0], first[0])

        # Unequipping the Mana slot returns None after two clean empty frames.
        unequipped = frame.copy()
        unequipped[:, 49:] = (28, 25, 27)
        detector.detect(unequipped)
        after = detector.detect(unequipped)
        self.assertIsNotNone(after[0])
        self.assertIsNone(after[1])

    def test_generic_fallback_handles_unknown_flask_art(self):
        width, height = _NATIVE_BOX[2] - _NATIVE_BOX[0], _NATIVE_BOX[3] - _NATIVE_BOX[1]
        frame = np.full((height, width, 3), (28, 25, 27), dtype=np.uint8)
        # Draw a synthetic unknown red cylinder (50% full) in slot 0 and blue cylinder (25% full) in slot 1.
        frame[53:83, 12:38] = (20, 22, 195)
        frame[68:83, 61:87] = (210, 35, 18)
        detector = FlaskDetector()
        life_view, mana_view = detector.detect(frame)
        self.assertIsNotNone(life_view)
        self.assertIsNotNone(mana_view)
        self.assertAlmostEqual(life_view.fill, 0.50, delta=0.08)
        self.assertAlmostEqual(mana_view.fill, 0.25, delta=0.08)

    def test_native_capture_box_scales_from_bottom_left_hud(self):
        self.assertEqual(flask_capture_box(1080), (235, 971, 335, 1066))
        self.assertEqual(flask_capture_box(2160), (470, 1942, 670, 2132))

    def test_unanchored_flask_layout_places_life_left_and_mana_right_of_left_bars(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["flasks"]["orientation"] = "Vertical"
        settings["layout_anchors"].clear()
        settings["bar_positions"].clear()
        bars, _, _, icons, parents = _editable_layout(settings)
        life_rect = icons["flask_life"]
        mana_rect = icons["flask_mana"]
        left_edge = min(bars[name][0] for name in ("ward", "shield", "life"))
        top_edge = min(bars[name][1] for name in ("ward", "shield", "life"))
        bottom_edge = max(bars[name][1] + bars[name][3] for name in ("ward", "shield", "life"))

        # Life flask is on the left, Mana flask is on the right, keeping base 6 px gap on non-Divinity themes.
        self.assertLess(life_rect[0], mana_rect[0])
        self.assertEqual(left_edge - (mana_rect[0] + mana_rect[2]), 6)
        self.assertEqual(life_rect[1], mana_rect[1])
        self.assertEqual(2 * life_rect[1] + life_rect[3], top_edge + bottom_edge)
        self.assertEqual(parents["flask_mana"], "flask_life")
        self.assertFalse(_flask_slots({"show_flasks": False}, bars))

        # Switching to Divinity with wings shifts flasks left just enough to clear the left-side wing.
        div_settings = deepcopy(settings)
        div_settings["overlay_graphics"] = "Divinity"
        div_settings["show_divinity_wings"] = True
        div_bars, _, _, div_icons, _ = _editable_layout(div_settings)
        wings = dict(divinity_wing_layout(div_settings, div_bars))
        wing_left = wings["wing_left"]
        div_mana = div_icons["flask_mana"]
        self.assertLess(div_mana[0] + div_mana[2], wing_left[0])
        self.assertLess(div_mana[0], mana_rect[0])

        # Turning wings off in Divinity restores the base 6 px gap.
        div_settings["show_divinity_wings"] = False
        no_wing_bars, _, _, no_wing_icons, _ = _editable_layout(div_settings)
        no_wing_left = min(no_wing_bars[name][0] for name in ("ward", "shield", "life"))
        self.assertEqual(no_wing_left - (no_wing_icons["flask_mana"][0] + no_wing_icons["flask_mana"][2]), 6)

    def test_flask_resize_reflow_presets_and_selective_import(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["flasks"]["orientation"] = "Vertical"
        settings["layout_anchors"].clear()
        settings["flasks"]["positions"] = {"life": {"x": -450, "y": 10}, "mana": {"x": -200, "y": 40}}
        _set_effect_geometry(settings, "flasks", "width", 24)
        _set_effect_geometry(settings, "flasks", "height", 76)
        _set_effect_geometry(settings, "flasks", "gap", 6)

        saved = layout_snapshot(settings)
        applied = deepcopy(DEFAULT_SETTINGS)
        apply_layout(applied, saved)
        _, _, _, slots, _ = _editable_layout(applied)
        self.assertEqual(slots["flask_life"], (-450, 10, 24, 76))
        self.assertEqual(slots["flask_mana"], (-420, 10, 24, 76))

        # Selective import without positioning preserves flask geometry but updates appearance/colors.
        incoming = deepcopy(DEFAULT_SETTINGS)
        incoming["show_flasks"] = False
        incoming["flasks"].update(width=30, height=90, border="Square", show_text=True)
        incoming["colors"]["flask_mana"] = "#1144ee"
        merged = select_layout_settings(applied, incoming, {"flasks"})
        self.assertFalse(merged["show_flasks"])
        self.assertEqual(merged["flasks"]["border"], "Square")
        self.assertTrue(merged["flasks"]["show_text"])
        self.assertEqual(merged["flasks"]["width"], 24)
        self.assertEqual(merged["colors"]["flask_mana"], "#1144ee")
        self.assertEqual(select_layout_settings(applied, incoming, IMPORT_SECTIONS), incoming)

        # Legacy v17 layout codes without flask fields still decode cleanly.
        legacy = deepcopy(DEFAULT_SETTINGS)
        legacy["config_version"] = 17
        legacy.pop("show_flasks")
        legacy.pop("flasks")
        decoded = decode_layout(encode_layout(legacy))
        app = VaalAurasApp.__new__(VaalAurasApp)
        normalized = app._settings_from_data(decoded)
        self.assertTrue(normalized["show_flasks"])
        self.assertEqual(normalized["flasks"], DEFAULT_SETTINGS["flasks"])

    def test_unlock_moves_only_selected_flask_bar(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        editor = LayoutEditor.__new__(LayoutEditor)
        editor.screen = (0, 0, 1920, 1080)
        editor.sx = editor.sy = 1
        editor.anchors = {}
        editor.selected = "flask_life"
        editor.group = ["flask_life"]

        def draw():
            _, _, _, slots, editor.parents = _editable_layout(settings, anchors=editor.anchors)
            editor.rects = {key: (x + settings["center_x"], y + settings["frame_y"], w, h)
                            for key, (x, y, w, h) in slots.items()}

        editor.draw = draw
        draw()
        before = editor.rects
        lx, ly, lw, lh = before["flask_life"]
        editor.move_to(lx - 20, ly + 15)
        self.assertEqual(editor.rects["flask_life"], (lx - 20, ly + 15, lw, lh))
        self.assertEqual(editor.rects["flask_mana"], before["flask_mana"])

    def test_themed_flask_frames_and_vertical_bar_rendering(self):
        for theme in tuple(t for t in OVERLAY_GRAPHICS if t != "Modern"):
            with self.subTest(theme=theme):
                frame = overlay_frame(20, 64, theme, "flask", radius=4)
                self.assertEqual(frame.size, (20, 64))
                self.assertLess(frame.getpixel((10, 32))[3], 24)
                self.assertGreater(frame.getpixel((0, 32))[3], 190)

        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        renderer.settings["overlay_graphics"] = "Modern"
        renderer.settings["flasks"].update(border="Square", orientation="Vertical")
        renderer._selected_effect_slots = ()
        canvas = Mock()
        rects = {"flask_life": (10, 20, 20, 62), "flask_mana": (34, 20, 20, 62)}
        bars = renderer._create_flask_bars(canvas, rects, 0, 0, 1.0, 1.0)
        self.assertTrue(all(bar["skin"] is None and bar["frame"] is not None for bar in bars))
        renderer._update_flask_bars(canvas, bars, (FlaskView("Ultimate Life Flask", 0.50, True), None))
        # Life fill grows from bottom of fill_rect (y=21, h=60 -> bottom=81, 50% fill -> y=51..81).
        coords = canvas.coords.call_args.args[1:]
        ys = coords[1::2]
        self.assertEqual(min(ys), 51)
        self.assertEqual(max(ys), 81)
        # Sample flasks helper returns two valid views.
        self.assertEqual(len(sample_flasks()), len(FLASK_SLOT_KEYS))
