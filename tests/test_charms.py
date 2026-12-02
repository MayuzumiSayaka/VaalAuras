from copy import deepcopy
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from vaal_charms import CharmDetector, charm_capture_box, sample_charms
from vaal_config import DEFAULT_SETTINGS
from vaal_debuff_detection import _HUD_DIGITS
from vaal_hud_layout import _charm_slots, _editable_layout, _set_effect_geometry
from vaal_layout_presets import apply_layout, layout_snapshot


def _paint_charm(frame, slot, view):
    x = 6 + slot * 50
    with Image.open(view.artwork) as source:
        artwork = np.asarray(source.convert("RGBA").resize((42, 42), Image.Resampling.LANCZOS))
    alpha = artwork[:, :, 3:] / 255.0
    brightness = 0.5 if view.charges[0] == 0 else 1.0
    frame[9:51, x:x + 42] = artwork[:, :, 2::-1] * alpha * brightness + 33 * (1 - alpha)

    label = np.full((18, 22), 30, dtype=np.uint8)
    cv2.line(label, (14, 3), (11, 15), 240, 1, cv2.LINE_AA)
    for digit, right in zip(view.charges, (10, 21)):
        source = np.array([list(row) for row in _HUD_DIGITS[digit].split()], dtype=np.uint8) * 25
        height, width = source.shape
        glyph = cv2.resize(source, (round(width * 10 / height), 10))
        target = label[4:14, right - glyph.shape[1]:right]
        np.maximum(target, glyph, out=target)
    frame[34:52, x + 19:x + 41] = label[:, :, None]


class CharmTests(unittest.TestCase):
    def test_equipped_depleted_and_empty_slots(self):
        frame = np.full((55, 156, 3), 33, dtype=np.uint8)
        views = sample_charms()
        for slot, view in enumerate(views):
            _paint_charm(frame, slot, view)
        detector = CharmDetector(None)
        self.assertEqual(detector.detect(frame), views)
        with patch("vaal_charms._match_artwork") as match, patch("vaal_charms.recognize_badges") as ocr:
            self.assertEqual(detector.detect(frame), views)
            match.assert_not_called()
            ocr.assert_not_called()

        # The third slot can go from depleted to ready and be unequipped.
        ready = views[2]._replace(charges=(1, 1))
        _paint_charm(frame, 2, ready)
        self.assertEqual(detector.detect(frame), (*views[:2], ready))
        frame[:, 103:] = 33
        self.assertEqual(detector.detect(frame), (*views[:2], None))

    def test_charm_row_follows_life_and_clears_docked_bars(self):
        bars = {"life": (100, 220, 200, 20), "shield": (100, 242, 200, 12)}
        self.assertEqual(tuple(_charm_slots({}, bars).values()),
                         ((100, 257, 38, 38), (139, 257, 38, 38), (178, 257, 38, 38)))
        self.assertFalse(_charm_slots({"show_charms": False}, bars))

    def test_custom_charm_layout_reflows_from_first_slot_and_survives_preset(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["charms"]["positions"] = {"1": {"x": 20, "y": 90}, "3": {"x": -80, "y": 140}}
        settings["layout_anchors"] = {
            "charm_2": {"primary": {"target": "screen", "edge": "center", "x": 10, "y": 25}},
        }
        _set_effect_geometry(settings, "charms", "slot_size", 46)
        _set_effect_geometry(settings, "charms", "gap", 8)

        saved = layout_snapshot(settings)
        applied = deepcopy(DEFAULT_SETTINGS)
        saved["bar_visibility"]["life"] = False
        apply_layout(applied, saved)
        _, _, _, slots, parents = _editable_layout(applied)
        self.assertEqual(slots["charm_1"], (20, 90, 46, 46))
        self.assertEqual(slots["charm_2"], (74, 90, 46, 46))
        self.assertEqual(slots["charm_3"], (128, 90, 46, 46))
        self.assertEqual(parents["charm_3"], "charm_1")

    def test_unanchored_charm_row_clears_a_bar_anchored_below_life(self):
        settings = deepcopy(DEFAULT_SETTINGS)
        settings["layout_anchors"].clear()
        settings["layout_anchors"]["shield"] = {
            "primary": {"target": "life", "edge": "below", "x": 0, "y": 2},
        }
        bars, _, _, slots, _ = _editable_layout(settings)
        _, y, _, h = bars["shield"]
        self.assertEqual(slots["charm_1"][1], y + h + 3)

    def test_native_strip_scales_from_bottom_left_hud(self):
        self.assertEqual(charm_capture_box(1080), (338, 1012, 494, 1067))
        self.assertEqual(charm_capture_box(2160), (676, 2024, 988, 2134))
