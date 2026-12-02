import tkinter as tk
import unittest
from copy import deepcopy
from types import SimpleNamespace

from vaal_config import new_effect_bar
from vaal_debuff_tracking import DebuffObservation
from test_app_themes import _make_minimal_app, _walk_widgets


class EffectSlotSelectionTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.app = _make_minimal_app(root)

    def click_slot(self, slot):
        app = self.app
        app._effect_slot_rects = app._layout_geometry()[3]
        x, y, _, _ = app._effect_slot_rects[slot]
        click = SimpleNamespace(x=x + 1, y=y + 1, state=0)
        app._preview_press(click)
        app._preview_release(click)

    def test_click_on_reserved_slot_opens_rule_even_when_inactive(self):
        app = self.app
        ui = app._effect_ui["buffs"]
        ui.search.set("no matching effect")
        app.settings["buffs"]["rules"]["Acceleration Shrine"] = {"display": "2"}
        original = deepcopy(app.settings)

        self.click_slot("buff_2")

        self.assertEqual(app._settings_page, "Buffs")
        self.assertEqual(ui.choice.get(), "Acceleration Shrine")
        self.assertEqual(ui.search.get(), "")
        self.assertEqual(app._selected_effect_slots, ("buff_2",))
        self.assertEqual(app.settings, original)

    def test_click_on_displayed_automatic_effect_selects_its_rule(self):
        app = self.app
        app.settings["debuffs"]["rules"]["Shocked"] = {"glow_enabled": True}
        views = dict(app._effect_views(sample=True, include_examples=False))
        slot, view = next((key, view) for key, view in views.items() if key.isdigit())
        app._preview_effects = {"debuffs": {slot: {"view": view}}}

        self.click_slot(slot)

        self.assertEqual(app._settings_page, "Debuffs")
        ui = app._effect_ui["debuffs"]
        self.assertEqual(ui.aliases[ui.choice.get()], view.name)

    def test_edit_mode_sample_shows_only_configured_effects_on_every_tab(self):
        app = self.app
        app.root.deiconify()
        app.root.update_idletasks()

        def visible_effects():
            app._refresh_preview()
            return {info["view"].name for slots in app._preview_effects.values()
                    for info in slots.values() if info["view"].name}

        self.assertEqual(visible_effects(), set())
        self.assertTrue(app._effect_views(sample=True))
        app.settings["buffs"]["rules"]["Guard"] = {"display": "2"}
        app.settings["debuffs"]["rules"]["Shocked"] = {"glow_enabled": True}
        for tab in ("Buffs", "Debuffs", "Skills"):
            with self.subTest(tab=tab):
                app._select_settings_tab(tab)
                self.assertEqual(visible_effects(), {"Guard", "Shocked"})
        canvas = app._preview_module_canvases["debuffs"]
        slot = app._preview_effects["debuffs"]["1"]
        self.assertEqual(canvas.itemcget(slot["caption_items"][-1], "text"), "Auto")
        app.settings["debuffs"]["rules"]["Shocked"]["display"] = "1"
        self.assertEqual(visible_effects(), {"Guard", "Shocked"})
        canvas = app._preview_module_canvases["debuffs"]
        slot = app._preview_effects["debuffs"]["1"]
        self.assertEqual(canvas.itemcget(slot["caption_items"][-1], "text"), "1")

    def test_live_debuffs_keep_numbered_positions_when_other_effects_come_and_go(self):
        app = self.app
        app.settings["debuffs"].update(show_unconfigured=True, rules={
            "Armour Break": {"display": "1", "glow_enabled": True},
            "Bleeding": {"display": "2"},
            "Shocked": {"display": "3"},
            "Elemental Weakness": {"display": "4"},
        })
        tracker = app._effect_trackers["debuffs"]

        def place(names, now):
            tracker.update([DebuffObservation(name, source_slot=i) for i, name in enumerate(names)], now=now)
            return {key: view.name for key, view in app._effect_views() if key.isdigit()}

        self.assertEqual(place(("Poisoned", "Shocked"), 1), {"3": "Shocked", "5": "Poisoned"})
        self.assertEqual(place(("Armour Break", "Poisoned", "Shocked"), 2),
                         {"1": "Armour Break", "3": "Shocked", "5": "Poisoned"})

    def test_click_on_custom_bar_selects_its_bar_and_effect(self):
        app = self.app
        group = "effect_bar_1"
        app.settings[group] = new_effect_bar("debuffs")
        app.settings[group]["rules"]["Temporal Chains"] = {"display": "1"}
        self.click_slot(f"{group}:1")
        self.assertEqual(app._settings_page, "Debuffs")
        self.assertEqual(app._effect_ui[group].choice.get(), "Temporal Chains")
        self.assertEqual(app._selected_effect_slots, (f"{group}:1",))

    def test_click_on_an_empty_slot_does_not_change_settings_tab(self):
        self.click_slot("buff_1")
        self.assertEqual(self.app._settings_page, "Setup")

    def test_configured_effects_show_saved_rules_and_open_their_editors(self):
        app = self.app
        app.settings["sound_alerts"].update({
            "buffs": {"Acceleration Shrine": {"preset": "Chime.ogg"}},
            "debuffs": {"Bleeding": {"preset": "Chime.ogg"}},
        })
        app._select_settings_tab("Buffs")
        buffs = app._configured_effect_lists["buffs"]
        self.assertEqual(buffs.winfo_children()[0].cget("text"), "No configured buffs.")
        ui = app._effect_ui["buffs"]
        ui.search.set("Acceleration Shrine")
        app._save_effect_rule("buffs", display="2", glow_style="Glow 2")
        self.assertIn("Default buffs · Slot 2 · Glow 2",
                      [w.cget("text") for w in _walk_widgets(buffs) if isinstance(w, tk.Label)])

        group = "effect_bar_1"
        app.settings[group] = new_effect_bar("debuffs")
        app.settings[group]["rules"]["Temporal Chains"] = {"display": "hidden"}
        app._select_settings_tab("Debuffs")
        debuffs = app._configured_effect_lists["debuffs"]
        rule, = debuffs.winfo_children()
        self.assertIn("Debuff bar 1 · Hidden",
                      [w.cget("text") for w in _walk_widgets(rule) if isinstance(w, tk.Label)])
        next(w for w in rule.winfo_children() if isinstance(w, tk.Button)).invoke()
        self.assertEqual(app._effect_ui[group].choice.get(), "Temporal Chains")
        app._save_effect_rule(group, display="")
        self.assertEqual(debuffs.winfo_children()[0].cget("text"), "No configured debuffs.")

        app._select_settings_tab("Sounds")
        sound_labels = [w.cget("text") for w in _walk_widgets(app._settings_pages["Sounds"])
                        if isinstance(w, tk.Label)]
        self.assertIn("Buff gained · Chime.ogg", sound_labels)
        self.assertIn("Debuff gained · Chime.ogg", sound_labels)

    def test_delete_clears_the_effects_rules_across_bars(self):
        app = self.app
        name = "Temporal Chains"
        group = "effect_bar_1"
        app.settings["debuffs"]["rules"].update({name: {"display": "1"}, "Bleeding": {"display": "2"}})
        app.settings[group] = new_effect_bar("debuffs")
        app.settings[group]["rules"][name] = {"display": "hidden", "glow_enabled": True}
        app.settings["sound_alerts"]["debuffs"] = {name: {"preset": "Chime.ogg"}}
        app._select_settings_tab("Debuffs")
        summary = app._configured_effect_lists["debuffs"]
        _, _, custom_rule = summary.winfo_children()
        edit, delete = [w for w in custom_rule.pack_slaves() if isinstance(w, tk.Button)]
        self.assertEqual((edit.cget("text"), delete.cget("text")), ("Edit", "Delete"))
        edit.invoke()
        app._schedule_save.reset_mock()
        delete.invoke()

        self.assertEqual(app.settings["debuffs"]["rules"], {"Bleeding": {"display": "2"}})
        self.assertEqual(app.settings[group]["rules"], {})
        self.assertEqual(app._effect_ui[group].display.get(), "Not on this bar")
        self.assertEqual(app._effect_ui[group].glow.get(), "Off")
        self.assertEqual(app.settings["sound_alerts"]["debuffs"], {name: {"preset": "Chime.ogg"}})
        self.assertEqual(len(summary.winfo_children()), 1)
        app._schedule_save.assert_called_once()
