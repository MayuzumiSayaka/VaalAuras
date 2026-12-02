"""Unit tests for Optimization Overlord: multi-ROI GPU staging, batched skill matching, exerted cache, and strip skip."""

import contextlib
import ctypes
from types import SimpleNamespace
import unittest
from unittest import mock

import cv2
import numpy as np
import torch

import vaal_config as cfg
from vaal_capture_backend import _DxgiMultiRoiCapture, _box_contains
from vaal_debuff_detection import BuffDetector, DebuffDetector
import vaal_skills as skills_mod
from vaal_skills import _SkillCatalog, _skill_exerted_in_frame


class _FakeBox(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_ulong),
        ("top", ctypes.c_ulong),
        ("front", ctypes.c_ulong),
        ("right", ctypes.c_ulong),
        ("bottom", ctypes.c_ulong),
        ("back", ctypes.c_ulong),
    ]


class _FakeStageSurface:
    def __init__(self, *, output=None, device=None):
        self.width = output.surface_size[0]
        self.height = output.surface_size[1]
        self.pitch = ((self.width * 4 + 255) // 256) * 256  # D3D11 256-byte row alignment
        self.texture = np.zeros((self.height, self.pitch), dtype=np.uint8)
        self.rebuilds = 0
        self.released = False
        self.mapped = False

    def release(self):
        self.released = True
        self.width = 0
        self.height = 0
        self.texture = None

    def rebuild(self, output, device, dim=None):
        self.rebuilds += 1
        self.width, self.height = dim if dim is not None else output.surface_size
        self.pitch = ((self.width * 4 + 255) // 256) * 256
        self.texture = np.zeros((self.height, self.pitch), dtype=np.uint8)
        self.released = False

    def map(self):
        self.mapped = True
        return SimpleNamespace(Pitch=self.pitch, pBits=self.texture)

    def unmap(self):
        self.mapped = False


class _FakeImContext:
    def __init__(self):
        self.calls = []

    def CopySubresourceRegion(self, dst_tex, _dst_sub, dst_x, dst_y, _dst_z, src_tex, _src_sub, src_box_ptr):
        box = ctypes.cast(src_box_ptr, ctypes.POINTER(_FakeBox)).contents
        x0, y0, x1, y1 = int(box.left), int(box.top), int(box.right), int(box.bottom)
        rw, rh = x1 - x0, y1 - y0
        self.calls.append((x0, y0, x1, y1, int(dst_y)))
        patch = src_tex[y0:y1, x0:x1, :4].reshape(rh, rw * 4)
        dst_tex[dst_y:dst_y + rh, dst_x * 4:dst_x * 4 + rw * 4] = patch


class _FakeCamera:
    def __init__(self, screen_bgra, *, rotation_angle=0):
        self.height, self.width = screen_bgra.shape[:2]
        self.rotation_angle = rotation_angle
        self.is_capturing = False
        self._output = SimpleNamespace(surface_size=(self.width, self.height))
        self._im_context = _FakeImContext()
        self._device = SimpleNamespace(device=object(), im_context=self._im_context)
        self._duplicator = SimpleNamespace(
            texture=screen_bgra,
            accumulated_frames=2,
            latest_frame_ticks=123456789,
            updated=True,
        )
        self.has_new_frame = True
        self.early_releases = 0
        self.late_releases = 0

    def _acquire_new_frame(self, wait_for_frame=True):
        return self.has_new_frame

    @contextlib.contextmanager
    def _multithread_guard(self):
        yield

    def _release_frame_if_early_release(self):
        self.early_releases += 1

    def _release_frame_if_late_release(self):
        self.late_releases += 1


class OptimizationOverlordTests(unittest.TestCase):
    def test_dxgi_multi_roi_packs_exact_pixels_reuses_stage_and_handles_fallbacks(self):
        # Build a deterministic 640x360 BGRA screen with unique coordinates per pixel.
        screen = np.zeros((360, 640, 4), dtype=np.uint8)
        ys, xs = np.mgrid[:360, :640]
        screen[:, :, 0] = xs % 251
        screen[:, :, 1] = ys % 241
        screen[:, :, 2] = (xs + ys) % 239
        screen[:, :, 3] = 255

        cam = _FakeCamera(screen)
        stages = []

        def make_stage(*, output, device):
            st = _FakeStageSurface(output=output, device=device)
            stages.append(st)
            return st

        cap = _DxgiMultiRoiCapture(cam, 640, 360, box_cls=_FakeBox, stage_factory=make_stage)
        try:
            self.assertTrue(cap.enabled)
            rois = {
                "lower": (0, 260, 640, 360),
                "upper": (0, 0, 640, 60),
                "pause": (280, 140, 360, 180),
            }
            handled, frames1, present = cap.grab_rois(rois)
            self.assertTrue(handled)
            self.assertEqual(present, (2, 123456789))
            self.assertTrue(np.array_equal(frames1["lower"], screen[260:360, 0:640]))
            self.assertTrue(np.array_equal(frames1["upper"], screen[0:60, 0:640]))
            self.assertTrue(np.array_equal(frames1["pause"], screen[140:180, 280:360]))
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].rebuilds, 1)
            self.assertFalse(stages[0].mapped)
            self.assertEqual(cam.early_releases, 1)
            self.assertEqual(cam.late_releases, 1)

            # Second grab with fewer ROIs reuses the exact same staging texture without rebuilding
            # and writes into the alternating double-buffer so frames1 is never mutated.
            saved_lower1 = frames1["lower"].copy()
            screen[260:360, 0:640, 0] ^= 0x55
            handled2, frames2, _ = cap.grab_rois({"lower": (0, 260, 640, 360)})
            self.assertTrue(handled2)
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].rebuilds, 1)
            self.assertIsNot(frames2["lower"], frames1["lower"])
            self.assertTrue(np.array_equal(frames1["lower"], saved_lower1))
            self.assertTrue(np.array_equal(frames2["lower"], screen[260:360, 0:640]))

            # WAIT_TIMEOUT returns (True, None, None) so caller doesn't re-acquire.
            cam.has_new_frame = False
            handled3, frames3, present3 = cap.grab_rois({"lower": (0, 260, 640, 360)})
            self.assertTrue(handled3)
            self.assertIsNone(frames3)
            self.assertIsNone(present3)

            # Rotated monitor disables multi-ROI cleanly.
            cam_rot = _FakeCamera(screen, rotation_angle=90)
            cap_rot = _DxgiMultiRoiCapture(cam_rot, 640, 360, box_cls=_FakeBox, stage_factory=make_stage)
            self.assertFalse(cap_rot.enabled)
            self.assertEqual(cap_rot.grab_rois({"lower": (0, 260, 640, 360)}), (False, None, None))
            self.assertTrue(_box_contains((0, 0, 100, 100), (10, 10, 90, 90)))
            self.assertFalse(_box_contains((0, 0, 100, 100), (10, 10, 105, 90)))
        finally:
            cap.release()
            self.assertTrue(stages[0].released)

    def test_skill_catalog_batched_cpu_and_cuda_scores_agree(self):
        cat = _SkillCatalog(cfg.ABILITIES_PATH, cfg.BUNDLED_ICON_DIRS)
        cat._load_templates()
        self.assertGreater(len(cat._template_names), 50)
        rng = np.random.default_rng(7)
        crops = [rng.integers(0, 255, (44, 44, 3), dtype=np.uint8) for _ in range(6)]
        grids = np.stack([skills_mod._resize_15x15_rgb(c) for c in crops])

        cpu_main = cat._batch_main_scores(grids)
        cpu_inner = cat._batch_inner_scores(crops)
        cpu_dim = cat._batch_dimmed_scores(grids)
        self.assertEqual(cpu_main.shape, (len(cat._template_names),))
        self.assertEqual(cpu_inner.shape, (len(cat._template_names),))
        self.assertEqual(cpu_dim.shape, (len(cat._template_names),))

        if torch.cuda.is_available():
            try:
                cat.set_device(torch.device("cuda:0"))
                gpu_main = cat._batch_main_scores(grids)
                gpu_inner = cat._batch_inner_scores(crops)
                gpu_dim = cat._batch_dimmed_scores(grids)
                self.assertTrue(np.allclose(cpu_main, gpu_main, atol=1e-4))
                self.assertTrue(np.allclose(cpu_inner, gpu_inner, atol=1e-4))
                self.assertTrue(np.allclose(cpu_dim, gpu_dim, atol=1e-4))
            finally:
                cat.release_gpu()
                self.assertIsNone(cat._gpu_cache)

    def test_exerted_center_disc_cache_ignores_outer_cooldown_swipe_changes(self):
        # Synthesize a 54x54 slot containing a crisp white disc + orange ring + Fontin '3' numeral.
        frame = np.full((120, 120, 4), 40, dtype=np.uint8)
        slot_box = (30, 30, 84, 84)  # 54x54 slot centered at (57, 57)
        cx, cy, rad = 57, 57, 13
        cv2.circle(frame, (cx, cy), round(rad * 1.42), (25, 115, 245, 255), -1)  # fiery orange halo
        cv2.circle(frame, (cx, cy), rad, (238, 238, 242, 255), -1)  # white disc
        # Stamp a real Fontin '3' glyph template inside the white disc.
        tmpl3 = skills_mod._exerted_fontin_templates()[1][0][3]
        glyph = cv2.resize(tmpl3, (9, 15), interpolation=cv2.INTER_AREA)
        ink_u8 = np.clip(238.0 - glyph * 220.0, 18.0, 238.0).astype(np.uint8)
        gy0, gx0 = cy - 7, cx - 4
        for ch in range(3):
            frame[gy0:gy0 + 15, gx0:gx0 + 9, ch] = ink_u8

        cache = {}
        with mock.patch.object(
            skills_mod, "_exerted_read_in_crop_with_meta", wraps=skills_mod._exerted_read_in_crop_with_meta
        ) as spy:
            first = _skill_exerted_in_frame(frame, {"Q": slot_box}, (0, 0), cache=cache)
            self.assertEqual(first.get("Q"), 3)
            self.assertEqual(spy.call_count, 1)

            # Mutate the outer rim / cooldown swipe corners without touching the central badge disc.
            frame2 = frame.copy()
            frame2[30:38, 30:84, :3] = 10
            frame2[76:84, 30:84, :3] = 220
            frame2[30:84, 30:36, :3] = 90
            second = _skill_exerted_in_frame(frame2, {"Q": slot_box}, (0, 0), cache=cache)
            self.assertEqual(second.get("Q"), 3)
            # Center-disc cache MUST hit without re-running detection!
            self.assertEqual(spy.call_count, 1)

            # Mutating the center disc itself MUST bust the cache and re-read immediately.
            frame3 = frame2.copy()
            frame3[gy0:gy0 + 15, gx0:gx0 + 9, :3] = 238  # erase numeral
            third = _skill_exerted_in_frame(frame3, {"Q": slot_box}, (0, 0), cache=cache)
            self.assertNotIn("Q", third)
            self.assertEqual(spy.call_count, 2)

    def test_debuff_detector_skips_right_side_world_motion_but_detects_active_prefix_changes(self):
        dd = DebuffDetector(*cfg.EFFECT_CATALOGS["debuffs"], None)
        strip = np.full((101, 1920, 4), 20, dtype=np.uint8)
        with mock.patch.object(dd, "_scan_icons", wraps=dd._scan_icons) as spy:
            self.assertEqual(dd.detect(strip, 1920, 1080), ())
            self.assertEqual(spy.call_count, 1)

            # Mutate far-right 3D world scenery (x >= 1200): must hit active-prefix cache (0 rescans).
            strip[:, 1200:, :3] = 180
            self.assertEqual(dd.detect(strip, 1920, 1080), ())
            self.assertEqual(spy.call_count, 1)

            # Mutate active left prefix (x = 40): must rescan immediately.
            strip[40, 40, :3] = 240
            dd.detect(strip, 1920, 1080)
            self.assertEqual(spy.call_count, 2)


if __name__ == "__main__":
    unittest.main()
