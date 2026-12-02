import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
import torch

from vaal_config import STAT_NAMES
from vaal_gpu_ocr import _GpuCrnnReader
from vaal_resources import (
    _HudLabel,
    _RESOURCE_GLYPH_ADVANCE_1080P,
    _RESOURCE_GLYPH_REF_H,
    _RESOURCE_GLYPH_STRINGS,
    _calibrate_side_strips,
    _compute_overlay_foreground_np,
    _conflicting_resource_rows,
    _easyocr_resource_pair,
    _isolated_resource_image,
    _parse_number_pair,
    _read_extrapolated_mana,
    _read_hud_labels,
    _read_labeled_resource,
    _read_native_resource_pair,
    _recognize_isolated_resources,
    _resource_glyph_ink,
    _resource_isolation_geometry,
    _resource_scan_ink,
)


def _sample():
    image = np.full((56, 144, 3), 23, dtype=np.uint8)
    cv2.putText(image, "7/100", (45, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.86, (250, 250, 250), 2, cv2.LINE_AA)
    cv2.putText(image, "WAYPOINT", (5, 49), cv2.FONT_HERSHEY_SIMPLEX, 0.66, (213, 217, 220), 2, cv2.LINE_AA)
    return image


class ResourceInkTests(unittest.TestCase):
    def test_identical_digit_ink_survives_refresh_with_changed_background(self):
        frame = _sample()
        accepted = (frame.copy(), _resource_glyph_ink(frame), 0.0)
        frame[0, 0] = 50
        options = dict(changed=True, due=True, failed=False, pending=False)
        self.assertEqual(_resource_scan_ink(frame, accepted, None, 5, **options), (None, True))
        frame[3:12, 12:16] = 255
        ink, reused = _resource_scan_ink(frame, accepted, None, 5, **options)
        self.assertIsNotNone(ink)
        self.assertFalse(reused)

    def test_resource_views_share_geometry_and_keep_independent_ocr_images(self):
        frame = _sample()
        reader = Mock()
        reader.recognize.return_value = [([(0, 0)], "7/100", 0.99)]
        shared = {}
        with patch("vaal_resources._resource_isolation_geometry", wraps=_resource_isolation_geometry) as isolate:
            for projection in ("neutral", "luminance"):
                expected = _isolated_resource_image(frame, projection=projection)
                result = _recognize_isolated_resources(
                    reader, {"mana": frame}, projection=projection, geometry_cache=shared
                )
                np.testing.assert_array_equal(reader.recognize.call_args.args[0], expected)
                self.assertEqual(result, {"mana": (7, 100)})
            self.assertEqual(isolate.call_count, 3)

    def test_right_label_check_detects_swaps_and_duplicate_numeric_strips(self):
        labels = [_HudLabel("mana", 20, 16), _HudLabel("spirit", 42, 16), _HudLabel("rage", 64, 16)]
        zone_top = 8
        mana, spirit, rage = (21, 35, 130, 190), (43, 57, 130, 190), (65, 79, 130, 190)
        correct = {"mana": mana, "spirit": spirit, "rage": rage}
        wrong = {"mana": spirit, "spirit": rage, "rage": spirit}
        self.assertEqual(_conflicting_resource_rows(correct, labels, zone_top), set())
        self.assertEqual(_conflicting_resource_rows(wrong, labels, zone_top), set(wrong))
        self.assertEqual(_conflicting_resource_rows(wrong, labels[:1], zone_top), set())

    def test_cpu_projections_keep_hud_and_drop_dim_scene_letters(self):
        frame = _sample()
        foreground, _, _ = _compute_overlay_foreground_np(frame[:, :, ::-1])
        self.assertGreater(np.count_nonzero(foreground[:27]), 0)
        self.assertFalse(np.any(foreground[30:]))
        self.assertFalse(np.any(_resource_glyph_ink(frame)[30:]))
        for projection in ("neutral", "luminance", "bright"):
            isolated = _isolated_resource_image(frame, projection=projection)
            self.assertIsNotNone(isolated)
            self.assertTrue(np.all(isolated[30:] == 255))

    def test_dim_only_strip_never_reaches_number_ocr(self):
        frame = _sample()[30:]
        reader = Mock()
        self.assertEqual(_easyocr_resource_pair(reader, frame), (None, 0.0))
        height, width = frame.shape[:2]
        self.assertEqual(
            _calibrate_side_strips(reader, frame[:, :, ::-1], "right", (0, 0, width, height), (width, height)),
            ({}, {}, {}, {}),
        )
        reader.readtext.assert_not_called()

    def test_raw_label_pass_does_not_use_dim_text_as_a_number_box(self):
        frame = _sample()
        reader = Mock()
        reader.readtext.return_value = [
            ([(0, 33), (3, 33), (3, 51), (0, 51)], "Mana", 0.99),
            ([(5, 33), (141, 33), (141, 51), (5, 51)], "7/100", 0.99),
        ]
        label, = _read_hud_labels(reader, frame[:, :, ::-1])
        self.assertEqual(label.name, "mana")
        self.assertIsNone(label.number_box)

    def test_cpu_calibration_keeps_zero_resources_and_the_next_positive_row(self):
        def box(left, top, right, bottom):
            return [(left, top), (right, top), (right, bottom), (left, bottom)]

        digits = [(box(67, 4, 92, 21), "0/0", 0.99), (box(67, 30, 92, 47), "0/0", 0.99),
                  (box(53, 56, 92, 73), "35/130", 0.99)]
        labels = [(box(7, 4, 49, 21), "Mana", 0.99), (box(7, 30, 49, 47), "Spirit", 0.99),
                  (box(7, 56, 49, 73), "Rage", 0.99)]
        frame = np.full((78, 100, 3), 24, dtype=np.uint8)
        for text, top in (("0/0", 0), ("0/0", 26), ("35/130", 52)):
            frame[top:top + 26] = _render_native_poe_strip(text, frame[top:top + 26])
        reader = Mock()
        reader.readtext.side_effect = lambda _image, **options: digits if "allowlist" in options else [*labels, *digits]

        readings, strips, _, _ = _calibrate_side_strips(reader, frame, "right", (0, 0, 100, 78), (100, 78))
        self.assertEqual(readings, {"mana": (0, 0), "spirit": (0, 0), "rage": (35, 130)})
        self.assertLessEqual(strips["mana"][1], strips["spirit"][0])
        self.assertLessEqual(strips["spirit"][1], strips["rage"][0])
        mana, spirit, _ = _read_hud_labels(reader, frame)
        self.assertEqual(mana.number_box, (67, 4, 92, 21))
        self.assertEqual(spirit.number_box, (67, 30, 92, 47))

    def test_number_only_ocr_accepts_zero_for_all_resources(self):
        frame = _render_native_poe_strip("0/0", np.full((26, 100, 3), 23, dtype=np.uint8))
        reader = Mock()
        reader.readtext.return_value = [([(67, 4), (92, 4), (92, 21), (67, 21)], "0/0", 0.99)]
        self.assertEqual(_easyocr_resource_pair(reader, frame, prev_max=5), ((0, 0), 0.99))
        self.assertIsNone(_parse_number_pair("5/0", prev_max=5))

        reader = Mock(enabled=True, use_cuda=True)
        reader.recognize_number_images.return_value = [("0/0", 0.99)] * len(STAT_NAMES)
        self.assertEqual(_recognize_isolated_resources(None, dict.fromkeys(STAT_NAMES, frame), gpu_reader=reader),
                         dict.fromkeys(STAT_NAMES, (0, 0)))

    def test_gpu_calibration_preserves_a_zero_shield_strip(self):
        frame = _render_native_poe_strip("0/0", np.full((26, 100, 3), 23, dtype=np.uint8))
        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.enabled = True
        reader.device = torch.device("cpu")
        reader.bgr_weights_f32 = torch.tensor([0.114, 0.587, 0.299])
        reader._decode_gpu_candidates = lambda _stroke, _lum, boxes: [[("0/0", 0.99)] * 2 for _ in boxes]
        with torch.inference_mode():
            readings, strips, *_ = reader.calibrate_side_gpu(
                frame, "left", (0, 0, 100, 26), (100, 26), labels=[_HudLabel("shield", 13, 17, 12)],
            )
        self.assertEqual(readings, {"shield": (0, 0)})
        self.assertIn("shield", strips)

    def test_darkness_is_recognized_by_label_instead_of_row_number(self):
        def box(left, top, right, bottom):
            return [(left, top), (right, top), (right, bottom), (left, bottom)]

        frame = np.full((70, 150, 3), 250, dtype=np.uint8)
        label = (box(5, 20, 135, 34), "Darkness820/11OO", 0.99)
        numeric_rows = [
            (box(75, 2, 135, 16), "700/900", 0.99),
            (box(75, 20, 135, 34), "820/1100", 0.99),
            (box(90, 38, 135, 52), "6/44", 0.99),
        ]
        reader = Mock()
        reader.readtext.side_effect = lambda _image, **options: numeric_rows if "allowlist" in options else [label]
        reading, *_ = _calibrate_side_strips(reader, frame, "right", (0, 0, 150, 70), (150, 70))
        self.assertEqual(reading["darkness"], (820, 1100))
        reader.readtext.side_effect = lambda _image, **options: numeric_rows if "allowlist" in options else []
        reading, *_ = _calibrate_side_strips(reader, frame, "right", (0, 0, 150, 70), (150, 70))
        self.assertNotIn("darkness", reading)

    def test_gpu_projections_also_exclude_dim_only_rows(self):
        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.bgr_weights_f32 = torch.tensor([0.114, 0.587, 0.299])
        stroke, luminance, white, _, alpha, _ = reader._compute_stroke_and_lum(torch.from_numpy(_sample()).float())
        for projection in (stroke, luminance, white, alpha):
            self.assertGreater(torch.count_nonzero(projection[:27]).item(), 0)
            self.assertEqual(torch.count_nonzero(projection[30:]).item(), 0)

    def test_direct_number_batch_uses_easyocr_confidence_and_allowlist(self):
        class Recognizer(torch.nn.Module):
            def forward(self, images, unused_text):
                scores = torch.zeros((len(images), 5, 5), device=images.device)
                scores[:, range(5), (1, 1, 3, 2, 0)] = 2.0
                scores[:, :, 4] = 6.0
                return scores

        ocr = SimpleNamespace(recognizer=Recognizer(),
                              converter=SimpleNamespace(character=("", "0", "7", "/", "A")))
        reader = _GpuCrnnReader(ocr, torch.device("cpu"))
        with torch.inference_mode():
            reads = reader.recognize_number_images((np.zeros((12, 36), np.uint8), np.zeros((20, 50), np.uint8)))
        reader.release()

        self.assertEqual([text for text, _ in reads], ["0/7", "0/7"])
        probability = math.exp(2) / (math.exp(2) + 3)
        for _, confidence in reads:
            self.assertAlmostEqual(confidence, probability ** 4, places=6)


def _render_native_poe_strip(text, bg_bgr, *, right_margin=8, y_pad=2, core_val=252.0, outline_val=6.0):
    """Composite crisp native PoE 2 resource glyphs + 1px black outline over an arbitrary BGR background."""
    h, w = bg_bgr.shape[:2]
    core = np.zeros((h, w), dtype=np.float32)
    total_w = sum(int(round(_RESOURCE_GLYPH_ADVANCE_1080P[ch])) for ch in text[:-1])
    last_rows = _RESOURCE_GLYPH_STRINGS[text[-1]][1].split()
    total_w += len(last_rows[0])
    x = max(2, w - right_margin - total_w)
    for ch in text:
        y0, encoded = _RESOURCE_GLYPH_STRINGS[ch]
        rows = encoded.split()
        gw = len(rows[0])
        for ri, row in enumerate(rows):
            yy = y_pad + y0 + ri
            if 0 <= yy < h:
                for ci, val in enumerate(row):
                    xx = x + ci
                    if 0 <= xx < w:
                        v = (ord(val) - 48) / 9.0
                        if v > core[yy, xx]:
                            core[yy, xx] = v
        x += int(round(_RESOURCE_GLYPH_ADVANCE_1080P[ch]))
    outline = cv2.dilate((core > 0.16).astype(np.uint8) * 255, np.ones((3, 3), np.uint8)).astype(np.float32) / 255.0
    bg = bg_bgr.astype(np.float32)
    out = bg * (1.0 - outline[:, :, None]) + outline_val * outline[:, :, None]
    out = out * (1.0 - core[:, :, None]) + core_val * core[:, :, None]
    return np.clip(out, 0, 255).astype(np.uint8)


class NativeResourceReaderTests(unittest.TestCase):
    def test_labeled_zero_resource_keeps_room_for_a_wider_positive_reading(self):
        bg = np.full((26, 100, 3), 23, dtype=np.uint8)
        zero = _render_native_poe_strip("0/0", bg)
        positive = _render_native_poe_strip("521/675", bg)
        for name in STAT_NAMES:
            with self.subTest(name=name):
                label = _HudLabel(name, 13, 20, 12, (67, 4, 92, 21))
                pair, (top, bottom, left, right), _ = _read_labeled_resource(None, zero, label, [label], 100, 5)
                self.assertEqual(pair, (0, 0))
                pair, *_ = _read_native_resource_pair(positive[top:bottom, left:right], prev_max=0)
                self.assertEqual(pair, (521, 675))

    def test_native_reader_handles_bright_colors_pure_white_and_overlapping_text(self):
        h, w = 26, 128
        scenarios = {
            "dark": np.full((h, w, 3), 18, dtype=np.uint8),
            "bright_red": np.full((h, w, 3), (10, 15, 255), dtype=np.uint8),
            "bright_cyan": np.full((h, w, 3), (255, 250, 10), dtype=np.uint8),
            "bright_yellow": np.full((h, w, 3), (10, 250, 255), dtype=np.uint8),
            "bright_magenta": np.full((h, w, 3), (255, 20, 255), dtype=np.uint8),
            "bright_green": np.full((h, w, 3), (20, 255, 20), dtype=np.uint8),
            "pure_white": np.full((h, w, 3), 255, dtype=np.uint8),
        }
        half_white = np.full((h, w, 3), 20, dtype=np.uint8)
        half_white[:, w // 2 :] = 252
        scenarios["half_white"] = half_white

        bright_text = np.full((h, w, 3), 24, dtype=np.uint8)
        cv2.putText(bright_text, "CHAT 8888/99", (2, h - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (246, 246, 246), 1, cv2.LINE_AA)
        scenarios["bright_text_behind"] = bright_text

        gold_loot = np.full((h, w, 3), (15, 25, 35), dtype=np.uint8)
        cv2.rectangle(gold_loot, (2, 2), (w - 2, h - 2), (40, 190, 240), 1)
        cv2.putText(gold_loot, "VAAL ORB 99", (4, h - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (60, 235, 255), 1, cv2.LINE_AA)
        scenarios["gold_loot_behind"] = gold_loot

        white_box = np.full((h, w, 3), 28, dtype=np.uint8)
        cv2.rectangle(white_box, (0, 1), (w - 1, h - 2), (250, 250, 250), 2)
        cv2.putText(white_box, "WAYPOINT", (4, h - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (240, 240, 240), 1, cv2.LINE_AA)
        scenarios["white_loot_box"] = white_box

        left_stray = np.full((h, w, 3), 22, dtype=np.uint8)
        cv2.putText(left_stray, "95", (2, h - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (250, 250, 250), 1, cv2.LINE_AA)
        scenarios["left_stray"] = left_stray

        for text, expected in (("675/675", (675, 675)), ("1,663/1,663", (1663, 1663)), ("3,108/3,108", (3108, 3108)), ("0/44", (0, 44))):
            for bg_name, bg in scenarios.items():
                strip = _render_native_poe_strip(text, bg)
                pair, avg_s, min_s, mrg, gbox, hint = _read_native_resource_pair(strip, scale=1.0, prev_max=expected[1])
                self.assertEqual(pair, expected, msg=f"Failed {text} on {bg_name} (got {pair})")
                self.assertIsNotNone(gbox)
                self.assertIsNotNone(hint)
                # Hinted fast-path must agree exactly.
                h_pair, *_ = _read_native_resource_pair(strip, scale=1.0, prev_max=expected[1], hint=hint)
                self.assertEqual(h_pair, expected, msg=f"Hinted failed {text} on {bg_name}")

    def test_native_reader_scales_to_1440p_and_4k_and_rejects_dim_scenery(self):
        bg_white = np.full((26, 110, 3), 255, dtype=np.uint8)
        strip_1080 = _render_native_poe_strip("521/675", bg_white)
        for scale in (1440 / 1080, 2.0):
            nh, nw = int(round(strip_1080.shape[0] * scale)), int(round(strip_1080.shape[1] * scale))
            scaled = cv2.resize(strip_1080, (nw, nh), interpolation=cv2.INTER_CUBIC)
            pair, *_ = _read_native_resource_pair(scaled, scale=scale, prev_max=675)
            self.assertEqual(pair, (521, 675), msg=f"Failed at scale={scale}")

        dim_strip = _render_native_poe_strip("675/675", np.full((26, 110, 3), 20, dtype=np.uint8), core_val=212.0)
        pair, *_ = _read_native_resource_pair(dim_strip, scale=1.0, prev_max=675)
        self.assertIsNone(pair)

    def test_white_background_enclosure_cleans_cpu_gpu_and_isolated_views(self):
        white_bg = np.full((26, 110, 3), 255, dtype=np.uint8)
        strip = _render_native_poe_strip("675/675", white_bg)
        # Open pure-white left margin (x < 20) must be suppressed while digit strokes (x >= 35) survive.
        fg_rgb, _, _ = _compute_overlay_foreground_np(strip[:, :, ::-1])
        self.assertEqual(int(np.count_nonzero(fg_rgb[:, :20])), 0)
        self.assertGreater(int(np.count_nonzero(fg_rgb[:, 35:])), 40)

        isolated = _isolated_resource_image(strip, projection="neutral")
        self.assertIsNotNone(isolated)
        self.assertLess(isolated.shape[1], strip.shape[1] - 15)

        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.device = torch.device("cpu")
        reader.bgr_weights_f32 = torch.tensor([0.114, 0.587, 0.299])
        stroke, _, _, _, _, _ = reader._compute_stroke_and_lum(torch.from_numpy(strip).float())
        self.assertLess(float(stroke[:, :20].max().item()), 1.0)
        self.assertGreater(float(stroke[:, 35:].max().item()), 50.0)

        # Batched active-x bounds must match single-strip bounds exactly.
        reader._sync_event = None
        b_single = reader._gpu_active_x_bounds(stroke, strip.shape[0], strip.shape[1])
        b_batch = reader._gpu_active_x_bounds_batch([stroke], [(strip.shape[0], strip.shape[1])])
        self.assertEqual(b_batch, [b_single])


class RightStackShiftTests(unittest.TestCase):
    @staticmethod
    def _build_scene(left_rows, right_rows, *, width=1920, height=1080):
        from vaal_capture_backend import _clamp_box, scaled_box
        from vaal_config import SEARCH

        frame = np.full((height, width, 4), 22, dtype=np.uint8)
        frame[:, :, 3] = 255
        lz = _clamp_box(scaled_box(SEARCH["left"], 1.0, 1.0), width, height)
        rz = _clamp_box(scaled_box(SEARCH["right"], 1.0, 1.0), width, height)
        for zone, rows in ((lz, left_rows), (rz, right_rows)):
            zx0, zy0, zx1, _ = zone
            for label_text, value_text, top in rows:
                strip = _render_native_poe_strip(value_text, np.full((24, 100, 3), 22, dtype=np.uint8))
                frame[zy0 + top:zy0 + top + 24, zx0 + 70:zx0 + 170, :3] = strip
                cv2.putText(
                    frame, label_text, (zx0 + 6, zy0 + top + 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.52, (245, 245, 245, 255), 1, cv2.LINE_AA,
                )
        return frame

    def test_right_stack_shift_recalibrates_immediately_without_publishing_swapped_values(self):
        from contextlib import nullcontext
        from copy import deepcopy
        from threading import Event
        from vaal_capture import CaptureWorker
        from vaal_config import DEFAULT_SETTINGS
        from vaal_resources import SpatialAnchorMemory, Stat

        left_rows = (("Life", "2500/2500", 28), ("Shield", "0/0", 52))
        frame_2row = self._build_scene(left_rows, (("Mana", "618/618", 29), ("Spirit", "40/100", 53)))
        frame_3row = self._build_scene(
            left_rows, (("Mana", "553/618", 5), ("Spirit", "40/100", 29), ("Rage", "1/55", 53)),
        )
        frame_2row_mana_up = self._build_scene(left_rows, (("Mana", "668/668", 29), ("Spirit", "40/100", 53)))
        # Sequence: 2-row -> 3-row (Rage appears) -> 2-row (Rage disappears) -> genuine Mana max increase
        sequence = (
            [("2row", frame_2row)] * 4
            + [("3row", frame_3row)] * 4
            + [("2row", frame_2row)] * 4
            + [("2row_up", frame_2row_mana_up)] * 4
        )

        worker = CaptureWorker()
        worker.settings = deepcopy(DEFAULT_SETTINGS)
        worker.settings.update(poll_delay=0.04, show_charms=False, show_flasks=False)
        worker.settings["skills"]["enabled"] = False
        for group in ("buffs", "debuffs"):
            worker.settings[group]["enabled"] = False
        worker.settings["bar_visibility"] = dict.fromkeys(STAT_NAMES, True)
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.calibration_requested = Event()
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.root = SimpleNamespace(after=lambda *a, **k: None)
        worker._schedule_save = lambda: None
        worker._bump_stats_version = lambda: None
        worker._reset_resource_readings = lambda: [stat.reset() for stat in worker.stats.values()]
        monitor = dict(width=1920, height=1080, left=0, top=0)
        worker._selected_monitor = Mock(return_value=monitor)

        clock = SimpleNamespace(now=100.0, idx=0, live=False)
        history = []

        def current_scene():
            return sequence[min(clock.idx, len(sequence) - 1)]

        def grab_region(region):
            x0, y0, x1, y1 = region
            return current_scene()[1][y0:y1, x0:x1].copy()

        def grab_mss(shot):
            x, y = shot["left"], shot["top"]
            return current_scene()[1][y:y + shot["height"], x:x + shot["width"]].copy()

        def record(msg):
            if msg == ("status", "running"):
                clock.live = True

        def stopped():
            return clock.idx >= len(sequence) - 1

        def wait(delay):
            if clock.live:
                tag = current_scene()[0]
                history.append((
                    clock.idx, tag,
                    {n: (worker.stats[n].cur, worker.stats[n].max) for n in ("mana", "spirit", "rage")},
                ))
                clock.idx += 1
            clock.now += max(0.04, delay)
            return stopped()

        label_calls = []

        def fake_labels(_ocr, rgb):
            tag = current_scene()[0]
            label_calls.append((clock.idx, tag))
            # Left zone width < right zone width, or detect by height/contents
            if rgb.shape[1] <= 185:
                return [_HudLabel("life", 40.0, 20.0, 62.0), _HudLabel("shield", 64.0, 20.0, 62.0)]
            if tag == "3row":
                return [
                    _HudLabel("mana", 17.0, 20.0, 62.0, (70.0, 5.0, 170.0, 29.0)),
                    _HudLabel("spirit", 41.0, 20.0, 62.0, (70.0, 29.0, 170.0, 53.0)),
                    _HudLabel("rage", 65.0, 20.0, 62.0, (70.0, 53.0, 170.0, 77.0)),
                ]
            return [
                _HudLabel("mana", 41.0, 20.0, 62.0, (70.0, 29.0, 170.0, 53.0)),
                _HudLabel("spirit", 65.0, 20.0, 62.0, (70.0, 53.0, 170.0, 77.0)),
            ]

        worker.messages = SimpleNamespace(put=record)
        stop_event = SimpleNamespace(is_set=stopped, wait=wait)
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
            time=SimpleNamespace(monotonic=lambda: clock.now),
            is_poe2_in_foreground=lambda: True,
            _open_mss=lambda: nullcontext(capture),
            _create_dxcam_for_monitor=Mock(return_value=camera),
            _open_ocr_reader=Mock(),
            _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
            _read_hud_labels=fake_labels,
            _calibrate_side_strips=lambda *_a, **_k: ({}, {}, {}, {}),
            GameScreenDetector=Mock(return_value=screens),
            ClientAreaLog=Mock(return_value=log),
        ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                patch("vaal_capture.torch.set_num_threads"), \
                patch("vaal_capture.torch.set_num_interop_threads"):
            worker._worker_loop(stop_event)

        # Mana must NEVER adopt Spirit's max (100), and Spirit must NEVER adopt Mana's (618) or Rage's (55).
        for idx, tag, state in history:
            self.assertNotEqual(state["mana"][1], 100, f"Swapped mana at idx={idx} ({tag}): {state}")
            self.assertEqual(state["spirit"], (40, 100), f"Swapped spirit at idx={idx} ({tag}): {state}")
            if tag == "3row":
                self.assertEqual(state["mana"], (553, 618), f"Wrong 3-row mana at idx={idx}: {state}")
                self.assertEqual(state["rage"], (1, 55), f"Missing/wrong rage at idx={idx}: {state}")
            elif tag == "2row":
                self.assertEqual(state["mana"], (618, 618), f"Wrong 2-row mana at idx={idx}: {state}")
                self.assertEqual(state["rage"], (None, None), f"Stale rage at idx={idx}: {state}")

        # Genuine Mana max increase (618 -> 668 without row shift) must still be accepted
        # and must not re-run label OCR because label ink did not move.
        self.assertEqual(history[-1][2]["mana"], (668, 668))
        self.assertFalse(any(tag == "2row_up" for _, tag in label_calls), label_calls)

    def test_extrapolated_mana_and_bright_projection_ignore_quest_text_and_underline(self):
        zone = np.full((96, 190, 3), 22, dtype=np.uint8)
        # Quest objective text & underline at PoE2 quest gray (~194) directly behind Mana 675/675.
        cv2.putText(zone, "Defeat Great Beast", (2, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (194, 194, 194), 1, cv2.LINE_AA)
        cv2.line(zone, (88, 28), (184, 28), (194, 194, 194), 1)
        zone[8:32, 85:185] = _render_native_poe_strip("675/675", zone[8:32, 85:185])
        zone[32:56, 85:185] = _render_native_poe_strip("7/100", zone[32:56, 85:185])
        zone[56:80, 85:185] = _render_native_poe_strip("20/30", zone[56:80, 85:185])

        bright = _isolated_resource_image(zone[8:32, 70:188], projection="bright")
        self.assertIsNotNone(bright)
        # Quest underline & "Defeat" text on the left must be excluded from the bright crop.
        self.assertLess(bright.shape[1], 80)

        # Only Spirit and Rage labels are readable (Mana label is hidden by quest text).
        labels = [
            _HudLabel("spirit", 44.0, 20.0, 62.0, (130.0, 32.0, 177.0, 56.0)),
            _HudLabel("rage", 68.0, 20.0, 62.0, (125.0, 56.0, 177.0, 80.0)),
        ]
        strips = {"spirit": (32, 56, 110, 180), "rage": (56, 80, 110, 180)}
        glyph_boxes = {"spirit": (130.0, 34.0, 177.0, 52.0), "rage": (125.0, 58.0, 177.0, 76.0)}
        pair, strip, gbox = _read_extrapolated_mana(
            None, zone, strips, glyph_boxes, labels, (0, 0), scale=1.0, prev_max=675,
        )
        self.assertEqual(pair, (675, 675))
        self.assertIsNotNone(strip)
        self.assertLessEqual(strip[1], 34)
        self.assertIsNotNone(gbox)

    def test_missing_mana_auto_recovers_after_quest_clears_without_manual_recalibration(self):
        from contextlib import nullcontext
        from copy import deepcopy
        from threading import Event
        from vaal_capture import CaptureWorker
        from vaal_config import DEFAULT_SETTINGS
        from vaal_resources import SpatialAnchorMemory, Stat

        left_rows = (("Life", "1663/1663", 28), ("Shield", "3108/3108", 52))
        frame_no_mana = self._build_scene(left_rows, (("Spirit", "7/100", 29), ("Rage", "20/30", 53)))
        frame_with_mana = self._build_scene(
            left_rows, (("Mana", "675/675", 5), ("Spirit", "7/100", 29), ("Rage", "20/30", 53)),
        )
        sequence = [("no_mana", frame_no_mana)] * 3 + [("with_mana", frame_with_mana)] * 5

        worker = CaptureWorker()
        worker.settings = deepcopy(DEFAULT_SETTINGS)
        worker.settings.update(poll_delay=0.04, show_charms=False, show_flasks=False)
        worker.settings["skills"]["enabled"] = False
        for group in ("buffs", "debuffs"):
            worker.settings[group]["enabled"] = False
        worker.settings["bar_visibility"] = dict.fromkeys(STAT_NAMES, True)
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.calibration_requested = Event()
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.root = SimpleNamespace(after=lambda *a, **k: None)
        worker._schedule_save = lambda: None
        worker._bump_stats_version = lambda: None
        worker._reset_resource_readings = lambda: [stat.reset() for stat in worker.stats.values()]
        monitor = dict(width=1920, height=1080, left=0, top=0)
        worker._selected_monitor = Mock(return_value=monitor)

        clock = SimpleNamespace(now=100.0, idx=0, live=False)

        def current_scene():
            return sequence[min(clock.idx, len(sequence) - 1)]

        def grab_region(region):
            x0, y0, x1, y1 = region
            return current_scene()[1][y0:y1, x0:x1].copy()

        def grab_mss(shot):
            x, y = shot["left"], shot["top"]
            return current_scene()[1][y:y + shot["height"], x:x + shot["width"]].copy()

        def record(msg):
            if msg == ("status", "running"):
                clock.live = True

        def stopped():
            return clock.idx >= len(sequence) - 1

        def wait(delay):
            if clock.live:
                clock.idx += 1
            # Advance clock past the 2s missing-row check cadence once Mana appears.
            clock.now += 2.5 if clock.idx >= 3 else max(0.04, delay)
            return stopped()

        def fake_labels(_ocr, rgb):
            tag = current_scene()[0]
            if rgb.shape[1] <= 185:
                return [_HudLabel("life", 40.0, 20.0, 62.0), _HudLabel("shield", 64.0, 20.0, 62.0)]
            if tag == "no_mana":
                return [
                    _HudLabel("spirit", 41.0, 20.0, 62.0, (70.0, 29.0, 170.0, 53.0)),
                    _HudLabel("rage", 65.0, 20.0, 62.0, (70.0, 53.0, 170.0, 77.0)),
                ]
            return [
                _HudLabel("mana", 17.0, 20.0, 62.0, (70.0, 5.0, 170.0, 29.0)),
                _HudLabel("spirit", 41.0, 20.0, 62.0, (70.0, 29.0, 170.0, 53.0)),
                _HudLabel("rage", 65.0, 20.0, 62.0, (70.0, 53.0, 170.0, 77.0)),
            ]

        worker.messages = SimpleNamespace(put=record)
        stop_event = SimpleNamespace(is_set=stopped, wait=wait)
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
            time=SimpleNamespace(monotonic=lambda: clock.now),
            is_poe2_in_foreground=lambda: True,
            _open_mss=lambda: nullcontext(capture),
            _create_dxcam_for_monitor=Mock(return_value=camera),
            _open_ocr_reader=Mock(),
            _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
            _read_hud_labels=fake_labels,
            _calibrate_side_strips=lambda *_a, **_k: ({}, {}, {}, {}),
            GameScreenDetector=Mock(return_value=screens),
            ClientAreaLog=Mock(return_value=log),
        ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                patch("vaal_capture.torch.set_num_threads"), \
                patch("vaal_capture.torch.set_num_interop_threads"):
            worker._worker_loop(stop_event)

        self.assertEqual((worker.stats["mana"].cur, worker.stats["mana"].max), (675, 675))
        self.assertEqual((worker.stats["spirit"].cur, worker.stats["spirit"].max), (7, 100))
        self.assertEqual((worker.stats["rage"].cur, worker.stats["rage"].max), (20, 30))

    def test_absent_darkness_row_does_not_trigger_periodic_right_label_craft_stalls(self):
        from contextlib import nullcontext
        from copy import deepcopy
        from threading import Event
        from vaal_capture import CaptureWorker
        from vaal_config import DEFAULT_SETTINGS
        from vaal_resources import SpatialAnchorMemory, Stat

        left_rows = (("Life", "2520/2520", 28), ("Shield", "252/252", 52))
        right_rows = (("Mana", "0/0", 5), ("Spirit", "35/130", 29), ("Rage", "8/44", 53))
        base = self._build_scene(left_rows, right_rows)

        # Simulate glowing brazier/VFX flickering in the right-side background below Rage every frame.
        frames = []
        for idx in range(12):
            fr = base.copy()
            # Flicker bright orange/warm pixels in empty space below calibrated rows (darkness area)
            # AND simulate the bright white metallic top rim of the Mana globe at y=97..131, x=0..57.
            fr[784 + 90:784 + 125, 1730 + (idx % 4) * 10:1770 + (idx % 4) * 10, :3] = (20, 120, 240)
            cv2.ellipse(fr, (1725 + 30, 784 + 118), (28, 12), 0, 180, 360, (245, 245, 248), 2)
            frames.append(fr)

        worker = CaptureWorker()
        worker.settings = deepcopy(DEFAULT_SETTINGS)
        worker.settings.update(poll_delay=0.04, show_charms=False, show_flasks=False)
        worker.settings["skills"]["enabled"] = False
        for group in ("buffs", "debuffs"):
            worker.settings[group]["enabled"] = False
        # Default bar_visibility includes darkness=True even when the character has no Darkness row.
        worker.settings["bar_visibility"] = dict.fromkeys(STAT_NAMES, True)
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.calibration_requested = Event()
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.root = SimpleNamespace(after=lambda *a, **k: None)
        worker._schedule_save = lambda: None
        worker._bump_stats_version = lambda: None
        worker._reset_resource_readings = lambda: [stat.reset() for stat in worker.stats.values()]
        monitor = dict(width=1920, height=1080, left=0, top=0)
        worker._selected_monitor = Mock(return_value=monitor)

        clock = SimpleNamespace(now=100.0, idx=0, live=False)
        right_label_calls = 0

        def current_frame():
            return frames[min(clock.idx, len(frames) - 1)]

        def grab_region(region):
            x0, y0, x1, y1 = region
            return current_frame()[y0:y1, x0:x1].copy()

        def grab_mss(shot):
            x, y = shot["left"], shot["top"]
            return current_frame()[y:y + shot["height"], x:x + shot["width"]].copy()

        def record(msg):
            if msg == ("status", "running"):
                clock.live = True

        def stopped():
            return clock.idx >= len(frames) - 1

        def wait(delay):
            if clock.live:
                clock.idx += 1
            # Advance 2.5s per frame to cross many 2.0s right-side check intervals.
            clock.now += 2.5
            return stopped()

        def fake_labels(_ocr, rgb):
            nonlocal right_label_calls
            if rgb.shape[1] <= 185:
                return [_HudLabel("life", 40.0, 20.0, 62.0), _HudLabel("shield", 64.0, 20.0, 62.0)]
            right_label_calls += 1
            return [
                _HudLabel("mana", 17.0, 20.0, 62.0, (70.0, 5.0, 170.0, 29.0)),
                _HudLabel("spirit", 41.0, 20.0, 62.0, (70.0, 29.0, 170.0, 53.0)),
                _HudLabel("rage", 65.0, 20.0, 62.0, (70.0, 53.0, 170.0, 77.0)),
            ]

        worker.messages = SimpleNamespace(put=record)
        stop_event = SimpleNamespace(is_set=stopped, wait=wait)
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
            time=SimpleNamespace(monotonic=lambda: clock.now),
            is_poe2_in_foreground=lambda: True,
            _open_mss=lambda: nullcontext(capture),
            _create_dxcam_for_monitor=Mock(return_value=camera),
            _open_ocr_reader=Mock(),
            _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
            _read_hud_labels=fake_labels,
            _calibrate_side_strips=lambda *_a, **_k: ({}, {}, {}, {}),
            GameScreenDetector=Mock(return_value=screens),
            ClientAreaLog=Mock(return_value=log),
        ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                patch("vaal_capture.torch.set_num_threads"), \
                patch("vaal_capture.torch.set_num_interop_threads"):
            worker._worker_loop(stop_event)

        # Only initial right-side calibration should run CRAFT; none of the 11 subsequent 2.5s ticks should.
        self.assertEqual(right_label_calls, 1)

    def test_gpu_bright_fallback_high_white_projection_strips_quest_gray_text(self):
        crop = np.full((26, 130, 3), 22, dtype=np.uint8)
        cv2.putText(crop, "Defeat Beast", (2, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (194, 194, 194), 1, cv2.LINE_AA)
        cv2.line(crop, (30, 22), (124, 22), (194, 194, 194), 1)
        crop = _render_native_poe_strip("675/675", crop)

        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.enabled = True
        reader.use_cuda = False
        reader.device = torch.device("cpu")
        reader.img_h = 64
        reader.max_batch = 8
        reader.max_w = 256
        reader._flat_buf = torch.empty(8 * 64 * 256, dtype=torch.float32)
        reader._dim_cache = {}
        reader._corridor_cache = {}
        reader.bgr_weights_f32 = torch.tensor([0.114, 0.587, 0.299])
        reader._sync_event = None
        captured = {}

        def fake_run(buf, batch_size):
            captured["buf"] = buf.clone()
            return [("675/675", 0.99)] * batch_size

        reader._run_and_decode = fake_run
        gpu_strips = torch.from_numpy(crop).unsqueeze(0)
        reader.recognize_bright_fallback_batch(gpu_strips, [0], [(26, 130)])
        p2_proj = captured["buf"][2, 0]
        # Left quest text ("Defeat") must be flattened to background (-1.0) in the high-white projection.
        self.assertLess(float(p2_proj[:, :12].max().item()), -0.95)
        self.assertGreater(float(p2_proj.max().item()), 0.80)

    def test_startup_reinforcement_verifies_temporarily_obscured_resources_before_running(self):
        from copy import deepcopy
        from contextlib import nullcontext
        from threading import Event
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from vaal_capture import CaptureWorker
        from vaal_config import DEFAULT_SETTINGS
        from vaal_resources import SpatialAnchorMemory, Stat

        blank = np.full((1080, 1920, 4), 20, dtype=np.uint8)
        blank[:, :, 3] = 255
        full = self._build_scene(
            (("Life", "2520/2520", 28), ("Shield", "252/252", 52)),
            (("Mana", "675/675", 20), ("Spirit", "35/130", 44)),
        )
        # First 2 captures are blank (e.g. fade / transition on Start Overlay), frame 2+ show full HUD.
        grabs = {"n": 0}

        def grab_mss(shot):
            grabs["n"] += 1
            src = blank if grabs["n"] <= 2 else full
            x, y = shot["left"], shot["top"]
            return src[y:y + shot["height"], x:x + shot["width"]].copy()

        worker = CaptureWorker()
        worker.settings = deepcopy(DEFAULT_SETTINGS)
        worker.settings.update(poll_delay=0.04, show_charms=False, show_flasks=False)
        worker.settings["skills"]["enabled"] = False
        for group in ("buffs", "debuffs"):
            worker.settings[group]["enabled"] = False
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.calibration_requested = Event()
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.root = SimpleNamespace(after=lambda *a, **k: None)
        worker._schedule_save = lambda: None
        worker._bump_stats_version = lambda: None
        worker._reset_resource_readings = lambda: [stat.reset() for stat in worker.stats.values()]
        monitor = dict(width=1920, height=1080, left=0, top=0)
        worker._selected_monitor = Mock(return_value=monitor)

        captured_at_running = {}
        stop_event = SimpleNamespace(is_set=lambda: False, wait=lambda _d: False)

        def record(msg):
            if msg == ("status", "running"):
                captured_at_running["life"] = (worker.stats["life"].cur, worker.stats["life"].max)
                captured_at_running["mana"] = (worker.stats["mana"].cur, worker.stats["mana"].max)
                stop_event.is_set = lambda: True

        def fake_labels(_ocr, rgb):
            if int(rgb.max()) < 100:
                return []
            if rgb.shape[1] <= 185:
                return [
                    _HudLabel("life", 40.0, 20.0, 62.0, (70.0, 28.0, 170.0, 52.0)),
                    _HudLabel("shield", 64.0, 20.0, 62.0, (70.0, 52.0, 170.0, 76.0)),
                ]
            return [
                _HudLabel("mana", 32.0, 20.0, 62.0, (70.0, 20.0, 170.0, 44.0)),
                _HudLabel("spirit", 56.0, 20.0, 62.0, (70.0, 44.0, 170.0, 68.0)),
            ]

        worker.messages = SimpleNamespace(put=record)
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
            _create_dxcam_for_monitor=Mock(return_value=None),
            _open_ocr_reader=Mock(),
            _GpuCrnnReader=Mock(return_value=Mock(enabled=False)),
            _read_hud_labels=fake_labels,
            _calibrate_side_strips=lambda *_a, **_k: ({}, {}, {}, {}),
            _STARTUP_RES_RETRY_DELAY=0.0,
            GameScreenDetector=Mock(return_value=screens),
            ClientAreaLog=Mock(return_value=log),
        ), patch("vaal_capture.torch.cuda.is_available", return_value=False), \
                patch("vaal_capture.torch.set_num_threads"), \
                patch("vaal_capture.torch.set_num_interop_threads"):
            worker._worker_loop(stop_event)

        # Before reaching "running", startup reinforcement retried until BOTH Life and Mana were captured.
        self.assertEqual(captured_at_running.get("life"), (2520, 2520))
        self.assertEqual(captured_at_running.get("mana"), (675, 675))



