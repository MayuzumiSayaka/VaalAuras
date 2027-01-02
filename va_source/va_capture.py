"""Background capture loop, OCR orchestration, and effect detection."""

import contextlib
import copy
import ctypes
import gc
import math
import os
import sys
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np

cv2.setNumThreads(1)

from va_capture_backend import (
    _box_contains,
    _clamp_box,
    _create_dxcam_for_monitor,
    _DxgiMultiRoiCapture,
    _open_mss,
    _watchdog_capture_changed,
    _watchdog_sample,
    foreground_window_rect,
    is_ctrl_pressed,
    is_poe2_in_foreground,
    monitor_index_for_rect,
    scaled_box,
)
from va_charms import CHARM_SCAN_INTERVAL, CharmDetector, charm_capture_box
from va_flasks import FLASK_SCAN_INTERVAL, FlaskDetector, flask_capture_box
from va_incidents import ResourceOcrIncidents
from va_config import (
    DEFAULT_POLL_DELAY,
    DEFAULT_RESOURCE_ANCHORS,
    DEFAULT_SKILL_REGIONS,
    EFFECT_CAPTURE_PROBE_INTERVAL,
    LABEL_REQUIRED_RESOURCES,
    EFFECT_CATALOGS,
    EFFECT_SCAN_INTERVAL,
    buff_weapon_set_holds,
    FOREGROUND_POLL_INTERVAL,
    effect_capture_enabled,
    exerted_counter_config,
    is_warcry_skill,
    REFERENCE_SIZE,
    RESOURCE_LABEL_CHECK_INTERVAL,
    RESOURCE_MAX_CONFIRM_WINDOW,
    RESOURCE_MAX_RECHECK_INTERVAL,
    SEARCH,
    SIDE_ORDER,
    SKILL_REGION_ROWS,
    STAT_NAMES,
)
from va_boss_tracking import (
    BOSS_SCAN_INTERVAL,
    BossFrameDetector,
    boss_frame_capture_box,
)
from va_debuff_detection import BuffDetector, DebuffDetector
from va_death_recap import (
    DeathRecapRecorder,
    DeathRecapStore,
    DeathSummaryScraper,
    death_summary_capture_box,
    enemy_nameplate_box,
    replay_capture_box,
)
from va_debuff_tracking import DebuffTracker, TEMPORAL_CHAINS, fill_unread_debuff_badges
from va_game_screens import (
    GAME_SCREEN_POLL_INTERVAL, GameScreenDetector, gameplay_capture_box,
    panel_capture_box, pause_capture_box,
)
from va_gc import can_collect_here
from va_gpu_backend import DirectMLOcrBackend, configure_rocm_env, resolve_detection_backend
from va_perf_monitor import (
    exception_details,
    add_thread_gpu_ms,
    is_perf_tracking_active,
    monitor_refresh_hz,
    reset_thread_gpu_ms,
    take_thread_gpu_ms,
    trim_process_working_set,
)
from va_resources import (
    Stat,
    _calibrate_side_strips,
    _channel_bounds,
    _clipped_life_maximum,
    _conflicting_resource_rows,
    _easyocr_resource_pair,
    _explicit_resource_pair,
    _HudLabel,
    _left_hud_column,
    _life_digit_span,
    _life_read_mismatch,
    _life_strip_width,
    _open_ocr_reader,
    _parse_number_pair,
    _read_anchored_resource,
    _read_extrapolated_mana,
    _read_hud_labels,
    _read_labeled_resource,
    _read_life_digits,
    _read_native_resource_pair,
    _recognize_isolated_resources,
    _resource_glyph_ink,
    _resource_glyphs_match,
    _resource_scan_ink,
    _small_resource_max_change,
)
from va_sound_alerts import BUFF_SOUND_GROUPS, RESOURCE_SOUND_STATS, cooldown_swipe_finished
from va_skill_profiles import (
    AMMO_MIRROR_ICONS, skill_profile, slot_has_any_cooldown, slot_stage_cooldowns, slot_tracks_fuel, slot_tracks_glory,
)
from va_skills import (
    _GLORY_SKILLS, _SkillGloryTracker, _SkillStageMatcher, _SkillSwipeTracker, _auto_skill_regions,
    _has_skill_artwork_detail, _is_empty_skill_slot, _skill_artwork_roi, _skill_counts_in_frame, _skill_exerted_in_frame,
    _glory_became_full, _skill_glory_box, _skill_glory_dimmed,
    _skill_name_key, _skill_ready_brightness, detect_skill_keybinds,
)
from va_watchdog import ClientAreaLog, HudWatchdog, STALL_SECONDS


RESOURCE_CRAFT_INTERVAL = 0.30
_FOCUS_SETTLE_SECONDS = 0.50
_FOCUS_REFRESH_WINDOW = 0.20
_SKILL_CAL_MAX_ATTEMPTS = 8
_SKILL_ROSTER_INTERVAL = 8.0
_SKILL_ROSTER_RETRY = 0.25
_SKILL_ROSTER_ATTEMPTS = 4
_SKILL_ROSTER_FOCUS_SETTLE = 2.0
_SKILL_ROSTER_MODIFIER_SETTLE = 0.5
_SKILL_CAL_RETRY_DELAY = 0.14
_SKILL_CAL_CONFIRM_STABLE = 2
_SKILL_CAL_UNRESOLVED_STABLE = 4
_SKILL_CAL_MAX_DURATION = 2.4
_STARTUP_RES_MAX_ATTEMPTS = 6
_STARTUP_RES_RETRY_DELAY = 0.16
_STARTUP_RES_CONFIRM_STABLE = 2
_STARTUP_RES_MAX_DURATION = 2.0
_VRAM_IDLE_CLEANUP_MB = 32.0
_VRAM_CHECK_INTERVAL = 4.0
_PERIODIC_GC_INTERVAL = 45.0


def _repeat_life_read(crop, accepted, now, *, scan_due):
    """Decide whether the periodic Life check should read the number again.

    Returns ``(reread, same_pixels)``. The same pixels cannot show a new number,
    so the caller keeps the accepted read and waits until the next interval.
    """
    if not scan_due or accepted is None or now - accepted[2] < 1.0:
        return False, False
    previous = accepted[0]
    if crop.shape == previous.shape and np.array_equal(crop, previous):
        return False, True
    return True, False


def _reclaim_cuda_idle_cache(torch_mod, device, *, force=False, min_idle_mb=_VRAM_IDLE_CLEANUP_MB):
    """Release idle PyTorch CUDA/ROCm caching-allocator blocks when forced or above min_idle_mb."""
    if torch_mod is None or device is None or getattr(device, "type", None) != "cuda":
        return False
    cuda_mod = getattr(torch_mod, "cuda", None)
    if cuda_mod is None:
        return False
    try:
        if not force:
            reserved = cuda_mod.memory_reserved(device)
            allocated = cuda_mod.memory_allocated(device)
            if not (isinstance(reserved, (int, float)) and isinstance(allocated, (int, float))):
                return False
            if (reserved - allocated) < int(min_idle_mb * 1048576):
                return False
        cuda_mod.empty_cache()
        return True
    except Exception:
        return False


def __getattr__(name):
    if name == "torch":
        import torch as _torch
        globals()["torch"] = _torch
        return _torch
    if name == "_GpuFrameChecker":
        from va_gpu_capture import _GpuFrameChecker as _cls
        globals()["_GpuFrameChecker"] = _cls
        return _cls
    if name == "_GpuCrnnReader":
        from va_gpu_ocr import _GpuCrnnReader as _cls
        globals()["_GpuCrnnReader"] = _cls
        return _cls
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _mod_attr(name):
    val = globals().get(name)
    return __getattr__(name) if val is None else val


def _install_cuda_ocr_gpu_timer(ocr):
    """Time actual CUDA/ROCm EasyOCR invocations without charging surrounding CPU work to gpu_ms."""
    if ocr is None or getattr(ocr, "_vaalauras_gpu_timed", False):
        return ocr
    depth = [0]

    def _wrap(method_name):
        orig = getattr(ocr, method_name, None)
        if not callable(orig):
            return

        def _timed(*args, **kwargs):
            track = depth[0] == 0 and is_perf_tracking_active()
            depth[0] += 1
            t0 = time.perf_counter() if track else 0.0
            try:
                return orig(*args, **kwargs)
            finally:
                depth[0] -= 1
                if track:
                    add_thread_gpu_ms((time.perf_counter() - t0) * 1000.0)

        setattr(ocr, method_name, _timed)

    for method_name in ("readtext", "recognize", "detect"):
        _wrap(method_name)
    try:
        setattr(ocr, "_vaalauras_gpu_timed", True)
    except Exception:
        pass
    return ocr


class _LockedOcrProxy:
    """Serialize EasyOCR calls when the pure-CPU async fallback thread is active."""

    def __init__(self, ocr, lock):
        self._ocr = ocr
        self._lock = lock

    def recognize(self, *args, **kwargs):
        with self._lock:
            return self._ocr.recognize(*args, **kwargs)

    def readtext(self, *args, **kwargs):
        with self._lock:
            return self._ocr.readtext(*args, **kwargs)

    def detect(self, *args, **kwargs):
        with self._lock:
            return self._ocr.detect(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._ocr, name)


class _AsyncCpuOcrWorker:
    """Single-slot latest-wins background runner for slow CPU EasyOCR fallbacks."""

    def __init__(self, run_fn, ocr_lock):
        self._run_fn = run_fn
        self._ocr_lock = ocr_lock
        self._cond = threading.Condition()
        self._generation = 0
        self._pending = None       # (generation, {name: job})
        self._result = None        # (generation, {name: result})
        self._closed = False
        self.last_error = None
        self._thread = threading.Thread(target=self._loop, name="va-cpu-ocr", daemon=True)
        self._thread.start()

    def _loop(self):
        while True:
            with self._cond:
                while self._pending is None and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                gen, jobs = self._pending
                self._pending = None
            try:
                with self._ocr_lock:
                    out = self._run_fn(gen, jobs)
            except Exception as error:
                self.last_error = error
                out = None
            if not out:
                continue
            with self._cond:
                if self._closed or gen != self._generation:
                    continue
                if self._result is not None and self._result[0] == gen:
                    merged = dict(self._result[1])
                    merged.update(out)
                    self._result = (gen, merged)
                else:
                    self._result = (gen, dict(out))

    def submit(self, jobs):
        """Queue newest fallback strip snapshots, merging unstarted strips by name."""
        if not jobs:
            return False
        with self._cond:
            if self._closed:
                return False
            if self._pending is not None and self._pending[0] == self._generation:
                merged = dict(self._pending[1])
                merged.update(jobs)
                self._pending = (self._generation, merged)
            else:
                self._pending = (self._generation, dict(jobs))
            self._cond.notify()
            return True

    def take_result(self):
        with self._cond:
            item = self._result
            self._result = None
            gen = self._generation
        if item is None or item[0] != gen:
            return None
        return item[1]

    def invalidate(self):
        with self._cond:
            self._generation += 1
            self._pending = None
            self._result = None

    def close(self, timeout=2.0):
        with self._cond:
            self._closed = True
            self._generation += 1
            self._pending = None
            self._result = None
            self._cond.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)


def _skill_row_is_gray(frame, frame_box, skill_boxes):
    """Recognize the desaturated town skill row without counting empty slots."""
    offset_x, offset_y, _, _ = frame_box
    inspected = 0
    for x0, y0, x1, y1 in skill_boxes:
        crop = frame[y0 - offset_y:y1 - offset_y, x0 - offset_x:x1 - offset_x]
        if not _has_skill_artwork_detail(crop):
            continue
        height, width = crop.shape[:2]
        inset_y, inset_x = round(height * 0.22), round(width * 0.22)
        artwork = crop[inset_y:height - inset_y, inset_x:width - inset_x]
        darkest, brightest = _channel_bounds(artwork)
        spread = brightest - darkest
        if float((spread <= np.maximum(7, brightest * 0.07)).mean()) < 0.90:
            return False
        inspected += 1
    return inspected >= 3


_ROSTER_ART_TILES = (0, 1, 2, 3, 4, 5, 6, 8)


def _roster_art_is_same_skill_overlay(grid, prev_grid):
    """Return True if a 15x15 slot grid is a badge-updated, dimmed, or swiped version of prev_grid."""
    cur_t = grid.reshape(3, 5, 3, 5, 3).transpose(0, 2, 1, 3, 4).reshape(9, 25, 3)[_ROSTER_ART_TILES, :].astype(np.float32)
    prv_t = prev_grid.reshape(3, 5, 3, 5, 3).transpose(0, 2, 1, 3, 4).reshape(9, 25, 3)[_ROSTER_ART_TILES, :].astype(np.float32)
    cur_l = (cur_t[:, :, 0] + 2.0 * cur_t[:, :, 1] + cur_t[:, :, 2]) * 0.25
    prv_l = (prv_t[:, :, 0] + 2.0 * prv_t[:, :, 1] + prv_t[:, :, 2]) * 0.25
    # Never treat a flat empty slot as the previous skill.
    if float(cur_l.std()) < 5.0 or float(prv_l.std()) < 6.0:
        return False
    if int((np.abs(cur_t - prv_t).mean(axis=(1, 2)) <= 4.0).sum()) >= 6:
        return True
    cur_mean, prv_mean = cur_l.mean(axis=1), prv_l.mean(axis=1)
    darkened = int(((prv_mean >= 20.0) & (cur_mean <= prv_mean * 0.80)).sum())
    brightened = int(((prv_mean >= 20.0) & (cur_mean >= prv_mean * 1.18 + 6.0)).sum())
    if darkened < 2 or brightened > 2:
        return False
    # Reject hue-flipped recolor swaps while allowing neutral desaturation and darkening.
    cur_rgb, prv_rgb = cur_t.sum(axis=1), prv_t.sum(axis=1)
    cur_c = cur_rgb / np.maximum(1.0, cur_rgb.sum(axis=1, keepdims=True)) - (1.0 / 3.0)
    prv_c = prv_rgb / np.maximum(1.0, prv_rgb.sum(axis=1, keepdims=True)) - (1.0 / 3.0)
    alpha = np.clip((cur_c * prv_c).sum(axis=1) / np.maximum(1e-6, (prv_c * prv_c).sum(axis=1)), 0.0, 1.15)
    if float(np.median(np.linalg.norm(cur_c - alpha[:, None] * prv_c, axis=1))) > 0.075:
        return False
    cc, pc = cur_l - cur_mean[:, None], prv_l - prv_mean[:, None]
    cn, pn = np.linalg.norm(cc, axis=1), np.linalg.norm(pc, axis=1)
    valid = (cn >= 4.0) & (pn >= 12.0)
    n_valid = int(valid.sum())
    if n_valid < 4:
        return False
    corrs = np.sort(((cc * pc).sum(axis=1) / np.maximum(1.0, cn * pn))[valid])
    if n_valid >= 5 and float(corrs[-5:].mean()) >= 0.90 and float(corrs[-5]) >= 0.80:
        return True
    return float(corrs[-4:].mean()) >= 0.955 and float(corrs[-4]) >= 0.91


class _SkillRosterScan:
    """Confirm skill names and empty slots on successive gameplay frames."""

    def __init__(self, now):
        self.next_scan = now + _SKILL_ROSTER_INTERVAL
        self.focus_ready_at = now
        self.modifier_ready_at = now
        self.request = None
        self.previous = {}
        self.attempts = 0

    def pause_for_focus(self, now):
        self.focus_ready_at = now + _SKILL_ROSTER_FOCUS_SETTLE
        self.next_scan = self.focus_ready_at
        self.previous, self.attempts = {}, 0

    def pause_for_modifier(self, now):
        self.modifier_ready_at = max(self.modifier_ready_at, now + _SKILL_ROSTER_MODIFIER_SETTLE)
        if self.attempts:
            self.previous, self.attempts = {}, 0

    def due(self, now, *, new_hud, request, cooldown_active=False, paused=False):
        if new_hud or (request is not None and request is not self.request):
            self.next_scan = now + _SKILL_ROSTER_RETRY
            self.request, self.previous, self.attempts = request, {}, 0
        if paused or (cooldown_active and request is None):
            if self.attempts:
                self.previous, self.attempts = {}, 0
            return False
        return now >= max(self.next_scan, self.focus_ready_at, self.modifier_ready_at)

    def observe(self, matches, now):
        stable = {key: name for key, name in matches.items()
                  if key in self.previous and _skill_name_key(name) == _skill_name_key(self.previous[key])}
        self.attempts += 1
        if (stable and len(stable) == len(matches) == len(self.previous)) or self.attempts >= _SKILL_ROSTER_ATTEMPTS:
            self.next_scan = now + _SKILL_ROSTER_INTERVAL
            self.previous, self.attempts = {}, 0
            return stable
        self.next_scan = now + _SKILL_ROSTER_RETRY
        self.previous = matches
        return None


class CaptureWorker:
    """Prepare capture regions and run the detection pipeline."""

    def _tracks_sound(self, group):
        return bool(self.settings["sound_alerts"].get(group))

    def _tracks_effects(self, group):
        sound_active = (
            any(self._tracks_sound(g) for g in BUFF_SOUND_GROUPS)
            if group == "buffs" else self._tracks_sound(group)
        )
        return (sound_active or effect_capture_enabled(self.settings, group)
                or (group == "debuffs" and effect_capture_enabled(self.settings, "buffs")))

    def _tracks_resource(self, name, visibility):
        return visibility.get(name, name != "spirit") or (
            name in RESOURCE_SOUND_STATS and self._tracks_sound(name)
        )

    def _compute_scan_layout(self, monitor):
        mw = int(monitor["width"])
        mh = int(monitor["height"])
        sx = mw / REFERENCE_SIZE[0]
        sy = mh / REFERENCE_SIZE[1]
        zones = self.settings.get("search_zones", SEARCH)
        abs_zones = {
            side: _clamp_box(scaled_box(zones[side], sx, sy), mw, mh)
            for side in ("left", "right")
        }

        skill_cfg = self.settings["skills"]
        cooldown_multiplier = getattr(self, "_skill_cooldown_multiplier", 1.0)
        defer_skill_ready_glow = cooldown_multiplier > 1.0
        skills_enabled = (bool(skill_cfg.get("enabled", True)) or self._tracks_sound("skills")
                          or self._tracks_sound("glory"))
        regions = skill_cfg.get("detect_regions", {})
        slots_meta = []
        skill_scan_regions = {}
        skill_tracking = []
        glory_references = {}
        glory_boxes = {}
        fuel_slots = set()
        dim_references = {}
        stage_specs = {}
        stage_cooldown_maps = {}
        stage_pause_ids = {}
        stage_reset_ids = {}
        catalog = getattr(self, "skill_catalog", None)
        if skills_enabled:
            sound_alerts = self.settings["sound_alerts"]
            sound_skills = sound_alerts.get("skills", {}).keys() | sound_alerts.get("glory", {}).keys()
            for slot in skill_cfg["slots"]:
                slot_id = slot["id"]
                slot_name = slot.get("name", "")
                if not slot.get("enabled", True) and _skill_name_key(slot_name) not in sound_skills:
                    continue
                detect_id = slot.get("detect_id") or slot.get("key", "")
                profile = skill_profile(slot_name)
                configured_cd = float(slot.get("cooldown", 0.0)) * cooldown_multiplier
                dynamic_cd = slot.get("dynamic_cd", False)
                has_stage_cd = False
                if profile.stages:
                    scds = {st_id: val * cooldown_multiplier for st_id, val in slot_stage_cooldowns(slot).items()}
                    stage_cooldown_maps[slot_id] = scds
                    has_stage_cd = any(val > 0 for val in scds.values())
                    pauses = frozenset(st.id for st in profile.stages if st.pauses_prev_cd)
                    if pauses:
                        stage_pause_ids[slot_id] = pauses
                    resets = frozenset(st.id for st in profile.stages if st.resets_prev_cd)
                    if resets:
                        stage_reset_ids[slot_id] = resets
                if detect_id in regions:
                    sbox = _clamp_box(scaled_box(regions[detect_id], sx, sy), mw, mh)
                    if slot.get("enabled", True):
                        skill_scan_regions[detect_id] = regions[detect_id]
                    skill_tracking.append((slot_id, detect_id, _skill_name_key(slot_name), configured_cd, dynamic_cd))
                    slot_icon = slot.get("icon", "")
                    if slot_tracks_glory(slot) or slot_tracks_fuel(slot):
                        reference = _skill_ready_brightness(
                            catalog.icon_path(slot_name, slot_icon) if catalog is not None else None
                        )
                        glory_references[slot_id] = reference
                        glory_boxes[slot_id] = _skill_glory_box(sbox, mw, mh)
                        if slot_tracks_fuel(slot):
                            fuel_slots.add(slot_id)
                    elif catalog is not None and (slot_name or slot_icon):
                        reference = _skill_ready_brightness(catalog.icon_path(slot_name, slot_icon))
                        if reference:
                            dim_references[slot_id] = reference
                    if catalog is not None and slot.get("enabled", True):
                        if len(profile.stages) >= 2:
                            entries = tuple(
                                (st.id, st.icon_key, catalog.icons.get(st.icon_key))
                                for st in profile.stages if catalog.icons.get(st.icon_key)
                            )
                            if len(entries) >= 2:
                                stage_specs[slot_id] = entries
                        elif profile.mirrors_ammo_icons:
                            entries = tuple(
                                (k, k, catalog.icons.get(k))
                                for k in AMMO_MIRROR_ICONS if catalog.icons.get(k)
                            )
                            if len(entries) >= 2:
                                stage_specs[slot_id] = entries
                else:
                    sbox = None
                slots_meta.append((slot_id, sbox, configured_cd, dynamic_cd, has_stage_cd))

        gray_skill_boxes = ()
        if not self.settings["show_overlay_in_hideouts"]:
            gray_skill_boxes = tuple(
                _clamp_box(scaled_box(regions[key], sx, sy), mw, mh)
                for key in SKILL_REGION_ROWS[0] if key in regions
            )
        all_boxes = [abs_zones["left"], abs_zones["right"], *gray_skill_boxes]
        all_boxes.extend(b for _, b, *_ in slots_meta if b is not None)
        all_boxes.extend(glory_boxes.values())
        ux0 = min(b[0] for b in all_boxes)
        uy0 = min(b[1] for b in all_boxes)
        ux1 = max(b[2] for b in all_boxes)
        uy1 = max(b[3] for b in all_boxes)
        union_box = (ux0, uy0, ux1, uy1)

        rel_zones = {
            side: (b[0] - ux0, b[1] - uy0, b[2] - ux0, b[3] - uy0)
            for side, b in abs_zones.items()
        }

        active_slots = []
        inactive_slot_ids = []
        skill_boxes = {}
        for slot_id, sbox, configured_cd, dynamic_cd, has_stage_cd in slots_meta:
            if sbox is None:
                inactive_slot_ids.append(slot_id)
                continue
            left, top, right, bottom = _skill_artwork_roi(sbox)
            roi = (top - uy0, bottom - uy0, left - ux0, right - ux0)
            if (configured_cd > 0 or dynamic_cd or has_stage_cd) and slot_id not in glory_references:
                active_slots.append((slot_id, roi, configured_cd))
            skill_boxes[slot_id] = sbox

        vis_map = self.settings.get("bar_visibility", {})
        tracked_resources = tuple(n for n in STAT_NAMES if self._tracks_resource(n, vis_map))
        sig = (
            int(self.settings.get("monitor", 1)),
            abs_zones["left"],
            abs_zones["right"],
            tracked_resources,
            skills_enabled,
            defer_skill_ready_glow,
            tuple((sid, roi, cd) for sid, roi, cd in active_slots),
            tuple(skill_boxes.items()),
            tuple(inactive_slot_ids),
            tuple(skill_tracking),
            tuple((key, tuple(bounds)) for key, bounds in skill_scan_regions.items()),
            tuple(glory_references.items()),
            tuple(glory_boxes.items()),
            tuple((sid, tuple((a, b) for a, b, _ in entries)) for sid, entries in sorted(stage_specs.items())),
            tuple((sid, tuple(sorted(scds.items()))) for sid, scds in sorted(stage_cooldown_maps.items())),
            gray_skill_boxes,
        )
        return {
            "sig": sig,
            "union_box": union_box,
            "abs_zones": abs_zones,
            "rel_zones": rel_zones,
            "scale": (sx, sy),
            "tracked_resources": tracked_resources,
            "active_slots": active_slots,
            "skills_enabled": skills_enabled,
            "defer_skill_ready_glow": defer_skill_ready_glow,
            "skill_boxes": skill_boxes,
            "skill_scan_regions": skill_scan_regions,
            "skill_tracking": tuple(skill_tracking),
            "warcry_cooldown_slots": frozenset(
                sid for sid, _, name, _, _ in skill_tracking
                if is_warcry_skill(name) or skill_profile(name).cd_bypass or skill_profile(name).cd_reset_skip
            ),
            "dynamic_cooldown_slots": frozenset(sid for sid, _, _, _, dynamic in skill_tracking if dynamic),
            "glory_references": glory_references,
            "glory_boxes": glory_boxes,
            "fuel_slots": frozenset(fuel_slots),
            "gray_skill_boxes": gray_skill_boxes,
            "dim_references": dim_references,
            "stage_specs": stage_specs,
            "stage_cooldown_maps": stage_cooldown_maps,
            "stage_pause_ids": stage_pause_ids,
            "stage_reset_ids": stage_reset_ids,
            "inactive_slot_ids": inactive_slot_ids,
        }

    def _worker_loop(self, stop_event, *, calibration_only=False):
        perf_mon = getattr(self, "perf_monitor", None)
        incidents = getattr(self, "_incident_log", None)
        ocr_incidents = ResourceOcrIncidents() if incidents is not None and not calibration_only else None
        _torch = _mod_attr("torch")
        _crnn_cls = _mod_attr("_GpuCrnnReader")
        _checker_cls = _mod_attr("_GpuFrameChecker")
        dml_backend = None
        use_gpu = False
        use_rocm = False
        device = _torch.device("cpu")
        try:
            cv2.setNumThreads(1)
            try:
                _torch.set_num_threads(1)
                _torch.set_num_interop_threads(1)
            except RuntimeError:
                pass
            backend = resolve_detection_backend(self.settings)
            use_gpu = backend.use_torch_gpu
            use_rocm = backend.use_rocm
            device = backend.torch_device
            if use_gpu:
                if use_rocm:
                    configure_rocm_env()
                try:
                    _torch.cuda.set_device(device)
                except Exception:
                    pass
                # OCR crop widths and batch sizes vary between frames.
                try:
                    _torch.backends.cudnn.benchmark = False
                    if not use_rocm:
                        _torch.backends.cuda.matmul.allow_tf32 = True
                        _torch.backends.cudnn.allow_tf32 = True
                except Exception:
                    pass

            if backend.fallback_reason:
                if incidents is not None:
                    incidents.record("ocr_backend_fallback", target=backend.requested_system,
                                     active_backend=backend.active_system)
                text = ("Using your processor to read the game screen." if backend.active_system == "CPU"
                        else "Using a different graphics option.")
                self.messages.put(("log", (text, backend.fallback_reason)))
            if perf_mon is not None:
                perf_mon.record_event("backend", "Resolved OCR backend", requested=backend.requested_system,
                                      resolved=backend.active_system, gpu=backend.gpu_name,
                                      torch_index=backend.torch_gpu_index, directml_index=backend.dml_index,
                                      fallback=backend.fallback_reason)
            if use_gpu:
                gpu_idx = backend.torch_gpu_index if backend.torch_gpu_index is not None else 0
                self.messages.put(("diagnostic", ("Starting the overlay…",
                                                  f"Loading EasyOCR ({backend.active_system} · {backend.gpu_name})...")))
                ocr = _install_cuda_ocr_gpu_timer(_open_ocr_reader(f"cuda:{gpu_idx}", lazy_detector=True))
            elif backend.use_directml:
                self.messages.put(("diagnostic", ("Starting the overlay…",
                                                  f"Loading EasyOCR (DirectML · {backend.gpu_name})...")))
                ocr = _open_ocr_reader(False, quantize=False)
                dml_backend = DirectMLOcrBackend(ocr, dml_index=backend.dml_index or 0, lazy_craft=True)
                if dml_backend.enabled and incidents is not None:
                    def report_dml_failure(stage, exception):
                        incidents.record("ocr_backend_runtime_fallback", target=stage,
                                         failed_backend="DirectML", active_backend="CPU",
                                         exception=exception)

                    dml_backend.set_fallback_callback(report_dml_failure)
                if not dml_backend.enabled:
                    if incidents is not None:
                        incidents.record("ocr_backend_fallback", target="DirectML", active_backend="CPU")
                    if getattr(ocr, "detector", None) is None or getattr(ocr, "recognizer", None) is None:
                        ocr = _open_ocr_reader(False, lazy_detector=True)
                    if dml_backend.error:
                        self.messages.put(("log", ("Using your processor to read the game screen.",
                                                   f"DirectML unavailable ({dml_backend.error}); using CPU.")))
            else:
                self.messages.put(("diagnostic", ("Starting the overlay…", "Loading EasyOCR (CPU)...")))
                ocr = _open_ocr_reader(False, lazy_detector=True)
            gpu_crnn = _crnn_cls(ocr, device)
            if not (dml_backend is not None and dml_backend.enabled):
                # Trim cold PyTorch/EasyOCR loader pages before waiting for PoE2 or calibrating.
                gc.collect()
                if use_gpu:
                    _reclaim_cuda_idle_cache(_torch, device, force=True)
                trim_process_working_set()
        except Exception as error:
            if incidents is not None:
                incidents.record("ocr_backend_failed", exception=type(error).__name__)
            if perf_mon is not None:
                perf_mon.record_event("error", "OCR initialization failed", **exception_details(*sys.exc_info()))
            if dml_backend is not None:
                dml_backend.release()
            self.messages.put(("status", "error"))
            self.messages.put(("log", ("Couldn’t start reading the game screen.", f"OCR initialization failed: {error}")))
            return

        dml_active = dml_backend is not None and dml_backend.enabled
        camera = None
        multi_roi = None
        checker = None
        cuda_stream = None
        prev_stream = None
        prev_gc_threshold = None
        effect_scans = {}
        charm_detector = None
        flask_detector = None
        game_screens = None
        async_ocr = None
        ocr_lock = threading.RLock()
        cpu_frame = upper_frame = full_frame = init_frame = fallback = None
        recap_recorder = None
        timer_period_set = False
        if sys.platform == "win32":
            try:
                timer_period_set = ctypes.windll.winmm.timeBeginPeriod(1) == 0
            except Exception:
                timer_period_set = False
        try:
            with contextlib.ExitStack() as capture_stack:
                capture = capture_stack.enter_context(_open_mss())
                monitor = self._selected_monitor(capture)
                monitor_idx = int(self.settings.get("monitor", 1))
                camera = _create_dxcam_for_monitor(monitor, monitor_idx)
                dxcam_available_at_start = camera is not None
                dxcam_reattach_after = math.inf
                dxcam_reattach_backoff = 12.0
                mss_lower_streak = 0
                multi_roi = (
                    _DxgiMultiRoiCapture(camera, monitor["width"], monitor["height"])
                    if camera is not None
                    else None
                )
                live_polling = False
                if multi_roi is not None and multi_roi.enabled:
                    backend_name = "DXcam ROI-GPU"
                else:
                    backend_name = "DXcam BGRA" if camera is not None else "mss fallback"
                if incidents is not None and camera is None and sys.platform == "win32":
                    incidents.record("capture_backend_fallback", target="DXcam", active_backend="MSS")
                engine_name = backend.active_system if use_gpu else ("DirectML" if dml_active else "CPU")
                if perf_mon is not None:
                    perf_mon.set_monitor_refresh_hz(monitor_refresh_hz(monitor))
                    perf_mon.set_active_backend(
                        engine_name,
                        cuda_index=(backend.torch_gpu_index if use_gpu else None),
                        dml_index=backend.dml_index,
                    )

                @contextlib.contextmanager
                def default_cuda_stream():
                    if use_gpu and cuda_stream is not None and prev_stream is not None:
                        try:
                            cuda_stream.synchronize()
                        except Exception:
                            pass
                        _torch.cuda.set_stream(prev_stream)
                        try:
                            with _torch.inference_mode(False):
                                yield
                        finally:
                            try:
                                prev_stream.synchronize()
                            except Exception:
                                pass
                            _torch.cuda.set_stream(cuda_stream)
                    elif use_gpu:
                        with _torch.inference_mode(False):
                            yield
                    else:
                        yield
                if gpu_crnn.enabled:
                    if getattr(gpu_crnn, "use_cuda_graphs", False):
                        ocr_mode = "CRNN-Graph"
                    elif getattr(gpu_crnn, "infer_dtype", None) == _torch.float16:
                        ocr_mode = "CRNN-FP16"
                    else:
                        ocr_mode = "CRNN-FP32"
                else:
                    ocr_mode = "EasyOCR"
                self.messages.put(("diagnostic", ("Looking for Path of Exile 2…",
                                                  f"Ready ({backend_name} · {engine_name} + {ocr_mode}). Scanning…")))

                layout = self._compute_scan_layout(monitor)
                if perf_mon is not None:
                    perf_mon.record_event("capture", "Capture initialized", capture_backend=backend_name,
                                          engine=engine_name, ocr_mode=ocr_mode, monitor_index=monitor_idx,
                                          monitor_box={k: monitor[k] for k in ("left", "top", "width", "height")},
                                          resource_zones=layout["abs_zones"])
                last_layout_ver = self._layout_version

                calibrated_strips = {}
                verified_number_rows = set()
                strip_corridors = []
                parse_fail_counts = {}
                last_strip_scan = {}
                last_native_ocr_retry = {}
                last_native_decode = [-math.inf]
                native_read_cache = {}
                native_slash_hints = {}
                accepted_strips = {}
                last_scanned_ink = {}
                pending_resource_reads = set()
                verified_maximums = {}
                swipe_trackers = {}
                watched_cooldown_swipes = set()
                glory_trackers = {}
                exerted_trackers = {}
                exerted_cache = {}
                stage_matchers = {}
                skill_darkness = {}
                last_sent_skills = None
                last_sent_exerted = None
                last_sent_stages = None
                checker_stats = ()
                active_grab_box = layout["union_box"]
                last_diagnostic = None
                last_diag_time = 0.0
                last_touch_time = 0.0
                last_recal_attempt = {"left": 0.0, "right": 0.0}
                ocr_tuning = self.settings.get("ocr_tuning", {})
                use_spatial_mem = bool(ocr_tuning.get("use_spatial_memory", True))
                chroma_reject = float(ocr_tuning.get("chroma_reject", 0.68))
                corridor_margin = float(ocr_tuning.get("corridor_margin", 0.52))
                halo_weight = float(ocr_tuning.get("halo_weight", 0.45))
                screen_boxes = {
                    "panel": panel_capture_box(monitor["width"], monitor["height"]),
                    "pause": pause_capture_box(monitor["width"], monitor["height"]),
                    "gameplay": gameplay_capture_box(monitor["width"], monitor["height"]),
                }
                # Menu, effect and charm probes only need a stream switch when they actually read text.
                use_async_cpu_ocr = (
                    not use_gpu and not dml_active and not calibration_only and bool(gpu_crnn.enabled)
                )
                probe_ocr = ocr
                if use_gpu and ocr is not None:
                    probe_ocr = SimpleNamespace(recognize=default_cuda_stream()(ocr.recognize))
                elif use_async_cpu_ocr and ocr is not None:
                    probe_ocr = _LockedOcrProxy(ocr, ocr_lock)
                game_screens = GameScreenDetector(probe_ocr, monitor["height"])
                async_strip_seq = {}
                async_worker_gen = [-1]
                async_worker_native_cache = {}
                async_worker_last_retry = {}
                async_worker_last_decode = [-math.inf]

                def invalidate_async_ocr():
                    async_strip_seq.clear()
                    if async_ocr is not None:
                        async_ocr.invalidate()

                def _decode_packed_crnn_strips(
                    strips_tensor, strip_indices, strip_dims, corridors,
                    names, raw_crops, stat_map, verified_rows, verified_max_map,
                    isolated_map, now_ts, native_cache, native_retry, native_decode_box,
                    craft_ctx_factory,
                ):
                    """Run packed CRNN + bright VFX voting + rate-limited CRAFT fallback."""
                    fallback_inputs = {}
                    ov_stage1, lum_stage1 = gpu_crnn.recognize_packed(
                        strips_tensor, strip_indices, strip_dims,
                        corridors=corridors, chroma_reject=chroma_reject,
                        corridor_margin=corridor_margin, halo_weight=halo_weight,
                        fallback_inputs=fallback_inputs,
                    )
                    outcomes = []
                    pending_results = []
                    fallback_pos = []
                    fallback_orig = []
                    for pos, orig_i in enumerate(strip_indices):
                        name = names[pos]
                        st = stat_map[name]
                        prev_max = st.max
                        ov_text, ov_conf = ov_stage1[pos]
                        lum_text, lum_conf = lum_stage1[pos]

                        ov_pair = _parse_number_pair(ov_text, prev_max=prev_max)
                        lum_pair = _parse_number_pair(lum_text, prev_max=prev_max)
                        if ov_pair is not None and lum_pair is not None and ov_pair == lum_pair:
                            pair1 = ov_pair
                            conf1 = max(ov_conf, lum_conf, 0.5 * (ov_conf + lum_conf) + 0.15)
                        elif ov_pair is not None and ov_conf >= 0.45:
                            pair1 = ov_pair
                            conf1 = ov_conf
                        elif lum_pair is not None:
                            pair1 = lum_pair
                            conf1 = lum_conf * 0.85
                        else:
                            pair1 = ov_pair
                            conf1 = ov_conf

                        explicit_overlay = _explicit_resource_pair(ov_text) if ov_conf >= 0.80 else None
                        explicit_luminance = _explicit_resource_pair(lum_text) if lum_conf >= 0.80 else None
                        explicit_pairs = (explicit_overlay, explicit_luminance)
                        isolated_pair = isolated_map.get(name)
                        if isolated_pair is not None and isolated_pair in explicit_pairs:
                            if (isolated_pair[1] == prev_max
                                    or _small_resource_max_change(isolated_pair, prev_max)):
                                confirmed_chg = isolated_pair[1] != prev_max
                                outcomes.append((name, isolated_pair, prev_max, True, confirmed_chg, None, confirmed_chg))
                                continue
                        if explicit_overlay == explicit_luminance == (0, 0):
                            outcomes.append((name, (0, 0), prev_max, True, False, None, False))
                            continue
                        need_fb = (
                            pair1 is None
                            or name in isolated_map
                            or st.needs_digit_confirmation(pair1)
                            or conf1 < 0.75
                            or (prev_max is not None and pair1[1] != prev_max)
                            or (ov_pair is not None and lum_pair is not None and ov_pair != lum_pair)
                            # A single parseable image view is not enough when
                            # coloured effects can imitate bright HUD strokes.
                            or ((ov_pair is None) != (lum_pair is None))
                        )
                        corroborated = (
                            pair1 is not None and pair1 == ov_pair == lum_pair
                            and min(ov_conf, lum_conf) >= 0.80 and pair1 in explicit_pairs
                            and not st.needs_digit_confirmation(pair1)
                        )
                        confirmed_chg = False
                        clear_verified = False
                        verified = verified_max_map.get(name)
                        if (verified and pair1 is not None and pair1[1] == verified[0]
                                and 0 < now_ts - verified[1] <= RESOURCE_MAX_CONFIRM_WINDOW
                                and pair1 in explicit_pairs):
                            confirmed_chg = True
                            clear_verified = True
                            need_fb = False
                        elif (name in verified_rows and explicit_overlay == explicit_luminance == pair1
                              and _small_resource_max_change(pair1, prev_max)):
                            # Skills can toggle a real maximum and spend the resource on the same frame.
                            # Agreeing reads can restore a recently seen maximum immediately.
                            if pair1[1] == st.previous_max:
                                confirmed_chg = True
                            need_fb = False
                        pending_results.append([
                            name, pair1, prev_max, ov_pair, ov_conf, lum_pair, lum_conf,
                            corroborated, confirmed_chg, None, clear_verified,
                        ])
                        if need_fb:
                            fallback_pos.append(len(pending_results) - 1)
                            fallback_orig.append(orig_i)

                    if fallback_orig:
                        fb_all = gpu_crnn.recognize_bright_fallback_batch(
                            strips_tensor, fallback_orig, strip_dims,
                            corridors=corridors, chroma_reject=chroma_reject,
                            corridor_margin=corridor_margin, fallback_inputs=fallback_inputs,
                        )
                        for fb_idx, res_pos in enumerate(fallback_pos):
                            item = pending_results[res_pos]
                            name, primary_pair, prev_max, ov_pair, ov_conf, lum_pair, lum_conf = item[:7]
                            st = stat_map[name]
                            check_digits = st.needs_digit_confirmation(primary_pair)
                            isolated_pair = isolated_map.get(name)
                            votes = {}
                            vote_sources = {}

                            def add_vote(pair, weight, source):
                                votes[pair] = votes.get(pair, 0.0) + float(weight)
                                vote_sources.setdefault(pair, set()).add(source)

                            if ov_pair is not None and ov_conf >= 0.25:
                                add_vote(ov_pair, ov_conf * 1.10, "overlay")
                            if lum_pair is not None and lum_conf >= 0.25:
                                add_vote(lum_pair, lum_conf * 1.15, "luminance")
                            base = fb_idx * 6
                            for proj_k, (ctext, cconf) in enumerate(fb_all[base : base + 6]):
                                cpair = _parse_number_pair(ctext, prev_max=prev_max)
                                if cpair is not None and cconf >= 0.20:
                                    w_proj = 1.10 if proj_k <= 3 else 1.05
                                    add_vote(cpair, cconf * w_proj, f"fallback:{proj_k}")

                            # CRAFT keeps the captured RGB color near bright strokes, which can
                            # recover text distorted by the other HUD-isolation projections.
                            native_pair = None
                            native_conf = 0.0
                            native_last = native_retry.get(name, 0.0)
                            small_max_change = _small_resource_max_change(primary_pair, prev_max)
                            urgent_native = check_digits or small_max_change
                            native_interval = (0.15 if urgent_native
                                               else 0.45 if isolated_pair else 0.60)
                            if now_ts - native_last >= native_interval:
                                raw_strip = raw_crops[name]
                                read_key = (raw_strip.shape, prev_max, raw_strip.tobytes())
                                cached = native_cache.get(name)
                                if cached is not None and cached[0] == read_key:
                                    native_retry[name] = now_ts
                                    native_pair, native_conf = cached[1]
                                elif time.monotonic() - native_decode_box[0] >= (
                                    RESOURCE_CRAFT_INTERVAL / 2 if urgent_native else RESOURCE_CRAFT_INTERVAL
                                ):
                                    native_retry[name] = now_ts
                                    native_decode_box[0] = time.monotonic()
                                    with craft_ctx_factory():
                                        native_pair, native_conf = _easyocr_resource_pair(
                                            ocr, raw_strip, prev_max=prev_max
                                        )
                                    if native_pair is not None and native_conf >= 0.48:
                                        native_cache[name] = (read_key, (native_pair, native_conf))
                                if native_conf >= 0.80 and _small_resource_max_change(native_pair, prev_max):
                                    # Keep only evidence for the maximum. The next
                                    # projection supplies the current value.
                                    item[9] = native_pair[1]
                                if isolated_pair and native_pair == isolated_pair and native_conf >= 0.62:
                                    if _small_resource_max_change(native_pair, prev_max):
                                        item[8] = True
                                        item[10] = True
                                    item[1], item[7] = native_pair, True
                                    continue
                                if (check_digits and native_pair is not None and native_conf >= 0.80
                                        and native_pair[1] == prev_max):
                                    item[1] = native_pair
                                    item[7] = ((native_pair == ov_pair and ov_conf >= 0.80)
                                               or (native_pair == lum_pair and lum_conf >= 0.80))
                                    continue
                                if native_pair is not None and native_conf >= 0.25:
                                    add_vote(native_pair, native_conf * 1.55, "easyocr-craft")

                            if votes:
                                ranked = sorted(
                                    votes.items(),
                                    key=lambda kv: kv[1] * (
                                        1.22 if (prev_max is not None and kv[0][1] == prev_max) else 1.0
                                    ),
                                    reverse=True,
                                )
                                best_pair, best_raw = ranked[0]
                                best_rank = best_raw * (
                                    1.22 if (prev_max is not None and best_pair[1] == prev_max) else 1.0
                                )
                                second_rank = 0.0
                                if len(ranked) > 1:
                                    second_pair, second_raw = ranked[1]
                                    second_rank = second_raw * (
                                        1.22 if (prev_max is not None and second_pair[1] == prev_max) else 1.0
                                    )
                                support = len(vote_sources.get(best_pair, ()))
                                margin = best_rank - second_rank
                                # Reject a plausible-looking but projection-specific OCR guess.
                                # It will be retried on a fresh frame by the existing retry path.
                                craft_veto = (
                                    native_pair is not None
                                    and native_conf >= 0.62
                                    and native_pair != best_pair
                                )
                                craft_repair = (
                                    native_pair == best_pair
                                    and native_conf >= 0.48
                                    and (prev_max is None or native_pair[1] == prev_max)
                                )
                                needs_native = st.needs_digit_confirmation(best_pair) or (
                                    prev_max is not None and best_pair[1] != prev_max
                                )
                                native_confirms = native_pair == best_pair and native_conf >= 0.62
                                if not craft_veto and (not needs_native or native_confirms) and (
                                    (support >= 2 and best_raw >= 0.50 and margin >= 0.08)
                                    or craft_repair
                                ):
                                    item[1] = best_pair
                                    if native_confirms and _small_resource_max_change(best_pair, prev_max):
                                        item[8] = True
                                        item[10] = True
                                    item[7] = (
                                        item[7] and best_pair == primary_pair
                                        or best_pair == native_pair and native_conf >= 0.62 and support >= 2
                                    )
                                else:
                                    item[1] = None
                            else:
                                item[1] = None
                            if (item[1] is None and isolated_pair is not None and isolated_pair[1] == prev_max
                                    and (native_conf < 0.62 or native_pair == isolated_pair)):
                                # Keep a readable isolated value eligible for confirmation on the next frame.
                                item[1], item[7] = isolated_pair, False

                    outcomes.extend(
                        (item[0], item[1], item[2], item[7], item[8], item[9], item[10])
                        for item in pending_results
                    )
                    return outcomes

                def _run_async_cpu_fallback(gen, jobs):
                    if gen != async_worker_gen[0]:
                        async_worker_gen[0] = gen
                        async_worker_native_cache.clear()
                        async_worker_last_retry.clear()
                        async_worker_last_decode[0] = -math.inf
                    if not jobs:
                        return {}
                    now_ts = time.monotonic()
                    with _torch.inference_mode():
                        number_crops = {
                            name: job["crop"]
                            for name, job in jobs.items()
                            if job["in_verified_rows"] and job["prev_max"] is not None
                        }
                        geometry_cache = {}
                        isolated = _recognize_isolated_resources(
                            ocr, number_crops, gpu_reader=gpu_crnn, geometry_cache=geometry_cache
                        ) if number_crops else {}
                        stat_views = {}
                        for name, job in jobs.items():
                            st = Stat()
                            st.cur = job["cur"]
                            st.max = job["prev_max"]
                            st.previous_max = job["previous_max"]
                            stat_views[name] = st
                        lum_targets = {
                            name: crop for name, crop in number_crops.items()
                            if name not in isolated or (
                                isolated[name] == (0, 0) and jobs[name]["prev_max"] != 0
                            ) or (
                                isolated[name][1] == jobs[name]["prev_max"]
                                and stat_views[name].needs_current_confirmation(isolated[name])
                            )
                        }
                        luminance_reads = _recognize_isolated_resources(
                            ocr, lum_targets, projection="luminance",
                            gpu_reader=gpu_crnn, geometry_cache=geometry_cache,
                        ) if lum_targets else {}
                        matching_views = {
                            name for name, pair in luminance_reads.items()
                            if pair == isolated.get(name)
                        }
                        for name, pair in luminance_reads.items():
                            isolated.setdefault(name, pair)

                        out = {}
                        for name, pair in isolated.items():
                            job = jobs[name]
                            prev_max = job["prev_max"]
                            maximum = pair[1]
                            if maximum == prev_max:
                                if name in matching_views or not stat_views[name].needs_current_confirmation(pair):
                                    out[name] = (
                                        job["seq"], pair, prev_max, name in matching_views,
                                        False, None, True, job["crop"], job["ink"],
                                    )
                                continue
                            if pair == (0, 0) and name in matching_views:
                                out[name] = (
                                    job["seq"], pair, prev_max, True,
                                    False, None, False, job["crop"], job["ink"],
                                )
                                continue
                            verified = job["verified_max"]
                            if (verified and maximum == verified[0]
                                    and 0 < now_ts - verified[1] <= RESOURCE_MAX_CONFIRM_WINDOW):
                                out[name] = (
                                    job["seq"], pair, prev_max, name in matching_views,
                                    True, None, True, job["crop"], job["ink"],
                                )

                        bright_targets = {
                            name: crop for name, crop in number_crops.items()
                            if name not in out
                        }
                        if bright_targets:
                            bright_reads = _recognize_isolated_resources(
                                ocr, bright_targets, projection="bright", gpu_reader=gpu_crnn,
                            )
                            for name, bright in bright_reads.items():
                                job = jobs[name]
                                if bright[1] == job["prev_max"]:
                                    isolated[name] = bright
                                    out[name] = (
                                        job["seq"], bright, job["prev_max"], False,
                                        False, None, False, job["crop"], job["ink"],
                                    )

                        remaining_jobs = [job for name, job in jobs.items() if name not in out]
                        if not remaining_jobs:
                            return out

                        max_h = max(job["strip_dim"][0] for job in remaining_jobs)
                        max_w = max(job["strip_dim"][1] for job in remaining_jobs)
                        packed_strips = _torch.zeros((len(remaining_jobs), max_h, max_w, 3), dtype=_torch.uint8)
                        packed_dims = []
                        packed_corridors = []
                        for idx, job in enumerate(remaining_jobs):
                            sh, sw = job["strip_dim"]
                            packed_strips[idx, :sh, :sw, :3].copy_(job["gpu_strip"])
                            packed_dims.append((sh, sw))
                            packed_corridors.append(job["corridor"])
                        outcomes = _decode_packed_crnn_strips(
                            packed_strips, list(range(len(remaining_jobs))), packed_dims, packed_corridors,
                            [job["name"] for job in remaining_jobs],
                            {job["name"]: job["crop"] for job in remaining_jobs},
                            stat_views,
                            {job["name"] for job in remaining_jobs if job["in_verified_rows"]},
                            {job["name"]: job["verified_max"] for job in remaining_jobs if job["verified_max"] is not None},
                            isolated, now_ts, async_worker_native_cache, async_worker_last_retry,
                            async_worker_last_decode, contextlib.nullcontext,
                        )
                        for name, pair, prev_max, corr, conf_chg, ver_val, clr_ver in outcomes:
                            job = jobs[name]
                            out[name] = (
                                job["seq"], pair, prev_max, corr, conf_chg, ver_val, clr_ver,
                                job["crop"], job["ink"],
                            )
                        return out

                if use_async_cpu_ocr:
                    async_ocr = _AsyncCpuOcrWorker(_run_async_cpu_fallback, ocr_lock)
                count_cache = {}
                last_screen_probe = -math.inf
                resume_pending = False
                focus_resume_pending = False
                focus_resume_at = None
                focus_refresh_until = -math.inf
                sound_resource_readings = {}
                resource_diagnostics = {}
                last_logged_layout = None
                skill_signals = {}
                hud_frames = no_new_frame = 0
                next_capture_report = time.monotonic() + 5.0

                def publish_resource_alerts():
                    for name, reading in sound_resource_readings.items():
                        if self._tracks_sound(name):
                            self.messages.put(("sound_resource", (stop_event, name, reading)))

                def rebuild_checker(seed_frame=None, *, reset_skills=False):
                    nonlocal checker, checker_stats, active_grab_box, strip_corridors, last_logged_layout
                    invalidate_async_ocr()
                    with _torch.inference_mode(False):
                        accepted_strips.clear()
                        last_scanned_ink.clear()
                        native_slash_hints.clear()
                        pending_resource_reads.clear()
                        verified_maximums.clear()
                        verified_number_rows.intersection_update(calibrated_strips)
                        baselines = {}
                        if checker is not None:
                            if not reset_skills:
                                baselines = {sid: level for (sid, _, _), level in
                                             zip(checker.active_slots, checker.baseline_vec.tolist())}
                            checker.release(cuda_stream)
                            checker = None

                        tracked = set(layout["tracked_resources"])
                        strip_boxes = [
                            (n, calibrated_strips[n]) for n in STAT_NAMES
                            if n in calibrated_strips and n in tracked
                        ]
                        ux0, uy0, _, _ = layout["union_box"]
                        sx_l, sy_l = layout["scale"]
                        if use_spatial_mem:
                            strip_corridors = [
                                None if n in SIDE_ORDER["left"] and "corrupted blood" in side_labels.get("left", ())
                                else self.anchor_memory.get_strip_corridor(n, box, (ux0, uy0), sx_l, sy_l)
                                for n, box in strip_boxes
                            ]
                        else:
                            strip_corridors = [None for _ in strip_boxes]

                        if strip_boxes:
                            roi_boxes = [box for _, box in strip_boxes] + [
                                (y0 - uy0, y1 - uy0, x0 - ux0, x1 - ux0)
                                for x0, y0, x1, y1 in (
                                    *layout["skill_boxes"].values(), *layout["glory_boxes"].values(),
                                    *layout["gray_skill_boxes"],
                                )
                            ]
                            # Keep both left number columns in the live frame between calibrations.
                            lx, ly, lr, lb = layout["rel_zones"]["left"]
                            roi_boxes.append((ly, lb, lx, lr))
                            rx0 = min(b[2] for b in roi_boxes)
                            ry0 = min(b[0] for b in roi_boxes)
                            rx1 = max(b[3] for b in roi_boxes)
                            ry1 = max(b[1] for b in roi_boxes)
                            active_grab_box = (ux0 + rx0, uy0 + ry0, ux0 + rx1, uy0 + ry1)
                            roi_offset = (rx0, ry0)
                        else:
                            active_grab_box = layout["union_box"]
                            roi_offset = (0, 0)

                        checker_device = _torch.device("cpu") if use_gpu else device
                        checker = _checker_cls(
                            checker_device, strip_boxes, layout["active_slots"], skill_darkness, baselines,
                            roi_offset=roi_offset, corridors=strip_corridors
                        )
                        checker_stats = tuple(self.stats[n] for n in checker.strip_names)
                        if seed_frame is not None and checker.n_strips > 0:
                            checker.seed_prev_strips_from_cpu_frame(seed_frame)
                        if cuda_stream is not None:
                            checker.build_graph(cuda_stream)
                        if reset_skills:
                            skill_signals.clear()
                        if perf_mon is not None:
                            layout_key = (layout["sig"], tuple(strip_boxes), tuple(skill_darkness))
                            if layout_key != last_logged_layout:
                                last_logged_layout = layout_key
                                perf_mon.record_event(
                                    "capture_layout", "HUD tracking layout",
                                    capture_box=active_grab_box, resource_zones=layout["abs_zones"],
                                    resource_strips=dict(strip_boxes), skill_boxes=layout["skill_boxes"],
                                    unmapped_slots=layout["inactive_slot_ids"], skills_enabled=layout["skills_enabled"],
                                    cooldown_slots=[sid for sid, _, _ in checker.active_slots],
                                    glory_slots=list(layout["glory_boxes"]), calibrated_skill_slots=list(skill_darkness),
                                )

                full_screen_box = (0, 0, int(monitor["width"]), int(monitor["height"]))

                def slice_frame_box(frame, src_box, dst_box):
                    sx0, sy0, sx1, sy1 = src_box
                    dx0, dy0, dx1, dy1 = dst_box
                    if frame is None or dx0 < sx0 or dy0 < sy0 or dx1 > sx1 or dy1 > sy1:
                        return None
                    return frame[dy0 - sy0:dy1 - sy0, dx0 - sx0:dx1 - sx0]

                def grab_union_cpu(region_box, allow_mss=False, *, use_camera=True):
                    ux0, uy0, ux1, uy1 = region_box
                    uw, uh = max(1, ux1 - ux0), max(1, uy1 - uy0)
                    if use_camera and camera is not None:
                        try:
                            frame = camera.grab(region=region_box)
                        except Exception:
                            frame = None
                        if frame is not None and frame.shape == (uh, uw, 4):
                            return frame
                        if not allow_mss:
                            return None
                    try:
                        shot = capture.grab({
                            "left": monitor["left"] + ux0,
                            "top": monitor["top"] + uy0,
                            "width": uw,
                            "height": uh,
                        })
                    except Exception:
                        if camera is None and not live_polling:
                            raise
                        return None
                    return np.asarray(shot)

                def grab_screen_region(box):
                    try:
                        # MSS leaves DXcam's next frame available for the HUD.
                        frame = grab_union_cpu(box, use_camera=False)
                    except Exception:
                        frame = None
                    if (frame is None or not frame[:, :, :3].any()) and camera is not None:
                        # Exclusive Fullscreen / MPO can make MSS BitBlt return a blank frame while DXcam succeeds.
                        cam_frame = grab_union_cpu(box, allow_mss=False, use_camera=True)
                        if cam_frame is not None and cam_frame[:, :, :3].any():
                            return cam_frame
                    return frame

                def probe_game_screens(*, full_frame=None, upper_frame=None, upper_box=None,
                                       lower_frame=None, lower_box=None, screen_crops=None):
                    nonlocal resume_pending, last_screen_probe
                    now = time.monotonic()
                    if now - last_screen_probe < GAME_SCREEN_POLL_INTERVAL:
                        return game_screens.blocked
                    last_screen_probe = now
                    crops = {}
                    for name, box in screen_boxes.items():
                        crop = screen_crops.get(name) if screen_crops else None
                        for frame, frame_box in ((full_frame, full_screen_box),
                                                 (upper_frame, upper_box), (lower_frame, lower_box)):
                            if crop is None and frame is not None and frame_box is not None:
                                crop = slice_frame_box(frame, frame_box, box)
                        crops[name] = grab_screen_region(box) if crop is None else crop
                    was_blocked = game_screens.blocked
                    blocked = game_screens.observe(crops["panel"], crops["pause"], crops["gameplay"],
                                                   time.monotonic())
                    if blocked and not was_blocked and ocr_incidents is not None:
                        ocr_incidents.reset(time.monotonic())
                    if perf_mon is not None and blocked != was_blocked:
                        perf_mon.record_event("capture", "Gameplay HUD probe changed", blocked=blocked,
                                              **{f"{name}_crop": crop is not None for name, crop in crops.items()})
                    if blocked and not resume_pending:
                        resume_pending = True
                        self.messages.put(("game_screen", (stop_event, True)))
                    return blocked

                def wait_for_next_hud(delay):
                    if time.monotonic() < focus_refresh_until:
                        delay = min(delay, FOREGROUND_POLL_INTERVAL)
                    deadline = time.monotonic() + delay
                    # Only probe mid-sleep when polling slowly; fast poll intervals already
                    # probe game screens from the next zero-copy DXcam frame without MSS BitBlts.
                    mid_probe_threshold = max(GAME_SCREEN_POLL_INTERVAL * 2.0, 0.20)
                    while delay > mid_probe_threshold:
                        if stop_event.wait(GAME_SCREEN_POLL_INTERVAL):
                            return
                        if not is_poe2_in_foreground() or probe_game_screens():
                            return
                        delay = max(0, deadline - time.monotonic())
                    stop_event.wait(delay)

                def wait_for_gameplay():
                    blocked_since = None
                    warned_monitor = None
                    logged_stall = False
                    while not stop_event.is_set():
                        if is_poe2_in_foreground():
                            if not probe_game_screens():
                                return True
                            now_wait = time.monotonic()
                            if blocked_since is None:
                                blocked_since = now_wait
                            rect = foreground_window_rect()
                            game_mon = monitor_index_for_rect(capture.monitors[1:], rect)
                            if game_mon is not None and game_mon != monitor_idx:
                                if warned_monitor != game_mon:
                                    warned_monitor = game_mon
                                    msg = (f"Path of Exile 2 is on Monitor {game_mon} "
                                           f"(selected: Monitor {monitor_idx}). Switch Monitor in Settings.")
                                    self.messages.put(("log", (msg, msg)))
                                    if perf_mon is not None:
                                        perf_mon.record_event(
                                            "capture", "PoE2 window is on a different monitor",
                                            selected_monitor=monitor_idx, game_monitor=game_mon, window_rect=rect,
                                        )
                            elif not logged_stall and (now_wait - blocked_since) >= 2.0:
                                logged_stall = True
                                if perf_mon is not None:
                                    perf_mon.record_event(
                                        "capture", "Waiting for gameplay HUD",
                                        selected_monitor=monitor_idx, game_monitor=game_mon, window_rect=rect,
                                        hud_visible=game_screens.last_hud_visible,
                                        open_panels=sorted(game_screens._open_panels),
                                        paused=game_screens.last_paused,
                                    )
                        else:
                            blocked_since = None
                        stop_event.wait(GAME_SCREEN_POLL_INTERVAL)
                    return False

                def calibrate_skill_darkness(seed_frame=None):
                    nonlocal skill_darkness
                    boxes = layout["skill_boxes"]
                    skill_darkness = {}
                    swipe_trackers.clear()
                    glory_trackers.clear()
                    if not boxes:
                        return

                    warcry_slots = layout["warcry_cooldown_slots"]
                    key = (monitor["left"], monitor["top"], monitor["width"], monitor["height"],
                           tuple(sorted(boxes.items())), warcry_slots)
                    previous_key, previous = self._skill_calibration
                    if key != previous_key:
                        previous = {}

                    x0, y0, x1, y1 = zip(*boxes.values())
                    bounds = (min(x0), min(y0), max(x1), max(y1))
                    crops = {sid: [] for sid in boxes}

                    def sample(frame, origin):
                        if frame is None:
                            return
                        ox, oy = origin
                        for sid, (left, top, right, bottom) in boxes.items():
                            crops[sid].append(frame[top - oy:bottom - oy, left - ox:right - ox].copy())

                    if seed_frame is not None and not probe_game_screens():
                        sample(seed_frame, layout["union_box"][:2])
                    for attempt in range(1 if seed_frame is not None else 0, 3):
                        if (game_screens.blocked or stop_event.is_set() or (attempt and stop_event.wait(0.10))
                                or not is_poe2_in_foreground()):
                            break
                        frame = grab_union_cpu(bounds, allow_mss=True)
                        if probe_game_screens():
                            break
                        sample(frame, bounds[:2])
                    if stop_event.is_set():
                        return

                    for sid, (left, top, right, bottom) in boxes.items():
                        tracker = _SkillSwipeTracker(right - left, bottom - top, warcry=sid in warcry_slots)
                        profile = tracker.calibrate(crops[sid], previous.get(sid))
                        if profile is not None:
                            skill_darkness[sid] = profile
                        swipe_trackers[sid] = tracker
                    self._skill_calibration = (key, skill_darkness)

                def grab_hud_cpu(lower_box, upper_box, probe_capture, *, fresh=False,
                                 want_screen_probe=False, upper_prefer_mss=False, mss_mode="both",
                                 extra_rois=None):
                    if fresh:
                        # Desktop Duplication can lag the first presented HUD after a focus switch.
                        lower = grab_screen_region(lower_box)
                        if lower is not None or camera is None:
                            upper = grab_screen_region(upper_box) if upper_box is not None else None
                            return lower, upper, "MSS" if upper_box is not None else None, None, None, None
                    if camera is None:
                        lower = grab_union_cpu(lower_box, use_camera=False) if mss_mode != "upper" else None
                        want_upper = upper_box is not None and mss_mode != "lower"
                        upper = grab_union_cpu(upper_box, use_camera=False) if want_upper else None
                        extra_out = None
                        if extra_rois:
                            extra_out = {k: grab_screen_region(b) for k, b in extra_rois.items()}
                        return lower, upper, ("MSS" if want_upper else None), None, None, extra_out

                    # GPU-side multi-ROI D3D11 staging copy: transfers only HUD strips (~25% of screen)
                    # into one persistent staging texture instead of full 8.3 MB / 33 MB VRAM->RAM copies.
                    if multi_roi is not None and multi_roi.enabled:
                        rois = {"lower": lower_box}
                        if upper_box is not None:
                            rois["upper"] = upper_box
                        if want_screen_probe:
                            for pkey, pbox in screen_boxes.items():
                                if not (_box_contains(lower_box, pbox) or _box_contains(upper_box, pbox)):
                                    rois[pkey] = pbox
                        if extra_rois:
                            used_h = sum(b[3] - b[1] for b in rois.values())
                            for ekey, ebox in extra_rois.items():
                                eh = ebox[3] - ebox[1]
                                if used_h + eh <= monitor["height"]:
                                    rois[ekey] = ebox
                                    used_h += eh
                        handled, roi_frames, present_info = multi_roi.grab_rois(rois)
                        if handled:
                            if roi_frames is not None:
                                lower = roi_frames.get("lower")
                                upper = roi_frames.get("upper") if upper_box is not None else None
                                return (
                                    lower,
                                    upper,
                                    ("DXcam" if upper_box is not None else None),
                                    None,
                                    present_info,
                                    roi_frames,
                                )
                            # DXGI reported no newly presented frame; skip synchronous MSS BitBlts unless
                            # due for a stall probe or an effect row is explicitly pinned to MSS.
                            lower = grab_union_cpu(lower_box, use_camera=False) if probe_capture else None
                            grab_upper = upper_box is not None and (probe_capture or upper_prefer_mss)
                            upper = grab_union_cpu(upper_box, use_camera=False) if grab_upper else None
                            return lower, upper, ("MSS" if grab_upper else None), None, None, None

                    # Fallback: grab a single constant full-monitor DXcam frame so dxcam never reallocates
                    # its D3D11 staging surface between cycles.
                    frame = grab_union_cpu(full_screen_box, allow_mss=False, use_camera=True)
                    if frame is not None:
                        dup = getattr(camera, "_duplicator", None)
                        acc = getattr(dup, "accumulated_frames", 0) if dup is not None else 0
                        ticks = getattr(dup, "latest_frame_ticks", 0) if dup is not None else 0
                        present_info = (
                            (acc, ticks)
                            if isinstance(acc, int) and not isinstance(acc, bool) and acc > 0
                            and isinstance(ticks, int) and not isinstance(ticks, bool)
                            else None
                        )
                        lower = slice_frame_box(frame, full_screen_box, lower_box)
                        upper = slice_frame_box(frame, full_screen_box, upper_box) if upper_box is not None else None
                        extra_out = None
                        if extra_rois:
                            extra_out = {k: slice_frame_box(frame, full_screen_box, b) for k, b in extra_rois.items()}
                        return lower, upper, ("DXcam" if upper_box is not None else None), frame, present_info, extra_out

                    lower = grab_union_cpu(lower_box, use_camera=False) if probe_capture else None
                    grab_upper = upper_box is not None and (probe_capture or upper_prefer_mss)
                    upper = grab_union_cpu(upper_box, use_camera=False) if grab_upper else None
                    return lower, upper, ("MSS" if grab_upper else None), None, None, None

                def auto_calibrate_skills():
                    width, height = monitor["width"], monitor["height"]
                    left, top = round(width * 0.52), round(height * 0.71)
                    sx_s, sy_s = width / REFERENCE_SIZE[0], height / REFERENCE_SIZE[1]
                    regions = {}
                    matches = {}
                    empty_confirm = {}
                    last_frame = None
                    no_progress = 0
                    started_at = time.monotonic()
                    identify = self.settings["skills"]["auto_identify"] and bool(self.skill_catalog.bundled)
                    ctrl_wait_deadline = time.monotonic() + 1.0
                    while is_ctrl_pressed() and time.monotonic() < ctrl_wait_deadline:
                        if stop_event.wait(0.05):
                            return ""
                    for attempt in range(_SKILL_CAL_MAX_ATTEMPTS):
                        if stop_event.is_set() or not is_poe2_in_foreground():
                            break
                        if is_ctrl_pressed():
                            if attempt < _SKILL_CAL_MAX_ATTEMPTS - 1 and stop_event.wait(_SKILL_CAL_RETRY_DELAY):
                                break
                            continue
                        # Prefer fresh MSS on attempt 0 to avoid stale Desktop Duplication frames
                        # immediately after alt-tabbing back from Start Overlay.
                        frame = grab_union_cpu(
                            (left, top, width, height), allow_mss=True, use_camera=(attempt > 0)
                        )
                        if not is_poe2_in_foreground():
                            return ""
                        if is_ctrl_pressed():
                            if attempt < _SKILL_CAL_MAX_ATTEMPTS - 1 and stop_event.wait(_SKILL_CAL_RETRY_DELAY):
                                break
                            continue
                        if probe_game_screens():
                            break
                        if frame is not None:
                            last_frame = frame
                            fh, fw = frame.shape[:2]
                            prev_region_count = len(regions)
                            found = _auto_skill_regions(frame, (left, top), (width, height))
                            if height > 0 and abs((width / height) - (REFERENCE_SIZE[0] / REFERENCE_SIZE[1])) <= 0.02:
                                saved_regions = self.settings["skills"]["detect_regions"]
                                for key, box in found.items():
                                    default = DEFAULT_SKILL_REGIONS[key]
                                    saved = saved_regions.get(key)
                                    # Keep the measured 16:9 artwork box when the scan picks a nearby bevel.
                                    if (all(abs(a - b) <= 10 for a, b in zip(box, default))
                                            and (saved is None
                                                 or all(abs(a - b) <= 10 for a, b in zip(saved, default)))):
                                        found[key] = default.copy()
                            new_matches = {}
                            if identify and found:
                                new_matches = self.skill_catalog.recognize_hud(
                                    frame, found, (left, top), (width, height), matches
                                )
                                matches.update(new_matches)
                            if len(found) > len(regions) or (len(found) == len(regions) and new_matches):
                                regions = found

                            unresolved_artwork = 0
                            unconfirmed_empty = 0
                            if identify and regions:
                                for key, bounds in regions.items():
                                    if key in matches:
                                        empty_confirm.pop(key, None)
                                        continue
                                    x0, y0, x1, y1 = scaled_box(bounds, sx_s, sy_s)
                                    cx0, cy0, cx1, cy1 = x0 - left, y0 - top, x1 - left, y1 - top
                                    valid = 0 <= cx0 < cx1 <= fw and 0 <= cy0 < cy1 <= fh
                                    if (key not in found or not valid
                                            or not _is_empty_skill_slot(frame[cy0:cy1, cx0:cx1, :3])):
                                        empty_confirm[key] = 0
                                        unresolved_artwork += 1
                                    else:
                                        empty_confirm[key] = empty_confirm.get(key, 0) + 1
                                        if empty_confirm[key] < _SKILL_CAL_CONFIRM_STABLE:
                                            unconfirmed_empty += 1

                            complete = len(regions) == len(DEFAULT_SKILL_REGIONS)
                            if complete and (not identify or len(matches) == len(regions)):
                                break
                            if complete and identify and unresolved_artwork == 0 and unconfirmed_empty == 0:
                                break

                            made_progress = (len(regions) > prev_region_count) or bool(new_matches)
                            no_progress = 0 if made_progress else (no_progress + 1)
                            if (no_progress >= _SKILL_CAL_CONFIRM_STABLE
                                    and (not regions or (not complete and attempt >= 2)
                                         or (complete and unresolved_artwork == 0))):
                                break
                            if complete and unresolved_artwork > 0 and no_progress >= _SKILL_CAL_UNRESOLVED_STABLE:
                                break
                            if attempt >= 1 and not calibration_only:
                                target = len(regions) or len(DEFAULT_SKILL_REGIONS)
                                self.messages.put(("diagnostic", (f"{len(matches)} skills found so far.",
                                                                  f"Verifying skills ({len(matches)}/{target})…")))
                        else:
                            no_progress += 1
                            if no_progress >= _SKILL_CAL_CONFIRM_STABLE and attempt >= 2:
                                break
                        if (time.monotonic() - started_at) >= _SKILL_CAL_MAX_DURATION:
                            break
                        if attempt < _SKILL_CAL_MAX_ATTEMPTS - 1 and stop_event.wait(_SKILL_CAL_RETRY_DELAY):
                            break
                    if stop_event.is_set():
                        return ""
                    if last_frame is None:
                        if perf_mon is not None:
                            perf_mon.record_event("skill_calibration", "No usable skill bar frame",
                                                  hud_blocked=game_screens.blocked)
                        return "Couldn’t read the skill bar. Kept the saved positions."
                    rechecked = False
                    if identify:
                        saved = {key: box for key, box in self.settings["skills"]["detect_regions"].items()
                                 if key not in regions}
                        if saved:
                            matches.update(self.skill_catalog.recognize_hud(
                                last_frame, saved, (left, top), (width, height), matches
                            ))
                        empty_regions = {key: regions[key] for key, count in empty_confirm.items()
                                         if count >= _SKILL_CAL_CONFIRM_STABLE and key not in matches}
                        if (empty_regions and not stop_event.wait(_SKILL_CAL_RETRY_DELAY)
                                and is_poe2_in_foreground()):
                            # Check confirmed blanks on a fresh frame before reporting them as empty.
                            frame = grab_union_cpu((left, top, width, height), allow_mss=True, use_camera=False)
                            if frame is not None and not probe_game_screens():
                                checked = self.skill_catalog.recognize_hud(
                                    frame, empty_regions, (left, top), (width, height), matches, include_empty=True,
                                )
                                matches.update({key: checked[key] for key in empty_regions if key in checked})
                                rechecked = True
                    if stop_event.is_set() or not is_poe2_in_foreground():
                        return ""
                    if matches and not game_screens.blocked and not is_ctrl_pressed():
                        self.messages.put(("skill_assignments", (stop_event, matches)))
                    keybind_regions = {**self.settings["skills"]["detect_regions"], **regions}
                    with ocr_lock, default_cuda_stream():
                        detected_keys = detect_skill_keybinds(
                            last_frame, keybind_regions, (left, top), (width, height), ocr=ocr
                        )
                    if detected_keys:
                        self.messages.put(("skill_keybinds", (stop_event, detected_keys)))
                    if regions:
                        self.settings["skills"]["detect_regions"].update(regions)
                        self.messages.put(("schedule_save", None))
                        note = ("Found all 8 skill slots." if len(regions) == len(DEFAULT_SKILL_REGIONS)
                                else "Found the keyboard skill row. Kept the saved mouse skill positions.")
                    else:
                        note = "Couldn’t find the skill rows. Kept the saved positions."
                    if identify:
                        identified = sum(1 for name in matches.values() if name)
                        note += f" Identified {identified} skills." if identified else " Couldn’t identify the skill names."
                    if perf_mon is not None:
                        perf_mon.record_event("skill_calibration", "Scanned skill bar", regions=regions,
                                              auto_identify=identify, matches=matches, startup_rechecked=rechecked)
                    return note

                hint_pitch_map = {"left": None, "right": None}
                last_missing_rescue = {"left": 0.0, "right": 0.0}
                missing_rescue_interval = {"left": 2.0, "right": 2.0}
                right_label_check_interval = RESOURCE_LABEL_CHECK_INTERVAL

                side_labels = {}
                missing_row_probes = {}
                last_right_label_check = -math.inf
                last_right_shift_probe = -math.inf
                last_verified_label_ink = None
                right_side_names = frozenset(SIDE_ORDER["right"])

                def read_right_labels(frame):
                    nonlocal last_right_label_check
                    left, top, right, bottom = layout["rel_zones"]["right"]
                    with ocr_lock, default_cuda_stream():
                        result = _read_hud_labels(ocr, frame[top:bottom, left:right, 2::-1])
                    last_right_label_check = time.monotonic()
                    return result

                def missing_row_probe(frame, side):
                    left, top, right, bottom = layout["rel_zones"][side]
                    zone = frame[top:bottom, left:right, :3].copy()
                    # Blank the full horizontal band of every already-calibrated row (both its
                    # label and numeric digits) so steady labels like Mana/Spirit/Rage never look
                    # like uncalibrated rows and trigger periodic CRAFT recalibrations.
                    zh = zone.shape[0]
                    for name in SIDE_ORDER[side]:
                        if name in calibrated_strips:
                            y0, y1, _x0, _x1 = calibrated_strips[name]
                            by0 = max(0, y0 - top)
                            by1 = min(zh, y1 - top)
                            if by1 > by0:
                                zone[by0:by1, :] = 0
                    ink = _resource_glyph_ink(zone)
                    has_pair = (
                        np.count_nonzero(ink == 2) >= 12
                        and _read_native_resource_pair(zone, scale=layout["scale"][1])[0] is not None
                    )
                    return ink, (zone.min(axis=2) >= 145), has_pair

                def right_label_band_ink(frame):
                    """Extract bright glyph ink solely inside calibrated rows' label columns."""
                    left, top, right, bottom = layout["rel_zones"]["right"]
                    zone = frame[top:bottom, left:right, :3]
                    zh, zw = zone.shape[:2]
                    masked = np.zeros_like(zone)
                    for name in SIDE_ORDER["right"]:
                        if name in calibrated_strips:
                            y0, y1, x0, _x1 = calibrated_strips[name]
                            by0 = max(0, y0 - top)
                            by1 = min(zh, y1 - top)
                            bx1 = max(0, min(zw, x0 - left))
                            if by1 > by0 and bx1 > 0:
                                masked[by0:by1, :bx1] = zone[by0:by1, :bx1]
                    return _resource_glyph_ink(masked)

                def missing_row_ink(frame, side):
                    return missing_row_probe(frame, side)[0]

                def recover_full_life(crop, span, maximum):
                    # Exclude nearby labels and require the decoder to cover the visible digits.
                    scale = layout["scale"][1]
                    left, right, _ = span
                    pad = math.ceil(4 * scale)
                    crop = crop[:, max(0, left - pad):right + pad]
                    pair, *_ = _read_native_resource_pair(
                        crop, scale=scale, prev_max=maximum, min_width=right - left - pad,
                    )
                    if pair and pair[1] == maximum and not _life_read_mismatch(pair, span, scale):
                        return pair
                    with ocr_lock, (contextlib.nullcontext() if gpu_crnn.enabled else default_cuda_stream()):
                        for projection in ("bright", "neutral"):
                            pair = _recognize_isolated_resources(
                                ocr, {"life": crop}, projection=projection, gpu_reader=gpu_crnn,
                            ).get("life")
                            if pair and pair[1] == maximum and not _life_read_mismatch(pair, span, scale):
                                return pair
                    return None

                def run_side_calibration(union_frame, side, keep_on_empty=False, force_reset=False,
                                         force_stats=None, hint_pitch=None, required_labels=(), labels=None, left_crop=None):
                    nonlocal last_verified_label_ink
                    invalidate_async_ocr()
                    ux0, uy0, ux1, uy1 = layout["union_box"]
                    union_size = (max(1, ux1 - ux0), max(1, uy1 - uy0))
                    rx0, ry0, rx1, ry1 = layout["rel_zones"][side]
                    prev_max_map = {n: self.stats[n].max for n in SIDE_ORDER[side] if self.stats[n].max is not None}
                    vis_map = self.settings.get("bar_visibility", {})
                    visible_stats = {n for n in SIDE_ORDER[side] if self._tracks_resource(n, vis_map)}
                    use_prior = use_spatial_mem and not force_reset

                    bgr_np = union_frame[ry0:ry1, rx0:rx1, :3] if left_crop is None else left_crop
                    rgb_np = np.ascontiguousarray(bgr_np[:, :, ::-1])
                    zone = layout["abs_zones"][side]
                    if labels is None:
                        if side == "right":
                            labels = read_right_labels(union_frame)
                        else:
                            with ocr_lock, default_cuda_stream():
                                labels = _read_hud_labels(ocr, rgb_np)
                    column = None
                    if side == "left":
                        scale = layout["scale"][1]
                        column = _left_hud_column(bgr_np, zone[0], scale)
                        if column is not None and column[0]:
                            # The skull may hide the entire label. Reserve the row above Life.
                            y = column[1][0]
                            if not any(label.name == "corrupted blood" for label in labels):
                                if any(label.name == "life" and label.y <= y + 12 * scale for label in labels):
                                    if left_crop is not None:
                                        return False
                                else:
                                    labels = [*labels, _HudLabel("corrupted blood", y, 16 * scale,
                                                                 max(0, 144 * scale - zone[0]))]
                        elif column is not None:
                            labels = [label for label in labels if label.name != "corrupted blood"]
                    label_names = {label.name for label in labels}
                    if side == "left":
                        shifted = "corrupted blood" in label_names
                        if shifted != ("corrupted blood" in side_labels.get("left", ())):
                            keep_on_empty = False
                            use_prior = False
                        if shifted:
                            use_prior = False
                        if not shifted and self.stats["corrupted blood"].cur is not None:
                            self.stats["corrupted blood"].reset()
                            self._bump_stats_version()
                    wrong_rows = _conflicting_resource_rows(calibrated_strips, labels, ry0) if side == "right" else set()
                    if keep_on_empty and side == "right" and "mana" in wrong_rows and "mana" not in label_names:
                        # Do not let a stray untracked label (e.g. quest text misread as "rage" over Mana)
                        # wipe a verified Mana strip and push calibration onto Spirit's row below it.
                        if any(label.name not in visible_stats for label in labels):
                            wrong_rows.discard("mana")
                    if required_labels and label_names.isdisjoint(required_labels) and not wrong_rows:
                        probe_ink, probe_mid, has_pair = missing_row_probe(union_frame, side)
                        # Allow Mana recovery even when quest text obscures the "Mana" label if bright digits exist.
                        if not ("mana" in required_labels and (has_pair or np.count_nonzero(probe_ink == 2) >= 12)):
                            missing_row_probes[side] = (time.monotonic(), probe_ink, probe_mid)
                            return False
                    side_labels[side] = label_names
                    if wrong_rows:
                        for name in wrong_rows:
                            self.stats[name].reset()
                            if name in RESOURCE_SOUND_STATS:
                                sound_resource_readings[name] = (None, None)
                            self._bump_stats_version()
                            prev_max_map.pop(name, None)
                        if use_spatial_mem:
                            for name in SIDE_ORDER["right"]:
                                self.anchor_memory.anchors.pop(name, None)
                    visible_stats.difference_update(LABEL_REQUIRED_RESOURCES - label_names)
                    readings, strips, glyph_boxes, halo_scores = {}, {}, {}, {}
                    measured_pitch = hint_pitch
                    if gpu_crnn.enabled:
                        with ocr_lock:
                            readings, strips, glyph_boxes, halo_scores, measured_pitch = gpu_crnn.calibrate_side_gpu(
                                bgr_np, side, layout["rel_zones"][side], union_size,
                                anchor_memory=(self.anchor_memory if use_prior else None),
                                abs_zone=layout["abs_zones"][side],
                                scale=layout["scale"],
                                prev_max_map=prev_max_map,
                                hint_pitch=hint_pitch,
                                chroma_reject=chroma_reject,
                                halo_weight=halo_weight,
                                use_anchor_prior=use_prior,
                                visible_stats=visible_stats, labels=labels,
                            )
                    column_right = max((box[2] - rx0 for box in glyph_boxes.values()), default=rx1 - rx0)
                    if column is not None:
                        column_right = round((248 if column[0] else 204) * layout["scale"][1]) - zone[0]
                    numbered_rows = set()
                    # A detected label and its number provide tighter bounds than the stroke projection.
                    for label in labels:
                        name = label.name
                        if name not in visible_stats:
                            continue
                        candidate = strips.get(name)
                        if candidate is not None and label.number_box is None:
                            continue
                        with ocr_lock, default_cuda_stream():
                            pair, strip, glyphs = _read_labeled_resource(
                                ocr, bgr_np, label, labels, column_right, prev_max_map.get(name),
                                scale=layout["scale"][1],
                            )
                        if strip is not None:
                            top, bottom, left, right = strip
                            readings[name] = pair
                            strips[name] = (top + ry0, bottom + ry0, left + rx0, right + rx0)
                            x0, y0, x1, y1 = glyphs
                            glyph_boxes[name] = (x0 + rx0, y0 + ry0, x1 + rx0, y1 + ry0)
                            halo_scores.pop(name, None)
                            numbered_rows.add(name)
                    # CRAFT complements the fast GPU locator when it misses even one visible row.
                    # The old all-or-nothing fallback left partially detected sides permanently incomplete.
                    missing_visible = visible_stats.difference(strips.keys())
                    if missing_visible:
                        with ocr_lock, default_cuda_stream():
                            craft_readings, craft_strips, craft_boxes, craft_halos = _calibrate_side_strips(
                                ocr, rgb_np, side, layout["rel_zones"][side], union_size,
                                anchor_memory=(self.anchor_memory if use_prior else None),
                                abs_zone=layout["abs_zones"][side],
                                scale=layout["scale"],
                                prev_max_map=prev_max_map,
                                chroma_reject=chroma_reject,
                                use_anchor_prior=use_prior, labels=labels,
                            )
                        for missing_name in missing_visible:
                            if missing_name in craft_strips:
                                strips[missing_name] = craft_strips[missing_name]
                                if missing_name in craft_readings:
                                    readings[missing_name] = craft_readings[missing_name]
                                if missing_name in craft_boxes:
                                    glyph_boxes[missing_name] = craft_boxes[missing_name]
                                if missing_name in craft_halos:
                                    halo_scores[missing_name] = craft_halos[missing_name]
                    if "mana" in visible_stats and "mana" not in numbered_rows:
                        if (keep_on_empty and "mana" in verified_number_rows
                                and not wrong_rows and not (force_stats and "mana" in force_stats)):
                            # Background text can hide the name during recalibration.
                            # Keep the verified number crop for the live reader.
                            strips.pop("mana", None)
                        else:
                            pair = strip = gbox = None
                            with ocr_lock:
                                if use_prior:
                                    anchor = self.anchor_memory.get_zone_anchor("mana", zone, *layout["scale"])
                                    pair, strip = _read_anchored_resource(
                                        ocr, bgr_np, "mana", anchor, labels,
                                        scale=layout["scale"][1], prev_max=prev_max_map.get("mana"),
                                        gpu_reader=gpu_crnn,
                                    )
                                if pair is None and side == "right":
                                    pair, strip, gbox = _read_extrapolated_mana(
                                        ocr, bgr_np, strips, glyph_boxes, labels, (rx0, ry0),
                                        scale=layout["scale"][1], prev_max=prev_max_map.get("mana"),
                                        hint_pitch=measured_pitch, gpu_reader=gpu_crnn,
                                    )
                            if pair is not None and strip is not None:
                                top, bottom, left, right = strip
                                strips["mana"] = (top + ry0, bottom + ry0, left + rx0, right + rx0)
                                readings["mana"] = pair
                                if gbox is not None:
                                    x0, y0, x1, y1 = gbox
                                    glyph_boxes["mana"] = (x0 + rx0, y0 + ry0, x1 + rx0, y1 + ry0)
                                else:
                                    glyph_boxes.pop("mana", None)
                                numbered_rows.add("mana")
                    if measured_pitch is not None:
                        hint_pitch_map[side] = measured_pitch
                    visible_bands = [strips[v] for v in visible_stats if v in strips]
                    for n in tuple(strips):
                        if n not in visible_stats:
                            ny0, ny1, _, _ = strips[n]
                            overlaps_visible = any(ny0 < vy1 and ny1 > vy0 for vy0, vy1, _, _ in visible_bands)
                            if overlaps_visible or n in LABEL_REQUIRED_RESOURCES or n not in label_names:
                                strips.pop(n, None)
                                glyph_boxes.pop(n, None)
                            readings.pop(n, None)
                            numbered_rows.discard(n)
                    if side == "right":
                        for name in _conflicting_resource_rows(strips, labels, ry0):
                            strips.pop(name)
                            glyph_boxes.pop(name, None)
                            numbered_rows.discard(name)
                        if keep_on_empty and "mana" in strips and "mana" not in label_names:
                            old_mana = calibrated_strips.get("mana")
                            if old_mana is not None:
                                old_mid = (old_mana[0] + old_mana[1]) / 2
                                new_mid = (strips["mana"][0] + strips["mana"][1]) / 2
                                if abs(new_mid - old_mid) > round(12 * layout["scale"][1]):
                                    # Reject unlabeled vertical jump (e.g. Mana hijacking Spirit's row).
                                    strips.pop("mana", None)
                                    readings.pop("mana", None)
                                    glyph_boxes.pop("mana", None)
                                    numbered_rows.discard("mana")
                    for n in SIDE_ORDER[side]:
                        old_strip = calibrated_strips.get(n)
                        contradicted = n in wrong_rows
                        if not contradicted and old_strip is not None and n not in strips:
                            old_y = (old_strip[0] + old_strip[1]) / 2 - ry0
                            contradicted = any(label.name != n and abs(label.y - old_y) <= label.height / 2
                                               for label in labels)
                            if (n not in ("life", "mana") and force_stats and n in force_stats
                                    and n not in label_names
                                    and (bool(strips) or (n in LABEL_REQUIRED_RESOURCES and bool(label_names)))):
                                contradicted = True
                            if contradicted:
                                self.stats[n].reset()
                                if n in RESOURCE_SOUND_STATS:
                                    sound_resource_readings[n] = (None, None)
                                self._bump_stats_version()
                        if not keep_on_empty or n in strips or contradicted:
                            calibrated_strips.pop(n, None)
                            verified_number_rows.discard(n)
                            parse_fail_counts.pop(n, None)
                            last_strip_scan.pop(n, None)
                            native_read_cache.pop(n, None)
                    if "life" in strips:
                        # Keep the whole number even if the detected label overlaps its first digits.
                        top, bottom, left, right = strips["life"]
                        life_pair = readings.get("life")
                        maximum = life_pair[1] if life_pair else prev_max_map.get("life")
                        scale = layout["scale"][1]
                        width = _life_strip_width(max(9999, maximum or 0), scale)
                        left = max(rx0, min(left, right - width))
                        mid = (top + bottom) // 2
                        top = max(ry0, min(top, mid - round(10 * scale)))
                        bottom = min(ry1, max(bottom, mid + round(10 * scale)))
                        for label in labels:
                            if label.name == "corrupted blood" and ry0 + label.y < mid:
                                top = max(top, round((ry0 + label.y + mid) / 2))
                        strips["life"] = (top, bottom, left, right)
                        crop = bgr_np[top - ry0:bottom - ry0, left - rx0:right - rx0]
                        digits = _read_life_digits(crop, scale)
                        if digits is not None:
                            readings["life"] = digits
                            if digits != life_pair:
                                glyph_boxes.pop("life", None)
                        elif life_pair:
                            npair, navg, nmin, nmrg, _, _ = _read_native_resource_pair(
                                crop, scale=scale, prev_max=maximum,
                            )
                            if (npair is not None and navg >= 0.76 and nmin >= 0.66 and nmrg >= 0.06
                                    and not _clipped_life_maximum(*npair)):
                                readings["life"] = npair
                                if npair != life_pair:
                                    glyph_boxes.pop("life", None)
                            else:
                                span = _life_digit_span(_resource_glyph_ink(crop), scale)
                                if _life_read_mismatch(life_pair, span, scale):
                                    glyph_boxes.pop("life", None)
                                    recovered = recover_full_life(crop, span, maximum)
                                    if recovered is None:
                                        strips.pop("life", None)
                                        readings.pop("life", None)
                                        numbered_rows.discard("life")
                                    else:
                                        readings["life"] = recovered
                    if "corrupted blood" in strips:
                        cb_pair = readings.get("corrupted blood")
                        cb_strip = strips["corrupted blood"]
                        scale = layout["scale"][1]
                        life_strip = strips.get("life")
                        invalid_cb = (
                            (cb_pair is not None and cb_pair[0] > cb_pair[1])
                            or (life_strip is not None and (
                                zone[0] + life_strip[3] - rx0 <= round(215 * scale)
                                or life_strip[0] - cb_strip[1] > round(18 * scale)
                            ))
                        )
                        if invalid_cb:
                            strips.pop("corrupted blood", None)
                            readings.pop("corrupted blood", None)
                            glyph_boxes.pop("corrupted blood", None)
                            numbered_rows.discard("corrupted blood")
                            label_names.discard("corrupted blood")
                            side_labels["left"] = label_names
                            if self.stats["corrupted blood"].cur is not None:
                                self.stats["corrupted blood"].reset()
                                self._bump_stats_version()
                    calibrated_strips.update(strips)
                    verified_number_rows.update(numbered_rows)
                    now_cal = time.monotonic()
                    sx_l, sy_l = layout["scale"]
                    for n in strips:
                        if n not in visible_stats:
                            continue
                        last_strip_scan[n] = now_cal
                        pair = readings.get(n)
                        ok = self.stats[n].feed(pair, now_cal) if pair is not None else False
                        if ok and n in RESOURCE_SOUND_STATS:
                            sound_resource_readings[n] = pair
                        if use_spatial_mem and n in glyph_boxes and "corrupted blood" not in label_names:
                            old = self.anchor_memory.get_zone_anchor(n, zone, sx_l, sy_l)
                            moved = old and any(label.name == n and abs(label.y - old["yc"]) > label.height / 2
                                                for label in labels)
                            if old and n in numbered_rows:
                                x0, _, x1, _ = glyph_boxes[n]
                                overlap = min(x1 - rx0, old["x1"]) - max(x0 - rx0, old["x0"])
                                moved = moved or overlap < (x1 - x0) * 0.5
                            should_force = moved or force_reset or (force_stats is not None and n in force_stats)
                            self.anchor_memory.update_from_strip(
                                n, glyph_boxes[n], (ux0, uy0), sx_l, sy_l,
                                halo_score=halo_scores.get(n, 0.75), stable=ok, force=should_force
                            )
                    if use_spatial_mem and (readings or wrong_rows):
                        self.root.after(0, self._schedule_save)
                    if side == "right" and readings:
                        probe_ink, probe_mid, _ = missing_row_probe(union_frame, side)
                        missing_row_probes[side] = (now_cal, probe_ink, probe_mid)
                    else:
                        missing_row_probes.pop(side, None)
                    if side == "right":
                        calibrated_right = {n for n in SIDE_ORDER["right"] if n in calibrated_strips}
                        if calibrated_right and calibrated_right.issubset(label_names):
                            last_verified_label_ink = right_label_band_ink(union_frame)
                    if perf_mon is not None:
                        perf_mon.record_event("resource_calibration", "Scanned resource zone", side=side,
                                              labels=sorted(label_names), expected=sorted(visible_stats),
                                              rows=list(strips), readings=readings,
                                              conflicting_rows=sorted(wrong_rows), spatial_prior=use_prior)
                    return measured_pitch

                # Initial calibration must see the game HUD, including when launched from Settings.
                if not is_poe2_in_foreground():
                    self.messages.put(("diagnostic", "Return to Path of Exile 2 to set up the overlay."))
                # Left pitch informs right pitch for Mana 0/0 + Spirit + Rage stacks.
                skills_cfg = self.settings["skills"]
                needs_skill_identify = (
                    not calibration_only
                    and bool(skills_cfg.get("enabled", True))
                    and bool(skills_cfg.get("auto_identify", True))
                    and bool(getattr(getattr(self, "skill_catalog", None), "bundled", None))
                )
                while wait_for_gameplay():
                    if calibration_only or needs_skill_identify:
                        calibration_note = auto_calibrate_skills()
                        if game_screens.blocked or not is_poe2_in_foreground():
                            continue
                        needs_skill_identify = False
                        layout = self._compute_scan_layout(monitor)
                    init_frame = grab_union_cpu(layout["union_box"], allow_mss=True, use_camera=False)
                    if (init_frame is None or not init_frame[:, :, :3].any()) and camera is not None:
                        cam_init = grab_union_cpu(layout["union_box"], allow_mss=False, use_camera=True)
                        if cam_init is not None and cam_init[:, :, :3].any():
                            init_frame = cam_init
                    if probe_game_screens():
                        continue
                    calibrate_skill_darkness(init_frame)
                    if not game_screens.blocked:
                        break
                if stop_event.is_set():
                    return
                if init_frame is not None:
                    left_pitch = run_side_calibration(init_frame, "left")
                    run_side_calibration(init_frame, "right", hint_pitch=left_pitch)
                    if not calibration_only:
                        # Bounded startup reinforcement: confirm all visible resource rows are
                        # captured and reading cleanly (or confirmed absent) before live polling.
                        res_started_at = time.monotonic()
                        res_no_progress = 0
                        vis_map = self.settings.get("bar_visibility", {})
                        for res_attempt in range(1, _STARTUP_RES_MAX_ATTEMPTS):
                            if stop_event.is_set() or not is_poe2_in_foreground():
                                break
                            incomplete_sides = []
                            any_uncal_pair = False
                            for side in ("left", "right"):
                                if not any(self._tracks_resource(n, vis_map) for n in SIDE_ORDER[side]):
                                    continue
                                working = [
                                    n for n in SIDE_ORDER[side]
                                    if n in calibrated_strips and self.stats[n].cur is not None
                                ]
                                labeled = [
                                    n for n in side_labels.get(side, ())
                                    if self._tracks_resource(n, vis_map)
                                    and (n not in calibrated_strips or self.stats[n].cur is None)
                                ]
                                missing_life = (
                                    side == "left"
                                    and self._tracks_resource("life", vis_map)
                                    and ("life" not in calibrated_strips or self.stats["life"].cur is None)
                                )
                                _, _, has_uncal_pair = missing_row_probe(init_frame, side)
                                if has_uncal_pair:
                                    any_uncal_pair = True
                                if not working or missing_life or labeled or has_uncal_pair:
                                    incomplete_sides.append(side)
                            if not incomplete_sides:
                                break
                            if (res_no_progress >= _STARTUP_RES_CONFIRM_STABLE and not any_uncal_pair) or (
                                (time.monotonic() - res_started_at) >= _STARTUP_RES_MAX_DURATION
                            ):
                                break
                            self.messages.put(("diagnostic", "Checking life, mana, and other game values…"))
                            if stop_event.wait(_STARTUP_RES_RETRY_DELAY):
                                break
                            if not is_poe2_in_foreground() or probe_game_screens():
                                break
                            next_frame = grab_union_cpu(layout["union_box"], allow_mss=True, use_camera=False)
                            if next_frame is None:
                                res_no_progress += 1
                                continue
                            init_frame = next_frame
                            prev_cal = set(calibrated_strips)
                            prev_working = {n for n in STAT_NAMES if self.stats[n].cur is not None}
                            for side in incomplete_sides:
                                other_pitch = hint_pitch_map.get("left" if side == "right" else "right")
                                run_side_calibration(
                                    init_frame, side, keep_on_empty=True, hint_pitch=other_pitch
                                )
                            now_working = {n for n in STAT_NAMES if self.stats[n].cur is not None}
                            if set(calibrated_strips) != prev_cal or now_working != prev_working:
                                res_no_progress = 0
                            else:
                                res_no_progress += 1
                if calibration_only:
                    if skill_darkness:
                        calibration_note += f" Cooldown tracking is ready for {len(skill_darkness)} skills."
                    self.messages.put(("auto_calibration", (stop_event, calibration_note, True)))
                    return
                rebuild_checker(seed_frame=init_frame)
                init_frame = next_frame = None

                last_vram_check = last_periodic_gc = time.monotonic()

                def reclaim_memory(*, now_ts=None, force_vram=False, request_gc=False):
                    nonlocal last_vram_check, last_periodic_gc
                    ts = time.monotonic() if now_ts is None else now_ts
                    if use_gpu:
                        last_vram_check = ts
                        _reclaim_cuda_idle_cache(_torch, device, force=force_vram)
                    if request_gc:
                        last_periodic_gc = ts
                        if can_collect_here():
                            gc.collect()
                        else:
                            # Keep active HUD pages resident. Windows can reclaim them under memory pressure.
                            self.messages.put(("gc_collect", (False, False)))

                prev_gc_threshold = gc.get_threshold()
                reclaim_memory(force_vram=True, request_gc=True)
                # Drop cold model-loading pages once, before live capture starts.
                trim_process_working_set()
                gc.set_threshold(2000, 20, 10)
                dim_cache = {}

                live_polling = True
                area_log = ClientAreaLog()
                now = time.monotonic()
                in_safe_area = area_log.in_safe_area(now)
                area_name = area_log.area_name
                load_revision = area_log.load_revision
                character_menu_revision = area_log.character_menu_revision
                death_revision = getattr(area_log, "death_revision", 0)
                recap_store = getattr(self, "death_recap_store", None)
                recap_recorder = DeathRecapRecorder(self.settings.get("death_recap")) if recap_store is not None else None
                death_scraper = DeathSummaryScraper()
                last_death_recap_ver = getattr(self, "_death_recap_version", 0)
                last_death_saved_at = -math.inf
                active_death_id = None
                active_death_has_client_meta = False
                active_death_scraped = False
                active_death_watch_until = -math.inf
                last_summary_probe = -math.inf
                last_attacker_probe = -math.inf
                skill_roster = _SkillRosterScan(now)
                roster_art_cache = {}
                last_skill_rescan = None
                last_sent_skill_assignments = None
                catalog_obj = getattr(self, "skill_catalog", None)
                if catalog_obj is not None and hasattr(catalog_obj, "set_device"):
                    catalog_obj.set_device(device if use_gpu else None)
                last_gray_probe = -math.inf
                last_left_col_probe = -math.inf
                last_union_cache = (None, None, -math.inf)
                gray_candidate = gray_skill_bar = False
                refresh_until = now + 2.0
                watchdog = HudWatchdog(now)
                self.messages.put(("safe_area", (stop_event, in_safe_area, area_name)))
                self.messages.put(("status", "running"))
                publish_resource_alerts()
                all_stats_tuple = tuple(self.stats[n] for n in STAT_NAMES)
                cached_poll_delay = float(self.settings.get("poll_delay", DEFAULT_POLL_DELAY))
                strip_refresh_interval = 0.50
                last_capture_check = time.monotonic()
                monitor_width, monitor_height = monitor["width"], monitor["height"]
                effect_scans = {}
                buff_hold_tracker = DebuffTracker()
                buff_hold_tc_rate = 1.0
                for group, detector_type in (("debuffs", DebuffDetector), ("buffs", BuffDetector)):
                    x, y, w, h = detector_type.capture_box(monitor_width, monitor_height)
                    effect_scans[group] = SimpleNamespace(
                        detector_type=detector_type, box=(x, y, x + w, y + h),
                        detector=None, failed=False, visible=False, prefer_mss=False,
                        mss_wins=0, last_scan=-math.inf, last_probe=-math.inf,
                        last_sent_obs=None, last_sent_msg=None, last_held_names=(),
                        last_sent_at=-math.inf, same_obs_count=0, empty_since=None,
                    )
                charm_box = _clamp_box(charm_capture_box(monitor_height), monitor_width, monitor_height)
                charm_detector = CharmDetector(probe_ocr)
                charm_views = ()
                last_charm_scan = -math.inf
                flask_box = _clamp_box(flask_capture_box(monitor_height), monitor_width, monitor_height)
                flask_detector = FlaskDetector()
                flask_views = ()
                last_flask_scan = -math.inf
                replay_box = _clamp_box(replay_capture_box(monitor_width, monitor_height), monitor_width, monitor_height)
                nameplate_box = _clamp_box(enemy_nameplate_box(monitor_width, monitor_height), monitor_width, monitor_height)
                boss_box = _clamp_box(boss_frame_capture_box(monitor_width, monitor_height), monitor_width, monitor_height)
                boss_detector = None
                boss_detector_failed = False
                last_boss_scan = -math.inf
                death_summary_box = _clamp_box(
                    death_summary_capture_box(monitor_width, monitor_height), monitor_width, monitor_height
                )

                def save_death_recap(end_ts, *, kind="death", meta=None):
                    nonlocal last_death_saved_at, active_death_id, active_death_has_client_meta
                    nonlocal active_death_scraped, active_death_watch_until
                    if recap_recorder is None or recap_store is None:
                        return
                    if not self.settings.get("death_recap", {}).get("enabled", True):
                        return
                    if kind == "death" and active_death_id is not None and (end_ts - last_death_saved_at) <= 4.5:
                        if meta and not active_death_has_client_meta:
                            updated = recap_store.update_metadata(
                                active_death_id,
                                character=meta.get("character", ""),
                                logged_at=meta.get("logged_at", ""),
                                area_name=meta.get("area_name", ""),
                                area_id=meta.get("area_id", ""),
                                area_level=meta.get("area_level"),
                                zone_seconds=meta.get("zone_seconds"),
                            )
                            active_death_has_client_meta = True
                            if updated is not None:
                                self.messages.put(("death_recap_enriched", (stop_event, active_death_id, updated)))
                        return
                    zone_secs = None
                    if meta and meta.get("zone_seconds") is not None:
                        zone_secs = meta["zone_seconds"]
                    elif getattr(area_log, "area_entered_at", None) is not None:
                        zone_secs = round(max(0.0, end_ts - area_log.area_entered_at), 1)
                    entry, frames, np_jpeg = recap_recorder.freeze(
                        end_ts,
                        kind=kind,
                        character=(meta or {}).get("character", ""),
                        area_name=(meta or {}).get("area_name") or getattr(area_log, "current_area_name", ""),
                        area_id=(meta or {}).get("area_id") or getattr(area_log, "current_area_id", ""),
                        area_level=(meta or {}).get("area_level", getattr(area_log, "current_area_level", None)),
                        zone_seconds=zone_secs,
                        logged_at=(meta or {}).get("logged_at", ""),
                    )
                    saved = recap_store.save_recap(entry, frames, np_jpeg)
                    if kind == "death":
                        last_death_saved_at = end_ts
                        active_death_id = saved["id"]
                        active_death_has_client_meta = bool(meta and meta.get("character"))
                        active_death_scraped = False
                        active_death_watch_until = end_ts + 60.0
                    self.messages.put(("death_recap_saved", (stop_event, saved["id"], saved)))

                def clear_buff_holds(*, reset_overlay=False):
                    nonlocal buff_hold_tc_rate
                    buff_hold_tracker.clear()
                    buff_hold_tc_rate = 1.0
                    buff_scan = effect_scans.get("buffs")
                    if buff_scan is not None:
                        if reset_overlay and buff_scan.visible:
                            self.messages.put(("buffs", (stop_event, time.monotonic(), (), None, None)))
                            buff_scan.visible = False
                        buff_scan.last_held_names = ()
                        if reset_overlay:
                            buff_scan.last_sent_obs = None
                            buff_scan.last_sent_msg = None
                            buff_scan.last_sent_at = -math.inf
                            buff_scan.same_obs_count = 0
                            buff_scan.empty_since = None

                def publish_effect_scans(active_scans, upper_frame, upper_source, upper_box,
                                         fallback_groups, fallback, now, *, retain_when_empty=False):
                    nonlocal buff_hold_tc_rate
                    if active_scans:
                        def effect_crop(frame, box):
                            if frame is None:
                                return None
                            x0, y0, x1, y1 = box
                            left, top = upper_box[:2]
                            return frame[y0 - top:y1 - top, x0 - left:x1 - left]

                        for group, scan in active_scans.items():
                            scan.last_scan = now
                            frame = effect_crop(upper_frame, scan.box)
                            source = upper_source
                            observations = scan.detector.detect(frame, monitor_width, monitor_height)
                            if group in fallback_groups:
                                scan.last_probe = now
                                backup = effect_crop(fallback, scan.box)
                                if backup is not None and frame is not None and np.array_equal(backup, frame):
                                    alternate = observations
                                else:
                                    alternate = scan.detector.detect(backup, monitor_width, monitor_height)
                                empty = frame is None or not frame[:, :, :3].any()
                                if empty or len(alternate) > len(observations):
                                    scan.mss_wins = scan.mss_wins + 1 if not empty else 2
                                else:
                                    scan.mss_wins = 0
                                scan.prefer_mss = scan.mss_wins >= 2
                                if scan.prefer_mss or (backup is not None and empty):
                                    observations, frame, source = alternate, backup, "MSS"
                                else:
                                    observations = fill_unread_debuff_badges(observations, alternate)
                            elif scan.prefer_mss and (source != "MSS" or not observations):
                                scan.prefer_mss = False
                                scan.mss_wins = 0
                            if frame is None:
                                message = f"{source} did not return a {group[:-1]} capture."
                                observations = None
                            else:
                                names = ", ".join(observation.name for observation in observations)
                                message = f"{source} · {names or f'No {group} recognized'}"
                            # A covered HUD has nothing to read. Keep the last timer until a real badge returns.
                            if retain_when_empty and not observations:
                                continue
                            if group == "debuffs" and observations is not None:
                                tc = [obs for obs in observations if obs.name == TEMPORAL_CHAINS]
                                if not tc:
                                    buff_hold_tc_rate = 1.0
                                else:
                                    mags = [abs(obs.magnitude_percent) for obs in tc if obs.magnitude_percent is not None]
                                    if mags:
                                        buff_hold_tc_rate = max(0.25, 1.0 - max(mags) / 100)
                                buff_hold_tracker.set_countdown_rate(buff_hold_tc_rate, now)
                            recorded = observations
                            held_names = ()
                            if group == "buffs" and observations is not None:
                                holds = buff_weapon_set_holds(self.settings)
                                buff_hold_tracker.set_duration_holds(holds)
                                buff_hold_tracker.update(observations, now=now)
                                present = {obs.name for obs in observations}
                                extra = tuple(
                                    view for view in buff_hold_tracker.current(now)
                                    if view.name in holds and view.name not in present
                                )
                                if extra:
                                    recorded = (*observations, *extra)
                                    held_names = tuple(view.name for view in extra)
                            if observations == ():
                                if scan.empty_since is None:
                                    scan.empty_since = now
                            else:
                                scan.empty_since = None
                            same_payload = (
                                scan.visible
                                and observations == scan.last_sent_obs
                                and message == scan.last_sent_msg
                                and held_names == scan.last_held_names
                            )
                            if same_payload:
                                scan.same_obs_count += 1
                                if scan.same_obs_count >= 2:
                                    if observations == ():
                                        if scan.empty_since is not None and (now - scan.empty_since) >= 1.0:
                                            continue
                                        if (now - scan.last_sent_at) < 0.08:
                                            continue
                                    elif observations is None:
                                        if (now - scan.last_sent_at) < 0.25:
                                            continue
                                    elif (now - scan.last_sent_at) < 0.08:
                                        continue
                            else:
                                scan.same_obs_count = 1
                            self.messages.put((group, (stop_event, now, observations, message, None)))
                            if recap_recorder is not None and recorded is not None:
                                recap_recorder.record_effects(now, group, recorded)
                            scan.last_sent_obs = observations
                            scan.last_sent_msg = message
                            scan.last_held_names = held_names
                            scan.last_sent_at = now
                            scan.visible = True

                def refresh_blocked_effect_timers(now):
                    """Keep reading buff and debuff badges while a menu covers the rest of the HUD."""
                    active = {}
                    for group, scan in effect_scans.items():
                        if (not self._tracks_effects(group) or scan.failed
                                or now - scan.last_scan < EFFECT_SCAN_INTERVAL):
                            continue
                        if scan.detector is None:
                            try:
                                scan.detector = scan.detector_type(*EFFECT_CATALOGS[group], probe_ocr)
                            except (OSError, ValueError):
                                scan.failed = True
                                continue
                        active[group] = scan
                    if not active:
                        return
                    x0, y0, x1, y1 = zip(*(scan.box for scan in active.values()))
                    box = (min(x0), min(y0), max(x1), max(y1))
                    frame = grab_screen_region(box)
                    if frame is None:
                        return
                    publish_effect_scans(active, frame, "MSS", box, (), None, now, retain_when_empty=True)

                def reconcile_right_stack_shift(candidates, frame, frame_box, now):
                    """Verify right-side HUD labels before accepting a right-side maximum change."""
                    nonlocal last_verified_label_ink, last_right_shift_probe
                    if not any(
                        name in right_side_names and prev_max is not None and (
                            (pair is not None and pair[1] != prev_max)
                            or (pair is None and parse_fail_counts.get(name, 0) == 0)
                        )
                        for name, pair, prev_max, _ in candidates
                    ):
                        return None
                    cal_frame = (frame if frame_box == layout["union_box"]
                                 else grab_union_cpu(layout["union_box"], allow_mss=True, use_camera=False))
                    if cal_frame is None:
                        return None
                    label_ink = right_label_band_ink(cal_frame)
                    if (last_verified_label_ink is not None
                            and label_ink.shape == last_verified_label_ink.shape
                            and _resource_glyphs_match(label_ink, last_verified_label_ink)):
                        return None
                    if now - last_right_shift_probe < 0.20:
                        return None
                    right_labels = read_right_labels(cal_frame)
                    right_top = layout["rel_zones"]["right"][1]
                    vis_now = self.settings.get("bar_visibility", {})
                    new_tracked_label = any(
                        lbl.name in SIDE_ORDER["right"]
                        and self._tracks_resource(lbl.name, vis_now)
                        and lbl.name not in calibrated_strips
                        for lbl in right_labels
                    )
                    moved_own_label = any(
                        lbl.name in calibrated_strips
                        and abs(lbl.y - ((calibrated_strips[lbl.name][0] + calibrated_strips[lbl.name][1]) / 2 - right_top))
                        > max(6, lbl.height * 0.75)
                        for lbl in right_labels
                    )
                    if (new_tracked_label or moved_own_label
                            or _conflicting_resource_rows(calibrated_strips, right_labels, right_top)):
                        last_verified_label_ink = None
                        last_right_shift_probe = -math.inf
                        last_recal_attempt["right"] = now
                        last_missing_rescue["right"] = now
                        missing_rescue_interval["right"] = 2.0
                        run_side_calibration(
                            cal_frame, "right",
                            keep_on_empty=True,
                            force_reset=False,
                            hint_pitch=hint_pitch_map.get("left"),
                            labels=right_labels,
                        )
                        return cal_frame
                    last_right_shift_probe = now
                    calibrated_right = {n for n in SIDE_ORDER["right"] if n in calibrated_strips}
                    if calibrated_right and calibrated_right.issubset(lbl.name for lbl in right_labels):
                        last_verified_label_ink = label_ink
                    return None

                def publish_resource_readings(readings, confirmed_changes, scan_images, now, *, life_verified=False):
                    accepted = 0
                    for name, final_pair, prev_max, corroborated in readings:
                        pending_resource_reads.discard(name)
                        if name == "life" and not life_verified:
                            # Check every candidate, including repeated reads of the same suffix.
                            current, maximum = final_pair or (self.stats[name].cur, prev_max)
                            if maximum and current is not None:
                                crop, ink = scan_images[name]
                                span = _life_digit_span(ink, layout["scale"][1])
                                if _life_read_mismatch((current, maximum), span, layout["scale"][1]):
                                    final_pair = recover_full_life(crop, span, maximum)
                                    corroborated = False
                        if final_pair is not None and self.stats[name].feed(
                            final_pair, now, corroborated=corroborated,
                            confirmed_maximum=name in confirmed_changes, is_life=name == "life",
                        ):
                            outcome = "accepted"
                            if name in RESOURCE_SOUND_STATS:
                                sound_resource_readings[name] = final_pair
                            accepted += 1
                            parse_fail_counts[name] = 0
                            crop, ink = scan_images[name]
                            accepted_strips[name] = (crop, ink, now)
                            if use_spatial_mem and (prev_max is None or final_pair[1] == prev_max):
                                self.anchor_memory.confirm_stable(name)
                        elif final_pair is not None:
                            outcome = "pending_confirmation"
                            # A pending change has readable digits. Let the next
                            # frame confirm it at the normal polling rate.
                            parse_fail_counts[name] = 0
                            pending_resource_reads.add(name)
                            self.stats[name].touch(now)
                        else:
                            outcome = "no_valid_pair"
                            parse_fail_counts[name] = parse_fail_counts.get(name, 0) + 1
                            if name == "life" and parse_fail_counts[name] == 3:
                                self.stats[name].reset()
                                if recap_recorder is not None:
                                    recap_recorder.cancel_pending_near_death()
                                sound_resource_readings[name] = (None, None)
                                accepted_strips.pop(name, None)
                                native_slash_hints.pop(name, None)
                                native_read_cache.pop(name, None)
                                self._bump_stats_version()
                            else:
                                self.stats[name].touch(now)
                        if perf_mon is not None:
                            diag = resource_diagnostics.setdefault(name, {})
                            diag[outcome] = diag.get(outcome, 0) + 1
                            diag["last_candidate"] = final_pair
                            diag["corroborated"] = corroborated
                            diag["maximum_confirmed"] = name in confirmed_changes
                    if accepted > 0 and recap_recorder is not None:
                        snap = {n: (self.stats[n].cur, self.stats[n].max) for n in ("life", "shield", "ward", "mana")}
                        life_zero = recap_recorder.record_resources(now, snap)
                        if life_zero and in_safe_area is not True:
                            self.messages.put(("player_dead", (stop_event, True)))
                            save_death_recap(now, kind="death")
                            clear_buff_holds()
                        elif (snap["life"][0] and snap["life"][0] > 0
                              and active_death_id is not None and (now - last_death_saved_at) >= 3.0):
                            active_death_watch_until = -math.inf
                    return accepted

                with _torch.inference_mode():
                    while not stop_event.is_set():
                        started = time.monotonic()
                        if perf_mon is not None and started >= next_capture_report:
                            next_capture_report = started + 5.0
                            if ocr_incidents is not None:
                                for name, (failed, total) in ocr_incidents.observe(started, resource_diagnostics).items():
                                    incidents.record("resource_ocr_failed", target=name, failed_reads=failed,
                                                     total_reads=total, active_backend=engine_name,
                                                     capture_backend=backend_name)
                            if hud_frames or no_new_frame or resource_diagnostics:
                                perf_mon.record_event(
                                    "hud_sample", "Capture and resource OCR since last sample",
                                    capture_backend=backend_name, ocr_mode=ocr_mode,
                                    frames=hud_frames, no_new_frame=no_new_frame,
                                    calibrated=list(calibrated_strips), parse_fail_streaks=dict(parse_fail_counts),
                                    pending=sorted(pending_resource_reads), outcomes=resource_diagnostics.copy(),
                                    values={name: (stat.cur, stat.max) for name, stat in self.stats.items()},
                                    last_accepted_age_s={name: round(started - record[2], 2)
                                                         for name, record in accepted_strips.items()},
                                )
                                resource_diagnostics.clear()
                                hud_frames = no_new_frame = 0
                        track_perf = perf_mon is not None and perf_mon.enabled
                        if track_perf:
                            cycle_t0 = time.perf_counter()
                            reset_thread_gpu_ms()
                        sound_resource_readings.clear()

                        if not is_poe2_in_foreground():
                            focus_resume_at = None
                            if not focus_resume_pending:
                                focus_resume_pending = True
                                if recap_recorder is not None:
                                    recap_recorder.cancel_pending_near_death()
                                skill_roster.pause_for_focus(started)
                                if ocr_incidents is not None:
                                    ocr_incidents.reset(started)
                                if perf_mon is not None:
                                    perf_mon.reset_live_fps()
                                last_screen_probe = -math.inf
                                last_sent_skills = None
                                # Keep the overlay hidden until a fresh gameplay frame is accepted.
                                if not resume_pending:
                                    self.messages.put(("game_screen", (stop_event, True)))
                                for group, scan in effect_scans.items():
                                    if scan.visible:
                                        self.messages.put((group, (stop_event, started, (), None, None)))
                                        scan.visible = False
                                    scan.last_sent_obs = None
                                    scan.last_sent_msg = None
                                    scan.last_held_names = ()
                                    scan.last_sent_at = -math.inf
                                    scan.same_obs_count = 0
                                    scan.empty_since = None
                                clear_buff_holds()
                                last_union_cache = (None, None, -math.inf)
                                if charm_views:
                                    charm_detector.clear()
                                    charm_views = ()
                                    self.messages.put(("charms", (stop_event, charm_views)))
                                if flask_views:
                                    flask_detector.clear()
                                    flask_views = ()
                                    self.messages.put(("flasks", (stop_event, flask_views)))
                                last_diagnostic = "Overlay paused. Return to Path of Exile 2 to resume."
                                self.messages.put(("diagnostic", last_diagnostic))
                                reclaim_memory(now_ts=started)
                            stop_event.wait(0.08)
                            continue

                        if focus_resume_pending:
                            if focus_resume_at is None:
                                focus_resume_at = started + _FOCUS_SETTLE_SECONDS
                            if started < focus_resume_at:
                                stop_event.wait(min(FOREGROUND_POLL_INTERVAL, focus_resume_at - started))
                                continue

                        if game_screens.blocked and probe_game_screens():
                            if recap_recorder is not None:
                                recap_recorder.cancel_pending_near_death()
                            refresh_blocked_effect_timers(time.monotonic())
                            watchdog.reset(started)
                            stop_event.wait(GAME_SCREEN_POLL_INTERVAL)
                            continue

                        fresh_hud = focus_resume_pending or started < focus_refresh_until
                        current_area = area_log.in_safe_area(started)
                        area_loaded = load_revision != area_log.load_revision or (
                            in_safe_area is True and current_area is False
                        )
                        load_revision = area_log.load_revision
                        if area_loaded or (current_area is True and in_safe_area is not True):
                            glory_trackers.clear()
                        character_relogged = character_menu_revision != area_log.character_menu_revision
                        if recap_recorder is not None:
                            cur_dr_ver = getattr(self, "_death_recap_version", 0)
                            if cur_dr_ver != last_death_recap_ver:
                                last_death_recap_ver = cur_dr_ver
                                recap_recorder.update_settings(self.settings.get("death_recap"))
                        if getattr(area_log, "death_revision", 0) != death_revision:
                            death_revision = area_log.death_revision
                            self.messages.put(("player_dead", (stop_event, True)))
                            save_death_recap(started, kind="death", meta=getattr(area_log, "last_death", None))
                            clear_buff_holds()
                        if character_relogged:
                            clear_buff_holds(reset_overlay=True)
                            if recap_recorder is not None:
                                recap_recorder.clear_live()
                                active_death_watch_until = -math.inf
                            if perf_mon is not None:
                                perf_mon.record_event("area", "Character session changed")
                            character_menu_revision = area_log.character_menu_revision
                            dim_cache.clear()
                            count_cache.clear()
                            roster_art_cache.clear()
                            exerted_trackers.clear()
                            exerted_cache.clear()
                            native_read_cache.clear()
                            invalidate_async_ocr()
                            if gpu_crnn is not None and hasattr(gpu_crnn, "_corridor_cache"):
                                with ocr_lock:
                                    gpu_crnn._corridor_cache.clear()
                            self.messages.put(("character_relogged", stop_event))
                        if area_loaded:
                            clear_buff_holds(reset_overlay=True)
                            self.messages.put(("player_dead", (stop_event, False)))
                            if recap_recorder is not None:
                                recap_recorder.clear_live()
                                active_death_watch_until = -math.inf
                            if ocr_incidents is not None:
                                ocr_incidents.reset(started)
                            if perf_mon is not None:
                                perf_mon.record_event("area", "Refreshing HUD after area load", safe_area=current_area)
                            self.messages.put(("sound_reset", stop_event))
                            refresh_until = started + 2.0
                            watchdog.reset(started)
                            last_native_ocr_retry.clear()
                            accepted_strips.clear()
                            last_scanned_ink.clear()
                            native_slash_hints.clear()
                            pending_resource_reads.clear()
                            verified_maximums.clear()
                            invalidate_async_ocr()
                            missing_row_probes.clear()
                            last_strip_scan.clear()
                            missing_rescue_interval["left"] = 2.0
                            missing_rescue_interval["right"] = 2.0
                            right_label_check_interval = RESOURCE_LABEL_CHECK_INTERVAL
                        current_name = area_log.area_name
                        if current_area is not in_safe_area or current_name != area_name:
                            in_safe_area = current_area
                            area_name = current_name
                            self.messages.put(("safe_area", (stop_event, in_safe_area, area_name)))

                        skill_tracking_changed = False
                        if self._layout_version != last_layout_ver:
                            last_layout_ver = self._layout_version
                            cached_poll_delay = float(self.settings.get("poll_delay", DEFAULT_POLL_DELAY))
                            new_layout = self._compute_scan_layout(monitor)
                            layout["dim_references"] = new_layout["dim_references"]
                            if new_layout["sig"] != layout["sig"]:
                                skill_tracking_changed = (
                                    new_layout["skill_boxes"] != layout["skill_boxes"]
                                    or new_layout["skill_tracking"] != layout["skill_tracking"]
                                )
                                zones_unchanged = (
                                    new_layout["abs_zones"] == layout["abs_zones"]
                                    and new_layout["scale"] == layout["scale"]
                                )
                                old_ux0, old_uy0, _, _ = layout["union_box"]
                                prev_tracked = set(layout["tracked_resources"])
                                new_tracked = set(new_layout["tracked_resources"])
                                new_ux0, new_uy0, new_ux1, new_uy1 = new_layout["union_box"]
                                layout = new_layout
                                watchdog.reset(started)
                                if zones_unchanged and calibrated_strips:
                                    for newly_enabled in new_tracked - prev_tracked:
                                        if self.stats[newly_enabled].cur is None:
                                            calibrated_strips.pop(newly_enabled, None)
                                    dx, dy = old_ux0 - new_ux0, old_uy0 - new_uy0
                                    if dx or dy:
                                        max_w = max(1, new_ux1 - new_ux0)
                                        max_h = max(1, new_uy1 - new_uy0)
                                        calibrated_strips = {
                                            n: (
                                                max(0, min(max_h - 1, sy0 + dy)),
                                                max(1, min(max_h, sy1 + dy)),
                                                max(0, min(max_w - 1, sx0 + dx)),
                                                max(1, min(max_w, sx1 + dx)),
                                            )
                                            for n, (sy0, sy1, sx0, sx1) in calibrated_strips.items()
                                        }
                                else:
                                    calibrated_strips.clear()
                                    parse_fail_counts.clear()
                                    last_strip_scan.clear()
                                    native_read_cache.clear()
                                if skill_tracking_changed:
                                    swipe_trackers.clear()
                                    glory_trackers.clear()
                                    exerted_trackers.clear()
                                    exerted_cache.clear()
                                    dim_cache.clear()
                                    count_cache.clear()
                                    calibrate_skill_darkness()
                                    self.messages.put(("skill_exerted", (stop_event, {})))
                                    last_sent_exerted = None
                                else:
                                    glory_trackers.clear()
                                self.messages.put(("skills", ({}, {}, {})))
                                last_sent_skills = None
                                rebuild_checker(reset_skills=skill_tracking_changed)
                                if skill_tracking_changed:
                                    reclaim_memory(now_ts=started, force_vram=True, request_gc=True)
                                if track_perf:
                                    cycle_t0 = time.perf_counter()
                                    reset_thread_gpu_ms()

                        force_recal = self.calibration_requested.is_set()
                        if force_recal:
                            if ocr_incidents is not None:
                                ocr_incidents.reset(started)
                            self.messages.put(("sound_reset", stop_event))
                            self.calibration_requested.clear()
                            calibration_note = auto_calibrate_skills()
                            if game_screens.blocked or not is_poe2_in_foreground():
                                self.calibration_requested.set()
                                continue
                            if stop_event.is_set():
                                break
                            layout = self._compute_scan_layout(monitor)
                            calibrate_skill_darkness()
                            self._reset_resource_readings()
                            self.anchor_memory.anchors["rage"] = copy.deepcopy(DEFAULT_RESOURCE_ANCHORS["rage"])
                            self.root.after(0, self._schedule_save)
                            calibrated_strips.clear()
                            parse_fail_counts.clear()
                            last_strip_scan.clear()
                            native_read_cache.clear()
                            exerted_trackers.clear()
                            exerted_cache.clear()
                            self.messages.put(("skills", ({}, {}, {})))
                            self.messages.put(("skill_exerted", (stop_event, {})))
                            last_sent_skills = None
                            last_sent_exerted = None
                            hint_pitch_map["left"] = None
                            hint_pitch_map["right"] = None
                            rebuild_checker(reset_skills=True)
                            watchdog.reset(time.monotonic())
                            if track_perf:
                                cycle_t0 = time.perf_counter()
                                reset_thread_gpu_ms()

                        now = time.monotonic()
                        recal_sides = []
                        missing_right_rows = set()
                        if force_recal or area_loaded:
                            recal_sides = ["left", "right"]
                        else:
                            vis_map = self.settings.get("bar_visibility", {})
                            for side in ("left", "right"):
                                side_has_any = any(n in calibrated_strips for n in SIDE_ORDER[side])
                                labeled_names = side_labels.get(side, ())
                                retry_left = side == "left" and "corrupted blood" in labeled_names
                                fast_retry = (retry_left or now < refresh_until) and any(
                                    self._tracks_resource(name, vis_map) and name not in calibrated_strips
                                    and (not side_has_any or name in labeled_names or self.stats[name].max is not None)
                                    for name in SIDE_ORDER[side]
                                )
                                if fast_retry and now - last_recal_attempt[side] >= 0.65:
                                    recal_sides.append(side)
                                elif ((not side_has_any
                                       or (side == "left" and "life" not in calibrated_strips
                                           and self._tracks_resource("life", vis_map)))
                                      and now - last_recal_attempt[side] >= 4.0):
                                    recal_sides.append(side)
                                elif side == "right" and side_has_any and now - last_missing_rescue[side] >= missing_rescue_interval[side]:
                                    missing_right_rows = {
                                        name for name in SIDE_ORDER["right"]
                                        if self._tracks_resource(name, vis_map) and name not in calibrated_strips
                                    }
                                    if missing_right_rows:
                                        recal_sides.append(side)

                        check_right_labels = ("right" not in recal_sides
                                              and now - last_right_label_check >= right_label_check_interval
                                              and any(name in calibrated_strips for name in SIDE_ORDER["right"]))
                        if (recal_sides or check_right_labels) and (not fresh_hud or force_recal or area_loaded):
                            if check_right_labels:
                                last_right_label_check = now
                            # Reuse a recent DXGI frame that already covers union_box before falling
                            # back to synchronous MSS grabs; use camera only on forced/area recals.
                            cal_frame = None
                            if (not (force_recal or area_loaded or resume_pending)
                                    and last_union_cache[0] is not None
                                    and (now - last_union_cache[2]) <= 0.25):
                                cal_frame = slice_frame_box(
                                    last_union_cache[0], last_union_cache[1], layout["union_box"]
                                )
                            if cal_frame is None:
                                cal_frame = grab_union_cpu(layout["union_box"], allow_mss=True,
                                                           use_camera=bool(force_recal or area_loaded))
                            if cal_frame is not None and not probe_game_screens():
                                right_labels = None
                                if check_right_labels:
                                    label_ink = right_label_band_ink(cal_frame)
                                    ink_changed = (
                                        last_verified_label_ink is None
                                        or label_ink.shape != last_verified_label_ink.shape
                                        or int(np.count_nonzero(
                                            ((label_ink == 2) & (last_verified_label_ink == 0))
                                            | ((last_verified_label_ink == 2) & (label_ink == 0))
                                        )) > 12
                                    )
                                    if ink_changed:
                                        right_labels = read_right_labels(cal_frame)
                                        missing_visible_labeled = any(
                                            label.name in SIDE_ORDER["right"]
                                            and self._tracks_resource(label.name, vis_map)
                                            and label.name not in calibrated_strips
                                            for label in right_labels
                                        )
                                        if (missing_visible_labeled
                                                or _conflicting_resource_rows(calibrated_strips, right_labels,
                                                                              layout["rel_zones"]["right"][1])):
                                            recal_sides.append("right")
                                            right_label_check_interval = RESOURCE_LABEL_CHECK_INTERVAL
                                        elif {name for name in SIDE_ORDER["right"] if name in calibrated_strips
                                              }.issubset(label.name for label in right_labels):
                                            last_verified_label_ink = label_ink
                                            right_label_check_interval = min(10.0, right_label_check_interval * 1.5)
                                    else:
                                        right_label_check_interval = min(10.0, right_label_check_interval * 1.5)
                                required_right_labels = set()
                                if missing_right_rows:
                                    last_missing_rescue["right"] = now
                                    previous = missing_row_probes.get("right")
                                    current_ink, current_mid, has_uncal_pair = missing_row_probe(cal_frame, "right")
                                    if not has_uncal_pair:
                                        # No uncalibrated cur/max HUD readout exists outside calibrated rows
                                        # (ignoring bright Mana globe rim highlights / flickering brazier VFX).
                                        missing_row_probes["right"] = (now, current_ink, current_mid)
                                        missing_rescue_interval["right"] = min(15.0, missing_rescue_interval["right"] * 1.5)
                                        recal_sides.remove("right")
                                    elif previous:
                                        required_right_labels = missing_right_rows
                                        prev_at, prev_ink, prev_mid = previous
                                        bg_same = (
                                            prev_mid.shape == current_mid.shape
                                            and int(np.count_nonzero(current_mid ^ prev_mid)) <= 24
                                        )
                                        if (now - prev_at < 4.0 and prev_ink.shape == current_ink.shape
                                                and _resource_glyphs_match(current_ink, prev_ink) and bg_same):
                                            recal_sides.remove("right")
                                    else:
                                        required_right_labels = missing_right_rows
                                calibration_changed = False
                                for side in recal_sides:
                                    if side == "right":
                                        last_verified_label_ink = None
                                    last_recal_attempt[side] = now
                                    other_pitch = hint_pitch_map.get("left" if side == "right" else "right")
                                    result = run_side_calibration(
                                        cal_frame, side,
                                        keep_on_empty=not force_recal,
                                        force_reset=force_recal,
                                        force_stats=((LABEL_REQUIRED_RESOURCES & calibrated_strips.keys())
                                                     if area_loaded and side == "right" else None),
                                        hint_pitch=other_pitch,
                                        required_labels=required_right_labels if side == "right" else (),
                                        labels=right_labels if side == "right" else None,
                                    )
                                    done_at = time.monotonic()
                                    last_recal_attempt[side] = done_at
                                    last_missing_rescue[side] = done_at
                                    if side == "right":
                                        if result is False:
                                            missing_rescue_interval["right"] = min(15.0, missing_rescue_interval["right"] * 2.0)
                                        else:
                                            missing_rescue_interval["right"] = 2.0
                                    calibration_changed = calibration_changed or result is not False
                                if calibration_changed:
                                    rebuild_checker(seed_frame=cal_frame)
                                if recal_sides:
                                    # Reclaim CRAFT calibration activation blocks right after side calibration.
                                    reclaim_memory(
                                        now_ts=time.monotonic(),
                                        force_vram=True,
                                        request_gc=bool(force_recal or area_loaded),
                                    )
                        if force_recal:
                            if skill_darkness:
                                calibration_note += f" Cooldown tracking is ready for {len(skill_darkness)} skills."
                            self.messages.put(("status", "running"))
                            self.messages.put(("auto_calibration", (stop_event, calibration_note, False)))

                        now = time.monotonic()
                        if resume_pending:
                            for scan in effect_scans.values():
                                scan.last_scan = -math.inf
                            last_charm_scan = -math.inf
                            last_flask_scan = -math.inf
                        active_scans = {}
                        for group, scan in effect_scans.items():
                            if not self._tracks_effects(group) or scan.failed or now - scan.last_scan < EFFECT_SCAN_INTERVAL:
                                continue
                            if scan.detector is None:
                                try:
                                    scan.detector = scan.detector_type(*EFFECT_CATALOGS[group], probe_ocr)
                                except (OSError, ValueError) as error:
                                    scan.failed = True
                                    if perf_mon is not None:
                                        perf_mon.record_event("error", "Effect catalog could not load", group=group,
                                                              **exception_details(*sys.exc_info()))
                                    self.messages.put((group, (stop_event, now, (),
                                                               f"{group[:-1].title()} catalog could not load: {error}", None)))
                                    continue
                            active_scans[group] = scan
                        upper_box = None
                        if active_scans:
                            x0, y0, x1, y1 = zip(*(scan.box for scan in active_scans.values()))
                            upper_box = min(x0), min(y0), max(x1), max(y1)
                        now = time.monotonic()
                        probe_capture = resume_pending or now - last_capture_check >= strip_refresh_interval
                        lower_box = active_grab_box
                        charm_alerts = self._tracks_sound("charms_empty")
                        charms_enabled = self.settings.get("show_charms", True) or charm_alerts
                        if not charms_enabled and charm_views:
                            charm_detector.clear()
                            charm_views = ()
                            self.messages.put(("charms", (stop_event, charm_views)))
                        scan_charms = charms_enabled and now - last_charm_scan >= CHARM_SCAN_INTERVAL
                        flask_alerts = self._tracks_sound("flasks") or self._tracks_sound("flasks_low")
                        flasks_enabled = self.settings.get("show_flasks", True) or flask_alerts
                        if not flasks_enabled and flask_views:
                            flask_detector.clear()
                            flask_views = ()
                            self.messages.put(("flasks", (stop_event, flask_views)))
                        scan_flasks = flasks_enabled and now - last_flask_scan >= FLASK_SCAN_INTERVAL
                        grab_box = lower_box
                        extra_boxes = []
                        if scan_charms:
                            last_charm_scan = now
                        if scan_flasks:
                            last_flask_scan = now
                        # Keep DXcam's capture region constant while charms/flasks are enabled so
                        # dxcam does not release and rebuild its D3D11 staging surface every 0.2s.
                        if charms_enabled and (scan_charms or camera is not None):
                            extra_boxes.append(charm_box)
                        if flasks_enabled and (scan_flasks or camera is not None):
                            extra_boxes.append(flask_box)
                        if extra_boxes:
                            x0, y0, x1, y1 = zip(lower_box, *extra_boxes)
                            grab_box = min(x0), min(y0), max(x1), max(y1)
                        want_screen_probe = (now - last_screen_probe) >= GAME_SCREEN_POLL_INTERVAL
                        if (camera is None and dxcam_available_at_start and sys.platform == "win32"
                                and not (focus_resume_pending or resume_pending)
                                and now >= dxcam_reattach_after):
                            new_cam = _create_dxcam_for_monitor(monitor, monitor_idx)
                            if new_cam is not None:
                                new_roi = _DxgiMultiRoiCapture(new_cam, monitor_width, monitor_height)
                                camera = new_cam
                                multi_roi = new_roi
                                backend_name = "DXcam ROI-GPU" if new_roi.enabled else "DXcam BGRA"
                                dxcam_reattach_after = math.inf
                                dxcam_reattach_backoff = 12.0
                                mss_lower_streak = 0
                                watchdog.reset(now)
                                last_diagnostic = None
                                if perf_mon is not None:
                                    perf_mon.record_event("capture", "DXcam reattached",
                                                          capture_backend=backend_name)
                            else:
                                dxcam_reattach_backoff = min(60.0, dxcam_reattach_backoff * 2.0)
                                dxcam_reattach_after = now + dxcam_reattach_backoff
                        if is_ctrl_pressed():
                            skill_roster.pause_for_modifier(now)
                        upper_prefer_mss = any(scan.prefer_mss for scan in active_scans.values())
                        mss_mode = "both"
                        if (camera is None and sys.platform == "win32" and upper_box is not None
                                and not fresh_hud and not probe_capture and cached_poll_delay < 0.02):
                            can_stagger_upper = (
                                not want_screen_probe and not (focus_resume_pending or resume_pending)
                                and not scan_charms and not scan_flasks
                            )
                            if mss_lower_streak >= 2 and can_stagger_upper:
                                mss_mode = "upper"
                                mss_lower_streak = 0
                            else:
                                mss_mode = "lower"
                                mss_lower_streak += 1
                        extra_rois = None
                        boss_cfg = self.settings.get("boss_tracking", {})
                        scan_boss = (
                            bool(boss_cfg.get("enabled", False))
                            and (boss_cfg.get("cull_enabled", True) or boss_cfg.get("debuffs_enabled", True))
                            and in_safe_area is not True and not gray_skill_bar
                            and (started - last_boss_scan) >= BOSS_SCAN_INTERVAL
                        )
                        # Insert small top-center ROIs (boss & nameplate) before the tall replay ROI
                        # so DXGI's single-surface height budget never starves nameplate or boss capture.
                        if scan_boss:
                            last_boss_scan = started
                            extra_rois = {"boss": boss_box}
                        if (recap_recorder is not None and in_safe_area is not True
                                and not gray_skill_bar and not (active_death_id and started <= active_death_watch_until)):
                            wants_np = recap_recorder.wants_nameplate(started)
                            wants_rep = recap_recorder.wants_replay_frame(started)
                            if wants_np or wants_rep:
                                if extra_rois is None:
                                    extra_rois = {}
                                if wants_np:
                                    extra_rois["nameplate"] = nameplate_box
                                if wants_rep:
                                    extra_rois["replay"] = replay_box
                        cpu_frame, upper_frame, upper_source, full_frame, present_info, screen_crops = grab_hud_cpu(
                            grab_box, upper_box, probe_capture, fresh=fresh_hud,
                            want_screen_probe=want_screen_probe, upper_prefer_mss=upper_prefer_mss,
                            mss_mode=mss_mode, extra_rois=extra_rois,
                        )
                        if scan_boss:
                            boss_crop = screen_crops.get("boss") if isinstance(screen_crops, dict) else None
                            if boss_crop is None and cpu_frame is not None and not want_screen_probe:
                                boss_crop = grab_screen_region(boss_box)
                            if boss_crop is not None:
                                if boss_detector is None and not boss_detector_failed:
                                    try:
                                        boss_detector = BossFrameDetector(*EFFECT_CATALOGS["debuffs"])
                                    except (OSError, ValueError):
                                        boss_detector_failed = True
                                        boss_detector = BossFrameDetector()
                                if boss_detector is not None:
                                    obs = boss_detector.scan(
                                        boss_crop, monitor_width, monitor_height,
                                        detect_debuffs=bool(boss_cfg.get("debuffs_enabled", True)),
                                        watched=boss_cfg.get("watched_debuffs"),
                                    )
                                    self.messages.put(("boss_frame", (stop_event, started, obs)))
                        if extra_rois and recap_recorder is not None:
                            rep_crop = screen_crops.get("replay") if isinstance(screen_crops, dict) else None
                            if rep_crop is None and cpu_frame is not None and "replay" in extra_rois:
                                rep_crop = grab_screen_region(replay_box)
                            if rep_crop is not None:
                                recap_recorder.submit_replay_frame(started, rep_crop)
                            np_crop = screen_crops.get("nameplate") if isinstance(screen_crops, dict) else None
                            if np_crop is None and cpu_frame is not None and "nameplate" in extra_rois:
                                np_crop = grab_screen_region(nameplate_box)
                            if np_crop is not None:
                                recap_recorder.submit_nameplate(started, np_crop)
                        if (active_death_id is not None and recap_store is not None
                                and started <= active_death_watch_until and is_poe2_in_foreground()):
                            if not active_death_scraped and (started - last_summary_probe) >= 0.25:
                                last_summary_probe = started
                                ds_frame = grab_screen_region(death_summary_box)
                                if ds_frame is not None and death_scraper.is_open_fast(
                                    ds_frame, death_summary_box[:2], monitor_width, monitor_height
                                ):
                                    with ocr_lock:
                                        poe_sum, panel_jpeg = death_scraper.scrape(
                                            ds_frame, death_summary_box[:2], monitor_width, monitor_height,
                                            probe_ocr or ocr,
                                        )
                                    if poe_sum is not None:
                                        active_death_scraped = True
                                        enriched = recap_store.enrich_poe_summary(
                                            active_death_id, poe_sum, panel_jpeg=panel_jpeg,
                                        )
                                        if enriched is not None:
                                            self.messages.put(("death_recap_enriched", (stop_event, active_death_id, enriched)))
                            elif active_death_scraped and (started - last_attacker_probe) >= 0.40:
                                last_attacker_probe = started
                                ds_frame = grab_screen_region(death_summary_box)
                                if ds_frame is not None and death_scraper.is_open_fast(
                                    ds_frame, death_summary_box[:2], monitor_width, monitor_height,
                                    allow_translucent=True,
                                ):
                                    with ocr_lock:
                                        att = death_scraper.scrape_attacker_tooltip(
                                            ds_frame, death_summary_box[:2], monitor_width, monitor_height,
                                            probe_ocr or ocr,
                                        )
                                    if att is not None:
                                        enriched = recap_store.enrich_poe_summary(
                                            active_death_id, {}, attacker=att,
                                        )
                                        if enriched is not None:
                                            self.messages.put(("death_recap_enriched", (stop_event, active_death_id, enriched)))
                        skill_sample_time = time.monotonic()
                        if is_ctrl_pressed():
                            skill_roster.pause_for_modifier(skill_sample_time)
                        if not is_poe2_in_foreground():
                            skill_roster.pause_for_focus(skill_sample_time)
                            continue
                        # If the deadline passed during a strip-only DXGI grab, request the
                        # menu strips next frame instead of doing extra synchronous MSS grabs.
                        if (want_screen_probe or screen_crops is None) and probe_game_screens(
                            full_frame=full_frame,
                            upper_frame=upper_frame,
                            upper_box=upper_box,
                            lower_frame=cpu_frame,
                            lower_box=grab_box,
                            screen_crops=screen_crops,
                        ):
                            refresh_blocked_effect_timers(time.monotonic())
                            if perf_mon is not None:
                                perf_mon.reset_live_fps()
                            watchdog.reset(time.monotonic())
                            stop_event.wait(GAME_SCREEN_POLL_INTERVAL)
                            continue
                        if track_perf and present_info is not None and present_info[0] > 0:
                            perf_mon.record_present_frames(present_info[0], present_info[1])
                        if cpu_frame is None and mss_mode != "upper":
                            no_new_frame += 1
                        resuming_hud = focus_resume_pending or resume_pending
                        if resuming_hud:
                            if cpu_frame is None:
                                retry_interval = FOREGROUND_POLL_INTERVAL if focus_resume_pending else GAME_SCREEN_POLL_INTERVAL
                                stop_event.wait(retry_interval)
                                continue
                            checker.reset_skill_state()
                            # Force a read of every calibrated row from the first fresh gameplay frame.
                            last_strip_scan.clear()
                            last_native_ocr_retry.clear()
                            native_read_cache.clear()
                            accepted_strips.clear()
                            last_scanned_ink.clear()
                            native_slash_hints.clear()
                            pending_resource_reads.clear()
                            invalidate_async_ocr()
                        if focus_resume_pending:
                            skill_roster.pause_for_focus(skill_sample_time)
                            focus_refresh_until = now + _FOCUS_REFRESH_WINDOW
                            refresh_until = now + 2.0
                            missing_row_probes.clear()
                            last_verified_label_ink = None
                            last_right_label_check = now
                            last_missing_rescue["right"] = now
                            missing_rescue_interval["left"] = 2.0
                            missing_rescue_interval["right"] = 2.0
                            right_label_check_interval = RESOURCE_LABEL_CHECK_INTERVAL
                            parse_fail_counts.clear()
                            verified_maximums.clear()
                            for stat in all_stats_tuple:
                                stat.reset_confirmation()
                            for tracker in swipe_trackers.values():
                                tracker.last_sample_change = now
                            watchdog.reset(now)
                        if resume_pending:
                            refresh_until = max(refresh_until, now + 2.0)
                            missing_row_probes.clear()
                            last_right_label_check = now
                            last_missing_rescue["right"] = now
                            missing_rescue_interval["left"] = 2.0
                            missing_rescue_interval["right"] = 2.0
                            right_label_check_interval = RESOURCE_LABEL_CHECK_INTERVAL
                            for tracker in swipe_trackers.values():
                                tracker.reset_cooldown()
                            exerted_trackers.clear()
                            exerted_cache.clear()
                            last_sent_skills = None
                            last_sent_exerted = None
                            watchdog.reset(time.monotonic())
                        if full_frame is not None:
                            last_union_cache = (full_frame, full_screen_box, now)
                        elif cpu_frame is not None:
                            last_union_cache = (cpu_frame, grab_box, now)
                        charm_frame = flask_frame = None
                        if (scan_charms or scan_flasks or grab_box != lower_box) and cpu_frame is not None:
                            gx, gy = grab_box[:2]
                            if scan_charms:
                                x0, y0, x1, y1 = charm_box
                                charm_frame = cpu_frame[y0 - gy:y1 - gy, x0 - gx:x1 - gx]
                            if scan_flasks:
                                x0, y0, x1, y1 = flask_box
                                flask_frame = cpu_frame[y0 - gy:y1 - gy, x0 - gx:x1 - gx]
                            x0, y0, x1, y1 = lower_box
                            cpu_frame = cpu_frame[y0 - gy:y1 - gy, x0 - gx:x1 - gx]
                        recover_stalls = in_safe_area is False
                        sample = _watchdog_sample(cpu_frame, lower_box, layout["skill_boxes"]) if recover_stalls else None
                        if watchdog.should_probe(sample, now, enabled=recover_stalls):
                            no_frames = now - watchdog.last_frame >= STALL_SECONDS
                            # Compare the stalled HUD with a separate capture before taking action.
                            # An idle, healthy screen can legitimately look the same for many seconds.
                            probe_frame = grab_union_cpu(lower_box, use_camera=False) if camera is not None else None
                            if probe_frame is None and no_frames:
                                try:
                                    replacement = _open_mss()
                                except Exception:
                                    pass
                                else:
                                    capture_stack.close()
                                    capture = capture_stack.enter_context(replacement)
                                    probe_frame = grab_union_cpu(lower_box, use_camera=False)
                            probe = _watchdog_sample(probe_frame, lower_box, layout["skill_boxes"])
                            if probe is not None and any(part.strip(b"\0") for part in probe) and (
                                no_frames or _watchdog_capture_changed(watchdog.sample, probe)
                            ):
                                if multi_roi is not None:
                                    with contextlib.suppress(Exception):
                                        multi_roi.release()
                                    multi_roi = None
                                if camera is not None:
                                    with contextlib.suppress(Exception):
                                        camera.release()
                                    camera = None
                                if incidents is not None:
                                    incidents.record("capture_backend_recovery", target=backend_name,
                                                     active_backend="MSS")
                                backend_name = "MSS recovery"
                                if sys.platform == "win32" and dxcam_available_at_start:
                                    dxcam_reattach_after = now + dxcam_reattach_backoff
                                mss_lower_streak = 0
                                cpu_frame = probe_frame
                                skill_sample_time = time.monotonic()
                                if upper_box is not None:
                                    upper_frame = grab_union_cpu(upper_box, use_camera=False)
                                    upper_source = "MSS"
                                rebuild_checker(seed_frame=None)
                                last_strip_scan.clear()
                                native_read_cache.clear()
                                last_sent_skills = None
                                watchdog.reset(now)
                                last_diag_time = now
                                self.messages.put(("diagnostic", ("Reading the game screen again.",
                                                                  "HUD capture stalled. Recovered with MSS.")))
                        if probe_capture or cpu_frame is not None:
                            last_capture_check = now
                        fallback_groups = {
                            group for group, scan in active_scans.items()
                            if upper_source == "DXcam" and (
                                scan.prefer_mss or now - scan.last_probe >= EFFECT_CAPTURE_PROBE_INTERVAL
                            )
                        }
                        fallback = grab_union_cpu(upper_box, use_camera=False) if fallback_groups else None
                        def maybe_recover_sides(now_ts, *, skip_right=False):
                            recover_sides = []
                            failing_stats = set()
                            vis_now = self.settings.get("bar_visibility", {})
                            for side in ("left", "right"):
                                if side == "right" and skip_right:
                                    continue
                                side_names = [
                                    n for n in SIDE_ORDER[side]
                                    if n in calibrated_strips and self._tracks_resource(n, vis_now)
                                ]
                                bad_names = [n for n in side_names if parse_fail_counts.get(n, 0) >= 6]
                                if bad_names and (now_ts - last_recal_attempt[side]) >= 4.0:
                                    recover_sides.append(side)
                                    failing_stats.update(bad_names)
                            if recover_sides:
                                cal_frame = grab_union_cpu(layout["union_box"], allow_mss=True)
                                if cal_frame is not None:
                                    for side in recover_sides:
                                        last_recal_attempt[side] = now_ts
                                        other_pitch = hint_pitch_map.get("left" if side == "right" else "right")
                                        run_side_calibration(
                                            cal_frame, side,
                                            keep_on_empty=True,
                                            force_stats=failing_stats,
                                            hint_pitch=other_pitch,
                                        )
                                    rebuild_checker(seed_frame=cal_frame)
                                    reclaim_memory(now_ts=time.monotonic(), force_vram=True)

                        def drain_async_ocr(frame_arg, frame_box_arg, now_ts):
                            if async_ocr is None:
                                return 0, False, False
                            completed = async_ocr.take_result()
                            if not completed:
                                return 0, False, False
                            async_readings = []
                            async_confirmed = set()
                            async_scan_images = {}
                            for name, entry in completed.items():
                                (seq, pair, prev_max, corroborated, confirmed_chg,
                                 verified_max_val, clear_verified, crop_img, ink_img) = entry
                                if async_strip_seq.get(name) != seq or name not in calibrated_strips:
                                    continue
                                if clear_verified:
                                    verified_maximums.pop(name, None)
                                if verified_max_val is not None:
                                    verified_maximums[name] = (verified_max_val, now_ts)
                                if confirmed_chg:
                                    async_confirmed.add(name)
                                async_scan_images[name] = (crop_img, ink_img)
                                async_readings.append((name, pair, prev_max, corroborated))
                            if not async_readings:
                                return 0, False, False
                            recal_fr = reconcile_right_stack_shift(async_readings, frame_arg, frame_box_arg, now_ts)
                            if recal_fr is not None:
                                async_readings = [it for it in async_readings if it[0] not in right_side_names]
                            acc = publish_resource_readings(
                                async_readings, async_confirmed, async_scan_images, now_ts
                            )
                            if recal_fr is not None:
                                rebuild_checker(seed_frame=recal_fr)
                            publish_resource_alerts()
                            return acc, recal_fr is not None, True

                        if cpu_frame is None:
                            _, async_rebuilt, async_had = drain_async_ocr(None, lower_box, now)
                            if async_had and not async_rebuilt:
                                maybe_recover_sides(now)
                            if upper_frame is not None or fallback is not None or probe_capture:
                                publish_effect_scans(active_scans, upper_frame, upper_source, upper_box,
                                                     fallback_groups, fallback, now)
                            if (now - last_touch_time) >= 0.45:
                                last_touch_time = now
                                for st in all_stats_tuple:
                                    st.touch(now)
                            if track_perf:
                                wall_ms = (time.perf_counter() - cycle_t0) * 1000.0
                                gpu_ms = take_thread_gpu_ms()
                                perf_mon.record_worker_cycle(max(0.0, wall_ms - gpu_ms), gpu_ms)

                            delay = max(0.0, cached_poll_delay - (time.monotonic() - started))
                            if camera is None:
                                delay = max(delay, 0.004)
                            wait_for_next_hud(delay)
                            continue

                        hud_frames += 1

                        if now - last_gray_probe >= 0.15:
                            last_gray_probe = now
                            gray = (in_safe_area is not True and not self.settings["show_overlay_in_hideouts"]
                                    and _skill_row_is_gray(cpu_frame, lower_box, layout["gray_skill_boxes"]))
                            if gray == gray_candidate and gray != gray_skill_bar:
                                if in_safe_area is None:
                                    glory_trackers.clear()
                                gray_skill_bar = gray
                                if not gray:
                                    last_sent_skill_assignments = None
                                self.messages.put(("gray_skill_bar", (stop_event, gray)))
                            gray_candidate = gray

                        t_after_cap = time.perf_counter() if track_perf else 0.0
                        has_blood = "corrupted blood" in side_labels.get("left", ())
                        if has_blood or resuming_hud or now - last_left_col_probe >= 0.10:
                            last_left_col_probe = now
                            lx, ly, lr, lb = layout["abs_zones"]["left"]
                            gx, gy = lower_box[:2]
                            left_crop = cpu_frame[ly - gy:lb - gy, lx - gx:lr - gx, :3]
                            life_strip = calibrated_strips.get("life")
                            life_y = (
                                (life_strip[0] + life_strip[1]) / 2 - layout["rel_zones"]["left"][1]
                                if life_strip is not None else None
                            )
                            column = _left_hud_column(
                                left_crop, lx, layout["scale"][1], check_normal=has_blood, expected_y=life_y,
                            )
                            if column is not None and column[0] != has_blood:
                                # Rebind before the old crops can publish truncated numbers from this frame.
                                result = run_side_calibration(None, "left", force_reset=True, left_crop=left_crop)
                                last_recal_attempt["left"] = now
                                if result is not False:
                                    rebuild_checker()
                                    continue
                        strip_changed_flags, visual_cds = checker.check_frame(cpu_frame)
                        t_after_chk = time.perf_counter() if track_perf else 0.0
                        # Publish cooldowns before OCR and catalog scans delay the capture timestamp.
                        if layout["skills_enabled"]:
                            cooldowns = {}
                            glory = {}
                            ready_slots = set()
                            full_glory_slots = set()
                            live_skill_reading = not (resuming_hud or area_loaded or force_recal)
                            skill_alerts = live_skill_reading and self._tracks_sound("skills")
                            glory_alerts = live_skill_reading and self._tracks_sound("glory")
                            if not skill_alerts or last_sent_skills is None:
                                watched_cooldown_swipes.clear()
                            previous_glory = last_sent_skills[2] if last_sent_skills else {}
                            capture_x, capture_y, _, _ = lower_box
                            def cached_skill_dimmed(slot_id, crop_img, ref):
                                prev = dim_cache.get(slot_id)
                                if (prev is not None and prev[0] == ref
                                        and np.array_equal(crop_img, prev[1])):
                                    return prev[2]
                                val = _skill_glory_dimmed(crop_img, ref)
                                dim_cache[slot_id] = (ref, crop_img.copy(), val)
                                return val

                            for sid, reference in layout["glory_references"].items():
                                x0, y0, x1, y1 = layout["skill_boxes"][sid]
                                crop = cpu_frame[y0 - capture_y:y1 - capture_y, x0 - capture_x:x1 - capture_x]
                                dimmed = cached_skill_dimmed(sid, crop, reference)
                                gx0, gy0, gx1, gy1 = layout["glory_boxes"][sid]
                                glory_crop = cpu_frame[gy0 - capture_y:gy1 - capture_y, gx0 - capture_x:gx1 - capture_x]
                                gtracker = glory_trackers.get(sid)
                                if gtracker is None:
                                    expected_side = round(monitor["height"] * (41.0 / REFERENCE_SIZE[1]))
                                    gtracker = _SkillGloryTracker(
                                        (x0 - gx0, y0 - gy0, x1 - gx0, y1 - gy0),
                                        expected_side=expected_side,
                                        warm_bleed=sid in layout.get("fuel_slots", ()),
                                    )
                                    glory_trackers[sid] = gtracker
                                percent = gtracker.observe(glory_crop)
                                is_fuel = sid in layout.get("fuel_slots", ())
                                if dimmed is None and percent is not None and not is_fuel:
                                    dimmed = percent < 100
                                if dimmed is not None or percent is not None:
                                    glory[sid] = (dimmed, percent)
                                    _, previous_percent = previous_glory.get(sid, (None, None))
                                    if glory_alerts and not is_fuel and _glory_became_full(percent, previous_percent):
                                        full_glory_slots.add(sid)
                                    if perf_mon is not None:
                                        signal = (dimmed, None if percent is None else percent == 100)
                                        if skill_signals.get(sid) != signal:
                                            skill_signals[sid] = signal
                                            perf_mon.record_event("skill_glory", "Glory state changed", slot=sid,
                                                                  dimmed=dimmed, percent=percent)
                            skill_boxes = layout["skill_boxes"]
                            stage_specs = layout.get("stage_specs") or {}
                            if stage_specs:
                                for stale in list(stage_matchers):
                                    if stale not in stage_specs:
                                        stage_matchers.pop(stale, None)
                                stages = {}
                                for sid, entries in stage_specs.items():
                                    if sid not in skill_boxes:
                                        continue
                                    matcher = stage_matchers.get(sid)
                                    if matcher is None:
                                        matcher = _SkillStageMatcher(entries)
                                        stage_matchers[sid] = matcher
                                    if matcher.valid:
                                        sx0, sy0, sx1, sy1 = skill_boxes[sid]
                                        scrop = cpu_frame[sy0 - capture_y:sy1 - capture_y, sx0 - capture_x:sx1 - capture_x]
                                        matched = matcher.match(scrop)
                                        if matched is not None:
                                            stages[sid] = matched
                            else:
                                stage_matchers.clear()
                                stages = {}
                            if stages != last_sent_stages:
                                self.messages.put(("skill_stages", (stop_event, stages)))
                                last_sent_stages = stages
                            active_warcry_boxes = {}
                            for slot in self.settings["skills"]["slots"]:
                                sid = slot["id"]
                                if sid not in skill_boxes or not slot.get("enabled", True):
                                    continue
                                slot_name = slot.get("name", "")
                                if not is_warcry_skill(slot_name):
                                    continue
                                if exerted_counter_config(self.settings, slot_name)["mode"] != "Off":
                                    active_warcry_boxes[sid] = skill_boxes[sid]
                            for idx, (sid, _, configured_cd) in enumerate(checker.active_slots):
                                active_stage = stages.get(sid)
                                active_stage_id = active_stage[0] if active_stage else None
                                if active_stage_id and active_stage_id in layout.get("stage_pause_ids", {}).get(sid, ()):
                                    continue
                                stage_cd_map = layout.get("stage_cooldown_maps", {}).get(sid)
                                if stage_cd_map and active_stage_id in stage_cd_map:
                                    configured_cd = stage_cd_map[active_stage_id]
                                x0, y0, x1, y1 = skill_boxes[sid]
                                tracker = swipe_trackers.get(sid)
                                if tracker is None:
                                    tracker = _SkillSwipeTracker(
                                        x1 - x0, y1 - y0, skill_darkness.get(sid),
                                        warcry=sid in layout["warcry_cooldown_slots"],
                                    )
                                    swipe_trackers[sid] = tracker
                                dynamic_cd = sid in layout["dynamic_cooldown_slots"]
                                state = tracker.observe(
                                    cpu_frame, x0 - capture_x, y0 - capture_y,
                                    bool(visual_cds[idx]), configured_cd, skill_sample_time,
                                    recover_stalls=recover_stalls,
                                    dynamic_cd=dynamic_cd,
                                    defer_ready_glow=layout["defer_skill_ready_glow"],
                                )
                                if state is not None:
                                    cooldowns[sid] = state
                                if perf_mon is not None:
                                    active = tracker.swipe_end is not None
                                    visual_dark = bool(visual_cds[idx])
                                    display_signal = state is not None and (
                                        state.fraction > 0 or state.timer_end > skill_sample_time
                                        or state.dynamic_timer is not None
                                    )
                                    observed = tracker.last_observed_swipe
                                    swipe_shape = ("unmatched" if observed is None else "clear" if observed == 0
                                                   else "full" if observed == 1 else "partial")
                                    signal = (visual_dark, swipe_shape, active, display_signal)
                                    if skill_signals.get(sid) != signal:
                                        skill_signals[sid] = signal
                                        timer_s = None
                                        if state is not None:
                                            timer_s = (state.dynamic_timer.remaining_at(skill_sample_time)
                                                       if state.dynamic_timer is not None
                                                       else max(0.0, state.timer_end - skill_sample_time))
                                        perf_mon.record_event(
                                            "skill_cooldown", "Cooldown evidence changed", slot=sid,
                                            visual_dark=visual_dark, tracker_active=active, display_signal=display_signal,
                                            native_swipe=swipe_shape,
                                            calibrated=sid in skill_darkness, ready_art=tracker.ready_time is not None,
                                            configured_s=configured_cd, dynamic=sid in layout["dynamic_cooldown_slots"],
                                            warcry=sid in layout["warcry_cooldown_slots"],
                                            swipe_fraction=round(state.fraction, 3) if state else None,
                                            timer_s=round(timer_s, 3) if timer_s is not None else None,
                                        )
                                if skill_alerts and cooldown_swipe_finished(
                                    watched_cooldown_swipes, sid, state, skill_sample_time,
                                    native_active=tracker.swipe_end is not None, dynamic=dynamic_cd,
                                ):
                                    ready_slots.add(sid)
                            for sid, reference in layout["dim_references"].items():
                                cd_state = cooldowns.get(sid)
                                has_active_swipe = (
                                    cd_state is not None and (cd_state.fraction > 0 or cd_state.swipe_duration > 0)
                                    and skill_sample_time < cd_state.swipe_until
                                )
                                if not has_active_swipe:
                                    eff_ref = reference
                                    active_stage = stages.get(sid)
                                    if active_stage and getattr(self, "skill_catalog", None) is not None:
                                        stage_ref = _skill_ready_brightness(self.skill_catalog.icons.get(active_stage[1]))
                                        if stage_ref:
                                            eff_ref = stage_ref
                                    x0, y0, x1, y1 = skill_boxes[sid]
                                    crop = cpu_frame[y0 - capture_y:y1 - capture_y, x0 - capture_x:x1 - capture_x]
                                    if cached_skill_dimmed(sid, crop, eff_ref) is True:
                                        glory[sid] = (True, None)
                            counts = _skill_counts_in_frame(cpu_frame, skill_boxes, (capture_x, capture_y),
                                                           count_cache)
                            skill_state = (cooldowns, counts, glory)
                            if skill_state != last_sent_skills:
                                self.messages.put(("skills", skill_state))
                                last_sent_skills = skill_state
                                if recap_recorder is not None:
                                    recap_recorder.record_skills(
                                        skill_sample_time, self.settings["skills"]["slots"], cooldowns,
                                    )
                            for group, slots in (("skills", ready_slots), ("glory", full_glory_slots)):
                                if slots:
                                    names = {_skill_name_key(slot["name"]) for slot in self.settings["skills"]["slots"]
                                             if slot["id"] in slots}
                                    self.messages.put(("sound_skill_ready", (stop_event, group, sorted(names - {""}))))
                            if active_warcry_boxes:
                                exerted = _skill_exerted_in_frame(
                                    cpu_frame, active_warcry_boxes, (capture_x, capture_y),
                                    trackers=exerted_trackers, cache=exerted_cache,
                                )
                            else:
                                exerted_trackers.clear()
                                exerted_cache.clear()
                                exerted = {}
                            if exerted != last_sent_exerted:
                                self.messages.put(("skill_exerted", (stop_event, exerted)))
                                last_sent_exerted = exerted
                        elif last_sent_exerted:
                            exerted_trackers.clear()
                            exerted_cache.clear()
                            last_sent_exerted = {}
                            self.messages.put(("skill_exerted", (stop_event, {})))
                        t_after_skills = time.perf_counter() if track_perf else 0.0

                        active_cooldown_sids = {
                            sid for sid, tr in swipe_trackers.items()
                            if tr.swipe_end is not None or skill_sample_time < tr.timer_end
                        }
                        has_active_cooldown = bool(active_cooldown_sids)
                        # A tracker can retain its swipe evidence after the displayed countdown expires.
                        shown_cooldowns = last_sent_skills[0] if last_sent_skills else {}
                        countdown_active = any(
                            state.timer_end > skill_sample_time
                            or (state.fraction > 0 and state.swipe_until > skill_sample_time)
                            or (state.dynamic_timer is not None
                                and state.dynamic_timer.remaining_at(skill_sample_time) > 0)
                            for state in shown_cooldowns.values()
                        )

                        skill_regions = layout["skill_scan_regions"]
                        rescan = getattr(self, "_skill_rescan_request", None)
                        if rescan is last_skill_rescan or (rescan is not None and rescan[0] is not stop_event):
                            rescan = None
                        new_skill_hud = resuming_hud or area_loaded or skill_tracking_changed or character_relogged
                        roster_paused = rescan is None and (
                            (in_safe_area is True and not self.settings["show_overlay_in_hideouts"])
                            or gray_skill_bar
                        )
                        if (self.settings["skills"]["auto_identify"]
                                and (skill_regions or rescan is not None)
                                and skill_roster.due(
                                    skill_sample_time, new_hud=new_skill_hud, request=rescan,
                                    cooldown_active=countdown_active, paused=roster_paused,
                                )):
                            catalog = getattr(self, "skill_catalog", None)
                            if new_skill_hud or rescan is not None:
                                roster_art_cache.clear()
                                last_sent_skill_assignments = None
                            protected_detect_ids = set()
                            slot_grids = {}
                            town_gray = False
                            if skill_regions and getattr(catalog, "bundled", None):
                                sx_r = monitor_width / REFERENCE_SIZE[0]
                                sy_r = monitor_height / REFERENCE_SIZE[1]
                                ox_r, oy_r = lower_box[:2]
                                fh_r, fw_r = cpu_frame.shape[:2]
                                if rescan is None:
                                    town_boxes = tuple(
                                        box for key in SKILL_REGION_ROWS[0] if key in skill_regions
                                        for box in (_clamp_box(scaled_box(skill_regions[key], sx_r, sy_r),
                                                               monitor_width, monitor_height),)
                                        if ox_r <= box[0] and box[2] <= ox_r + fw_r
                                        and oy_r <= box[1] and box[3] <= oy_r + fh_r
                                    )
                                    town_gray = bool(town_boxes) and _skill_row_is_gray(
                                        cpu_frame, lower_box, town_boxes
                                    )
                            if town_gray:
                                skill_roster.previous, skill_roster.attempts = {}, 0
                                ran_catalog_scan = False
                                matches = None
                            elif skill_regions and getattr(catalog, "bundled", None):
                                # Skip slots whose artwork hasn't changed since last confirmed scan,
                                # and preserve slots currently covered by an active exerted badge or cooldown swipe.
                                protected_slot_names = {}
                                if rescan is None and (last_sent_exerted or active_cooldown_sids):
                                    protected_sids = set(active_cooldown_sids)
                                    if last_sent_exerted:
                                        protected_sids.update(last_sent_exerted)
                                    for slot_cfg in self.settings["skills"]["slots"]:
                                        if slot_cfg["id"] in protected_sids:
                                            did = slot_cfg.get("detect_id") or slot_cfg.get("key", "")
                                            if did:
                                                protected_detect_ids.add(did)
                                                sname = slot_cfg.get("name", "")
                                                if sname:
                                                    protected_slot_names[did] = sname
                                known_slots = {}
                                for rkey, rbounds in skill_regions.items():
                                    rx0, ry0, rx1, ry1 = scaled_box(rbounds, sx_r, sy_r)
                                    bx0, by0, bx1, by1 = rx0 - ox_r, ry0 - oy_r, rx1 - ox_r, ry1 - oy_r
                                    if 0 <= bx0 < bx1 <= fw_r and 0 <= by0 < by1 <= fh_r and min(bx1 - bx0, by1 - by0) >= 15:
                                        grid = cv2.resize(
                                            cpu_frame[by0:by1, bx0:bx1, :3], (15, 15), interpolation=cv2.INTER_AREA
                                        ).astype(np.int16)
                                        slot_grids[rkey] = grid
                                        cached_entry = roster_art_cache.get(rkey)
                                        if cached_entry is not None:
                                            prev_grid, prev_name = cached_entry
                                            if rkey in protected_detect_ids or float(np.abs(grid - prev_grid).mean()) <= 3.0:
                                                known_slots[rkey] = prev_name
                                            elif _roster_art_is_same_skill_overlay(grid, prev_grid):
                                                known_slots[rkey] = prev_name
                                                protected_detect_ids.add(rkey)
                                        elif rkey in protected_slot_names:
                                            known_slots[rkey] = protected_slot_names[rkey]
                                    elif rkey in protected_detect_ids:
                                        if rkey in roster_art_cache:
                                            known_slots[rkey] = roster_art_cache[rkey][1]
                                        elif rkey in protected_slot_names:
                                            known_slots[rkey] = protected_slot_names[rkey]
                                ran_catalog_scan = False
                                if len(known_slots) == len(skill_regions):
                                    detected = dict(known_slots)
                                else:
                                    ran_catalog_scan = True
                                    with default_cuda_stream():
                                        fresh_matches = catalog.recognize_hud(
                                            cpu_frame, skill_regions, lower_box[:2],
                                            (monitor_width, monitor_height), known_slots, include_empty=True,
                                        )
                                    detected = {**known_slots, **fresh_matches}
                                if not is_poe2_in_foreground():
                                    skill_roster.pause_for_focus(time.monotonic())
                                    continue
                                if is_ctrl_pressed():
                                    skill_roster.pause_for_modifier(time.monotonic())
                                    matches = None
                                else:
                                    matches = skill_roster.observe(detected, time.monotonic())
                            else:
                                ran_catalog_scan = False
                                if not is_poe2_in_foreground():
                                    skill_roster.pause_for_focus(time.monotonic())
                                    continue
                                if is_ctrl_pressed():
                                    skill_roster.pause_for_modifier(time.monotonic())
                                    matches = None
                                else:
                                    matches = skill_roster.observe({}, time.monotonic())
                            if matches is not None:
                                empty = {key: skill_regions[key] for key, name in matches.items() if not name}
                                if empty:
                                    # Desktop Duplication can keep returning the same blank HUD during a focus switch.
                                    x0, y0, x1, y1 = lower_box
                                    pad = max(4, round(8 * monitor_height / REFERENCE_SIZE[1]))
                                    verify_box = _clamp_box((x0 - pad, y0 - pad, x1 + pad, y1 + pad),
                                                            monitor_width, monitor_height)
                                    frame = grab_screen_region(verify_box)
                                    checked = {}
                                    if frame is not None:
                                        with default_cuda_stream():
                                            checked = catalog.recognize_hud(
                                                frame, empty, verify_box[:2], (monitor_width, monitor_height), {},
                                                include_empty=True,
                                            )
                                    if not is_poe2_in_foreground():
                                        skill_roster.pause_for_focus(time.monotonic())
                                        continue
                                    if is_ctrl_pressed():
                                        skill_roster.pause_for_modifier(time.monotonic())
                                        matches = None
                                    else:
                                        matches = {key: name for key, name in matches.items()
                                                   if name or checked.get(key) == ""}
                            if matches is not None:
                                for rkey, rname in matches.items():
                                    if not rname:
                                        roster_art_cache.pop(rkey, None)
                                    elif rkey in slot_grids and rkey not in protected_detect_ids:
                                        roster_art_cache[rkey] = (slot_grids[rkey], rname)
                                if rescan is not None:
                                    last_skill_rescan = rescan
                                    self.messages.put(("skill_rescan", (rescan, matches)))
                                elif matches and matches != last_sent_skill_assignments:
                                    last_sent_skill_assignments = dict(matches)
                                    self.messages.put(("skill_assignments", (stop_event, matches)))
                            if ran_catalog_scan or (rescan is not None and matches is not None):
                                is_transition = rescan is not None or new_skill_hud
                                if is_transition:
                                    reclaim_memory(now_ts=now, force_vram=True, request_gc=True)
                                elif not has_active_cooldown:
                                    # Limit routine cleanup to the idle CUDA cache during gameplay.
                                    reclaim_memory(now_ts=now)
                        # Small glyph changes can fall below the pixel-difference threshold.
                        scan_images = {}
                        for i, name in enumerate(checker.strip_names):
                            failures = parse_fail_counts.get(name, 0)
                            interval = 0.15 if 0 < failures <= 2 else strip_refresh_interval
                            verified = verified_maximums.get(name)
                            if verified and 0 < now - verified[1] <= RESOURCE_MAX_CONFIRM_WINDOW:
                                interval = min(interval, RESOURCE_MAX_RECHECK_INTERVAL)
                            since_scan = now - last_strip_scan.get(name, 0.0)
                            scan_due = resuming_hud or since_scan >= interval
                            crop = checker.resource_crop(i)
                            # Re-read Life on the slow timer only when its pixels changed.
                            # An identical crop cannot produce a new number.
                            if name == "life":
                                reread, same_pixels = _repeat_life_read(
                                    crop, accepted_strips.get(name), now, scan_due=scan_due,
                                )
                                if reread:
                                    accepted_strips.pop(name, None)
                                    native_slash_hints.pop(name, None)
                                    native_read_cache.pop(name, None)
                                elif same_pixels:
                                    last_strip_scan[name] = now
                            ink, reused = _resource_scan_ink(
                                crop, accepted_strips.get(name), last_scanned_ink.get(name), now,
                                changed=strip_changed_flags[i], due=scan_due, failed=bool(failures),
                                pending=name in pending_resource_reads,
                            )
                            strip_changed_flags[i] = ink is not None
                            if ink is not None:
                                scan_images[name] = (crop, ink)
                                last_scanned_ink[name] = ink
                                last_strip_scan[name] = now
                            elif reused:
                                parse_fail_counts[name] = 0
                                pending_resource_reads.discard(name)
                                if ocr_incidents is not None and name in resource_diagnostics:
                                    diag = resource_diagnostics[name]
                                    diag["reused"] = diag.get("reused", 0) + 1

                        # 4. Read changed strips and strips due for a refresh.
                        accepted_count = 0
                        ocr_ran = False
                        changed_indices = None
                        async_acc, async_rebuilt, async_had = drain_async_ocr(cpu_frame, lower_box, now)
                        accepted_count += async_acc
                        if async_rebuilt:
                            strip_changed_flags = [False] * len(strip_changed_flags)
                        if any(strip_changed_flags):
                            ocr_ran = True
                            strip_names = checker.strip_names
                            changed_indices = []
                            for i, ch in enumerate(strip_changed_flags):
                                if ch:
                                    changed_indices.append(i)
                                else:
                                    checker_stats[i].touch(now)

                            # Try native glyph matching before invoking OCR.
                            hud_scale = layout["scale"][1]
                            native_updates = {}
                            native_corroborated = set()
                            life_verified = False
                            confirmed_changes = set()
                            for i in changed_indices:
                                name = strip_names[i]
                                crop, ink = scan_images[name]
                                if name in ("life", "corrupted blood"):
                                    digits = _read_life_digits(crop, hud_scale)
                                    if digits is not None:
                                        native_updates[name] = digits
                                        native_corroborated.add(name)
                                        verified_maximums.pop(name, None)
                                        life_verified |= name == "life"
                                        continue
                                if not np.any(ink == 2):
                                    continue
                                prev_max = self.stats[name].max
                                npair, navg, nmin, nmrg, _gbox, nhint = _read_native_resource_pair(
                                    crop, scale=hud_scale, prev_max=prev_max,
                                    hint=native_slash_hints.get(name),
                                )
                                if npair is None:
                                    continue
                                if nhint is not None:
                                    native_slash_hints[name] = nhint
                                maximum = npair[1]
                                if prev_max is None or maximum == prev_max:
                                    verified_maximums.pop(name, None)
                                    native_updates[name] = npair
                                    if (navg >= 0.72 and nmin >= 0.60 and nmrg >= 0.05
                                            and not self.stats[name].needs_digit_confirmation(npair)):
                                        native_corroborated.add(name)
                                        if (name == "life" and navg >= 0.76 and nmin >= 0.66 and nmrg >= 0.06
                                                and not _clipped_life_maximum(*npair)):
                                            life_verified = True
                                    elif (name == "life" and prev_max == maximum
                                          and self.stats[name].needs_current_confirmation(npair)
                                          and (npair[0] > maximum) != (self.stats[name].cur > maximum)):
                                        # Life can cross back before the next frame. Check the same digits now.
                                        with ocr_lock, (contextlib.nullcontext() if gpu_crnn.enabled else default_cuda_stream()):
                                            check = _recognize_isolated_resources(
                                                ocr, {name: crop}, gpu_reader=gpu_crnn,
                                            )
                                        if check.get(name) == npair:
                                            native_corroborated.add(name)
                                    continue
                                verified = verified_maximums.get(name)
                                if (verified and maximum == verified[0]
                                        and 0 < now - verified[1] <= RESOURCE_MAX_CONFIRM_WINDOW):
                                    native_updates[name] = npair
                                    confirmed_changes.add(name)
                                    verified_maximums.pop(name, None)
                                elif navg >= 0.80 and nmin >= 0.70 and nmrg >= 0.07:
                                    # Confirm immediately when restoring a recently seen small maximum
                                    # (e.g. buff/item toggling max Life 2,520 <-> 2,524), otherwise hold
                                    # for Stat.feed's 2-frame confirmation without invoking CRAFT.
                                    native_updates[name] = npair
                                    if (maximum == self.stats[name].previous_max
                                            and _small_resource_max_change(npair, prev_max)):
                                        confirmed_changes.add(name)
                                elif (navg >= 0.76 and nmin >= 0.66 and nmrg >= 0.055
                                      and _small_resource_max_change(npair, prev_max)):
                                    native_updates[name] = npair

                            native_batch = [
                                (name, pair, self.stats[name].max, name in native_corroborated)
                                for name, pair in native_updates.items()
                            ]
                            right_recal_frame = reconcile_right_stack_shift(native_batch, cpu_frame, lower_box, now)
                            if right_recal_frame is not None:
                                native_batch = [item for item in native_batch if item[0] not in right_side_names]
                            accepted_count += publish_resource_readings(
                                native_batch, confirmed_changes, scan_images, now, life_verified=life_verified,
                            )
                            if async_ocr is not None:
                                for name in native_updates:
                                    async_strip_seq[name] = async_strip_seq.get(name, 0) + 1

                            number_crops = {
                                name: crop
                                for name, (crop, ink) in scan_images.items()
                                if (async_ocr is None and name not in native_updates and name in verified_number_rows
                                    and (right_recal_frame is None or name not in right_side_names)
                                    and self.stats[name].max is not None and np.any(ink == 2))
                            }
                            geometry_cache = {}
                            with (contextlib.nullcontext() if gpu_crnn.enabled else default_cuda_stream()):
                                isolated = _recognize_isolated_resources(
                                    ocr, number_crops, gpu_reader=gpu_crnn, geometry_cache=geometry_cache
                                ) if number_crops else {}
                            # Read the same bounded digits in luminance when isolation misses
                            # strokes or a cast needs confirmation on this frame.
                            lum_targets = {
                                name: crop for name, crop in number_crops.items()
                                if name not in isolated or (
                                    isolated[name] == (0, 0) and self.stats[name].max != 0
                                ) or (
                                    isolated[name][1] == self.stats[name].max
                                    and self.stats[name].needs_current_confirmation(isolated[name])
                                )
                            }
                            with (contextlib.nullcontext() if gpu_crnn.enabled else default_cuda_stream()):
                                luminance_reads = _recognize_isolated_resources(
                                    ocr, lum_targets, projection="luminance",
                                    gpu_reader=gpu_crnn, geometry_cache=geometry_cache,
                                ) if lum_targets else {}
                            matching_views = {name for name, pair in luminance_reads.items()
                                              if pair == isolated.get(name)}
                            for name, pair in luminance_reads.items():
                                isolated.setdefault(name, pair)
                            isolated_updates = {}
                            iso_confirmed = set()
                            for name, pair in isolated.items():
                                maximum = pair[1]
                                if maximum == self.stats[name].max:
                                    verified_maximums.pop(name, None)
                                    if name in matching_views or not self.stats[name].needs_current_confirmation(pair):
                                        isolated_updates[name] = pair
                                    continue
                                if pair == (0, 0) and name in matching_views:
                                    isolated_updates[name] = pair
                                    continue
                                verified = verified_maximums.get(name)
                                if (verified and maximum == verified[0]
                                        and 0 < now - verified[1] <= RESOURCE_MAX_CONFIRM_WINDOW):
                                    # CRAFT verified the maximum on the preceding read.
                                    # Confirm it on this frame even if Life has regenerated.
                                    isolated_updates[name] = pair
                                    iso_confirmed.add(name)
                                    verified_maximums.pop(name, None)
                            bright_targets = {
                                name: crop for name, crop in number_crops.items()
                                if name not in isolated_updates
                            }
                            if bright_targets:
                                with (contextlib.nullcontext() if gpu_crnn.enabled else default_cuda_stream()):
                                    bright_reads = _recognize_isolated_resources(
                                        ocr, bright_targets, projection="bright", gpu_reader=gpu_crnn
                                    )
                                for name, bright in bright_reads.items():
                                    if bright[1] == self.stats[name].max:
                                        # A filtered read with the known maximum can go through the
                                        # usual current-value confirmation without retrying the noisy crop.
                                        isolated_updates[name] = bright
                                        isolated[name] = bright
                            # Publish validated rows before expensive fallback for other resources.
                            iso_batch = [
                                (name, pair, self.stats[name].max, name in matching_views)
                                for name, pair in isolated_updates.items()
                                if right_recal_frame is None or name not in right_side_names
                            ]
                            if right_recal_frame is None:
                                right_recal_frame = reconcile_right_stack_shift(iso_batch, cpu_frame, lower_box, now)
                                if right_recal_frame is not None:
                                    iso_batch = [item for item in iso_batch if item[0] not in right_side_names]
                            accepted_count += publish_resource_readings(
                                iso_batch, iso_confirmed, scan_images, now,
                            )
                            confirmed_changes.clear()
                            readings = []
                            remaining = []
                            async_jobs = {}
                            for i in changed_indices:
                                name = strip_names[i]
                                if (name in native_updates or name in isolated_updates
                                        or (right_recal_frame is not None and name in right_side_names)):
                                    continue
                                crop, ink = scan_images[name]
                                if np.any(ink == 2):
                                    if async_ocr is not None:
                                        if right_recal_frame is None:
                                            seq = async_strip_seq.get(name, 0) + 1
                                            async_strip_seq[name] = seq
                                            sh, sw = checker.strip_dims[i]
                                            async_jobs[name] = {
                                                "seq": seq,
                                                "name": name,
                                                "crop": crop.copy(),
                                                "ink": ink.copy(),
                                                "in_verified_rows": name in verified_number_rows,
                                                "prev_max": self.stats[name].max,
                                                "previous_max": self.stats[name].previous_max,
                                                "cur": self.stats[name].cur,
                                                "verified_max": verified_maximums.get(name),
                                                "gpu_strip": checker.gpu_strips[i, :sh, :sw, :3].clone(),
                                                "strip_dim": (sh, sw),
                                                "corridor": strip_corridors[i] if i < len(strip_corridors) else None,
                                                "submitted_at": now,
                                            }
                                    else:
                                        remaining.append(i)
                                else:
                                    # Retain the failed-read accounting without decoding a blank strip.
                                    readings.append((name, None, self.stats[name].max, False))
                            if async_jobs:
                                async_ocr.submit(async_jobs)
                            if remaining and gpu_crnn.enabled:
                                outcomes = _decode_packed_crnn_strips(
                                    checker.gpu_strips, remaining, checker.strip_dims, strip_corridors,
                                    [strip_names[i] for i in remaining],
                                    {strip_names[i]: scan_images[strip_names[i]][0] for i in remaining},
                                    self.stats, verified_number_rows, verified_maximums,
                                    isolated, now, native_read_cache, last_native_ocr_retry,
                                    last_native_decode, default_cuda_stream,
                                )
                                for name, pair, prev_max, corr, conf_chg, ver_val, clr_ver in outcomes:
                                    if clr_ver:
                                        verified_maximums.pop(name, None)
                                    if ver_val is not None:
                                        verified_maximums[name] = (ver_val, now)
                                    if conf_chg:
                                        confirmed_changes.add(name)
                                    readings.append((name, pair, prev_max, corr))
                            elif remaining:
                                for orig_i in remaining:
                                    name = strip_names[orig_i]
                                    prev_max = self.stats[name].max
                                    with default_cuda_stream():
                                        pair, confidence = _easyocr_resource_pair(ocr, scan_images[name][0], prev_max)
                                    isolated_pair = isolated.get(name)
                                    corroborated = confidence >= 0.62 and pair is not None and pair == isolated_pair
                                    if corroborated and _small_resource_max_change(pair, prev_max):
                                        confirmed_changes.add(name)
                                    if confidence < 0.48:
                                        pair = isolated_pair if isolated_pair and isolated_pair[1] == prev_max else None
                                    readings.append((name, pair, prev_max, corroborated))

                            if right_recal_frame is None:
                                right_recal_frame = reconcile_right_stack_shift(readings, cpu_frame, lower_box, now)
                            if right_recal_frame is not None:
                                readings = [item for item in readings if item[0] not in right_side_names]
                            accepted_count += publish_resource_readings(
                                readings, confirmed_changes, scan_images, now
                            )
                            if right_recal_frame is not None:
                                rebuild_checker(seed_frame=right_recal_frame)

                            maybe_recover_sides(now, skip_right=right_recal_frame is not None)
                        else:
                            if async_had and not async_rebuilt:
                                maybe_recover_sides(now)
                            if (now - last_touch_time) >= 0.45:
                                last_touch_time = now
                                for st in checker_stats:
                                    st.touch(now)

                        if resuming_hud:
                            if not layout["skills_enabled"]:
                                self.messages.put(("skills", ({}, {}, {})))
                                self.messages.put(("skill_exerted", (stop_event, {})))
                                last_sent_exerted = {}
                            self.messages.put(("game_screen", (stop_event, False)))
                            resume_pending = focus_resume_pending = False

                        publish_resource_alerts()
                        t_after_res = time.perf_counter() if track_perf else 0.0
                        if upper_frame is not None or fallback is not None or probe_capture:
                            publish_effect_scans(active_scans, upper_frame, upper_source, upper_box,
                                                 fallback_groups, fallback, now)
                        if charm_frame is not None:
                            views = charm_detector.detect(charm_frame)
                            if views != charm_views:
                                charm_views = views
                                self.messages.put(("charms", (stop_event, charm_views)))
                                if recap_recorder is not None:
                                    recap_recorder.record_charms(now, charm_views)
                        if flask_frame is not None:
                            views = flask_detector.detect(flask_frame)
                            if views != flask_views or flask_alerts:
                                flask_views = views
                                self.messages.put(("flasks", (stop_event, flask_views)))
                                if recap_recorder is not None:
                                    recap_recorder.record_flasks(now, flask_views)
                        if recap_recorder is not None and recap_store is not None:
                            near = recap_recorder.check_near_death(now, in_safe_area=in_safe_area)
                            if near is not None:
                                n_entry, n_frames, n_np = near
                                n_entry["area_name"] = getattr(area_log, "current_area_name", "")
                                n_entry["area_id"] = getattr(area_log, "current_area_id", "")
                                n_entry["area_level"] = getattr(area_log, "current_area_level", None)
                                if getattr(area_log, "area_entered_at", None) is not None:
                                    n_entry["zone_seconds"] = round(max(0.0, now - area_log.area_entered_at), 1)
                                saved_near = recap_store.save_recap(n_entry, n_frames, n_np)
                                self.messages.put(("death_recap_saved", (stop_event, saved_near["id"], saved_near)))

                        if track_perf:
                            t_end = time.perf_counter()
                            wall_ms = (t_end - cycle_t0) * 1000.0
                            gpu_ms = take_thread_gpu_ms()
                            perf_mon.record_worker_cycle(
                                max(0.0, wall_ms - gpu_ms),
                                gpu_ms,
                                stages={
                                    "capture_ms": (t_after_cap - cycle_t0) * 1000.0,
                                    "checker_ms": (t_after_chk - t_after_cap) * 1000.0,
                                    "skills_ms": (t_after_skills - t_after_chk) * 1000.0,
                                    "resources_ms": (t_after_res - t_after_skills) * 1000.0,
                                    "effects_ms": (t_end - t_after_res) * 1000.0,
                                },
                            )

                        if (now - last_diag_time) >= 0.45:
                            last_diag_time = now
                            if checker.graph is not None:
                                graph_tag = "HIP-Graph" if use_rocm else "CUDA-Graph"
                            elif use_rocm:
                                graph_tag = "ROCm"
                            elif use_gpu:
                                graph_tag = "CUDA"
                            elif dml_active:
                                graph_tag = "DirectML"
                            else:
                                graph_tag = "CPU"
                            if ocr_ran and changed_indices is not None:
                                diagnostic = f"{backend_name} · {graph_tag} + {ocr_mode}: {accepted_count}/{len(changed_indices)} updated"
                            else:
                                diagnostic = f"{backend_name} · {graph_tag} idle (0 ms OCR)"
                            if diagnostic != last_diagnostic:
                                self.messages.put(("diagnostic", ("Reading the game screen.", diagnostic)))
                                last_diagnostic = diagnostic

                        if not ocr_ran and not has_active_cooldown:
                            if use_gpu and (now - last_vram_check) >= _VRAM_CHECK_INTERVAL:
                                reclaim_memory(now_ts=now)
                            if (now - last_periodic_gc) >= _PERIODIC_GC_INTERVAL:
                                # Periodic live-gameplay GC collects cycles without evicting hot
                                # Tkinter/Python working-set pages (trimming is reserved for transitions).
                                reclaim_memory(now_ts=now, request_gc=True)

                        delay = max(0.0, cached_poll_delay - (time.monotonic() - started))
                        if camera is None:
                            delay = max(delay, 0.004)
                        wait_for_next_hud(delay)
        except Exception as error:
            if incidents is not None:
                incidents.record("capture_backend_failed", exception=type(error).__name__)
            if perf_mon is not None:
                perf_mon.record_event("error", "Capture worker failed", **exception_details(*sys.exc_info()))
            self.messages.put(("status", "error"))
            hint = ""
            text = "Couldn’t read the game screen. Overlay stopped."
            if sys.platform != "win32" and os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
                hint = " (Wayland restricts global capture; run under an X11 session or XWayland.)"
                text = "Couldn’t read the game screen in this desktop session."
            self.messages.put(("log", (text, f"Capture error: {error}{hint}")))
        finally:
            if perf_mon is not None:
                perf_mon.reset_live_fps()
                perf_mon.set_active_backend("Idle", cuda_index=None, dml_index=None)
            if prev_gc_threshold is not None:
                try:
                    gc.set_threshold(*prev_gc_threshold)
                except Exception:
                    pass
            if async_ocr is not None:
                try:
                    async_ocr.close()
                except Exception:
                    pass
                async_ocr = None
            if recap_recorder is not None:
                try:
                    recap_recorder.close()
                except Exception:
                    pass
                recap_recorder = None
            if checker is not None:
                checker.release(cuda_stream)
                checker = None
            if gpu_crnn is not None:
                gpu_crnn.release(cuda_stream)
                gpu_crnn = None
            if dml_backend is not None:
                dml_backend.release()
                dml_backend = None
            catalog_obj = getattr(self, "skill_catalog", None)
            if catalog_obj is not None and hasattr(catalog_obj, "release_gpu"):
                catalog_obj.release_gpu()
            effect_scans.clear()
            charm_detector = None
            flask_detector = None
            game_screens = None
            probe_ocr = None
            cpu_frame = upper_frame = full_frame = init_frame = fallback = None
            ocr = None
            if prev_stream is not None:
                try:
                    _torch.cuda.set_stream(prev_stream)
                except Exception:
                    pass
            cuda_stream = None
            prev_stream = None
            if multi_roi is not None:
                try:
                    multi_roi.release()
                except Exception:
                    pass
                multi_roi = None
            if camera is not None:
                try:
                    del camera
                except Exception:
                    pass
                camera = None
            if can_collect_here():
                gc.collect()
            else:
                self.messages.put(("gc_collect", (bool(use_gpu), True)))
            if use_gpu:
                try:
                    _torch.cuda.synchronize(device)
                    _torch.cuda.empty_cache()
                except Exception:
                    pass
            if timer_period_set:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
            trim_process_working_set()
