import unittest
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from vaal_capture import CaptureWorker
from vaal_config import (
    ABILITIES_PATH, BUNDLED_ICON_DIRS, CD_GLOW_FRAMES, CD_SCAN_SECTORS, CD_SWIPE_STEPS,
    DEFAULT_SETTINGS, SIDE_ORDER, STAT_NAMES,
)
from vaal_effect_glow import ready_glow_image
from vaal_overlay import OverlayRenderer
from vaal_resources import Stat
from vaal_skills import (
    _GLORY_SKILLS, _SkillCatalog, _SkillCooldownState, _SkillGloryTracker, _SkillSwipeTracker, _build_glory_perimeter,
    _glory_ready_glow, _has_blue_skill_rim, _skill_glory_box, _skill_glory_dimmed,
    _skill_icon_signature, _skill_ready_brightness,
)


class SkillGloryTests(unittest.TestCase):
    def test_ready_transition_glows_with_zero_cooldown_and_respects_slot_setting(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][0]
        slot.update(name="Hammer of the Gods", cooldown=0, show_early_glow=True)
        self.assertIsNone(_glory_ready_glow(100, None, None, 10))
        self.assertIsNone(_glory_ready_glow(99, 98, None, 10))
        ready = _glory_ready_glow(100, 99, None, 10)
        self.assertIs(_glory_ready_glow(100, 100, ready, 10.1), ready)
        self.assertIsNone(_glory_ready_glow(99, 100, ready, 10.1))
        self.assertIsNone(_glory_ready_glow(100, 100, ready, 20))
        renderer._skill_cooldown_states = {slot["id"]: ready}
        renderer._skill_glory = {slot["id"]: (True, 100)}
        renderer.settings["skills"]["show_cd_text"] = False
        self.assertEqual(renderer._slot_cd_view(slot, 10), (0, "", 1))
        self.assertIsNone(renderer._slot_cd_view(slot, 20))
        slot["show_early_glow"] = False
        self.assertIsNone(renderer._slot_cd_view(slot, 10))

    def test_glory_reads_artwork_brightness_independently_of_the_rim(self):
        root = Path(__file__).resolve().parents[1]
        catalog = _SkillCatalog(root / "abilities.txt", (root / "vaal_skill_icons",))
        for name in sorted(_GLORY_SKILLS):
            path = catalog.icon_path(name)
            reference = _skill_ready_brightness(path)
            normal = cv2.resize(cv2.imread(path), (45, 45), interpolation=cv2.INTER_AREA)
            dim = (normal * 0.56).astype(np.uint8)
            for border in ((80, 180, 204), (220, 146, 20)):
                with self.subTest(skill=name, border=border):
                    cv2.rectangle(normal, (1, 1), (43, 43), border, 3)
                    cv2.rectangle(dim, (1, 1), (43, 43), border, 3)
                    self.assertIs(_skill_glory_dimmed(normal, reference), False)
                    self.assertIs(_skill_glory_dimmed(dim, reference), True)

    def test_blue_border_preserves_skill_identification(self):
        root = Path(__file__).resolve().parents[1]
        icon_dir = root / "vaal_skill_icons"
        catalog = _SkillCatalog(root / "abilities.txt", (icon_dir,))
        catalog._load_templates()
        for name in ("Hammer of the Gods", "Spear of Solaris", "Perfect Strike"):
            with self.subTest(skill=name):
                image = cv2.imread(catalog.icon_path(name))
                frame = cv2.resize(image, (45, 45), interpolation=cv2.INTER_AREA)
                blue = np.ones(frame.shape[:2], dtype=np.uint8)
                cv2.circle(blue, (22, 22), 17, 0, -1)
                frame[blue != 0] = (230, 145, 15)
                self.assertTrue(_has_blue_skill_rim(frame))
                with patch("vaal_skills._skill_icon_signature", wraps=_skill_icon_signature) as score:
                    self.assertEqual(catalog.recognize(frame, (0, 0, 45, 45)), name)
                    self.assertTrue(all(call.args[0].width < 35 for call in score.call_args_list))

    def test_augmented_skill_with_a_clear_lead_can_match_despite_artwork_tint(self):
        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        cases = (("Hammer of the Gods", 13, 4, 4), ("Perfect Strike", 15, 4, 0), ("Spear of Solaris", 13, 4, 0))
        for name, radius, dx, dy in cases:
            with self.subTest(skill=name):
                icon = cv2.resize(cv2.imread(catalog.icon_path(name)), (45, 45), interpolation=cv2.INTER_AREA)
                icon = (icon * 0.58).astype(np.uint8)
                rim = np.ones(icon.shape[:2], dtype=np.uint8)
                cv2.circle(rim, (22, 22), radius, 0, -1)
                icon[rim != 0] = (185, 128, 15)
                frame = np.full((85, 85, 3), 20, dtype=np.uint8)
                frame[20:65, 20:65] = icon
                self.assertEqual(catalog.recognize(frame, (20 + dx, 20 + dy, 65 + dx, 65 + dy)), name)

    def test_augmented_skill_rejects_a_weak_or_ambiguous_match(self):
        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        frame = np.full((45, 45, 3), 20, dtype=np.uint8)
        cv2.rectangle(frame, (2, 2), (42, 42), (185, 128, 15), 5)
        self.assertTrue(_has_blue_skill_rim(frame))
        catalog._load_templates()
        for best, runner_up in ((0.14, 0.18), (0.17, 0.30)):
            with self.subTest(best=best, runner_up=runner_up):
                scores = np.full(len(catalog._template_names), 0.35)
                scores[:2] = (best, runner_up)
                with patch.object(catalog, "_inner_skill_scores", return_value=scores):
                    self.assertIsNone(catalog.recognize(frame, (0, 0, 45, 45)))

    def test_glory_changes_the_icon_and_outline_with_no_cooldown(self):
        renderer = OverlayRenderer()
        canvas = Mock()
        info = {
            "last_count": None, "last_view": None, "icon": "bright", "dim_icon": "dim",
            "icon_id": 1, "outline_id": 2, "cd_id": 3, "shadow": 4, "text": 5,
            "glow_id": 6, "key_id": None,
        }
        renderer._update_skill_slot(canvas, info, None, dimmed=True)
        canvas.itemconfigure.assert_any_call(1, image="dim")
        canvas.itemconfigure.assert_any_call(3, state="hidden")
        canvas.itemconfigure.assert_any_call(5, text="", state="hidden")
        canvas.itemconfigure.assert_any_call(6, image="", state="hidden")
        renderer._update_skill_slot(canvas, info, None, dimmed=False)
        canvas.itemconfigure.assert_any_call(1, image="bright")

    @staticmethod
    def _synthetic_glory_crop(percent, *, blue_border=False, keycap_gap=False, dim=False,
                              border_bgr=(115, 192, 203), size=64, rect=(11, 11, 52, 52)):
        crop = np.full((size, size, 3), (24, 20, 14), dtype=np.uint8)
        x0, y0, x1, y1 = rect
        # Outer metallic stone bezel (2px outside the track) and dark outer groove (1px outside).
        cv2.rectangle(crop, (x0 - 2, y0 - 2), (x1 + 2, y1 + 2), (76, 86, 94), 1)
        cv2.rectangle(crop, (x0 - 1, y0 - 1), (x1 + 1, y1 + 1), (22, 24, 28), 1)
        # Inner dark seam (1px inside) and artwork/blue border (2px+ inside).
        cv2.rectangle(crop, (x0 + 1, y0 + 1), (x1 - 1, y1 - 1), (20, 22, 24), 1)
        art_color = (205, 165, 36) if blue_border else (52, 68, 96)
        cv2.rectangle(crop, (x0 + 2, y0 + 2), (x1 - 2, y1 - 2), art_color, -1)
        cv2.circle(crop, ((x0 + x1) // 2, (y0 + y1) // 2), (x1 - x0) // 3, (35, 92, 165), -1)

        if percent > 0:
            xs, ys, *_rest, angs = _build_glory_perimeter(x0, y0, x1, y1)
            for x, y, ang in zip(xs.tolist(), ys.tolist(), angs.tolist()):
                if percent >= 100 or ang <= percent:
                    if keycap_gap and 46.0 <= ang <= 54.0:
                        continue
                    crop[y, x] = border_bgr
        if dim:
            crop = (crop.astype(np.float32) * 0.56).astype(np.uint8)
        return crop

    def test_glory_yellow_border_tracker_measures_clockwise_percent_with_and_without_blue_border(self):
        # Nominal box intentionally offset from the true (11, 11, 52, 52) track.
        nom_box = (13, 13, 56, 56)
        for blue_border, border_bgr, keycap_gap in (
            (False, (115, 192, 203), False),
            (True, (126, 197, 205), False),
            (True, (126, 197, 205), True),
        ):
            with self.subTest(blue=blue_border, keycap_gap=keycap_gap):
                tracker = _SkillGloryTracker(nom_box)
                for target in (0, 5, 15, 25, 40, 50, 65, 75, 90, 100):
                    crop = self._synthetic_glory_crop(
                        target, blue_border=blue_border, keycap_gap=keycap_gap, border_bgr=border_bgr,
                    )
                    est = tracker.observe(crop)
                    if keycap_gap and target == 50:
                        self.assertGreaterEqual(est, 43)
                        self.assertLessEqual(est, 50)
                    else:
                        self.assertLessEqual(abs(est - target), 2, f"target={target}, est={est}")
                # Locked tracker must still read 100% when dimmed (e.g. insufficient mana).
                dim_full = self._synthetic_glory_crop(
                    100, blue_border=blue_border, keycap_gap=keycap_gap, dim=True, border_bgr=border_bgr,
                )
                self.assertEqual(tracker.observe(dim_full), 100)

    def test_nearly_full_glory_does_not_read_as_full(self):
        for scale in (2 / 3, 1, 4 / 3, 2):
            tracker = _SkillGloryTracker(tuple(round(value * scale) for value in (13, 13, 55, 55)))
            size = round(64 * scale)
            interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
            for percent in (65, 97, 98, 99, 100, 99, 100):
                with self.subTest(scale=scale, percent=percent):
                    crop = self._synthetic_glory_crop(percent, blue_border=True, keycap_gap=True)
                    scaled = cv2.resize(crop, (size, size), interpolation=interpolation)
                    self.assertEqual(tracker.observe(scaled) == 100, percent == 100)

    def test_glory_yellow_border_tracker_rejects_non_yellow_overlays_and_scales_cleanly(self):
        tracker = _SkillGloryTracker((11, 11, 52, 52))
        tracker.observe(self._synthetic_glory_crop(100, blue_border=True))
        self.assertEqual(tracker.quality, 4)
        for color in ((245, 245, 245), (185, 185, 185), (225, 165, 30), (30, 100, 220)):
            with self.subTest(color=color):
                self.assertEqual(tracker.observe(np.full((64, 64, 3), color, dtype=np.uint8)), 0)
        self.assertEqual(tracker.observe(self._synthetic_glory_crop(0, blue_border=True)), 0)

        # Verify padded capture box expands around skill slot while staying clamped.
        self.assertEqual(_skill_glory_box((1538, 1022, 1583, 1067), 1920, 1080), (1527, 1011, 1594, 1078))
        self.assertEqual(_skill_glory_box((4, 4, 44, 44), 1920, 1080), (0, 0, 54, 54))

        # Verify multi-resolution scaling (720p, 1440p, 4K).
        base_100 = self._synthetic_glory_crop(100, blue_border=True)
        base_65 = self._synthetic_glory_crop(65, blue_border=True)
        for scale in (2 / 3, 4 / 3, 2.0):
            with self.subTest(scale=round(scale, 2)):
                s = round(64 * scale)
                scaled_nom = tuple(round(v * scale) for v in (13, 13, 55, 55))
                strk = _SkillGloryTracker(scaled_nom)
                interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
                self.assertEqual(strk.observe(cv2.resize(base_100, (s, s), interpolation=interp)), 100)
                est65 = strk.observe(cv2.resize(base_65, (s, s), interpolation=interp))
                self.assertLessEqual(abs(est65 - 65), 3, f"scale={scale}, est65={est65}")

    def test_glory_tracker_handles_mismatched_box_sizes_wide_keycaps_artwork_and_self_heals(self):
        # Shrunk (33x33) and oversized (49x49) nominal boxes must still lock onto the exact 41x41 border.
        for label, nom_box in (("shrunk", (15, 15, 48, 48)), ("oversized", (7, 7, 56, 56))):
            with self.subTest(box=label):
                tracker = _SkillGloryTracker(nom_box, expected_side=41)
                for target in (0, 15, 35, 65, 100):
                    crop = self._synthetic_glory_crop(target, blue_border=True, keycap_gap=True)
                    est = tracker.observe(crop)
                    self.assertLessEqual(abs(est - target), 2, f"{label} target={target}, est={est}")
                self.assertEqual(tracker.rect, (11, 11, 52, 52))
                self.assertEqual(tracker.quality, 4)

        # All bundled Glory skills (including golden/yellow artwork icons) must read 0% when unlit
        # and bridge wide keycap labels (e.g. SPACE / RMB covering 40..60% of the bottom edge).
        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        for name in sorted(_GLORY_SKILLS):
            icon = cv2.resize(cv2.imread(catalog.icon_path(name)), (38, 38), interpolation=cv2.INTER_AREA)
            crop0 = self._synthetic_glory_crop(0, blue_border=True)
            crop0[13:51, 13:51] = icon
            cv2.rectangle(crop0, (14, 14), (49, 49), (210, 165, 30), 2)
            tracker = _SkillGloryTracker((14, 14, 49, 49), expected_side=41)
            self.assertEqual(tracker.observe(crop0), 0, f"{name} false positive at 0%")

            crop75 = crop0.copy()
            xs, ys, *_rest, angs = _build_glory_perimeter(11, 11, 52, 52)
            for x, y, ang in zip(xs.tolist(), ys.tolist(), angs.tolist()):
                if ang <= 75.0 and not (40.0 <= ang <= 60.0):
                    crop75[y, x] = (126, 197, 205)
            est75 = tracker.observe(crop75)
            self.assertLessEqual(abs(est75 - 75), 2, f"{name} wide keycap 75% read {est75}")

        # Self-healing: recover if a locked q=4 rect becomes stale relative to the real border.
        stale = _SkillGloryTracker((11, 11, 52, 52), expected_side=41)
        stale.rect = (4, 4, 45, 45)
        stale.quality = 4
        crop100 = self._synthetic_glory_crop(100, blue_border=True)
        outputs = [stale.observe(crop100) for _ in range(4)]
        self.assertEqual(outputs[-1], 100)
        self.assertEqual(stale.rect, (11, 11, 52, 52))

    def test_glory_tracker_throttles_redundant_relocalization_while_charging_and_still_upgrades_to_q4(self):
        rng = np.random.default_rng(42)
        tracker = _SkillGloryTracker((13, 13, 55, 55), expected_side=41)
        import vaal_skills as _sk
        orig_loc = _sk._localize_glory_border
        calls = [0]

        def counted_loc(*args, **kwargs):
            calls[0] += 1
            return orig_loc(*args, **kwargs)

        with patch.object(_sk, "_localize_glory_border", side_effect=counted_loc):
            # Lock onto q=3 at 55% Glory, then feed 40 animated frames at the same 55% Glory.
            for _ in range(40):
                crop = self._synthetic_glory_crop(55, blue_border=True, keycap_gap=True)
                crop[24:38, 24:38] = rng.integers(20, 220, (14, 14, 3), dtype=np.uint8)
                est = tracker.observe(crop)
                self.assertLessEqual(abs(est - 55), 2)
            self.assertEqual(tracker.quality, 3)
            # Must avoid re-running full localization on every steady frame (40 frames -> <= 5 calls).
            self.assertLessEqual(calls[0], 5)

            # Jumping directly to 100% must localize immediately and upgrade to q=4 on frame 1.
            crop100 = self._synthetic_glory_crop(100, blue_border=True, keycap_gap=True)
            self.assertEqual(tracker.observe(crop100), 100)
            self.assertEqual(tracker.quality, 4)
            self.assertEqual(tracker.rect, (11, 11, 52, 52))

    def test_glory_percent_renders_on_cdm_without_swipe_and_uses_compact_font_for_100(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][0]
        slot.update(name="Hammer of the Gods", cooldown=0, show_early_glow=True)
        renderer._skill_cooldown_states = {}
        renderer._skill_glory = {slot["id"]: (True, 65)}
        self.assertEqual(renderer._slot_cd_view(slot, 10), (0, "65%", 0))
        self.assertTrue(renderer._glory_dimmed(slot["id"]))

        ready = _glory_ready_glow(100, 65, None, 10)
        renderer._skill_cooldown_states = {slot["id"]: ready}
        renderer._skill_glory = {slot["id"]: (False, 100)}
        self.assertEqual(renderer._slot_cd_view(slot, 10), (0, "100%", 1))
        self.assertFalse(renderer._glory_dimmed(slot["id"]))

        renderer.settings["skills"]["show_cd_text"] = False
        self.assertEqual(renderer._slot_cd_view(slot, 10), (0, "", 1))

        canvas = Mock()
        info = {
            "last_count": None, "last_view": None, "icon": "bright", "dim_icon": "dim",
            "icon_id": 1, "outline_id": 2, "cd_id": 3, "shadow": 4, "text": 5,
            "glow_id": 6, "key_id": None, "font": "normal_font", "compact_font": "compact_font",
        }
        renderer._update_skill_slot(canvas, info, (0, "65%", 0), dimmed=True)
        canvas.itemconfigure.assert_any_call(5, text="65%", font="normal_font", state="normal")
        canvas.itemconfigure.assert_any_call(3, state="hidden")
        renderer._update_skill_slot(canvas, info, (0, "100%", 0), dimmed=False)
        canvas.itemconfigure.assert_any_call(5, text="100%", font="compact_font", state="normal")


class SkillCooldownTests(unittest.TestCase):
    def test_countdown_text_offset_applies_only_above_one_second(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][0]
        step = CD_SWIPE_STEPS // 2
        for configured, text_duration, start_text in (
            (0.73, 0.73, "0.7"), (1.0, 1.0, "1.0"), (1.01, 0.91, "0.9"), (4.73, 4.63, "4.6"),
        ):
            with self.subTest(configured=configured):
                slot["cooldown"] = configured
                renderer._skill_cooldown_states = {
                    slot["id"]: _SkillCooldownState(0.5, timer_end=configured, swipe_until=5.0),
                }
                self.assertEqual(renderer._slot_cd_view(slot, 0.0), (step, start_text, 0))
                self.assertEqual(renderer._slot_cd_view(slot, text_duration - 0.0001), (step, "0.1", 0))
                self.assertEqual(renderer._slot_cd_view(slot, text_duration + 0.0001), (step, "", 0))

    def test_whole_seconds_formats_live_and_sample_timers_without_changing_swipes(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        cfg = renderer.settings["skills"]
        slot = next(slot for slot in cfg["slots"] if slot["id"] == "slot_e")
        slot.update(name="Infernal Cry", cooldown=4.02, show_early_glow=False)
        renderer._skill_cooldown_states = {
            slot["id"]: _SkillCooldownState(1, timer_end=11.2, swipe_until=11.2),
        }
        step, text, glow = renderer._slot_cd_view(slot, 10)
        self.assertEqual(text, "1.1")
        self.assertEqual(renderer._sample_cooldown(slot, 10), (59, "3.2", 0))

        cfg["cd_whole_seconds"] = True
        self.assertEqual(renderer._slot_cd_view(slot, 10), (step, "1", glow))
        self.assertEqual(renderer._slot_cd_view(slot, 11)[1], "1")
        self.assertIsNone(renderer._slot_cd_view(slot, 11.2))
        self.assertEqual(renderer._sample_cooldown(slot, 10), (59, "3", 0))
        cfg["show_cd_text"] = False
        self.assertEqual(renderer._slot_cd_view(slot, 10), (step, "", glow))
        self.assertEqual(renderer._sample_cooldown(slot, 10), (59, "", 0))

    def test_ready_glow_animates_and_fades_within_the_icon(self):
        color = (240, 174, 71)
        size = 44
        first = ready_glow_image(size, size, color, 1, CD_GLOW_FRAMES)
        moving = ready_glow_image(size, size, color, 16, CD_GLOW_FRAMES)
        end = ready_glow_image(size, size, color, CD_GLOW_FRAMES, CD_GLOW_FRAMES)
        self.assertEqual(first.size, (size, size))
        self.assertIsNotNone(first.getchannel("A").getbbox())
        self.assertNotEqual(first.tobytes(), moving.tobytes())
        self.assertIsNone(end.getchannel("A").getbbox())

    def test_early_glow_is_independent_for_each_slot(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        renderer.settings["skills"]["show_early_glow"] = False
        first, second, *_ = renderer.settings["skills"]["slots"]
        first.update(cooldown=5, show_early_glow=True)
        second.update(cooldown=5)
        renderer._skill_cooldown_states = {
            slot["id"]: _SkillCooldownState(glow_until=11) for slot in (first, second)
        }
        renderer._sample_glow_frame = Mock(return_value=3)
        self.assertGreater(renderer._slot_cd_view(first, 10)[2], 0)
        self.assertIsNone(renderer._slot_cd_view(second, 10))
        self.assertEqual(renderer._sample_cooldown(first, 10), (0, "", 3))
        self.assertNotEqual(renderer._sample_cooldown(second, 10), (0, "", 3))
        second["show_early_glow"] = True
        first["show_early_glow"] = False
        self.assertIsNone(renderer._slot_cd_view(first, 10))
        self.assertEqual(renderer._sample_cooldown(second, 10), (0, "", 3))

    def setUp(self):
        self.ready = np.full((64, 64, 3), 100, dtype=np.uint8)
        self.dim = np.full_like(self.ready, 60)
        self.tracker = _SkillSwipeTracker(64, 64)
        self.swipe = self.ready.copy()
        dark_arc = slice(0, CD_SCAN_SECTORS // 2)
        self.swipe[self.tracker.sample_rows[dark_arc], self.tracker.sample_cols[dark_arc]] = 60

    def observe(self, frame, dark, now):
        return self.tracker.observe(frame, 0, 0, dark, 10.0, now)

    def native_swipe(self, sectors):
        frame = self.ready.copy()
        frame[self.tracker.sample_rows[sectors], self.tracker.sample_cols[sectors]] = 28
        return frame

    def test_cast_shade_starts_on_first_frame_and_expires_without_a_swipe(self):
        self.observe(self.ready, False, 0.0)
        self.assertEqual(self.observe(self.native_swipe(slice(None)), True, 0.04)[0], 1.0)
        arc = self.native_swipe(slice(3, None))
        self.assertEqual(self.observe(arc, True, 0.40)[0], 45 / CD_SCAN_SECTORS)

        self.tracker.reset_cooldown()
        self.observe(self.ready, False, 1.0)
        full = self.native_swipe(slice(None))
        self.assertEqual(self.observe(full, True, 1.04)[0], 1.0)
        self.assertIsNone(self.observe(full, True, 1.81))
        self.assertIsNone(self.observe(full, True, 1.85))

    def test_configured_timer_and_native_swipe_end_independently(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][0]
        slot.update(name="Infernal Cry", show_early_glow=False)
        full = self.native_swipe(slice(None))
        for configured, active_text, clear_text in ((1.0, "", ""), (8.0, "5.9", "5.7")):
            with self.subTest(configured=configured):
                self.tracker.reset_cooldown()
                slot["cooldown"] = configured
                self.observe(self.ready, False, 0.9)
                cast = self.tracker.observe(full, 0, 0, True, configured, 1.0)
                self.assertEqual(cast.timer_end, 1.0 + configured)
                for now, gap in ((1.5, 8), (2.0, 16), (3.0, 24)):
                    arc = self.native_swipe(slice(gap, None))
                    state = self.tracker.observe(arc, 0, 0, True, configured, now)
                    self.assertEqual(state.timer_end, cast.timer_end)
                renderer._skill_cooldown_states = {slot["id"]: state}
                self.assertEqual(renderer._slot_cd_view(slot, 3.0), (CD_SWIPE_STEPS // 2, active_text, 0))
                self.tracker.observe(self.ready, 0, 0, False, configured, 3.1)
                cleared = self.tracker.observe(self.ready, 0, 0, False, configured, 3.2)
                renderer._skill_cooldown_states = {slot["id"]: cleared}
                self.assertEqual(renderer._slot_cd_view(slot, 3.2), (0, clear_text, 0) if clear_text else None)
                self.assertIsNone(renderer._slot_cd_view(slot, 1.0 + configured + 2.0))

    def test_expired_timer_does_not_clear_a_recent_swipe(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][0]
        slot.update(name="Infernal Cry", cooldown=0.1)
        self.observe(self.ready, False, 0.0)
        arc = self.native_swipe(slice(CD_SCAN_SECTORS // 2, None))
        state = self.tracker.observe(arc, 0, 0, True, slot["cooldown"], 1.0)
        renderer._skill_cooldown_states = {slot["id"]: state}
        self.assertEqual(renderer._slot_cd_view(slot, 1.2), (CD_SWIPE_STEPS // 2, "", 0))
        self.assertIsNone(renderer._slot_cd_view(slot, 1.3))

    def test_confirmed_recast_restarts_the_configured_timer(self):
        self.observe(self.ready, False, 0.0)
        first = self.observe(self.native_swipe(slice(32, None)), True, 1.0)
        near_full = self.native_swipe(slice(6, None))
        self.assertEqual(self.observe(near_full, True, 1.1).timer_end, first.timer_end)
        self.assertEqual(self.observe(near_full, True, 1.2).timer_end, 11.1)

    def test_stalled_recast_confirmation_preserves_timer_on_fast_cooldown(self):
        self.tracker.observe(self.ready, 0, 0, False, 0.5, 0.0)
        # Active fast 0.5s cooldown nearing completion (6/48 = 0.125 remaining).
        first = self.tracker.observe(self.native_swipe(slice(42, None)), 0, 0, True, 0.5, 1.0)
        self.assertIsNotNone(first)
        # Recast starts at 0.90 (43/48); next frame arrives after a 120ms stall at 0.625 (30/48, < 0.72).
        pending = self.tracker.observe(self.native_swipe(slice(5, None)), 0, 0, True, 0.5, 1.1)
        self.assertEqual(pending.timer_end, first.timer_end)
        confirmed = self.tracker.observe(self.native_swipe(slice(18, None)), 0, 0, True, 0.5, 1.22)
        self.assertAlmostEqual(confirmed.timer_end, 1.6, places=3)

    def test_tiny_tail_sliver_after_clear_does_not_start_ghost_cooldown(self):
        self.tracker.observe(self.ready, 0, 0, False, 0.5, 0.0)
        cast = self.tracker.observe(self.native_swipe(slice(4, None)), 0, 0, True, 0.5, 1.0)
        self.assertAlmostEqual(cast.timer_end, 1.5, places=3)
        # Cooldown finishes cleanly at 1.50-1.54s.
        self.tracker.observe(self.ready, 0, 0, False, 0.5, 1.50)
        self.tracker.observe(self.ready, 0, 0, False, 0.5, 1.54)
        self.assertIsNone(self.tracker.swipe_end)
        # A 2-sector tail sliver (2/48 = 0.042) right after clearing must NOT restart a ghost 0.5s timer.
        tail = self.native_swipe(slice(46, None))
        ghost = self.tracker.observe(tail, 0, 0, False, 0.5, 1.58)
        self.assertIsNone(ghost)
        self.assertLessEqual(self.tracker.timer_end, 1.5)

    def test_stalled_capture_does_not_restart_the_configured_timer(self):
        self.observe(self.ready, False, 0.0)
        arc = self.native_swipe(slice(CD_SCAN_SECTORS // 2, None))
        first = self.tracker.observe(arc, 0, 0, True, 10.0, 1.0, recover_stalls=True)
        for now in (6.1, 6.2):
            current = self.tracker.observe(arc, 0, 0, True, 10.0, now, recover_stalls=True)
            self.assertEqual(current, _SkillCooldownState(timer_end=first.timer_end))
        self.assertIsNone(self.tracker.observe(arc, 0, 0, True, 10.0, 11.1, recover_stalls=True))

    def test_unreadable_frame_keeps_swipe_until_next_native_measurement(self):
        self.observe(self.ready, False, 0.0)
        self.assertEqual(self.observe(self.native_swipe(slice(24, None)), True, 1.0)[0], 0.5)
        unreadable = self.native_swipe(slice(None, None, 2))
        self.assertEqual(self.observe(unreadable, True, 1.1).fraction, 0.5)
        self.assertAlmostEqual(self.observe(self.native_swipe(slice(22, None)), True, 1.2).fraction, 26 / CD_SCAN_SECTORS)

    def test_uniform_dimming_does_not_start_cooldown_or_glow(self):
        self.assertIsNone(self.observe(self.dim, True, 0.0))
        self.assertIsNone(self.observe(self.ready, False, 0.1))
        self.assertIsNone(self.observe(self.dim, True, 0.2))
        self.assertIsNone(self.observe(self.dim, True, 1.0))
        self.assertIsNone(self.observe(self.dim, True, 1.1))
        self.assertIsNone(self.observe(self.ready, False, 1.2))
        self.assertIsNone(self.observe(self.ready, False, 1.3))

    def test_visible_swipe_starts_cooldown_and_can_finish_early(self):
        self.observe(self.ready, False, 0.0)
        self.assertIsNone(self.observe(self.dim, True, 1.0))
        self.assertEqual(self.observe(self.swipe, True, 1.1)[0], 0.5)
        self.observe(self.ready, False, 2.0)
        state = self.observe(self.ready, False, 2.1)
        self.assertEqual(state.fraction, 0.0)
        self.assertGreater(state.glow_until, 2.1)
        timer_only = _SkillCooldownState(timer_end=state.timer_end)
        self.assertEqual(self.observe(self.dim, True, 2.2), timer_only)
        self.assertEqual(self.observe(self.ready, False, 2.3), timer_only)

    def test_early_glow_waits_for_brightness_after_the_swipe_clears(self):
        self.observe(self.ready, False, 0.0)
        self.observe(self.swipe, True, 1.0)
        timer_only = _SkillCooldownState(timer_end=11.0)
        self.assertEqual(self.observe(self.ready, True, 2.0), timer_only)
        self.assertEqual(self.observe(self.ready, True, 2.1), timer_only)
        finished = self.observe(self.ready, False, 2.2)
        self.assertIsNotNone(finished)
        self.assertEqual(finished[0], 0.0)
        self.assertGreater(finished[1], 2.2)
        self.assertEqual(self.observe(self.ready, False, 2.3), finished)

    def test_uniform_dimming_hides_the_swipe_while_the_timer_runs(self):
        self.observe(self.ready, False, 0.0)
        self.assertEqual(self.observe(self.swipe, True, 1.0)[0], 0.5)
        self.assertEqual(self.observe(self.dim, True, 1.1), _SkillCooldownState(timer_end=11.0))
        self.assertEqual(self.observe(self.swipe, True, 1.2)[0], 0.5)

    def test_swipe_tracker_vectorized_methods_accept_arrays_and_tuples_with_exact_parity(self):
        self.observe(self.ready, False, 0.0)
        self.assertIsInstance(self.tracker.ready_art, tuple)
        self.assertEqual(len(self.tracker.ready_art), CD_SCAN_SECTORS)
        for frame in (
            self.ready,
            self.dim,
            self.swipe,
            self.native_swipe(slice(None)),
            self.native_swipe(slice(12, None)),
            self.native_swipe(slice(None, None, 2)),
        ):
            arr = self.tracker._sample_array(frame, 0, 0)
            tup = self.tracker._sample(frame, 0, 0)
            self.assertEqual(self.tracker._swipe_fraction(arr), self.tracker._swipe_fraction(tup))
            self.assertEqual(self.tracker._has_cast_shade(arr), self.tracker._has_cast_shade(tup))

    def test_refocus_waits_half_a_second_then_reads_every_resource_and_captures_a_swipe(self):
        worker = CaptureWorker()
        worker.settings = deepcopy(DEFAULT_SETTINGS)
        worker.settings.update(poll_delay=0.25, show_charms=False, show_flasks=False)
        for group in ("buffs", "debuffs"):
            worker.settings[group]["enabled"] = False
        worker.settings["bar_visibility"] = dict.fromkeys(STAT_NAMES, True)
        worker.settings["ocr_tuning"]["use_spatial_memory"] = False
        slot = worker.settings["skills"]["slots"][0]
        slot.update(name="Infernal Cry", cooldown=0.20)
        worker.settings["skills"]["slots"] = [slot]
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.calibration_requested = Event()
        worker.stats = {name: Stat() for name in STAT_NAMES}
        monitor = dict(width=1920, height=1080, left=0, top=0)
        worker._selected_monitor = Mock(return_value=monitor)
        layout = worker._compute_scan_layout(monitor)
        box = layout["skill_boxes"][slot["id"]]
        strips = {}
        for side, order in SIDE_ORDER.items():
            left, top, _, _ = layout["rel_zones"][side]
            strips[side] = {name: (top + row * 16, top + row * 16 + 10, left, left + 20 + STAT_NAMES.index(name))
                            for row, name in enumerate(order)}
        ux, uy = layout["union_box"][:2]
        changed_pixels = [(x + ux, y + uy, 50 if name == "life" else 0) for side in strips.values()
                          for name, (y, _, x, _) in side.items()]
        shade_left, shade_top, shade_right, shade_bottom = box
        shade_left = (shade_left + shade_right) // 2
        clock = SimpleNamespace(now=100.0, live_since=None)
        messages = []
        captures = []
        reads = []
        resumed_values = {}

        def record(message):
            messages.append(message)
            if message == ("status", "running"):
                clock.live_since = clock.now
            elif message[0] == "game_screen" and not message[1][1]:
                resumed_values.update({name: stat.cur for name, stat in worker.stats.items()})

        def live_time():
            return clock.now - clock.live_since if clock.live_since is not None else -1.0

        def stopped():
            return live_time() >= 0.98

        def wait(delay):
            clock.now += delay
            return stopped()

        def capture_region(region, include_swipe=False):
            x0, y0, x1, y1 = region
            frame = np.full((y1 - y0, x1 - x0, 4), 100, dtype=np.uint8)
            elapsed = live_time()
            if elapsed >= 0:
                captures.append(elapsed)
            if include_swipe and elapsed >= 0.80:
                for x, y, value in changed_pixels:
                    if x0 <= x < x1 and y0 <= y < y1:
                        frame[y - y0, x - x0, :3] = value
            if include_swipe and 0.84 <= elapsed < 0.90:
                left, top = max(x0, shade_left), max(y0, shade_top)
                right, bottom = min(x1, shade_right), min(y1, shade_bottom)
                if right > left and bottom > top:
                    frame[top - y0:bottom - y0, left - x0:right - x0, :3] = 60
            return frame

        def grab_mss(shot):
            x, y = shot["left"], shot["top"]
            return capture_region((x, y, x + shot["width"], y + shot["height"]), include_swipe=True)

        def read_resource(crop, **_kwargs):
            name = STAT_NAMES[crop.shape[1] - 20]
            reads.append((live_time(), name))
            if crop[0, 0, 0] == 0:
                pair = (0, 0)
            elif name == "mana":
                pair = (5, 5)
            else:
                pair = (50 if name == "life" and crop[0, 0, 0] == 50 else 75, 100)
            return pair, 0.98, 0.95, 0.20, None, None

        worker.messages = SimpleNamespace(put=record)
        stop_event = SimpleNamespace(is_set=stopped, wait=wait)
        camera = Mock()
        camera.grab.side_effect = lambda region: capture_region(region)
        capture = Mock()
        capture.grab.side_effect = grab_mss
        screens = Mock(blocked=False)
        screens.observe.return_value = False
        log = Mock(load_revision=0)
        log.in_safe_area.return_value = None
        with patch.multiple(
            "vaal_capture",
            time=SimpleNamespace(monotonic=lambda: clock.now),
            is_poe2_in_foreground=lambda: not (0.05 <= live_time() < 0.15 or 0.25 <= live_time() < 0.30),
            _open_mss=lambda: nullcontext(capture),
            _create_dxcam_for_monitor=Mock(return_value=camera),
            _open_ocr_reader=Mock(),
            _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
            _read_hud_labels=Mock(return_value=[SimpleNamespace(
                name="darkness", y=SIDE_ORDER["right"].index("darkness") * 16 + 5, height=10, number_box=None,
            )]),
            _read_labeled_resource=Mock(return_value=(None, None, None)),
            _calibrate_side_strips=lambda _ocr, _frame, side, *_args, **_kwargs: ({}, strips[side], {}, {}),
            _read_native_resource_pair=read_resource,
            GameScreenDetector=Mock(return_value=screens),
            ClientAreaLog=Mock(return_value=log),
        ), patch("vaal_resources._resource_glyph_ink", side_effect=lambda crop: np.full(crop.shape[:2], 2, dtype=np.uint8)), \
                patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                patch("vaal_capture.torch.set_num_threads"), patch("vaal_capture.torch.set_num_interop_threads"):
            worker._worker_loop(stop_event)

        self.assertNotIn(("status", "error"), messages, messages)
        resumed_at = min(elapsed for elapsed in captures if elapsed > 0.01)
        self.assertGreaterEqual(resumed_at, 0.80)
        self.assertLessEqual(resumed_at, 0.83)
        self.assertCountEqual([name for elapsed, name in reads if elapsed < 0.05], STAT_NAMES)
        self.assertCountEqual([name for elapsed, name in reads if elapsed == resumed_at], STAT_NAMES)
        self.assertEqual(resumed_values, {**dict.fromkeys(STAT_NAMES, 75), "life": 50, "mana": 5})
        for name in set(STAT_NAMES) - {"life"}:
            self.assertEqual((worker.stats[name].cur, worker.stats[name].max), (0, 0), name)
        self.assertEqual([value[1] for kind, value in messages if kind == "game_screen"], [True, False])
        states = [value[0][slot["id"]] for kind, value in messages if kind == "skills" and slot["id"] in value[0]]
        self.assertTrue(any(state.swipe_duration == slot["cooldown"] for state in states), messages)

    def test_default_settings_leave_skill_assignments_blank_for_auto_identify(self):
        skills = DEFAULT_SETTINGS["skills"]
        self.assertTrue(skills["auto_identify"])
        self.assertEqual(len(skills["slots"]), 8)
        for slot in skills["slots"]:
            self.assertEqual(slot["name"], "")
            self.assertEqual(slot["icon"], "")
            self.assertEqual(slot["cooldown"], 0.0)

    def test_startup_auto_identifies_blank_skill_slots_and_skips_assigned_or_disabled(self):
        def run_startup(*, assigned_name="", auto_identify=True):
            worker = CaptureWorker()
            worker.settings = deepcopy(DEFAULT_SETTINGS)
            worker.settings["skills"]["auto_identify"] = auto_identify
            worker.settings["show_charms"] = False
            worker.settings["show_flasks"] = False
            for group in ("buffs", "debuffs"):
                worker.settings[group]["enabled"] = False
            if assigned_name:
                worker.settings["skills"]["slots"][0]["name"] = assigned_name
            worker._layout_version = 0
            worker._skill_calibration = (None, {})
            worker.calibration_requested = Event()
            worker.stats = {name: Stat() for name in STAT_NAMES}
            worker.root = Mock()
            worker._schedule_save = Mock()
            recognize = Mock(return_value={"Q": "Hammer of the Gods"})
            worker.skill_catalog = SimpleNamespace(
                bundled={"hammerofthegods": "Hammer_of_the_Gods.png"},
                icon_path=lambda *_args, **_kw: None,
                recognize_hud=recognize,
            )
            monitor = dict(width=1920, height=1080, left=0, top=0)
            worker._selected_monitor = Mock(return_value=monitor)
            messages = []
            stop_event = Event()

            def record(message):
                messages.append(message)
                if message == ("status", "running"):
                    stop_event.set()

            worker.messages = SimpleNamespace(put=record)
            capture = Mock()
            capture.grab.side_effect = lambda shot: np.full((shot["height"], shot["width"], 4), 100, dtype=np.uint8)
            screens = Mock(blocked=False)
            screens.observe.return_value = False
            log = Mock(load_revision=0)
            log.in_safe_area.return_value = None

            with patch.multiple(
                "vaal_capture",
                is_poe2_in_foreground=lambda: True,
                _open_mss=lambda: nullcontext(capture),
                _create_dxcam_for_monitor=Mock(return_value=None),
                _open_ocr_reader=Mock(),
                _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
                _auto_skill_regions=Mock(return_value={"Q": [1447, 1003, 1491, 1047]}),
                _calibrate_side_strips=lambda *_args, **_kwargs: ({}, {}, {}, {}),
                GameScreenDetector=Mock(return_value=screens),
                ClientAreaLog=Mock(return_value=log),
            ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                    patch("vaal_capture.torch.set_num_threads"), patch("vaal_capture.torch.set_num_interop_threads"):
                worker._worker_loop(stop_event)
            return recognize, messages

        recognize_blank, msgs_blank = run_startup(assigned_name="", auto_identify=True)
        self.assertGreaterEqual(recognize_blank.call_count, 1)
        self.assertTrue(
            any(kind == "skill_assignments" and val[1] == {"Q": "Hammer of the Gods"} for kind, val in msgs_blank),
            msgs_blank,
        )

        recognize_assigned, msgs_assigned = run_startup(assigned_name="Infernal Cry", auto_identify=True)
        self.assertGreaterEqual(recognize_assigned.call_count, 1)
        self.assertTrue(
            any(kind == "skill_assignments" and val[1] == {"Q": "Hammer of the Gods"} for kind, val in msgs_assigned),
            msgs_assigned,
        )

        recognize_off, msgs_off = run_startup(assigned_name="", auto_identify=False)
        recognize_off.assert_not_called()
        self.assertFalse(any(kind == "skill_assignments" for kind, _ in msgs_off))

    def test_non_glory_skill_dims_in_overlay_and_worker_when_unavailable(self):
        renderer = OverlayRenderer()
        renderer.settings = deepcopy(DEFAULT_SETTINGS)
        slot = renderer.settings["skills"]["slots"][3]  # T
        slot.update(name="Tempest Bell", icon="Tempest_Bell.png", cooldown=0.0)
        renderer._skill_cooldown_states = {}
        renderer._skill_glory = {slot["id"]: (True, None)}
        # Dimmed non-Glory skill dims its icon without showing Glory % text or a swipe.
        self.assertTrue(renderer._glory_dimmed(slot["id"]))
        self.assertIsNone(renderer._slot_cd_view(slot, 10.0))

        # Verify worker emits dim state for Tempest Bell when dimmed and clears it when bright.
        worker = CaptureWorker()
        worker.settings = deepcopy(DEFAULT_SETTINGS)
        worker.settings.update(poll_delay=0.04, show_charms=False, show_flasks=False)
        worker.settings["ocr_tuning"]["use_spatial_memory"] = False
        for group in ("buffs", "debuffs"):
            worker.settings[group]["enabled"] = False
        tb_slot = deepcopy(slot)
        worker.settings["skills"]["slots"] = [tb_slot]
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.calibration_requested = Event()
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.root = Mock()
        worker._schedule_save = Mock()
        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        worker.skill_catalog = catalog
        monitor = dict(width=1920, height=1080, left=0, top=0)
        worker._selected_monitor = Mock(return_value=monitor)
        layout = worker._compute_scan_layout(monitor)
        self.assertIn(tb_slot["id"], layout["dim_references"])
        box = layout["skill_boxes"][tb_slot["id"]]
        tb_icon = cv2.imread(str(catalog.icon_path("Tempest Bell")))
        tb_ready = cv2.resize(tb_icon, (box[2] - box[0], box[3] - box[1]), interpolation=cv2.INTER_AREA)
        tb_dim = np.clip(tb_ready.astype(np.float32) * 0.55, 0, 255).astype(np.uint8)

        frames = []
        for patch_bgr in (tb_dim, tb_dim, tb_ready, tb_ready):
            f = np.full((1080, 1920, 4), 20, dtype=np.uint8)
            f[:, :, 3] = 255
            f[box[1]:box[3], box[0]:box[2], :3] = patch_bgr
            frames.append(f)

        state = SimpleNamespace(idx=0, live=False)
        all_msgs = []
        skill_msgs = []
        stop_event = Event()

        def grab_region(region):
            x0, y0, x1, y1 = region
            return frames[min(state.idx, len(frames) - 1)][y0:y1, x0:x1].copy()

        def grab_mss(shot):
            x, y = shot["left"], shot["top"]
            return frames[min(state.idx, len(frames) - 1)][y:y + shot["height"], x:x + shot["width"]].copy()

        def record(msg):
            all_msgs.append(msg)
            if msg == ("status", "running"):
                state.live = True
            elif msg[0] == "skills":
                skill_msgs.append(msg[1][2])

        def wait(_delay):
            if state.live:
                state.idx += 1
                if state.idx >= len(frames):
                    stop_event.set()
            return stop_event.is_set()

        worker.messages = SimpleNamespace(put=record)
        stop_proxy = SimpleNamespace(is_set=stop_event.is_set, wait=wait)
        camera = Mock()
        camera.grab.side_effect = grab_region
        capture = Mock()
        capture.grab.side_effect = grab_mss
        screens = Mock(blocked=False)
        screens.observe.return_value = False
        log = Mock(load_revision=0)
        log.in_safe_area.return_value = False

        with patch.multiple(
            "vaal_capture",
            is_poe2_in_foreground=lambda: True,
            _open_mss=lambda: nullcontext(capture),
            _create_dxcam_for_monitor=Mock(return_value=camera),
            _open_ocr_reader=Mock(),
            _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
            _read_hud_labels=Mock(return_value=[]),
            _calibrate_side_strips=lambda *_a, **_k: ({}, {}, {}, {}),
            GameScreenDetector=Mock(return_value=screens),
            ClientAreaLog=Mock(return_value=log),
        ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                patch("vaal_capture.torch.set_num_threads"), \
                patch("vaal_capture.torch.set_num_interop_threads"):
            worker._worker_loop(stop_proxy)

        self.assertNotIn(("status", "error"), all_msgs, all_msgs)
        self.assertIn({tb_slot["id"]: (True, None)}, skill_msgs)
        self.assertEqual(skill_msgs[-1], {})

    def test_dimmed_and_dark_outer_icons_are_recognized_without_matching_empty_slots(self):
        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        for name in ("Despair", "Convalescence", "Comet", "Discipline"):
            icon = cv2.imread(str(catalog.icon_path(name)))
            for label, mult, desat, tint, shift in (
                ("dim_0.35_desat_0.4", 0.35, 0.40, (1.0, 1.0, 1.0), 0),
                ("dim_0.30_desat_0.5_shift", 0.30, 0.50, (1.0, 1.0, 1.0), 2),
                ("dim_0.45_red_uncast", 0.45, 0.25, (0.75, 0.75, 1.35), 0),
            ):
                with self.subTest(skill=name, variant=label):
                    arr = icon.astype(np.float32) * mult * np.array(tint, dtype=np.float32)
                    if desat > 0:
                        gray = arr.mean(axis=2, keepdims=True)
                        arr = arr * (1.0 - desat) + gray * desat
                    slot = cv2.resize(np.clip(arr, 0, 255).astype(np.uint8), (42, 42), interpolation=cv2.INTER_AREA)
                    slot[:3, :] = (26, 33, 42)
                    slot[-3:, :] = (18, 24, 32)
                    slot[:, :3] = (22, 28, 36)
                    slot[:, -3:] = (22, 28, 36)
                    frame = np.full((80, 80, 3), 18, dtype=np.uint8)
                    frame[19:61, 19:61] = slot
                    self.assertEqual(
                        catalog.recognize(frame, (19 + shift, 19 + shift, 61 + shift, 61 + shift)),
                        name,
                    )

        # Empty bevelled dark recesses must remain unrecognized.
        rng = np.random.default_rng(7)
        for idx in range(10):
            empty = rng.integers(14, 34, size=(80, 80, 3), dtype=np.uint8)
            cv2.rectangle(empty, (19, 19), (60, 60), (54, 62, 72), 2)
            self.assertIsNone(catalog.recognize(empty, (19, 19, 61, 61)), f"false positive #{idx}")

    def test_inferred_skill_row_prefers_icon_edge_over_taller_bevel(self):
        from vaal_skills import _infer_skill_rows

        width, height = 400, 250
        top, bevel_top, bottom = 184, 177, 224
        slots = [110 + i * 53 for i in range(5)]
        horizontal = np.zeros((height, width + 1), dtype=int)
        vertical = np.zeros((height + 1, width), dtype=int)
        for left in slots:
            horizontal[[top, bevel_top], left:left + 44] = 1
            vertical[bevel_top:bottom, [left, left + 43]] = 1
        candidates = [
            (0.99, bottom - bevel_top, 53, tuple((x, bevel_top, x + 43, bottom) for x in slots[:3])),
            (0.98, bottom - top, 53, tuple((x, top, x + 40, bottom) for x in slots[:3])),
        ]
        with patch("vaal_skills._find_mouse_skill_row", return_value=((220, 115, 266, 161),)):
            keyboard, _ = _infer_skill_rows(horizontal.cumsum(axis=1), vertical.cumsum(axis=0), candidates)

        self.assertEqual(keyboard, tuple((x, top, x + 46, top + 46) for x in slots))

    def test_auto_skill_regions_handles_adjacent_bottom_hud_line_and_empty_slots(self):
        from vaal_skills import _auto_skill_regions

        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        sw, sh = 1920, 1080
        ox, oy = round(sw * 0.52), round(sh * 0.71)
        crop = np.full((sh - oy, sw - ox, 3), 20, dtype=np.uint8)

        # Draw a bright full-width XP bar 1px below the keyboard skill row bottom edge.
        side, pitch = 40, 47
        kbd_x0, kbd_y0 = 478, 260
        mouse_x0, mouse_y0 = kbd_x0 + 2 * pitch, kbd_y0 - 62
        cv2.line(crop, (0, kbd_y0 + side + 1), (crop.shape[1] - 1, kbd_y0 + side + 1), (185, 165, 130), 2)

        def draw_slot(x0, y0, skill_name=None, *, dim=1.0):
            cv2.rectangle(crop, (x0 - 2, y0 - 2), (x0 + side + 2, y0 + side + 2), (82, 92, 102), 2)
            if skill_name:
                art = cv2.resize(cv2.imread(str(catalog.icon_path(skill_name))), (side, side), interpolation=cv2.INTER_AREA)
                if dim < 1.0:
                    arr = art.astype(np.float32) * dim
                    gray = arr.mean(axis=2, keepdims=True)
                    art = np.clip(arr * 0.65 + gray * 0.35, 0, 255).astype(np.uint8)
                crop[y0:y0 + side, x0:x0 + side] = art
            else:
                crop[y0:y0 + side, x0:x0 + side] = (24, 24, 28)

        # Mix of occupied (including Despair and dimmed Convalescence) and empty slots.
        kbd_skills = ("Despair", "Convalescence", "Infernal Cry", None, None)
        mouse_skills = ("Ice Strike", None, "Charged Staff")
        for i, sname in enumerate(kbd_skills):
            draw_slot(kbd_x0 + i * pitch, kbd_y0, sname, dim=0.38 if sname == "Convalescence" else 1.0)
        for i, sname in enumerate(mouse_skills):
            draw_slot(mouse_x0 + i * pitch, mouse_y0, sname)

        found = _auto_skill_regions(crop, (ox, oy), (sw, sh))
        self.assertEqual(set(found.keys()), {"Q", "E", "R", "T", "F", "LMB", "MMB", "RMB"})
        matches = catalog.recognize_hud(crop, found, (ox, oy), (sw, sh), {})
        self.assertEqual(matches, {
            "Q": "Despair",
            "E": "Convalescence",
            "R": "Infernal Cry",
            "LMB": "Ice Strike",
            "RMB": "Charged Staff",
        })

        # All 8 slots empty must still locate all 8 zones and match 0 skills.
        for i in range(5):
            draw_slot(kbd_x0 + i * pitch, kbd_y0, None)
        for i in range(3):
            draw_slot(mouse_x0 + i * pitch, mouse_y0, None)
        found_empty = _auto_skill_regions(crop, (ox, oy), (sw, sh))
        self.assertEqual(set(found_empty.keys()), {"Q", "E", "R", "T", "F", "LMB", "MMB", "RMB"})
        self.assertEqual(catalog.recognize_hud(crop, found_empty, (ox, oy), (sw, sh), {}), {})

    def test_auto_skill_regions_identifies_hammer_of_the_gods_with_keycap_bottom_line(self):
        from vaal_skills import _auto_skill_regions

        catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)
        sw, sh = 1920, 1080
        ox, oy = round(sw * 0.52), round(sh * 0.71)
        crop = np.full((sh - oy, sw - ox, 3), 18, dtype=np.uint8)

        # Emulate PoE2's 1080p bevelled skill bar (42px artwork, 51px pitch) with a strong
        # inner horizontal keycap border 5px above the real bottom bevel that can clip
        # varied_edges row heights unless restored to the slot pitch proportion.
        side, pitch = 42, 51
        kbd_x0, kbd_y0 = 436, 253
        mouse_x0, mouse_y0 = kbd_x0 + 2 * pitch, kbd_y0 - 70
        cv2.line(crop, (0, kbd_y0 + side + 4), (crop.shape[1] - 1, kbd_y0 + side + 4), (170, 155, 130), 2)

        def draw_bevel_slot(x0, y0, skill_name, *, dim=1.0):
            # Subtle outer bevel with bright top and darker bottom so varied_edges runs.
            cv2.rectangle(crop, (x0 - 2, y0 - 2), (x0 + side + 1, y0 + side + 1), (42, 46, 52), 2)
            cv2.line(crop, (x0 - 2, y0 - 2), (x0 + side + 1, y0 - 2), (118, 124, 132), 1)
            cv2.line(crop, (x0 - 2, y0 - 2), (x0 - 2, y0 + side + 1), (108, 114, 122), 1)
            art = cv2.resize(cv2.imread(str(catalog.icon_path(skill_name))), (side, side), interpolation=cv2.INTER_AREA)
            if dim < 1.0:
                art = np.clip(art.astype(np.float32) * dim, 0, 255).astype(np.uint8)
            crop[y0:y0 + side, x0:x0 + side] = art
            # Keycap badge top bar inside the bottom of the slot (~5px above bottom edge).
            cv2.rectangle(crop, (x0 + 8, y0 + side - 5), (x0 + side - 8, y0 + side + 2), (18, 18, 22), -1)
            cv2.line(crop, (x0 + 6, y0 + side - 5), (x0 + side - 6, y0 + side - 5), (150, 152, 158), 1)

        kbd_skills = ("Infernal Cry", "Fortifying Cry", "Hammer of the Gods", "Raise Shield", "Infernal Cry")
        mouse_skills = ("Shield Wall", "Mace Strike", "Freezing Mark")
        for i, sname in enumerate(kbd_skills):
            draw_bevel_slot(kbd_x0 + i * pitch, kbd_y0, sname, dim=0.55 if sname == "Hammer of the Gods" else 1.0)
        for i, sname in enumerate(mouse_skills):
            draw_bevel_slot(mouse_x0 + i * pitch, mouse_y0, sname)

        found = _auto_skill_regions(crop, (ox, oy), (sw, sh))
        self.assertEqual(set(found.keys()), {"Q", "E", "R", "T", "F", "LMB", "MMB", "RMB"})
        rw = found["R"][2] - found["R"][0]
        rh = found["R"][3] - found["R"][1]
        self.assertGreaterEqual(rw, 40)
        self.assertGreaterEqual(rh, 40)
        matches = catalog.recognize_hud(crop, found, (ox, oy), (sw, sh), {})
        self.assertEqual(matches.get("R"), "Hammer of the Gods")
        self.assertEqual(matches.get("Q"), "Infernal Cry")
        self.assertEqual(matches.get("E"), "Fortifying Cry")
        self.assertEqual(matches.get("T"), "Raise Shield")

    def test_startup_reinforcement_retries_unresolved_artwork_and_stops_when_confirmed_empty_or_capped(self):
        from vaal_config import DEFAULT_SKILL_REGIONS

        def run_case(*, recognize_seq, artwork_keys, late_artwork=()):
            worker = CaptureWorker()
            worker.settings = deepcopy(DEFAULT_SETTINGS)
            worker.settings["skills"]["auto_identify"] = True
            worker.settings["show_charms"] = False
            worker.settings["show_flasks"] = False
            for group in ("buffs", "debuffs"):
                worker.settings[group]["enabled"] = False
            worker._layout_version = 0
            worker._skill_calibration = (None, {})
            worker.calibration_requested = Event()
            worker.stats = {name: Stat() for name in STAT_NAMES}
            worker.root = Mock()
            worker._schedule_save = Mock()

            calls = {"count": 0}
            rechecked = []

            def fake_recognize(_frame, regions, _origin, _size, known, *, include_empty=False):
                idx = calls["count"]
                calls["count"] += 1
                raw = recognize_seq[min(idx, len(recognize_seq) - 1)]
                matches = {k: v for k, v in raw.items() if k in regions and k not in known}
                if include_empty:
                    rechecked.append(set(regions))
                    for key in regions.keys() - {*artwork_keys, *late_artwork} - known.keys():
                        matches.setdefault(key, "")
                return matches

            worker.skill_catalog = SimpleNamespace(
                bundled={"hammerofthegods": "Hammer_of_the_Gods.png"},
                icon_path=lambda *_args, **_kw: None,
                recognize_hud=fake_recognize,
            )
            monitor = dict(width=1920, height=1080, left=0, top=0)
            worker._selected_monitor = Mock(return_value=monitor)
            messages = []
            stop_event = SimpleNamespace(is_set=lambda: False, wait=lambda _d: False)

            def record(message):
                messages.append(message)
                if message == ("status", "running"):
                    stop_event.is_set = lambda: True

            worker.messages = SimpleNamespace(put=record)
            ox, oy = round(1920 * 0.52), round(1080 * 0.71)
            rng = np.random.default_rng(123)
            skill_frame = np.full((1080 - oy, 1920 - ox, 4), 24, dtype=np.uint8)
            for key in (*artwork_keys, *late_artwork):
                x0, y0, x1, y1 = DEFAULT_SKILL_REGIONS[key]
                skill_frame[y0 - oy:y1 - oy, x0 - ox:x1 - ox, :3] = rng.integers(
                    20, 235, size=(y1 - y0, x1 - x0, 3), dtype=np.uint8
                )

            capture = Mock()

            def fake_grab(shot):
                if shot["left"] == ox and shot["top"] == oy:
                    frame = skill_frame.copy()
                    if calls["count"] < 2:
                        for key in late_artwork:
                            x0, y0, x1, y1 = DEFAULT_SKILL_REGIONS[key]
                            frame[y0 - oy:y1 - oy, x0 - ox:x1 - ox, :3] = 24
                    return frame
                return np.full((shot["height"], shot["width"], 4), 24, dtype=np.uint8)

            capture.grab.side_effect = fake_grab
            screens = Mock(blocked=False)
            screens.observe.return_value = False
            log = Mock(load_revision=0)
            log.in_safe_area.return_value = None

            with patch.multiple(
                "vaal_capture",
                is_poe2_in_foreground=lambda: True,
                _open_mss=lambda: nullcontext(capture),
                _create_dxcam_for_monitor=Mock(return_value=None),
                _open_ocr_reader=Mock(),
                _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
                _auto_skill_regions=Mock(return_value={k: list(v) for k, v in DEFAULT_SKILL_REGIONS.items()}),
                _calibrate_side_strips=lambda *_args, **_kwargs: ({}, {}, {}, {}),
                _SKILL_CAL_RETRY_DELAY=0.0,
                _STARTUP_RES_RETRY_DELAY=0.0,
                GameScreenDetector=Mock(return_value=screens),
                ClientAreaLog=Mock(return_value=log),
            ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                    patch("vaal_capture.torch.set_num_threads"), patch("vaal_capture.torch.set_num_interop_threads"):
                worker._worker_loop(stop_event)
            assignments = [val[1] for kind, val in messages if kind == "skill_assignments"]
            return calls["count"], (assignments[-1] if assignments else {}), rechecked

        # 1. R has artwork ("Hammer of the Gods") that fails on attempts 0 & 1 and succeeds on attempt 2.
        #    Remaining slots have no artwork (empty) and confirm empty.
        n_retry, assigned, rechecked = run_case(
            recognize_seq=[
                {"Q": "Infernal Cry", "E": "Fortifying Cry"},
                {"Q": "Infernal Cry", "E": "Fortifying Cry"},
                {"Q": "Infernal Cry", "E": "Fortifying Cry", "R": "Hammer of the Gods"},
            ],
            artwork_keys=("Q", "E", "R"),
        )
        self.assertEqual(assigned.get("R"), "Hammer of the Gods")
        self.assertEqual(n_retry, 4)
        self.assertEqual(rechecked, [DEFAULT_SKILL_REGIONS.keys() - {"Q", "E", "R"}])

        # 2. Only Q & E have artwork and match immediately. The final check confirms the empty slots.
        n_empty, assigned_empty, rechecked = run_case(
            recognize_seq=[{"Q": "Infernal Cry", "E": "Fortifying Cry"}],
            artwork_keys=("Q", "E"),
        )
        self.assertEqual(assigned_empty, {**dict.fromkeys(DEFAULT_SKILL_REGIONS, ""),
                                         "Q": "Infernal Cry", "E": "Fortifying Cry"})
        self.assertEqual(n_empty, 3)
        self.assertEqual(rechecked, [DEFAULT_SKILL_REGIONS.keys() - {"Q", "E"}])

        # 3. Unrecognizable artwork on R keeps trying past 3 attempts but stops cleanly at the bounded cap.
        n_capped, assigned_capped, rechecked = run_case(
            recognize_seq=[{"Q": "Infernal Cry"}],
            artwork_keys=("Q", "R"),
        )
        self.assertEqual(assigned_capped, {**dict.fromkeys(DEFAULT_SKILL_REGIONS.keys() - {"R"}, ""),
                                          "Q": "Infernal Cry"})
        self.assertGreaterEqual(n_capped, 4)
        self.assertLessEqual(n_capped, 9)
        self.assertEqual(rechecked, [DEFAULT_SKILL_REGIONS.keys() - {"Q", "R"}])

        # 4. The first scan considers R empty. Its artwork appears during the final startup check.
        n_late, assigned_late, rechecked = run_case(
            recognize_seq=[{"Q": "Infernal Cry"}, {"Q": "Infernal Cry"},
                           {"Q": "Infernal Cry", "R": "Hammer of the Gods"}],
            artwork_keys=("Q",),
            late_artwork=("R",),
        )
        self.assertEqual(n_late, 3)
        self.assertEqual(assigned_late["R"], "Hammer of the Gods")
        self.assertEqual(rechecked, [DEFAULT_SKILL_REGIONS.keys() - {"Q"}])

        # 5. The first scan finds every skill, so no follow-up frame is needed.
        all_skills = {key: key for key in DEFAULT_SKILL_REGIONS}
        n_full, assigned_full, rechecked = run_case(
            recognize_seq=[all_skills], artwork_keys=tuple(DEFAULT_SKILL_REGIONS),
        )
        self.assertEqual((n_full, assigned_full, rechecked), (1, all_skills, []))
