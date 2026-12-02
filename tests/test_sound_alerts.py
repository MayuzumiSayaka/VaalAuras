import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, call

from vaal_app import VaalAurasApp
from vaal_config import DEFAULT_SETTINGS
from vaal_debuff_tracking import DebuffObservation, DebuffTracker
from vaal_flasks import FlaskView
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, select_layout_settings
from vaal_overlay import _update_resource_bar
from vaal_sound_alerts import SoundAlertState, SoundPlayer, normalize_sound_alerts


class SoundAlertTests(unittest.TestCase):
    def test_effect_gain_uses_the_tracked_row_and_rearms_after_expiry(self):
        state = SoundAlertState()
        tracker = DebuffTracker()
        effect = DebuffObservation("Bleeding")
        for time, observations, expected in (
            (1.0, [effect], []),
            (1.1, [], []),
            (1.2, [effect], []),
            (2.0, [], []),
            (3.0, [effect, effect], ["Bleeding"]),
            (4.0, [effect], []),
        ):
            tracker.update(observations, now=time)
            self.assertEqual(state.gained_effects("debuffs", tracker.current(time)), expected)

    def test_full_flask_requires_a_refill_in_the_same_slot(self):
        state = SoundAlertState()
        self.assertEqual(state.full_flasks((FlaskView("Life", 1.0), None)), [])
        self.assertEqual(state.full_flasks((FlaskView("Life", 0.5), FlaskView("Mana", 0.2))), [])
        views = FlaskView("New Life", 1.0), FlaskView("Mana", 1.0)
        self.assertEqual(state.full_flasks(views), ["mana"])
        self.assertEqual(state.full_flasks(views), [])
        state.reset()
        self.assertEqual(state.full_flasks(views), [])

    def test_life_crosses_the_threshold_once_and_rearms_after_healing(self):
        state = SoundAlertState()
        cases = ((40, .35, False), (35, .35, True), (15, .35, False), (80, .35, False),
                 (25, .35, True), (50, .35, False), (50, .55, False), (10, .55, False))
        for current, threshold, expected in cases:
            self.assertIs(state.resource_alert("life", (current, 100), threshold), expected)
        state.reset()
        self.assertFalse(state.resource_alert("life", (10, 100), .55))

    def test_resource_alerts_are_independent_and_rearm(self):
        state = SoundAlertState()
        for name, threshold, safe, active in (
            ("mana", .35, (36, 100), (35, 100)),
            ("rage", None, (39, 40), (40, 40)),
            ("darkness", None, (499, 500), (500, 500)),
        ):
            with self.subTest(name=name):
                self.assertFalse(state.resource_alert(name, active, threshold))
                self.assertFalse(state.resource_alert(name, safe, threshold))
                self.assertTrue(state.resource_alert(name, active, threshold))
                self.assertFalse(state.resource_alert(name, active, threshold))
                self.assertFalse(state.resource_alert(name, safe, threshold))
                self.assertTrue(state.resource_alert(name, active, threshold))
                self.assertFalse(state.resource_alert(name, (None, None), threshold))
                self.assertFalse(state.resource_alert(name, active, threshold))

    def test_resource_alert_colors_follow_live_values(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["low_mana"] = .50
        colors = settings["colors"]
        for name, below, limit, color in (
            ("mana", 51, 50, "mana_low"),
            ("rage", 99, 100, "rage_full"),
            ("darkness", 99, 100, "darkness_full"),
        ):
            with self.subTest(name=name):
                canvas = Mock()
                view = {"rect": (0, 0, 100, 10), "fill_rect": (0, 0, 100, 10), "radius": 0,
                        "fill_id": 1, "text_id": None, "last_state": None}
                for value, expected in ((below, name), (limit, color), (below, name)):
                    _update_resource_bar(canvas, name, view, {name: (value, 100)}, settings)
                    canvas.itemconfigure.assert_called_with(1, fill=colors[expected], state="normal")
                _update_resource_bar(canvas, name, view, {name: (0, 0)}, settings)
                canvas.itemconfigure.assert_called_with(1, state="hidden")

    def test_glory_alerts_migrate_and_resource_targets_are_validated(self):
        chime = {"preset": "Chime.ogg"}
        bell = {"preset": "Rising Bell.ogg"}
        alerts = {
            "skills": {"hammer of the gods": chime, "war banner": chime, "blink": bell},
            "glory": {"war banner": bell, "blink": bell},
            "mana": {"life": bell, "mana": chime},
            "rage": {"rage": bell},
            "darkness": {"darkness": chime},
        }
        self.assertEqual(normalize_sound_alerts(alerts), {
            "skills": {"blink": bell},
            "glory": {"hammer of the gods": chime, "war banner": bell},
            "mana": {"mana": chime},
            "rage": {"rage": bell},
            "darkness": {"darkness": chime},
        })

    def test_saved_layouts_restore_sounds_only_when_enabled(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        alerts = {"skills": {"blink": {"preset": "Chime.ogg", "volume": 35}}}
        settings["sound_alerts"] = alerts
        legacy = layout_snapshot(settings)
        self.assertNotIn("module_configs", legacy)

        settings["layout_specific_config"]["sounds"] = True
        settings["layout_presets"]["1"] = layout_snapshot(settings)
        settings["sound_alerts"] = {}
        settings["layout_presets"]["2"] = layout_snapshot(settings)
        settings["layout_presets"]["3"] = legacy
        app = VaalAurasApp.__new__(VaalAurasApp)
        settings = app._settings_with_presets(settings)
        presets = settings["layout_presets"]

        self.assertEqual(apply_layout(settings, presets["1"]), ("sounds",))
        self.assertEqual(settings["sound_alerts"], alerts)
        self.assertNotIn("sounds", settings["overlay_alpha"])
        self.assertEqual(apply_layout(settings, presets["3"]), ())
        self.assertEqual(settings["sound_alerts"], alerts)
        self.assertEqual(apply_layout(settings, presets["2"]), ("sounds",))
        self.assertEqual(settings["sound_alerts"], {})
        settings["layout_specific_config"]["sounds"] = False
        self.assertEqual(apply_layout(settings, presets["1"]), ())
        self.assertEqual(settings["sound_alerts"], {})

    def test_local_sound_settings_are_validated_and_excluded_from_layout_codes(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        selected = str(Path("custom alert.ogg").absolute())
        alerts = {"life": {"life": {"file": selected}}}
        settings["sound_alerts"] = alerts
        settings["layout_specific_config"].update(sounds=True, bars=True)
        settings["layout_presets"]["1"] = layout_snapshot(settings)
        self.assertEqual(normalize_sound_alerts({**alerts, "flasks": {"mana": {"preset": "../other.ogg"}},
                                                "skills": {"test": {"file": "relative.ogg"}}}), alerts)
        app = VaalAurasApp.__new__(VaalAurasApp)
        app._layout_share_settings = Mock(return_value=deepcopy(settings))
        menu = Mock()
        app._open_layout_export(menu, None)
        exported = decode_layout(menu.share_layout.call_args.kwargs["code"])
        self.assertNotIn("sound_alerts", exported)
        self.assertNotIn("sounds", exported["layout_specific_config"])
        self.assertEqual(exported["layout_presets"]["1"]["module_configs"].keys(), {"bars"})

        incoming = exported
        incoming["sound_alerts"] = {"life": {"life": {"preset": "Chime.ogg"}}}
        incoming["layout_specific_config"]["sounds"] = False
        incoming["layout_presets"]["1"]["module_configs"]["sounds"] = {"sound_alerts": incoming["sound_alerts"]}
        incoming["layout_presets"]["2"] = deepcopy(incoming["layout_presets"]["1"])
        imported = select_layout_settings(settings, incoming, IMPORT_SECTIONS)
        self.assertEqual(imported["sound_alerts"], alerts)
        self.assertTrue(imported["layout_specific_config"]["sounds"])
        self.assertEqual(imported["layout_presets"]["1"]["module_configs"]["sounds"], {"sound_alerts": alerts})
        self.assertEqual(imported["layout_presets"]["2"]["module_configs"].keys(), {"bars"})

    def test_alert_volume_is_optional_and_normalized_to_a_percentage(self):
        sound = {"preset": "Chime.ogg"}
        for raw, expected in ((0, 0), (42.8, 43), (-5, 0), (125, 100), ("55", None), (float("nan"), None)):
            with self.subTest(raw=raw):
                alerts = {"skills": {"blink": {**sound, "volume": raw}, "other": sound}}
                normalized = {**sound, "volume": expected} if expected is not None else sound
                self.assertEqual(normalize_sound_alerts(alerts), {"skills": {"blink": normalized, "other": sound}})

    def test_alert_capture_includes_hidden_glory_skills_and_resources(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.settings["skills"]["enabled"] = False
        slot = app.settings["skills"]["slots"][0]
        slot.update(name="Hammer of the Gods", enabled=False)
        app.settings["sound_alerts"] = {
            "glory": {"hammer of the gods": {"preset": "Chime.ogg"}},
            "mana": {"mana": {"preset": "Chime.ogg"}},
        }
        layout = app._compute_scan_layout({"width": 1920, "height": 1080})
        self.assertIn(slot["id"], layout["glory_boxes"])
        self.assertTrue(app._tracks_resource("mana", {"mana": False, "rage": False}))
        self.assertFalse(app._tracks_resource("rage", {"mana": False, "rage": False}))

    def test_playback_and_capture_work_without_membership(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = {"sound_alerts": {"skills": {
            "test": {"preset": "Chime.ogg"},
            "quieter": {"preset": "Chime.ogg", "volume": 25},
        }}}
        path = Path("vaal_sounds/Chime.ogg")
        app._sound_presets = {path.name: path}
        app._sound_player = Mock()
        app._sound_alert_notice = Mock()
        self.assertTrue(app._tracks_sound("skills"))
        self.assertFalse(app._tracks_sound("flasks"))
        app._play_sound_alert("skills", "test")
        app._play_sound_alert("skills", "quieter")
        self.assertEqual(app._sound_player.play.call_args_list, [call(path, volume=100), call(path, volume=25)])

    def test_playback_applies_volume_per_channel_for_the_same_clip(self):
        player = SoundPlayer()
        channel = Mock()
        other_channel = Mock()
        player._mixer = Mock()
        player._mixer.find_channel.side_effect = [channel, other_channel]
        clip = Mock()
        player.load = Mock(return_value=clip)
        path = Path("vaal_sounds/Chime.ogg")

        player.play(path, volume=25)
        player.play(path)
        player.play(path, volume=0)

        self.assertEqual(channel.method_calls, [call.set_volume(0.25), call.play(clip)])
        self.assertEqual(other_channel.method_calls, [call.set_volume(1.0), call.play(clip)])
        self.assertEqual(player.load.call_count, 2)
        clip.set_volume.assert_not_called()
