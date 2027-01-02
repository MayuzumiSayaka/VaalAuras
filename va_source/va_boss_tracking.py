"""Top-center Boss HP Culling Strike & Boss Debuff/Ailment uptime tracking."""

from dataclasses import dataclass
import math
import re

import cv2
import numpy as np

from va_debuff_detection import DebuffDetector, _art_signature, _normalize_artwork
from va_debuff_rules import CATEGORY_NAMES


BOSS_SCAN_INTERVAL = 0.10
BOSS_CULL_THRESHOLD_RANGE = (5, 50)
BOSS_DROP_COOLDOWN_RANGE = (0.0, 30.0)
BOSS_ICON_SIZE_RANGE = (20, 64)

_CURSES_AND_EXPOSURE = tuple(sorted(CATEGORY_NAMES["Curses"] | CATEGORY_NAMES["Exposure"], key=str.casefold))
_AILMENTS_AND_BREAKS = (
    "Armour Break",
    "Bleeding",
    "Chilled",
    "Critical Weakness",
    "Electrified",
    "Frozen",
    "Fully Broken Armour",
    "Ignited",
    "Impaled",
    "Pinned",
    "Poisoned",
    "Shocked",
    "Withered",
)

DEFAULT_BOSS_DEBUFF_WATCH = tuple(sorted(set(_CURSES_AND_EXPOSURE) | set(_AILMENTS_AND_BREAKS), key=str.casefold))

BOSS_DEBUFF_PRESETS = {
    "Curses & Exposure": _CURSES_AND_EXPOSURE,
    "Ailments & Breaks": _AILMENTS_AND_BREAKS,
    "Defaults": DEFAULT_BOSS_DEBUFF_WATCH,
}

DEFAULT_BOSS_TRACKING = {
    "enabled": False,
    "cull_enabled": True,
    "cull_threshold": 10,
    "cull_glow": True,
    "cull_glow_color": "#ff3b3b",
    "cull_sound": True,
    "cull_sound_preset": "Alarm.ogg",
    "debuffs_enabled": True,
    "debuff_drop_sound": True,
    "debuff_drop_preset": "Chime.ogg",
    "debuff_drop_cooldown": 2.0,
    "debuff_show_overlay": True,
    "debuff_icon_size": 32,
    "watched_debuffs": list(DEFAULT_BOSS_DEBUFF_WATCH),
}

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HUD_HEIGHT = 1080.0


def normalize_boss_tracking(raw) -> dict:
    """Validate and normalize persisted boss_tracking settings."""
    cfg = {**DEFAULT_BOSS_TRACKING, "watched_debuffs": list(DEFAULT_BOSS_DEBUFF_WATCH)}
    if not isinstance(raw, dict):
        return cfg
    for flag in (
        "enabled", "cull_enabled", "cull_glow", "cull_sound",
        "debuffs_enabled", "debuff_drop_sound", "debuff_show_overlay",
    ):
        if isinstance(raw.get(flag), bool):
            cfg[flag] = raw[flag]
    for field, (low, high) in (
        ("cull_threshold", BOSS_CULL_THRESHOLD_RANGE),
        ("debuff_icon_size", BOSS_ICON_SIZE_RANGE),
    ):
        if field in raw:
            try:
                cfg[field] = max(low, min(high, int(raw[field])))
            except (TypeError, ValueError, OverflowError):
                pass
    if "debuff_drop_cooldown" in raw:
        try:
            val = float(raw["debuff_drop_cooldown"])
            if math.isfinite(val):
                lo, hi = BOSS_DROP_COOLDOWN_RANGE
                cfg["debuff_drop_cooldown"] = round(max(lo, min(hi, val)), 1)
        except (TypeError, ValueError, OverflowError):
            pass
    color = raw.get("cull_glow_color")
    if isinstance(color, str) and _HEX_COLOR_RE.match(color):
        cfg["cull_glow_color"] = color.lower()
    for preset_key in ("cull_sound_preset", "debuff_drop_preset"):
        val = raw.get(preset_key)
        if isinstance(val, str) and val.lower().endswith(".ogg") and "/" not in val and "\\" not in val and "\0" not in val:
            cfg[preset_key] = val
    if "watched_debuffs" in raw and isinstance(raw["watched_debuffs"], (list, tuple, set)):
        cleaned = []
        seen = set()
        for item in raw["watched_debuffs"]:
            if isinstance(item, str):
                name = item.strip()
                if name and name not in seen:
                    seen.add(name)
                    cleaned.append(name)
        cfg["watched_debuffs"] = sorted(cleaned, key=str.casefold)
    return cfg


def boss_frame_capture_box(monitor_width: int, monitor_height: int) -> tuple[int, int, int, int]:
    """Return top-center (x0, y0, x1, y1) ROI covering PoE2's boss HP bar and debuff row."""
    scale = monitor_height / _HUD_HEIGHT
    cx = monitor_width / 2.0
    x0 = max(0, round(cx - 420.0 * scale))
    x1 = min(monitor_width, round(cx + 420.0 * scale))
    y0 = max(0, round(8.0 * scale))
    y1 = min(monitor_height, round(175.0 * scale))
    return (x0, y0, max(x0 + 1, x1), max(y0 + 1, y1))


@dataclass(frozen=True)
class BossDebuffObs:
    name: str
    icon_path: str
    center_x: float = 0.0
    score: float = 1.0


@dataclass(frozen=True)
class BossObservation:
    boss_present: bool
    hp_pct: float | None = None
    debuffs: tuple[BossDebuffObs, ...] = ()
    bar_rect: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class BossEvent:
    boss_present: bool
    hp_pct: float | None
    in_cull_range: bool
    cull_triggered: bool
    active_debuffs: tuple[tuple[str, str], ...]
    dropped_debuffs: tuple[str, ...]
    gained_debuffs: tuple[str, ...]


class BossFrameDetector:
    """Locate PoE2's top-center boss HP bar (fill %) and match status icons beneath it."""

    def __init__(self, icons_dir=None, list_path=None):
        self._icons: tuple[tuple[str, str], ...] = ()
        self._features = None
        self._features_t = None
        self._colors = None
        self._last_bar_rect = None
        if icons_dir and list_path:
            self._load_catalog(icons_dir, list_path)

    def _load_catalog(self, icons_dir, list_path):
        entries, _aliases = DebuffDetector.load_icons(icons_dir, list_path)
        self._icons = tuple((name, path) for name, path, _ in entries)
        signatures = [sig for _, _, sig in entries]
        if signatures:
            self._features, self._colors = _normalize_artwork(signatures)
            self._features_t = np.ascontiguousarray(self._features.T)

    @staticmethod
    def _crimson_and_track_masks(bgr: np.ndarray):
        """Classify live crimson boss HP fill pixels and dark/pending-damage HP track pixels."""
        b = bgr[:, :, 0].astype(np.int16)
        g = bgr[:, :, 1].astype(np.int16)
        r = bgr[:, :, 2].astype(np.int16)
        max_gb = np.maximum(g, b)
        # Live ruby HP fill has strong red dominance AND non-zero G/B midtone body,
        # cleanly separating real HP from the dark smoky red recent-damage ghost tail (G<=4, B<=6).
        crimson = (r >= 55) & ((r - max_gb) >= 24) & (r * 10 >= max_gb * 14) & ((g >= 7) | (b >= 8))
        max_rgb = np.maximum(r, max_gb)
        ghost_red = (r >= 14) & (max_gb <= 14) & ((r - max_gb) >= 8)
        dark_track = ((max_rgb <= 54) & (np.abs(r - g) <= 22) & (np.abs(g - b) <= 22)) | ghost_red
        return crimson, dark_track

    def detect_bar(self, frame: np.ndarray, scale: float):
        """Detect centered boss HP bar and return (present, hp_pct, (x0, y0, x1, y1))."""
        if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or not frame.size:
            return False, None, None
        h, w = frame.shape[:2]
        if w < 120 or h < 36:
            return False, None, None

        # Search upper portion of the capture box where PoE2's boss HP bar sits (~24..48px at 1080p).
        search_y0 = max(2, int(round(4.0 * scale)))
        search_y1 = min(h - 4, int(round(h * 0.56)))
        if search_y1 - search_y0 < 8:
            return False, None, None
        band = frame[search_y0:search_y1, :, :3]
        crimson, dark_track = self._crimson_and_track_masks(band)
        # Warm peach/white boss name text ("VARLOCH, THE ASHEN LORD", "LORD OF THE PIT") sits centered
        # inside the bar over the middle rows; bridge it without touching outer gold frame borders.
        bb, bg, br = band[:, :, 0].astype(np.int16), band[:, :, 1].astype(np.int16), band[:, :, 2].astype(np.int16)
        name_text = (br >= 55) & (bg >= 30) & (br >= bg) & (bg >= bb) & (((br - bb) >= 12) | (bb >= 120))
        bar_mask = crimson | dark_track
        row_mask = bar_mask.copy()
        mid_x0 = int(round(w * 0.22))
        mid_x1 = int(round(w * 0.78))
        row_mask[:, mid_x0:mid_x1] |= name_text[:, mid_x0:mid_x1]

        min_w = max(120, int(round(200.0 * scale)))
        max_w = min(w - 4, int(round(780.0 * scale)))
        edge_margin = max(4, int(round(10.0 * scale)))
        cx = w / 2.0
        center_tol = max(18.0, 36.0 * scale)
        bridge_gap = max(4, int(round(6.0 * scale)))
        min_chain_part = max(24, int(round(32.0 * scale)))
        dual_gap_max = max(16, int(round(28.0 * scale)))
        dual_half_min = max(100, int(round(130.0 * scale)))

        # Find contiguous vertical row band whose rows contain a centered bar span.
        row_spans = []
        row_dual_gaps = []
        for ry in range(row_mask.shape[0]):
            row = row_mask[ry]
            if int(row.sum()) < min_w:
                row_spans.append(None)
                row_dual_gaps.append(None)
                continue
            padded = np.concatenate(([0], row.astype(np.uint8), [0]))
            diff = np.diff(padded)
            starts = np.flatnonzero(diff == 1)
            ends = np.flatnonzero(diff == -1)
            # Keep tight 1px gap tolerance here so the 2px+ ornate frame cleanly separates
            # the dark bar interior from dark dungeon backgrounds touching x=0 or x=w.
            merged = []
            for s, e in zip(starts, ends):
                if merged and s - merged[-1][1] <= 1:
                    merged[-1] = (merged[-1][0], int(e))
                else:
                    merged.append((int(s), int(e)))
            # Keep only substantial interior spans (ignores crop-edge background and <=20px ornate endcaps).
            interior = [
                (s, e) for s, e in merged
                if s >= edge_margin and e <= w - edge_margin and (e - s) >= min_chain_part
            ]
            # Bridge narrow <=6px internal dividers (live HP-edge flash / phase notches) between interior spans.
            chained = []
            for s, e in interior:
                if chained and s - chained[-1][1] <= bridge_gap:
                    chained[-1] = (chained[-1][0], e)
                else:
                    chained.append((s, e))
            best = None
            dual_gap = None
            for s, e in chained:
                span_w = e - s
                if min_w <= span_w <= max_w and abs((s + e) * 0.5 - cx) <= center_tol:
                    red_px = int(crimson[ry, s:e].sum())
                    if red_px >= max(3, int(round(3 * scale))) or self._last_bar_rect is not None:
                        if best is None or span_w > (best[1] - best[0]):
                            best = (s, e)
            # Dual-boss split bar: two wide interior spans straddling screen center across the ornate divider.
            if best is None and len(chained) >= 2:
                for i in range(len(chained) - 1):
                    s1, e1 = chained[i]
                    s2, e2 = chained[i + 1]
                    gap_w = s2 - e1
                    comb_w = e2 - s1
                    if ((e1 - s1) >= dual_half_min and (e2 - s2) >= dual_half_min
                            and 0 < gap_w <= dual_gap_max
                            and s1 < cx < e2 and abs((e1 + s2) * 0.5 - cx) <= center_tol
                            and min_w <= comb_w <= max_w and abs((s1 + e2) * 0.5 - cx) <= center_tol):
                        red_px = int(crimson[ry, s1:e1].sum()) + int(crimson[ry, s2:e2].sum())
                        if red_px >= max(6, int(round(6 * scale))) or self._last_bar_rect is not None:
                            if best is None or comb_w > (best[1] - best[0]):
                                best = (s1, e2)
                                dual_gap = (e1, s2)
            # Also check pure crimson span directly (100% HP boss bar where left/right border is subtle).
            if best is None and int(crimson[ry].sum()) >= min_w:
                cpad = np.concatenate(([0], crimson[ry].astype(np.uint8), [0]))
                cdiff = np.diff(cpad)
                for s, e in zip(np.flatnonzero(cdiff == 1), np.flatnonzero(cdiff == -1)):
                    span_w = int(e - s)
                    if (s >= edge_margin and e <= w - edge_margin
                            and min_w <= span_w <= max_w and abs((s + e) * 0.5 - cx) <= center_tol):
                        if best is None or span_w > (best[1] - best[0]):
                            best = (int(s), int(e))
            row_spans.append(best)
            row_dual_gaps.append(dual_gap)

        min_h = max(6, int(round(7.0 * scale)))
        max_h = max(min_h + 4, int(round(38.0 * scale)))
        best_group = None
        ry = 0
        while ry < len(row_spans):
            if row_spans[ry] is None:
                ry += 1
                continue
            start = ry
            while ry < len(row_spans) and row_spans[ry] is not None:
                ry += 1
            gh = ry - start
            if min_h <= gh <= max_h:
                lefts = [row_spans[i][0] for i in range(start, ry)]
                rights = [row_spans[i][1] for i in range(start, ry)]
                x0 = int(np.median(lefts))
                x1 = int(np.median(rights))
                span_w = x1 - x0
                if x0 >= edge_margin and x1 <= w - edge_margin and min_w <= span_w <= max_w:
                    sub_c = crimson[start:ry, x0:x1]
                    sub_t = dark_track[start:ry, x0:x1]
                    sub_m = row_mask[start:ry, x0:x1]
                    coverage = float(sub_m.mean())
                    base_cov = float((sub_c | sub_t).mean())
                    red_frac = float(sub_c.mean())
                    if coverage >= 0.70 and base_cov >= 0.58 and (red_frac >= 0.006 or self._last_bar_rect is not None):
                        gaps = [row_dual_gaps[i] for i in range(start, ry) if row_dual_gaps[i] is not None]
                        d_gap = (
                            (int(np.median([g[0] for g in gaps])), int(np.median([g[1] for g in gaps])))
                            if len(gaps) >= max(2, gh // 3) else None
                        )
                        score = span_w * coverage + red_frac * 200.0
                        if best_group is None or score > best_group[0]:
                            best_group = (score, x0, search_y0 + start, x1, search_y0 + ry, d_gap)

        if best_group is None:
            return False, None, None

        _, bx0, by0, bx1, by1, dual_gap = best_group
        bar_h = by1 - by0
        inner_top = by0 + max(1, bar_h // 6)  # avoids thin cyan ES top overlay
        inner_bot = max(inner_top + 1, by1 - 1)
        inner_bgr = frame[inner_top:inner_bot, bx0:bx1, :3]
        inner_crimson, inner_dark = self._crimson_and_track_masks(inner_bgr)
        ib, ig, ir = inner_bgr[:, :, 0].astype(np.int16), inner_bgr[:, :, 1].astype(np.int16), inner_bgr[:, :, 2].astype(np.int16)
        inner_text = (ir >= 55) & (ig >= 30) & (ir >= ig) & (ig >= ib) & (((ir - ib) >= 12) | (ib >= 120))
        if float((inner_crimson | inner_dark | inner_text).mean()) < 0.68:
            return False, None, None
        # Require either visible crimson fill OR clear frame border brightness above/below dark track.
        has_red = float(inner_crimson.mean()) >= 0.005
        if not has_red:
            above = frame[max(0, by0 - 3):by0, bx0:bx1, :3]
            below = frame[by1:min(h, by1 + 3), bx0:bx1, :3]
            edge_luma = max(
                float(above.mean()) if above.size else 0.0,
                float(below.mean()) if below.size else 0.0,
            )
            if edge_luma < 38.0:
                return False, None, None

        def _measure_span_hp(sub_crim: np.ndarray) -> float:
            span = max(1, sub_crim.shape[1])
            ih = sub_crim.shape[0]
            if ih >= 6:
                top_slice = sub_crim[:max(2, ih // 3)]
                bot_slice = sub_crim[ih - max(2, ih // 4):]
                col_red = (top_slice.mean(axis=0) >= 0.45) | (bot_slice.mean(axis=0) >= 0.45)
            else:
                col_red = sub_crim.mean(axis=0) >= 0.35
            if span >= 5:
                kernel = np.ones(3, dtype=np.int16)
                smooth = np.convolve(col_red.astype(np.int16), kernel, mode="same") >= 2
            else:
                smooth = col_red
            fill_end = 0
            gap = 0
            max_gap = max(4, int(round(6 * scale)))
            for idx, is_red in enumerate(smooth):
                if is_red:
                    fill_end = idx + 1
                    gap = 0
                else:
                    gap += 1
                    if gap > max_gap and fill_end > 0:
                        break
                    if idx > max(12, int(round(14 * scale))) and fill_end == 0:
                        break
            return round(max(0.0, min(100.0, (fill_end / span) * 100.0)), 1)

        # Detect dual-boss split bar: a single bar fills monotonically left-to-right, whereas a dual-boss
        # frame has an ornate center divider near cx followed by a second boss's crimson fill restarting.
        if dual_gap is None and (bx1 - bx0) >= int(round(480.0 * scale)):
            span_tot = bx1 - bx0
            mid_c = int(round(span_tot * 0.5))
            win_half = max(14, int(round(28.0 * scale)))
            m0 = max(0, mid_c - win_half)
            m1 = min(span_tot, mid_c + win_half)
            col_crim_all = inner_crimson.mean(axis=0)
            # Check if a real second boss bar restarts right of center (sustained crimson fill, not a 1px sparkle).
            mid_low = col_crim_all[m0:m1] < 0.20
            right_probe = col_crim_all[mid_c + int(round(8.0 * scale)):min(span_tot, mid_c + int(round(68.0 * scale)))]
            if (int(mid_low.sum()) >= max(8, int(round(10.0 * scale)))
                    and right_probe.size >= 16 and float((right_probe >= 0.55).mean()) >= 0.45):
                # Find the exact column where the right boss's crimson fill starts right of the center gap.
                r_starts = np.flatnonzero(col_crim_all[m0:min(span_tot, mid_c + int(round(48.0 * scale)))] >= 0.50)
                if r_starts.size:
                    # Take the first strong crimson column after a non-crimson divider run.
                    d1 = None
                    for off in r_starts:
                        cand = m0 + int(off)
                        if cand >= mid_c - int(round(6.0 * scale)):
                            pre = col_crim_all[max(0, cand - int(round(16.0 * scale))):cand]
                            if pre.size >= 6 and float((pre < 0.25).mean()) >= 0.75:
                                d1 = cand
                                break
                    if d1 is not None:
                        d0 = max(dual_half_min, d1 - int(round(20.0 * scale)))
                        if d0 >= dual_half_min and (span_tot - d1) >= dual_half_min:
                            dual_gap = (bx0 + d0, bx0 + d1)

        if dual_gap is not None and bx0 < dual_gap[0] < dual_gap[1] < bx1:
            l_hp = _measure_span_hp(inner_crimson[:, :dual_gap[0] - bx0])
            r_hp = _measure_span_hp(inner_crimson[:, dual_gap[1] - bx0:])
            # Report the lowest live boss HP so Culling Strike alerts as soon as either boss enters cull range.
            live_hps = [v for v in (l_hp, r_hp) if v > 0.0]
            hp_pct = min(live_hps) if live_hps else 0.0
        else:
            hp_pct = _measure_span_hp(inner_crimson)
        bar_rect = (bx0, by0, bx1, by1)
        self._last_bar_rect = bar_rect
        return True, hp_pct, bar_rect

    def detect_debuffs(self, frame: np.ndarray, bar_rect, scale: float, *, watched=None) -> tuple[BossDebuffObs, ...]:
        """Match status/ailment icons directly below the boss HP bar against the debuff catalog."""
        if (self._features_t is None or frame is None or bar_rect is None
                or frame.ndim != 3 or frame.shape[2] < 3):
            return ()
        h, w = frame.shape[:2]
        bx0, by0, bx1, by1 = bar_rect
        strip_y0 = min(h - 1, by1 + max(1, int(round(2.0 * scale))))
        # Real PoE2 boss debuff icons sit ~60..66px below the top of the HP bar (below stun bar + filigree)
        # and ~34..40px tall, so anchor strip_y1 off max(by1, by0 + 24) to stay immune to partial by1 cuts.
        bar_bot_est = max(by1, by0 + int(round(24.0 * scale)))
        strip_y1 = min(h, bar_bot_est + max(48, int(round(92.0 * scale))))
        strip_x0 = max(0, bx0 - int(round(24.0 * scale)))
        strip_x1 = min(w, bx1 + int(round(24.0 * scale)))
        if strip_y1 - strip_y0 < 16 or strip_x1 - strip_x0 < 20:
            return ()

        strip_rgb = cv2.cvtColor(frame[strip_y0:strip_y1, strip_x0:strip_x1, :3], cv2.COLOR_BGR2RGB)
        sh, sw = strip_rgb.shape[:2]
        # Candidate icon box sizes under PoE2 boss HP bar (~32..36px at 1080p).
        icon_sizes = tuple(dict.fromkeys(
            max(16, int(round(sz * scale))) for sz in (32.0, 34.0, 36.0)
            if int(round(sz * scale)) <= sh and int(round(sz * scale)) <= sw
        ))
        if not icon_sizes:
            return ()

        gray = cv2.cvtColor(strip_rgb, cv2.COLOR_RGB2GRAY)
        gx = np.abs(cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3))
        gy = np.abs(cv2.Sobel(gray, cv2.CV_16S, 0, 1, ksize=3))
        edge_map = gx + gy

        # Cover both near-bar synthetic rows (by1 + 8) and PoE2's fixed boss debuff row (~82px into
        # boss_frame_capture_box at 1080p, immune to by0/by1 jitter from boss name text or filigree).
        poe2_fixed_y = max(0, int(round(82.0 * scale)) - strip_y0)

        watched_set = set(watched) if watched is not None else None
        if watched_set is not None and not watched_set:
            return ()
        n_icons = len(self._icons)
        watched_cols = (
            np.array([i for i, (name, _) in enumerate(self._icons) if name in watched_set], dtype=np.intp)
            if watched_set is not None else None
        )
        if watched_cols is not None and watched_cols.size == 0:
            return ()

        # Stage 1: single mid-size coarse scan (~4px stride) with color check + X-NMS to find candidate slots.
        coarse_size = icon_sizes[len(icon_sizes) // 2]
        coarse_y_candidates = tuple(dict.fromkeys(
            max(0, y_val) for y_val in (
                int(round(6.0 * scale)),
                poe2_fixed_y - int(round(4.0 * scale)),
                poe2_fixed_y,
            )
        ))
        coarse_samples = []
        coarse_boxes = []
        max_cy = sh - coarse_size
        c_stride = max(3, coarse_size // 8)
        c_ys = tuple(dict.fromkeys(min(max_cy, y) for y in coarse_y_candidates if y <= max_cy))
        for y in c_ys:
            row_edges = edge_map[y:y + coarse_size].mean(axis=0)
            active_cols = row_edges >= 18.0
            if not active_cols.any():
                continue
            x = 0
            while x + coarse_size <= sw:
                if active_cols[x:x + coarse_size].mean() >= 0.35:
                    coarse_samples.append(_art_signature(strip_rgb, (x, y, x + coarse_size, y + coarse_size)))
                    coarse_boxes.append((x, y, coarse_size))
                x += c_stride

        if not coarse_samples:
            return ()

        c_features, c_colors = _normalize_artwork(coarse_samples)
        c_scores = c_features @ (
            self._features_t[:, watched_cols] if watched_cols is not None else self._features_t[:, :n_icons]
        )
        c_best_local = np.argmax(c_scores, axis=1)
        c_best = c_scores[np.arange(len(coarse_samples)), c_best_local]
        raw_seeds = []
        for idx in np.flatnonzero(c_best >= 0.56):
            i = int(idx)
            icon_idx = int(watched_cols[c_best_local[i]]) if watched_cols is not None else int(c_best_local[i])
            if float(np.linalg.norm(c_colors[i] - self._colors[icon_idx])) > 0.36:
                continue
            sx, sy, ssz = coarse_boxes[i]
            raw_seeds.append((float(c_best[i]), sx + ssz * 0.5, sy + ssz * 0.5))
        if not raw_seeds:
            return ()

        # Collapse adjacent coarse hits into one refinement seed per icon slot.
        raw_seeds.sort(key=lambda item: item[0], reverse=True)
        seeds = []
        nms_x = max(10.0, coarse_size * 0.45)
        for score, cx_seed, cy_seed in raw_seeds:
            if any(abs(cx_seed - ocx) < nms_x and abs(cy_seed - ocy) < 12.0 for _, ocx, ocy in seeds):
                continue
            seeds.append((score, cx_seed, cy_seed))

        # Stage 2: refine only surviving slot seeds across all icon sizes at 2px step.
        samples = []
        meta = []
        seen_boxes = set()
        refine_r = max(4, int(round(4.0 * scale)))
        for _, cx_seed, cy_seed in seeds:
            for size in icon_sizes:
                max_x = sw - size
                max_y = sh - size
                if max_x < 0 or max_y < 0:
                    continue
                x_center = int(round(cx_seed - size * 0.5))
                y_center = int(round(cy_seed - size * 0.5))
                x0 = max(0, x_center - refine_r)
                x1 = min(max_x, x_center + refine_r)
                y0 = max(0, y_center - 2)
                y1 = min(max_y, y_center + 2)
                for y in range(y0, y1 + 1, 2):
                    for x in range(x0, x1 + 1, 2):
                        key = (x, y, size)
                        if key in seen_boxes:
                            continue
                        seen_boxes.add(key)
                        samples.append(_art_signature(strip_rgb, (x, y, x + size, y + size)))
                        meta.append((x + size * 0.5, size))

        if not samples:
            return ()

        features, colors = _normalize_artwork(samples)
        scores = features @ self._features_t
        if scores.shape[1] > n_icons:
            scores = scores[:, :n_icons]
        best_idx = np.argmax(scores, axis=1)
        best_scores = scores[np.arange(len(samples)), best_idx]

        raw_hits = []
        for i, score in enumerate(best_scores):
            if score < 0.78:
                continue
            idx = int(best_idx[i])
            name, path = self._icons[idx]
            if watched_set is not None and name not in watched_set:
                continue
            # Verify mean RGB color agreement to eliminate false shape-only matches.
            color_dist = float(np.linalg.norm(colors[i] - self._colors[idx]))
            if color_dist > 0.32:
                continue
            # Ensure a clear margin over the runner-up template.
            row_scores = scores[i]
            if n_icons > 1:
                top2 = np.partition(row_scores, -2)[-2:]
                if float(top2[1] - top2[0]) < 0.06 and score < 0.88:
                    continue
            cx_pos, sz = meta[i]
            raw_hits.append((float(score), strip_x0 + cx_pos, sz, name, path))

        if not raw_hits:
            return ()

        # Non-maximum suppression along X so each boss icon slot emits once.
        raw_hits.sort(key=lambda item: item[0], reverse=True)
        accepted = []
        for score, cx_pos, sz, name, path in raw_hits:
            if any(abs(cx_pos - ox) < max(sz, osz) * 0.65 for _, ox, osz, _, _ in accepted):
                continue
            accepted.append((score, cx_pos, sz, name, path))

        # Order left-to-right and deduplicate by name (keeping strongest score).
        accepted.sort(key=lambda item: item[1])
        dedup = {}
        order = []
        for score, cx_pos, _sz, name, path in accepted:
            if name not in dedup or score > dedup[name].score:
                if name not in dedup:
                    order.append(name)
                dedup[name] = BossDebuffObs(name=name, icon_path=path, center_x=cx_pos, score=score)
        return tuple(dedup[name] for name in order)

    def scan(self, frame: np.ndarray, monitor_width: int, monitor_height: int, *,
             detect_debuffs: bool = True, watched=None) -> BossObservation:
        scale = monitor_height / _HUD_HEIGHT
        if scale <= 0:
            return BossObservation(False)
        present, hp_pct, bar_rect = self.detect_bar(frame, scale)
        if not present:
            self._last_bar_rect = None
            return BossObservation(False)
        debuffs = (
            self.detect_debuffs(frame, bar_rect, scale, watched=watched)
            if detect_debuffs else ()
        )
        return BossObservation(True, hp_pct, debuffs, bar_rect)


class BossTracker:
    """Temporal state machine for boss Culling Strike range & debuff drop-off reminders."""

    def __init__(self, *, confirm_seconds: float = 0.20, drop_grace_seconds: float = 0.35,
                 boss_absence_grace: float = 0.90, cull_rearm_absence: float = 3.0):
        self._confirm_seconds = confirm_seconds
        self._drop_grace_seconds = drop_grace_seconds
        self._boss_absence_grace = boss_absence_grace
        self._cull_rearm_absence = cull_rearm_absence
        self.clear()

    def clear(self):
        self._boss_present = False
        self._present_streak = 0
        self._last_boss_seen = -math.inf
        self._hp_pct = None
        self._cull_streak = 0
        self._cull_fired = False
        self._debuffs = {}  # name -> {"icon_path": str, "first_seen": float, "last_seen": float, "confirmed": bool}
        self._last_drop_alert = {}

    def update(self, obs: BossObservation, cfg: dict, now: float) -> BossEvent:
        if not cfg.get("enabled", False):
            self.clear()
            return BossEvent(False, None, False, False, (), (), ())

        if obs.boss_present:
            gap_since_last = now - self._last_boss_seen
            if self._last_boss_seen > -math.inf and gap_since_last >= self._cull_rearm_absence:
                self._cull_fired = False
                self._cull_streak = 0
                self._debuffs.clear()
            self._present_streak += 1
            self._last_boss_seen = now
            if self._present_streak >= 2:
                self._boss_present = True
            if obs.hp_pct is not None:
                self._hp_pct = obs.hp_pct
                threshold = float(cfg.get("cull_threshold", 10))
                if not self._boss_present and cfg.get("cull_enabled", True) and 0.5 <= obs.hp_pct <= threshold:
                    self._cull_streak = 1
        else:
            self._present_streak = 0
            absence = now - self._last_boss_seen
            if absence >= self._boss_absence_grace:
                # Boss died or disengaged - reset active debuffs silently (no drop-off spam).
                self._boss_present = False
                self._hp_pct = None
                self._cull_streak = 0
                self._debuffs.clear()
            if absence >= self._cull_rearm_absence:
                self._cull_fired = False

        if not self._boss_present:
            return BossEvent(False, None, False, False, (), (), ())

        # 1. Culling Strike Range evaluation
        cull_triggered = False
        in_cull = False
        threshold = float(cfg.get("cull_threshold", 10))
        if cfg.get("cull_enabled", True) and self._hp_pct is not None:
            if 0.5 <= self._hp_pct <= threshold:
                self._cull_streak += 1
                in_cull = self._cull_streak >= 2
                if in_cull and not self._cull_fired:
                    self._cull_fired = True
                    cull_triggered = True
            else:
                self._cull_streak = 0
                if self._hp_pct > threshold + 6.0:
                    self._cull_fired = False

        # 2. Boss Debuff / Ailment Uptime & Drop-Off Detection
        dropped = []
        gained = []
        if cfg.get("debuffs_enabled", True):
            raw_watched = cfg.get("watched_debuffs")
            watched = set(raw_watched) if raw_watched is not None else None
            seen_now = {}
            for item in obs.debuffs:
                if watched is not None and item.name not in watched:
                    continue
                seen_now[item.name] = item.icon_path

            for name, icon_path in seen_now.items():
                entry = self._debuffs.get(name)
                if entry is None:
                    confirmed = self._confirm_seconds <= 0.0
                    self._debuffs[name] = {
                        "icon_path": icon_path,
                        "first_seen": now,
                        "last_seen": now,
                        "confirmed": confirmed,
                    }
                    if confirmed:
                        gained.append(name)
                else:
                    entry["last_seen"] = now
                    if icon_path:
                        entry["icon_path"] = icon_path
                    if not entry["confirmed"] and (now - entry["first_seen"]) >= self._confirm_seconds:
                        entry["confirmed"] = True
                        gained.append(name)

            boss_alive = self._hp_pct is None or self._hp_pct > 1.5
            cooldown = float(cfg.get("debuff_drop_cooldown", 2.0))
            for name in tuple(self._debuffs):
                if name in seen_now:
                    continue
                entry = self._debuffs[name]
                missing_for = now - entry["last_seen"]
                if not entry["confirmed"]:
                    if missing_for >= self._drop_grace_seconds:
                        del self._debuffs[name]
                    continue
                if missing_for >= self._drop_grace_seconds:
                    del self._debuffs[name]
                    if boss_alive:
                        prev_alert = self._last_drop_alert.get(name, -math.inf)
                        if (now - prev_alert) >= cooldown:
                            self._last_drop_alert[name] = now
                            dropped.append(name)
        else:
            self._debuffs.clear()

        active = tuple(
            (name, entry["icon_path"])
            for name, entry in self._debuffs.items()
            if entry["confirmed"]
        )
        return BossEvent(
            boss_present=True,
            hp_pct=self._hp_pct,
            in_cull_range=in_cull,
            cull_triggered=cull_triggered,
            active_debuffs=active,
            dropped_debuffs=tuple(sorted(dropped, key=str.casefold)),
            gained_debuffs=tuple(sorted(gained, key=str.casefold)),
        )
