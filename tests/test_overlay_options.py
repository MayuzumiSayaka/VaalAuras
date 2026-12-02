import tempfile
import tkinter as tk
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, call

import numpy as np
from PIL import ImageTk

from vaal_app import VaalAurasApp
from vaal_capture import _skill_row_is_gray
from vaal_config import DEFAULT_SETTINGS, EFFECT_SLOT_KEYS, FLASK_SLOT_KEYS, RESOURCE_CONDITIONAL_COLOR_KEYS
from vaal_flasks import FlaskView
from vaal_hud_layout import _editable_layout
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_layout_share import decode_layout, encode_layout, select_layout_settings
from vaal_overlay import OverlayRenderer, _overlay_layer_plan, _update_resource_bar
from vaal_preview_layer import PreviewOpacityLayer
from vaal_watchdog import ClientAreaLog, _area_event
from test_app_themes import _make_minimal_app


PREFIX = b"2026/11/20 11:00:00 120 a4 [INFO Client 100] "


def generated(area):
    return PREFIX + b'Generating level 65 area "' + area + b'" with seed 1\n'


def loaded(name):
    return PREFIX + b"[LOADING SCREEN] (" + name + b") Duration = 0.05\n"


class OverlayOptionTests(unittest.TestCase):
    def test_town_ids_and_names_are_recognized_without_hiding_simulacrum(self):
        towns = (
            (b"G1_town", b"Clearfell Encampment"),
            (b"G2_town", b"The Ardura Caravan"),
            (b"G3_town", b"Ziggurat Encampment"),
            (b"G4_town", b"Kingsmarch"),
            (b"P1_Town", b"The Refuge"),
            (b"P2_Town", b"The Khari Bazaar"),
            (b"P3_Town", b"The Glade"),
            (b"G_Endgame_Town", b"The Ziggurat Refuge"),
        )
        for area, name in towns:
            with self.subTest(area=area):
                self.assertEqual(_area_event(generated(area)), (True, True, False))
                self.assertEqual(_area_event(loaded(name)), (True, False, True))
        for area in (b"Delirium_Act1Town", b"Delirium_Act1Town_Quest", b"G1_2"):
            self.assertEqual(_area_event(generated(area)), (False, True, False))
        self.assertEqual(_area_event(generated(b"HideoutShores")), (True, True, False))

    def test_area_log_loads_existing_town_and_updates_when_the_player_leaves(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Client.txt"
            path.write_bytes(generated(b"G1_town") + loaded(b"Localized town name"))
            log = ClientAreaLog((path,))
            self.assertIs(log.in_safe_area(1), True)
            with path.open("ab") as file:
                file.write(PREFIX + b"[SCENE] Set Source [Atlas]\n")
            self.assertIs(log.in_safe_area(2), True)
            with path.open("ab") as file:
                file.write(generated(b"Delirium_Act1Town") + loaded(b"Simulacrum of Delusion"))
            self.assertIs(log.in_safe_area(3), False)
            with path.open("ab") as file:
                file.write(generated(b"P3_Town"))
            self.assertIs(log.in_safe_area(4), True)
            with path.open("ab") as file:
                file.write(loaded(b"Localized glade name"))
            self.assertIs(log.in_safe_area(5), True)
            with path.open("ab") as file:
                file.write(loaded(b"The Hunting Grounds"))
            self.assertIs(log.in_safe_area(6), False)
            self.assertEqual(log.load_revision, 3)

    def test_area_log_distinguishes_character_selection_from_area_loads(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Client.txt"
            path.write_bytes(PREFIX + b"[SCENE] Set Source [Act 1]\n" + loaded(b"Clearfell Encampment"))
            log = ClientAreaLog((path,))
            self.assertIs(log.in_safe_area(1), True)
            self.assertEqual(log.character_menu_revision, 0)
            with path.open("ab") as file:
                file.write(PREFIX + b"[SCENE] Set Source [Atlas]\n")
                file.write(PREFIX + b"[SCENE] Set Source [(null)]\n")
                file.write(loaded(b"Clearfell Encampment"))
            self.assertIs(log.in_safe_area(2), True)
            self.assertEqual(log.character_menu_revision, 0)
            with path.open("ab") as file:
                file.write(PREFIX + b"[SCENE] Set Source [Act 4]\n")
                file.write(loaded(b"Clearfell Encampment"))
            self.assertIs(log.in_safe_area(3), True)
            self.assertEqual(log.character_menu_revision, 1)
            self.assertIs(log.in_safe_area(4), True)
            self.assertEqual(log.character_menu_revision, 1)

    def test_gray_row_requires_three_textured_icons_and_no_colored_icon(self):
        boxes = [(index * 44, 0, (index + 1) * 44, 44) for index in range(5)]
        area = (0, 0, 220, 44)
        frame = np.zeros((44, 220, 3), dtype=np.uint8)
        stripe = np.linspace(40, 140, 44, dtype=np.uint8)[None, :, None]
        for left, _, right, _ in boxes[:2]:
            frame[:, left:right, :] = stripe
        self.assertFalse(_skill_row_is_gray(frame, area, boxes))
        frame[:, 88:132, :] = stripe
        self.assertTrue(_skill_row_is_gray(frame, area, boxes))
        frame[:, 44:88, 0] += 50
        self.assertFalse(_skill_row_is_gray(frame, area, boxes))

    def test_visibility_shortcut_toggles_manual_override_and_returns_to_automatic(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.overlay, app.layout_editor = Mock(), None
        app.overlay_test_mode = False
        app._in_safe_area, app._skill_bar_gray = True, False
        app._overlay_visibility_override = None
        app._hide_overlay = Mock()
        app._show_hotkey_notice = Mock()
        self.assertFalse(app._automatic_overlay_visibility())
        app._toggle_overlay_visibility()
        self.assertIs(app._overlay_visibility_override, True)
        app._toggle_overlay_visibility()
        self.assertIsNone(app._overlay_visibility_override)
        app._hide_overlay.assert_called_once()
        app._in_safe_area, app._skill_bar_gray = False, True
        self.assertFalse(app._automatic_overlay_visibility())
        app.settings["show_overlay_in_hideouts"] = True
        self.assertTrue(app._automatic_overlay_visibility())
        app._toggle_overlay_visibility()
        self.assertIs(app._overlay_visibility_override, False)
        self.assertEqual(app._show_hotkey_notice.call_args_list,
                         [call("Overlay shown"), call("Overlay hidden"), call("Overlay hidden")])

    def test_preview_composites_a_module_before_scaling_its_alpha(self):
        root = tk.Tk()
        root.withdraw()
        try:
            preview = tk.Canvas(root)
            layer = PreviewOpacityLayer(preview, 40)
            layer.create_rectangle(10, 10, 24, 24, fill="#fe6400", outline="")
            top = layer.create_rectangle(17, 17, 30, 30, fill="#65c0ef", outline="")
            layer.paint(50, 50)
            left, top_y = preview.coords(layer._item)
            first = ImageTk.getimage(layer._photo)
            self.assertEqual(first.getpixel((12 - int(left), 12 - int(top_y))), (254, 100, 0, 102))
            self.assertEqual(first.getpixel((20 - int(left), 20 - int(top_y))), (101, 192, 239, 102))
            layer.itemconfigure(top, state="hidden")
            layer.paint(50, 50)
            left, top_y = preview.coords(layer._item)
            self.assertEqual(ImageTk.getimage(layer._photo).getpixel((20 - int(left), 20 - int(top_y))),
                             (254, 100, 0, 102))
        finally:
            root.destroy()

    def test_effect_defaults_and_row_wrapping(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_anchors"].pop("buff_4", None)
        for module, direction in (("buffs", 1), ("debuffs", -1)):
            cfg = settings[module]
            self.assertEqual((cfg["slot_size"], cfg["column_gap"], cfg["row_gap"]), (40, 1, 1))
            cfg["icons_per_row"] = 3
            _, _, _, icons, _ = _editable_layout(settings)
            first, second, fourth = (icons[EFFECT_SLOT_KEYS[module][slot]] for slot in ("1", "2", "4"))
            self.assertEqual((second[0] - first[0], second[1] - first[1]), (direction * 41, 0))
            self.assertEqual((fourth[0] - first[0], fourth[1] - first[1]), (0, -41))

    def test_horizontal_flask_geometry_fill_and_label(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        renderer.settings["flasks"].update(orientation="Horizontal", show_text=True)
        for key in FLASK_SLOT_KEYS.values():
            renderer.settings["layout_anchors"].pop(key, None)
        _, _, _, icons, _ = _editable_layout(renderer.settings)
        life, mana = (icons[key] for key in FLASK_SLOT_KEYS.values())
        flasks = renderer.settings["flasks"]
        self.assertEqual(life[2:], (flasks["height"], flasks["width"]))
        self.assertEqual((mana[0] - life[0], mana[1] - life[1]), (0, flasks["width"] + flasks["gap"]))
        canvas = Mock()
        bar = {
            "index": 0, "color_key": "flask_life", "frame": 1, "track": 2, "skin": None, "fill_id": 3,
            "fill_rect": (10, 20, 56, 16), "radius": 0, "shadow_id": 4, "text_id": 5,
            "preview": False, "last_state": None, "horizontal": True,
        }
        renderer._update_flask_bars(canvas, [bar], (FlaskView("Life", .25),))
        canvas.coords.assert_called_once_with(3, 10, 20, 24, 20, 24, 36, 10, 36)
        canvas.itemconfigure.assert_called_with(5, text="25%", state="normal")

    def test_overlay_alpha_groups(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        self.assertEqual(len(_overlay_layer_plan(settings)), 1)
        settings["overlay_alpha"].update(bars=0, skills=50, buffs=50, debuffs=0, utility=100)
        self.assertEqual(_overlay_layer_plan(settings), ((50, ("skills", "buffs")), (100, ("utility",))))

    def test_conditional_fill_colors_can_be_disabled_independently(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        canvas = Mock()
        bar = {"rect": (0, 0, 100, 20), "fill_rect": (0, 0, 100, 20), "radius": 0,
               "fill_id": 1, "text_id": None, "last_state": None}
        resources = ("life", "mana", "rage", "darkness")
        overrides = ("life_low", "mana_low", "rage_full", "darkness_full")
        readings = {"life": (10, 100), "mana": (10, 100), "rage": (100, 100), "darkness": (100, 100)}
        for disabled in RESOURCE_CONDITIONAL_COLOR_KEYS:
            settings[disabled] = False
            for name, override, toggle in zip(resources, overrides, RESOURCE_CONDITIONAL_COLOR_KEYS):
                _update_resource_bar(canvas, name, bar, readings, settings)
                color = settings["colors"][name if toggle == disabled else override]
                canvas.itemconfigure.assert_called_with(1, fill=color, state="normal")
            settings[disabled] = True

    def test_color_checkboxes_share_their_swatch_rows(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = _make_minimal_app(root)
        app._select_settings_tab("Bars")
        for color, key in zip(("life_low", "mana_low", "rage_full", "darkness_full"), RESOURCE_CONDITIONAL_COLOR_KEYS):
            row = app.swatches[color].master
            check, = [widget for widget in row.winfo_children() if isinstance(widget, tk.Checkbutton)]
            check.invoke()
            self.assertFalse(app.settings[key])
            check.invoke()
            self.assertTrue(app.settings[key])
        self.assertFalse(any(isinstance(widget, tk.Checkbutton) for widget in app.swatches["bg"].master.winfo_children()))

    def test_new_settings_round_trip_and_legacy_share_codes_still_open(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_specific_config"].update(bars=True, buffs=True, utility=True)
        settings["overlay_alpha"].update(bars=21, buffs=0, utility=67)
        settings["buffs"]["icons_per_row"] = 7
        settings["flasks"]["orientation"] = "Horizontal"
        settings.update(dict.fromkeys(RESOURCE_CONDITIONAL_COLOR_KEYS, False))
        app = VaalAurasApp.__new__(VaalAurasApp)
        normalized = app._settings_from_data(decode_layout(encode_layout(settings)))
        preset = layout_snapshot(normalized)
        restored = deepcopy(DEFAULT_SETTINGS)
        restored["layout_specific_config"].update(settings["layout_specific_config"])
        apply_layout(restored, preset)
        for result in (normalized, restored):
            self.assertEqual(result["overlay_alpha"], settings["overlay_alpha"])
            self.assertEqual(result["buffs"]["icons_per_row"], 7)
            self.assertEqual(result["flasks"]["orientation"], "Horizontal")
            self.assertTrue(all(not result[key] for key in RESOURCE_CONDITIONAL_COLOR_KEYS))
        imported = select_layout_settings(DEFAULT_SETTINGS, normalized, {"bars", "flasks"})
        self.assertEqual(imported["overlay_alpha"]["bars"], 21)
        self.assertEqual(imported["overlay_alpha"]["utility"], 67)
        self.assertEqual(imported["flasks"]["orientation"], "Horizontal")
        self.assertTrue(all(not imported[key] for key in RESOURCE_CONDITIONAL_COLOR_KEYS))
        for key in RESOURCE_CONDITIONAL_COLOR_KEYS:
            settings.pop(key)
        settings.pop("overlay_alpha")
        settings["flasks"].pop("orientation")
        settings["buffs"].pop("icons_per_row")
        old = app._settings_from_data(decode_layout(encode_layout(settings)))
        self.assertTrue(all(old[key] for key in RESOURCE_CONDITIONAL_COLOR_KEYS))
        self.assertEqual(old["overlay_alpha"], DEFAULT_SETTINGS["overlay_alpha"])
        self.assertEqual(old["flasks"]["orientation"], "Vertical")
        self.assertEqual(old["buffs"]["icons_per_row"], 4)
