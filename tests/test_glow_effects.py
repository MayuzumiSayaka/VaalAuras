import tkinter as tk
import unittest
from collections import OrderedDict
from copy import deepcopy
from unittest.mock import Mock, patch

from vaal_app import VaalAurasApp
from vaal_config import CD_GLOW_FRAMES, DEFAULT_SETTINGS, SAMPLE_VALUES
from vaal_debuff_rules import normalize_debuff_rules
from vaal_effect_glow import (
    DEFAULT_GLOW_STYLE, GLOW_STYLES, configured_glow_style, effect_glow_image, ready_glow_image, resource_glow_image,
)
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_layout_share import decode_layout, encode_layout, select_layout_settings
from vaal_overlay import ImageTk, OverlayRenderer, _EffectSlotView, _animate_resource_glows
from vaal_preview_layer import PreviewOpacityLayer


class GlowEffectTests(unittest.TestCase):
    def test_resource_glow_has_a_transparent_interior_and_follows_the_corners(self):
        for radius in (0, 5):
            first = resource_glow_image(250, 25, radius, (255, 70, 40), 0)
            later = resource_glow_image(250, 25, radius, (255, 70, 40), 17)
            alpha = first.getchannel("A")
            self.assertIsNone(alpha.crop((4, 4, 246, 21)).getbbox())
            self.assertEqual(alpha.getpixel((0, 0)) > 0, radius == 0)
            self.assertGreater(alpha.getpixel((125, 0)), 0)
            self.assertNotEqual(first.tobytes(), later.tobytes())
        modern = resource_glow_image(250, 25, 0, (80, 176, 255), 0, framed=False).getchannel("A")
        self.assertGreater(modern.getpixel((125, 0)), 0)
        self.assertIsNone(modern.crop((1, 1, 249, 24)).getbbox())

    def test_resource_glow_activates_at_the_threshold_and_clears_after_recovery(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings.update(life_low_glow=True, low_life=0.35, mana_low_glow=False)
        settings["colors"]["life_low_glow"] = "#ab20fe"
        bar = {"glow_item": 5, "glow_key": None, "glow_photo": None, "glow_radius": 4,
               "rect": (1, 1, 250, 25), "skin": None}
        mana = {**bar, "glow_item": 6}
        bars = {"life": bar, "mana": mana}
        values = {"life": (35, 100), "mana": (10, 100)}
        canvas = Mock()
        with patch("vaal_overlay.ImageTk") as image_tk, patch("vaal_overlay.resource_glow_image") as render:
            self.assertTrue(_animate_resource_glows(canvas, bars, values, settings, 7))
            render.assert_called_once_with(250, 25, 4, (171, 32, 254), 7, framed=False)
            canvas.itemconfigure.assert_called_with(5, state="normal")
            self.assertTrue(_animate_resource_glows(canvas, bars, values, settings, 8))
            image_tk.PhotoImage.return_value.paste.assert_called_once()
            for reading in ((36, 100), (None, None), (0, 0)):
                self.assertTrue(_animate_resource_glows(canvas, bars, values, settings, 8))
                self.assertFalse(_animate_resource_glows(canvas, bars, {"life": reading}, settings, 8))
                canvas.itemconfigure.assert_called_with(5, state="hidden")

    def test_three_icon_glows_have_distinct_animations_and_the_skill_glow_fades(self):
        skill_sprites, effect_sprites = set(), set()
        color = (255, 158, 60)
        for style in GLOW_STYLES[1:]:
            first = ready_glow_image(44, 44, color, 6, CD_GLOW_FRAMES, style)
            later = ready_glow_image(44, 44, color, 18, CD_GLOW_FRAMES, style)
            final = ready_glow_image(44, 44, color, CD_GLOW_FRAMES, CD_GLOW_FRAMES, style)
            first_effect = effect_glow_image(44, 44, color, 6, style)
            later_effect = effect_glow_image(44, 44, color, 30, style)
            self.assertNotEqual(first.tobytes(), later.tobytes())
            self.assertIsNone(final.getchannel("A").getbbox())
            self.assertNotEqual(first_effect.tobytes(), later_effect.tobytes())
            skill_sprites.add(first.tobytes())
            effect_sprites.add(first_effect.tobytes())
        self.assertEqual(len(skill_sprites), 3)
        self.assertEqual(len(effect_sprites), 3)

    def test_effect_glows_fit_the_icon_and_scale_the_inset_band(self):
        for style in GLOW_STYLES[1:]:
            widths = []
            for size in (22, 44, 88):
                with self.subTest(style=style, size=size):
                    image = effect_glow_image(size, size, (255, 84, 59), 20, style)
                    self.assertEqual(image.size, (size, size))
                    opacity = image.getchannel("A")
                    self.assertIsNone(opacity.crop((size // 3,) * 2 + (size * 2 // 3,) * 2).getbbox())
                    widths.append(sum(opacity.getpixel((size // 2, y)) > 12 for y in range(size // 2)))
            self.assertGreater(widths[0], 0)
            self.assertAlmostEqual(widths[2] / 2, widths[1], delta=1)
            self.assertAlmostEqual(widths[1] / 2, widths[0], delta=1)

    def test_preview_and_live_glow_sit_over_the_artwork_and_inside_the_slot(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        renderer._selected_effect_slots = ()
        renderer._effect_glow_photos = OrderedDict()
        for preview, slot, module, side in ((True, "buff_1", "buffs", 26), (False, "1", "debuffs", 74)):
            with self.subTest(preview=preview):
                canvas = PreviewOpacityLayer(tk.Canvas(root), 50) if preview else tk.Canvas(root)
                info = renderer._create_effect_slot(canvas, (6, 8, side, side), slot, preview=preview)
                info["view"] = _EffectSlotView(glow="#ff8040", glow_style="Glow 2")
                if preview:
                    self.assertTrue(renderer._animate_canvas_effect_glows(canvas, {slot: info}, 16))
                    canvas.paint(110, 110)
                    self.assertEqual(ImageTk.getimage(canvas._photo).getchannel("A").getextrema()[1], 128)
                else:
                    renderer._overlay_cache = {"canvases": {module: canvas},
                                               "effect_modules": {module: {slot: info}}}
                    self.assertTrue(renderer._render_effect_glows(16))
                items = canvas.find_all()
                self.assertLess(items.index(info["swipe"]), items.index(info["glow"]))
                self.assertLess(items.index(info["glow"]), items.index(info["timer"]))
                self.assertEqual(canvas.bbox(info["glow"]), (7, 9, 5 + side, 7 + side))

    def test_legacy_glows_keep_the_original_style(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        self.assertEqual(renderer._skill_glow_style({"show_early_glow": True}), DEFAULT_GLOW_STYLE)
        self.assertEqual(renderer._skill_glow_style({"show_early_glow": False}), "Off")
        self.assertEqual(renderer._skill_glow_style({"show_early_glow": True, "glow_style": "Off"}), "Off")
        rules = normalize_debuff_rules({
            "Burning": {"glow_enabled": True},
            "Ignited": {"glow_style": "Glow 3"},
            "Poisoned": {"glow_enabled": True, "glow_style": "Off", "glow": "#44ac70"},
        })
        self.assertEqual(configured_glow_style(rules["Burning"], rules["Burning"]["glow_enabled"]), DEFAULT_GLOW_STYLE)
        self.assertEqual(rules["Ignited"], {"glow_enabled": True, "glow_style": "Glow 3"})
        self.assertEqual(rules["Poisoned"], {"glow": "#44ac70"})

    def test_sample_values_and_glow_settings_survive_layout_reload(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_specific_config"].update(bars=True, skills=True, buffs=True, debuffs=True)
        settings["mana_low_glow"] = True
        settings["colors"]["mana_low_glow"] = "#28acd2"
        settings["skills"]["slots"][0]["glow_style"] = "Glow 2"
        settings["buffs"]["rules"] = {"Guard": {"glow_enabled": True, "glow_style": "Glow 3"}}
        settings["debuffs"]["rules"] = {"Ignited": {"glow_enabled": True, "glow_style": "Glow 2"}}

        normalized = app._settings_from_data(settings)
        app.settings = normalized
        sample = app._sample_resource_values()
        self.assertEqual(sample["life"], SAMPLE_VALUES["life"])
        self.assertLess(sample["mana"][0] / sample["mana"][1], settings["low_mana"])
        saved = layout_snapshot(normalized)
        restored = deepcopy(DEFAULT_SETTINGS)
        restored["layout_specific_config"].update(settings["layout_specific_config"])
        apply_layout(restored, saved)
        imported = select_layout_settings(
            DEFAULT_SETTINGS, app._settings_from_data(decode_layout(encode_layout(normalized))),
            {"bars", "skills", "buffs", "debuffs"},
        )
        for result in (normalized, restored, imported):
            self.assertTrue(result["mana_low_glow"])
            self.assertEqual(result["colors"]["mana_low_glow"], "#28acd2")
            self.assertEqual(result["skills"]["slots"][0]["glow_style"], "Glow 2")
            self.assertEqual(result["buffs"]["rules"]["Guard"]["glow_style"], "Glow 3")
            self.assertEqual(result["debuffs"]["rules"]["Ignited"]["glow_style"], "Glow 2")
