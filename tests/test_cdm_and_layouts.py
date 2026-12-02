from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import Mock

import numpy as np
from PIL import Image

from vaal_app import VaalAurasApp
from vaal_config import (
    DEFAULT_SETTINGS,
    KEY_TEXT_ANCHORS,
    REFERENCE_SIZE,
)
from vaal_debuff_tracking import DebuffObservation, DebuffTracker
from vaal_hud_layout import _editable_layout, migrate_skill_row_anchors
from vaal_layout_editor import LayoutEditor
from vaal_layout_menu import LayoutMenu
from vaal_layout_presets import apply_layout, clean_layout_name, layout_slot_label, layout_snapshot
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, encode_layout, select_layout_settings
from vaal_overlay import OverlayRenderer
from vaal_skills import (
    detect_hud_keybinds,
    detect_skill_keybinds,
    format_poe2_keybind,
    normalize_detected_keybind,
    read_poe2_config_keybinds,
)
from tests.test_app_themes import _make_minimal_app, _walk_widgets


class CdmAndLayoutFeatureTests(unittest.TestCase):
    def test_deletable_cdm_icons_hide_from_layout_capture_and_round_trip_presets(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        # Delete E and F from row 0, and all 3 mouse icons from row 1.
        for slot in settings["skills"]["slots"]:
            if slot["id"] in ("slot_e", "slot_f", "slot_lmb", "slot_mmb", "slot_rmb"):
                slot["enabled"] = False

        _, rows, slots, _, _ = _editable_layout(settings)
        self.assertEqual(set(slots), {"slot_q", "slot_r", "slot_t"})
        self.assertEqual(set(rows), {0})
        # Remaining 3 icons form a tight centered 3-icon row (no empty gaps).
        expected_w = 3 * settings["skills"]["slot_size"] + 2 * settings["skills"]["gap"]
        self.assertEqual(rows[0][2], expected_w)

        # Capture scan layout skips deleted slots unless tracked by a sound alert.
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(settings)
        app.skill_catalog = None
        scan = app._compute_scan_layout({"width": 1920, "height": 1080})
        self.assertEqual(set(scan["skill_boxes"]), {"slot_q", "slot_r", "slot_t"})

        # Preset snapshot and settings loader preserve per-slot enabled state.
        saved = layout_snapshot(settings)
        restored = deepcopy(DEFAULT_SETTINGS)
        apply_layout(restored, saved)
        disabled = {s["id"] for s in restored["skills"]["slots"] if not s["enabled"]}
        self.assertEqual(disabled, {"slot_e", "slot_f", "slot_lmb", "slot_mmb", "slot_rmb"})

        reloaded = app._settings_from_data(settings)
        reloaded_disabled = {s["id"] for s in reloaded["skills"]["slots"] if not s["enabled"]}
        self.assertEqual(reloaded_disabled, disabled)

    def test_separate_skill_boxes_move_independently_and_preserve_row_offsets(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_anchors"]["row:0"] = {
            "primary": {"target": "screen", "edge": "center", "x": 120, "y": -80},
        }
        _, _, grouped_slots, _, _ = _editable_layout(settings)

        migrate_skill_row_anchors(settings)
        settings["skills"]["separate_slots"] = True
        _, rows, separated_slots, _, _ = _editable_layout(settings)
        self.assertEqual(rows, {})
        for sid in ("slot_q", "slot_e", "slot_r", "slot_t", "slot_f"):
            self.assertEqual(separated_slots[sid], grouped_slots[sid])

        # Move one individual skill independently without affecting neighbors.
        settings["layout_anchors"]["skill:slot_q"] = {
            "primary": {"target": "screen", "edge": "center", "x": -300, "y": 140},
        }
        _, _, moved_slots, _, _ = _editable_layout(settings)
        self.assertNotEqual(moved_slots["slot_q"], separated_slots["slot_q"])
        self.assertEqual(moved_slots["slot_e"], separated_slots["slot_e"])

        # Round-trips through presets and layout share codes.
        preset = layout_snapshot(settings)
        self.assertTrue(preset["skills"]["separate_slots"])
        code = encode_layout(settings)
        decoded = decode_layout(code)
        self.assertTrue(decoded["skills"]["separate_slots"])
        self.assertIn("skill:slot_q", decoded["layout_anchors"])

        # Importing skills without positioning keeps local separate_slots and skill anchors.
        target = deepcopy(DEFAULT_SETTINGS)
        merged = select_layout_settings(target, decoded, {"skills"})
        self.assertFalse(merged["skills"]["separate_slots"])
        self.assertNotIn("skill:slot_q", merged["layout_anchors"])

        # Importing skills WITH positioning brings over separate_slots and skill anchors.
        merged_pos = select_layout_settings(target, decoded, {"skills", "positioning"})
        self.assertTrue(merged_pos["skills"]["separate_slots"])
        self.assertIn("skill:slot_q", merged_pos["layout_anchors"])

    def test_effect_badge_box_opacity_ranges_from_0_to_100_and_renders_cleanly(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)
            self.assertEqual(app.settings["buffs"]["badge_opacity"], 100)
            self.assertEqual(app.settings["debuffs"]["badge_opacity"], 100)

            canvas = tk.Canvas(root, width=200, height=100)
            info = app._create_effect_slot(canvas, (10, 10, 44, 44), "buff_1", preview=True)
            guard_icon = app._effect_catalog_icons["buffs"].get("Guard", "missing.png")
            app._effect_trackers["buffs"].update([
                DebuffObservation("Guard", icon_path=guard_icon, magnitude_flat=242),
            ])
            views = app._effect_views()

            # 100% -> opaque dark box shown
            app.settings["buffs"]["badge_opacity"] = 100
            app._update_effect_slots(canvas, {"buff_1": info}, views)
            self.assertEqual(canvas.itemcget(info["label"], "text"), "242")
            self.assertEqual(canvas.itemcget(info["label_shadow"], "state"), "normal")
            self.assertEqual(canvas.itemcget(info["badge"], "state"), "normal")
            self.assertIsNotNone(info["badge_photo"])

            # 50% -> semi-transparent box shown
            app.settings["buffs"]["badge_opacity"] = 50
            app._update_effect_slots(canvas, {"buff_1": info}, views)
            self.assertEqual(canvas.itemcget(info["badge"], "state"), "normal")
            self.assertEqual(info["badge_opacity"], 50)

            # 0% -> clean number/percentage with no box
            app.settings["buffs"]["badge_opacity"] = 0
            app._update_effect_slots(canvas, {"buff_1": info}, views)
            self.assertEqual(canvas.itemcget(info["label"], "state"), "normal")
            self.assertEqual(canvas.itemcget(info["label_shadow"], "state"), "normal")
            self.assertEqual(canvas.itemcget(info["badge"], "state"), "hidden")
            self.assertIsNone(info["badge_photo"])

            # Presets and settings validation clamp & preserve badge_opacity.
            saved = layout_snapshot(app.settings)
            self.assertEqual(saved["buffs"]["badge_opacity"], 0)
            reloaded = app._settings_from_data({"buffs": {"badge_opacity": 42}, "debuffs": {"badge_opacity": 999}})
            self.assertEqual(reloaded["buffs"]["badge_opacity"], 42)
            self.assertEqual(reloaded["debuffs"]["badge_opacity"], 100)
            apply_layout(reloaded, saved)
            self.assertEqual(reloaded["buffs"]["badge_opacity"], 0)
        finally:
            root.destroy()

    def test_keybind_detector_reads_poe2_config_wasd_kbm_modifiers_and_ocr_fallback(self):
        self.assertEqual(format_poe2_keybind("81"), "Q")
        self.assertEqual(format_poe2_keybind("87"), "W")
        self.assertEqual(format_poe2_keybind("32"), "SPC")
        self.assertEqual(format_poe2_keybind("1"), "LMB")
        self.assertEqual(format_poe2_keybind("4"), "MMB")
        self.assertEqual(format_poe2_keybind("2"), "RMB")
        self.assertEqual(format_poe2_keybind("5"), "MB4")
        self.assertEqual(format_poe2_keybind("6"), "MB5")
        self.assertEqual(format_poe2_keybind("81 2"), "C+Q")
        self.assertEqual(format_poe2_keybind("69 1"), "S+E")
        self.assertEqual(format_poe2_keybind("82 4"), "A+R")
        self.assertEqual(format_poe2_keybind("0"), "")

        self.assertEqual(normalize_detected_keybind("space"), "SPC")
        self.assertEqual(normalize_detected_keybind("Ctrl+W"), "C+W")
        self.assertEqual(normalize_detected_keybind("Mouse4"), "MB4")
        self.assertIsNone(normalize_detected_keybind("notakeybindstring"))

        with TemporaryDirectory() as tmp:
            ini = Path(tmp) / "poe2_production_Config.ini"
            ini.write_text(
                "[GENERAL]\nuser_input_mode=mouse\n"
                "[ACTION_KEYS]\n"
                "use_bound_skill1=1\nuse_bound_skill2=5\nuse_bound_skill3=2\n"
                "use_bound_skill4=81\nuse_bound_skill5=87\nuse_bound_skill6=69\n"
                "use_bound_skill7=82\nuse_bound_skill8=32\n"
                "[WASD_ACTION_KEYS]\n"
                "use_bound_skill1=1\nuse_bound_skill2=4\nuse_bound_skill3=2\n"
                "use_bound_skill4=49\nuse_bound_skill5=50\nuse_bound_skill6=51\n"
                "use_bound_skill7=52\nuse_bound_skill8=70 1\n",
                encoding="utf-8",
            )
            kbm = read_poe2_config_keybinds(paths=(ini,))
            self.assertEqual(kbm, {
                "LMB": "LMB", "MMB": "MB4", "RMB": "RMB",
                "Q": "Q", "E": "W", "R": "E", "T": "R", "F": "SPC",
            })

            ini.write_text(ini.read_text(encoding="utf-8").replace("user_input_mode=mouse", "user_input_mode=wasd"),
                           encoding="utf-8")
            wasd = read_poe2_config_keybinds(paths=(ini,))
            self.assertEqual(wasd, {
                "LMB": "LMB", "MMB": "MMB", "RMB": "RMB",
                "Q": "1", "E": "2", "R": "3", "T": "4", "F": "S+F",
            })

        # Visual HUD keycap OCR fallback when config file is absent.
        frame = np.full((120, 220, 3), 220, dtype=np.uint8)
        fake_ocr = Mock()
        fake_ocr.readtext.side_effect = [
            [(None, "Space", 0.92)],
            [(None, "Shift+2", 0.88)],
        ]
        regions = {"Q": [20, 20, 64, 64], "E": [80, 20, 124, 64]}
        ocr_keys = detect_skill_keybinds(
            frame, regions, (0, 0), REFERENCE_SIZE, ocr=fake_ocr, config_paths=(Path(tmp) / "missing.ini",)
        )
        self.assertEqual(ocr_keys, {"Q": "SPC", "E": "S+2"})

    def test_cdm_keybind_text_custom_edit_remove_move_and_detect_respects_custom(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)
            app.settings["overlay_graphics"] = "Modern"
            canvas = tk.Canvas(root, width=200, height=100)

            # Default renders keybind at Bottom.
            slot_q = app.settings["skills"]["slots"][0]
            info_default = app._create_skill_slot(canvas, slot_q, (20, 20, 44, 44))
            outline = info_default["outline_id"]
            self.assertEqual(float(canvas.itemcget(outline, "width")), 1.0)
            self.assertEqual(canvas.itemcget(outline, "outline"), "#000000")
            app._update_skill_slot(canvas, info_default, (30, "2.0", 1))
            self.assertEqual(canvas.itemcget(outline, "outline"), "#000000")
            self.assertEqual(canvas.find_above(info_default["glow_id"]), (outline,))
            self.assertIsNotNone(info_default["key_id"])
            self.assertEqual(canvas.itemcget(info_default["key_id"], "text"), "Q")
            bottom_coords = canvas.coords(info_default["key_id"])

            # Move keybind to Top-left with custom offset and font size.
            app.settings["skills"].update(key_text_anchor="Top-left", key_text_size=12, key_text_x=3, key_text_y=-2)
            info_moved = app._create_skill_slot(canvas, slot_q, (20, 20, 44, 44))
            moved_coords = canvas.coords(info_moved["key_id"])
            self.assertLess(moved_coords[1], bottom_coords[1])
            self.assertEqual(canvas.itemcget(info_moved["key_id"], "anchor"), "nw")

            # Remove keybinds globally.
            app.settings["skills"]["show_key_text"] = False
            info_hidden = app._create_skill_slot(canvas, slot_q, (20, 20, 44, 44))
            self.assertIsNone(info_hidden["key_id"])

            # Remove or customize keybind on a single slot via editable key variable.
            app.settings["skills"]["show_key_text"] = True
            app._skill_key_vars["slot_q"].set("MB4")
            self.assertEqual(slot_q["key"], "MB4")
            self.assertTrue(slot_q.get("key_custom"))

            # Automatic detection respects manual custom edits unless forced.
            app._apply_detected_keybinds({"Q": "1", "E": "W"}, force=False)
            self.assertEqual(slot_q["key"], "MB4")
            self.assertEqual(app.settings["skills"]["slots"][1]["key"], "W")

            # Forced detection updates all slots and clears key_custom.
            app._apply_detected_keybinds({"Q": "1", "E": "2"}, force=True)
            self.assertEqual(slot_q["key"], "1")
            self.assertNotIn("key_custom", slot_q)

            # Clearing a slot's keybind text removes it on that slot alone.
            app._skill_key_vars["slot_q"].set("")
            info_blank = app._create_skill_slot(canvas, slot_q, (20, 20, 44, 44))
            self.assertIsNone(info_blank["key_id"])
        finally:
            root.destroy()

    def test_layout_naming_and_renaming_round_trip_in_menu_and_share_codes(self):
        self.assertEqual(clean_layout_name("  Boss   Run  "), "Boss Run")
        self.assertEqual(layout_slot_label("1"), "Slot 1")
        self.assertEqual(layout_slot_label("1", {"name": "Boss Run"}), "Slot 1 · Boss Run")

        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app._save_settings = Mock()
        presets = app.settings["layout_presets"]
        presets["1"] = layout_snapshot(app.settings, name="Mapping")
        presets["2"] = layout_snapshot(app.settings)

        # Menu labels display custom names where set and plain Slot N where unnamed.
        menu_mock = Mock()
        menu_mock.location = (10, 10)
        entries = dict(app._layout_entries(app.settings, Mock(), menu=menu_mock))
        self.assertEqual(list(dict(entries["Load layout"])), ["Default", "Slot 1 · Mapping", "Slot 2"])
        self.assertIn("Overwrite Slot 1 · Mapping?", dict(entries["Save to slot"]))
        self.assertIn("Rename layout", entries)

        # Trigger rename callback through menu.edit_text.
        dict(entries["Rename layout"])["Slot 2"]()
        rename_cb = menu_mock.edit_text.call_args.args[4]
        rename_cb("Pinnacle Boss")
        self.assertEqual(presets["2"]["name"], "Pinnacle Boss")

        # Clearing a name removes the name key cleanly.
        rename_cb("   ")
        self.assertNotIn("name", presets["2"])

        # Named presets survive settings reload and layout export/import.
        presets["2"]["name"] = "Simulacrum"
        reloaded = app._settings_with_presets(deepcopy(app.settings))
        self.assertEqual(reloaded["layout_presets"]["1"]["name"], "Mapping")
        self.assertEqual(reloaded["layout_presets"]["2"]["name"], "Simulacrum")
        decoded = decode_layout(encode_layout(app.settings))
        self.assertEqual(decoded["layout_presets"]["1"]["name"], "Mapping")
        self.assertEqual(decoded["layout_presets"]["2"]["name"], "Simulacrum")

    def test_edit_mode_vertical_position_moves_the_entire_scene(self):
        root = tk.Tk()
        root.withdraw()
        app = _make_minimal_app(root)
        app.layout_editor = None
        app._hide_overlay = Mock()
        app._current_monitor = Mock(return_value=dict(left=0, top=0, width=1920, height=1080))
        app.settings["layout_anchors"]["life"] = {
            "primary": dict(target="screen", edge="top", x=-150, y=420),
        }
        try:
            app._open_layout_editor()
            editor = app.layout_editor
            editor.finish_intro()
            before = editor.rects.copy()
            target = app.settings["frame_y"] - 20
            position = next(w for w in _walk_widgets(editor.window)
                            if isinstance(w, tk.Button) and w.cget("text").startswith("Overlay position"))
            position.invoke()
            vertical = next(w for w in _walk_widgets(editor.menu.frame)
                            if isinstance(w, tk.Button) and w.cget("text").startswith("Vertical position"))
            vertical.invoke()
            field = next(w for w in _walk_widgets(editor.menu.frame) if isinstance(w, tk.Entry))
            field.delete(0, "end")
            field.insert(0, str(target))
            next(w for w in _walk_widgets(editor.menu.frame)
                 if isinstance(w, tk.Button) and w.cget("text") == "Apply").invoke()
            self.assertEqual(editor.rects, {key: (x, y - 20, w, h) for key, (x, y, w, h) in before.items()})
            editor.close(True)
            self.assertEqual(app.settings["frame_y"], target)
        finally:
            if app.layout_editor is not None:
                app.layout_editor.close(False)
            root.destroy()

    def test_unlock_mode_separates_and_deletes_individual_skill_boxes(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)
            app.layout_editor = None
            app._hide_overlay = Mock()
            app._open_layout_editor()
            editor = app.layout_editor
            self.assertIsNotNone(editor)
            editor.finish_intro()

            # Starts grouped as Skill row 1 and Skill row 2.
            self.assertIn("row:0", editor.rects)
            self.assertIn("row:1", editor.rects)
            self.assertNotIn("skill:slot_q", editor.rects)

            # Separate into individual ability boxes via Unlock Mode Element Options.
            editor.select("row:0")
            actions = dict(editor.action_entries())
            self.assertIn("Separate into individual boxes", actions)
            actions["Separate into individual boxes"]()
            self.assertNotIn("row:0", editor.rects)
            self.assertIn("skill:slot_q", editor.rects)
            self.assertIn("skill:slot_rmb", editor.rects)

            # Delete an individual skill icon inside Unlock Mode.
            editor.select("skill:slot_f")
            skill_actions = dict(editor.action_entries())
            self.assertIn("Delete skill icon", skill_actions)
            skill_actions["Delete skill icon"]()
            self.assertNotIn("skill:slot_f", editor.rects)

            # Apply layout commits both separate_slots and the deleted slot back to app.settings.
            editor.close(True)
            self.assertTrue(app.settings["skills"]["separate_slots"])
            slot_f = next(s for s in app.settings["skills"]["slots"] if s["id"] == "slot_f")
            self.assertFalse(slot_f["enabled"])
        finally:
            if getattr(app, "layout_editor", None) is not None:
                app.layout_editor.close(False)
            root.destroy()

    def test_skill_change_prompts_to_reset_only_changed_cooldowns_and_debug_scan_ui_removed(self):
        from tests.test_app_themes import _walk_widgets

        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)
            # Verify debug "Last live ... scan" sections are removed from Utility, Buffs, and Debuffs.
            for tab_name in ("Utility", "Buffs", "Debuffs"):
                texts = [
                    w.cget("text")
                    for w in _walk_widgets(app._settings_pages[tab_name])
                    if isinstance(w, (tk.Label, tk.Button))
                ]
                self.assertFalse(any("last live" in t.casefold() for t in texts), f"Found debug scan UI in {tab_name}: {texts}")
                self.assertFalse(any("save buff capture" in t.casefold() or "save debuff capture" in t.casefold() for t in texts))

            # Assign 3 skills with cooldowns: Q (12s), E (4s), R (0s); T stays blank (0s).
            slots = app.settings["skills"]["slots"]
            slots[0].update(name="Hammer of the Gods", cooldown=12.0)
            slots[1].update(name="Blink", cooldown=4.0)
            slots[2].update(name="Spark", cooldown=0.0)
            app._sync_skill_controls()

            # Detecting same skill + filling blank slot + changing zero-cooldown slot must NOT prompt.
            app._apply_detected_skills({"Q": "Hammer of the Gods", "E": "Blink", "R": "Arc", "T": "Fireball"})
            self.assertIsNone(getattr(app, "_cd_reset_prompt", None))
            self.assertEqual(slots[0]["cooldown"], 12.0)
            self.assertEqual(slots[1]["cooldown"], 4.0)

            # Switching character changes Q (had 12s CD), leaves E unchanged (4s CD): prompts ONLY for Q.
            app._apply_detected_skills({"Q": "Ice Nova", "E": "Blink"})
            prompt = getattr(app, "_cd_reset_prompt", None)
            self.assertIsNotNone(prompt)
            self.assertTrue(prompt.winfo_exists())
            self.assertEqual(slots[0]["name"], "Ice Nova")

            # Choosing "Keep cooldowns" leaves both cooldowns intact.
            prompt._keep_btn.invoke()
            self.assertEqual(slots[0]["cooldown"], 12.0)
            self.assertEqual(slots[1]["cooldown"], 4.0)

            # Switching again changes Q -> Comet; clicking "Reset cooldowns" clears ONLY Q, keeping E=4.0s!
            app._apply_detected_skills({"Q": "Comet", "E": "Blink"})
            prompt = getattr(app, "_cd_reset_prompt", None)
            self.assertIsNotNone(prompt)
            prompt._reset_btn.invoke()
            self.assertEqual(slots[0]["cooldown"], 0.0)
            self.assertEqual(app._skill_cd_vars["slot_q"].get(), "")
            self.assertEqual(slots[1]["cooldown"], 4.0)
            self.assertEqual(app._skill_cd_vars["slot_e"].get(), "4.0")
        finally:
            prompt = getattr(app, "_cd_reset_prompt", None)
            if prompt is not None and prompt.winfo_exists():
                prompt.destroy()
            root.destroy()

    def test_layout_specific_config_switch_saves_and_restores_buff_debuff_and_module_configs(self):
        from vaal_config import CUSTOM_EFFECT_BARS, new_effect_bar

        settings = deepcopy(DEFAULT_SETTINGS)
        # Turn layout-specific config ON for buffs and skills, leave debuffs OFF (shared).
        settings["layout_specific_config"]["buffs"] = True
        settings["layout_specific_config"]["skills"] = True
        settings["layout_specific_config"]["debuffs"] = False

        # Character 1 setup: Pathfinder buff rules + custom buff bar + debuff rule + skill assignment
        settings["buffs"]["rules"] = {"Plague Bearer": {"display": "1", "glow_enabled": True, "glow": "#44cc55"}}
        settings["buffs"]["show_unconfigured"] = False
        custom_buff = CUSTOM_EFFECT_BARS[0]
        custom_debuff = CUSTOM_EFFECT_BARS[1]
        settings[custom_buff] = new_effect_bar("buffs")
        settings[custom_buff]["rules"] = {"Wind Dancer": {"display": "1"}}
        settings[custom_debuff] = new_effect_bar("debuffs")
        settings[custom_debuff]["rules"] = {"Poison": {"display": "1"}}
        settings["debuffs"]["rules"] = {"Shocked": {"display": "1"}}
        settings["skills"]["slots"][0].update(name="Toxic Growth", cooldown=5.0)
        layout_char1 = layout_snapshot(settings, name="Pathfinder")
        self.assertIn("buffs", layout_char1["module_configs"])
        self.assertIn("skills", layout_char1["module_configs"])
        self.assertNotIn("debuffs", layout_char1["module_configs"])

        # Character 2 setup: Stormweaver different buffs, different debuff, different skill
        settings["buffs"]["rules"] = {"Arcane Surge": {"display": "2", "glow_enabled": True, "glow": "#3399ff"}}
        settings["buffs"]["show_unconfigured"] = True
        settings[custom_buff] = new_effect_bar()  # no custom buff bar on char 2
        settings["debuffs"]["rules"] = {"Burning": {"display": "2"}}
        settings["skills"]["slots"][0].update(name="Spark", cooldown=0.0)
        layout_char2 = layout_snapshot(settings, name="Stormweaver")

        # Load Char 1: buffs & skills switch to Pathfinder, while shared debuffs stay on Burning + custom debuff intact!
        applied = apply_layout(settings, layout_char1)
        self.assertEqual(set(applied), {"buffs", "skills"})
        self.assertEqual(settings["buffs"]["rules"], {"Plague Bearer": {"display": "1", "glow_enabled": True, "glow": "#44cc55"}})
        self.assertFalse(settings["buffs"]["show_unconfigured"])
        self.assertEqual(settings[custom_buff]["kind"], "buffs")
        self.assertEqual(settings[custom_buff]["rules"], {"Wind Dancer": {"display": "1"}})
        self.assertEqual(settings["skills"]["slots"][0]["name"], "Toxic Growth")
        self.assertEqual(settings["skills"]["slots"][0]["cooldown"], 5.0)
        # Debuffs switch is OFF -> shared debuff config & custom debuff bar untouched!
        self.assertEqual(settings["debuffs"]["rules"], {"Burning": {"display": "2"}})
        self.assertEqual(settings[custom_debuff]["kind"], "debuffs")
        self.assertEqual(settings[custom_debuff]["rules"], {"Poison": {"display": "1"}})

        # Turn buffs switch OFF -> loading Char 2 keeps Pathfinder buff rules shared (only placement updates)!
        settings["layout_specific_config"]["buffs"] = False
        applied_shared = apply_layout(settings, layout_char2)
        self.assertEqual(applied_shared, ("skills",))
        self.assertEqual(settings["buffs"]["rules"], {"Plague Bearer": {"display": "1", "glow_enabled": True, "glow": "#44cc55"}})
        self.assertEqual(settings["skills"]["slots"][0]["name"], "Spark")

        # Turn buffs switch back ON -> loading Char 2 restores Stormweaver buffs!
        settings["layout_specific_config"]["buffs"] = True
        apply_layout(settings, layout_char2)
        self.assertEqual(settings["buffs"]["rules"], {"Arcane Surge": {"display": "2", "glow_enabled": True, "glow": "#3399ff"}})
        self.assertEqual(settings[custom_buff]["kind"], "")

        # Preserved cleanly through settings reload and layout export/import codes!
        settings["layout_presets"]["1"] = layout_char1
        settings["layout_presets"]["2"] = layout_char2
        app = VaalAurasApp.__new__(VaalAurasApp)
        reloaded = app._settings_with_presets(deepcopy(settings))
        self.assertTrue(reloaded["layout_specific_config"]["buffs"])
        self.assertFalse(reloaded["layout_specific_config"]["debuffs"])
        self.assertEqual(
            reloaded["layout_presets"]["1"]["module_configs"]["buffs"]["rules"],
            {"Plague Bearer": {"display": "1", "glow_enabled": True, "glow": "#44cc55"}},
        )
        decoded = decode_layout(encode_layout(settings))
        self.assertEqual(
            decoded["layout_presets"]["1"]["module_configs"]["buffs"]["rules"],
            {"Plague Bearer": {"display": "1", "glow_enabled": True, "glow": "#44cc55"}},
        )


if __name__ == "__main__":
    unittest.main()
