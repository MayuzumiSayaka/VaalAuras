"""CUDA and ROCm/HIP frame comparisons and skill cooldown probes."""

import math
import time

import cv2
import numpy as np
import torch

from va_config import CD_BRIGHTNESS_CAP, CD_FALLBACK_THRESHOLD, CD_MIN_READY_BRIGHTNESS
from va_perf_monitor import add_thread_gpu_ms, is_perf_tracking_active


def _bgr_extrema(pixels, *, need_min=False):
    if pixels.is_cuda:
        bgr = pixels[..., :3]
        return (bgr.amin(dim=3) if need_min else None), bgr.amax(dim=3)
    # Split the packed BGRA batch once instead of reducing strided channels per pixel.
    b, g, r, _ = cv2.split(pixels.numpy().reshape(-1, pixels.shape[2], 4))
    shape = pixels.shape[:-1]
    high = torch.from_numpy(cv2.max(cv2.max(b, g), r)).view(shape)
    low = torch.from_numpy(cv2.min(cv2.min(b, g), r)).view(shape) if need_min else None
    return low, high


class _GpuFrameChecker:
    """Packs tight ROI pixels into host staging and executes strip diff + cooldown EMA."""

    def __init__(self, device, strip_boxes, active_slots, skill_darkness, initial_baselines,
                 roi_offset=(0, 0), corridors=None):
        self.device = device
        self.use_cuda = device.type == "cuda"
        self.use_rocm = self.use_cuda and bool(getattr(getattr(torch, "version", None), "hip", None))
        self.strip_names = [name for name, _ in strip_boxes]
        self.strip_dims = [(sy1 - sy0, sx1 - sx0) for _, (sy0, sy1, sx0, sx1) in strip_boxes]
        self.n_strips = len(strip_boxes)
        self.active_slots = active_slots
        self.n_slots = len(active_slots)
        self.total_flags = self.n_strips + self.n_slots

        self.max_sh = max((h for h, _ in self.strip_dims), default=1)
        self.max_sw = max((w for _, w in self.strip_dims), default=1)
        skill_dims = [(y1 - y0, x1 - x0) for _, (y0, y1, x0, x1), _ in active_slots]
        self.max_kh = max((h for h, _ in skill_dims), default=1)
        self.max_kw = max((w for _, w in skill_dims), default=1)

        strip_elems = self.n_strips * self.max_sh * self.max_sw * 4
        skill_elems = self.n_slots * self.max_kh * self.max_kw * 4
        total_elems = max(1, strip_elems + skill_elems)

        with torch.inference_mode(False):
            # Use pageable CPU tensors (never pin_memory=True) to avoid CachingHostAllocator
            # free() exceptions on Windows CUDA/WDDM across rebuilds and shutdown.
            self.cpu_packed = torch.zeros(total_elems, dtype=torch.uint8)
            self.gpu_packed = (
                torch.empty(total_elems, dtype=torch.uint8, device=device) if self.use_cuda else self.cpu_packed
            )

            self._cpu_strips = (
                self.cpu_packed[:strip_elems].view(self.n_strips, self.max_sh, self.max_sw, 4)
                if self.n_strips > 0
                else None
            )
            self._cpu_skills = (
                self.cpu_packed[strip_elems : strip_elems + skill_elems].view(self.n_slots, self.max_kh, self.max_kw, 4)
                if self.n_slots > 0
                else None
            )
            self.gpu_strips = (
                self.gpu_packed[:strip_elems].view(self.n_strips, self.max_sh, self.max_sw, 4)
                if self.n_strips > 0
                else None
            )
            self.gpu_skills = (
                self.gpu_packed[strip_elems : strip_elems + skill_elems].view(self.n_slots, self.max_kh, self.max_kw, 4)
                if self.n_slots > 0
                else None
            )

            cpu_strips_np = self._cpu_strips.numpy() if self._cpu_strips is not None else None
            cpu_skills_np = self._cpu_skills.numpy() if self._cpu_skills is not None else None

            off_x, off_y = roi_offset
            self.copy_ops = []
            self.seed_ops = []
            for i, (_name, (sy0, sy1, sx0, sx1)) in enumerate(strip_boxes):
                sh, sw = sy1 - sy0, sx1 - sx0
                dst_view = cpu_strips_np[i, :sh, :sw]
                self.copy_ops.append((dst_view, sy0 - off_y, sy1 - off_y, sx0 - off_x, sx1 - off_x))
                self.seed_ops.append((dst_view, sy0, sy1, sx0, sx1))
            for j, (_sid, (y0, y1, x0, x1), _cd) in enumerate(active_slots):
                kh, kw = y1 - y0, x1 - x0
                self.copy_ops.append((cpu_skills_np[j, :kh, :kw], y0 - off_y, y1 - off_y, x0 - off_x, x1 - off_x))

            if self.n_strips > 0:
                self.gpu_prev_whiteness = torch.zeros(
                    (self.n_strips, self.max_sh, self.max_sw), dtype=torch.float32, device=device
                )
                mask = torch.zeros((self.n_strips, self.max_sh, self.max_sw), dtype=torch.bool)
                for i, (sh, sw) in enumerate(self.strip_dims):
                    if corridors is not None and i < len(corridors) and corridors[i] is not None and corridors[i][4]:
                        yc, gh, x0, x1, _ = corridors[i]
                        y_lo = max(0, int(math.floor(yc - gh * 0.68)))
                        y_hi = min(sh, int(math.ceil(yc + gh * 0.68)))
                        x_lo = max(0, int(math.floor(x0 - gh * 1.40)))
                        x_hi = min(sw, int(math.ceil(x1 + gh * 0.55)))
                        if y_hi > y_lo and x_hi > x_lo:
                            mask[i, y_lo:y_hi, x_lo:x_hi] = True
                        else:
                            mask[i, :sh, :sw] = True
                    else:
                        mask[i, :sh, :sw] = True
                self.gpu_strip_mask = mask.to(device)
            else:
                self.gpu_prev_whiteness = None
                self.gpu_strip_mask = None

            if self.n_slots > 0:
                weights = torch.zeros((self.n_slots, self.max_kh, self.max_kw), dtype=torch.float32)
                for j, (kh, kw) in enumerate(skill_dims):
                    weights[j, :kh, :kw] = 1.0 / float(max(1, kh * kw))
                self.gpu_skill_weights = weights.to(device)
                self.ema_vec = torch.zeros(self.n_slots, dtype=torch.float32, device=device)
                self.ema_init = torch.zeros(self.n_slots, dtype=torch.bool, device=device)
                self.prev_cd_vec = torch.zeros(self.n_slots, dtype=torch.bool, device=device)
                profiles = [skill_darkness.get(sid) for sid, _, _ in active_slots]
                self.baseline_vec = torch.tensor(
                    [initial_baselines.get(sid, profile.brightness if profile else 0.0)
                     for (sid, _, _), profile in zip(active_slots, profiles)],
                    dtype=torch.float32,
                    device=device,
                )
                self.threshold_vec = torch.tensor(
                    [profile.threshold if profile else CD_FALLBACK_THRESHOLD for profile in profiles],
                    dtype=torch.float32,
                    device=device,
                )
                self.release_vec = (self.threshold_vec + 0.08).clamp(max=0.94)
            else:
                self.gpu_skill_weights = None
                self.ema_vec = torch.empty(0, dtype=torch.float32, device=device)
                self.ema_init = torch.empty(0, dtype=torch.bool, device=device)
                self.prev_cd_vec = torch.empty(0, dtype=torch.bool, device=device)
                self.baseline_vec = torch.empty(0, dtype=torch.float32, device=device)

            self.gpu_flags_out = torch.zeros(max(1, self.total_flags), dtype=torch.bool, device=device)
            self.cpu_flags_out = (
                torch.empty_like(self.gpu_flags_out, device="cpu") if self.use_cuda else self.gpu_flags_out
            )
        self._prev_strip_valid = np.zeros(self.n_strips, dtype=bool)
        self._prev_skill_valid = np.zeros(self.n_slots, dtype=bool)
        self._prev_skill_raw_vec = np.zeros(self.n_slots, dtype=np.float32)
        self.graph = None
        self._sync_event = None

    def seed_prev_strips_from_cpu_frame(self, union_frame):
        """Seeds gpu_prev_whiteness from a union-box CPU frame so unchanged strips are skipped immediately."""
        if self.n_strips == 0:
            return
        for dst, y0, y1, x0, x1 in self.seed_ops:
            dst[:] = union_frame[y0:y1, x0:x1]
        if self.use_cuda:
            self.gpu_packed.copy_(self.cpu_packed, non_blocking=False)
        else:
            self._prev_strip_valid[:] = True
        self.gpu_prev_whiteness.copy_(self._strip_whiteness())

    def _strip_whiteness(self):
        low, high = _bgr_extrema(self.gpu_strips, need_min=True)
        return (low - 1.15 * (high - low)).clamp_(0, 255)

    def _run_ops(self):
        if self.total_flags == 0:
            return
        strip_changed = None
        visual_cd = None
        if self.n_strips > 0:
            curr_w = self._strip_whiteness()
            if self.use_cuda:
                pix_changed = ((curr_w - self.gpu_prev_whiteness).abs() > 18) & self.gpu_strip_mask
                strip_changed = pix_changed.sum(dim=(1, 2)) > 5
                self.gpu_prev_whiteness.copy_(torch.where(strip_changed[:, None, None], curr_w, self.gpu_prev_whiteness))
            else:
                # NumPy views share the CPU tensors. Only copy rows that crossed the threshold.
                current, previous = curr_w.numpy(), self.gpu_prev_whiteness.numpy()
                hits = (np.abs(current - previous) > 18) & self.gpu_strip_mask.numpy()
                changed = np.count_nonzero(hits, axis=(1, 2)) > 5
                np.copyto(previous, current, where=changed[:, None, None])
                strip_changed = torch.from_numpy(changed)
        if self.n_slots > 0:
            _, brightest = _bgr_extrema(self.gpu_skills)
            skill_maxc = brightest.float().clamp_(max=CD_BRIGHTNESS_CAP)
            raw_vec = (skill_maxc * self.gpu_skill_weights).sum(dim=(1, 2))
            self.ema_vec.copy_(torch.where(self.ema_init, 0.20 * self.ema_vec + 0.80 * raw_vec, raw_vec))
            self.ema_init.fill_(True)

            enter_cd = self.ema_vec < (self.baseline_vec * self.threshold_vec)
            stay_cd = self.prev_cd_vec & (self.ema_vec < (self.baseline_vec * self.release_vec))
            visual_cd = (self.baseline_vec > CD_MIN_READY_BRIGHTNESS) & (enter_cd | stay_cd)
            self.prev_cd_vec.copy_(visual_cd)

            uninit_base = self.baseline_vec <= CD_MIN_READY_BRIGHTNESS
            ready_rise = (~visual_cd) & (self.ema_vec > self.baseline_vec)
            next_base = torch.where(
                uninit_base,
                self.ema_vec,
                torch.where(
                    ready_rise,
                    0.70 * self.baseline_vec + 0.30 * self.ema_vec,
                    torch.where(
                        ~visual_cd,
                        torch.maximum(self.ema_vec, self.baseline_vec * 0.998),
                        self.baseline_vec,
                    ),
                ),
            )
            self.baseline_vec.copy_(next_base)

        if self.n_strips > 0 and self.n_slots > 0:
            self.gpu_flags_out[: self.n_strips].copy_(strip_changed)
            self.gpu_flags_out[self.n_strips :].copy_(visual_cd)
        elif self.n_strips > 0:
            self.gpu_flags_out.copy_(strip_changed)
        else:
            self.gpu_flags_out.copy_(visual_cd)

    def build_graph(self, stream):
        """Static CUDA/HIP Graph capture is disabled; _GpuFrameChecker runs on CPU (~0.08 ms) for stability."""
        return

    def reset_skill_state(self):
        """Use fresh icon brightness on the next frame while retaining ready baselines."""
        self.ema_init.zero_()
        self.prev_cd_vec.zero_()

    def _check_frame_cpu(self, frame):
        strip_flags = []
        if self.n_strips > 0:
            prev_w = self.gpu_prev_whiteness.numpy()
            strip_mask = self.gpu_strip_mask.numpy()
            for i in range(self.n_strips):
                dst, y0, y1, x0, x1 = self.copy_ops[i]
                src = frame[y0:y1, x0:x1]
                if self._prev_strip_valid[i] and np.array_equal(dst, src):
                    strip_flags.append(False)
                    continue
                dst[:] = src
                sh, sw = self.strip_dims[i]
                b, g, r, _ = cv2.split(dst)
                high = cv2.max(cv2.max(b, g), r)
                low = cv2.min(cv2.min(b, g), r)
                curr_w = np.clip(
                    low.astype(np.float32) - np.float32(1.15) * (high - low).astype(np.float32),
                    np.float32(0.0), np.float32(255.0),
                )
                prev_slice = prev_w[i, :sh, :sw]
                hits = (np.abs(curr_w - prev_slice) > 18.0) & strip_mask[i, :sh, :sw]
                changed = bool(np.count_nonzero(hits) > 5)
                if changed:
                    prev_slice[:] = curr_w
                self._prev_strip_valid[i] = True
                strip_flags.append(changed)

        skill_flags = []
        if self.n_slots > 0:
            raw_vec = self._prev_skill_raw_vec
            cap_val = int(CD_BRIGHTNESS_CAP)
            cap_is_int = (CD_BRIGHTNESS_CAP == cap_val) and 0 <= cap_val <= 255
            for j in range(self.n_slots):
                dst, y0, y1, x0, x1 = self.copy_ops[self.n_strips + j]
                src = frame[y0:y1, x0:x1]
                if self._prev_skill_valid[j] and np.array_equal(dst, src):
                    continue
                dst[:] = src
                b, g, r, _ = cv2.split(dst)
                brightest = cv2.max(cv2.max(b, g), r)
                if cap_is_int:
                    raw_vec[j] = np.float32(cv2.min(brightest, cap_val).mean())
                else:
                    raw_vec[j] = np.float32(
                        np.minimum(brightest.astype(np.float32), np.float32(CD_BRIGHTNESS_CAP)).mean()
                    )
                self._prev_skill_valid[j] = True

            ema = self.ema_vec.numpy()
            ema_init = self.ema_init.numpy()
            prev_cd = self.prev_cd_vec.numpy()
            base = self.baseline_vec.numpy()
            thresh = self.threshold_vec.numpy()
            rel = self.release_vec.numpy()

            ema[:] = np.where(ema_init, np.float32(0.20) * ema + np.float32(0.80) * raw_vec, raw_vec)
            ema_init[:] = True

            enter_cd = ema < (base * thresh)
            stay_cd = prev_cd & (ema < (base * rel))
            visual_cd = (base > CD_MIN_READY_BRIGHTNESS) & (enter_cd | stay_cd)
            prev_cd[:] = visual_cd

            uninit_base = base <= CD_MIN_READY_BRIGHTNESS
            ready_rise = (~visual_cd) & (ema > base)
            base[:] = np.where(
                uninit_base,
                ema,
                np.where(
                    ready_rise,
                    np.float32(0.70) * base + np.float32(0.30) * ema,
                    np.where(
                        ~visual_cd,
                        np.maximum(ema, base * np.float32(0.998)),
                        base,
                    ),
                ),
            )
            skill_flags = visual_cd.tolist()

        return strip_flags, skill_flags

    def check_frame(self, frame):
        """Packs ROIs into staging buffer, replays CUDA graph, and returns (strip_changed_flags, visual_cd_flags)."""
        if self.total_flags == 0:
            return [], []
        if not self.use_cuda:
            return self._check_frame_cpu(frame)
        for dst, y0, y1, x0, x1 in self.copy_ops:
            dst[:] = frame[y0:y1, x0:x1]

        track = is_perf_tracking_active()
        t0 = time.perf_counter() if track else 0.0
        self.gpu_packed.copy_(self.cpu_packed, non_blocking=False)
        if self.graph is not None:
            self.graph.replay()
        else:
            self._run_ops()
        self.cpu_flags_out.copy_(self.gpu_flags_out, non_blocking=False)
        if track:
            add_thread_gpu_ms((time.perf_counter() - t0) * 1000.0)
        flags = self.cpu_flags_out.tolist()
        return flags[: self.n_strips], flags[self.n_strips :]

    def resource_crop(self, index):
        """Return the current BGR pixels for one resource from CPU staging."""
        # Pack once so comparisons, glyph masks and OCR all read contiguous BGR pixels.
        return cv2.cvtColor(self.seed_ops[index][0], cv2.COLOR_BGRA2BGR)

    def release(self, stream=None):
        """Releases CUDA graphs and staging/GPU buffers deterministically while CUDA is active."""
        if self.use_cuda:
            try:
                if stream is not None:
                    stream.synchronize()
                torch.cuda.synchronize(self.device)
            except Exception:
                pass
        if self.graph is not None:
            reset = getattr(self.graph, "reset", None)
            if callable(reset):
                try:
                    reset()
                except Exception:
                    pass
            self.graph = None
        self._sync_event = None
        self.copy_ops.clear()
        self.seed_ops.clear()
        self._cpu_strips = None
        self._cpu_skills = None
        self.gpu_strips = None
        self.gpu_skills = None
        self.gpu_prev_whiteness = None
        self.gpu_strip_mask = None
        self.gpu_skill_weights = None
        self.ema_vec = None
        self.ema_init = None
        self.prev_cd_vec = None
        self.baseline_vec = None
        self.threshold_vec = None
        self.release_vec = None
        self.gpu_packed = None
        self.cpu_packed = None
        self.gpu_flags_out = None
        self.cpu_flags_out = None
        self._prev_strip_valid = None
        self._prev_skill_valid = None
        self._prev_skill_raw_vec = None
