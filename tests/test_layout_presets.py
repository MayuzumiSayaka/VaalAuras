from copy import deepcopy
import unittest
from unittest.mock import Mock

from vaal_app import VaalAurasApp
from vaal_config import (CUSTOM_EFFECT_BARS, DEFAULT_SETTINGS, DEFAULT_TIMER_TEXT, EFFECT_SLOT_KEYS,
                         available_custom_effect_bar, new_effect_bar, overlay_theme)
from vaal_hud_layout import _editable_layout, _hidden_live_bars, _migrate_effect_row_order, _set_effect_geometry
from vaal_layout_presets import LAYOUT_SLOTS, apply_layout, layout_snapshot
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, encode_layout, select_layout_settings


class LayoutPresetTests(unittest.TestCase):
    def test_saved_placements_override_factory_placements(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        fresh = app._settings_from_data({})
        self.assertEqual(fresh, DEFAULT_SETTINGS)
        saved = app._settings_from_data({
            "config_version": fresh["config_version"],
            "bar_positions": {},
            "layout_anchors": {},
        })
        self.assertEqual(saved["bar_positions"], {})
        self.assertEqual(saved["layout_anchors"], {})

    def test_shared_layout_menu_exposes_all_slots_without_login(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app._save_settings = Mock()
        load = Mock()
        presets = app.settings["layout_presets"]
        presets.update({slot: layout_snapshot(DEFAULT_SETTINGS) for slot in ("1", "3")})

        menu = dict(app._layout_entries(app.settings, load))
        self.assertEqual(list(dict(menu["Load layout"])), ["Default", "Slot 1", "Slot 3"])
        self.assertIn("Overwrite Slot 1?", dict(menu["Save to slot"]))
        self.assertIn("Overwrite Slot 3?", dict(menu["Save to slot"]))
        self.assertIn("Slot 10", dict(menu["Save to slot"]))

        dict(menu["Load layout"])["Slot 3"]()
        load.assert_called_once_with(presets["3"])
        dict(menu["Save to slot"])["Slot 10"]()
        self.assertIn("10", presets)
        app._save_settings.assert_called_once()

    def test_delete_layout_confirms_and_frees_only_the_selected_saved_slot(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.settings["center_x"] = 850
        presets = app.settings["layout_presets"]
        presets.update({"1": layout_snapshot(DEFAULT_SETTINGS, name="Mapper"),
                        "3": layout_snapshot(DEFAULT_SETTINGS)})
        app._save_settings = Mock()
        load = Mock()
        menu = Mock()
        entries = dict(app._layout_entries(app.settings, load, menu=menu))
        delete_choices = dict(entries["Delete layout"])
        self.assertEqual(list(delete_choices), ["Slot 1 \u00b7 Mapper", "Slot 3"])
        confirm = dict(delete_choices["Slot 1 \u00b7 Mapper"])
        confirm["Cancel"]()
        self.assertIn("1", presets)
        app._save_settings.assert_not_called()

        confirm["Delete saved layout"]()
        self.assertEqual(list(presets), ["3"])
        self.assertEqual(app.settings["center_x"], 850)
        load.assert_not_called()
        app._save_settings.assert_called_once()
        updated = dict(app._layout_entries(app.settings, load, menu=menu))
        self.assertEqual(list(dict(updated["Load layout"])), ["Default", "Slot 3"])
        self.assertIn("Slot 1", dict(updated["Save to slot"]))
        dict(dict(updated["Delete layout"])["Slot 3"])["Delete saved layout"]()
        self.assertNotIn("Delete layout", dict(app._layout_entries(app.settings, load, menu=menu)))

    def test_layout_share_actions_are_available_without_login(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app._layout_share_settings = Mock(return_value=deepcopy(DEFAULT_SETTINGS))
        menu = Mock()
        entries = dict(app._layout_entries(app.settings, Mock(), menu=menu))
        self.assertIn("Import layout", entries)
        self.assertIn("Export layout", entries)

        entries["Import layout"]()
        entries["Export layout"]()
        self.assertEqual(menu.share_layout.call_count, 2)

    def test_layout_code_round_trips_complete_settings_and_presets(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        group = CUSTOM_EFFECT_BARS[0]
        custom_slot = EFFECT_SLOT_KEYS[group]["1"]
        settings["colors"]["life"] = "#112233"
        settings["bar_positions"]["life"] = {"x": 141, "y": -98}
        settings["layout_anchors"][custom_slot] = {
            "primary": {"target": "life", "edge": "right", "x": 6.5, "y": 0},
        }
        settings[group].update(kind="buffs", enabled=True, rules={"Guard": {"display": "1"}})
        settings["skills"]["slots"][0].update(name="Étoile", cooldown=7.25)
        settings["search_zones"]["right"] = [1700, 760, 1920, 910]
        settings["remembered_locations"]["life"]["hits"] = 10
        settings["layout_presets"]["10"] = layout_snapshot(settings)
        code = encode_layout(settings)
        wrapped = f" \n{code[:80]}\n{code[80:]}\n "
        self.assertEqual(decode_layout(wrapped), settings)

    def test_layout_code_rejects_truncated_and_invalid_settings(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        code = encode_layout(settings)
        with self.assertRaisesRegex(ValueError, "Copy the full code again"):
            decode_layout(code[:-12])
        with self.assertRaisesRegex(ValueError, "Ask the sender to export the layout again"):
            decode_layout(encode_layout({"config_version": settings["config_version"]}))
        with self.assertRaisesRegex(ValueError, "export compatible with your version"):
            decode_layout(encode_layout({"config_version": settings["config_version"] + 1}))
        with self.assertRaisesRegex(ValueError, "unsupported format"):
            decode_layout(code.replace("VaalAuras1:", "VaalAuras2:", 1))
        settings["layout_presets"]["1"] = {"skills": {"slot_size": "huge"}}
        with self.assertRaisesRegex(ValueError, "slot_size"):
            decode_layout(encode_layout(settings))

    def test_selected_import_preserves_unchecked_debuffs_and_remaps_custom_placement(self):
        current, incoming = deepcopy(DEFAULT_SETTINGS), deepcopy(DEFAULT_SETTINGS)
        first, second, *_ = CUSTOM_EFFECT_BARS
        current[first] = new_effect_bar("debuffs")
        current[first]["rules"] = {"Shocked": {"display": "2"}}
        current["debuffs"].update(enabled=False, positions={"1": {"x": 120, "y": -20}})
        current["overlay_graphics"] = "Vaal"
        current["layout_presets"]["1"] = layout_snapshot(current)
        current["monitor"] = 2
        incoming["overlay_graphics"] = "Divinity"
        incoming["frame_y"] = 755
        incoming[first] = new_effect_bar("buffs")
        incoming[first]["rules"] = {"Guard": {"display": "1"}}
        first_slot = EFFECT_SLOT_KEYS[first]["1"]
        second_slot = EFFECT_SLOT_KEYS[second]["1"]
        anchor = {"primary": {"target": "screen", "edge": "center", "x": 25, "y": 40}}
        current["layout_anchors"][first_slot] = anchor
        incoming["layout_anchors"][first_slot] = anchor
        incoming["layout_anchors"]["buff_1"] = {
            "primary": {"target": first_slot, "edge": "left", "x": 0, "y": 0},
        }

        merged = select_layout_settings(current, incoming, set(IMPORT_SECTIONS) - {"debuffs"})
        self.assertEqual(merged["frame_y"], 755)
        self.assertEqual(merged["debuffs"], current["debuffs"])
        self.assertEqual(merged[first], current[first])
        self.assertEqual(merged[second], incoming[first])
        self.assertEqual(merged["layout_anchors"][first_slot], anchor)
        self.assertEqual(merged["layout_anchors"][second_slot], anchor)
        self.assertEqual(merged["layout_anchors"]["buff_1"]["primary"]["target"], second_slot)
        self.assertEqual(overlay_theme(merged, "debuffs"), "Vaal")
        self.assertEqual(overlay_theme(merged, "buffs"), "Divinity")
        self.assertEqual(merged["layout_presets"], current["layout_presets"])
        self.assertEqual(merged["monitor"], 2)

    def test_import_without_positioning_applies_settings_and_keeps_local_geometry(self):
        current, incoming = deepcopy(DEFAULT_SETTINGS), deepcopy(DEFAULT_SETTINGS)
        incoming["bar_styles"]["life"].update(height=60, border="Square")
        incoming["skills"]["slots"][0].update(name="Guard", row=2)
        incoming["skills"]["slot_size"] = 60
        incoming["charms"].update(slot_size=70, positions={"1": {"x": 200, "y": 200}})
        incoming["show_charms"] = False
        current["bar_positions"]["life"] = {"x": 37, "y": -20}
        current["layout_anchors"]["row:0"] = {"primary": {"target": "screen", "edge": "center", "x": 25, "y": 40}}

        merged = select_layout_settings(current, incoming, {"bars", "skills", "charms"})
        self.assertEqual(merged["bar_styles"]["life"]["border"], "Square")
        self.assertEqual(merged["bar_styles"]["life"]["height"], current["bar_styles"]["life"]["height"])
        self.assertEqual(merged["skills"]["slots"][0]["name"], "Guard")
        self.assertEqual(merged["skills"]["slots"][0]["row"], current["skills"]["slots"][0]["row"])
        self.assertEqual(merged["skills"]["slot_size"], current["skills"]["slot_size"])
        self.assertFalse(merged["show_charms"])
        for key in ("bar_positions", "layout_anchors", "charms"):
            self.assertEqual(merged[key], current[key])
        self.assertEqual(select_layout_settings(current, incoming, IMPORT_SECTIONS), incoming)

    def test_import_rejects_capacity_conflicts_without_touching_unchecked_bars(self):
        current, incoming = deepcopy(DEFAULT_SETTINGS), deepcopy(DEFAULT_SETTINGS)
        for slot in CUSTOM_EFFECT_BARS:
            current[slot] = new_effect_bar("debuffs")
        incoming[CUSTOM_EFFECT_BARS[0]] = new_effect_bar("buffs")
        with self.assertRaisesRegex(ValueError, "Import fewer effect sections or free up a custom bar slot"):
            select_layout_settings(current, incoming, {"buffs"})
        self.assertTrue(all(current[slot]["kind"] == "debuffs" for slot in CUSTOM_EFFECT_BARS))

    def test_custom_buff_and_debuff_bars_have_independent_limits(self):
        current, incoming = deepcopy(DEFAULT_SETTINGS), deepcopy(DEFAULT_SETTINGS)
        for kind, settings in (("buffs", current), ("debuffs", incoming)):
            for _ in range(3):
                group = available_custom_effect_bar(settings, kind)
                self.assertIsNotNone(group)
                settings[group] = new_effect_bar(kind)
            self.assertIsNone(available_custom_effect_bar(settings, kind))
        merged = select_layout_settings(current, incoming, {"debuffs"})
        self.assertEqual([merged[group]["kind"] for group in CUSTOM_EFFECT_BARS],
                         ["buffs"] * 3 + ["debuffs"] * 3)
        incoming[CUSTOM_EFFECT_BARS[3]] = new_effect_bar("debuffs")
        for sections in ({"debuffs"}, IMPORT_SECTIONS):
            with self.assertRaisesRegex(ValueError, "more than 3 custom debuff bars"):
                select_layout_settings(current, incoming, sections)

    def test_free_layout_application_and_overwrite_preserve_custom_geometry(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        group = CUSTOM_EFFECT_BARS[0]
        custom_slot = EFFECT_SLOT_KEYS[group]["1"]
        first_anchor = {"primary": {"target": "screen", "edge": "center", "x": 48, "y": 24}}
        settings["layout_anchors"][custom_slot] = first_anchor
        settings[group]["slot_size"] = 55
        member_preset = layout_snapshot(settings)

        settings["frame_y"] = 650
        settings[group]["slot_size"] = 61
        settings["layout_anchors"][custom_slot] = {"primary": {**first_anchor["primary"], "x": 68}}
        free_preset = layout_snapshot(settings, include_custom=False, previous=member_preset)
        self.assertEqual(free_preset["frame_y"], 650)
        self.assertEqual(free_preset[group]["slot_size"], 55)
        self.assertEqual(free_preset["layout_anchors"][custom_slot], first_anchor)

        apply_layout(settings, free_preset, include_custom=False)
        self.assertEqual(settings[group]["slot_size"], 61)
        self.assertEqual(settings["layout_anchors"][custom_slot]["primary"]["x"], 68)
        apply_layout(settings, free_preset)
        self.assertEqual(settings[group]["slot_size"], 55)
        self.assertEqual(settings["layout_anchors"][custom_slot], first_anchor)

    def test_round_trip_changes_layout_without_replacing_skill_or_ocr_data(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        self.assertEqual(LAYOUT_SLOTS, tuple(map(str, range(1, 11))))
        settings["bar_styles"]["rage"]["fixed_width"] = 360
        settings["frame_y"] = 750
        settings["buffs"]["slot_count"] = 10
        saved = layout_snapshot(settings)
        settings["bar_styles"]["rage"]["fixed_width"] = 410
        settings["skills"]["slots"][0]["name"] = "New skill assignment"
        settings["search_zones"]["right"] = [1, 2, 3, 4]

        apply_layout(settings, layout_snapshot(DEFAULT_SETTINGS))
        self.assertEqual(settings["bar_styles"]["rage"]["fixed_width"], 0)
        apply_layout(settings, saved)
        self.assertEqual(settings["frame_y"], 750)
        self.assertEqual(settings["buffs"]["slot_count"], 10)
        self.assertEqual(settings["skills"]["slots"][0]["name"], "New skill assignment")
        self.assertEqual(settings["search_zones"]["right"], [1, 2, 3, 4])
        bars, *_ = _editable_layout(settings)
        self.assertEqual(bars["rage"][2], 360)

    def test_effect_timer_styles_round_trip_independently_and_default_for_old_presets(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["buffs"].update(cd_text_size=32, cd_text_x=-14, cd_text_y=12)
        settings["debuffs"].update(show_cd_text=False, cd_text_y=-19)
        saved = layout_snapshot(settings)
        apply_layout(settings, layout_snapshot(DEFAULT_SETTINGS))
        apply_layout(settings, saved)
        self.assertEqual(settings["buffs"]["cd_text_size"], 32)
        self.assertEqual(settings["buffs"]["cd_text_x"], -14)
        self.assertEqual(settings["buffs"]["cd_text_y"], 12)
        self.assertFalse(settings["debuffs"]["show_cd_text"])
        self.assertEqual(settings["debuffs"]["cd_text_y"], -19)

        for group in ("buffs", "debuffs"):
            for field in DEFAULT_TIMER_TEXT:
                del saved[group][field]
        apply_layout(settings, saved)
        for group in ("buffs", "debuffs"):
            self.assertEqual({field: settings[group][field] for field in DEFAULT_TIMER_TEXT}, DEFAULT_TIMER_TEXT)

    def test_darkness_uses_rage_position_when_only_darkness_is_present(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_anchors"].clear()
        values = {"rage": (12, 40), "darkness": (None, None)}
        rage_bars, *_ = _editable_layout(settings, hidden_bars=_hidden_live_bars(settings, values))
        self.assertNotIn("darkness", rage_bars)
        values = {"rage": (None, None), "darkness": (820, 1100)}
        darkness_bars, *_ = _editable_layout(settings, hidden_bars=_hidden_live_bars(settings, values))
        self.assertNotIn("rage", darkness_bars)
        self.assertEqual(darkness_bars["darkness"], rage_bars["rage"])

    def test_effect_resize_and_gap_changes_reflow_saved_positions_from_slot_one(self):
        for group, prefix, direction in (("buffs", "buff_", 1), ("debuffs", "", -1)):
            with self.subTest(group=group):
                settings = deepcopy(DEFAULT_SETTINGS)
                cfg = settings[group]
                cfg.update(slot_count=8, slot_size=44, column_gap=1, row_gap=2)
                cfg["positions"] = {"1": {"x": 40, "y": 30}, "4": {"x": 520, "y": -20}}
                anchor = {"primary": {"target": "screen", "edge": "center", "x": 105, "y": 36}}
                settings["layout_anchors"] = {prefix + "2": anchor, "life": deepcopy(anchor)}

                _set_effect_geometry(settings, group, "slot_size", 39)
                _set_effect_geometry(settings, group, "column_gap", 7)
                _set_effect_geometry(settings, group, "row_gap", 5)
                _, _, _, slots, _ = _editable_layout(settings)
                self.assertEqual(slots[prefix + "1"], (40, 30, 39, 39))
                self.assertEqual(slots[prefix + "2"][:2], (40 + direction * 46, 30))
                self.assertEqual(slots[prefix + "4"][:2], (40 + direction * 138, 30))
                self.assertEqual(slots[prefix + "5"][:2], (40, -14))
                self.assertEqual(slots[prefix + "8"][:2], (40 + direction * 138, -14))
                self.assertEqual(settings["layout_anchors"], {"life": anchor})

    def test_legacy_snakelike_rows_keep_their_cells_when_renumbered(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_anchors"].clear()
        for group, prefix, direction in (("buffs", "buff_", 1), ("debuffs", "", -1)):
            cfg = settings[group]
            cfg.update(slot_count=8, slot_size=40, column_gap=2, row_gap=2)
            origin = -300 * direction
            cfg["positions"] = {
                "1": {"x": origin, "y": -38},
                "5": {"x": origin + direction * 125, "y": -80},
                "8": {"x": origin, "y": -80},
            }
            settings["layout_anchors"][prefix + "6"] = {
                "primary": {"target": "screen", "edge": "center", "x": origin + direction * 84 + 20, "y": 0},
            }
        settings["buffs"]["rules"] = {"Guard": {"display": "5"}}
        _migrate_effect_row_order(settings)

        _, _, _, slots, _ = _editable_layout(settings)
        for prefix, direction in (("buff_", 1), ("", -1)):
            origin = -300 * direction
            self.assertEqual(slots[prefix + "5"], (origin, -80, 40, 40))
            self.assertEqual(slots[prefix + "6"], (origin + direction * 42, -80, 40, 40))
            self.assertEqual(slots[prefix + "7"], (origin + direction * 84, -80, 40, 40))
            self.assertEqual(slots[prefix + "8"], (origin + direction * 125, -80, 40, 40))
        self.assertEqual(settings["buffs"]["rules"]["Guard"]["display"], "5")
        self.assertIn("buff_7", settings["layout_anchors"])

    def test_slot_one_keeps_its_position_when_its_old_anchor_is_another_buff(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_anchors"]["buff_1"] = {
            "primary": {"target": "buff_2", "edge": "left", "x": 5, "y": -12},
        }
        _, _, _, before, _ = _editable_layout(settings)
        _set_effect_geometry(settings, "buffs", "slot_size", 42)
        _, _, _, after, parents = _editable_layout(settings)
        self.assertEqual(after["buff_1"][:2], before["buff_1"][:2])
        self.assertEqual(after["buff_2"][0] - after["buff_1"][0], 42 + settings["buffs"]["column_gap"])
        self.assertEqual(parents["buff_2"], "buff_1")
