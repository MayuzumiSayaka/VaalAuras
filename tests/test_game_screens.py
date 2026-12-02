import unittest
from unittest.mock import Mock

import cv2
import numpy as np
import torch

from vaal_game_screens import (
    _HUD_MARKER_RECTS,
    _gameplay_markers,
    gameplay_capture_box,
    GameScreenDetector,
    panel_capture_box,
    pause_capture_box,
)
from vaal_gpu_capture import _GpuFrameChecker
from vaal_skills import _SkillSwipeTracker


def _heading_frame():
    frame = np.full((125, 440, 3), 20, dtype=np.uint8)
    title = "GAME PAUSED"
    font = cv2.FONT_HERSHEY_SIMPLEX
    size, _ = cv2.getTextSize(title, font, 0.9, 2)
    cv2.putText(frame, title, ((frame.shape[1] - size[0]) // 2, 75),
                font, 0.9, (122, 174, 194), 2, cv2.LINE_AA)
    return frame


def _panel_frame(width, height, *screens):
    frame = np.full((panel_capture_box(width, height)[3], width, 4), 28, dtype=np.uint8)
    scale = height / 1080
    for screen in screens:
        if screen == "Stash":
            x, close, y = (332 * scale, 629 * scale, 68 * scale)
        elif screen == "Inventory":
            x, close, y = (width - 332 * scale, width - 33 * scale, 68 * scale)
        else:
            x, close, y = (width / 2, width / 2 + 257 * scale, 30 * scale)
        cv2.rectangle(frame, (round(x - 123 * scale), round(y - 13 * scale)),
                      (round(x + 123 * scale), round(y + 13 * scale)), (96, 176, 222, 255), -1)
        cv2.circle(frame, (round(close), round(y)), round(12 * scale), (36, 47, 115, 255), -1)
        for sign in (-1, 1):
            cv2.line(frame, (round(close - 4 * scale), round(y + sign * 4 * scale)),
                     (round(close + 4 * scale), round(y - sign * 4 * scale)), (82, 152, 195, 255), 1)
    return frame


def _gameplay_frame():
    left, top, right, bottom = gameplay_capture_box(1920, 1080)
    gray = np.full((bottom - top, right - left), 20, dtype=np.uint8)
    # One visible landmark is enough when a tooltip covers other parts of the HUD.
    x, y, x1, y1 = _HUD_MARKER_RECTS[1]
    gray[y:y1, x:x1] = _gameplay_markers()[1]
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


class GameScreenTests(unittest.TestCase):
    def test_menu_heading_is_confirmed_and_exit_waits_for_a_clear_capture(self):
        ocr = Mock()
        ocr.recognize.return_value = [(None, "Game Paused", 0.97)]
        detector = GameScreenDetector(ocr, 1080)
        panels = _panel_frame(1920, 1080)
        clear = np.full((125, 440, 3), 20, dtype=np.uint8)
        hud = _gameplay_frame()
        self.assertTrue(detector.observe(panels, clear, hud, 0))
        self.assertFalse(detector.observe(panels, clear, hud, 0.16))
        ocr.recognize.assert_not_called()
        frame = _heading_frame()
        self.assertTrue(detector.observe(panels, frame, hud, 1))
        self.assertTrue(detector.observe(panels, frame, hud, 2))
        ocr.recognize.assert_called_once()
        self.assertTrue(detector.observe(panels, clear, hud, 3))
        self.assertTrue(detector.observe(panels, None, hud, 4))
        self.assertTrue(detector.observe(panels, clear, hud, 5))
        self.assertTrue(detector.observe(panels, clear, hud, 5.08))
        self.assertFalse(detector.observe(panels, clear, hud, 5.16))

    def test_other_headings_do_not_pause_tracking(self):
        ocr = Mock()
        ocr.recognize.return_value = [(None, "Quest Complete", 0.99)]
        detector = GameScreenDetector(ocr, 1080)
        panels, heading, hud = _panel_frame(1920, 1080), _heading_frame(), _gameplay_frame()
        detector.observe(panels, heading, hud, 1)
        self.assertFalse(detector.observe(panels, heading, hud, 1.16))
        ocr.recognize.assert_called_once()
        self.assertEqual(pause_capture_box(2560, 1080), (1060, 120, 1500, 245))

    def test_any_panel_blocks_immediately_across_display_sizes(self):
        for width, height in ((1919, 1079), (1280, 720), (3440, 1440)):
            for screen in ("Stash", "Inventory", "World"):
                with self.subTest(width=width, height=height, screen=screen):
                    ocr = Mock()
                    detector = GameScreenDetector(ocr, height)
                    panel = _panel_frame(width, height, screen)
                    pause = np.zeros((100, 300, 3), dtype=np.uint8)
                    hud = _gameplay_frame()
                    detector.observe(_panel_frame(width, height), pause, hud, 0)
                    self.assertFalse(detector.observe(_panel_frame(width, height), pause, hud, 0.2))
                    self.assertTrue(detector.observe(panel, None, hud, 1))
                    ocr.recognize.assert_not_called()

    def test_overlap_holds_until_all_screens_are_gone(self):
        pause_clear = np.full_like(_heading_frame(), 20)
        ocr = Mock()
        ocr.recognize.return_value = [(None, "Game Paused", 0.97)]
        detector = GameScreenDetector(ocr, 1080)
        hud = _gameplay_frame()
        for now, screens, pause in (
            (0.0, ("Stash", "Inventory"), pause_clear),
            (0.2, ("Inventory",), pause_clear),
            (0.4, ("Inventory", "World"), pause_clear),
            (0.6, ("World",), pause_clear),
            (0.8, (), _heading_frame()),
            (1.0, (), pause_clear),
        ):
            self.assertTrue(detector.observe(_panel_frame(1920, 1080, *screens), pause, hud, now))
        self.assertFalse(detector.observe(_panel_frame(1920, 1080), pause_clear, hud, 1.16))

    def test_item_tooltip_keeps_inventory_and_stash_blocked_until_close(self):
        width, height = 1920, 1080
        pause = np.full_like(_heading_frame(), 20)
        hud = _gameplay_frame()
        clear = _panel_frame(width, height)
        for name, title, close_start in (("Stash", 332, 614), ("Inventory", width - 332, width - 48)):
            with self.subTest(panel=name):
                detector = GameScreenDetector(None, height)
                partially_covered = _panel_frame(width, height, name)
                partially_covered[:, title - 125:title + 50, :3] //= 4
                # The panel may already have a tooltip when tracking starts.
                self.assertTrue(detector.observe(partially_covered, pause, hud, 0))
                fully_covered = partially_covered.copy()
                fully_covered[:, title:title + 125, :3] //= 4
                starting_covered = GameScreenDetector(None, height)
                self.assertTrue(starting_covered.observe(fully_covered, pause, hud, 0))
                self.assertTrue(starting_covered.observe(fully_covered, pause, hud, 0.2))
                fully_covered[:, close_start:close_start + 30, :3] = (
                    fully_covered[:, close_start:close_start + 30, :3].astype(np.uint16) * 2 // 3
                )
                for now in (0.2, 1.0, 5.0):
                    self.assertTrue(detector.observe(fully_covered, pause, hud, now))
                self.assertTrue(detector.observe(clear, pause, hud, 6))
                self.assertFalse(detector.observe(clear, pause, hud, 6.16))

    def test_gold_banner_alone_does_not_hide_overlay(self):
        panel = _panel_frame(1920, 1080, "Stash")
        panel[:, 605:650] = 20
        detector = GameScreenDetector(None, 1080)
        pause = np.zeros((125, 440, 3), dtype=np.uint8)
        hud = _gameplay_frame()
        detector.observe(panel, pause, hud, 0)
        self.assertFalse(detector.observe(panel, pause, hud, 1))

    def test_horizontal_highlight_in_red_patch_does_not_hide_overlay(self):
        panel = _panel_frame(1920, 1080, "World")
        panel[21:39, 1208:1226, :3] = (36, 47, 115)
        panel[29:32, 1208:1226, :3] = (82, 152, 195)
        detector = GameScreenDetector(None, 1080)
        pause = np.zeros((125, 440, 3), dtype=np.uint8)
        hud = _gameplay_frame()
        detector.observe(panel, pause, hud, 0)
        self.assertFalse(detector.observe(panel, pause, hud, 1))

    def test_missing_gameplay_hud_hides_overlay_even_without_a_menu_title(self):
        detector = GameScreenDetector(None, 1080)
        panels = np.zeros_like(_panel_frame(1920, 1080))
        pause = np.zeros((125, 440, 3), dtype=np.uint8)
        hud = _gameplay_frame()
        black = np.zeros_like(hud)
        unrelated = np.random.default_rng(7).integers(0, 255, hud.shape, dtype=np.uint8)
        for concealed in (black, unrelated):
            with self.subTest(black=concealed is black):
                self.assertTrue(detector.observe(panels, pause, hud, 1))
                self.assertFalse(detector.observe(panels, pause, hud, 1.2))
                self.assertTrue(detector.observe(panels, pause, concealed, 2))
                self.assertTrue(detector.observe(panels, pause, None, 3))
                self.assertTrue(detector.observe(panels, pause, hud, 4))
                self.assertTrue(detector.observe(panels, pause, concealed, 4.2))

    def test_cooldown_refresh_uses_the_first_frame_and_keeps_ready_references(self):
        bright = np.full((16, 16, 4), 180, dtype=np.uint8)
        dim = np.full_like(bright, 60)
        tracker = _SkillSwipeTracker(16, 16)
        profile = tracker.calibrate([bright])
        checker = _GpuFrameChecker(torch.device("cpu"), [], [("q", (0, 16, 0, 16), 0)], {"q": profile}, {})
        try:
            _, visual = checker.check_frame(dim)
            self.assertTrue(visual[0])
            self.assertIsNone(tracker.observe(dim, 0, 0, visual[0], 0, 1))
            checker.reset_skill_state()
            tracker.reset_cooldown()
            self.assertEqual(float(checker.baseline_vec[0]), profile.brightness)
            self.assertEqual(tracker.ready_art, profile.ready_art)
            _, visual = checker.check_frame(bright)
            self.assertFalse(visual[0])
            self.assertIsNone(tracker.observe(bright, 0, 0, visual[0], 0, 2))
        finally:
            checker.release()
