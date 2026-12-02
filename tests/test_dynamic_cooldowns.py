import tkinter as tk
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

import numpy as np

from vaal_app import VaalAurasApp
from vaal_capture import CaptureWorker
from vaal_config import CD_GLOW_SECONDS, CD_SWIPE_STEPS, DEFAULT_SETTINGS, REFERENCE_SIZE
from vaal_hud_layout import _editable_layout
from vaal_layout_presets import apply_layout, clean_module_configs, layout_snapshot
from vaal_overlay import OverlayRenderer
from vaal_skills import _SkillSwipeTracker
from tests.test_app_themes import _make_minimal_app, _walk_widgets


class DynamicCooldownTests(unittest.TestCase):
    def setUp(self):
        self.renderer = OverlayRenderer()
        self.renderer.settings = deepcopy(DEFAULT_SETTINGS)
        self.slot = self.renderer.settings["skills"]["slots"][0]
        self.slot["show_early_glow"] = False
        self.ready = np.full((64, 64, 3), 100, dtype=np.uint8)

    def observe(self, tracker, start_sector, now, *, multiplier=1.0):
        frame = self.ready.copy()
        if start_sector is not None:
            frame[tracker.sample_rows[start_sector:], tracker.sample_cols[start_sector:]] = 28
        state = tracker.observe(frame, 0, 0, False, self.slot.get("cooldown", 0) * multiplier, now,
                                dynamic_cd=self.slot.get("dynamic_cd", False), defer_ready_glow=multiplier > 1.0)
        self.renderer._skill_cooldown_states = {self.slot["id"]: state}
        return self.renderer._slot_cd_view(self.slot, now)

    def test_native_swipe_and_timer_follow_native_progress_and_speed(self):
        for warcry in (False, True):
            with self.subTest(warcry=warcry):
                self.slot.update(dynamic_cd=True, cooldown=0.0)
                tracker = _SkillSwipeTracker(64, 64, warcry=warcry)
                self.observe(tracker, None, 0)
                self.assertEqual(self.observe(tracker, 12, 1), (72, "", 0))
                self.assertEqual(self.observe(tracker, 18, 2), (60, "5.0", 0))
                self.assertEqual(self.observe(tracker, 24, 3), (48, "4.0", 0))
                step, text, _ = self.observe(tracker, 36, 4)
                self.assertEqual(step, 24)
                self.assertEqual(text, "3.0")
                self.assertLess(float(self.renderer._slot_cd_view(self.slot, 4.1)[1]), 2.8)
                self.assertIsNotNone(self.observe(tracker, None, 4.1))
                self.assertIsNone(self.observe(tracker, None, 4.2))

    def test_dynamic_cast_starts_correcting_on_the_first_measured_swipe_motion(self):
        self.slot.update(dynamic_cd=True, cooldown=30.0)
        tracker = _SkillSwipeTracker(64, 64, warcry=True)
        self.observe(tracker, None, 0)
        self.assertEqual(self.observe(tracker, 0, 0.05), (96, "30", 0))
        self.assertLess(self.observe(tracker, 0, 0.23)[0], 96)
        step, _, _ = self.observe(tracker, 4, 0.25)
        self.assertEqual(step, 88)
        timer = self.renderer._skill_cooldown_states[self.slot["id"]].dynamic_timer
        self.assertAlmostEqual(timer.remaining_at(0.25), 29.8)
        self.assertGreater(timer.rate, 1.0)
        interpolated = self.renderer._slot_cd_view(self.slot, 0.29)[0]
        self.assertLess(interpolated, step)
        self.assertEqual(self.observe(tracker, 4, 0.29)[0], interpolated)

    def test_dynamic_swipe_moves_through_the_first_second_of_unchanged_readings(self):
        self.slot.update(dynamic_cd=True, cooldown=30.0)
        tracker = _SkillSwipeTracker(64, 64, warcry=True)
        self.observe(tracker, None, 0)
        steps = [self.observe(tracker, 12, now)[0] for now in (0.1, 0.3, 0.5, 0.7, 0.9, 1.1)]
        self.assertTrue(all(before > after for before, after in zip(steps, steps[1:])), steps)
        self.assertEqual(steps[0] - steps[-1], 6)

    def test_dynamic_timer_starts_at_manual_duration_and_corrects_without_jumps(self):
        self.slot.update(name="Fortifying Cry", dynamic_cd=True, cooldown=30.0)
        tracker = _SkillSwipeTracker(64, 64, warcry=True)
        self.observe(tracker, None, 0)
        self.assertEqual(self.observe(tracker, 0, 0.1), (96, "30", 0))
        for sector, now in ((4, 0.5), (8, 0.9), (12, 1.3), (16, 1.4), (14, 1.5), (None, 1.55),
                            (26, 1.6), (21, 1.7), (28, 1.8), (None, 2.2)):
            sid = self.slot["id"]
            before = self.renderer._skill_cooldown_states[sid].dynamic_timer.remaining_at(now)
            view = self.observe(tracker, sector, now)
            self.assertIsNotNone(view)
            timer = self.renderer._skill_cooldown_states[sid].dynamic_timer
            self.assertAlmostEqual(timer.remaining_at(now), before)
            self.assertLess(timer.remaining_at(now + 0.04), before)
        self.assertGreater(timer.rate, 1.0)
        self.assertEqual(view[0], 0)
        self.assertTrue(view[1])

    def test_fixed_swipe_and_text_follow_configured_duration(self):
        self.slot.update(dynamic_cd=False, cooldown=8.0)
        tracker = _SkillSwipeTracker(64, 64)
        self.observe(tracker, None, 0)
        self.assertEqual(self.observe(tracker, 12, 1), (CD_SWIPE_STEPS - 4, "8.0", 0))
        self.assertEqual(self.observe(tracker, 36, 3), (69, "6.0", 0))
        self.observe(tracker, None, 4)
        self.assertEqual(self.observe(tracker, None, 5), (46, "4.0", 0))
        self.assertIsNone(self.observe(tracker, None, 9))

    def test_modified_fixed_cooldown_defers_glow_until_the_adjusted_deadline(self):
        self.slot.update(dynamic_cd=False, cooldown=4.73, show_early_glow=True)
        multiplier = self.renderer._skill_cooldown_multiplier = 100 / 74
        deadline = 1 + self.slot["cooldown"] * multiplier
        for warcry in (False, True):
            with self.subTest(warcry=warcry):
                tracker = _SkillSwipeTracker(64, 64, warcry=warcry)
                self.observe(tracker, None, 0, multiplier=multiplier)
                self.assertEqual(self.observe(tracker, 12, 1, multiplier=multiplier)[1], "6.4")
                self.observe(tracker, None, 5.73, multiplier=multiplier)
                _, text, glow = self.observe(tracker, None, 5.78, multiplier=multiplier)
                self.assertTrue(text)
                self.assertEqual(glow, 0)
                self.assertEqual(self.renderer._slot_cd_view(self.slot, deadline - 0.01)[2], 0)
                self.assertEqual(self.renderer._slot_cd_view(self.slot, deadline + 0.01), (0, "", 1))
                self.assertIsNone(self.observe(tracker, None, deadline + CD_GLOW_SECONDS + 0.01,
                                               multiplier=multiplier))

    def test_ready_glow_depends_on_mode_and_actual_ready_time(self):
        self.slot["show_early_glow"] = True
        for warcry in (False, True):
            for dynamic, total, expected in ((False, 2.0, True), (False, 6.0, True), (True, 6.0, True),
                                             (True, 2.0, False), (True, 1.0, False), (True, 0.0, False)):
                with self.subTest(warcry=warcry, dynamic=dynamic, total=total):
                    self.slot.update(dynamic_cd=dynamic, cooldown=total)
                    tracker = _SkillSwipeTracker(64, 64, warcry=warcry)
                    self.observe(tracker, None, 0)
                    self.observe(tracker, 12, 1)
                    self.observe(tracker, 24, 1.6)
                    self.observe(tracker, 36, 2.2)
                    before_confirmation = self.observe(tracker, None, 3.0)
                    self.assertFalse(before_confirmation and before_confirmation[2])
                    view = self.observe(tracker, None, 3.1)
                    self.assertEqual(bool(view and view[2]), expected)
                    self.assertEqual(tracker.glow_until, 3.1 + CD_GLOW_SECONDS if expected else 0.0)
                    later = self.observe(tracker, None, 3.2 + CD_GLOW_SECONDS)
                    self.assertFalse(later and later[2])

    def test_half_second_dynamic_swipe_expires_even_if_its_tail_is_repeated(self):
        self.slot.update(dynamic_cd=True, cooldown=0.5)
        tracker = _SkillSwipeTracker(64, 64)
        self.observe(tracker, None, 1.0)
        self.observe(tracker, 12, 1.12)
        tail = self.observe(tracker, 42, 1.45)
        self.assertGreater(tail[0], 0)
        self.assertEqual(self.renderer._slot_cd_view(self.slot, 1.53)[0], 0)
        self.assertEqual(self.observe(tracker, 42, 1.54)[0], 0)
        self.assertIsNone(self.observe(tracker, None, 1.64))
        self.assertIsNone(self.observe(tracker, None, 1.68))

    def test_dynamic_ready_glow_rejects_late_detection_of_a_matching_half_second_cast(self):
        self.slot.update(dynamic_cd=True, cooldown=0.5, show_early_glow=True)
        for first_swipe, ready_at, expected_glow in ((1.12, 1.50, False), (1.0, 1.30, True)):
            with self.subTest(first_swipe=first_swipe, ready_at=ready_at):
                tracker = _SkillSwipeTracker(64, 64)
                self.observe(tracker, None, 0.96)
                self.observe(tracker, 12, first_swipe)
                self.assertGreater(self.observe(tracker, 42, ready_at - 0.04)[0], 0)
                first_ready = self.observe(tracker, None, ready_at)
                self.assertFalse(first_ready and first_ready[0])
                confirmed = self.observe(tracker, None, ready_at + 0.04)
                self.assertEqual(bool(confirmed and confirmed[2]), expected_glow)

    def test_dynamic_slot_is_captured_and_round_trips_without_a_configured_duration(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        settings = self.renderer.settings
        settings["layout_specific_config"]["skills"] = True
        self.slot["dynamic_cd"] = True
        restored = app._settings_from_data(settings)
        self.assertTrue(restored["skills"]["slots"][0]["dynamic_cd"])
        self.assertFalse(restored["skills"]["slots"][1]["dynamic_cd"])
        preset = layout_snapshot(restored)
        preset["module_configs"] = clean_module_configs(preset["module_configs"])
        restored["skills"]["slots"][0]["dynamic_cd"] = False
        apply_layout(restored, preset)
        worker = CaptureWorker()
        worker.settings = restored
        width, height = REFERENCE_SIZE
        layout = worker._compute_scan_layout(dict(width=width, height=height))
        self.assertEqual(layout["dynamic_cooldown_slots"], {self.slot["id"]})
        self.assertEqual([sid for sid, _, _ in layout["active_slots"]], [self.slot["id"]])

    def test_unassigned_glows_default_off_and_explicit_styles_survive_old_settings(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        defaults = app._settings_from_data({})
        app.settings = defaults
        self.assertTrue(all(app._skill_glow_style(slot) == "Off" for slot in defaults["skills"]["slots"]))
        old = deepcopy(defaults)
        old["skills"]["show_early_glow"] = True
        first, second = old["skills"]["slots"][:2]
        first["show_early_glow"] = True
        second.update(show_early_glow=True, glow_style="Glow 2")
        app.settings = app._settings_from_data(old)
        self.assertEqual([app._skill_glow_style(slot) for slot in app.settings["skills"]["slots"][:2]],
                         ["Off", "Glow 2"])

    def test_edit_mode_animates_all_assigned_glows_in_grouped_and_individual_slots(self):
        root = tk.Tk()
        root.withdraw()
        app = _make_minimal_app(root)
        app.layout_editor = None
        app._hide_overlay = Mock()
        app._current_monitor = Mock(return_value=dict(left=0, top=0, width=1920, height=1080))
        first, second, disabled = app.settings["skills"]["slots"][:3]
        first["glow_style"] = "Glow 1"
        second["glow_style"] = "Glow 2"
        disabled.update(glow_style="Glow 3", enabled=False)
        try:
            app._open_layout_editor()
            editor = app.layout_editor
            editor.finish_intro()
            _, _, slots, _, _ = _editable_layout(app.settings)
            expected = [(slots[slot["id"]][0] + app.settings["center_x"],
                         slots[slot["id"]][1] + app.settings["frame_y"]) for slot in (first, second)]

            def check_glows():
                items = editor.canvas.find_withtag("skill_glow")
                self.assertEqual([tuple(editor.canvas.coords(item)) for item in items], expected)
                photos = []
                for now in (0.0, 0.15, 1.2):
                    with patch("vaal_layout_editor.time.monotonic", return_value=now):
                        editor.update_skill_glows()
                    images = [editor.canvas.itemcget(item, "image") for item in items]
                    self.assertTrue(all(images))
                    photos.append(images)
                self.assertNotEqual(photos[0], photos[1])

            check_glows()
            editor.select("row:0")
            dict(editor.action_entries())["Separate into individual boxes"]()
            check_glows()
            editor.set_visible(False)
            self.assertIsNone(editor.skill_glow_job)
        finally:
            if app.layout_editor is not None:
                app.layout_editor.close(False)
            root.destroy()

    def test_switch_affects_only_one_skill_and_follows_it_when_swapped(self):
        root = tk.Tk()
        root.withdraw()
        try:
            app = _make_minimal_app(root)
            app._select_settings_tab("Skills")
            root.deiconify()
            root.update_idletasks()
            widgets = tuple(_walk_widgets(app._settings_pages["Skills"]))
            self.assertFalse(any(isinstance(w, tk.Label) and w.cget("text") == "Cooldown detection" for w in widgets))
            color = next(w for w in widgets if isinstance(w, tk.Label) and w.cget("text") == "Glow color")
            detect = next(w for w in widgets if isinstance(w, tk.Button) and w.cget("text") == "Detect keybinds")
            self.assertLess(color.winfo_rooty(), detect.winfo_rooty())
            first, second = app.settings["skills"]["slots"][:2]
            card = app._skill_assignments_frame.winfo_children()[0]
            key = card.grid_slaves(row=0, column=0)[0]
            picker = card.grid_slaves(row=0, column=1)[0]
            remove = card.grid_slaves(row=0, column=2)[0]
            self.assertGreaterEqual(picker.winfo_width(), 140)
            options = card.grid_slaves(row=1)[0]
            cd = options.grid_slaves(row=0, column=0)[0]
            switch = options.grid_slaves(row=0, column=1)[0]
            glow = options.grid_slaves(row=0, column=2)[0]
            self.assertEqual(switch.cget("text"), "Dynamic CD")
            self.assertEqual(cd.winfo_rootx(), key.winfo_rootx())
            self.assertEqual(glow.winfo_rootx() + glow.winfo_width(), remove.winfo_rootx() + remove.winfo_width())
            self.assertLessEqual(cd.winfo_x() + cd.winfo_width(), switch.winfo_x())
            self.assertLessEqual(switch.winfo_x() + switch.winfo_width(), glow.winfo_x())
            switch.invoke()
            self.assertTrue(first["dynamic_cd"])
            self.assertFalse(second.get("dynamic_cd", False))
            app._swap_skill_slots(first["id"], second["id"])
            self.assertFalse(first["dynamic_cd"])
            self.assertTrue(second["dynamic_cd"])
        finally:
            root.destroy()
