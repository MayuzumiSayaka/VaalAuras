"""Death Recap telemetry ring buffer, visual replay encoder, PoE2 Death Summary OCR scraper, and persistence."""

from __future__ import annotations

from collections import Counter, deque
from copy import deepcopy
from datetime import datetime
import io
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import struct
import threading
import time
import uuid

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from va_config import APP_DIR, DEFAULT_SETTINGS, REFERENCE_SIZE
from va_debuff_rules import debuff_categories, debuff_damage_types


DEFAULT_DEATH_RECAP_SETTINGS = dict(DEFAULT_SETTINGS["death_recap"])

REPLAY_WIDTH = 640
REPLAY_HEIGHT = 360
REPLAY_JPEG_QUALITY = 78
_REPLAY_MAGIC = b"VAALREP1"

DAMAGE_ELEMENTS = ("physical", "fire", "cold", "lightning", "chaos")
ELEMENT_LABELS = {
    "physical": "Physical",
    "fire": "Fire",
    "cold": "Cold",
    "lightning": "Lightning",
    "chaos": "Chaos",
}
ELEMENT_COLORS = {
    "physical": "#c9bca0",
    "fire": "#e85d2a",
    "cold": "#4fb8ff",
    "lightning": "#f0d44c",
    "chaos": "#b55ef2",
}

_SUMMARY_HEADER_RE = re.compile(
    r"TAKEN\s+([0-9][0-9,\s]*)\s+DAMAGE\s+IN\s+([0-9]+(?:[.,][0-9]+)?)\s*SEC",
    re.IGNORECASE,
)
_ELEMENT_VALUE_RE = re.compile(r"([0-9][0-9,\s]*)")
_HITS_TAKEN_RE = re.compile(r"([0-9][0-9,]*)")
_ATTACKER_ELEM_RE = re.compile(
    r"\b(PHYSICAL|FIRE|COLD|LIGHTNING|CHAOS)\b[^0-9]*([0-9][0-9,]*)",
    re.IGNORECASE,
)


def normalize_death_recap_settings(raw) -> dict:
    """Validate and clamp Death Recap configuration."""
    cfg = dict(DEFAULT_DEATH_RECAP_SETTINGS)
    if not isinstance(raw, dict):
        return cfg
    for key in ("enabled", "record_replay", "capture_near_deaths", "show_toast"):
        if isinstance(raw.get(key), bool):
            cfg[key] = raw[key]
    for key, low, high, cast in (
        ("replay_seconds", 2.0, 10.0, float),
        ("replay_fps", 6, 60, int),
        ("max_saved_deaths", 5, 100, int),
        ("near_death_drop_pct", 10, 90, int),
    ):
        if key in raw:
            try:
                val = cast(raw[key])
                if math.isfinite(val):
                    cfg[key] = max(low, min(high, val))
            except (TypeError, ValueError, OverflowError):
                pass
    cfg["replay_seconds"] = round(float(cfg["replay_seconds"]), 1)
    return cfg


def replay_capture_box(monitor_width: int, monitor_height: int) -> tuple[int, int, int, int]:
    """Return a centered 16:9 gameplay crop (~50% screen height) around the character."""
    mh = max(1, int(monitor_height))
    mw = max(1, int(monitor_width))
    crop_h = max(180, min(mh, round(mh * 0.50)))
    crop_w = max(320, min(mw, round(crop_h * (16.0 / 9.0))))
    x0 = max(0, (mw - crop_w) // 2)
    y0 = max(0, (mh - crop_h) // 2)
    return (x0, y0, min(mw, x0 + crop_w), min(mh, y0 + crop_h))


def enemy_nameplate_box(monitor_width: int, monitor_height: int) -> tuple[int, int, int, int]:
    """Return top-center rare/boss nameplate region in monitor pixels."""
    scale = monitor_height / REFERENCE_SIZE[1]
    cx = monitor_width / 2.0
    x0 = max(0, round(cx - 260 * scale))
    x1 = min(monitor_width, round(cx + 260 * scale))
    y0 = max(0, round(8 * scale))
    y1 = min(monitor_height, round(108 * scale))
    return (x0, y0, max(x0 + 1, x1), max(y0 + 1, y1))


def death_summary_capture_box(monitor_width: int, monitor_height: int) -> tuple[int, int, int, int]:
    """Return capture box covering PoE2's centered Death Summary panel + hover tooltips."""
    scale = monitor_height / REFERENCE_SIZE[1]
    cx = monitor_width / 2.0
    x0 = max(0, round(cx - 420 * scale))
    x1 = min(monitor_width, round(cx + 440 * scale))
    y0 = max(0, round(330 * scale))
    y1 = min(monitor_height, round(840 * scale))
    return (x0, y0, max(x0 + 1, x1), max(y0 + 1, y1))


def _clamp_roi(frame, x0: int, y0: int, x1: int, y1: int):
    h, w = frame.shape[:2]
    x0 = max(0, min(w - 1, int(round(x0))))
    y0 = max(0, min(h - 1, int(round(y0))))
    x1 = max(x0 + 1, min(w, int(round(x1))))
    y1 = max(y0 + 1, min(h, int(round(y1))))
    return frame[y0:y1, x0:x1]


def _parse_int(text: str) -> int | None:
    match = _ELEMENT_VALUE_RE.search(text or "")
    if not match:
        return None
    digits = re.sub(r"[^0-9]", "", match.group(1))
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _measure_bar_mitigation_pct(bar_bgr: np.ndarray) -> int | None:
    """Estimate mitigated % from solid taken bar vs. diagonally hatched mitigated tail."""
    if bar_bgr is None or bar_bgr.size == 0 or bar_bgr.shape[1] < 16 or bar_bgr.shape[0] < 3:
        return None
    bgr = bar_bgr[:, :, :3]
    val = bgr.max(axis=2).astype(np.float32)
    col_mean = val.mean(axis=0)
    col_max = val.max(axis=0)
    w = len(col_mean)

    # Solid taken bar starts on the left edge (within the first 6 px).
    # Scan contiguously from left so an overlaid mouse cursor further right cannot corrupt the bar.
    solid_start = None
    for x in range(min(6, w)):
        if col_mean[x] >= 95.0:
            solid_start = x
            break
    if solid_start is None:
        return None

    solid_end = solid_start
    gap = 0
    for x in range(solid_start, w):
        if col_mean[x] >= 90.0:
            solid_end = x
            gap = 0
        else:
            gap += 1
            if gap > 2:
                break
    solid_px = solid_end - solid_start + 1
    if solid_px < 2:
        return None

    # Hatched mitigated segment immediately follows the solid bar (mean 24..88, max >= 45).
    hatch_px = 0
    gap = 0
    for x in range(solid_end + 1, w):
        if col_max[x] >= 44.0 and 20.0 <= col_mean[x] < 92.0:
            hatch_px += 1 + gap
            gap = 0
        else:
            gap += 1
            if gap > 2:
                break

    total_px = solid_px + hatch_px
    if total_px <= 0:
        return None
    pct = round(100.0 * hatch_px / total_px)
    return max(0, min(99, int(pct)))


def _ocr_box_text(ocr, bgr: np.ndarray, *, allowlist: str | None = None, scale_up: float = 2.0) -> str:
    if ocr is None or bgr is None or bgr.size == 0:
        return ""
    gray = cv2.cvtColor(bgr[:, :, :3], cv2.COLOR_BGR2GRAY)
    inv = 255 - gray
    if scale_up != 1.0:
        inv = cv2.resize(inv, None, fx=scale_up, fy=scale_up, interpolation=cv2.INTER_CUBIC)
    inv = np.pad(inv, 4, constant_values=255)
    h, w = inv.shape
    kwargs = {
        "horizontal_list": [[0, w, 0, h]],
        "free_list": [],
        "detail": 1,
        "contrast_ths": 0.0,
    }
    if allowlist:
        kwargs["allowlist"] = allowlist
    try:
        reads = ocr.recognize(inv, **kwargs)
    except Exception:
        return ""
    return " ".join(str(item[1]).strip() for item in reads if len(item) >= 2 and str(item[1]).strip())


class DeathSummaryScraper:
    """Detect PoE2's Death Summary modal and extract server-side damage numbers & mitigation %."""

    # Calibrated from 1920x1080 PoE2 Death Summary frames (relative to cx=960, y=0).
    _PANEL_DX0 = -365.0
    _PANEL_DX1 = 350.0
    _PANEL_Y0 = 335.0
    _PANEL_Y1 = 835.0

    _CLOSE_DX = 318.0
    _CLOSE_Y = 367.0

    _TITLE_BOX = (-105.0, 353.0, 105.0, 383.0)
    _SUBTITLE_BOX = (-175.0, 391.0, 175.0, 417.0)
    _HITS_BOX = (125.0, 480.0, 225.0, 504.0)
    _ROW_TEXT_DX = (-265.0, -35.0)
    _ROW_BAR_DX = (-267.0, -21.0)
    _ROW_TEXT_Y0 = 466.0
    _ROW_BAR_Y0 = 495.0
    _ROW_PITCH = 61.0

    def __init__(self):
        self._last_title_ok = False

    def is_open_fast(self, frame: np.ndarray, origin_xy: tuple[int, int],
                     monitor_width: int, monitor_height: int, *, allow_translucent: bool = False) -> bool:
        """Fast pure-NumPy precheck (<0.2 ms) for PoE2's Death Summary panel."""
        if frame is None or frame.size == 0 or monitor_height <= 0:
            return False
        scale = monitor_height / REFERENCE_SIZE[1]
        cx = monitor_width / 2.0
        ox, oy = origin_xy

        # 1. Check red circular close button at top-right of the Death Summary modal.
        close_patch = _clamp_roi(
            frame,
            cx + self._CLOSE_DX * scale - 10 * scale - ox,
            self._CLOSE_Y * scale - 10 * scale - oy,
            cx + self._CLOSE_DX * scale + 10 * scale - ox,
            self._CLOSE_Y * scale + 10 * scale - oy,
        )
        if close_patch.size == 0:
            return False
        cb, cg, cr = cv2.split(close_patch[:, :, :3])
        r_min = 35 if allow_translucent else 65
        rg_diff = 12 if allow_translucent else 24
        red_disk = (cr >= r_min) & (cv2.subtract(cr, cg) >= rg_diff) & (cg >= cb)
        if float(red_disk.mean()) < 0.14:
            return False

        # 2. Check pale-gold heading pixels in the DEATH SUMMARY title bar.
        tx0, ty0, tx1, ty1 = self._TITLE_BOX
        title = _clamp_roi(
            frame,
            cx + tx0 * scale - ox, ty0 * scale - oy,
            cx + tx1 * scale - ox, ty1 * scale - oy,
        )
        if title.size == 0:
            return False
        tb, tg, tr = cv2.split(title[:, :, :3])
        if allow_translucent:
            gold = (tr >= 55) & (tg >= 42) & (tr >= tg) & (cv2.subtract(tg, tb) >= 5)
        else:
            gold = (
                (tr >= 120) & (tg >= 95) & (tr >= tg)
                & (cv2.subtract(tg, tb) >= 8) & (cv2.subtract(tr, tg) <= 85)
            )
        gold_ratio = float(gold.mean())
        if not (0.03 <= gold_ratio <= 0.50):
            return False

        # 3. Check dark panel interior across Damage Taken / Attackers body.
        body = _clamp_roi(
            frame,
            cx - 260 * scale - ox, 450 * scale - oy,
            cx + 260 * scale - ox, 760 * scale - oy,
        )
        if body.size == 0 or float(body[:, :, :3].mean()) > (85.0 if allow_translucent else 68.0):
            return False
        return True

    def scrape(self, frame: np.ndarray, origin_xy: tuple[int, int],
               monitor_width: int, monitor_height: int, ocr) -> tuple[dict | None, bytes | None]:
        """OCR the Death Summary panel and measure per-element mitigation bars."""
        if not self.is_open_fast(frame, origin_xy, monitor_width, monitor_height):
            return None, None
        scale = monitor_height / REFERENCE_SIZE[1]
        cx = monitor_width / 2.0
        ox, oy = origin_xy

        def crop_ref(dx0: float, y0: float, dx1: float, y1: float):
            return _clamp_roi(
                frame,
                cx + dx0 * scale - ox, y0 * scale - oy,
                cx + dx1 * scale - ox, y1 * scale - oy,
            )

        title_text = _ocr_box_text(
            ocr, crop_ref(*self._TITLE_BOX), allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ "
        )
        cleaned_title = re.sub(r"[^A-Z]", "", title_text.upper())
        if "DEATH" not in cleaned_title and "SUMMARY" not in cleaned_title:
            return None, None

        sub_text = _ocr_box_text(
            ocr, crop_ref(*self._SUBTITLE_BOX),
            allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789., ",
        )
        total_damage = None
        window_seconds = None
        sub_m = _SUMMARY_HEADER_RE.search(sub_text)
        if sub_m:
            total_damage = _parse_int(sub_m.group(1))
            try:
                window_seconds = round(float(sub_m.group(2).replace(",", ".")), 2)
            except ValueError:
                window_seconds = None

        elements = {}
        mitigation_pct = {}
        for idx, elem in enumerate(DAMAGE_ELEMENTS):
            ry_txt = self._ROW_TEXT_Y0 + idx * self._ROW_PITCH
            txt_crop = crop_ref(self._ROW_TEXT_DX[0], ry_txt, self._ROW_TEXT_DX[1], ry_txt + 20.0)
            row_text = _ocr_box_text(
                ocr, txt_crop, allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789, ", scale_up=3.0,
            )
            val = _parse_int(row_text)
            if val is not None:
                elements[elem] = val

            ry_bar = self._ROW_BAR_Y0 + idx * self._ROW_PITCH
            bar_crop = crop_ref(self._ROW_BAR_DX[0], ry_bar, self._ROW_BAR_DX[1], ry_bar + 7.0)
            if elements.get(elem, 0) > 0:
                mit = _measure_bar_mitigation_pct(bar_crop)
                if mit is not None:
                    mitigation_pct[elem] = mit

        if total_damage is None and elements:
            total_damage = sum(elements.values())

        hits_text = _ocr_box_text(
            ocr, crop_ref(*self._HITS_BOX), allowlist="0123456789,", scale_up=3.0,
        )
        hits_taken = _parse_int(hits_text)

        panel_crop = crop_ref(self._PANEL_DX0, self._PANEL_Y0, self._PANEL_DX1, self._PANEL_Y1)
        panel_jpeg = None
        if panel_crop.size > 0:
            ok, encoded = cv2.imencode(
                ".jpg", panel_crop[:, :, :3], [int(cv2.IMWRITE_JPEG_QUALITY), 85]
            )
            if ok:
                panel_jpeg = encoded.tobytes()

        summary = {
            "total_damage": total_damage,
            "window_seconds": window_seconds,
            "hits_taken": hits_taken,
            "elements": elements,
            "mitigation_pct": mitigation_pct,
            "attackers": [],
            "scraped_at": datetime.now().isoformat(timespec="seconds"),
        }
        return summary, panel_jpeg

    def scrape_attacker_tooltip(self, frame: np.ndarray, origin_xy: tuple[int, int],
                                monitor_width: int, monitor_height: int, ocr) -> dict | None:
        """If user hovers an Attackers donut slice, extract the monster name & damage."""
        if frame is None or frame.size == 0 or ocr is None or monitor_height <= 0:
            return None
        scale = monitor_height / REFERENCE_SIZE[1]
        cx = monitor_width / 2.0
        ox, oy = origin_xy
        # Tooltip appears right of the donut chart (skipping the donut ring edge at cx+108).
        box = _clamp_roi(
            frame,
            cx + 108 * scale - ox, 455 * scale - oy,
            cx + 435 * scale - ox, 640 * scale - oy,
        )
        if box.size == 0:
            return None
        gray = cv2.cvtColor(box[:, :, :3], cv2.COLOR_BGR2GRAY)
        dark_ratio = float((gray < 28).mean())
        bright_ratio = float((gray > 140).mean())
        if dark_ratio < 0.45 or not (0.005 <= bright_ratio <= 0.22):
            return None

        h, w = box.shape[:2]
        rows_with_ink = np.flatnonzero((gray > 140).sum(axis=1) >= max(4, round(6 * scale)))
        if len(rows_with_ink) < 8:
            return None
        splits = np.flatnonzero(np.diff(rows_with_ink) > max(4, round(5 * scale)))
        bands = np.split(rows_with_ink, splits + 1)
        lines = []
        for band in bands[:6]:
            if len(band) < max(5, round(6 * scale)):
                continue
            y0 = max(0, int(band[0]) - 3)
            y1 = min(h, int(band[-1]) + 4)
            cols = np.flatnonzero((gray[y0:y1] > 140).any(axis=0))
            if not len(cols):
                continue
            x0 = max(0, int(cols[0]) - 4)
            x1 = min(w, int(cols[-1]) + 5)
            text = _ocr_box_text(
                ocr, box[y0:y1, x0:x1],
                allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789' -,",
                scale_up=3.0,
            ).strip()
            if text:
                lines.append(text)
        if len(lines) < 2:
            return None

        name = ""
        elem_hits = {}
        for line in lines:
            m = _ATTACKER_ELEM_RE.search(line)
            if m:
                elem = m.group(1).lower()
                amt = _parse_int(m.group(2))
                if amt is not None and amt > 0:
                    elem_hits[elem] = amt
            elif not name and len(re.sub(r"[^A-Za-z]", "", line)) >= 3:
                upper = line.upper()
                if "HITS TAKEN" not in upper and "ATTACKERS" not in upper and "DEATH SUMMARY" not in upper:
                    name = line
        if not name or not elem_hits:
            return None
        return {"name": name, "elements": elem_hits, "total": sum(elem_hits.values())}


def _has_nameplate_content(bgr: np.ndarray) -> bool:
    """Detect whether a rare/boss enemy nameplate is visible in the top-center strip."""
    if bgr is None or bgr.size == 0:
        return False
    b, g, r = cv2.split(bgr[:, :, :3])
    # PoE2 enemy life bar is deep saturated red in the top-center strip.
    red_bar = (r >= 115) & (cv2.subtract(r, g) >= 55) & (cv2.subtract(r, b) >= 55)
    row_red = red_bar.mean(axis=1)
    return bool(np.any(row_red >= 0.18))


def _ehp_of(sample: tuple) -> int:
    # sample = (t, life, max_life, shield, max_shield, ward, max_ward, mana, max_mana)
    return (sample[1] or 0) + (sample[3] or 0) + (sample[5] or 0)


def _max_ehp_of(sample: tuple) -> int:
    return (sample[2] or 0) + (sample[4] or 0) + (sample[6] or 0)


_NEAR_DEATH_LOOKBACK_S = 0.65
_NEAR_DEATH_HOLD_S = 0.80
_NEAR_DEATH_PEAK_DWELL_S = 0.12
_NEAR_DEATH_CONFIRM_DWELL_S = 0.18
_NEAR_DEATH_RECOVER_CANCEL_S = 0.08
_NEAR_DEATH_CONFIRM_HYSTERESIS = 0.75
_NEAR_DEATH_MAX_BLIP_S = 0.035
_NEAR_DEATH_MAX_STALE_S = 1.50


def _ehp_frac(sample: tuple) -> float | None:
    """Normalized EHP ratio in [0, 1]; supports CI builds where life is hidden (None) and ES/Ward are tracked."""
    if sample[1] is None and sample[3] is None and sample[5] is None:
        return None
    max_ehp = _max_ehp_of(sample)
    if max_ehp <= 0:
        return None
    return min(1.0, max(0.0, _ehp_of(sample) / max_ehp))


def _window_segments(samples, start_ts: float, end_ts: float) -> list[tuple[float, float]]:
    """Return piecewise-constant (duration, ehp_frac) segments covering [start_ts, end_ts]."""
    if not samples or end_ts <= start_ts:
        return []
    start_idx = 0
    for idx in range(len(samples) - 1, -1, -1):
        if samples[idx][0] <= start_ts:
            start_idx = idx
            break
    segments: list[tuple[float, float]] = []
    n = len(samples)
    for idx in range(start_idx, n):
        t0 = samples[idx][0]
        if t0 >= end_ts:
            break
        t1 = samples[idx + 1][0] if (idx + 1) < n else end_ts
        seg_start = max(start_ts, t0)
        seg_end = min(end_ts, t1)
        if seg_end <= seg_start:
            continue
        frac = _ehp_frac(samples[idx])
        if frac is not None:
            segments.append((seg_end - seg_start, frac))
    return segments


def _sustained_peak_frac(
    samples,
    window_start: float,
    end_ts: float,
    min_dwell: float = _NEAR_DEATH_PEAK_DWELL_S,
) -> float | None:
    """Highest EHP ratio sustained for at least min_dwell seconds inside [window_start, end_ts]."""
    segments = _window_segments(samples, window_start, end_ts)
    if not segments:
        return None
    dwell = 0.0
    for frac in sorted({f for _, f in segments}, reverse=True):
        dwell += sum(dur for dur, f in segments if f == frac)
        if dwell >= min_dwell - 1e-9:
            return frac
    return None


def _max_low_streak(
    segments: list[tuple[float, float]],
    confirm_max_frac: float,
    max_blip_s: float = _NEAR_DEATH_MAX_BLIP_S,
) -> float:
    """Longest duration EHP stayed <= confirm_max_frac, tolerating single-frame upward blips."""
    best = 0.0
    streak = 0.0
    gap = 0.0
    for dur, frac in segments:
        if frac <= confirm_max_frac:
            streak += dur
            gap = 0.0
            if streak > best:
                best = streak
        else:
            gap += dur
            if gap > max_blip_s:
                streak = 0.0
    return best


def _chunk_pct(chunk: dict | None) -> float:
    if not chunk:
        return 0.0
    try:
        return float(chunk.get("ehp_pct") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def classify_death_pattern(
    *,
    kind: str,
    sig_chunks: list,
    raw_chunk_count: int,
    total_ehp_lost: float,
    biggest_chunk: dict | None,
    mana_emptied_at,
    has_dot: bool,
) -> str:
    """Label a death. DoT / Bleedout needs a real damage-over-time effect on the player.

    A run of separate hits keeps a hit label even when a bleed, poison, or other
    damage-over-time effect was also on the player.
    """
    ordered = sorted(sig_chunks, key=lambda chunk: float(chunk["t_rel"]))
    biggest_pct = _chunk_pct(biggest_chunk)
    try:
        mana_at = float(mana_emptied_at) if mana_emptied_at is not None else None
    except (TypeError, ValueError):
        mana_at = None

    if biggest_chunk and biggest_pct >= 80.0:
        return "One-Shot"
    if mana_at is not None and mana_at >= -1.5 and kind == "death":
        return "MoM / Mana Collapse"

    recent = [chunk for chunk in ordered if float(chunk["t_rel"]) >= -1.5]
    recent_loss = sum(abs(float(chunk["ehp_delta"])) for chunk in recent)
    if len(recent) >= 3 and (total_ehp_lost == 0 or recent_loss >= total_ehp_lost * 0.55):
        return "Multi-Hit Burst"

    sig_loss = sum(abs(float(chunk["ehp_delta"])) for chunk in ordered)
    hits_explain = len(ordered) >= 3 and (total_ehp_lost == 0 or sig_loss >= total_ehp_lost * 0.55)
    if hits_explain and biggest_pct < 35.0:
        span = float(ordered[-1]["t_rel"]) - float(ordered[0]["t_rel"]) if len(ordered) >= 2 else 0.0
        if span <= 1.2:
            return "Rapid Burst"
        if len(ordered) >= 6 or raw_chunk_count >= 6:
            return "Sustained Damage"
        return "Multi-Hit Burst"

    # No series of hits explains the loss. A bleed, poison, ignite, chaos DoT, or
    # other damage-over-time effect has to actually be on the player.
    if has_dot and (not biggest_chunk or biggest_pct < 35.0):
        return "DoT / Bleedout"
    if len(ordered) >= 2 and (float(ordered[-1]["t_rel"]) - float(ordered[0]["t_rel"])) <= 1.2:
        return "Rapid Burst"
    if raw_chunk_count >= 6 and (not biggest_chunk or biggest_pct < 25.0):
        return "Sustained Damage"
    return "Near-Death Spike" if kind == "near_death" else "Lethal Burst"


def pattern_from_entry(entry: dict) -> str:
    """Pattern to show for a saved recap, including ones recorded before this rule."""
    stored = str(entry.get("pattern") or "Unknown")
    chunks = [chunk for chunk in (entry.get("chunks") or []) if isinstance(chunk, dict)]
    debuffs = [debuff for debuff in (entry.get("debuffs") or []) if isinstance(debuff, dict)]
    has_dot = any("Damage over time" in (debuff.get("categories") or ()) for debuff in debuffs)
    if not chunks:
        if stored == "DoT / Bleedout" and not has_dot:
            return "Near-Death Spike" if entry.get("kind") == "near_death" else "Sustained Damage"
        return stored
    biggest = entry.get("biggest_hit")
    if not isinstance(biggest, dict):
        biggest = max(chunks, key=lambda chunk: abs(float(chunk.get("ehp_delta") or 0)), default=None)
    audit = entry.get("defense_audit") or {}
    try:
        total = float(entry.get("total_ehp_lost") or 0)
        return classify_death_pattern(
            kind=str(entry.get("kind") or "death"),
            sig_chunks=chunks,
            raw_chunk_count=max(len(chunks), int(entry.get("raw_chunk_count") or 0)),
            total_ehp_lost=total,
            biggest_chunk=biggest if isinstance(biggest, dict) else None,
            mana_emptied_at=audit.get("mana_emptied_at"),
            has_dot=has_dot,
        )
    except (TypeError, ValueError, KeyError):
        return stored


def analyze_telemetry(
    resource_samples: list[tuple],
    events: list[dict],
    *,
    end_ts: float,
    window_seconds: float,
    active_buffs: dict,
    active_debuffs: dict,
    flask_state: list[dict],
    charm_state: list[dict],
    skill_state: list[dict],
    kind: str = "death",
) -> dict:
    """Analyze frozen 100 Hz telemetry into hit chunks, death pattern, and defense audit."""
    cutoff = end_ts - max(1.0, window_seconds + 1.0)
    samples = [s for s in resource_samples if s[0] >= cutoff]
    rel_events = [
        {**ev, "t_rel": round(ev["t"] - end_ts, 3)}
        for ev in events
        if ev["t"] >= cutoff
    ]

    # Downsample timeline gently only if > 320 points (preserve every large EHP change!).
    curve = []
    last_kept_t = -math.inf
    last_kept_ehp = None
    for idx, s in enumerate(samples):
        ehp = _ehp_of(s)
        is_edge = idx == 0 or idx == len(samples) - 1
        changed_big = last_kept_ehp is not None and abs(ehp - last_kept_ehp) >= max(8, _max_ehp_of(s) * 0.015)
        if is_edge or changed_big or (s[0] - last_kept_t) >= 0.04:
            curve.append({
                "t": round(s[0] - end_ts, 3),
                "life": s[1], "max_life": s[2],
                "shield": s[3], "max_shield": s[4],
                "ward": s[5], "max_ward": s[6],
                "mana": s[7], "max_mana": s[8],
                "ehp": ehp,
            })
            last_kept_t = s[0]
            last_kept_ehp = ehp

    max_ehp = max((_max_ehp_of(s) for s in samples), default=0)
    peak_ehp = max((_ehp_of(s) for s in samples), default=0)

    # Detect distinct damage chunks, merging drops separated by <= 45 ms (same hit updating ES + Life).
    raw_drops = []
    for i in range(1, len(samples)):
        prev, curr = samples[i - 1], samples[i]
        d_life = (curr[1] - prev[1]) if (curr[1] is not None and prev[1] is not None) else 0
        d_shield = (curr[3] - prev[3]) if (curr[3] is not None and prev[3] is not None) else 0
        d_ward = (curr[5] - prev[5]) if (curr[5] is not None and prev[5] is not None) else 0
        d_mana = (curr[7] - prev[7]) if (curr[7] is not None and prev[7] is not None) else 0
        d_ehp = (d_life if d_life < 0 else 0) + (d_shield if d_shield < 0 else 0) + (d_ward if d_ward < 0 else 0)
        if d_ehp < 0:
            raw_drops.append({
                "t": curr[0],
                "ehp_delta": d_ehp,
                "life_delta": min(0, d_life),
                "shield_delta": min(0, d_shield),
                "ward_delta": min(0, d_ward),
                "mana_delta": min(0, d_mana),
                "ehp_after": _ehp_of(curr),
            })

    chunks = []
    for drop in raw_drops:
        if chunks and (drop["t"] - chunks[-1]["t"]) <= 0.045:
            prev_c = chunks[-1]
            prev_c["t"] = drop["t"]
            prev_c["ehp_delta"] += drop["ehp_delta"]
            prev_c["life_delta"] += drop["life_delta"]
            prev_c["shield_delta"] += drop["shield_delta"]
            prev_c["ward_delta"] += drop["ward_delta"]
            prev_c["mana_delta"] += drop["mana_delta"]
            prev_c["ehp_after"] = drop["ehp_after"]
        else:
            chunks.append(dict(drop))

    min_sig_drop = max(12, int(max_ehp * 0.03)) if max_ehp > 0 else 10
    sig_chunks = []
    for c in chunks:
        if abs(c["ehp_delta"]) >= min_sig_drop:
            t_rel = round(c["t"] - end_ts, 3)
            nearby_debuffs = [
                ev["name"] for ev in rel_events
                if ev.get("kind") in ("debuff_gained", "debuff_updated")
                and abs(ev["t_rel"] - t_rel) <= 0.20
            ]
            sig_chunks.append({
                "t_rel": t_rel,
                "ehp_delta": int(c["ehp_delta"]),
                "life_delta": int(c["life_delta"]),
                "shield_delta": int(c["shield_delta"]),
                "ward_delta": int(c["ward_delta"]),
                "mana_delta": int(c["mana_delta"]),
                "ehp_pct": round(100.0 * abs(c["ehp_delta"]) / max_ehp, 1) if max_ehp > 0 else 0.0,
                "ehp_after": int(c["ehp_after"]),
                "debuffs": list(dict.fromkeys(nearby_debuffs)),
            })

    total_ehp_lost = sum(abs(c["ehp_delta"]) for c in chunks)
    biggest_chunk = max(sig_chunks, key=lambda c: abs(c["ehp_delta"]), default=None)

    # Check MoM / Mana collapse & ES break moments.
    es_broke_at = None
    mana_emptied_at = None
    had_es = any((s[3] or 0) > 0 for s in samples)
    had_mana = any((s[7] or 0) > (s[8] or 0) * 0.25 for s in samples if s[8])
    for s in samples:
        if had_es and es_broke_at is None and s[3] == 0:
            es_broke_at = round(s[0] - end_ts, 2)
        if had_mana and mana_emptied_at is None and s[7] is not None and s[8] and s[7] <= s[8] * 0.05:
            mana_emptied_at = round(s[0] - end_ts, 2)

    # Active & recent debuffs with categories and inferred damage types.
    debuff_summary = {}
    for name, info in active_debuffs.items():
        debuff_summary[name] = {
            "name": name,
            "magnitude_percent": info.get("magnitude_percent"),
            "magnitude_flat": info.get("magnitude_flat"),
            "damage_types": list(debuff_damage_types(name)),
            "categories": list(debuff_categories(name)),
            "active_at_end": True,
        }
    for ev in rel_events:
        if ev.get("kind") in ("debuff_gained", "debuff_updated") and ev["t_rel"] >= -2.5:
            name = ev["name"]
            entry = debuff_summary.setdefault(name, {
                "name": name,
                "magnitude_percent": ev.get("magnitude_percent"),
                "magnitude_flat": ev.get("magnitude_flat"),
                "damage_types": list(debuff_damage_types(name)),
                "categories": list(debuff_categories(name)),
                "active_at_end": False,
            })
            if ev.get("magnitude_percent") is not None:
                cur_p = entry.get("magnitude_percent")
                entry["magnitude_percent"] = max(cur_p, ev["magnitude_percent"]) if cur_p is not None else ev["magnitude_percent"]
            if ev.get("magnitude_flat") is not None:
                cur_f = entry.get("magnitude_flat")
                entry["magnitude_flat"] = max(cur_f, ev["magnitude_flat"]) if cur_f is not None else ev["magnitude_flat"]

    inferred_elements = sorted({
        dt.lower()
        for info in debuff_summary.values()
        for dt in info.get("damage_types", ())
        if dt.lower() in DAMAGE_ELEMENTS
    })
    has_dot = any("Damage over time" in (info.get("categories") or ()) for info in debuff_summary.values())
    pattern = classify_death_pattern(
        kind=kind,
        sig_chunks=sig_chunks,
        raw_chunk_count=len(chunks),
        total_ehp_lost=total_ehp_lost,
        biggest_chunk=biggest_chunk,
        mana_emptied_at=mana_emptied_at,
        has_dot=has_dot,
    )

    # Defense audit.
    expired_buffs = []
    seen_exp = set()
    for ev in reversed(rel_events):
        if ev.get("kind") == "buff_expired" and ev["t_rel"] >= -3.5 and ev["name"] not in active_buffs:
            if ev["name"] not in seen_exp:
                seen_exp.add(ev["name"])
                expired_buffs.append({"name": ev["name"], "t_rel": ev["t_rel"]})

    flask_notes = []
    unused_life_flask = False
    empty_life_flask = False
    for fl in flask_state:
        kind_f = fl.get("kind", "")
        fill_pct = round(100.0 * float(fl.get("fill", 0.0)))
        label = fl.get("name") or ("Life Flask" if kind_f == "life" else "Mana Flask")
        if kind_f == "life":
            if fill_pct >= 25:
                unused_life_flask = True
                flask_notes.append(f"{label}: {fill_pct}% full (charges unused)")
            elif fill_pct <= 5:
                empty_life_flask = True
                flask_notes.append(f"{label}: empty (0%)")
            else:
                flask_notes.append(f"{label}: {fill_pct}% remaining")
        elif kind_f == "mana":
            flask_notes.append(f"{label}: {fill_pct}% remaining")

    charm_notes = []
    empty_charm = False
    for ch in charm_state:
        name = ch.get("name") or "Charm"
        cur = ch.get("current")
        mx = ch.get("maximum")
        if cur is not None and mx is not None:
            if cur == 0:
                empty_charm = True
                charm_notes.append(f"{name}: 0/{mx} charges (empty)")
            else:
                charm_notes.append(f"{name}: {cur}/{mx} charges")
        else:
            charm_notes.append(name)
    for ev in rel_events:
        if ev.get("kind") == "charm_triggered" and ev["t_rel"] >= -4.0:
            charm_notes.append(f"{ev['name']} procced at {ev['t_rel']:.1f}s")

    skill_notes = []
    for sk in skill_state:
        name = sk.get("name") or ""
        if not name:
            continue
        rem = sk.get("remaining", 0.0)
        if rem and rem > 0.05:
            skill_notes.append(f"{name}: on CD ({rem:.1f}s left)")
        elif sk.get("tracked_cd"):
            skill_notes.append(f"{name}: READY (unused)")

    defense_audit = {
        "expired_buffs": expired_buffs,
        "active_buffs": sorted(active_buffs.keys()),
        "flask_notes": flask_notes,
        "charm_notes": charm_notes,
        "skill_notes": skill_notes,
        "es_broke_at": es_broke_at,
        "mana_emptied_at": mana_emptied_at,
        "unused_life_flask": unused_life_flask,
        "empty_life_flask": empty_life_flask,
        "empty_charm": empty_charm,
    }

    fatal_t_rel = biggest_chunk["t_rel"] if biggest_chunk else (sig_chunks[-1]["t_rel"] if sig_chunks else -0.25)

    return {
        "pattern": pattern,
        "max_ehp": int(max_ehp),
        "peak_ehp": int(peak_ehp),
        "total_ehp_lost": int(total_ehp_lost),
        "biggest_hit": biggest_chunk,
        "fatal_t_rel": round(float(fatal_t_rel), 3),
        "raw_chunk_count": len(chunks),
        "chunks": sig_chunks[-24:],
        "curve": curve,
        "events": rel_events[-60:],
        "debuffs": list(debuff_summary.values()),
        "inferred_elements": inferred_elements,
        "defense_audit": defense_audit,
    }


class DeathRecapRecorder:
    """Thread-safe rolling buffer for 100 Hz telemetry and async 10-15 FPS replay frames."""

    def __init__(self, settings: dict | None = None):
        cfg = normalize_death_recap_settings(settings)
        self._cfg = cfg
        self._lock = threading.Lock()
        self._resources: deque[tuple] = deque(maxlen=1500)
        self._events: deque[dict] = deque(maxlen=500)
        self._replay_frames: deque[tuple[float, bytes]] = deque(maxlen=self._max_replay_frames())
        self._nameplates: deque[tuple[float, bytes]] = deque(maxlen=6)

        self._last_res_sample: tuple | None = None
        self._last_res_time: float = -math.inf
        self._active_buffs: dict[str, dict] = {}
        self._active_debuffs: dict[str, dict] = {}
        self._flask_state: list[dict] = []
        self._charm_state: list[dict] = []
        self._skill_state: list[dict] = []

        self._last_replay_submit: float = -math.inf
        self._last_nameplate_time: float = -math.inf
        self._last_near_death_ts: float = -math.inf
        self._pending_near_death: dict | None = None
        self._last_life_positive_ts: float = -math.inf
        self._life_zero_triggered: bool = False

        self._encode_queue: queue.Queue = queue.Queue(maxsize=6)
        self._stop_encoder = threading.Event()
        self._encoder_thread = threading.Thread(
            target=self._encode_loop, name="DeathRecap replay encoder", daemon=True,
        )
        self._encoder_thread.start()

    def _max_replay_frames(self) -> int:
        secs = float(self._cfg.get("replay_seconds", 5.0))
        fps = int(self._cfg.get("replay_fps", 30))
        return max(16, int(math.ceil((secs + 1.5) * fps)))

    def update_settings(self, settings: dict | None) -> None:
        cfg = normalize_death_recap_settings(settings)
        with self._lock:
            self._cfg = cfg
            new_max = self._max_replay_frames()
            if self._replay_frames.maxlen != new_max:
                self._replay_frames = deque(self._replay_frames, maxlen=new_max)

    def clear_live(self) -> None:
        """Reset live rolling buffers (e.g. on area reload or tracking stop)."""
        with self._lock:
            self._resources.clear()
            self._events.clear()
            self._replay_frames.clear()
            self._nameplates.clear()
            self._last_res_sample = None
            self._last_res_time = -math.inf
            self._active_buffs.clear()
            self._active_debuffs.clear()
            self._pending_near_death = None
            self._life_zero_triggered = False

    def cancel_pending_near_death(self) -> None:
        """Discard any unconfirmed near-death trigger (e.g. on life OCR reset or focus loss)."""
        with self._lock:
            self._pending_near_death = None

    def close(self) -> None:
        self._stop_encoder.set()
        try:
            self._encode_queue.put_nowait(None)
        except queue.Full:
            pass
        if self._encoder_thread.is_alive():
            self._encoder_thread.join(timeout=1.0)

    def _encode_loop(self) -> None:
        while not self._stop_encoder.is_set():
            try:
                item = self._encode_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                return
            ts, bgr = item
            try:
                small = cv2.resize(bgr, (REPLAY_WIDTH, REPLAY_HEIGHT), interpolation=cv2.INTER_AREA)
                ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), REPLAY_JPEG_QUALITY])
                if ok:
                    jpeg = buf.tobytes()
                    with self._lock:
                        self._replay_frames.append((ts, jpeg))
            except Exception:
                continue

    def wants_replay_frame(self, now: float) -> bool:
        if not self._cfg["enabled"] or not self._cfg["record_replay"]:
            return False
        interval = 1.0 / max(1, int(self._cfg["replay_fps"]))
        return (now - self._last_replay_submit) >= interval

    def submit_replay_frame(self, now: float, bgr_crop: np.ndarray | None) -> None:
        if bgr_crop is None or bgr_crop.size == 0 or not self.wants_replay_frame(now):
            return
        self._last_replay_submit = now
        if self._encode_queue.full():
            return
        if bgr_crop.ndim == 3 and bgr_crop.shape[2] == 4:
            frame = cv2.cvtColor(bgr_crop, cv2.COLOR_BGRA2BGR)
        elif bgr_crop.ndim == 3 and bgr_crop.shape[2] == 3:
            frame = bgr_crop.copy()
        else:
            frame = bgr_crop[:, :, :3].copy()
        try:
            self._encode_queue.put_nowait((now, frame))
        except queue.Full:
            pass

    def submit_replay_jpeg_sync(self, now: float, bgr_crop: np.ndarray | None) -> None:
        """Synchronous variant (primarily for unit tests / deterministic capture)."""
        if bgr_crop is None or bgr_crop.size == 0:
            return
        small = cv2.resize(bgr_crop[:, :, :3], (REPLAY_WIDTH, REPLAY_HEIGHT), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), REPLAY_JPEG_QUALITY])
        if ok:
            with self._lock:
                self._replay_frames.append((now, buf.tobytes()))

    def wants_nameplate(self, now: float) -> bool:
        return self._cfg["enabled"] and (now - self._last_nameplate_time) >= 0.30

    def submit_nameplate(self, now: float, bgr_crop: np.ndarray | None) -> None:
        if bgr_crop is None or bgr_crop.size == 0 or not self.wants_nameplate(now):
            return
        self._last_nameplate_time = now
        if not _has_nameplate_content(bgr_crop):
            return
        ok, buf = cv2.imencode(".jpg", bgr_crop[:, :, :3], [int(cv2.IMWRITE_JPEG_QUALITY), 84])
        if ok:
            with self._lock:
                self._nameplates.append((now, buf.tobytes()))

    def record_resources(self, now: float, values: dict[str, tuple[int | None, int | None]]) -> bool:
        """Record resource values; returns True if a live Life -> 0 death transition occurred."""
        if not self._cfg["enabled"]:
            return False
        life_c, life_m = values.get("life", (None, None))
        sh_c, sh_m = values.get("shield", (None, None))
        wd_c, wd_m = values.get("ward", (None, None))
        mn_c, mn_m = values.get("mana", (None, None))
        sample = (now, life_c, life_m, sh_c, sh_m, wd_c, wd_m, mn_c, mn_m)
        vals_only = sample[1:]

        life_hit_zero = False
        with self._lock:
            if life_c is not None and life_c > 0:
                self._last_life_positive_ts = now
                self._life_zero_triggered = False
            elif (life_c == 0 and life_m and life_m > 0
                  and not self._life_zero_triggered
                  and (now - self._last_life_positive_ts) <= 2.5):
                self._life_zero_triggered = True
                life_hit_zero = True

            if self._last_res_sample != vals_only or (now - self._last_res_time) >= 0.05:
                self._resources.append(sample)
                self._last_res_sample = vals_only
                self._last_res_time = now
        return life_hit_zero

    def record_effects(self, now: float, kind: str, views) -> None:
        if not self._cfg["enabled"] or views is None:
            return
        current = {}
        for view in views:
            name = getattr(view, "name", None)
            if not name:
                continue
            current[name] = {
                "magnitude_percent": getattr(view, "magnitude_percent", None),
                "magnitude_flat": getattr(view, "magnitude_flat", None),
                "remaining_seconds": getattr(view, "remaining_seconds", None),
            }
        is_buff = kind == "buffs"
        with self._lock:
            prev = self._active_buffs if is_buff else self._active_debuffs
            for name, info in current.items():
                old = prev.get(name)
                if old is None:
                    self._events.append({
                        "t": now,
                        "kind": "buff_gained" if is_buff else "debuff_gained",
                        "name": name,
                        "magnitude_percent": info["magnitude_percent"],
                        "magnitude_flat": info["magnitude_flat"],
                    })
                elif not is_buff and (
                    info["magnitude_percent"] != old["magnitude_percent"]
                    or info["magnitude_flat"] != old["magnitude_flat"]
                ):
                    self._events.append({
                        "t": now,
                        "kind": "debuff_updated",
                        "name": name,
                        "magnitude_percent": info["magnitude_percent"],
                        "magnitude_flat": info["magnitude_flat"],
                    })
            for name in prev:
                if name not in current:
                    self._events.append({
                        "t": now,
                        "kind": "buff_expired" if is_buff else "debuff_expired",
                        "name": name,
                    })
            if is_buff:
                self._active_buffs = current
            else:
                self._active_debuffs = current

    def record_flasks(self, now: float, views) -> None:
        if not self._cfg["enabled"]:
            return
        new_state = []
        for idx, view in enumerate(views or ()):
            if view is None:
                continue
            kind = getattr(view, "kind", "life" if idx == 0 else "mana")
            new_state.append({
                "kind": kind,
                "name": getattr(view, "name", ""),
                "fill": round(float(getattr(view, "fill", 0.0)), 3),
            })
        with self._lock:
            old_by_kind = {item["kind"]: item for item in self._flask_state}
            for item in new_state:
                old = old_by_kind.get(item["kind"])
                if old is not None:
                    diff = old["fill"] - item["fill"]
                    if diff >= 0.08:
                        self._events.append({
                            "t": now,
                            "kind": "flask_used",
                            "name": item["name"] or f"{item['kind'].title()} Flask",
                            "fill": item["fill"],
                        })
                    if old["fill"] > 0.05 and item["fill"] <= 0.05:
                        self._events.append({
                            "t": now,
                            "kind": "flask_emptied",
                            "name": item["name"] or f"{item['kind'].title()} Flask",
                        })
            self._flask_state = new_state

    def record_charms(self, now: float, views) -> None:
        if not self._cfg["enabled"]:
            return
        new_state = []
        for view in (views or ()):
            if view is None:
                continue
            charges = getattr(view, "charges", None)
            if isinstance(charges, (tuple, list)) and len(charges) == 2:
                cur, mx = charges[0], charges[1]
            else:
                cur = getattr(view, "current", None)
                mx = getattr(view, "maximum", None)
            name = getattr(view, "name", "")
            if not name:
                from va_charms import charm_name_from_artwork
                name = charm_name_from_artwork(getattr(view, "artwork", ""))
            new_state.append({
                "name": name,
                "current": cur,
                "maximum": mx,
            })
        with self._lock:
            old_by_name = {item["name"]: item for item in self._charm_state if item["name"]}
            for item in new_state:
                old = old_by_name.get(item["name"])
                if (old is not None and old["current"] is not None and item["current"] is not None
                        and item["current"] < old["current"]):
                    self._events.append({
                        "t": now,
                        "kind": "charm_triggered",
                        "name": item["name"],
                        "current": item["current"],
                        "maximum": item["maximum"],
                    })
            self._charm_state = new_state

    def record_skills(self, now: float, slots: list[dict], cooldown_states: dict) -> None:
        if not self._cfg["enabled"]:
            return
        state_list = []
        for slot in slots or ():
            if not slot.get("enabled", True):
                continue
            sid = slot.get("id", "")
            name = str(slot.get("name", "")).strip()
            if not name:
                continue
            cd_state = (cooldown_states or {}).get(sid)
            rem = 0.0
            if cd_state is not None:
                try:
                    rem = max(0.0, float(cd_state.remaining_at(now)))
                except Exception:
                    rem = 0.0
            state_list.append({
                "id": sid,
                "name": name,
                "remaining": round(rem, 2),
                "tracked_cd": bool(float(slot.get("cooldown", 0.0) or 0.0) > 0 or slot.get("dynamic_cd")),
            })
        with self._lock:
            self._skill_state = state_list

    def check_near_death(self, now: float, *, in_safe_area: bool | None) -> tuple[dict, list[tuple[float, bytes]], bytes | None] | None:
        """Detect a confirmed non-lethal EHP spike; rejects transient OCR dips and upward spikes."""
        if not self._cfg["enabled"] or not self._cfg["capture_near_deaths"] or in_safe_area is True:
            return None
        threshold_pct = float(self._cfg["near_death_drop_pct"])
        with self._lock:
            if self._pending_near_death is not None:
                pending = self._pending_near_death
                if self._life_zero_triggered or now > pending["release_at"] + _NEAR_DEATH_MAX_STALE_S:
                    # Escalated into a real death or capture paused past the hold window.
                    self._pending_near_death = None
                    return None
                trigger_ts = pending["trigger_ts"]
                confirm_max = pending["confirm_max_frac"]
                segments = _window_segments(self._resources, trigger_ts, min(now, pending["release_at"]))
                low_streak = _max_low_streak(segments, confirm_max)
                if low_streak < _NEAR_DEATH_CONFIRM_DWELL_S:
                    recovered_tail = 0.0
                    for dur, frac in reversed(segments):
                        if frac > confirm_max:
                            recovered_tail += dur
                        else:
                            break
                    if recovered_tail >= _NEAR_DEATH_RECOVER_CANCEL_S or now >= pending["release_at"]:
                        # Transient OCR misread autocorrected before sustaining - discard without cooldown.
                        self._pending_near_death = None
                    return None
                if now >= pending["release_at"]:
                    self._pending_near_death = None
                    self._last_near_death_ts = now
                else:
                    return None
            else:
                if (now - self._last_near_death_ts) < 15.0 or len(self._resources) < 2:
                    return None
                latest = self._resources[-1]
                life_c = latest[1]
                alive = (life_c > 0) if life_c is not None else (_ehp_of(latest) > 0)
                if not alive or (now - latest[0]) > 0.25:
                    return None
                curr_frac = _ehp_frac(latest)
                if curr_frac is None:
                    return None
                peak_frac = _sustained_peak_frac(
                    self._resources, now - _NEAR_DEATH_LOOKBACK_S, now,
                )
                if peak_frac is None:
                    return None
                drop_pct = 100.0 * (peak_frac - curr_frac)
                if drop_pct >= threshold_pct:
                    self._pending_near_death = {
                        "trigger_ts": now,
                        "release_at": now + _NEAR_DEATH_HOLD_S,
                        "confirm_max_frac": max(
                            0.0,
                            peak_frac - (threshold_pct * _NEAR_DEATH_CONFIRM_HYSTERESIS) / 100.0,
                        ),
                    }
                return None
        return self.freeze(trigger_ts, kind="near_death")

    def freeze(
        self,
        end_ts: float,
        *,
        kind: str = "death",
        character: str = "",
        area_name: str = "",
        area_id: str = "",
        area_level: int | None = None,
        zone_seconds: float | None = None,
        logged_at: str = "",
    ) -> tuple[dict, list[tuple[float, bytes]], bytes | None]:
        """Snapshot telemetry + replay frames + latest nameplate into a serializable Death Recap."""
        # Wait briefly so any just-queued replay frame lands in the deque.
        time.sleep(0.01)
        with self._lock:
            cfg = dict(self._cfg)
            window = float(cfg["replay_seconds"])
            res_copy = list(self._resources)
            ev_copy = list(self._events)
            buffs_copy = deepcopy(self._active_buffs)
            debuffs_copy = deepcopy(self._active_debuffs)
            flasks_copy = deepcopy(self._flask_state)
            charms_copy = deepcopy(self._charm_state)
            skills_copy = deepcopy(self._skill_state)
            replay_start = end_ts - window - 0.25
            replay_end = end_ts + (0.20 if kind == "death" else 0.75)
            frames = [
                (round(ts - end_ts, 3), jpeg)
                for ts, jpeg in self._replay_frames
                if replay_start <= ts <= replay_end
            ]
            nameplate_jpeg = None
            for ts, np_jpeg in reversed(self._nameplates):
                if (end_ts - ts) <= 3.0:
                    nameplate_jpeg = np_jpeg
                    break
            if kind == "death":
                self._pending_near_death = None

        analysis = analyze_telemetry(
            res_copy, ev_copy,
            end_ts=end_ts,
            window_seconds=window,
            active_buffs=buffs_copy,
            active_debuffs=debuffs_copy,
            flask_state=flasks_copy,
            charm_state=charms_copy,
            skill_state=skills_copy,
            kind=kind,
        )

        recap_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        entry = {
            "id": recap_id,
            "kind": kind,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "logged_at": logged_at or datetime.now().strftime("%Y/%m/%d %H:%M:%S"),
            "character": character,
            "area_name": area_name,
            "area_id": area_id,
            "area_level": area_level,
            "zone_seconds": zone_seconds,
            "replay_frame_count": len(frames),
            "has_replay": bool(frames),
            "has_nameplate": nameplate_jpeg is not None,
            "has_panel": False,
            "poe_summary": None,
            **analysis,
        }
        return entry, frames, nameplate_jpeg


def _write_replay_bin(path: Path, frames: list[tuple[float, bytes]]) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as fh:
        fh.write(_REPLAY_MAGIC)
        fh.write(struct.pack("<I", len(frames)))
        for t_rel, jpeg in frames:
            fh.write(struct.pack("<dI", float(t_rel), len(jpeg)))
            fh.write(jpeg)
    os.replace(tmp, path)


def _read_replay_bin(path: Path) -> list[tuple[float, bytes]]:
    if not path.is_file():
        return []
    frames = []
    try:
        data = path.read_bytes()
        if len(data) < 12 or data[:8] != _REPLAY_MAGIC:
            return []
        count, = struct.unpack_from("<I", data, 8)
        offset = 12
        for _ in range(count):
            if offset + 12 > len(data):
                break
            t_rel, length = struct.unpack_from("<dI", data, offset)
            offset += 12
            if offset + length > len(data):
                break
            frames.append((t_rel, data[offset:offset + length]))
            offset += length
    except OSError:
        return []
    return frames


class DeathRecapStore:
    """Persist death recaps, replay clips, and PoE2 scraped summaries on disk."""

    def __init__(self, root_dir: str | Path | None = None, *, max_saved: int = 30):
        self.root = Path(root_dir) if root_dir is not None else Path(APP_DIR) / "death_recaps"
        self.index_path = self.root / "index.json"
        self.max_saved = max(5, int(max_saved))
        self._lock = threading.Lock()
        self._entries: list[dict] = self._load_index()

    def _load_index(self) -> list[dict]:
        if not self.index_path.is_file():
            return []
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict) and item.get("id")]
        except (OSError, json.JSONDecodeError, ValueError):
            pass
        return []

    def _save_index_locked(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._entries, indent=2), encoding="utf-8")
        os.replace(tmp, self.index_path)

    def set_max_saved(self, max_saved: int) -> None:
        with self._lock:
            self.max_saved = max(5, int(max_saved))
            self._prune_locked()
            self._save_index_locked()

    def _prune_locked(self) -> None:
        while len(self._entries) > self.max_saved:
            dropped = self._entries.pop()
            clip_dir = self.root / str(dropped.get("id", ""))
            if clip_dir.is_dir():
                shutil.rmtree(clip_dir, ignore_errors=True)

    def list_entries(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._entries)

    def get_entry(self, recap_id: str) -> dict | None:
        with self._lock:
            for item in self._entries:
                if item.get("id") == recap_id:
                    return deepcopy(item)
        return None

    def save_recap(
        self,
        entry: dict,
        frames: list[tuple[float, bytes]] | None = None,
        nameplate_jpeg: bytes | None = None,
    ) -> dict:
        recap_id = str(entry["id"])
        clip_dir = self.root / recap_id
        with self._lock:
            if frames or nameplate_jpeg:
                clip_dir.mkdir(parents=True, exist_ok=True)
            if frames:
                _write_replay_bin(clip_dir / "replay.bin", frames)
                entry["has_replay"] = True
                entry["replay_frame_count"] = len(frames)
            if nameplate_jpeg:
                (clip_dir / "nameplate.jpg").write_bytes(nameplate_jpeg)
                entry["has_nameplate"] = True
            self._entries.insert(0, deepcopy(entry))
            self._prune_locked()
            self._save_index_locked()
        return deepcopy(entry)

    def enrich_poe_summary(
        self,
        recap_id: str,
        poe_summary: dict,
        *,
        panel_jpeg: bytes | None = None,
        attacker: dict | None = None,
    ) -> dict | None:
        with self._lock:
            target = next((item for item in self._entries if item.get("id") == recap_id), None)
            if target is None:
                return None
            existing = target.get("poe_summary") or {}
            merged = dict(existing)
            if poe_summary:
                for key in ("total_damage", "window_seconds", "hits_taken", "scraped_at"):
                    if poe_summary.get(key) is not None:
                        merged[key] = poe_summary[key]
                if poe_summary.get("elements"):
                    merged["elements"] = dict(poe_summary["elements"])
                if poe_summary.get("mitigation_pct"):
                    merged["mitigation_pct"] = dict(poe_summary["mitigation_pct"])
                merged.setdefault("attackers", list(existing.get("attackers", ())))
            if attacker and attacker.get("name"):
                attackers = list(merged.get("attackers", ()))
                if not any(a.get("name", "").casefold() == attacker["name"].casefold() for a in attackers):
                    attackers.append(attacker)
                merged["attackers"] = attackers
            target["poe_summary"] = merged
            if panel_jpeg:
                clip_dir = self.root / recap_id
                clip_dir.mkdir(parents=True, exist_ok=True)
                (clip_dir / "panel.jpg").write_bytes(panel_jpeg)
                target["has_panel"] = True
            self._save_index_locked()
            return deepcopy(target)

    def update_metadata(self, recap_id: str, **fields) -> dict | None:
        with self._lock:
            target = next((item for item in self._entries if item.get("id") == recap_id), None)
            if target is None:
                return None
            for key, value in fields.items():
                if value not in (None, ""):
                    target[key] = value
            self._save_index_locked()
            return deepcopy(target)

    def load_replay(self, recap_id: str) -> list[tuple[float, bytes]]:
        return _read_replay_bin(self.root / recap_id / "replay.bin")

    def load_nameplate(self, recap_id: str) -> bytes | None:
        path = self.root / recap_id / "nameplate.jpg"
        try:
            return path.read_bytes() if path.is_file() else None
        except OSError:
            return None

    def load_panel(self, recap_id: str) -> bytes | None:
        path = self.root / recap_id / "panel.jpg"
        try:
            return path.read_bytes() if path.is_file() else None
        except OSError:
            return None

    def delete_recap(self, recap_id: str) -> bool:
        with self._lock:
            before = len(self._entries)
            self._entries = [item for item in self._entries if item.get("id") != recap_id]
            if len(self._entries) == before:
                return False
            clip_dir = self.root / recap_id
            if clip_dir.is_dir():
                shutil.rmtree(clip_dir, ignore_errors=True)
            self._save_index_locked()
            return True

    def clear_all(self) -> None:
        with self._lock:
            for item in self._entries:
                clip_dir = self.root / str(item.get("id", ""))
                if clip_dir.is_dir():
                    shutil.rmtree(clip_dir, ignore_errors=True)
            self._entries.clear()
            self._save_index_locked()


def summarize_death_history(entries: list[dict], *, character: str = "", kind: str = "death") -> dict:
    """Aggregate build-weakness statistics across saved death recaps."""
    filtered = [
        e for e in entries
        if (not kind or kind == "all" or e.get("kind", "death") == kind)
        and (not character or character == "All characters" or (e.get("character") or "") == character)
    ]
    total = len(filtered)
    elem_totals = {e: 0 for e in DAMAGE_ELEMENTS}
    elem_mits: dict[str, list[int]] = {e: [] for e in DAMAGE_ELEMENTS}
    patterns = Counter()
    debuffs = Counter()
    areas = Counter()
    attackers = Counter()
    unused_flask = 0
    empty_flask = 0
    empty_charm = 0
    scraped_count = 0
    hits_list = []

    for e in filtered:
        patterns[pattern_from_entry(e)] += 1
        area = e.get("area_name") or "Unknown area"
        areas[area] += 1
        for d in e.get("debuffs", ()):
            if d.get("name"):
                debuffs[d["name"]] += 1
        audit = e.get("defense_audit") or {}
        if audit.get("unused_life_flask"):
            unused_flask += 1
        if audit.get("empty_life_flask"):
            empty_flask += 1
        if audit.get("empty_charm"):
            empty_charm += 1
        poe = e.get("poe_summary")
        if isinstance(poe, dict) and poe.get("elements"):
            scraped_count += 1
            for elem in DAMAGE_ELEMENTS:
                amt = int(poe["elements"].get(elem, 0) or 0)
                if amt > 0:
                    elem_totals[elem] += amt
                    mit = (poe.get("mitigation_pct") or {}).get(elem)
                    if mit is not None:
                        elem_mits[elem].append(int(mit))
            if poe.get("hits_taken") is not None:
                hits_list.append(int(poe["hits_taken"]))
            for att in poe.get("attackers", ()):
                if att.get("name"):
                    attackers[att["name"]] += 1

    grand_dmg = sum(elem_totals.values())
    element_shares = {
        elem: {
            "total": elem_totals[elem],
            "share_pct": round(100.0 * elem_totals[elem] / grand_dmg, 1) if grand_dmg > 0 else 0.0,
            "avg_mitigation_pct": round(sum(elem_mits[elem]) / len(elem_mits[elem]), 1) if elem_mits[elem] else None,
        }
        for elem in DAMAGE_ELEMENTS
    }
    return {
        "total_entries": total,
        "scraped_count": scraped_count,
        "avg_hits": round(sum(hits_list) / len(hits_list), 1) if hits_list else None,
        "element_shares": element_shares,
        "patterns": patterns.most_common(6),
        "top_debuffs": debuffs.most_common(8),
        "top_areas": areas.most_common(6),
        "top_attackers": attackers.most_common(6),
        "unused_life_flask_pct": round(100.0 * unused_flask / total, 1) if total else 0.0,
        "empty_life_flask_pct": round(100.0 * empty_flask / total, 1) if total else 0.0,
        "empty_charm_pct": round(100.0 * empty_charm / total, 1) if total else 0.0,
    }


def interpolate_curve_at(curve: list[dict], t_rel: float) -> dict | None:
    """Return the latest telemetry sample at or before t_rel."""
    if not curve:
        return None
    best = curve[0]
    for point in curve:
        if point["t"] <= t_rel + 0.001:
            best = point
        else:
            break
    return best


def _load_export_font(size: int, *, bold: bool = False):
    candidates = (
        ("segoeuib.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "DejaVuSans.ttf")
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _render_annotated_frame(entry: dict, t_rel: float, jpeg_bytes: bytes) -> Image.Image:
    """Stamp a compact synced HP/ES/Mana & PoE2 damage footer onto a replay frame."""
    frame = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
    fw, fh = frame.size
    bar_h = 56
    canvas = Image.new("RGB", (fw, fh + bar_h), (14, 13, 18))
    canvas.paste(frame, (0, 0))
    draw = ImageDraw.Draw(canvas)
    f_bold = _load_export_font(13, bold=True)
    f_small = _load_export_font(11)

    # Top-left timestamp pill.
    stamp = "FATAL" if abs(t_rel) < 0.05 and entry.get("kind") == "death" else f"{t_rel:+.2f}s"
    pill_color = (155, 28, 28) if abs(t_rel) < 0.15 else (18, 17, 24)
    draw.rectangle([8, 8, 92, 30], fill=pill_color, outline=(190, 145, 78))
    draw.text((16, 12), stamp, fill=(250, 242, 232), font=f_bold)

    # Bottom synced Life / ES / Mana strip.
    point = interpolate_curve_at(entry.get("curve", ()), t_rel)
    y0 = fh + 6
    if point:
        for idx, (label, cur_k, max_k, col) in enumerate((
            ("Life", "life", "max_life", (218, 36, 36)),
            ("ES", "shield", "max_shield", (78, 210, 242)),
            ("Mana", "mana", "max_mana", (46, 128, 238)),
        )):
            cur, mx = point.get(cur_k), point.get(max_k)
            bx = 10 + idx * 145
            bw = 136
            draw.rectangle([bx, y0, bx + bw, y0 + 18], fill=(28, 26, 36), outline=(60, 54, 68))
            if cur is not None and mx and mx > 0:
                frac = max(0.0, min(1.0, cur / mx))
                draw.rectangle([bx + 1, y0 + 1, bx + 1 + int((bw - 2) * frac), y0 + 17], fill=col)
                txt = f"{label} {cur}/{mx}"
            else:
                txt = f"{label} -"
            draw.text((bx + 6, y0 + 2), txt, fill=(248, 244, 240), font=f_small)

    # Footer metadata line (Area, Pattern, PoE2 summary if present).
    parts = []
    if entry.get("character"):
        parts.append(entry["character"])
    if entry.get("area_name"):
        lvl = f" (Lv {entry['area_level']})" if entry.get("area_level") else ""
        parts.append(f"{entry['area_name']}{lvl}")
    shown_pattern = pattern_from_entry(entry)
    if shown_pattern and shown_pattern != "Unknown":
        parts.append(shown_pattern)
    poe = entry.get("poe_summary")
    if isinstance(poe, dict) and poe.get("total_damage") is not None:
        elems = [
            f"{amt} {ELEMENT_LABELS[e][:4]}"
            for e in DAMAGE_ELEMENTS
            if (amt := int((poe.get("elements") or {}).get(e, 0) or 0)) > 0
        ]
        summary_str = " + ".join(elems) if elems else f"{poe['total_damage']} dmg"
        if poe.get("hits_taken") is not None:
            summary_str += f" ({poe['hits_taken']} hits)"
        parts.append(summary_str)
    draw.text((10, fh + 31), "  ·  ".join(parts)[:108], fill=(212, 198, 178), font=f_small)
    return canvas


def export_recap_gif(entry: dict, frames: list[tuple[float, bytes]], output_path: str | Path) -> Path:
    """Export the replay + synced HP/ES overlay as a compact animated GIF for Discord."""
    if not frames:
        raise ValueError("No replay frames are saved for this recap.")
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Keep GIF size reasonable by capping at <= 48 frames while preserving the fatal finish.
    step = max(1, math.ceil(len(frames) / 48))
    selected = frames[::step]
    if selected[-1] != frames[-1]:
        selected.append(frames[-1])

    rendered = []
    durations = []
    for idx, (t_rel, jpeg) in enumerate(selected):
        img = _render_annotated_frame(entry, t_rel, jpeg)
        rendered.append(img.convert("P", palette=Image.ADAPTIVE, colors=160))
        if idx + 1 < len(selected):
            dt_ms = round((selected[idx + 1][0] - t_rel) * 1000)
            durations.append(max(50, min(500, dt_ms)))
        else:
            durations.append(1200)

    rendered[0].save(
        out,
        save_all=True,
        append_images=rendered[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    return out


def export_recap_png(entry: dict, frames: list[tuple[float, bytes]], output_path: str | Path) -> Path:
    """Export a single high-signal PNG summary card (key fatal frame + breakdown)."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if frames:
        target_t = float(entry.get("fatal_t_rel", 0.0))
        key_t, key_jpeg = min(frames, key=lambda item: abs(item[0] - target_t))
        card = _render_annotated_frame(entry, key_t, key_jpeg)
    else:
        card = Image.new("RGB", (REPLAY_WIDTH, 220), (16, 15, 22))
        draw = ImageDraw.Draw(card)
        f_bold = _load_export_font(16, bold=True)
        f_small = _load_export_font(12)
        title = f"{entry.get('character') or 'VaalAuras'} - {entry.get('area_name') or 'Death Recap'}"
        draw.text((16, 16), title, fill=(242, 212, 156), font=f_bold)
        draw.text((16, 48), f"Pattern: {pattern_from_entry(entry)}  ·  EHP Lost: {entry.get('total_ehp_lost', 0)}",
                  fill=(230, 224, 218), font=f_small)
        audit = entry.get("defense_audit") or {}
        lines = (
            audit.get("flask_notes", ())[:2]
            + audit.get("charm_notes", ())[:2]
            + [f"Expired: {b['name']} ({b['t_rel']:.1f}s)" for b in audit.get("expired_buffs", ())[:2]]
        )
        for i, line in enumerate(lines):
            draw.text((16, 82 + i * 20), f"• {line}", fill=(205, 198, 192), font=f_small)
    card.save(out, format="PNG")
    return out
