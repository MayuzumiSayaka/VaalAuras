import unittest
from copy import deepcopy
from unittest.mock import patch

import numpy as np

from vaal_config import CD_SWIPE_STEPS, DEFAULT_SETTINGS
from vaal_overlay import OverlayRenderer
from vaal_skills import _SkillSwipeTracker


class WarcryCooldownTests(unittest.TestCase):
    def setUp(self):
        self.ready = np.full((64, 64, 3), 100, dtype=np.uint8)
        self.tracker = _SkillSwipeTracker(64, 64, warcry=True)

    def observe(self, frame, now):
        return self.tracker.observe(frame, 0, 0, False, 4.0, now)

    def shade(self, sectors, level=32):
        frame = self.ready.copy()
        frame[self.tracker.sample_rows[sectors], self.tracker.sample_cols[sectors]] = level
        return frame

    def test_warcry_swipe_uses_the_configured_timer_between_captures(self):
        y, x = np.indices(self.ready.shape[:2]) - 31.5
        badge = np.hypot(x, y) <= 25
        ready = self.ready.copy()
        ready[badge] = 175
        self.tracker.calibrate([ready])
        self.observe(ready, 0.95)

        cast = np.full_like(ready, 32)
        cast[badge] = 230
        state = self.observe(cast, 1.0)
        self.assertEqual(state.timer_end, 5.0)
        self.assertEqual(state.swipe_duration, 4.0)

        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][0]
        slot.update(name="Fortifying Cry", cooldown=4.0, show_early_glow=False)
        renderer._skill_cooldown_states = {slot["id"]: state}
        for now, step, text in (
            (1.0, CD_SWIPE_STEPS - 4, "4.0"), (2.0, 69, "3.0"), (3.0, 46, "2.0"), (4.0, 23, "1.0"),
            (4.99, 1, "0.1"),
        ):
            self.assertEqual(renderer._slot_cd_view(slot, now), (step, text, 0))
        self.assertIsNone(renderer._slot_cd_view(slot, 5.0))
        renderer._swipe_cache = {}
        start_step = renderer._slot_cd_view(slot, 1.0)[0]
        with patch("vaal_overlay.ImageTk.PhotoImage", side_effect=lambda image, **_: image):
            mask = renderer._get_cd_swipe(32, 32, start_step).getchannel("A")
        self.assertEqual(mask.getextrema()[0], 0)

    def test_native_swipe_jumps_and_early_readiness_do_not_change_the_timer(self):
        self.observe(self.ready, 0)
        cast = self.observe(self.shade(slice(None)), 0.1)
        for now, frame in (
            (0.2, self.shade(slice(None), 60)), (0.4, self.shade(slice(24, None))),
            (0.6, self.shade(slice(4, None))), (0.8, self.ready), (1.0, self.shade(slice(35, None))),
        ):
            self.assertEqual(self.observe(frame, now), cast)
        self.observe(self.ready, 2.0)
        early_ready = self.observe(self.ready, 2.05)
        self.assertIsNone(self.tracker.swipe_end)
        self.assertGreater(early_ready.glow_until, 2.05)
        self.assertEqual(early_ready.timer_end, cast.timer_end)
        self.assertEqual(early_ready.swipe_until, cast.swipe_until)

    def test_late_native_swipe_does_not_restart_an_expired_timer(self):
        self.observe(self.ready, 0)
        self.assertIsNone(self.observe(self.shade(slice(None), 60), 0.1))
        partial = self.shade(slice(24, None))
        self.assertEqual(self.observe(partial, 0.25).timer_end, 4.25)
        self.assertIsNone(self.observe(partial, 4.25))
        self.assertIsNone(self.observe(partial, 5.0))
        self.observe(self.ready, 5.1)
        self.observe(self.ready, 5.2)
        self.assertEqual(self.observe(self.shade(slice(None)), 5.25).timer_end, 9.25)

    def test_recovers_a_moving_swipe_without_a_ready_frame(self):
        self.tracker.calibrate([self.ready])
        first = self.shade(slice(6, None))
        self.assertIsNone(self.observe(first, 1.0))
        self.assertIsNone(self.observe(first, 1.1))

        state = self.observe(self.shade(slice(9, None)), 1.25)
        self.assertEqual(state.timer_end, 4.5)
        self.assertEqual(state.swipe_duration, 4.0)

    def test_full_cast_shade_starts_immediately_after_missed_ready_frames(self):
        for last_ready in (None, 0.0):
            with self.subTest(last_ready=last_ready):
                self.tracker.reset_cooldown()
                self.tracker.calibrate([self.ready])
                if last_ready is not None:
                    self.observe(self.ready, last_ready)

                self.assertIsNone(self.observe(self.shade(slice(None), 60), 1.0))
                cast = self.observe(self.shade(slice(None)), 1.05)
                self.assertEqual(cast.timer_end, 5.05)
                self.assertEqual(cast.swipe_duration, 4.0)
                self.assertEqual(self.observe(self.shade(slice(3, None)), 1.10), cast)
