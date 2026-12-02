"""Unit tests for Warcry Exerted Attack Counter detection, cooldown isolation, layout, and persistence."""

import copy
import os
import unittest

import cv2
import numpy as np

from vaal_capture import CaptureWorker
from vaal_config import (
    BUNDLED_ICON_DIRS,
    DEFAULT_EXERTED_COLOR,
    DEFAULT_EXERTED_COUNTER,
    DEFAULT_SETTINGS,
    EXERTED_DISPLAY_MODES,
    OVERLAY_GRAPHICS,
    WARCRY_SKILLS,
    active_warcry_skills,
    clean_exerted_counter,
    clean_exerted_counters,
    exerted_bar_configs,
    exerted_bar_key,
    exerted_counter_config,
    is_warcry_skill,
    skill_name_key,
)
from vaal_hud_layout import _editable_layout, _exerted_bar_slots, _hud_layout
from vaal_layout_presets import apply_layout, layout_snapshot
from vaal_layout_share import decode_layout, encode_layout, select_layout_settings
from vaal_overlay import OverlayRenderer
from vaal_skills import (
    _EXERTED_FONTIN_SPECS,
    _SkillExertedTracker,
    _SkillSwipeTracker,
    _exerted_count_in_crop,
    _exerted_fontin_templates,
    _exerted_read_in_crop,
    _read_exerted_digits_from_ink,
    _skill_exerted_in_frame,
)


def _render_exerted_badge_on_icon(base_bgr, value, *, cx=None, cy=None, rad=10.0):
    """Overlay an authentic PoE2 Warcry exerted badge (fiery orange ring + white disc + Fontin digit(s))."""
    img = base_bgr.copy()
    h, w = img.shape[:2]
    cx = float(w * 0.50 if cx is None else cx)
    cy = float(h * 0.52 if cy is None else cy)
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    dist = np.hypot(xx - cx, yy - cy)

    # Fiery orange outer ring (BGR: low B, mid G, high R)
    ring_mask = (dist >= rad * 0.88) & (dist <= rad * 1.50)
    falloff = np.clip(1.0 - np.abs(dist - rad * 1.16) / (rad * 0.48), 0.55, 1.0)
    ring_bgr = np.zeros_like(img, dtype=np.float32)
    ring_bgr[:, :, 0] = 28.0
    ring_bgr[:, :, 1] = 148.0
    ring_bgr[:, :, 2] = 250.0
    alpha_ring = np.where(ring_mask, 0.94 * falloff, 0.0)[:, :, None]
    img = np.clip(img.astype(np.float32) * (1.0 - alpha_ring) + ring_bgr * alpha_ring, 0, 255).astype(np.uint8)

    # Neutral bright white inner disc
    disc_mask = dist <= rad * 0.98
    img[disc_mask] = (232, 236, 240)

    # Render Fontin-Regular digit(s) from the embedded template specs onto the white disc
    tmpls, aspects, _, _ = _exerted_fontin_templates()[1]
    digits = [int(ch) for ch in str(value)]
    digit_h = max(7, round(rad * (1.22 if len(digits) == 1 else 1.04)))
    glyphs = []
    for d in digits:
        gw = max(3, round(digit_h * float(aspects[d])))
        g = cv2.resize(tmpls[d], (gw, digit_h), interpolation=cv2.INTER_AREA)
        glyphs.append(g)
    gap = max(1, round(rad * 0.10)) if len(glyphs) > 1 else 0
    total_w = sum(g.shape[1] for g in glyphs) + gap * (len(glyphs) - 1)
    gx = round(cx - total_w / 2.0)
    gy = round(cy - digit_h / 2.0)
    for g in glyphs:
        gh, gw = g.shape
        x0, y0 = max(0, gx), max(0, gy)
        x1, y1 = min(w, gx + gw), min(h, gy + gh)
        if x1 > x0 and y1 > y0:
            sub_g = g[y0 - gy:y1 - gy, x0 - gx:x1 - gx]
            for ch_i in range(3):
                ch_slice = img[y0:y1, x0:x1, ch_i].astype(np.float32)
                img[y0:y1, x0:x1, ch_i] = np.clip(ch_slice * (1.0 - 0.92 * sub_g) + 18.0 * 0.92 * sub_g, 0, 255).astype(np.uint8)
        gx += gw + gap
    return img


def _make_settings_with_warcries(*names, mode="Bar", separate_slots=False):
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    settings["skills"]["separate_slots"] = separate_slots
    for idx, name in enumerate(names):
        settings["skills"]["slots"][idx]["name"] = name
        settings["skills"]["slots"][idx]["cooldown"] = 4.0
        settings["skills"]["exerted_counters"][skill_name_key(name)] = {
            **DEFAULT_EXERTED_COUNTER,
            "mode": mode,
        }
    return settings


class FakeCanvas:
    def __init__(self):
        self.next_id = 1
        self.items = {}

    def _add(self, kind, coords, kwargs):
        item_id = self.next_id
        self.next_id += 1
        self.items[item_id] = {"kind": kind, "coords": list(coords), "opts": dict(kwargs)}
        return item_id

    def create_rectangle(self, *coords, **kwargs):
        return self._add("rectangle", coords, kwargs)

    def create_polygon(self, *coords, **kwargs):
        return self._add("polygon", coords, kwargs)

    def create_line(self, *coords, **kwargs):
        return self._add("line", coords, kwargs)

    def create_text(self, *coords, **kwargs):
        return self._add("text", coords, kwargs)

    def create_image(self, *coords, **kwargs):
        return self._add("image", coords, kwargs)

    def coords(self, item_id, *coords):
        if coords:
            self.items[item_id]["coords"] = list(coords)
        return self.items[item_id]["coords"]

    def itemconfigure(self, item_id, **kwargs):
        self.items[item_id]["opts"].update(kwargs)


class ExertedConfigTests(unittest.TestCase):
    def test_warcry_catalog_and_normalization(self):
        self.assertEqual(len(WARCRY_SKILLS), 8)
        for name in WARCRY_SKILLS:
            self.assertTrue(is_warcry_skill(name))
            self.assertTrue(is_warcry_skill(name.lower()))
            self.assertTrue(is_warcry_skill(name.replace(" ", "_").upper()))
        self.assertFalse(is_warcry_skill("Hammer of the Gods"))
        self.assertFalse(is_warcry_skill(""))
        self.assertEqual(exerted_bar_key("Fortifying_Cry"), "exerted:fortifying cry")

    def test_clean_exerted_counter_validation_and_clamping(self):
        cleaned = clean_exerted_counter({
            "mode": "Number",
            "segments": 999,
            "width": -50,
            "height": 2,
            "color": "#a1b2c3",
        })
        self.assertEqual(cleaned, {
            "mode": "Number",
            "segments": 30,
            "width": 0,
            "height": 4,
            "color": "#a1b2c3",
        })
        fallback = clean_exerted_counter({
            "mode": "Invalid",
            "segments": "bad",
            "color": "orange",
        })
        self.assertEqual(fallback, DEFAULT_EXERTED_COUNTER)
        self.assertNotIn("color", fallback)

        mapping = clean_exerted_counters({
            "FORTIFYING_CRY": {"mode": "Off", "segments": 6},
            "Fireball": {"mode": "Bar"},
        })
        self.assertEqual(list(mapping), ["fortifying cry"])
        self.assertEqual(mapping["fortifying cry"]["mode"], "Off")
        self.assertEqual(mapping["fortifying cry"]["segments"], 6)

    def test_default_colors_follow_the_bar_order_and_preserve_overrides(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        skills = settings["skills"]
        names = ("Infernal Cry", "Fortifying Cry", "Seismic Cry", "Ferocious Roar", "Arctic Howl")
        for slot, name in zip(skills["slots"], names):
            slot["name"] = name
        skills["exerted_counters"] = clean_exerted_counters({
            "fortifying cry": {"mode": "Number"},
            "seismic cry": {"width": 100},
        })
        configs = exerted_bar_configs(settings)
        self.assertEqual(list(configs), ["infernal cry", "seismic cry", "ferocious roar", "arctic howl"])
        self.assertEqual([cfg["color"] for cfg in configs.values()],
                         [DEFAULT_EXERTED_COLOR, "#a66bea", "#a6bc38", "#f4da42"])
        self.assertNotIn("color", skills["exerted_counters"]["seismic cry"])
        skills["exerted_counters"]["seismic cry"]["color"] = "#123456"
        self.assertEqual(exerted_bar_configs(settings)["seismic cry"]["color"], "#123456")
        self.assertEqual(exerted_bar_configs(settings)["ferocious roar"]["color"], "#a6bc38")

    def test_active_warcry_skills_deduplicates_and_skips_disabled(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["skills"]["slots"][0]["name"] = "Fortifying Cry"
        settings["skills"]["slots"][1]["name"] = "Infernal Cry"
        settings["skills"]["slots"][1]["enabled"] = False
        settings["skills"]["slots"][2]["name"] = "fortifying cry"
        settings["skills"]["slots"][3]["name"] = "Seismic Cry"
        self.assertEqual(
            active_warcry_skills(settings),
            [("fortifying cry", "Fortifying Cry"), ("seismic cry", "Seismic Cry")],
        )
        self.assertIn(exerted_counter_config(settings, "Seismic Cry")["mode"], EXERTED_DISPLAY_MODES)


class ExertedDetectorTests(unittest.TestCase):
    def test_synthetic_badge_recognition_across_values_shifts_and_sizes(self):
        # Bright sky background (like Fortifying Cry's white clouds) to verify orange-ring cavity isolation.
        base = np.full((64, 64, 3), (225, 228, 232), dtype=np.uint8)
        base[38:, :] = (72, 66, 58)
        for value in (1, 2, 3, 4, 5, 8, 12, 15, 24):
            full = _render_exerted_badge_on_icon(base, value, cx=32, cy=33, rad=10.5)
            # Test nominal, tight, wide, and shifted crops.
            for box in (
                (12, 12, 52, 52),  # 40x40 centered
                (15, 14, 49, 48),  # 34x34 tight + shifted
                (8, 10, 56, 58),   # 48x48 wide + shifted
                (10, 14, 50, 54),  # 40x40 shifted left/down
            ):
                x0, y0, x1, y1 = box
                crop = full[y0:y1, x0:x1]
                present, read = _exerted_read_in_crop(crop)
                self.assertTrue(present, f"Badge missed for value={value} box={box}")
                self.assertEqual(read, value, f"Misread value={value} as {read} for box={box}")

    def test_bundled_warcry_icons_have_zero_false_positives(self):
        icon_dir = next((d for d in BUNDLED_ICON_DIRS if os.path.isdir(d)), None)
        self.assertIsNotNone(icon_dir)
        checked = 0
        for name in WARCRY_SKILLS:
            path = os.path.join(icon_dir, f"{name.replace(' ', '_')}.png")
            if not os.path.isfile(path):
                continue
            img = cv2.imread(path)
            self.assertIsNotNone(img)
            for size in (32, 40, 48, 56):
                resized = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
                for brightness in (1.0, 0.62):
                    sample = np.clip(resized.astype(np.float32) * brightness, 0, 255).astype(np.uint8)
                    self.assertIsNone(
                        _exerted_count_in_crop(sample),
                        f"False positive on {name} @ {size}px x{brightness}",
                    )
                    checked += 1
        self.assertGreater(checked, 0)

    def test_lossless_warm_inner_rim_descending_three_and_resolutions(self):
        # Reproduce lossless 4:4:4 inner-disc peach/orange gradient near top and bottom of descending '3'
        # plus 720p/900p/1080p/1440p/4K scaling and dimmed (uncastable/low-life) Warcry slots.
        base = np.full((64, 64, 3), (225, 228, 232), dtype=np.uint8)
        base[38:, :] = (72, 66, 58)
        yy, xx = np.mgrid[:64, :64].astype(np.float32)
        dist = np.hypot(xx - 32.0, yy - 33.0)
        warm_rim = (dist >= 7.0) & (dist <= 10.5)

        for value in (1, 2, 3, 4, 5, 13, 23):
            full = _render_exerted_badge_on_icon(base, value, cx=32, cy=33, rad=10.5)
            # Blend warm peach/orange inner glow onto the outer edge of the white disc without erasing ink.
            warm = full.astype(np.float32)
            glow = np.array((125.0, 172.0, 248.0), dtype=np.float32)
            light_disc = warm_rim & (full.min(axis=2) >= 165)
            warm[light_disc] = warm[light_disc] * 0.45 + glow * 0.55
            full_warm = np.clip(warm, 0, 255).astype(np.uint8)
            crop = full_warm[10:54, 10:54]  # 44x44

            for scale in (0.67, 0.75, 1.0, 1.33, 2.0):
                side = round(44 * scale)
                scaled = cv2.resize(
                    crop, (side, side), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                )
                present, read = _exerted_read_in_crop(scaled)
                self.assertTrue(present, f"Missed warm-rim badge value={value} scale={scale}")
                self.assertEqual(read, value, f"Misread warm-rim value={value} as {read} at scale={scale}")

            # Dimmed (uncastable / Blood Magic low-life) badge must stay readable too.
            dimmed = np.clip(crop.astype(np.float32) * 0.60, 0, 255).astype(np.uint8)
            present, read = _exerted_read_in_crop(dimmed)
            self.assertTrue(present, f"Missed dimmed badge value={value}")
            self.assertEqual(read, value, f"Misread dimmed value={value} as {read}")

    def test_vertically_split_digit_three_merges_cleanly(self):
        tmpls, _, _, _ = _exerted_fontin_templates()[1]
        ink = np.zeros((54, 54), dtype=np.uint8)
        g3 = np.clip(cv2.resize(tmpls[3], (7, 13), interpolation=cv2.INTER_AREA) * 255.0, 0, 255).astype(np.uint8)
        # Break the thin middle waist of '3' below threshold=80 so it forms two vertical components.
        g3[5, :] = np.minimum(g3[5, :], 40)
        ink[21:34, 24:31] = g3
        self.assertEqual(_read_exerted_digits_from_ink(ink, 33.0, center=(27.0, 27.0)), 3)

    def test_exerted_tracker_debounce_flash_hold_and_clear(self):
        tracker = _SkillExertedTracker(confirm_frames=2, hold_flash_frames=4)
        # 1-frame blip should not publish.
        self.assertIsNone(tracker.update(True, 3))
        # 2nd confirming frame publishes 3.
        self.assertEqual(tracker.update(True, 3), 3)
        # Momentary unreadable flash while white circle stays present holds 3.
        for _ in range(4):
            self.assertEqual(tracker.update(True, None), 3)
        # Single-frame cursor occlusion (badge_present=False) does not drop immediately.
        self.assertEqual(tracker.update(False, None), 3)
        # Second consecutive missing frame clears cleanly.
        self.assertIsNone(tracker.update(False, None))

    def test_skill_exerted_in_frame_caches_and_prunes(self):
        frame = np.full((120, 120, 3), (40, 35, 30), dtype=np.uint8)
        icon = _render_exerted_badge_on_icon(np.full((44, 44, 3), (90, 80, 70), dtype=np.uint8), 4, rad=10.0)
        frame[30:74, 30:74] = icon
        boxes = {"slot_e": (32, 32, 72, 72)}
        trackers = {}
        cache = {}
        # Frame 1: pending 2-frame confirmation.
        self.assertEqual(_skill_exerted_in_frame(frame, boxes, (0, 0), trackers=trackers, cache=cache), {})
        # Frame 2 (cache hit): confirms 4!
        self.assertEqual(_skill_exerted_in_frame(frame, boxes, (0, 0), trackers=trackers, cache=cache), {"slot_e": 4})
        # Removing slot prunes tracker and cache.
        self.assertEqual(_skill_exerted_in_frame(frame, {}, (0, 0), trackers=trackers, cache=cache), {})
        self.assertEqual(trackers, {})
        self.assertEqual(cache, {})


class ExertedCooldownIsolationTests(unittest.TestCase):
    def test_toggling_exerted_counter_does_not_change_capture_layout_sig(self):
        worker = CaptureWorker()
        worker.settings = _make_settings_with_warcries("Fortifying Cry", mode="Off")
        monitor = {"left": 0, "top": 0, "width": 1920, "height": 1080}
        sig_off = worker._compute_scan_layout(monitor)["sig"]

        worker.settings["skills"]["exerted_counters"]["fortifying cry"] = {
            **DEFAULT_EXERTED_COUNTER,
            "mode": "Bar",
            "segments": 15,
            "color": "#ff4422",
            "width": 260,
            "height": 14,
        }
        sig_bar = worker._compute_scan_layout(monitor)["sig"]

        worker.settings["skills"]["exerted_counters"]["fortifying cry"]["mode"] = "Number"
        sig_num = worker._compute_scan_layout(monitor)["sig"]

        self.assertEqual(sig_off, sig_bar)
        self.assertEqual(sig_bar, sig_num)

    def test_outer_dark_only_isolates_warcry_cooldown_from_central_white_badge(self):
        size = 44
        ready = np.full((size, size, 3), (180, 170, 160), dtype=np.uint8)
        tracker = _SkillSwipeTracker(size, size)
        profile = tracker.calibrate([ready, ready, ready])
        self.assertIsNotNone(profile)

        # Build a half-swiped cooldown icon (left half shaded, right half ready) WITH bright white exerted badge.
        swiped = ready.copy()
        swiped[:, :size // 2] = (55, 50, 48)
        swiped_with_badge = _render_exerted_badge_on_icon(swiped, 3, rad=9.5)
        ready_with_badge = _render_exerted_badge_on_icon(ready, 3, rad=9.5)

        # Enter cooldown even if center-ROI visual_dark was falsely False due to the bright white badge.
        t = 10.0
        state1 = tracker.observe(swiped_with_badge, 0, 0, False, 4.0, t, outer_dark_only=True)
        self.assertIsNotNone(state1)
        self.assertGreater(state1.fraction, 0.35)
        self.assertIsNotNone(tracker.swipe_end)

        # Cooldown finishes (outer perimeter bright) while exerted badge stays visible AND center visual_dark is poisoned True.
        tracker.observe(ready_with_badge, 0, 0, True, 4.0, t + 4.1, outer_dark_only=True)
        tracker.observe(ready_with_badge, 0, 0, True, 4.0, t + 4.2, outer_dark_only=True)
        self.assertIsNone(tracker.swipe_end)
        self.assertEqual(tracker.fraction, 0.0)


class _FakeFont:
    def measure(self, text):
        return len(text) * 8

    def metrics(self, name=None):
        data = {"ascent": 10, "linespace": 14}
        return data[name] if name else data


class ExertedLayoutAndOverlayTests(unittest.TestCase):
    def test_bar_layout_stacking_headroom_and_anchoring(self):
        settings = _make_settings_with_warcries("Fortifying Cry", "Seismic Cry", mode="Bar")
        bars, rows, slots = _hud_layout(settings)
        exerted = _exerted_bar_slots(settings, rows, slots)
        self.assertEqual(list(exerted), ["exerted:fortifying cry", "exerted:seismic cry"])

        cdm_left = min(r[0] for r in slots.values())
        cdm_right = max(r[0] + r[2] for r in slots.values())
        cdm_top = min(r[1] for r in slots.values())
        first = exerted["exerted:fortifying cry"]
        second = exerted["exerted:seismic cry"]
        self.assertEqual(first[2], cdm_right - cdm_left)
        self.assertEqual(first[3], 10)
        self.assertLess(first[1] + first[3], cdm_top)
        self.assertLess(second[1] + second[3], first[1])

        # Switching one top-row Warcry to Number adds headroom below the remaining Bar.
        settings["skills"]["exerted_counters"]["fortifying cry"]["mode"] = "Number"
        exerted_with_num = _exerted_bar_slots(settings, rows, slots)
        self.assertEqual(list(exerted_with_num), ["exerted:seismic cry"])
        self.assertLess(exerted_with_num["exerted:seismic cry"][1], first[1])

        # Editable layout inherits top CDM row as parent.
        _, _, _, icons, parents = _editable_layout(settings)
        self.assertIn("exerted:seismic cry", icons)
        self.assertEqual(parents.get("exerted:seismic cry"), "row:0")

    def test_overlay_scene_alpha_and_bar_updates(self):
        renderer = OverlayRenderer()
        renderer.settings = _make_settings_with_warcries("Fortifying Cry", mode="Bar")
        renderer._skill_exerted = {"slot_q": 3}
        renderer.overlay_test_mode = False
        renderer._values = lambda: {k: (100, 100) for k in DEFAULT_SETTINGS["bar_visibility"]}
        renderer._cooldown_font = lambda _px: (_FakeFont(), 0)

        monitor = {"left": 0, "top": 0, "width": 1920, "height": 1080}
        scene = renderer._overlay_scene(monitor, hidden_bars=())
        exerted_bars = scene[7]
        self.assertIn("exerted:fortifying cry", exerted_bars)

        # Alpha=0 for skills hides exerted bars cleanly too.
        renderer.settings["overlay_alpha"]["skills"] = 0
        hidden_scene = renderer._overlay_scene(monitor, hidden_bars=())
        self.assertEqual(hidden_scene[7], {})

        # Bar canvas item creation & proportional segment update.
        renderer.settings["overlay_alpha"]["skills"] = 100
        renderer.settings["overlay_themes"]["skills"] = "Modern"
        canvas = FakeCanvas()
        info = renderer._create_exerted_bar(canvas, "fortifying cry", (0, 0, 122, 12), renderer.settings, 1.0, 1.0)
        self.assertEqual(info["segments"], 12)
        renderer._update_exerted_bar(canvas, info, 3)
        self.assertEqual(canvas.items[info["fill_id"]]["opts"]["state"], "normal")
        self.assertEqual(canvas.items[info["fill_id"]]["coords"][2] - canvas.items[info["fill_id"]]["coords"][0], 30)
        renderer._update_exerted_bar(canvas, info, 0)
        self.assertEqual(canvas.items[info["fill_id"]]["opts"]["state"], "hidden")

        by_skill, by_slot = renderer._live_exerted_counts()
        self.assertEqual(by_skill, {"fortifying cry": 3})
        self.assertEqual(by_slot, {"slot_q": 3})


class ExertedPresetsAndShareTests(unittest.TestCase):
    def test_presets_and_share_code_roundtrip(self):
        settings = _make_settings_with_warcries("Fortifying Cry", mode="Bar")
        settings["skills"]["exerted_counters"]["fortifying cry"] = {
            "mode": "Bar",
            "segments": 8,
            "color": "#ff9900",
            "width": 200,
            "height": 14,
        }
        settings["layout_anchors"]["exerted:fortifying cry"] = {
            "primary": {"target": "screen", "edge": "center", "x": 10, "y": -50}
        }
        settings["layout_specific_config"]["skills"] = True

        snap = layout_snapshot(settings)
        target = copy.deepcopy(DEFAULT_SETTINGS)
        target["layout_specific_config"]["skills"] = True
        apply_layout(target, snap)
        self.assertEqual(
            target["skills"]["exerted_counters"]["fortifying cry"],
            {"mode": "Bar", "segments": 8, "color": "#ff9900", "width": 200, "height": 14},
        )
        self.assertIn("exerted:fortifying cry", target["layout_anchors"])

        # Share code round-trip selecting skills + positioning.
        code = encode_layout(settings)
        decoded = decode_layout(code)
        merged = select_layout_settings(copy.deepcopy(DEFAULT_SETTINGS), decoded, ("skills", "positioning"))
        self.assertEqual(
            merged["skills"]["exerted_counters"]["fortifying cry"]["segments"],
            8,
        )
        self.assertIn("exerted:fortifying cry", merged["layout_anchors"])


class ExertedGuiIntegrationTests(unittest.TestCase):
    def test_bar_border_and_dividers_render_as_single_black_pixels(self):
        import tkinter as tk
        from PIL import ImageTk
        from vaal_preview_layer import PreviewOpacityLayer

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        settings = _make_settings_with_warcries("Fortifying Cry")
        counter = settings["skills"]["exerted_counters"]["fortifying cry"]
        canvas = tk.Canvas(root)
        settings["overlay_themes"]["skills"] = "Modern"
        for segments, width in ((2, 122), (30, 122), (30, 19)):
            with self.subTest(segments=segments, width=width):
                counter["segments"] = segments
                layer = PreviewOpacityLayer(canvas, 60)
                bar = OverlayRenderer._create_exerted_bar(
                    layer, "fortifying cry", (5, 5, width, 12), settings, 1, 1, preview=True,
                )
                OverlayRenderer._update_exerted_bar(layer, bar, segments)
                layer.paint(150, 30)
                x, y = map(int, canvas.coords(layer._item))
                pixels = ImageTk.getimage(layer._photo)
                black = (0, 0, 0, 153)
                line = [pixels.getpixel((col - x, 10 - y)) for col in range(5, 5 + width)]
                self.assertEqual((line[0], line[-1]), (black, black))
                dividers = [i for i, color in enumerate(line[1:-1], start=1) if color == black]
                self.assertTrue(dividers)
                self.assertTrue(all(line[i - 1] != black and line[i + 1] != black for i in dividers))
                if width == 122:
                    self.assertEqual(len(dividers), segments - 1)
                for col in range(5, 5 + width):
                    self.assertEqual(pixels.getpixel((col - x, 5 - y)), black)
                    self.assertEqual(pixels.getpixel((col - x, 16 - y)), black)
                layer.destroy()

    def test_themed_bars_reuse_the_original_frame_rail_for_dividers(self):
        import tkinter as tk
        from PIL import Image, ImageTk
        from vaal_overlay_style import overlay_frame
        from vaal_preview_layer import PreviewOpacityLayer

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        settings = _make_settings_with_warcries("Fortifying Cry")
        counter = settings["skills"]["exerted_counters"]["fortifying cry"]
        canvas = tk.Canvas(root)
        for theme in OVERLAY_GRAPHICS:
            if theme == "Modern":
                continue
            settings["overlay_themes"]["skills"] = theme
            for height, thickness in ((12, 2), (28, 4)):
                width = 122
                frame = overlay_frame(width, height, theme, "resource_border")
                start = (width - height) // 2
                rail = frame.crop((start, 0, start + height, thickness)).transpose(Image.Transpose.ROTATE_270)
                for segments in (2, 8):
                    with self.subTest(theme=theme, height=height, segments=segments):
                        counter["segments"] = segments
                        layer = PreviewOpacityLayer(canvas, 60)
                        bar = OverlayRenderer._create_exerted_bar(
                            layer, "fortifying cry", (5, 5, width, height), settings, 1, 1, preview=True,
                        )
                        OverlayRenderer._update_exerted_bar(layer, bar, segments)
                        images = [item for item in layer.find_all() if layer.type(item) == "image"]
                        self.assertEqual(len(images), segments)
                        self.assertEqual(ImageTk.getimage(bar["skin"][1]).tobytes(), frame.tobytes())
                        self.assertEqual(ImageTk.getimage(bar["divider"]).tobytes(), rail.tobytes())
                        layer.paint(150, 40)
                        x, y = map(int, canvas.coords(layer._item))
                        dx, dy = map(int, layer.coords(images[0]))
                        row = height // 2
                        pixels = ImageTk.getimage(layer._photo)
                        expected = Image.new("RGBA", (thickness, height), bar["color"])
                        expected.alpha_composite(rail)
                        self.assertEqual(
                            [pixels.getpixel((dx + col - x, dy + row - y)) for col in range(thickness)],
                            [expected.getpixel((col, row))[:3] + (153,) for col in range(thickness)],
                        )
                        layer.destroy()

    def test_controls_toggle_uses_appearance_changed_without_bumping_layout_version(self):
        import tkinter as tk
        from vaal_controls import SettingsControls
        from vaal_preview import LayoutPreview
        from vaal_preview_layer import PreviewOpacityLayer

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")

        class _Harness(SettingsControls, LayoutPreview, OverlayRenderer):
            pass

        try:
            app = _Harness()
            app.root = root
            app.settings = _make_settings_with_warcries("Fortifying Cry", mode="Bar")
            app._layout_version = 7
            app._ui_dirty_counter = 0
            app._schedule_save = lambda: None
            app._apply_overlay_geometry = lambda: None
            app._appearance_changed = lambda *, refit_preview=True: setattr(
                app, "_ui_dirty_counter", app._ui_dirty_counter + 1
            )
            app._settings_changed = lambda: (
                setattr(app, "_layout_version", app._layout_version + 1),
                app._appearance_changed(),
            )
            container = tk.Frame(root)
            app._exerted_counters_frame = container
            app._render_exerted_counter_controls()

            self.assertIn("fortifying cry", app._exerted_counter_widgets)
            combo = app._exerted_counter_widgets["fortifying cry"]["mode_combo"]
            mode_var = app._exerted_counter_widgets["fortifying cry"]["mode_var"]
            mode_var.set("Number")
            combo.event_generate("<<ComboboxSelected>>")
            root.update_idletasks()

            self.assertEqual(app.settings["skills"]["exerted_counters"]["fortifying cry"]["mode"], "Number")
            # Critical invariant: toggling exerted mode NEVER bumps _layout_version!
            self.assertEqual(app._layout_version, 7)
            self.assertGreater(app._ui_dirty_counter, 0)

            # Verify PreviewOpacityLayer can draw and paint an exerted bar cleanly.
            preview = tk.Canvas(root, width=300, height=120)
            layer = PreviewOpacityLayer(preview, 60)
            info = app._create_exerted_bar(layer, "fortifying cry", (10, 20, 140, 12), app.settings, 1.0, 1.0, preview=True)
            app._update_exerted_bar(layer, info, 4)
            layer.paint(300, 120)
            self.assertEqual(preview.itemcget(layer._item, "state"), "normal")
            layer.destroy()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
