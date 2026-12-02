import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from vaal_config import EFFECT_CATALOGS
from vaal_debuff_detection import BuffDetector, DebuffDetector, _HUD_DIGITS
from vaal_debuff_rules import place_debuffs
from vaal_debuff_tracking import CAPTURED_ICON_SIZE, DebuffObservation, DebuffTracker, fill_unread_debuff_badges


class TemporalChainsCountdownTests(unittest.TestCase):
    def test_badge_controls_both_countdowns_without_retiming_the_curse(self):
        buffs, debuffs = DebuffTracker(), DebuffTracker()
        buff = DebuffObservation("Guard", duration_seconds=10, timer_visible=True)
        ignite = DebuffObservation("Ignited", duration_seconds=10, timer_visible=True, source_slot=1)

        def update_curse(now, *observations):
            debuffs.update(observations, now=now)
            for tracker in (buffs, debuffs):
                tracker.set_countdown_rate(debuffs.temporal_chains_rate(), now)

        def curse(seconds, percent):
            return DebuffObservation("Temporal Chains", duration_seconds=seconds, magnitude_percent=percent)

        buffs.update([buff], now=0)
        update_curse(0, curse(15, 0), ignite)
        self.assertEqual(buffs.current(1)[0].duration_text, "9")
        update_curse(1, curse(14, -30), ignite)
        self.assertEqual(buffs.current(1)[0].duration_text, "9")

        view = buffs.current(2)[0]
        self.assertAlmostEqual(view.remaining_seconds, 8.3)
        self.assertAlmostEqual(view.swipe_fraction, 0.83)
        effects = {effect.name: effect for effect in debuffs.current(2)}
        self.assertAlmostEqual(effects["Ignited"].remaining_seconds, 8.31)
        self.assertEqual(effects["Temporal Chains"].remaining_seconds, 13)

        update_curse(2, curse(13, 0), ignite)
        self.assertAlmostEqual(buffs.current(2)[0].remaining_seconds, 8.3)
        self.assertAlmostEqual(buffs.current(3)[0].remaining_seconds, 7.3)

    def test_repeated_slowed_badge_keeps_the_swipe_from_resetting(self):
        tracker = DebuffTracker()
        buff = DebuffObservation("Guard", duration_seconds=10, timer_visible=True)
        tracker.set_countdown_rate(0.75, 0)
        tracker.update([buff], now=0)
        self.assertEqual(tracker.current(0)[0].duration_text, "10")
        tracker.update([buff], now=1.5)
        view = tracker.current(1.5)[0]
        self.assertEqual(view.duration_text, "10")
        self.assertAlmostEqual(view.swipe_fraction, 0.901)
        tracker.update([], now=2.1)
        tracker.update([DebuffObservation("Guard", timer_visible=True)], now=2.2)
        self.assertAlmostEqual(tracker.current(2.2)[0].swipe_fraction, 0.8485)


class BuffRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detector = BuffDetector(*EFFECT_CATALOGS["buffs"], None)

    def paint_artwork(self, frame, name, box):
        left, top, right, bottom = box
        path = Path(EFFECT_CATALOGS["buffs"][0], name + ".png")
        with Image.open(path) as source:
            art = source.convert("RGBA").resize((right - left, bottom - top), Image.Resampling.BILINEAR)
        background = Image.new("RGB", art.size)
        background.paste(art, mask=art.getchannel("A"))
        frame[top:bottom, left:right] = np.asarray(background)[:, :, ::-1]

    def paint_charge(self, frame, x, y, digit_y):
        cv2.rectangle(frame, (x - 25, y - 25), (x + 25, y + 25), (245, 100, 38), 2)
        self.paint_artwork(frame, "Endurance_Charge", (x - 24, y - 24, x + 25, y + 25))
        digit = np.array([list(row) for row in _HUD_DIGITS[5].split()], dtype=np.uint8) * 28
        frame[digit_y:digit_y + digit.shape[0], x - 4:x + 4] = digit[:, :, None]

    def test_shifted_row_matches_regular_buffs_and_reads_their_badges(self):
        frame = np.zeros((98, 450, 3), dtype=np.uint8)
        for first, y, digit_y in ((44, 34, 64), (69, 34, 64), (137, 44, 73)):
            with self.subTest(first=first, y=y):
                frame.fill(0)
                for x in (first, first + 72):
                    self.paint_charge(frame, x, y, digit_y)
                observations = self.detector.detect(frame, frame.shape[1], 1080)
                self.assertEqual([(buff.name, buff.magnitude_flat) for buff in observations],
                                 [("Endurance Charge", 5), ("Endurance Charge", 5)])

    def test_leading_effect_returns_catalog_artwork_or_captured_icon(self):
        frame = np.zeros((98, 450, 3), dtype=np.uint8)
        cv2.rectangle(frame, (9, 5), (71, 65), (80, 111, 127), 2)
        frame[71:81, 21:60] = (22, 25, 150)
        self.paint_artwork(frame, "Power_Charge", (17, 11, 64, 58))
        self.paint_charge(frame, 137, 44, 73)
        leading, regular = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual((leading.source_slot, leading.name), (-1, "Power Charge"))
        self.assertIsNone(leading.magnitude_flat)
        self.assertEqual((regular.source_slot, regular.magnitude_flat), (0, 5))

        power_charge = next(i for i, (name, _) in enumerate(self.detector._icons) if name == "Power Charge")
        scores = np.full((5, len(self.detector._icons)), 0.62)
        scores[:, power_charge] = 0.80
        with patch.object(self.detector, "_artwork_scores", return_value=scores):
            match = self.detector._leading_buff(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), 1.0)
        self.assertEqual(match[2], "Power Charge")

        scaled = cv2.resize(frame, (300, 65), interpolation=cv2.INTER_AREA)
        self.assertEqual([buff.name for buff in self.detector.detect(scaled, 300, 720)],
                         ["Power Charge", "Endurance Charge"])

        frame[11:58, 17:64] = (155, 38, 117)
        leading, regular = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual(leading.name, "Unidentified buff")
        self.assertEqual(len(leading.icon_rgb), CAPTURED_ICON_SIZE ** 2 * 3)
        self.assertEqual(regular.name, "Endurance Charge")

        frame[69:84, :76] = 0
        (regular,) = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual(regular.name, "Endurance Charge")

    def test_gold_framed_charm_buff_detected_and_brown_scenery_ignored(self):
        frame = np.zeros((98, 450, 3), dtype=np.uint8)
        # Gold-framed Grounding Charm shifted right by the buff separator (x=69, y=35).
        x, y = 69, 35
        cv2.rectangle(frame, (x - 25, y - 25), (x + 25, y + 25), (69, 146, 160), 2)
        self.paint_artwork(frame, "Grounding_Charm", (x - 24, y - 24, x + 25, y + 25))
        # Render crisp 0:04 directly from _HUD_DIGITS to exercise native timer decode.
        zero = np.array([list(row) for row in _HUD_DIGITS[0].split()], dtype=np.uint8) * 28
        four = np.array([list(row) for row in _HUD_DIGITS[4].split()], dtype=np.uint8) * 28
        h_max = max(zero.shape[0], four.shape[0])
        def pad_h(g):
            return np.pad(g, ((0, h_max - g.shape[0]), (0, 0)))
        colon = np.zeros((h_max, 3), dtype=np.uint8)
        colon[3:5, 1:3] = 240
        colon[7:9, 1:3] = 240
        gap = np.zeros((h_max, 2), dtype=np.uint8)
        timer = np.hstack((pad_h(zero), colon, pad_h(zero), gap, pad_h(four)))
        tx = round(x - timer.shape[1] / 2)
        frame[64:64 + timer.shape[0], tx:tx + timer.shape[1]] = timer[:, :, None]

        # Warm brown dungeon scenery farther along the row should never trigger gold rims.
        frame[:, 200:] = (45, 62, 70)
        observations = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual([(b.name, b.duration_seconds) for b in observations], [("Grounding Charm", 4)])

        scaled = cv2.resize(frame, (300, 65), interpolation=cv2.INTER_AREA)
        scaled_obs = self.detector.detect(scaled, 300, 720)
        self.assertEqual([b.name for b in scaled_obs], ["Grounding Charm"])

    def test_blue_slowed_buff_timer_is_read_and_ignores_fire_and_cyan_rims(self):
        frame = np.zeros((98, 450, 3), dtype=np.uint8)
        # Slot 0: Gold-framed Ruby Charm with a Temporal-Chains-slowed blue timer (0:02 in #8888ff).
        x, y = 44, 35
        cv2.rectangle(frame, (x - 25, y - 25), (x + 25, y + 25), (69, 146, 160), 2)
        self.paint_artwork(frame, "Ruby_Charm", (x - 24, y - 24, x + 25, y + 25))
        zero = np.array([list(row) for row in _HUD_DIGITS[0].split()], dtype=np.uint8) * 28
        two = np.array([list(row) for row in _HUD_DIGITS[2].split()], dtype=np.uint8) * 28
        h_max = max(zero.shape[0], two.shape[0])

        def pad_h(glyph):
            return np.pad(glyph, ((0, h_max - glyph.shape[0]), (0, 0)))

        colon = np.zeros((h_max, 3), dtype=np.uint8)
        colon[3:5, 1:3] = 240
        colon[7:9, 1:3] = 240
        gap = np.zeros((h_max, 2), dtype=np.uint8)
        timer = np.hstack((pad_h(zero), colon, pad_h(zero), gap, pad_h(two))).astype(np.float32) / 255.0
        tx = round(x - timer.shape[1] / 2)
        # Paint #8888ff (BGR = 255, 136, 136) over the dark badge box.
        blue_bgr = np.array((255.0, 136.0, 136.0), dtype=np.float32)
        frame[64:64 + timer.shape[0], tx:tx + timer.shape[1]] = np.rint(timer[:, :, None] * blue_bgr).astype(np.uint8)
        # Fiery orange gameplay VFX below the black badge box must not corrupt the timer.
        frame[84:96, x - 20:x + 20] = (94, 146, 247)

        # Slot 1: Cyan-blue framed buff with no badge text and deep blue spell glow underneath.
        x2 = x + 72
        cv2.rectangle(frame, (x2 - 25, y - 25), (x2 + 25, y + 25), (245, 100, 38), 2)
        self.paint_artwork(frame, "Endurance_Charge", (x2 - 24, y - 24, x2 + 25, y + 25))
        frame[65:74, x2 - 8:x2 + 8] = (230, 50, 20)

        self.detector._last_detect_frame = None
        observations = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual(
            [(b.name, b.duration_seconds, b.timer_visible) for b in observations],
            [("Ruby Charm", 2, True), ("Endurance Charge", None, False)],
        )

        # At 720p and 1440p, the blue timer extracts the same badge line as white text.
        white_frame = frame.copy()
        white_frame[64:64 + timer.shape[0], tx:tx + timer.shape[1]] = np.rint(timer[:, :, None] * 255.0).astype(np.uint8)
        for scaled_w, scaled_h in ((300, 65), (600, 131)):
            with self.subTest(height=scaled_h):
                interp = cv2.INTER_AREA if scaled_h < 98 else cv2.INTER_LINEAR
                scaled_blue = cv2.resize(frame, (scaled_w, scaled_h), interpolation=interp)
                scaled_white = cv2.resize(white_frame, (scaled_w, scaled_h), interpolation=interp)
                scale = scaled_h / 98.0
                blue_line, _ = self.detector._badge_lines(scaled_blue, x * scale, scale, 0, can_show_count=True)
                white_line, _ = self.detector._badge_lines(scaled_white, x * scale, scale, 0, can_show_count=True)
                self.assertIsNotNone(blue_line)
                self.assertIsNotNone(white_line)
                self.assertEqual(blue_line.shape, white_line.shape)
                self.detector._last_detect_frame = None
                scaled_obs = self.detector.detect(scaled_blue, scaled_w, round(1080 * scale))
                self.assertEqual(
                    [(b.name, b.timer_visible) for b in scaled_obs],
                    [("Ruby Charm", True), ("Endurance Charge", False)],
                )

        # White count on row 1 (y=54) + blue slowed timer on row 2 (y=71).
        frame2 = np.zeros((98, 450, 3), dtype=np.uint8)
        cv2.rectangle(frame2, (x - 25, y - 25), (x + 25, y + 25), (50, 160, 60), 2)
        self.paint_artwork(frame2, "Guard", (x - 24, y - 24, x + 25, y + 25))
        # Black badge background covers the lower frame edge, matching the native HUD.
        frame2[52:84, x - 20:x + 20] = 0
        five = np.array([list(row) for row in _HUD_DIGITS[5].split()], dtype=np.uint8) * 28
        frame2[54:54 + five.shape[0], x - 4:x - 4 + five.shape[1]] = five[:, :, None]
        frame2[71:71 + timer.shape[0], tx:tx + timer.shape[1]] = np.rint(timer[:, :, None] * blue_bgr).astype(np.uint8)
        self.detector._last_detect_frame = None
        (guard,) = self.detector.detect(frame2, frame2.shape[1], 1080)
        self.assertEqual((guard.name, guard.magnitude_flat, guard.duration_seconds), ("Guard", 5, 2))

    def test_pale_silver_blue_and_shifted_ghost_dance_survive_world_label_leak(self):
        frame = np.zeros((98, 450, 3), dtype=np.uint8)
        # Slot 0: Wind Dancer with green border at x=70.
        cv2.rectangle(frame, (45, 10), (95, 60), (50, 160, 60), 2)
        self.paint_artwork(frame, "Wind_Dancer", (48, 13, 92, 57))
        # Slot 1: Ghost Dance shifted +4px right (x=145) with pale silver-blue rim (B-max(R,G)=19).
        gx, gy = 145, 35
        cv2.rectangle(frame, (gx - 25, gy - 25), (gx + 25, gy + 25), (116, 95, 97), 2)
        self.paint_artwork(frame, "Ghost_Dance", (gx - 22, gy - 22, gx + 22, gy + 22))
        # Centered stack count '3' at y=65..76, plus a clipped world label peeking at y=81..88.
        three = np.array([list(row) for row in _HUD_DIGITS[3].split()], dtype=np.uint8) * 28
        frame[65:65 + three.shape[0], gx - 3:gx - 3 + three.shape[1]] = three[:, :, None]
        # Bright clipped label touching bottom edge (y=81..88) and right edge of badge box.
        frame[81:88, gx - 16:gx + 22] = 210
        frame[82:87, gx - 14:gx + 20:2] = 0

        observations = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual([(b.name, b.magnitude_flat) for b in observations],
                         [("Wind Dancer", None), ("Ghost Dance", 3)])

        # Updating the slot's count must reflect immediately (slot cache stays consistent).
        frame[65:65 + three.shape[0], gx - 3:gx - 3 + three.shape[1]] = 0
        four = np.array([list(row) for row in _HUD_DIGITS[4].split()], dtype=np.uint8) * 28
        frame[65:65 + four.shape[0], gx - 3:gx - 3 + four.shape[1]] = four[:, :, None]
        updated = self.detector.detect(frame, frame.shape[1], 1080)
        self.assertEqual([(b.name, b.magnitude_flat) for b in updated],
                         [("Wind Dancer", None), ("Ghost Dance", 4)])


class EffectBadgeTests(unittest.TestCase):
    def test_compact_armour_break_reads_separate_value_and_timer(self):
        # Armour Break's two caption lines from the reported screenshot.
        rows = (
            "000122002866313330", "002586018600049881", "002466029322046210",
            "000056048568237630", "000056059208502592", "000056038307500194",
            "000046017517200292", "000035103664013570", "000000000000036410",
        )
        timer_rows = (
            "026750000057720137", "074493010383671558", "380085240740391018", "570075361920291028",
            "570075001940291028", "283183130581570028", "056650470276720027", "002200230003000000",
        )
        badge = np.array([list(row) for row in rows], dtype=np.uint8) * 28
        timer = np.array([list(row) for row in timer_rows], dtype=np.uint8) * 28
        detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)
        for has_second_line in (False, True):
            kind, timer_kind = detector._badge_kinds("Armour Break", has_second_line)
            key = ("Armour Break", kind)
            timer_key = ("Armour Break", timer_kind)
            badges = {key: badge}
            if has_second_line:
                badges[timer_key] = timer
            with self.subTest(kind=kind):
                decoded = detector._decode_badges(badges, 0.75)
                self.assertEqual(decoded.get(key), (None, None, 165))
                if has_second_line:
                    self.assertEqual(decoded.get(timer_key), (1, None, None))

    def test_ocr_cannot_invent_a_timer_from_a_badge_without_a_colon(self):
        detector = BuffDetector(*EFFECT_CATALOGS["buffs"], None)
        # White scenery under a buff can look like digits when cropped to one line.
        glyphs = np.tile(np.array([[220] * 4 + [0] * 4] * 10, dtype=np.uint8), (1, 3))[:, :-4]
        key = ("Ruby Charm", "buff_timer")
        for text in ("1:19", "119"):
            with self.subTest(text=text), patch.object(detector, "_recognize_badges", return_value={key: text}):
                self.assertNotIn(key, detector._decode_badges({key: glyphs}, 1.0))

    def test_alternate_capture_cannot_fill_a_blank_caption(self):
        blank = DebuffObservation("Guard")
        backup = DebuffObservation("Guard", duration_seconds=79, magnitude_flat=165)
        self.assertEqual(fill_unread_debuff_badges((blank,), (backup,)), (blank,))

    def test_native_badge_scan_keeps_high_strokes_and_separate_values(self):
        detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)
        _, row_top, width, height = detector.capture_box(240, 1080)
        # Glyph crops from the recorded 1080p HUD, placed on their native rows.
        percent = (
            "...................4868...67.. .....57874...6884..8..76..8... "
            ".....86.89..775783.9..77.75... ........79..94..96.85.7557.... "
            "........85.59...88.487638..... .......874.69...78.....846775. "
            "6887....89.69...78....6638.49. ........595594..86...48.67..85 "
            "........695.97.494...84.58..8. ........87..59785...76...7776. "
            "....46787.....5...........4... .....54......................."
        )
        count = (
            "..68...68875..57888. 7988...95.88..78775. 4.49......68..75.... "
            "..59......78..7764.. ..59......86..35796. ..59.....77......89. "
            "..59....58.......794 ..59...47........79. ..484..999995....97. "
            "..............6786.. ..............45...."
        )
        timer = (
            "..6884......57784...5884. .775783.....95.89..674884 .84..96........78..94..96 "
            "49...88.66.....78.59...87 69...78.77.....95.79...78 69...78.......77..69...77 "
            "495..86......58...594..86 .87.384.55..48.....97.394 .59885..88..899996.59785. "
            "...4....44...........+..."
        )

        def draw(frame, samples, y, brightness):
            glyphs = np.array([[int(ch) if ch.isdigit() else 0 for ch in row] for row in samples.split()])
            x = round(43.5 - glyphs.shape[1] / 2)
            y -= row_top
            frame[y:y + glyphs.shape[0], x:x + glyphs.shape[1]] = (glyphs * brightness)[:, :, None]

        cases = (
            ("Elemental Weakness", percent, 143, 28, "-30%"),
            ("Enfeeble", percent, 143, 18, "-30%"),
            ("Armour Break", count, 144, 28, "125"),
        )
        for name, samples, top, brightness, expected in cases:
            with self.subTest(effect=name):
                frame = np.zeros((height, width, 3), dtype=np.uint8)
                draw(frame, samples, top, brightness)
                draw(frame, timer, 160, 28)
                # Fix the icon match so this follows just the native caption
                # from its crop through detection and overlay tracking.
                with patch.object(detector, "_scan_icons", return_value=([(0, 43.5, name, "", b"")], row_top)):
                    observations = detector.detect(frame, width, 1080)
                tracker = DebuffTracker()
                tracker.update(observations, now=100)
                (effect,) = tracker.current(now=100)
                self.assertEqual(effect.magnitude_text, expected)
                self.assertEqual(effect.duration_text, "20")

    @staticmethod
    def hud_digit(digit):
        glyph = np.array([list(row) for row in _HUD_DIGITS[digit].split()], dtype=np.uint8) * 25
        return cv2.resize(glyph, (glyph.shape[1], 10), interpolation=cv2.INTER_AREA)

    def test_enfeeble_three_and_five_are_read_from_the_signed_badge(self):
        detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)
        key = ("Enfeeble", "percent")
        percent = np.array([[char == "#" for char in row] for row in (
            ".##...#..", "#.##..#..", "#..#.#...", "#.##.#...", "###.#....",
            "......##.", "...#.#.##", "..#..#..#", "..#..#.##", ".#...###.",
        )], dtype=np.uint8) * 230
        for amount, bad_ocr in ((30, "-50%"), (50, "-30%")):
            first, zero = map(self.hud_digit, (amount // 10, 0))
            minus = np.zeros((10, 4), dtype=np.uint8)
            minus[5:7] = 220
            gap = np.zeros((10, 2), dtype=np.uint8)
            badge = np.hstack((minus, gap, first, gap, zero, gap, percent))
            with self.subTest(amount=amount):
                with patch.object(detector, "_recognize_badges", side_effect=lambda badges, *_args, **_kw: {
                    badge_key: bad_ocr for badge_key in badges
                }):
                    for crop, scale in ((badge, 1.0), (cv2.resize(badge, (26, 8),
                                                                 interpolation=cv2.INTER_AREA), 0.8)):
                        self.assertEqual(detector._decode_badges({key: crop}, scale).get(key),
                                         (None, -amount, None))
                    # Exercise the path where the percent sign's shape is unclear.
                    with patch("vaal_debuff_detection._percent_digits", return_value=None):
                        self.assertEqual(detector._decode_badges({key: badge}, 1.0).get(key),
                                         (None, -amount, None))

    def test_disagreeing_multidigit_ocr_cannot_override_the_glyphs(self):
        detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)
        number = np.hstack((
            self.hud_digit(3),
            np.zeros((10, 2), dtype=np.uint8),
            self.hud_digit(0),
        ))
        key = ("Enfeeble", "percent")
        with patch("vaal_debuff_detection._read_badge_digits", return_value=None):
            with patch.object(detector, "_recognize_badges", return_value={key: "50"}):
                self.assertEqual(detector._read_badge_counts({key: number}), {})
            with patch.object(detector, "_recognize_badges", return_value={key: "30"}):
                self.assertEqual(detector._read_badge_counts({key: number}), {key: 30})

    def test_percent_loops_do_not_become_extra_digits(self):
        # A low-resolution 35% badge that whole-line OCR reads as 3596.
        rows = (
            "####   #####  ###   #  ",
            "#  ##  ##    ## ## ##  ",
            "   ##  #     ##  # #   ",
            "   #   ####   # ####   ",
            " ###      ##  ### # ###",
            "   ##      #     # #  #",
            "    #      #    ## #  #",
            "#  ##  #  ##    #  #  #",
            "####   ####    #    ## ",
        )
        badge = np.array([[255 if char == "#" else 0 for char in row] for row in rows], dtype=np.uint8)

        def recognize(badges, _allowlist, cutoff=None):
            return {badge_key: "35" if crop.shape[1] < badge.shape[1] else "3596"
                    for badge_key, crop in badges.items()}

        buffs = BuffDetector.__new__(BuffDetector)
        buffs._percent_badges = set()
        debuffs = DebuffDetector.__new__(DebuffDetector)
        debuffs._percent_badges = {"Shocked", "Chilled"}
        debuffs._flat_badges = {"Armour Break", "Chilled"}
        for detector, name, has_timer, has_percent in (
            (buffs, "Cast on Critical", False, True),
            (debuffs, "Shocked", False, True),
            (debuffs, "Shocked", True, True),
            (debuffs, "Chilled", False, True),
            (debuffs, "Chilled", False, False),
            (debuffs, "Armour Break", False, False),
            (debuffs, "Armour Break", True, False),
        ):
            with self.subTest(effect=name, has_timer=has_timer, has_percent=has_percent):
                kind, _ = detector._badge_kinds(name, has_timer)
                key = (name, kind)
                crop = badge if has_percent else badge[:, :12]
                expected = (None, 35, None) if has_percent else (None, None, 35)
                with patch.object(detector, "_recognize_badges", side_effect=recognize):
                    self.assertEqual(detector._decode_badges({key: crop}, 1)[key], expected)

    def test_mixed_amounts_and_timer_survive_tracking(self):
        tracker = DebuffTracker()
        tracker.update([DebuffObservation(
            "Guard", duration_seconds=8, timer_visible=True,
            magnitude_percent=21, magnitude_flat=61, magnitude_visible=True,
        )], now=100)
        (effect,) = tracker.current(now=100)
        self.assertEqual(effect.duration_text, "8")
        self.assertEqual(effect.magnitude_text, "61 · 21%")

    def test_native_timer_skips_ocr_for_closely_kerned_digits(self):
        detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)
        # Recorded 1080p 0:06 timer where 0 and 6 touch at lower cutoffs.
        timer_rows = (
            "....................+999=",
            "..*%%=.......*%%=..=@*..=",
            ".#%=%@=.....#%=%@=.%%....",
            ".@=..@*.....@=..@*.@*.+..",
            "+@...%%.##.+@...%%+@%#@@=",
            "*@...%%.%#.*@...%%+@+..@%",
            "*@...%%....*@...%%+@+..%%",
            "+@=..%*....+@=..%*=@*..%%",
            ".@%.=@=.++..@%.=@=.%%..@+",
            ".+@%@+..%%..+@%@+..=@%%#.",
            "...+....==....+......+...",
        )
        levels = {".": 0, "+": 100, "=": 130, "*": 160, "%": 200, "#": 225, "@": 250, "9": 240}
        badge = np.array([[levels[ch] for ch in row] for row in timer_rows], dtype=np.uint8)
        key = ("Temporal Chains", "timer")
        with patch.object(detector, "_recognize_badges") as recognize:
            decoded = detector._decode_badges({key: badge}, 1.0)
        self.assertEqual(decoded[key], (6, None, None))
        # Crisp native timer should never need to invoke EasyOCR.
        recognize.assert_not_called()

    def test_compact_720p_percent_sign_extracts_number_prefix(self):
        from vaal_debuff_detection import _percent_digits
        # 720p compact 7x7 percent glyph with dimmed peak (~188) next to two digits.
        eight = cv2.resize(self.hud_digit(8), (4, 7), interpolation=cv2.INTER_AREA)
        two = cv2.resize(self.hud_digit(2), (4, 7), interpolation=cv2.INTER_AREA)
        gap = np.zeros((7, 1), dtype=np.uint8)
        pct_rows = "5650260 7192550 9287700 5758331 0077767 0566609 1812975".split()
        pct = np.clip(48 + np.array([[int(c) for c in row] for row in pct_rows], dtype=np.uint16) * 15, 0, 188).astype(np.uint8)
        badge = np.hstack((eight, gap, two, gap, pct))
        prefix = _percent_digits(badge)
        self.assertIsNotNone(prefix)
        self.assertEqual(prefix.shape[1], 9)


class DebuffFreezeBuildupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)

    @staticmethod
    def paint_debuff(frame, cx, cy, asset_name, *, rim_color=(25, 25, 185)):
        cx, cy = round(cx), round(cy)
        frame[cy - 30:cy + 30, cx - 30:cx + 30] = (26, 28, 30)
        cv2.rectangle(frame, (cx - 26, cy - 26), (cx + 26, cy + 26), rim_color, 3)
        path = Path(EFFECT_CATALOGS["debuffs"][0], asset_name + ".png")
        with Image.open(path) as source:
            art = source.convert("RGBA").resize((48, 48), Image.Resampling.LANCZOS)
        bg = Image.new("RGB", art.size)
        bg.paste(art, mask=art.getchannel("A"))
        frame[cy - 24:cy + 24, cx - 24:cx + 24] = np.asarray(bg)[:, :, ::-1]

    @staticmethod
    def paint_freeze_buildup(frame, cx=39, cy=39, *, bottom_and_right_rim=True):
        # Freeze buildup meter sits slightly left and lower than regular debuffs,
        # with blue ice artwork and a thinner filling red perimeter.
        cx, cy = round(cx), round(cy)
        frame[cy - 24:cy + 24, cx - 24:cx + 24] = (210, 115, 45)
        if bottom_and_right_rim:
            frame[cy + 24:cy + 27, cx - 25:cx + 26] = (22, 22, 175)
            frame[cy - 25:cy + 26, cx + 24:cx + 27] = (22, 22, 175)

    def test_clear_artwork_lead_keeps_numbered_debuff_placement(self):
        rules = {name: {"display": str(i)} for i, name in enumerate(
            ("Armour Break", "Bleeding", "Shocked", "Elemental Weakness"), 1,
        )}
        for name, runner_up, expected in (
            ("Armour Break", 0.62, ("1", "Armour Break")),
            ("Shocked", 0.62, ("3", "Shocked")),
            ("Shocked", 0.72, ("5", "Unidentified debuff")),
        ):
            with self.subTest(effect=name, runner_up=runner_up):
                detector = DebuffDetector(*EFFECT_CATALOGS["debuffs"], None)
                _, row_top, width, height = detector.capture_box(450, 1080)
                frame = np.zeros((height, width, 3), dtype=np.uint8)
                self.paint_debuff(frame, 43.5, 123.5 - row_top, name.replace(" ", "_"))
                icon = next(i for i, entry in enumerate(detector._icons) if entry[0] == name)

                def score_artwork(queries):
                    scores = np.full((len(queries), len(detector._icons)), runner_up)
                    scores[:, icon] = 0.80
                    return scores

                with patch.object(detector, "_artwork_scores", side_effect=score_artwork):
                    observations = detector.detect(frame, width, 1080)
                placed = place_debuffs(observations, rules, True)
                self.assertEqual([(slot, effect.name) for slot, effect in placed], [expected])

    def test_freeze_buildup_meter_preserves_self_and_left_packed_debuffs(self):
        _, row_top, width, height = self.detector.capture_box(450, 1080)
        cy = round(123.5 - row_top)
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        self.paint_freeze_buildup(frame, cx=39, cy=cy + 3, bottom_and_right_rim=True)
        # Freeze buildup packs following debuffs ~7-9 px left on the native HUD.
        self.paint_debuff(frame, 43.5 + 72.25 - 8.5, cy, "Shocked")
        self.paint_debuff(frame, 43.5 + 2 * 72.25 - 8.5, cy, "Poisoned")

        for target_w, target_h in ((450, 1080), (300, 720), (600, 1440)):
            with self.subTest(height=target_h):
                scale = target_h / 1080
                resized = frame if target_h == 1080 else cv2.resize(
                    frame, (target_w, round(height * scale)),
                    interpolation=cv2.INTER_AREA if target_h < 1080 else cv2.INTER_LINEAR,
                )
                self.detector._last_detect_frame = None
                self.detector._slot_match_cache.clear()
                names = [obs.name for obs in self.detector.detect(resized, target_w, target_h)]
                self.assertEqual(names, ["Unidentified debuff", "Shocked", "Poisoned"])

    def test_unlit_leading_freeze_buildup_still_detects_all_following_debuffs(self):
        _, row_top, width, height = self.detector.capture_box(450, 1080)
        cy = round(123.5 - row_top)
        # Case 1: 1 completely unlit leading Freeze buildup packing debuffs -9 px left.
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        self.paint_freeze_buildup(frame, cx=39, cy=cy + 3, bottom_and_right_rim=False)
        self.paint_debuff(frame, 43.5 + 72.25 - 9.0, cy, "Armour_Break")
        self.paint_debuff(frame, 43.5 + 2 * 72.25 - 9.0, cy, "Poisoned")
        self.detector._last_detect_frame = None
        self.detector._slot_match_cache.clear()
        self.assertEqual(
            [obs.name for obs in self.detector.detect(frame, width, 1080)],
            ["Armour Break", "Poisoned"],
        )

        # Case 2: 2 leading unlit buildup meters packing debuffs -15 px left.
        frame.fill(0)
        self.paint_freeze_buildup(frame, cx=39, cy=cy + 3, bottom_and_right_rim=False)
        self.paint_freeze_buildup(frame, cx=103, cy=cy + 3, bottom_and_right_rim=False)
        self.paint_debuff(frame, 43.5 + 2 * 72.25 - 15.0, cy, "Shocked")
        self.paint_debuff(frame, 43.5 + 3 * 72.25 - 15.0, cy, "Poisoned")
        self.detector._last_detect_frame = None
        self.detector._slot_match_cache.clear()
        self.assertEqual(
            [obs.name for obs in self.detector.detect(frame, width, 1080)],
            ["Shocked", "Poisoned"],
        )

    def test_red_scenery_does_not_trigger_packed_debuff_false_positives(self):
        _, row_top, width, height = self.detector.capture_box(450, 1080)
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        # Scattered fiery red scenery and a horizontal monster bar without vertical frame edges.
        frame[4:10, 10:190] = (20, 25, 195)
        frame[40:65, 220:420] = (15, 20, 140)
        self.detector._last_detect_frame = None
        self.detector._slot_match_cache.clear()
        self.assertEqual(self.detector.detect(frame, width, 1080), ())

