import unittest
from unittest.mock import patch

import cv2
import numpy as np

from vaal_config import ABILITIES_PATH, BUNDLED_ICON_DIRS, REFERENCE_SIZE
from vaal_skills import _SkillCatalog


class SkillIconRecognitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS)

    def _offset_slot(self, name, brightness=1.0):
        icon = cv2.resize(cv2.imread(self.catalog.icon_path(name)), (42, 42), interpolation=cv2.INTER_AREA)
        icon = (icon * brightness).astype(np.uint8)
        cv2.rectangle(icon, (15, 34), (29, 41), (16, 17, 20), -1)
        frame = np.full((64, 64, 3), 21, dtype=np.uint8)
        frame[10:52, 10:52] = icon
        return frame, (15, 13, 57, 55)

    def test_freezing_mark_can_be_detected_on_rmb_when_it_is_already_bound_to_f(self):
        for name in ("Freezing Mark", "Hollow Resonance"):
            with self.subTest(name=name):
                frame, region = self._offset_slot(name)
                self.assertEqual(self.catalog.recognize_hud(
                    frame, {"RMB": region}, (0, 0), REFERENCE_SIZE, {"F": "Freezing Mark"},
                ), {"RMB": name})

    def test_roster_distinguishes_empty_slots_from_unreadable_artwork(self):
        frame = np.full((44, 132, 3), 21, dtype=np.uint8)
        frame[12:32, 55:66] = 135
        frame[:, 88:] = 135
        regions = {"E": (0, 0, 44, 44), "F": (44, 0, 88, 44), "R": (88, 0, 132, 44), "T": (132, 0, 176, 44)}
        with (patch.object(self.catalog, "recognize", return_value=None),
              patch("vaal_skills._skill_count_glyphs", return_value=None)):
            result = self.catalog.recognize_hud(frame, regions, (0, 0), REFERENCE_SIZE,
                                                {"Q": "Blink"}, include_empty=True)
        self.assertEqual(result, {"E": ""})

    def test_diagonal_alignment_recovers_other_covered_and_dimmed_icons(self):
        for name, brightness in (
            ("Discipline", 1.0), ("Frost Wall", 1.0), ("Tempest Bell", 1.0),
            ("Defiance Banner", 0.56), ("Orb of Storms", 0.56), ("Spear Throw", 0.56),
        ):
            with self.subTest(name=name):
                frame, region = self._offset_slot(name, brightness)
                self.assertEqual(self.catalog.recognize(frame, region), name)

    def test_identical_art_is_ambiguous_even_with_a_count_and_a_known_skill(self):
        names = {"Elemental Surge", "Gemini Surge"}
        image = cv2.imread(self.catalog.icon_path("Elemental Surge"))
        frame = cv2.resize(image, (42, 42), interpolation=cv2.INTER_AREA)
        with patch("vaal_skills._skill_count_glyphs", return_value=object()):
            self.assertIsNone(self.catalog.recognize(frame, (0, 0, 42, 42), names))
