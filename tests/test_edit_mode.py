from copy import deepcopy
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageOps

from vaal_app import VaalAurasApp
from vaal_config import (
    CHARM_SLOT_KEYS, CUSTOM_EFFECT_BARS, DEFAULT_SETTINGS, EFFECT_SLOT_KEYS, OVERLAY_GRAPHICS,
    OVERLAY_THEME_MODULES, REFERENCE_SIZE, effect_capture_enabled, new_effect_bar, overlay_theme,
)
from vaal_debuff_tracking import DebuffObservation, DebuffTracker
from vaal_hud_layout import (
    _editable_layout, _layout_elements, _move_center_gap, _move_layout_group, _move_layout_origin, _set_effect_geometry,
    divinity_wing_layout,
)
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_layout_anchors import clean_anchors, resolve_positions
from vaal_layout_editor import IntroBadge, LayoutEditor
from vaal_overlay import OverlayRenderer, _create_resource_bar, _update_resource_bar
from vaal_overlay_style import overlay_frame, resource_ornament_width
from vaal_preview import LayoutPreview
from vaal_skills import _SkillCooldownState


class EditModeTests(unittest.TestCase):
    def test_module_click_selects_matching_handles_in_both_editors(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        custom = CUSTOM_EFFECT_BARS[0]
        app.settings[custom] = new_effect_bar("buffs")
        modules = {
            "buffs": ("buff_1", "buff_2"),
            "custom buffs": (EFFECT_SLOT_KEYS[custom]["1"], EFFECT_SLOT_KEYS[custom]["2"]),
            "debuffs": ("1", "2"),
            "charms": ("charm_1", "charm_2"),
            "flasks": ("flask_life", "flask_mana"),
            "bars": ("life", "mana"),
            "skills": ("row:0", "row:1", "exerted:infernal_cry"),
        }
        rects = {key: (index * 20, 0, 10, 10)
                 for index, key in enumerate(key for keys in modules.values() for key in keys)}
        app._preview_bars = {key: rects[key] for key in modules["bars"]}
        app._preview_skill_rows = {key: rects[key] for key in modules["skills"] if key.startswith("row:")}
        app._effect_slot_rects = {key: rect for key, rect in rects.items()
                                 if key not in app._preview_bars and key not in app._preview_skill_rows}
        app.preview = Mock()
        app._refresh_preview = Mock()
        app._sync_bar_editor = Mock()
        app._start_preview_drag = Mock()
        app._selected_bars = app._selected_effect_slots = app._selected_skill_elements = ()
        editor = LayoutEditor.__new__(LayoutEditor)
        editor.rects, editor.hit_order = rects, list(rects)
        editor.group = []
        editor.canvas, editor.draw = Mock(), Mock()
        for module, keys in modules.items():
            with self.subTest(module=module):
                key = keys[0]
                event = SimpleNamespace(x=rects[key][0] + 1, y=1, state=0)
                self.assertEqual(editor.select_module(event), "break")
                self.assertEqual(editor.selected, key)
                self.assertCountEqual(editor.group, keys)
                self.assertEqual(app._preview_select_module(event), "break")
                selected = app._selected_skill_elements or app._selected_effect_slots or app._selected_bars
                self.assertCountEqual(selected, keys)
                app._preview_press(event)
                app._start_preview_drag.assert_called_with(event, key, selected)
                editor.select_module(event)
                app._preview_select_module(event)
                self.assertEqual(editor.group, [])
                self.assertIsNone(editor.selected)
                self.assertFalse(app._selected_skill_elements or app._selected_effect_slots or app._selected_bars)

        for module, expected in (
            ("buffs", modules["buffs"]),
            ("custom buffs", modules["buffs"] + modules["custom buffs"]),
            ("debuffs", modules["buffs"] + modules["custom buffs"] + modules["debuffs"]),
            ("buffs", modules["custom buffs"] + modules["debuffs"]),
        ):
            key = modules[module][0]
            event = SimpleNamespace(x=rects[key][0] + 1, y=1, state=0)
            editor.select_module(event)
            app._preview_select_module(event)
            self.assertCountEqual(editor.group, expected)
            self.assertCountEqual(app._selected_effect_slots, expected)

    def test_center_gap_moves_resource_bars_and_keeps_skill_bars_fixed(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings.update(gap=260, show_charms=True, show_flasks=True)
        settings["bar_visibility"].update(rage=False, life=True, mana=True, shield=True)
        settings["skills"].update(enabled=True, separate_slots=True)
        sid = settings["skills"]["slots"][0]["id"]
        skill = f"skill:{sid}"
        charm = CHARM_SLOT_KEYS["1"]
        anchors = settings["layout_anchors"] = {
            skill: {"primary": dict(target="screen", edge="center", x=150, y=80)},
            charm: {"primary": dict(target="life", edge="below", x=0, y=80)},
            "shield": {"primary": dict(target=skill, edge="above", x=0, y=0)},
            "rage": {"primary": dict(target="screen", edge="right", x=-50, y=0)},
        }
        disabled = deepcopy(anchors["rage"])
        before, _ = _layout_elements(settings)
        _move_center_gap(settings, 250)
        after, _ = _layout_elements(settings)

        self.assertEqual(settings["gap"], 250)
        for name, (x, y, w, h) in before.items():
            with self.subTest(name=name):
                if name.startswith("skill:") or abs(x + w / 2) <= .5:
                    dx = 0
                else:
                    dx = 10 if x + w / 2 < 0 else -10
                self.assertEqual(after[name], (x + dx, y, w, h))
        self.assertEqual(anchors["shield"]["primary"]["target"], skill)
        self.assertEqual(anchors["rage"], disabled)
        _move_center_gap(settings, 260)
        self.assertEqual(_layout_elements(settings)[0], before)

        settings["skills"]["separate_slots"] = False
        anchors["row:0"] = {"primary": dict(target="screen", edge="center", x=-240, y=80)}
        before, _ = _layout_elements(settings)
        _move_center_gap(settings, 250)
        self.assertEqual(_layout_elements(settings)[0]["row:0"], before["row:0"])

    def test_layout_origin_moves_enabled_elements_with_manual_anchors(self):
        def screen_link(edge):
            return dict(target="screen", edge=edge, x=20, y=10)

        def screen_rects(settings):
            bars, _, slots, icons, _ = _editable_layout(settings)
            return {key: (x + settings["center_x"], y + settings["frame_y"], w, h)
                    for key, (x, y, w, h) in {**bars, **slots, **icons}.items()}

        for separate in (False, True):
            with self.subTest(separate=separate):
                settings = deepcopy(DEFAULT_SETTINGS)
                settings["bar_visibility"].update(rage=False, life=True, mana=True, shield=True)
                settings["skills"]["separate_slots"] = separate
                slot = settings["skills"]["slots"][0]
                skill_key = f"skill:{slot['id']}" if separate else f"row:{slot['row']}"
                anchors = settings["layout_anchors"] = {
                    "life": {"primary": screen_link("left")},
                    "shield": {"primary": dict(target="life", edge="above", x=0, y=0)},
                    "mana": {"primary": dict(target="rage", edge="below", x=0, y=0),
                             "fallback": screen_link("right")},
                    "rage": {"primary": screen_link("top")},
                    skill_key: {"primary": screen_link("center")},
                    CHARM_SLOT_KEYS["1"]: {"primary": screen_link("bottom")},
                }
                before = screen_rects(settings)
                _move_layout_origin(settings, "center_x", settings["center_x"] + 40)
                _move_layout_origin(settings, "frame_y", settings["frame_y"] - 30)

                self.assertNotIn("rage", before)
                self.assertEqual(screen_rects(settings), {key: (x + 40, y - 30, w, h)
                                                          for key, (x, y, w, h) in before.items()})
                self.assertEqual(anchors["rage"], {"primary": screen_link("top")})
                self.assertEqual(anchors["shield"]["primary"], dict(target="life", edge="above", x=0, y=0))

    def test_divinity_wings_only_follow_visible_life_and_mana(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings.update(overlay_graphics="Divinity", show_divinity_wings=True)
        bars, *_ = _editable_layout(settings, hidden_bars=("darkness",))
        wings = dict(divinity_wing_layout(settings, bars))
        self.assertEqual(set(wings), {"wing_left", "wing_right"})
        x, y, w, h = wings["wing_right"]
        self.assertEqual(h, round(bars["mana"][3] * 1.48))
        self.assertEqual(y + h, bars["mana"][1] + bars["mana"][3])
        self.assertLess(x, bars["mana"][0] + bars["mana"][2])

        settings["bar_styles"]["mana"]["height"] += 10
        settings["bar_positions"]["mana"] = {"bar": "shield", "edge": "below", "rank": 0}
        docked, *_ = _editable_layout(settings, hidden_bars=("darkness",))
        moved_wings = divinity_wing_layout(settings, docked)
        self.assertEqual(len(moved_wings), 2)
        for (_, (_, y, _, h)), name in zip(moved_wings, ("life", "mana")):
            self.assertEqual(y + h, docked[name][1] + docked[name][3])
            self.assertEqual(h, round(docked[name][3] * 1.48))
        self.assertEqual(divinity_wing_layout(settings, {k: v for k, v in docked.items() if k != "mana"}),
                         moved_wings[:1])
        self.assertEqual(divinity_wing_layout(settings, {k: v for k, v in docked.items() if k not in ("life", "mana")}),
                         ())
        shifted = {key: (bx + 35, by - 18, bw, bh) for key, (bx, by, bw, bh) in docked.items()}
        self.assertEqual(divinity_wing_layout(settings, shifted),
                         tuple((kind, (x + 35, y - 18, w, h)) for kind, (x, y, w, h) in moved_wings))

        right_edge = REFERENCE_SIZE[0] - settings["center_x"]
        edge_bars = {key: (right_edge - bw, by, bw, bh) for key, (_, by, bw, bh) in bars.items()
                     if key in ("rage", "spirit", "mana")}
        (facing, (bx, _, bw, _)), = divinity_wing_layout(settings, edge_bars)
        self.assertEqual(facing, "wing_left")
        self.assertLessEqual(bx + bw, right_edge)

        settings["show_divinity_wings"] = False
        self.assertEqual(divinity_wing_layout(settings, shifted), ())
        settings.update(overlay_graphics="Vaal", show_divinity_wings=True)
        self.assertEqual(divinity_wing_layout(settings, shifted), ())
        settings["overlay_themes"]["skills"] = "Divinity"
        self.assertEqual(divinity_wing_layout(settings, shifted), ())
        settings["overlay_themes"]["bars"] = "Divinity"
        self.assertEqual(len(divinity_wing_layout(settings, shifted)), 2)

    def test_all_overlay_themes_are_unlocked_by_default(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["show_text"] = False
        settings["overlay_themes"] = {"bars": "Divinity", "skills": "Abyssal", "buffs": "Kalguuran"}
        self.assertEqual(tuple(overlay_theme(settings, module) for module in ("bars", "skills", "buffs")),
                         ("Divinity", "Abyssal", "Kalguuran"))
        with (patch("vaal_overlay._overlay_skin_theme", return_value=None) as render_theme,
              patch("vaal_overlay._overlay_skin")):
            _create_resource_bar(Mock(), "life", (0, 0, 200, 20), settings, 1, 1)
        render_theme.assert_called_once_with((0, 0, 200, 20), "Divinity")

    def test_header_has_website_and_patreon_buttons_without_login(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = VaalAurasApp.__new__(VaalAurasApp)
            app.root = root
            header = tk.Frame(root)
            app._build_header(header)
            app._layout_header_actions(1000)
            badge, *buttons = app._header_action_windows
            self.assertEqual(
                [widget for _, widget, _ in buttons],
                [app.discord_button, app.twitch_button, app.patreon_button,
                 app.website_button, app.launch_poe2_button, app.hotkeys_button],
            )
            for (right, _, _), (left, _, _) in zip([badge, *buttons], buttons):
                self.assertEqual(app._header_canvas.bbox(right)[0] - app._header_canvas.bbox(left)[2], 8)
            self.assertFalse(hasattr(app, "membership_button"))
            self.assertFalse(hasattr(app, "logout_button"))
            self.assertEqual(app.website_button.cget("text"), "")
            self.assertTrue(hasattr(app.website_button, "image"))
            globe = app._website_icon(20)
            pixels = globe.get_flattened_data() if hasattr(globe, "get_flattened_data") else globe.getdata()
            opaque = [px[:3] for px in pixels if px[3] > 200]
            self.assertTrue(opaque)
            self.assertIn((244, 231, 216), opaque)
            self.assertEqual(app.patreon_button.cget("bg"), "#ff424d")
            self.assertTrue(hasattr(app.patreon_button, "image"))
            with patch("vaal_controls.webbrowser.open_new_tab") as open_tab:
                app.website_button.invoke()
                app.patreon_button.invoke()
                app.twitch_button.invoke()
                app.discord_button.invoke()
            self.assertEqual(
                [call.args[0] for call in open_tab.call_args_list],
                [
                    "https://vaalauras.com",
                    "https://patreon.com/SayakaNyokota",
                    "https://www.twitch.tv/icddsayaka",
                    "https://discord.com/invite/zQyRMTszXk",
                ],
            )
        finally:
            root.destroy()

    def test_divinity_wing_art_is_transparent_and_mirrored(self):
        right = overlay_frame(74, 90, "Divinity", "wing_right")
        left = overlay_frame(74, 90, "Divinity", "wing_left")
        self.assertEqual(right.size, (74, 90))
        self.assertEqual(right.getchannel("A").getextrema(), (0, 255))
        self.assertEqual(left.tobytes(), ImageOps.mirror(right).tobytes())

    def test_resource_stack_defaults_migrate_the_legacy_default_order(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        settings = app._settings_from_data({})
        self.assertEqual(settings["bar_order_left"], ["ward", "shield", "life"])
        self.assertEqual(settings["bar_order_right"], ["rage", "darkness", "spirit", "mana"])
        legacy = app._settings_from_data({"config_version": 13, "bar_order_right": ["rage", "mana", "spirit"]})
        self.assertEqual(legacy["bar_order_right"], settings["bar_order_right"])
        custom = ["mana", "darkness", "spirit", "rage"]
        saved = app._settings_from_data({"config_version": 17, "bar_order_right": custom})
        self.assertEqual(saved["bar_order_right"], custom)

    def test_overlay_graphics_round_trips_and_defaults_to_vaal(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        self.assertEqual(OVERLAY_GRAPHICS, ("Vaal", "Divinity", "Abyssal", "Kalguuran", "Modern"))
        for graphics in OVERLAY_GRAPHICS:
            with self.subTest(graphics=graphics):
                settings = app._settings_from_data({"overlay_graphics": graphics})
                self.assertTrue(all(overlay_theme(settings, module) == graphics for module in OVERLAY_THEME_MODULES))
        self.assertEqual(app._settings_from_data({})["overlay_graphics"], "Vaal")
        self.assertEqual(app._settings_from_data({"overlay_graphics": "Modern"})["overlay_graphics"], "Modern")
        self.assertEqual(app._settings_from_data({"overlay_graphics": "Unknown"})["overlay_graphics"], "Vaal")

    def test_module_themes_override_legacy_theme_independently(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        settings = app._settings_from_data({
            "overlay_graphics": "Vaal",
            "overlay_themes": {"buffs": "Abyssal", "debuffs": "Kalguuran", "bars": "Divinity",
                               "skills": "Modern", "charms": "Unknown", "setup": "Divinity"},
        })
        self.assertEqual(settings["overlay_themes"],
                         {"buffs": "Abyssal", "debuffs": "Kalguuran", "bars": "Divinity", "skills": "Modern"})
        self.assertEqual([overlay_theme(settings, module) for module in OVERLAY_THEME_MODULES],
                         ["Divinity", "Modern", "Abyssal", "Kalguuran", "Vaal", "Vaal"])

    def test_stylized_frames_fit_their_elements_and_leave_centers_clear(self):
        for kind in ("resource", "skill", "buff", "debuff", "charm"):
            size = (150, 21) if kind == "resource" else (40, 40)
            width, height = size
            with self.subTest(kind=kind):
                frames = [overlay_frame(*size, theme, kind) for theme in tuple(t for t in OVERLAY_GRAPHICS if t != "Modern")]
                self.assertEqual(len({frame.tobytes() for frame in frames}), len(frames))
                for frame in frames:
                    self.assertEqual(frame.size, size)
                    edge = frame.getchannel("A").crop((width // 2 - 1, 0, width // 2 + 2, 5))
                    self.assertGreater(edge.getextrema()[1], 190)
                    self.assertLess(frame.getpixel((width // 2, height // 2))[3], 24)

    def test_stylized_resource_corners_follow_border_setting(self):
        width, height = 220, 15
        for theme in tuple(t for t in OVERLAY_GRAPHICS if t != "Modern"):
            for radius in (0, 5):
                with self.subTest(theme=theme, radius=radius):
                    frame = overlay_frame(width, height, theme, "resource", radius, "#ffe4b2")
                    alpha = frame.getchannel("A")
                    corners = [(x, y) for x in (0, width - 1) for y in (0, height - 1)]
                    self.assertEqual([alpha.getpixel(corner) for corner in corners], [0 if radius else 255] * 4)

    def test_resource_fill_reserves_endcap_space_only_for_life_and_mana(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["show_text"] = False
        x, y, width, height = 18, 8, 220, 25
        for theme in OVERLAY_GRAPHICS:
            for name in settings["bar_styles"]:
                with self.subTest(theme=theme, bar=name):
                    settings["overlay_graphics"] = theme
                    canvas = Mock()
                    skin_theme = None if theme == "Modern" else theme
                    endcaps = name in ("life", "mana")
                    with patch("vaal_overlay._overlay_skin_theme", return_value=skin_theme), \
                         patch("vaal_overlay._overlay_skin") as skin:
                        bar = _create_resource_bar(canvas, name, (x, y, width, height), settings, 1, 1,
                                                   available_themes=OVERLAY_GRAPHICS)
                    self.assertEqual(skin.call_args.args[3], "resource" if endcaps else "resource_border")
                    inset = resource_ornament_width(width, height) if skin_theme and endcaps else 1
                    for current in (50, 100):
                        _update_resource_bar(canvas, name, bar, {name: (current, 100)}, settings)
                        edges = canvas.coords.call_args.args[1::2]
                        self.assertEqual(min(edges), x + inset)
                        self.assertEqual(max(edges), x + inset + (width - 2 * inset) * current // 100)

    def test_resource_border_retains_rail_art_without_endcaps(self):
        for theme in tuple(t for t in OVERLAY_GRAPHICS if t != "Modern"):
            with self.subTest(theme=theme):
                ornamented = overlay_frame(220, 25, theme, "resource")
                border = overlay_frame(220, 25, theme, "resource_border")
                rail = (40, 0, 180, 3)
                self.assertEqual(ornamented.crop(rail).tobytes(), border.crop(rail).tobytes())
                end = (3, 8, 18, 17)
                self.assertNotEqual(ornamented.crop(end).tobytes(), border.crop(end).tobytes())

    def test_stylized_skill_frames_cover_the_artwork_perimeter(self):
        for theme in tuple(t for t in OVERLAY_GRAPHICS if t != "Modern"):
            for size in (14, 44, 68, 96):
                with self.subTest(theme=theme, size=size):
                    frame = overlay_frame(size, size, theme, "skill")
                    alpha = frame.getchannel("A")
                    edge_width = 3 if theme != "Vaal" and size >= 44 else 1
                    edges = ((0, 0, edge_width, size), (size - edge_width, 0, size, size),
                             (0, 0, size, edge_width), (0, size - edge_width, size, size))
                    self.assertTrue(all(alpha.crop(edge).getextrema() == (255, 255) for edge in edges))
                    self.assertEqual(alpha.getpixel((size // 2, size // 2)), 0)

    def test_stylized_effect_frames_cover_the_inset_artwork_edges(self):
        for theme in tuple(t for t in OVERLAY_GRAPHICS if t != "Modern"):
            for kind in ("buff", "debuff"):
                for size in (8, 24, 40, 68, 96):
                    with self.subTest(theme=theme, kind=kind, size=size):
                        alpha = overlay_frame(size, size, theme, kind).getchannel("A")
                        edges = ((0, 0, 2, size), (size - 2, 0, size, size),
                                 (0, 0, size, 2), (0, size - 2, size, size))
                        self.assertTrue(all(alpha.crop(edge).getextrema() == (255, 255) for edge in edges))
                        self.assertLess(alpha.getpixel((size // 2, size // 2)), 24)

    def test_empty_slot_seals_stay_inside_the_frame(self):
        for theme in OVERLAY_GRAPHICS:
            with self.subTest(theme=theme):
                seal = overlay_frame(40, 40, theme, "seal")
                self.assertEqual(seal.size, (40, 40))
                self.assertGreater(seal.getpixel((20, 20))[3], 150)
                self.assertEqual(seal.getpixel((1, 1))[3], 0)
        self.assertEqual(overlay_frame(40, 40, "Vaal", "seal").tobytes(),
                         overlay_frame(40, 40, "Modern", "seal").tobytes())

    def test_overlay_scene_includes_enabled_skill_cooldown_text_in_bounds(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        font = Mock()
        font.measure.return_value = 32
        font.metrics.return_value = 20
        renderer._cd_text_style = Mock(return_value=(font, 0, -350))
        monitor = {"width": REFERENCE_SIZE[0], "height": REFERENCE_SIZE[1]}

        renderer.settings["skills"].update(enabled=True, show_cd_text=True)
        visible = renderer._overlay_scene(monitor, hidden_bars=())
        renderer._cd_text_style.assert_called_once()
        self.assertTrue(visible[3])

        renderer.settings["skills"]["show_cd_text"] = False
        hidden = renderer._overlay_scene(monitor, hidden_bars=())
        self.assertLess(visible[-1][1], hidden[-1][1])
        renderer._cd_text_style.assert_called_once()

    def test_custom_effect_bars_share_the_native_scan_and_keep_independent_rules(self):
        renderer = OverlayRenderer()
        renderer.settings = settings = deepcopy(DEFAULT_SETTINGS)
        buff_bar, debuff_bar, *_ = CUSTOM_EFFECT_BARS
        settings[buff_bar] = new_effect_bar("buffs")
        settings[debuff_bar] = new_effect_bar("debuffs")
        settings[buff_bar]["rules"] = {"Guard": {"display": "auto"}}
        settings[debuff_bar]["rules"] = {"Enfeeble": {"display": "2"}}
        settings["debuffs"]["enabled"] = False
        renderer._effect_trackers = {kind: DebuffTracker() for kind in ("buffs", "debuffs")}
        renderer._effect_trackers["buffs"].update([
            DebuffObservation("Guard", icon_path="guard"),
            DebuffObservation("War Banner", icon_path="banner", source_slot=1),
        ])
        renderer._effect_trackers["debuffs"].update([
            DebuffObservation("Enfeeble", icon_path="enfeeble"),
            DebuffObservation("Shocked", icon_path="shocked", source_slot=1),
        ])
        self.assertTrue(effect_capture_enabled(settings, "debuffs"))
        self.assertFalse(effect_capture_enabled(settings, "debuffs", include_custom=False))
        views = {slot: view.artwork for slot, view in renderer._effect_views()}
        self.assertEqual(views, {"buff_1": "banner", EFFECT_SLOT_KEYS[buff_bar]["1"]: "guard",
                                 EFFECT_SLOT_KEYS[debuff_bar]["2"]: "enfeeble"})

    def test_overlay_applies_effect_filters_and_custom_bars_by_default(self):
        renderer = OverlayRenderer()
        settings = renderer.settings = deepcopy(DEFAULT_SETTINGS)
        settings["skills"]["show_cd_text"] = False
        renderer._effect_trackers = {kind: DebuffTracker() for kind in ("buffs", "debuffs")}
        for kind, custom in zip(renderer._effect_trackers, CUSTOM_EFFECT_BARS):
            settings[kind].update(show_unconfigured=False, rules={
                "Example": {"display": "hidden", "glow_enabled": True, "glow": "#ff0000"},
                "Pinned": {"display": "2"},
            })
            settings[custom] = new_effect_bar(kind)
            settings[custom]["rules"] = {"Example": {"display": "auto"}}
            renderer._effect_trackers[kind].update([
                DebuffObservation("Pinned", icon_path="pinned"),
                DebuffObservation("Example", icon_path=kind, source_slot=1),
                DebuffObservation("Other", icon_path="other", source_slot=2),
            ])

        views = dict(renderer._effect_views())
        self.assertEqual(
            {slot: view.artwork for slot, view in views.items()},
            {
                "buff_2": "pinned",
                "2": "pinned",
                EFFECT_SLOT_KEYS[CUSTOM_EFFECT_BARS[0]]["1"]: "buffs",
                EFFECT_SLOT_KEYS[CUSTOM_EFFECT_BARS[1]]["1"]: "debuffs",
            },
        )
        monitor = {"width": REFERENCE_SIZE[0], "height": REFERENCE_SIZE[1]}
        effects = renderer._overlay_scene(monitor, hidden_bars=())[4]
        self.assertIn(EFFECT_SLOT_KEYS[CUSTOM_EFFECT_BARS[0]]["1"], effects)

    def test_custom_slots_move_resize_and_round_trip_through_layout_presets(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        group = CUSTOM_EFFECT_BARS[0]
        settings[group] = new_effect_bar("buffs")
        first = EFFECT_SLOT_KEYS[group]["1"]
        _, _, _, before, _ = _editable_layout(settings)
        position = {"x": -80, "y": -170}
        settings[group]["positions"]["1"] = position
        _set_effect_geometry(settings, group, "slot_size", 52)
        _, _, _, after, _ = _editable_layout(settings)
        self.assertEqual(after[first], (-80, -170, 52, 52))
        self.assertEqual(after["buff_1"], before["buff_1"])
        saved = layout_snapshot(settings)
        settings[group]["positions"].clear()
        settings[group]["rules"] = {"Guard": {"display": "auto"}}
        apply_layout(settings, saved)
        self.assertEqual(settings[group]["positions"], {"1": position})
        self.assertEqual(settings[group]["rules"], {"Guard": {"display": "auto"}})
        settings[group] = new_effect_bar()
        _, _, _, removed, _ = _editable_layout(settings)
        self.assertNotIn(first, removed)
        self.assertIn("buff_1", removed)

    def test_zero_skill_cooldown_suppresses_live_state_and_sample_swipe(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        renderer._skill_cooldown_states = {"slot_e": _SkillCooldownState(0.8, timer_end=15.0, swipe_until=15.0)}
        slot = {"id": "slot_e", "cooldown": 6.0}
        self.assertGreater(renderer._slot_cd_view(slot, 11.0)[0], 0)
        self.assertGreater(renderer._sample_cooldown(slot, 11.0)[0], 0)

        slot["cooldown"] = 0.0
        self.assertIsNone(renderer._slot_cd_view(slot, 11.0))
        self.assertIsNone(renderer._sample_cooldown(slot, 11.0))

    def test_unlock_escape_removes_one_selection_at_a_time(self):
        editor = LayoutEditor.__new__(LayoutEditor)
        editor.hidden = set()
        editor.canvas = Mock()
        editor.draw = Mock()
        editor.menu = Mock()
        editor.menu.dismiss.return_value = False
        editor.close = Mock()
        editor.pick = Mock(side_effect=("life", "mana", "buff_1", "buff_1"))
        editor.select("buff_1")
        for _ in range(4):
            editor.extend_selection(None)

        for group, selected in ((["life", "mana"], "mana"), (["life"], "life"), ([], None)):
            self.assertEqual(editor.escape(), "break")
            self.assertEqual(editor.group, group)
            self.assertEqual(editor.selected, selected)
            editor.close.assert_not_called()
        editor.escape()
        editor.close.assert_called_once_with(False)

    def test_preview_escape_removes_one_selection_at_a_time_and_cancels_drag(self):
        app = LayoutPreview()
        app.preview = Mock()
        app._preview_layout_menu = Mock()
        app._preview_layout_menu.dismiss.return_value = False
        app._refresh_preview = Mock()
        app._sync_bar_editor = Mock()
        app._selected_bars = ("life", "mana")
        app._selected_effect_slots = ()
        app._selected_skill_elements = ()
        app._bar_drag = {"name": "mana", "placement": {"x": 10, "y": 20}}
        app._drag_source, app._drag_target = "slot_q", "slot_e"

        self.assertEqual(app._preview_escape(), "break")
        self.assertEqual(app._selected_bars, ("life",))
        self.assertIsNone(app._bar_drag)
        self.assertIsNone(app._drag_source)
        self.assertIsNone(app._drag_target)
        self.assertEqual(app._preview_escape(), "break")
        self.assertEqual(app._selected_bars, ())

    def test_preview_escape_dismisses_menu_then_clears_slots_and_skill_rows(self):
        app = LayoutPreview()
        app.preview = Mock()
        app._preview_layout_menu = Mock()
        app._preview_layout_menu.dismiss.side_effect = (True, False, False, False)
        app._refresh_preview = Mock()
        app._sync_bar_editor = Mock()
        app._selected_bars = ("life",)
        app._selected_effect_slots = ("buff_1", "charm_1")
        app._selected_skill_elements = ()

        self.assertEqual(app._preview_escape(), "break")
        self.assertEqual(app._selected_effect_slots, ("buff_1", "charm_1"))
        app._preview_escape()
        self.assertEqual(app._selected_effect_slots, ("buff_1",))
        app._preview_escape()
        self.assertEqual(app._selected_effect_slots, ())
        self.assertEqual(app._selected_bars, ())

        app._selected_skill_elements, app._selected_bars = ("row:0",), ("mana",)
        app._preview_escape()
        self.assertEqual(app._selected_skill_elements, ())
        self.assertEqual(app._selected_bars, ())

    def test_shift_selected_slots_nudge_together_without_detaching_automatic_followers(self):
        app = LayoutPreview()
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.settings["buffs"]["positions"]["3"] = {"x": -600, "y": -32}
        app._preview_hidden_bars = ()
        app._selected_effect_slots = ()
        app._drag_source = app._bar_drag = None
        app.preview = Mock()
        app._refresh_preview = Mock()
        app._appearance_changed = Mock()
        _, _, _, before, _ = _editable_layout(app.settings)
        app._effect_slot_rects = before

        for key in ("buff_1", "buff_2", "1", "1", "1"):
            x, y, _, _ = before[key]
            app._preview_press(SimpleNamespace(x=x + 1, y=y + 1), extend=True)
        self.assertEqual(app._selected_effect_slots, ("buff_1", "buff_2", "1"))
        app._nudge_bars(1, -1)

        _, _, _, after, _ = _editable_layout(app.settings)
        for key in app._selected_effect_slots:
            x, y, w, h = before[key]
            self.assertEqual(after[key], (x + 1, y - 1, w, h))
        self.assertEqual(after["buff_3"], before["buff_3"])
        self.assertNotIn("2", app.settings["buffs"]["positions"])

    def test_preview_drags_first_charm_without_moving_other_slots(self):
        app = LayoutPreview()
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.settings["preview_snap"] = False
        app.settings["layout_anchors"].clear()
        app.settings["charms"]["positions"]["1"] = {"x": -120, "y": 50}
        app._preview_hidden_bars = ()
        app._selected_effect_slots = ()
        app._selected_skill_elements = ()
        app._drag_source = app._bar_drag = None
        app._preview_transform = (0, 0, 1)
        app.preview = Mock()
        app._refresh_preview = Mock()
        app._appearance_changed = Mock()
        _, _, _, before, _ = _editable_layout(app.settings)
        app._effect_slot_rects = before

        x, y, w, h = before["charm_1"]
        app._preview_press(SimpleNamespace(x=x + 1, y=y + 1))
        app._preview_release(SimpleNamespace(x=x + 31, y=y + 11))

        _, _, _, after, _ = _editable_layout(app.settings)
        self.assertEqual(after["charm_1"], (x + 30, y + 10, w, h))
        self.assertEqual(after["charm_2"], before["charm_2"])
        self.assertEqual(after["charm_3"], before["charm_3"])

    def test_preview_group_keeps_transitive_anchors_and_respects_snapping(self):
        for snap in (False, True):
            with self.subTest(snap=snap):
                app = LayoutPreview()
                app.settings = deepcopy(DEFAULT_SETTINGS)
                app.settings["preview_snap"] = snap
                link = {"primary": {"target": "buff_2", "edge": "right", "x": 3, "y": .5}}
                app.settings["layout_anchors"] = {"buff_3": link}
                app._preview_hidden_bars = ()
                app._selected_effect_slots = ("buff_1", "buff_2", "buff_3", "1")
                app._selected_skill_elements = ()
                app._drag_source = app._bar_drag = None
                app._preview_transform = (0, 0, 1)
                app.preview = Mock()
                app._refresh_preview = Mock()
                app._appearance_changed = Mock()
                _, _, _, before, _ = _editable_layout(app.settings)
                app._effect_slot_rects = before

                x, y, _, _ = before["buff_1"]
                app._preview_press(SimpleNamespace(x=x + 2, y=y + 2))
                app._preview_release(SimpleNamespace(x=x + 9, y=y - 11))
                app._nudge_bars(0, -1)

                # The selection spans the screen center, so snapping holds its horizontal center.
                dx, dy = (0, -15) if snap else (7, -14)
                _, _, _, after, _ = _editable_layout(app.settings)
                for key in ("buff_1", "buff_2", "buff_3", "1"):
                    px, py, w, h = before[key]
                    self.assertEqual(after[key], (px + dx, py + dy, w, h))
                self.assertEqual(app.settings["layout_anchors"]["buff_3"], link)

    def test_moving_lead_effect_slot_leaves_unselected_slots_in_place(self):
        for kind in ("buffs", "debuffs"):
            for group in (kind, CUSTOM_EFFECT_BARS[0]):
                for count in (1, 2, 4):
                    with self.subTest(kind=kind, group=group, selected_slots=count):
                        settings = deepcopy(DEFAULT_SETTINGS)
                        if group != kind:
                            settings[group] = new_effect_bar(kind)
                        settings[group].update(enabled=True, slot_count=4)
                        keys = tuple(EFFECT_SLOT_KEYS[group][str(slot)] for slot in range(1, 5))
                        _, _, _, before, parents = _editable_layout(settings)
                        screen = (-settings["center_x"], -settings["frame_y"], *REFERENCE_SIZE)
                        selected = keys[:count]
                        settings["layout_anchors"].update(
                            _move_layout_group(selected, before, settings["layout_anchors"], parents, screen, 12, 9)
                        )
                        _, _, _, after, _ = _editable_layout(settings)
                        for key in keys:
                            x, y, w, h = before[key]
                            expected = (x + 12, y + 9, w, h) if key in selected else before[key]
                            self.assertEqual(after[key], expected)

    def test_preview_moves_skill_rows_and_their_attachments_using_layout_anchors(self):
        app = LayoutPreview()
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.settings["layout_anchors"].clear()
        app.settings["bar_positions"]["mana"] = {"row": 0, "edge": "below", "rank": 0}
        skills = deepcopy(app.settings["skills"]["slots"])
        app._preview_hidden_bars = ()
        app._selected_effect_slots = ()
        app._selected_skill_elements = ()
        app._drag_source = app._bar_drag = None
        app._preview_transform = (0, 0, 1)
        app.preview = Mock()
        app._refresh_preview = Mock()
        app._appearance_changed = Mock()
        bars, rows, app._skill_slot_rects, app._effect_slot_rects, _ = _editable_layout(app.settings)
        app._preview_skill_rows = {f"row:{key}": rect for key, rect in rows.items()}

        x, y, w, h = rows[0]
        app._preview_press(SimpleNamespace(x=x + 1, y=y + 1, state=0))
        destination = SimpleNamespace(x=-39, y=y - 119, state=0)
        app._preview_drag(destination)
        self.assertNotIn("row:0", app.settings["layout_anchors"])
        app._preview_release(destination)
        dragged_row = _editable_layout(app.settings)[1][0]
        self.assertNotEqual(dragged_row[:2], (x, y))
        app._nudge_bars(1, -1)

        moved_bars, moved_rows, moved_slots, _, _ = _editable_layout(app.settings)
        self.assertEqual(moved_rows[0], (dragged_row[0] + 1, dragged_row[1] - 1, w, h))
        self.assertEqual(moved_rows[1], rows[1])
        dx, dy = moved_rows[0][0] - x, moved_rows[0][1] - y
        bx, by, bw, bh = bars["mana"]
        self.assertEqual(moved_bars["mana"], (bx + dx, by + dy, bw, bh))
        self.assertEqual(moved_slots["slot_q"], moved_rows[0][:2] + (h, h))
        self.assertEqual(app.settings["skills"]["slots"], skills)
        restored = deepcopy(DEFAULT_SETTINGS)
        apply_layout(restored, layout_snapshot(app.settings))
        self.assertEqual(_editable_layout(restored)[1], moved_rows)

    def test_both_editors_snap_flask_one_pixel_from_two_neighbors(self):
        flask, exerted = "flask_mana", "exerted:infernal_cry"
        base = {flask: (330, 150, 40, 20), exerted: (100, 190, 150, 30), "rage": (245, 220, 120, 20)}
        app = LayoutPreview()
        app.settings = {"center_x": 0, "frame_y": 0, "layout_anchors": {}, "preview_snap": True}
        app.preview = Mock()
        app._preview_hidden_bars = ()
        app._preview_transform = (0, 0, 1)
        app._selected_effect_slots = ()
        app._selected_skill_elements = ()
        app._drag_source = app._bar_drag = None
        app._effect_slot_rects = {flask: base[flask], exerted: base[exerted]}
        app._layout_geometry = Mock(return_value=({"rage": base["rage"]}, {}, {}, app._effect_slot_rects, {}))
        app._refresh_preview = Mock()
        app._appearance_changed = Mock()

        def pointer(x, y, scale=1):
            return SimpleNamespace(x=x * scale + 1, y=y * scale + 1, state=0)

        app._preview_press(pointer(330, 150))
        app._preview_release(pointer(253, 202))
        saved = app.settings["layout_anchors"]
        self.assertEqual(saved[flask]["snap_x"], {"target": exerted, "edge": "right"})
        self.assertEqual(saved[flask]["snap_y"], {"target": "rage", "edge": "above"})

        for scale in (1, 2):
            with self.subTest(scale=scale):
                editor = LayoutEditor.__new__(LayoutEditor)
                editor.screen = (0, 0, *(dimension * scale for dimension in REFERENCE_SIZE))
                editor.sx = editor.sy = scale
                editor.anchors, editor.parents = {}, {}
                editor.group, editor.selected = [flask], flask
                editor.picking_target = False
                editor.guides = (None, None)
                editor.hit_order = list(base)
                editor.grid = editor.snap_elements = SimpleNamespace(get=lambda: True)
                editor.grid_size = "Small"
                editor.canvas = Mock()
                scaled = {key: tuple(dimension * scale for dimension in rect) for key, rect in base.items()}

                def draw():
                    editor.rects = resolve_positions(scaled, editor.anchors, {}, editor.screen, scale, scale)

                editor.draw = draw
                draw()
                editor.press(pointer(330, 150, scale))
                editor.move(pointer(253, 202, scale))
                previewed = editor.rects[flask]
                editor.release(pointer(253, 202, scale))
                expected = (250 * scale + 1, 200 * scale - 1, 40 * scale, 20 * scale)
                self.assertEqual(previewed, expected)
                self.assertEqual(editor.rects[flask], expected)
                restored = resolve_positions(scaled, clean_anchors(saved), {}, editor.screen, scale, scale)
                self.assertEqual(restored[flask], expected)
                editor.move_to(expected[0] + 1, expected[1])
                self.assertEqual(editor.rects[flask], (expected[0] + 1, *expected[1:]))
                self.assertNotIn("snap_x", editor.anchors[flask])
                self.assertIn("snap_y", editor.anchors[flask])

    def test_unlock_moves_only_selected_charms_with_legacy_row_anchor(self):
        for group in (["charm_1"], ["charm_1", "charm_2"], list(CHARM_SLOT_KEYS.values())):
            with self.subTest(group=group):
                settings = deepcopy(DEFAULT_SETTINGS)
                editor = LayoutEditor.__new__(LayoutEditor)
                editor.screen = (0, 0, *REFERENCE_SIZE)
                editor.sx = editor.sy = 1
                editor.anchors = {"charm_1": {"primary": {
                    "target": "screen", "edge": "center", "x": -46, "y": 36,
                }}}
                editor.selected = "charm_1"
                editor.group = group

                def draw():
                    _, _, _, slots, editor.parents = _editable_layout(settings, anchors=editor.anchors)
                    editor.rects = {key: (x + settings["center_x"], y + settings["frame_y"], w, h)
                                    for key, (x, y, w, h) in slots.items()}

                editor.draw = draw
                draw()
                before = editor.rects
                x, y, _, _ = before["charm_1"]
                editor.move_to(x + 30, y + 10)
                for key in CHARM_SLOT_KEYS.values():
                    x, y, w, h = before[key]
                    expected = (x + 30, y + 10, w, h) if key in group else before[key]
                    self.assertEqual(editor.rects[key], expected)

    def test_intro_badge_renders_enlarged_logo_without_podium_and_smooth_eye(self):
        badge = IntroBadge.__new__(IntroBadge)
        badge.logo = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        badge.logo.paste((180, 60, 45, 255), (24, 24, 232, 232))
        badge.logo.paste((220, 20, 20, 5), (0, 0, 256, 20))
        badge.gazes = IntroBadge._build_gazes()
        badge.size = (240, 240)
        badge.photo = Mock()
        badge.window = Mock()

        self.assertFalse(hasattr(badge, "backdrop"))
        self.assertEqual(len(badge.gazes), 6)
        self.assertEqual(badge.gazes[0], (0, 0))
        self.assertEqual(badge.gazes[-1], (0, 0))
        self.assertGreaterEqual(len(set(badge.gazes)), 4)

        badge.draw(0.5)

        pasted = badge.photo.paste.call_args.args[0]
        alpha = pasted.getchannel("A")
        bbox = alpha.getbbox()
        self.assertIsNotNone(bbox)
        self.assertGreaterEqual(bbox[2] - bbox[0], 115)
        self.assertIsNone(alpha.crop((0, 0, 240, 20)).getbbox())

    def test_intro_badge_lifts_above_overlay_and_supports_blink_and_rare_twitch_lock(self):
        from vaal_layout_editor import (
            INTRO_DURATION, INTRO_FADE_OUT, INTRO_TWITCH_CHANCE, INTRO_TWITCH_DURATION, INTRO_TWITCH_START,
        )
        from vaal_brand import (
            TWITCH_BLINK_DURATION, TWITCH_LOCK_DURATION, TWITCH_PHASE_DURATION, TWITCH_TOTAL_DURATION,
        )

        # Middle badge sits cleanly above vertical screen center on every resolution so Skill row 1 does not overlap.
        for width, height in ((1280, 720), (1920, 1080), (2560, 1440)):
            monitor = {"left": 0, "top": 0, "width": width, "height": height}
            x, y = IntroBadge._badge_origin(monitor, 240, 240)
            self.assertEqual(x, (width - 240) // 2)
            self.assertLess(y, (height - 240) // 2)
            # Bottom of settled 152 px emblem clears the default overlay top (y=600 at 1080p).
            emblem_bottom = y + (240 + 152) // 2
            self.assertLess(emblem_bottom, round(600 * height / 1080) - 10)

        # Rare-ish blink mode blinks during the standard intro.
        blink_badge = IntroBadge.__new__(IntroBadge)
        blink_badge.gazes = IntroBadge._build_gazes()
        blink_badge._init_animation_mode("blink")
        self.assertEqual(blink_badge.duration, INTRO_DURATION)
        self.assertIsNotNone(blink_badge.blink_at)
        self.assertEqual(blink_badge.blink(blink_badge.blink_at + 0.08), 1.0)
        self.assertEqual(blink_badge.blink(0.0), 0.0)

        # Very rare (1% chance) 5-second sequence: 2s twitch -> 1s blink -> 2s stare -> normal fade.
        self.assertEqual(INTRO_TWITCH_CHANCE, 0.01)
        self.assertEqual(TWITCH_PHASE_DURATION, 2.0)
        self.assertEqual(TWITCH_BLINK_DURATION, 1.0)
        self.assertEqual(TWITCH_LOCK_DURATION, 2.0)
        self.assertEqual(TWITCH_TOTAL_DURATION, 5.0)
        self.assertAlmostEqual(INTRO_TWITCH_DURATION, INTRO_TWITCH_START + 5.0 + INTRO_FADE_OUT, places=6)

        twitch_badge = IntroBadge.__new__(IntroBadge)
        twitch_badge.logo = Image.new("RGBA", (256, 256), (120, 40, 40, 255))
        twitch_badge.gazes = IntroBadge._build_gazes()
        twitch_badge.size = (240, 240)
        twitch_badge.photo = Mock()
        twitch_badge.window = Mock()
        twitch_badge._init_animation_mode("twitch")
        self.assertEqual(twitch_badge.duration, INTRO_TWITCH_DURATION)
        twitches = [twitch_badge.gaze(INTRO_TWITCH_START + t) for t in (0.02, 0.45, 0.95, 1.45, 1.92)]
        self.assertGreaterEqual(len(set(twitches)), 4)
        self.assertEqual(twitch_badge.blink(INTRO_TWITCH_START + 1.95), 0.0)
        blink_peak_t = INTRO_TWITCH_START + TWITCH_PHASE_DURATION + TWITCH_BLINK_DURATION * 0.42
        self.assertEqual(twitch_badge.blink(blink_peak_t), 1.0)
        self.assertEqual(twitch_badge.gaze(blink_peak_t), (0, 0))
        lock_start = INTRO_TWITCH_START + TWITCH_PHASE_DURATION + TWITCH_BLINK_DURATION
        self.assertAlmostEqual(twitch_badge.duration - lock_start, TWITCH_LOCK_DURATION + INTRO_FADE_OUT, places=6)
        for offset in (0.05, 1.00, 1.95):
            self.assertEqual(twitch_badge.gaze(lock_start + offset), (0, 0))
            self.assertEqual(twitch_badge.blink(lock_start + offset), 0.0)
        # Remains fully opaque through the entire 2s stare, then fades out smoothly like normal.
        twitch_badge.draw(lock_start + TWITCH_LOCK_DURATION)
        self.assertAlmostEqual(twitch_badge.window.attributes.call_args.args[1], 1.0, places=5)
        twitch_badge.draw(lock_start + TWITCH_LOCK_DURATION + INTRO_FADE_OUT * 0.5)
        self.assertAlmostEqual(twitch_badge.window.attributes.call_args.args[1], 0.5, places=5)
        self.assertTrue(twitch_badge.photo.paste.called)
