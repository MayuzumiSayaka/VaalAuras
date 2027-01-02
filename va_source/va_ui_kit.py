"""Reusable Vaal design-system primitives for VaalAuras (Tkinter + 4x PIL + 60fps animations)."""

from contextlib import contextmanager
from functools import lru_cache
import math
import sys
import time
import tkinter as tk
from tkinter import font as tkfont

import numpy as np
from PIL import Image, ImageDraw

from va_assets import open_asset_image, resolve_asset
from va_config import APP_DIR, DATA_DIR
from va_theme import APP_THEMES, APP_THEME_NAMES, AppTheme, get_app_theme, hex_to_rgba

try:
    from PIL import ImageTk
except ImportError:
    ImageTk = None

if sys.platform == "win32":
    import atexit
    import ctypes
    from ctypes import wintypes

_HIRES_TIMER_REFS: int = 0


def acquire_hires_timer() -> bool:
    """Ref-counted Windows 1ms timer resolution so 8ms/120fps animations don't quantize to 32fps."""
    global _HIRES_TIMER_REFS
    if sys.platform != "win32":
        return False
    if _HIRES_TIMER_REFS == 0:
        try:
            if ctypes.windll.winmm.timeBeginPeriod(1) != 0:
                return False
        except Exception:
            return False
    _HIRES_TIMER_REFS += 1
    return True


def release_hires_timer() -> None:
    """Release one reference to Windows 1ms timer resolution."""
    global _HIRES_TIMER_REFS
    if sys.platform != "win32" or _HIRES_TIMER_REFS <= 0:
        return
    _HIRES_TIMER_REFS -= 1
    if _HIRES_TIMER_REFS == 0:
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass


if sys.platform == "win32":
    def _cleanup_hires_timer():
        global _HIRES_TIMER_REFS
        if _HIRES_TIMER_REFS > 0:
            _HIRES_TIMER_REFS = 0
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass

    atexit.register(_cleanup_hires_timer)

_UI_CORNERS: str = "rounded"
_FONT_CACHE: dict[tuple[int, int, str], tkfont.Font] = {}
_TEXT_WIDTH_CACHE: dict[tuple[int, int, bool, str], int] = {}
_FONT_BOUND_ROOTS: set[int] = set()
_FROZEN_HWNDS: dict[int, int] = {}
_FROZEN_ROOTS: dict[int, int] = {}


def set_ui_corners(mode: str | None) -> str:
    """Set global UI corner style ('rounded' or 'square') applied across all widgets."""
    global _UI_CORNERS
    _UI_CORNERS = "square" if str(mode or "").strip().lower() == "square" else "rounded"
    return _UI_CORNERS


def get_ui_corners() -> str:
    return _UI_CORNERS


def is_rounded_ui() -> bool:
    return _UI_CORNERS != "square"


def ui_radius(radius: int | float) -> int:
    return 0 if _UI_CORNERS == "square" else max(0, int(round(radius)))


def _resolve_root(master: tk.Misc | None):
    top = None
    if master is not None and hasattr(master, "tk"):
        try:
            if master.winfo_exists():
                top = master.winfo_toplevel()
        except Exception:
            top = None
    if top is None:
        top = getattr(tk, "_default_root", None)
    return top


def _bind_font_cache_cleanup(top) -> int:
    root_id = id(top) if top is not None else 0
    if top is not None and root_id not in _FONT_BOUND_ROOTS:
        _FONT_BOUND_ROOTS.add(root_id)

        def _cleanup(event, rid=root_id, owner=top):
            if event.widget is owner:
                _FONT_BOUND_ROOTS.discard(rid)
                for k in [k for k in _FONT_CACHE if k[0] == rid]:
                    _FONT_CACHE.pop(k, None)
                for k in [k for k in _TEXT_WIDTH_CACHE if k[0] == rid]:
                    _TEXT_WIDTH_CACHE.pop(k, None)
                for k in [k for k in _CORNER_PHOTO_CACHE if k[0] == rid]:
                    _CORNER_PHOTO_CACHE.pop(k, None)

        try:
            top.bind("<Destroy>", _cleanup, add="+")
        except tk.TclError:
            _FONT_BOUND_ROOTS.discard(root_id)
    return root_id


def _get_font(size: int, bold: bool = True, master: tk.Misc | None = None) -> tkfont.Font:
    """Cached Tk Font lookup so widgets never allocate a Win32 HFONT inside _render()."""
    top = _resolve_root(master)
    root_id = _bind_font_cache_cleanup(top)
    weight = "bold" if bold else "normal"
    key = (root_id, int(size), weight)
    f = _FONT_CACHE.get(key)
    if f is not None:
        return f
    if len(_FONT_CACHE) > 96:
        _FONT_CACHE.clear()
        _TEXT_WIDTH_CACHE.clear()
    f = tkfont.Font(root=top, family="Segoe UI", size=int(size), weight=weight)
    _FONT_CACHE[key] = f
    return f


def _measure_text(size: int, bold: bool, text: str, master: tk.Misc | None = None) -> int:
    """Cached text width lookup avoiding repeated Tcl font.measure round-trips."""
    if not text:
        return 0
    top = _resolve_root(master)
    root_id = _bind_font_cache_cleanup(top)
    key = (root_id, int(size), bool(bold), text)
    w = _TEXT_WIDTH_CACHE.get(key)
    if w is not None:
        return w
    f = _get_font(size, bold, top)
    try:
        w = int(f.measure(text))
    except tk.TclError:
        _FONT_CACHE.pop((root_id, int(size), "bold" if bold else "normal"), None)
        f = _get_font(size, bold, top)
        w = int(f.measure(text))
    if len(_TEXT_WIDTH_CACHE) > 2048:
        _TEXT_WIDTH_CACHE.clear()
    _TEXT_WIDTH_CACHE[key] = w
    return w


def rounded_rect_points(
    x0: float, y0: float, x1: float, y1: float, radius: float = 6.0, steps: int = 4,
) -> list[float]:
    """Exact circular-arc polygon vertices (or crisp 4-corner rect when square mode is active)."""
    r_eff = ui_radius(radius)
    if r_eff <= 0:
        return [x0, y0, x1, y0, x1, y1, x0, y1]
    w = max(0.0, float(x1) - float(x0))
    h = max(0.0, float(y1) - float(y0))
    r = max(0.5, min(float(r_eff), w * 0.5, h * 0.5))
    pts: list[float] = []
    corners = (
        (x1 - r, y0 + r, -math.pi * 0.5, 0.0),
        (x1 - r, y1 - r, 0.0, math.pi * 0.5),
        (x0 + r, y1 - r, math.pi * 0.5, math.pi),
        (x0 + r, y0 + r, math.pi, math.pi * 1.5),
    )
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            ang = a0 + (a1 - a0) * (i / steps)
            pts.append(cx + r * math.cos(ang))
            pts.append(cy + r * math.sin(ang))
    return pts


@contextmanager
def freeze_redraw(widget: tk.Misc | None):
    """Re-entrant Win32 WM_SETREDRAW guard for atomic bulk widget rebuilds without partial-paint flashes."""
    if sys.platform != "win32" or widget is None:
        yield
        return
    hwnd = 0
    top_id = 0
    is_top = False
    try:
        if widget.winfo_exists() and widget.winfo_viewable():
            hwnd = widget.winfo_id()
            top = widget.winfo_toplevel()
            top_id = id(top)
            is_top = (widget is top)
    except Exception:
        hwnd = 0
    if not hwnd:
        yield
        return
    # Skip nested child freezes while an ancestor top-level window is already frozen so inner
    # helpers (e.g. _select_settings_tab during _apply_app_theme) never flush half-built UI.
    if (not is_top and _FROZEN_ROOTS.get(top_id, 0) > 0) or _FROZEN_HWNDS.get(hwnd, 0) > 0:
        _FROZEN_HWNDS[hwnd] = _FROZEN_HWNDS.get(hwnd, 0) + 1
        try:
            yield
        finally:
            rem = _FROZEN_HWNDS.get(hwnd, 1) - 1
            if rem <= 0:
                _FROZEN_HWNDS.pop(hwnd, None)
            else:
                _FROZEN_HWNDS[hwnd] = rem
        return

    user32 = ctypes.windll.user32
    _FROZEN_HWNDS[hwnd] = 1
    if is_top:
        _FROZEN_ROOTS[top_id] = _FROZEN_ROOTS.get(top_id, 0) + 1
    user32.SendMessageW(hwnd, 0x000B, 0, 0)
    try:
        yield
    finally:
        _FROZEN_HWNDS.pop(hwnd, None)
        if is_top:
            rem_r = _FROZEN_ROOTS.get(top_id, 1) - 1
            if rem_r <= 0:
                _FROZEN_ROOTS.pop(top_id, None)
            else:
                _FROZEN_ROOTS[top_id] = rem_r
        try:
            if widget.winfo_exists():
                widget.update_idletasks()
            user32.SendMessageW(hwnd, 0x000B, 1, 0)
            user32.RedrawWindow(hwnd, None, None, 0x0004 | 0x0001 | 0x0080 | 0x0100)
        except Exception:
            try:
                user32.SendMessageW(hwnd, 0x000B, 1, 0)
            except Exception:
                pass


def ease_out_cubic(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 3


def ease_out_quart(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 4


def mix_hex(color_a: str, color_b: str, weight: float) -> str:
    """Linearly blend two #rrggbb colors; weight=0 returns color_a, weight=1 returns color_b."""
    t = max(0.0, min(1.0, float(weight)))
    ra, ga, ba, _ = hex_to_rgba(color_a)
    rb, gb, bb, _ = hex_to_rgba(color_b)
    r = round(ra + (rb - ra) * t)
    g = round(ga + (gb - ga) * t)
    b = round(ba + (bb - ba) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def optimize_window_resize(window) -> None:
    """Clear Win32 CS_HREDRAW|CS_VREDRAW on Tk window classes so live resizing only paints newly exposed strips."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_cls = user32.GetClassLongPtrW
            set_cls = user32.SetClassLongPtrW
            get_cls.restype = ctypes.c_size_t
            set_cls.restype = ctypes.c_size_t
            get_cls.argtypes = [wintypes.HWND, ctypes.c_int]
            set_cls.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_size_t]
        else:
            get_cls = user32.GetClassLongW
            set_cls = user32.SetClassLongW
            get_cls.restype = wintypes.DWORD
            set_cls.restype = wintypes.DWORD
            get_cls.argtypes = [wintypes.HWND, ctypes.c_int]
            set_cls.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.DWORD]
        hwnds = []
        frame_id = window.wm_frame()
        if frame_id:
            hwnds.append(int(frame_id, 16))
        root_id = window.winfo_id()
        if root_id:
            hwnds.append(int(root_id))
        for child in window.winfo_children():
            if child.winfo_exists():
                cid = child.winfo_id()
                if cid:
                    hwnds.append(int(cid))
                    break
        gcl_style = -26
        redraw_bits = 0x0003  # CS_VREDRAW | CS_HREDRAW
        for hw in hwnds:
            style = get_cls(hw, gcl_style)
            if style & redraw_bits:
                set_cls(hw, gcl_style, style & ~redraw_bits)
    except Exception:
        pass


def apply_dark_titlebar(window, theme: AppTheme | None = None) -> None:
    """Apply Windows DWM immersive dark mode and themed caption color to any Tk window."""
    if sys.platform != "win32":
        return
    resolved = theme or get_app_theme()
    try:
        window.update_idletasks()
        optimize_window_resize(window)
        frame_id = window.wm_frame()
        if not frame_id:
            return
        hwnd = wintypes.HWND(int(frame_id, 16))
        set_attr = ctypes.windll.dwmapi.DwmSetWindowAttribute
    except Exception:
        return
    dark_mode = wintypes.BOOL(True)
    for attr in (20, 19):
        try:
            if set_attr(hwnd, attr, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode)) == 0:
                break
        except Exception:
            pass
    for attr, color in ((35, resolved.panel), (36, resolved.text)):
        try:
            value = wintypes.DWORD(int.from_bytes(bytes.fromhex(color.lstrip("#")), "little"))
            set_attr(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass


def animate_hover(
    widget: tk.Misc,
    *,
    bg_from: str,
    bg_to: str,
    border_from: str | None = None,
    border_to: str | None = None,
    fg_from: str | None = None,
    fg_to: str | None = None,
    duration_ms: int = 120,
    on_frame=None,
) -> None:
    """Attach a smooth 60fps cubic-ease hover transition to any Tkinter widget."""
    state = {"t": 0.0, "target": 0.0, "job": None, "last": 0.0}

    def _apply(val: float):
        if not widget.winfo_exists():
            return
        if callable(on_frame):
            on_frame(val)
            return
        kw = {"bg": mix_hex(bg_from, bg_to, val)}
        if border_from and border_to:
            kw["highlightbackground"] = mix_hex(border_from, border_to, val)
        if fg_from and fg_to:
            kw["fg"] = mix_hex(fg_from, fg_to, val)
        try:
            widget.configure(**kw)
        except tk.TclError:
            pass

    def _step():
        state["job"] = None
        if not widget.winfo_exists():
            return
        now = time.perf_counter()
        dt = max(0.004, min(0.05, now - state["last"]))
        state["last"] = now
        rate = dt / max(0.04, duration_ms / 1000.0)
        cur = state["t"]
        tgt = state["target"]
        if cur < tgt:
            cur = min(tgt, cur + rate)
        else:
            cur = max(tgt, cur - rate)
        state["t"] = cur
        _apply(ease_out_cubic(cur) if tgt > 0.5 else 1.0 - ease_out_cubic(1.0 - cur))
        if abs(cur - tgt) > 0.005:
            state["job"] = widget.after(16, _step)

    def _go(target: float):
        if not widget.winfo_exists():
            return
        try:
            if widget.cget("state") == "disabled":
                return
        except tk.TclError:
            pass
        state["target"] = target
        if not widget.winfo_ismapped():
            state["t"] = target
            _apply(target)
            return
        if state["job"] is None:
            state["last"] = time.perf_counter()
            state["job"] = widget.after(16, _step)

    def _cancel(event):
        if event.widget is widget and state["job"] is not None:
            try:
                widget.after_cancel(state["job"])
            except tk.TclError:
                pass
            state["job"] = None

    widget.bind("<Enter>", lambda _e: _go(1.0), add="+")
    widget.bind("<Leave>", lambda _e: _go(0.0), add="+")
    widget.bind("<Destroy>", _cancel, add="+")


@lru_cache(maxsize=32)
def load_theme_logo_icon(theme_name: str, size: int) -> Image.Image | None:
    """Load the static transparent eye/emblem PNG for a theme (no animation, crisp LANCZOS)."""
    spec = APP_THEMES.get(theme_name)
    if spec is None or not spec.logo_file:
        return None
    path = resolve_asset(spec.logo_file, DATA_DIR, APP_DIR)
    if not path:
        return None
    try:
        with open_asset_image(path) as src:
            img = src.convert("RGBA")
        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)
        if theme_name == "Modern":
            from PIL import ImageEnhance
            img = ImageEnhance.Brightness(img).enhance(1.22)
        return img.resize((size, size), Image.Resampling.LANCZOS)
    except Exception:
        return None


def extract_brand_glyph(img: Image.Image) -> Image.Image:
    """Convert opaque solid-background brand icons into crisp pure-white transparent RGBA glyphs."""
    rgba = img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.float32)
    h, w = arr.shape[:2]
    corners = np.array([arr[0, 0], arr[0, w - 1], arr[h - 1, 0], arr[h - 1, w - 1]], dtype=np.float32)
    # Already has transparent corners -> keep intact, just normalize tight bbox.
    if float(corners[:, 3].min()) < 32.0:
        bbox = rgba.getbbox()
        return rgba.crop(bbox) if bbox else rgba

    bg = np.median(corners[:, :3], axis=0)
    rgb = arr[:, :, :3]
    dist = np.linalg.norm(rgb - bg[None, None, :], axis=2)
    max_dist = max(45.0, float(np.linalg.norm(np.array([255.0, 255.0, 255.0]) - bg)))
    # Smooth anti-aliased alpha extraction; preserves interior cutouts (Twitch/Discord eyes).
    alpha = np.clip((dist - 22.0) / max(18.0, max_dist - 36.0), 0.0, 1.0)
    alpha = np.power(alpha, 0.85) * 255.0
    out = np.zeros((h, w, 4), dtype=np.uint8)
    out[:, :, :3] = 255
    out[:, :, 3] = np.clip(np.round(alpha), 0, 255).astype(np.uint8)
    clean = Image.fromarray(out, "RGBA")
    bbox = clean.getbbox()
    return clean.crop(bbox) if bbox else clean


def _draw_vector_glyph(draw: ImageDraw.ImageDraw, name: str, s: int, ink: tuple[int, int, int, int]) -> None:
    """Draw a crisp geometric icon inside a square canvas of size s (typically 4x supersampled)."""
    w = max(3, round(s * 0.09))
    thin = max(2, round(s * 0.075))
    cx = s / 2.0
    cy = s / 2.0
    p = s * 0.16

    if name == "bars":
        for idx, frac in enumerate((0.86, 0.66, 0.96)):
            y0 = s * (0.20 + idx * 0.24)
            y1 = y0 + s * 0.14
            x0 = p
            x1 = p + (s - 2 * p) * frac
            draw.rounded_rectangle((x0, y0, x1, y1), radius=max(2, round(s * 0.05)), fill=ink)
    elif name == "skills":
        pts = [
            (s * 0.56, s * 0.12),
            (s * 0.24, s * 0.54),
            (s * 0.49, s * 0.54),
            (s * 0.42, s * 0.88),
            (s * 0.76, s * 0.44),
            (s * 0.51, s * 0.44),
        ]
        draw.polygon(pts, fill=ink)
    elif name == "buffs":
        pts = [
            (cx, s * 0.14),
            (s * 0.80, s * 0.25),
            (s * 0.77, s * 0.56),
            (cx, s * 0.86),
            (s * 0.23, s * 0.56),
            (s * 0.20, s * 0.25),
        ]
        draw.polygon(pts, outline=ink, width=w)
        draw.line([(s * 0.36, s * 0.50), (s * 0.47, s * 0.62), (s * 0.66, s * 0.39)], fill=ink, width=w, joint="curve")
    elif name == "debuffs":
        pts = [(cx, s * 0.15), (s * 0.86, s * 0.82), (s * 0.14, s * 0.82)]
        draw.polygon(pts, outline=ink, width=w)
        draw.line([(cx, s * 0.38), (cx, s * 0.58)], fill=ink, width=w)
        r = max(2, round(s * 0.055))
        draw.ellipse((cx - r, s * 0.68 - r, cx + r, s * 0.68 + r), fill=ink)
    elif name == "utility":
        draw.line([(s * 0.37, s * 0.15), (s * 0.63, s * 0.15)], fill=ink, width=w)
        pts = [
            (s * 0.42, s * 0.17),
            (s * 0.42, s * 0.38),
            (s * 0.21, s * 0.76),
            (s * 0.25, s * 0.84),
            (s * 0.75, s * 0.84),
            (s * 0.79, s * 0.76),
            (s * 0.58, s * 0.38),
            (s * 0.58, s * 0.17),
        ]
        draw.polygon(pts, outline=ink, width=thin)
        draw.polygon([(s * 0.30, s * 0.63), (s * 0.70, s * 0.63), (s * 0.76, s * 0.78), (s * 0.24, s * 0.78)], fill=ink)
    elif name == "sounds":
        pts = [
            (s * 0.16, s * 0.40),
            (s * 0.34, s * 0.40),
            (s * 0.54, s * 0.22),
            (s * 0.54, s * 0.78),
            (s * 0.34, s * 0.60),
            (s * 0.16, s * 0.60),
        ]
        draw.polygon(pts, fill=ink)
        draw.arc((s * 0.48, s * 0.33, s * 0.74, s * 0.67), start=-50, end=50, fill=ink, width=thin)
        draw.arc((s * 0.54, s * 0.22, s * 0.88, s * 0.78), start=-52, end=52, fill=ink, width=thin)
    elif name == "settings":
        r_out = s * 0.34
        r_in = s * 0.24
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            tx = cx + math.cos(rad) * r_out
            ty = cy + math.sin(rad) * r_out
            tr = s * 0.085
            draw.ellipse((tx - tr, ty - tr, tx + tr, ty + tr), fill=ink)
        draw.ellipse((cx - r_in, cy - r_in, cx + r_in, cy + r_in), outline=ink, width=w)
        r_core = s * 0.11
        draw.ellipse((cx - r_core, cy - r_core, cx + r_core, cy + r_core), fill=(0, 0, 0, 0))
    elif name == "keybinds":
        draw.rounded_rectangle((s * 0.14, s * 0.24, s * 0.86, s * 0.76), radius=round(s * 0.11), outline=ink, width=w)
        for kx in (0.28, 0.44, 0.60, 0.72):
            draw.rectangle((s * kx - thin * 0.7, s * 0.40, s * kx + thin * 0.7, s * 0.48), fill=ink)
        draw.line([(s * 0.30, s * 0.62), (s * 0.70, s * 0.62)], fill=ink, width=w)
    elif name == "detection":
        draw.rounded_rectangle((s * 0.14, s * 0.18, s * 0.86, s * 0.68), radius=round(s * 0.09), outline=ink, width=w)
        draw.line([(cx, s * 0.68), (cx, s * 0.82)], fill=ink, width=w)
        draw.line([(s * 0.32, s * 0.82), (s * 0.68, s * 0.82)], fill=ink, width=w)
    elif name == "pulse":
        pts = [
            (s * 0.10, cy),
            (s * 0.30, cy),
            (s * 0.41, s * 0.22),
            (s * 0.56, s * 0.78),
            (s * 0.68, s * 0.42),
            (s * 0.76, cy),
            (s * 0.90, cy),
        ]
        draw.line(pts, fill=ink, width=w, joint="curve")
    elif name == "play":
        draw.polygon([(s * 0.28, s * 0.20), (s * 0.80, cy), (s * 0.28, s * 0.80)], fill=ink)
    elif name == "stop":
        draw.rounded_rectangle((s * 0.24, s * 0.24, s * 0.76, s * 0.76), radius=round(s * 0.08), fill=ink)
    elif name == "snap":
        # Crisp tilted diagonal horseshoe magnet
        tmp = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        td.arc((s * 0.22, s * 0.24, s * 0.78, s * 0.82), start=0, end=180, fill=ink, width=w)
        lx = s * 0.22 + w * 0.48
        rx = s * 0.78 - w * 0.48
        td.line([(lx, s * 0.28), (lx, s * 0.54)], fill=ink, width=w)
        td.line([(rx, s * 0.28), (rx, s * 0.54)], fill=ink, width=w)
        cap_h = max(3, round(s * 0.13))
        td.rounded_rectangle((lx - w * 0.65, s * 0.18, lx + w * 0.65, s * 0.18 + cap_h), radius=2, fill=ink)
        td.rounded_rectangle((rx - w * 0.65, s * 0.18, rx + w * 0.65, s * 0.18 + cap_h), radius=2, fill=ink)
        rot = tmp.rotate(-35, resample=Image.Resampling.BICUBIC)
        draw._image.alpha_composite(rot)
    elif name == "reset":
        draw.arc((s * 0.18, s * 0.18, s * 0.82, s * 0.82), start=35, end=325, fill=ink, width=w)
        draw.polygon([(s * 0.80, s * 0.12), (s * 0.90, s * 0.42), (s * 0.58, s * 0.36)], fill=ink)
    elif name == "collapse":
        draw.line([(s * 0.62, s * 0.24), (s * 0.36, cy), (s * 0.62, s * 0.76)], fill=ink, width=w, joint="curve")
    elif name == "expand":
        draw.line([(s * 0.38, s * 0.24), (s * 0.64, cy), (s * 0.38, s * 0.76)], fill=ink, width=w, joint="curve")
    elif name == "globe":
        pad = max(2, round(s * 0.10))
        draw.ellipse((pad, pad, s - pad - 1, s - pad - 1), outline=ink, width=w)
        rx = (s - 2 * pad) * 0.24
        draw.ellipse((cx - rx, pad, cx + rx, s - pad - 1), outline=ink, width=thin)
        draw.line([(pad + 1, cy), (s - pad - 2, cy)], fill=ink, width=thin)
    elif name == "check":
        draw.line([(s * 0.22, s * 0.52), (s * 0.42, s * 0.72), (s * 0.78, s * 0.28)], fill=ink, width=w, joint="curve")
    elif name == "search":
        r = s * 0.27
        ox, oy = s * 0.43, s * 0.43
        draw.ellipse((ox - r, oy - r, ox + r, oy + r), outline=ink, width=w)
        draw.line([(ox + r * 0.72, oy + r * 0.72), (s * 0.84, s * 0.84)], fill=ink, width=w)
    elif name == "chevron_down":
        draw.line([(s * 0.24, s * 0.38), (cx, s * 0.64), (s * 0.76, s * 0.38)], fill=ink, width=w, joint="curve")
    elif name == "chevron_up":
        draw.line([(s * 0.24, s * 0.62), (cx, s * 0.36), (s * 0.76, s * 0.62)], fill=ink, width=w, joint="curve")


@lru_cache(maxsize=256)
def render_vector_icon(name: str, size: int, color: str) -> Image.Image:
    """Return a 4x-supersampled transparent RGBA vector icon PIL image."""
    scale = 4
    s = max(12, int(size)) * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    _draw_vector_glyph(draw, name, s, hex_to_rgba(color, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def _render_nav_badge_cached(
    name: str, size: int, accent_hex: str, surface_hex: str, active: bool, pad_right: int, corners: str,
) -> Image.Image:
    scale = 4
    s = max(16, int(size)) * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fill_hex = mix_hex(surface_hex, accent_hex, 0.26 if active else 0.15)
    rim_hex = mix_hex(surface_hex, accent_hex, 0.68 if active else 0.42)
    glyph_hex = mix_hex(accent_hex, "#ffffff", 0.28 if active else 0.14)
    rad = 0 if corners == "square" else round(s * 0.24)
    if rad > 0:
        draw.rounded_rectangle(
            (2, 2, s - 3, s - 3),
            radius=rad,
            fill=hex_to_rgba(fill_hex, 255),
            outline=hex_to_rgba(rim_hex, 255),
            width=scale,
        )
    else:
        draw.rectangle(
            (2, 2, s - 3, s - 3),
            fill=hex_to_rgba(fill_hex, 255),
            outline=hex_to_rgba(rim_hex, 255),
            width=scale,
        )
    glyph_s = round(s * 0.62)
    glyph = Image.new("RGBA", (glyph_s, glyph_s), (0, 0, 0, 0))
    _draw_vector_glyph(ImageDraw.Draw(glyph), name, glyph_s, hex_to_rgba(glyph_hex, 255))
    off = (s - glyph_s) // 2
    img.alpha_composite(glyph, (off, off))
    resized = img.resize((size, size), Image.Resampling.LANCZOS)
    if pad_right > 0:
        padded = Image.new("RGBA", (size + pad_right, size), (0, 0, 0, 0))
        padded.alpha_composite(resized, (0, 0))
        return padded
    return resized


def render_nav_badge_icon(
    name: str, size: int, accent_hex: str, surface_hex: str, active: bool = False, pad_right: int = 0,
) -> Image.Image:
    """Render a tinted icon badge for navigation rail items (obeys global rounded/square corners)."""
    return _render_nav_badge_cached(name, size, accent_hex, surface_hex, active, pad_right, _UI_CORNERS)


@lru_cache(maxsize=64)
def render_status_dot(size: int, color_hex: str, bg_hex: str) -> Image.Image:
    """Render a smooth 4x-supersampled anti-aliased status circle."""
    scale = 4
    s = max(8, int(size)) * scale
    img = Image.new("RGBA", (s, s), hex_to_rgba(bg_hex, 255))
    draw = ImageDraw.Draw(img)
    pad = scale
    draw.ellipse((pad, pad, s - pad - 1, s - pad - 1), fill=hex_to_rgba(color_hex, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def render_tinted_glass_social_button(
    width: int,
    height: int,
    accent_hex: str,
    base_hex: str,
    glyph_img: Image.Image | None,
    *,
    hovered: bool = False,
    backdrop_crop: Image.Image | None = None,
) -> Image.Image:
    """Render a genuine translucent tinted-glass rounded squircle seamlessly over the header banner."""
    scale = 4
    w, h = max(20, int(width)), max(20, int(height))
    sw, sh = w * scale, h * scale

    if backdrop_crop is not None:
        base = backdrop_crop.convert("RGBA").resize((sw, sh), Image.Resampling.BILINEAR)
    else:
        base = Image.new("RGBA", (sw, sh), hex_to_rgba(base_hex, 255))

    overlay = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    fill_hex = mix_hex(base_hex, accent_hex, 0.42 if hovered else 0.27)
    rim_hex = mix_hex(accent_hex, "#ffffff", 0.36 if hovered else 0.16)
    spec_hex = mix_hex(accent_hex, "#ffffff", 0.62)
    rad = 0 if _UI_CORNERS == "square" else round(min(sw, sh) * 0.25)
    pad = scale // 2

    fill_alpha = 222 if hovered else 192
    if rad > 0:
        draw.rounded_rectangle(
            (pad, pad, sw - pad - 1, sh - pad - 1),
            radius=rad,
            fill=hex_to_rgba(fill_hex, fill_alpha),
            outline=hex_to_rgba(rim_hex, 245 if hovered else 210),
            width=scale,
        )
        draw.line(
            [(rad, pad + scale), (sw - rad, pad + scale)],
            fill=hex_to_rgba(spec_hex, 105 if hovered else 65),
            width=max(2, scale // 2),
        )
    else:
        draw.rectangle(
            (pad, pad, sw - pad - 1, sh - pad - 1),
            fill=hex_to_rgba(fill_hex, fill_alpha),
            outline=hex_to_rgba(rim_hex, 245 if hovered else 210),
            width=scale,
        )

    base.alpha_composite(overlay)

    if glyph_img is not None:
        clean = extract_brand_glyph(glyph_img)
        max_glyph = round(min(sw, sh) * 0.52)
        ratio = min(max_glyph / max(1, clean.width), max_glyph / max(1, clean.height))
        gw = max(1, round(clean.width * ratio))
        gh = max(1, round(clean.height * ratio))
        g = clean.resize((gw, gh), Image.Resampling.LANCZOS)
        gx = (sw - gw) // 2
        gy = (sh - gh) // 2
        base.alpha_composite(g, (gx, gy))

    return base.resize((w, h), Image.Resampling.LANCZOS)


def render_rounded_pill_on_backdrop(
    width: int,
    height: int,
    fill_hex: str,
    rim_hex: str,
    backdrop_crop: Image.Image | None,
    *,
    outer_bg: str = "#100d0e",
    alpha: int = 216,
    radius: int | None = None,
) -> Image.Image:
    """Render a smooth 4x rounded pill composited seamlessly over an optional header artwork crop."""
    scale = 2
    w, h = max(8, int(width)), max(8, int(height))
    sw, sh = w * scale, h * scale
    if backdrop_crop is not None:
        base = backdrop_crop.convert("RGBA").resize((sw, sh), Image.Resampling.BILINEAR)
    else:
        base = Image.new("RGBA", (sw, sh), hex_to_rgba(outer_bg, 255))
    overlay = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    rad = 0 if _UI_CORNERS == "square" else ((radius * scale) if radius is not None else (sh // 2))
    pad = max(1, scale // 2)
    if rad > 0:
        draw.rounded_rectangle(
            (pad, pad, sw - pad - 1, sh - pad - 1),
            radius=min(rad, sh // 2),
            fill=hex_to_rgba(fill_hex, alpha),
            outline=hex_to_rgba(rim_hex, 235),
            width=scale,
        )
    else:
        draw.rectangle(
            (pad, pad, sw - pad - 1, sh - pad - 1),
            fill=hex_to_rgba(fill_hex, alpha),
            outline=hex_to_rgba(rim_hex, 235),
            width=scale,
        )
    base.alpha_composite(overlay)
    return base.resize((w, h), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def _render_rounded_corners_sheet(
    rad: int, border_w: int, outer_bg: str, fill_hex: str, border_hex: str,
) -> tuple[Image.Image, int]:
    """Render a tiny 4x-supersampled corner sheet aligned flush to pixel 0 for seamless 9-slice borders."""
    r = max(1, int(rad))
    bw = max(1, int(border_w))
    corner = r + bw + 1
    sz = corner * 2 + 2
    aa = 4
    ssz = sz * aa
    img = Image.new("RGBA", (ssz, ssz), hex_to_rgba(outer_bg, 255))
    # Draw flush at (0, 0, ssz-1, ssz-1) with BOX area-averaging so the 1px straight edge
    # sits 100% on pixel 0 with zero half-pixel blur or Lanczos ringing at the tile seam.
    ImageDraw.Draw(img).rounded_rectangle(
        (0, 0, ssz - 1, ssz - 1),
        radius=r * aa,
        fill=hex_to_rgba(fill_hex, 255),
        outline=hex_to_rgba(border_hex, 255),
        width=bw * aa,
    )
    return img.resize((sz, sz), Image.Resampling.BOX), corner


@lru_cache(maxsize=512)
def _render_rounded_box_cached(
    w: int, h: int, outer_bg: str, fill_hex: str, border_hex: str, radius: int, border_w: int, grad_top: str | None,
) -> Image.Image:
    """Fast 9-slice 4x-corner rounded (or crisp 1x square when radius==0) surface with optional gradient."""
    w_i, h_i = max(2, int(w)), max(2, int(h))
    bw_i = max(1, int(border_w))
    rad_i = min(max(0, int(radius)), min(w_i, h_i) // 2)

    if grad_top is None:
        fill_rgba = hex_to_rgba(fill_hex, 255)
        rim_rgba = hex_to_rgba(border_hex, 255)
        if rad_i == 0:
            img = Image.new("RGBA", (w_i, h_i), fill_rgba)
            ImageDraw.Draw(img).rectangle((0, 0, w_i - 1, h_i - 1), outline=rim_rgba, width=bw_i)
            return img
        corner = rad_i + bw_i + 1
        if w_i > corner * 2 and h_i > corner * 2:
            sheet, c = _render_rounded_corners_sheet(rad_i, bw_i, outer_bg, fill_hex, border_hex)
            sw_s = sheet.width
            img = Image.new("RGBA", (w_i, h_i), fill_rgba)
            draw = ImageDraw.Draw(img)
            # Draw straight 1x border strips along edges between the 4 anti-aliased corners
            for i in range(bw_i):
                draw.line([(c, i), (w_i - c - 1, i)], fill=rim_rgba)
                draw.line([(c, h_i - 1 - i), (w_i - c - 1, h_i - 1 - i)], fill=rim_rgba)
                draw.line([(i, c), (i, h_i - c - 1)], fill=rim_rgba)
                draw.line([(w_i - 1 - i, c), (w_i - 1 - i, h_i - c - 1)], fill=rim_rgba)
            img.paste(sheet.crop((0, 0, c, c)), (0, 0))
            img.paste(sheet.crop((sw_s - c, 0, sw_s, c)), (w_i - c, 0))
            img.paste(sheet.crop((0, sw_s - c, c, sw_s)), (0, h_i - c))
            img.paste(sheet.crop((sw_s - c, sw_s - c, sw_s, sw_s)), (w_i - c, h_i - c))
            return img

    aa = 4 if (w_i * h_i <= 40000) else 2
    sw, sh = w_i * aa, h_i * aa
    img = Image.new("RGBA", (sw, sh), hex_to_rgba(outer_bg, 255))
    pad = max(1, (bw_i * aa) // 2)
    rad = min(rad_i * aa, min(sw, sh) // 2)
    bw = max(1, bw_i * aa)

    if grad_top is not None:
        r0, g0, b0, _ = hex_to_rgba(grad_top, 255)
        r1, g1, b1, _ = hex_to_rgba(fill_hex, 255)
        grad = Image.new("RGBA", (sw, sh), (r1, g1, b1, 255))
        gdraw = ImageDraw.Draw(grad)
        for y in range(sh):
            t = y / max(1.0, float(sh - 1))
            gdraw.line(
                [(0, y), (sw, y)],
                fill=(round(r0 + (r1 - r0) * t), round(g0 + (g1 - g0) * t), round(b0 + (b1 - b0) * t), 255),
            )
        mask = Image.new("L", (sw, sh), 0)
        mdraw = ImageDraw.Draw(mask)
        if rad > 0:
            mdraw.rounded_rectangle((pad, pad, sw - pad - 1, sh - pad - 1), radius=rad, fill=255)
        else:
            mdraw.rectangle((pad, pad, sw - pad - 1, sh - pad - 1), fill=255)
        img.paste(grad, (0, 0), mask)
        draw = ImageDraw.Draw(img)
        if rad > 0:
            draw.rounded_rectangle((pad, pad, sw - pad - 1, sh - pad - 1), radius=rad, outline=hex_to_rgba(border_hex, 255), width=bw)
        else:
            draw.rectangle((pad, pad, sw - pad - 1, sh - pad - 1), outline=hex_to_rgba(border_hex, 255), width=bw)
    else:
        draw = ImageDraw.Draw(img)
        if rad > 0:
            draw.rounded_rectangle(
                (pad, pad, sw - pad - 1, sh - pad - 1),
                radius=rad,
                fill=hex_to_rgba(fill_hex, 255),
                outline=hex_to_rgba(border_hex, 255),
                width=bw,
            )
        else:
            draw.rectangle(
                (pad, pad, sw - pad - 1, sh - pad - 1),
                fill=hex_to_rgba(fill_hex, 255),
                outline=hex_to_rgba(border_hex, 255),
                width=bw,
            )
    return img.resize((w_i, h_i), Image.Resampling.LANCZOS)


def _render_rounded_box_img(
    w: int, h: int, outer_bg: str, fill_hex: str, border_hex: str, radius: int, border_w: int = 1, grad_top: str | None = None,
) -> Image.Image:
    return _render_rounded_box_cached(w, h, outer_bg, fill_hex, border_hex, ui_radius(radius), border_w, grad_top)


@lru_cache(maxsize=256)
def _render_transparent_rounded_pill_cached(
    w: int, h: int, fill_hex: str, border_hex: str, radius: int, border_w: int, fill_alpha: int, border_alpha: int,
) -> Image.Image:
    """4x-supersampled rounded pill on a true transparent RGBA canvas (zero black corner edges over video)."""
    w_i, h_i = max(4, int(w)), max(4, int(h))
    aa = 4
    sw, sh = w_i * aa, h_i * aa
    img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(1, (border_w * aa) // 2)
    rad = min(max(0, int(radius)) * aa, min(sw, sh) // 2)
    bw = max(1, int(border_w) * aa)
    fill_rgba = hex_to_rgba(fill_hex, fill_alpha)
    rim_rgba = hex_to_rgba(border_hex, border_alpha)
    if rad > 0:
        draw.rounded_rectangle((pad, pad, sw - pad - 1, sh - pad - 1), radius=rad, fill=fill_rgba, outline=rim_rgba, width=bw)
    else:
        draw.rectangle((pad, pad, sw - pad - 1, sh - pad - 1), fill=fill_rgba, outline=rim_rgba, width=bw)
    return img.resize((w_i, h_i), Image.Resampling.LANCZOS)


def render_transparent_rounded_pill(
    w: int, h: int, fill_hex: str, border_hex: str, radius: int = 7, border_w: int = 1,
    fill_alpha: int = 224, border_alpha: int = 245,
) -> Image.Image:
    return _render_transparent_rounded_pill_cached(
        w, h, fill_hex, border_hex, ui_radius(radius), border_w, fill_alpha, border_alpha,
    )


_CORNER_PHOTO_CACHE: dict[tuple, tuple] = {}


def _get_corner_photos(
    master: tk.Misc, rad: int, border_w: int, outer_bg: str, fill_hex: str, border_hex: str,
) -> tuple[object, object, object, object, int]:
    """Cached 4x-supersampled tiny corner PhotoImages shared by all RoundedFrames of the same style."""
    top = _resolve_root(master)
    root_id = _bind_font_cache_cleanup(top)
    key = (root_id, int(rad), int(border_w), outer_bg, fill_hex, border_hex)
    cached = _CORNER_PHOTO_CACHE.get(key)
    if cached is not None:
        return cached
    sheet, c = _render_rounded_corners_sheet(rad, border_w, outer_bg, fill_hex, border_hex)
    sw = sheet.width
    owner = top if top is not None else master
    tl = ImageTk.PhotoImage(sheet.crop((0, 0, c, c)), master=owner)
    tr = ImageTk.PhotoImage(sheet.crop((sw - c, 0, sw, c)), master=owner)
    bl = ImageTk.PhotoImage(sheet.crop((0, sw - c, c, sw)), master=owner)
    br = ImageTk.PhotoImage(sheet.crop((sw - c, sw - c, sw, sw)), master=owner)
    res = (tl, tr, bl, br, c)
    if len(_CORNER_PHOTO_CACHE) > 256:
        _CORNER_PHOTO_CACHE.clear()
    _CORNER_PHOTO_CACHE[key] = res
    return res


class RoundedFrame(tk.Frame):
    """Real Tk Frame with native pack/grid auto-sizing AND 0-alloc 9-slice rounded/square borders."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        bg: str,
        border: str,
        outer_bg: str | None = None,
        radius: int = 9,
        border_w: int = 1,
        padx: int = 12,
        pady: int = 10,
        cursor: str = "",
    ):
        self._outer_bg = outer_bg or parent.cget("bg")
        self._fill_bg = bg
        self._border_col = border
        self._radius = int(radius)
        self._border_w = int(border_w)
        self._padx = int(padx)
        self._pady = int(pady)
        self._bg_photo = None
        self._last_size = (0, 0)
        self._painted_corners: str | None = None
        self._painted_style: tuple | None = None
        self._c_items_built = False
        super().__init__(parent, bg=self._fill_bg, padx=padx, pady=pady, bd=0, highlightthickness=0, cursor=cursor)
        self._bg_lbl = tk.Canvas(self, bg=self._fill_bg, bd=0, highlightthickness=0, cursor=cursor)
        self._bg_lbl.place(
            x=-self._padx, y=-self._pady,
            relwidth=1.0, relheight=1.0,
            width=self._padx * 2, height=self._pady * 2,
        )
        tk.Misc.lower(self._bg_lbl)
        self.bind("<Configure>", self._on_resize, add="+")
        self.bind("<Map>", self._on_map, add="+")

    def cget(self, key: str):
        if key in ("bg", "background"):
            return self._fill_bg
        return super().cget(key)

    def __getitem__(self, key: str):
        return self.cget(key)

    def _on_map(self, _event=None):
        if not self.winfo_exists() or not self._bg_lbl.winfo_exists():
            return
        if self._painted_corners != _UI_CORNERS:
            w, h = self.winfo_width(), self.winfo_height()
            if w >= 4 and h >= 4:
                self._last_size = (w, h)
                self._paint(w, h)

    def _on_resize(self, event=None):
        if not self.winfo_exists() or not self._bg_lbl.winfo_exists():
            return
        w = event.width if event is not None else self.winfo_width()
        h = event.height if event is not None else self.winfo_height()
        if w < 4 or h < 4 or ((w, h) == self._last_size and self._painted_corners == _UI_CORNERS):
            return
        self._last_size = (w, h)
        self._paint(w, h)

    def _ensure_items(self):
        if self._c_items_built:
            return
        self._c_items_built = True
        c = self._bg_lbl
        bc = self._border_col
        self._e_top = c.create_rectangle(0, 0, 1, 1, fill=bc, outline="")
        self._e_bot = c.create_rectangle(0, 0, 1, 1, fill=bc, outline="")
        self._e_lft = c.create_rectangle(0, 0, 1, 1, fill=bc, outline="")
        self._e_rgt = c.create_rectangle(0, 0, 1, 1, fill=bc, outline="")
        self._c_tl = c.create_image(0, 0, anchor="nw", state="hidden")
        self._c_tr = c.create_image(0, 0, anchor="ne", state="hidden")
        self._c_bl = c.create_image(0, 0, anchor="sw", state="hidden")
        self._c_br = c.create_image(0, 0, anchor="se", state="hidden")

    def _paint(self, w: int, h: int):
        if not self.winfo_exists() or not self._bg_lbl.winfo_exists():
            return
        try:
            self._painted_corners = _UI_CORNERS
            self._ensure_items()
            cv = self._bg_lbl
            bw = max(1, self._border_w)
            rad = ui_radius(self._radius)
            bc = self._border_col

            if ImageTk is not None and rad > 0:
                tl, tr, bl, br, c = _get_corner_photos(self, rad, bw, self._outer_bg, self._fill_bg, bc)
                if w > c * 2 and h > c * 2:
                    self._bg_photo = (tl, tr, bl, br)
                    style_sig = ("rounded", rad, bw, self._outer_bg, self._fill_bg, bc)
                    cv.coords(self._e_top, c, 0, w - c, bw)
                    cv.coords(self._e_bot, c, h - bw, w - c, h)
                    cv.coords(self._e_lft, 0, c, bw, h - c)
                    cv.coords(self._e_rgt, w - bw, c, w, h - c)
                    cv.coords(self._c_tr, w, 0)
                    cv.coords(self._c_bl, 0, h)
                    cv.coords(self._c_br, w, h)
                    if self._painted_style != style_sig:
                        self._painted_style = style_sig
                        for eid in (self._e_top, self._e_bot, self._e_lft, self._e_rgt):
                            cv.itemconfigure(eid, fill=bc, state="normal")
                        cv.coords(self._c_tl, 0, 0)
                        cv.itemconfigure(self._c_tl, image=tl, state="normal")
                        cv.itemconfigure(self._c_tr, image=tr, state="normal")
                        cv.itemconfigure(self._c_bl, image=bl, state="normal")
                        cv.itemconfigure(self._c_br, image=br, state="normal")
                    return

            # Square corners or tiny transient height during slide animations.
            style_sig = ("square", bw, bc)
            cv.coords(self._e_top, 0, 0, w, bw)
            cv.coords(self._e_bot, 0, h - bw, w, h)
            cv.coords(self._e_lft, 0, 0, bw, h)
            cv.coords(self._e_rgt, w - bw, 0, w, h)
            if self._painted_style != style_sig:
                self._painted_style = style_sig
                for cid in (self._c_tl, self._c_tr, self._c_bl, self._c_br):
                    cv.itemconfigure(cid, state="hidden")
                for eid in (self._e_top, self._e_bot, self._e_lft, self._e_rgt):
                    cv.itemconfigure(eid, fill=bc, state="normal")
        except tk.TclError:
            return

    def refresh_corners(self):
        self._painted_corners = None
        self._painted_style = None
        if not self.winfo_exists() or not self.winfo_ismapped():
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w >= 4 and h >= 4:
            self._last_size = (w, h)
            self._paint(w, h)

    def set_style(self, *, bg: str | None = None, border: str | None = None, outer_bg: str | None = None, border_w: int | None = None):
        changed = False
        if bg is not None and bg != self._fill_bg:
            self._fill_bg = bg
            super().configure(bg=bg)
            self._bg_lbl.configure(bg=bg)
            changed = True
        if border is not None and border != self._border_col:
            self._border_col = border
            changed = True
        if outer_bg is not None and outer_bg != self._outer_bg:
            self._outer_bg = outer_bg
            changed = True
        if border_w is not None and border_w != self._border_w:
            self._border_w = border_w
            changed = True
        if changed:
            self._painted_style = None
            w, h = self.winfo_width(), self.winfo_height()
            if w >= 4 and h >= 4:
                self._paint(w, h)


class RoundedButton(tk.Canvas):
    """4x-supersampled rounded button with smooth hover crossfade, optional icon and inset <kbd> chip."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command,
        theme: AppTheme,
        *,
        primary: bool = False,
        compact: bool = False,
        ghost: bool = False,
        accent_tint: str | None = None,
        icon: str | Image.Image | None = None,
        icon_color: str | None = None,
        kbd: str | None = None,
        dot_color: str | None = None,
        radius: int = 7,
        capsule: bool = False,
        font_size: int = 9,
        padx: int | None = None,
        pady: int | None = None,
        min_width: int = 0,
        fixed_width: int | None = None,
        fixed_height: int | None = None,
        outer_bg: str | None = None,
        backdrop_crop: Image.Image | None = None,
    ):
        self._theme = theme
        self._text = str(text)
        self._command = command
        self._primary = bool(primary)
        self._compact = bool(compact)
        self._ghost = bool(ghost)
        self._accent_tint = accent_tint
        self._icon = icon
        self._icon_color = icon_color
        self._kbd = kbd
        self._dot_color = dot_color
        self._radius = int(radius)
        self._capsule = bool(capsule)
        self._font_size = int(font_size)
        self._padx = padx if padx is not None else (10 if compact else 14)
        self._pady = pady if pady is not None else (5 if compact else 8)
        self._min_width = int(min_width)
        self._fixed_width = int(fixed_width) if fixed_width is not None else None
        self._fixed_height = int(fixed_height) if fixed_height is not None else None
        self._outer_bg = outer_bg or parent.cget("bg")
        self._backdrop_crop = backdrop_crop
        self._state = "normal"
        self._hover_t = 0.0
        self._hover_target = 0.0
        self._anim_job = None
        self._last_t = 0.0
        self._photo = None
        self._icon_photo = None
        self._custom_fill: str | None = None
        self._custom_fg: str | None = None
        self._painted_corners: str | None = None

        w, h = self._measure()
        super().__init__(
            parent, width=w, height=h, bg=self._outer_bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self.bind("<Enter>", lambda _e: self._animate_hover(1.0))
        self.bind("<Leave>", lambda _e: self._animate_hover(0.0))
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Return>", self._on_click)
        self.bind("<space>", self._on_click)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_configure(self, event=None):
        w = event.width if event is not None else self.winfo_width()
        h = event.height if event is not None else self.winfo_height()
        if (w, h) == getattr(self, "_last_geom", None) and self._painted_corners == _UI_CORNERS:
            return
        self._render(rebuild=True)

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self._render(rebuild=True)

    def refresh_corners(self):
        self._state_photos = {}
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render(rebuild=True)

    def _palette(self):
        t = self._theme
        if self._custom_fill is not None:
            cf = self._custom_fill
            fg = self._custom_fg or "#ffffff"
            return (cf, mix_hex(cf, "#ffffff", 0.14), t.panel_border, t.accent_hi, fg, fg)
        if self._ghost:
            return (
                self._outer_bg, t.panel_3, self._outer_bg, t.line, t.muted, t.text,
            )
        if self._primary:
            soft_rim = mix_hex(t.primary, "#ffffff", 0.24)
            hov_rim = mix_hex(t.primary_hover, "#ffffff", 0.34)
            return (
                t.primary, t.primary_hover, soft_rim, hov_rim, t.primary_fg, t.primary_fg,
            )
        if self._accent_tint:
            base = mix_hex(t.panel_2, self._accent_tint, 0.18)
            hov = mix_hex(t.panel_2, self._accent_tint, 0.30)
            rim = mix_hex(t.panel_2, self._accent_tint, 0.56)
            hrim = mix_hex(self._accent_tint, "#ffffff", 0.22)
            fg = mix_hex(self._accent_tint, "#ffffff", 0.25)
            return (base, hov, rim, hrim, fg, "#ffffff")
        return (
            t.panel_3, t.btn_hover, t.btn_border,
            t.panel_glow if t.name == "Modern" else t.panel_border,
            t.text, t.text,
        )

    def _measure(self) -> tuple[int, int]:
        f = _get_font(self._font_size, True, self)
        tw = _measure_text(self._font_size, True, self._text, self) if self._text else 0
        th = f.metrics("linespace")
        w = self._padx * 2 + tw
        if self._dot_color:
            w += 13
        if self._icon is not None:
            w += 18 if self._text else 16
        if self._kbd:
            w += _measure_text(max(7, self._font_size - 1), True, self._kbd, self) + 18
        h = max(26 if self._compact else 34, th + self._pady * 2)
        if self._fixed_width is not None:
            w = self._fixed_width
        else:
            w = max(self._min_width, w)
        if self._fixed_height is not None:
            h = self._fixed_height
        return w, h

    def set_backdrop_crop(self, crop: Image.Image | None):
        self._backdrop_crop = crop
        self._state_photos = {}
        self._render(rebuild=True)

    def _on_destroy(self, event):
        if event.widget is self and self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def _animate_hover(self, target: float):
        if self._state == "disabled":
            target = 0.0
        if self._hover_target == target and self._hover_t == target:
            return
        self._hover_target = target
        self._hover_t = target
        self._render(rebuild=False)

    def _step_hover(self):
        self._anim_job = None
        self._hover_t = self._hover_target
        self._render(rebuild=False)

    def _on_click(self, event=None):
        if self._state == "disabled":
            return "break"
        if event is not None and event.type == tk.EventType.ButtonRelease:
            if not (0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()):
                return "break"
        if callable(self._command):
            self._command()
        return "break"

    def invoke(self):
        if self._state != "disabled" and callable(self._command):
            return self._command()
        return None

    def _bg_photo_for(self, w: int, h: int, is_hov: bool, is_dis: bool, fill: str, rim: str, rad: int):
        cache = getattr(self, "_state_photos", None)
        if cache is None:
            cache = self._state_photos = {}
        key = (w, h, is_hov, is_dis, fill, rim, rad, _UI_CORNERS)
        ph = cache.get(key)
        if ph is not None:
            return ph
        if self._backdrop_crop is not None:
            alpha = 238 if self._primary else (236 if is_hov else 228)
            bg_img = render_rounded_pill_on_backdrop(
                w, h, fill, rim, self._backdrop_crop, outer_bg=self._outer_bg, alpha=alpha, radius=rad,
            )
        else:
            grad_top = mix_hex(fill, self._theme.primary_hover, 0.72) if (self._primary and not is_dis) else None
            bg_img = _render_rounded_box_img(w, h, self._outer_bg, fill, rim, rad, 1, grad_top=grad_top)
        ph = ImageTk.PhotoImage(bg_img, master=self)
        if len(cache) > 8:
            cache.clear()
        cache[key] = ph
        return ph

    def _render(self, rebuild: bool = True):
        if not self.winfo_exists():
            return
        w = max(int(self["width"]), self.winfo_width() if self.winfo_width() > 2 else int(self["width"]))
        h = max(int(self["height"]), self.winfo_height() if self.winfo_height() > 2 else int(self["height"]))
        n_bg, h_bg, n_rim, h_rim, n_fg, h_fg = self._palette()
        is_dis = self._state == "disabled"
        is_hov = (not is_dis) and (self._hover_t > 0.5)
        if is_dis:
            fill, rim, fg = self._theme.panel_2, self._theme.line, self._theme.muted
        elif is_hov:
            fill, rim, fg = h_bg, h_rim, h_fg
        else:
            fill, rim, fg = n_bg, n_rim, n_fg

        rad = ui_radius((h // 2) if self._capsule else self._radius)
        if (
            not rebuild
            and self._painted_corners == _UI_CORNERS
            and getattr(self, "_last_geom", None) == (w, h)
            and getattr(self, "_bg_item", None) is not None
        ):
            if ImageTk is not None:
                ph = self._bg_photo_for(w, h, is_hov, is_dis, fill, rim, rad)
                self._photo = ph
                self.itemconfigure(self._bg_item, image=ph)
            else:
                self.itemconfigure(self._bg_item, fill=fill, outline=rim)
            if getattr(self, "_txt_item", None) is not None:
                self.itemconfigure(self._txt_item, fill=fg)
            return

        self._painted_corners = _UI_CORNERS
        self._last_geom = (w, h)
        self.delete("all")
        self._bg_item = None
        self._txt_item = None
        if ImageTk is not None:
            ph = self._bg_photo_for(w, h, is_hov, is_dis, fill, rim, rad)
            self._photo = ph
            self._bg_item = self.create_image(0, 0, image=ph, anchor="nw")
        else:
            self._bg_item = self.create_rectangle(1, 1, w - 2, h - 2, fill=fill, outline=rim)

        # Compute horizontal layout centered inside button
        tw = _measure_text(self._font_size, True, self._text, self) if self._text else 0
        kw = (_measure_text(max(7, self._font_size - 1), True, self._kbd, self) + 12) if self._kbd else 0
        content_w = tw
        if self._dot_color:
            content_w += 13
        if self._icon is not None:
            content_w += 14 + (6 if self._text else 0)
        if self._kbd:
            content_w += kw + 8
        cx = max(self._padx, (w - content_w) / 2.0)
        cy = h / 2.0

        if self._dot_color:
            if ImageTk is not None:
                dph = ImageTk.PhotoImage(render_status_dot(8, self._dot_color, fill), master=self)
                self._dot_photo = dph
                self.create_image(round(cx), round(cy), image=dph, anchor="w")
            else:
                r = 3.5
                self.create_oval(cx, cy - r, cx + r * 2, cy + r, fill=self._dot_color, outline="")
            cx += 13

        if self._icon is not None and ImageTk is not None:
            if isinstance(self._icon, str):
                ic_col = self._icon_color or fg
                ic_img = render_vector_icon(self._icon, 14, ic_col)
            else:
                ic_img = self._icon
            ic_ph = ImageTk.PhotoImage(ic_img, master=self)
            self._icon_photo = ic_ph
            self.create_image(round(cx), round(cy), image=ic_ph, anchor="w")
            cx += ic_img.width + (6 if self._text else 0)

        if self._text:
            self._txt_item = self.create_text(round(cx), round(cy), text=self._text, fill=fg, font=("Segoe UI", self._font_size, "bold"), anchor="w")
            cx += tw

        if self._kbd:
            cx += 8
            kh = min(h - 10, 18)
            kx0, ky0 = round(cx), round(cy - kh / 2.0)
            kbd_bg = mix_hex(fill, "#000000", 0.34) if self._primary else self._theme.panel_2
            kbd_rim = mix_hex(fill, "#ffffff", 0.16) if self._primary else self._theme.line
            kbd_fg = mix_hex(fg, "#ffffff", 0.12) if self._primary else self._theme.muted
            if ImageTk is not None:
                kimg = _render_rounded_box_img(kw, kh, fill, kbd_bg, kbd_rim, 4, 1)
                kph = ImageTk.PhotoImage(kimg, master=self)
                self._kbd_photo = kph
                self.create_image(kx0, ky0, image=kph, anchor="nw")
            else:
                self.create_rectangle(kx0, ky0, kx0 + kw, ky0 + kh, fill=kbd_bg, outline=kbd_rim)
            self.create_text(kx0 + kw / 2.0, cy, text=self._kbd, fill=kbd_fg, font=("Segoe UI", max(7, self._font_size - 1), "bold"))

    def configure(self, cnf=None, **kw):
        needs_measure = False
        needs_render = False
        if "text" in kw:
            self._text = str(kw.pop("text"))
            needs_measure = needs_render = True
        if "command" in kw:
            self._command = kw.pop("command")
        if "state" in kw:
            self._state = str(kw.pop("state"))
            super().configure(cursor="" if self._state == "disabled" else "hand2")
            needs_render = True
        if "kbd" in kw:
            self._kbd = kw.pop("kbd")
            needs_measure = needs_render = True
        if "dot_color" in kw:
            self._dot_color = kw.pop("dot_color")
            needs_measure = needs_render = True
        if "icon" in kw:
            self._icon = kw.pop("icon")
            needs_measure = needs_render = True
        if "accent_tint" in kw:
            self._accent_tint = kw.pop("accent_tint")
            needs_render = True
        if "bg" in kw:
            self._custom_fill = kw.pop("bg")
            needs_render = True
        if "fg" in kw:
            self._custom_fg = kw.pop("fg")
            needs_render = True
        for ignored in ("activebackground", "activeforeground", "compound", "padx", "pady", "image"):
            kw.pop(ignored, None)
        if "width" in kw and isinstance(kw["width"], int) and kw["width"] <= 28:
            # Handle legacy Tk character-width requests cleanly.
            chars = kw.pop("width")
            self._min_width = max(self._min_width, chars * 8 + 16)
            needs_measure = needs_render = True
        if needs_measure:
            mw, mh = self._measure()
            kw.setdefault("width", mw)
            kw.setdefault("height", mh)
        res = super().configure(cnf, **kw) if (cnf or kw) else None
        if needs_render:
            self._render()
        return res

    config = configure

    def cget(self, key: str):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key in ("bg", "background"):
            return self._palette()[0]
        return super().cget(key)

    def __getitem__(self, key: str):
        return self.cget(key)


@lru_cache(maxsize=512)
def _render_toggle_frame(
    w: int, h: int, bg: str, track_off: str, track_on: str, rim_off: str, rim_on: str,
    knob_off: str, knob_on: str, step_idx: int, corners: str,
) -> Image.Image:
    """Pre-rendered cached TogglePill frame (0..8) for zero-alloc locked-60fps animations."""
    p = step_idx / 8.0
    aa = 4
    sw, sh = w * aa, h * aa
    img = Image.new("RGBA", (sw, sh), hex_to_rgba(bg, 255))
    draw = ImageDraw.Draw(img)
    track_hex = mix_hex(track_off, track_on, p)
    rim_hex = mix_hex(rim_off, rim_on, p)
    knob_hex = mix_hex(knob_off, knob_on, p)
    pad = aa // 2
    if corners == "square":
        draw.rectangle((pad, pad, sw - pad - 1, sh - pad - 1), fill=hex_to_rgba(track_hex, 255), outline=hex_to_rgba(rim_hex, 255), width=aa)
        knob_d = sh - 6 * aa
        ky0 = (sh - knob_d) // 2
        min_x = 3 * aa
        max_x = sw - knob_d - 3 * aa
        kx0 = round(min_x + p * (max_x - min_x))
        draw.rectangle((kx0, ky0, kx0 + knob_d, ky0 + knob_d), fill=hex_to_rgba(knob_hex, 255))
    else:
        rad = sh // 2
        draw.rounded_rectangle(
            (pad, pad, sw - pad - 1, sh - pad - 1),
            radius=rad,
            fill=hex_to_rgba(track_hex, 255),
            outline=hex_to_rgba(rim_hex, 255),
            width=aa,
        )
        knob_d = sh - 6 * aa
        ky0 = (sh - knob_d) // 2
        min_x = 3 * aa
        max_x = sw - knob_d - 3 * aa
        kx0 = round(min_x + p * (max_x - min_x))
        draw.ellipse((kx0, ky0, kx0 + knob_d, ky0 + knob_d), fill=hex_to_rgba(knob_hex, 255))
    return img.resize((w, h), Image.Resampling.LANCZOS)


class TogglePill(tk.Canvas):
    """Zero-alloc locked-60fps animated pill switch (obeys global rounded/square corners)."""

    def __init__(
        self,
        parent,
        variable: tk.BooleanVar,
        theme: AppTheme,
        *,
        command=None,
        bg: str | None = None,
        width: int = 34,
        height: int = 18,
    ):
        self._theme = theme
        self._bg = bg or parent.cget("bg")
        self._var = variable
        self._command = command
        self._pill_w = int(width)
        self._pill_h = int(height)
        self._pos = 1.0 if bool(variable.get()) else 0.0
        self._target_pos = self._pos
        self._hovered = False
        self._disabled = False
        self._anim_job = None
        self._last_t = 0.0
        self._img_id = None
        self._frame_photos: dict[tuple, object] = {}
        self._painted_corners: str | None = None
        super().__init__(
            parent, width=self._pill_w, height=self._pill_h, bg=self._bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Map>", self._on_map, add="+")
        self._trace_id = self._var.trace_add("write", lambda *_: self._on_var_changed())
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self._render()

    def refresh_corners(self):
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render()

    def _on_destroy(self, event):
        if event.widget is self:
            if self._anim_job is not None:
                try:
                    self.after_cancel(self._anim_job)
                except tk.TclError:
                    pass
                self._anim_job = None
                release_hires_timer()
            if self._trace_id:
                try:
                    self._var.trace_remove("write", self._trace_id)
                except tk.TclError:
                    pass
                self._trace_id = None

    def set_disabled(self, disabled: bool):
        self._disabled = bool(disabled)
        self.configure(cursor="" if self._disabled else "hand2")
        self._render()

    def _set_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if nh != self._hovered:
            self._hovered = nh
            self._render()

    def _on_var_changed(self):
        self._target_pos = 1.0 if bool(self._var.get()) else 0.0
        if not self.winfo_exists():
            return
        if not self.winfo_ismapped():
            self._pos = self._target_pos
            self._render()
            return
        self._kick_anim()

    def _kick_anim(self):
        if not self.winfo_exists():
            return
        if not self.winfo_ismapped():
            self._pos = self._target_pos
            self._render()
            return
        if self._anim_job is None:
            acquire_hires_timer()
            self._last_t = time.perf_counter()
            self._anim_job = self.after(8, self._step_anim)

    def _step_anim(self):
        self._anim_job = None
        if not self.winfo_exists():
            release_hires_timer()
            return
        try:
            now = time.perf_counter()
            dt = max(0.004, min(0.04, now - self._last_t))
            self._last_t = now
            dp = dt / 0.115
            if self._pos < self._target_pos:
                self._pos = min(self._target_pos, self._pos + dp)
            else:
                self._pos = max(self._target_pos, self._pos - dp)
            self._render()
            if abs(self._pos - self._target_pos) > 0.01:
                self._anim_job = self.after(8, self._step_anim)
            else:
                release_hires_timer()
        except tk.TclError:
            release_hires_timer()

    def _toggle(self, _event=None):
        if self._disabled:
            return "break"
        self._var.set(not bool(self._var.get()))
        if callable(self._command):
            self._command()
        return "break"

    def _render(self):
        if not self.winfo_exists():
            return
        self._painted_corners = _UI_CORNERS
        p = ease_out_cubic(self._pos) if self._target_pos > 0.5 else 1.0 - ease_out_cubic(1.0 - self._pos)
        step_idx = max(0, min(8, round(p * 8)))
        t = self._theme
        if ImageTk is None:
            self.delete("all")
            track = mix_hex(t.panel_3, t.primary, p)
            self.create_rectangle(1, 1, self._pill_w - 1, self._pill_h - 1, fill=track, outline=t.accent if p > 0.5 else t.line)
            return

        if self._disabled:
            tr_off = tr_on = t.panel_2
            rm_off = rm_on = t.line
            kn_off = kn_on = t.muted
        else:
            tr_off = t.btn_hover if self._hovered else t.panel_3
            tr_on = t.primary_hover if self._hovered else t.primary
            rm_off = t.panel_border if self._hovered else t.line
            rm_on = mix_hex(t.primary, "#ffffff", 0.20 if self._hovered else 0.08)
            kn_off = mix_hex(t.panel_3, t.muted, 0.88 if self._hovered else 0.74)
            kn_on = t.primary_fg

        key = (step_idx, self._hovered, self._disabled, _UI_CORNERS)
        ph = self._frame_photos.get(key)
        if ph is None:
            im = _render_toggle_frame(
                self._pill_w, self._pill_h, self._bg,
                tr_off, tr_on, rm_off, rm_on, kn_off, kn_on,
                step_idx, _UI_CORNERS,
            )
            ph = ImageTk.PhotoImage(im, master=self)
            self._frame_photos[key] = ph
        self._photo = ph
        if self._img_id is None:
            self._img_id = self.create_image(0, 0, image=ph, anchor="nw")
        else:
            self.itemconfigure(self._img_id, image=ph)


class ToggleRow(tk.Frame):
    """Full-width settings row with crisp sentence-case label on left and animated pill toggle on right."""

    def __init__(
        self,
        parent,
        label: str,
        variable: tk.BooleanVar,
        theme: AppTheme,
        *,
        command=None,
        bg: str | None = None,
        font_size: int = 9,
        bold: bool = False,
    ):
        row_bg = bg or parent.cget("bg")
        super().__init__(parent, bg=row_bg, cursor="hand2")
        self._theme = theme
        self._var = variable
        self._bg = row_bg
        self.pill = TogglePill(self, variable, theme, command=command, bg=row_bg)
        self.pill.pack(side="right", padx=(8, 0))
        self.label = tk.Label(
            self, text=label, bg=row_bg, fg=theme.text,
            font=("Segoe UI", font_size, "bold" if bold else "normal"),
            anchor="w", justify="left", cursor="hand2",
        )
        self.label.pack(side="left", fill="x", expand=True)
        self.bind("<Button-1>", self.pill._toggle)
        self.label.bind("<Button-1>", self.pill._toggle)

    def configure(self, cnf=None, **kw):
        state = kw.pop("state", None)
        if state is not None:
            disabled = state == "disabled"
            self.pill.set_disabled(disabled)
            self.label.configure(fg=self._theme.muted if disabled else self._theme.text)
        if cnf or kw:
            return super().configure(cnf, **kw)
        return None

    config = configure


class _SegButtonProxy:
    """Lightweight compatibility shim for callers inspecting SegmentedControl._buttons."""

    def __init__(self, seg: "SegmentedControl", value: str):
        self._seg = seg
        self._value = value

    def invoke(self):
        self._seg._select(self._value)

    def configure(self, **_kw):
        pass

    config = configure


class SegmentedControl(tk.Canvas):
    """Smoothly sliding 4x-supersampled rounded segmented pill control synced to a tk.StringVar."""

    def __init__(
        self,
        parent,
        variable: tk.StringVar,
        options: tuple[tuple[str, str], ...],
        theme: AppTheme,
        *,
        command=None,
        disabled_values: set[str] | frozenset[str] = frozenset(),
        compact: bool = False,
        equal_width: bool = True,
        primary_active: bool = False,
        bg: str | None = None,
        outer_bg: str | None = None,
    ):
        self._theme = theme
        self._var = variable
        self._seg_options = tuple(options)
        self._command = command
        self._disabled = set(disabled_values)
        self._compact = bool(compact)
        self._equal_width = bool(equal_width)
        self._primary_active = bool(primary_active)
        self._track_bg = bg or theme.panel_2
        self._outer_bg = outer_bg or parent.cget("bg")
        self._font_size = 8 if compact else 9
        self._height = 28 if compact else 32
        self._hovered_idx = -1
        self._photo = None
        self._anim_job = None
        self._last_t = 0.0

        idx = self._active_index()
        self._cur_idx = float(idx)
        self._target_idx = float(idx)
        self._seg_bounds: list[tuple[float, float]] = []
        self._buttons = {val: _SegButtonProxy(self, val) for val, _ in self._seg_options}

        req_w = self._compute_req_width()
        super().__init__(
            parent, width=req_w, height=self._height, bg=self._outer_bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._trace_id = self._var.trace_add("write", lambda *_: self._on_var_changed())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render()

    def _on_configure(self, event=None):
        w = event.width if event is not None else self.winfo_width()
        if getattr(self, "_geom_key", None) == (w, self._height, _UI_CORNERS):
            return
        self._render()

    def _on_map(self, _event=None):
        if getattr(self, "_geom_key", None) is None or self._geom_key[2] != _UI_CORNERS:
            self._render()

    def refresh_corners(self):
        self._geom_key = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render()

    def _compute_req_width(self) -> int:
        pad = 16 if self._compact else 22
        if self._equal_width:
            max_w = max((_measure_text(self._font_size, True, lbl, self) + pad for _, lbl in self._seg_options), default=56)
            return max_w * len(self._seg_options) + 8
        return sum(_measure_text(self._font_size, True, lbl, self) + pad for _, lbl in self._seg_options) + 8

    def _active_index(self) -> int:
        cur = self._var.get()
        for i, (val, _) in enumerate(self._seg_options):
            if val == cur:
                return i
        return 0

    def _on_destroy(self, event):
        if event.widget is self:
            if self._anim_job is not None:
                try:
                    self.after_cancel(self._anim_job)
                except tk.TclError:
                    pass
                self._anim_job = None
                release_hires_timer()
            if self._trace_id:
                try:
                    self._var.trace_remove("write", self._trace_id)
                except tk.TclError:
                    pass
                self._trace_id = None

    def _on_var_changed(self):
        self._target_idx = float(self._active_index())
        if not self.winfo_exists():
            return
        if not self.winfo_ismapped():
            self._cur_idx = self._target_idx
            self._render()
            return
        if self._anim_job is None:
            acquire_hires_timer()
            self._last_t = time.perf_counter()
            self._anim_job = self.after(8, self._step_anim)

    def _step_anim(self):
        self._anim_job = None
        if not self.winfo_exists():
            release_hires_timer()
            return
        try:
            now = time.perf_counter()
            dt = max(0.004, min(0.05, now - self._last_t))
            self._last_t = now
            diff = self._target_idx - self._cur_idx
            if abs(diff) <= 0.008:
                self._cur_idx = self._target_idx
                self._render()
                release_hires_timer()
                return
            # Smooth 120Hz exponential ease-out glide (~145ms settle)
            step = diff * min(1.0, 1.0 - math.exp(-dt * 24.0))
            self._cur_idx += step
            self._render()
            self._anim_job = self.after(8, self._step_anim)
        except tk.TclError:
            release_hires_timer()

    def _index_at_x(self, x: float) -> int:
        for i, (x0, x1) in enumerate(self._seg_bounds):
            if x0 <= x <= x1:
                return i
        return -1

    def _on_motion(self, event):
        idx = self._index_at_x(event.x)
        if idx != self._hovered_idx:
            self._hovered_idx = idx
            val = self._seg_options[idx][0] if 0 <= idx < len(self._seg_options) else None
            self.configure(cursor="" if (val in self._disabled or idx < 0) else "hand2")
            self._render()

    def _on_leave(self, _event):
        if self._hovered_idx != -1:
            self._hovered_idx = -1
            self._render()

    def _on_click(self, event):
        idx = self._index_at_x(event.x)
        if 0 <= idx < len(self._seg_options):
            self._select(self._seg_options[idx][0])

    def _select(self, value: str):
        if value in self._disabled:
            return
        if self._var.get() != value:
            self._var.set(value)
        else:
            self._on_var_changed()
        if callable(self._command):
            self._command()

    def _render(self):
        if not self.winfo_exists() or not self._seg_options:
            return
        w = max(int(self["width"]), self.winfo_width() if self.winfo_width() > 2 else int(self["width"]))
        h = self._height
        n = len(self._seg_options)
        inner_pad = 3
        usable_w = max(10, w - inner_pad * 2)

        geom_key = (w, h, _UI_CORNERS)
        if getattr(self, "_geom_key", None) != geom_key:
            bounds = []
            if self._equal_width:
                seg_w = usable_w / n
                for i in range(n):
                    bounds.append((inner_pad + i * seg_w, inner_pad + (i + 1) * seg_w))
            else:
                f = _get_font(self._font_size, True, self)
                widths = [f.measure(lbl) + (16 if self._compact else 22) for _, lbl in self._seg_options]
                tot = max(1, sum(widths))
                cx = float(inner_pad)
                for bw in widths:
                    sw_i = usable_w * (bw / tot)
                    bounds.append((cx, cx + sw_i))
                    cx += sw_i
            self._seg_bounds = bounds
            self._geom_key = geom_key

            t = self._theme
            self.delete("all")
            self._pill_photos = {}
            self._hov_photos = {}
            self._pill_img_key = None
            self._hov_img_key = None
            hov_fill = mix_hex(self._track_bg, t.panel_3, 0.55)
            pill_fill = t.primary if self._primary_active else t.panel_3
            pill_rim = mix_hex(t.primary, "#ffffff", 0.24) if self._primary_active else t.panel_border
            if ImageTk is not None:
                ph = ImageTk.PhotoImage(_render_rounded_box_img(w, h, self._outer_bg, self._track_bg, t.line, 8, 1), master=self)
                self._photo = ph
                self.create_image(0, 0, image=ph, anchor="nw")
                self._hov_id = self.create_image(inner_pad, inner_pad, anchor="nw", state="hidden")
                self._pill_id = self.create_image(inner_pad, inner_pad, anchor="nw")
            else:
                self.create_rectangle(1, 1, w - 2, h - 2, fill=self._track_bg, outline=t.line)
                self._hov_id = self.create_rectangle(0, 0, 2, 2, fill=hov_fill, outline="", state="hidden")
                self._pill_id = self.create_rectangle(inner_pad, inner_pad, inner_pad + 10, h - inner_pad, fill=pill_fill, outline=pill_rim, width=1)
            self._txt_ids = [
                self.create_text((x0 + x1) / 2.0, h / 2.0, text=label, fill=t.muted, font=("Segoe UI", self._font_size, "bold"))
                for (x0, x1), (_, label) in zip(bounds, self._seg_options)
            ]

        bounds = self._seg_bounds
        if not bounds:
            return
        i0 = max(0, min(n - 1, int(math.floor(self._cur_idx))))
        i1 = max(0, min(n - 1, int(math.ceil(self._cur_idx))))
        frac = self._cur_idx - i0
        px0 = bounds[i0][0] + (bounds[i1][0] - bounds[i0][0]) * frac
        px1 = bounds[i0][1] + (bounds[i1][1] - bounds[i0][1]) * frac
        ph_h = max(4, h - inner_pad * 2)
        t = self._theme
        hov_fill = mix_hex(self._track_bg, t.panel_3, 0.55)
        pill_fill = t.primary if self._primary_active else t.panel_3
        pill_rim = mix_hex(t.primary, "#ffffff", 0.24) if self._primary_active else t.panel_border

        if 0 <= self._hovered_idx < n and self._seg_options[self._hovered_idx][0] not in self._disabled:
            hx0, hx1 = bounds[self._hovered_idx]
            if ImageTk is not None:
                hw = max(4, round(hx1 - hx0))
                hkey = (hw, ph_h, _UI_CORNERS)
                if self._hov_img_key != hkey:
                    hph = self._hov_photos.get(hkey)
                    if hph is None:
                        hph = ImageTk.PhotoImage(
                            _render_rounded_box_img(hw, ph_h, self._track_bg, hov_fill, hov_fill, 6, 1),
                            master=self,
                        )
                        self._hov_photos[hkey] = hph
                    self.itemconfigure(self._hov_id, image=hph)
                    self._hov_img_key = hkey
                self.coords(self._hov_id, round(hx0), inner_pad)
            else:
                self.coords(self._hov_id, hx0, inner_pad, hx1, h - inner_pad)
            self.itemconfigure(self._hov_id, state="normal")
        else:
            self.itemconfigure(self._hov_id, state="hidden")

        if ImageTk is not None:
            pw = max(4, round(px1 - px0))
            pkey = (pw, ph_h, _UI_CORNERS)
            if self._pill_img_key != pkey:
                pph = self._pill_photos.get(pkey)
                if pph is None:
                    pph = ImageTk.PhotoImage(
                        _render_rounded_box_img(pw, ph_h, self._track_bg, pill_fill, pill_rim, 6, 1),
                        master=self,
                    )
                    self._pill_photos[pkey] = pph
                self.itemconfigure(self._pill_id, image=pph)
                self._pill_img_key = pkey
            self.coords(self._pill_id, round(px0), inner_pad)
        else:
            self.coords(self._pill_id, px0, inner_pad, px1, h - inner_pad)

        active_fg = t.primary_fg if self._primary_active else (t.accent_hi if t.name != "Modern" else t.text)
        for i, (val, _label) in enumerate(self._seg_options):
            weight = max(0.0, 1.0 - abs(self._cur_idx - i))
            if val in self._disabled:
                fg = mix_hex(self._track_bg, t.muted, 0.55)
            else:
                base_fg = t.text if i == self._hovered_idx else t.muted
                fg = mix_hex(base_fg, active_fg, weight)
            self.itemconfigure(self._txt_ids[i], fill=fg)


class ThemeSwatchStrip(tk.Frame):
    """5-theme visual selector showing each theme's static eye/emblem logo with zero-alloc instant hover."""

    def __init__(
        self,
        parent,
        variable: tk.StringVar,
        theme: AppTheme,
        *,
        command=None,
        bg: str | None = None,
        compact: bool = False,
        horizontal: bool = False,
    ):
        self._theme = theme
        self._var = variable
        self._command = command
        self._compact = bool(compact)
        self._horizontal = bool(horizontal)
        strip_bg = bg or parent.cget("bg")
        super().__init__(parent, bg=strip_bg)
        self._tiles: dict[str, tk.Canvas] = {}
        self._tile_items: dict[str, dict] = {}
        self._tile_photos: dict[tuple, object] = {}
        self._logo_photos: dict[tuple, object] = {}
        self._hovered: set[str] = set()
        self._painted_corners: str | None = None

        gap_x = 4 if compact else 7
        tile_h = 38 if horizontal else (44 if compact else 56)
        fsz = 8 if horizontal else (7 if compact else 8)
        # Compact strip uses uniform grid expansion; keep nominal width small so it never widens the Settings column.
        max_req_w = 44 if (compact and not horizontal) else max(
            ((_measure_text(fsz, True, n, self) + 38) if horizontal else max(66, _measure_text(fsz, True, n, self) + 12))
            for n in APP_THEME_NAMES
        )
        for col, name in enumerate(APP_THEME_NAMES):
            self.columnconfigure(col, weight=1, uniform="theme_strip")
            c = tk.Canvas(
                self, height=tile_h, width=max_req_w, bg=strip_bg,
                bd=0, highlightthickness=0, cursor="hand2",
            )
            c.grid(row=0, column=col, sticky="ew", padx=(0, gap_x) if col < len(APP_THEME_NAMES) - 1 else 0)
            c.bind("<Configure>", lambda e, n=name: self._on_tile_configure(n, e))
            c.bind("<Button-1>", lambda _e, n=name: self._choose(n))
            c.bind("<Enter>", lambda _e, n=name: self._set_hover(n, True))
            c.bind("<Leave>", lambda _e, n=name: self._set_hover(n, False))
            self._tiles[name] = c

        self._trace_id = self._var.trace_add("write", lambda *_: self._render_all())
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render_all()

    def _on_tile_configure(self, name: str, event):
        items = self._tile_items.get(name)
        if items is not None and items.get("geom") == (max(44, event.width), int(self._tiles[name]["height"]), _UI_CORNERS):
            return
        self._render_tile(name, rebuild=True)

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self.refresh_corners()

    def refresh_corners(self):
        self._tile_photos.clear()
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render_all(rebuild=True)

    def _on_destroy(self, event):
        if event.widget is self and self._trace_id:
            try:
                self._var.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    def _set_hover(self, name: str, hovered: bool):
        changed = (name in self._hovered) != bool(hovered)
        if not changed:
            return
        if hovered:
            self._hovered.add(name)
        else:
            self._hovered.discard(name)
        self._render_tile(name, rebuild=False)

    def _choose(self, name: str):
        if self._var.get() != name:
            self._var.set(name)
            if callable(self._command):
                self._command()
        else:
            self._render_all()

    def _render_all(self, rebuild: bool = False):
        self._painted_corners = _UI_CORNERS
        for name in APP_THEME_NAMES:
            self._render_tile(name, rebuild=rebuild)

    def _bg_photo(self, c: tk.Canvas, name: str, w: int, h: int, outer_bg: str, active: bool, hovered: bool):
        key = (name, w, h, active, hovered, _UI_CORNERS)
        ph = self._tile_photos.get(key)
        if ph is not None:
            return ph
        t = self._theme
        spec = APP_THEMES[name]
        base_bg = mix_hex(t.panel_2, spec.primary, 0.22) if active else t.panel_2
        fill = mix_hex(base_bg, t.panel_3, 0.45 if (hovered and not active) else (0.18 if hovered else 0.0))
        rim = spec.accent_hi if active else (mix_hex(t.line, spec.accent, 0.65) if hovered else t.line)
        border_w = 2 if active else 1
        ph = ImageTk.PhotoImage(_render_rounded_box_img(w, h, outer_bg, fill, rim, 8, border_w), master=c)
        if len(self._tile_photos) > 40:
            self._tile_photos.clear()
        self._tile_photos[key] = ph
        return ph

    def _render_tile(self, name: str, rebuild: bool = False):
        c = self._tiles.get(name)
        if c is None or not c.winfo_exists():
            return
        w = max(44, c.winfo_width() if c.winfo_width() > 4 else int(c["width"]))
        h = int(c["height"])
        t = self._theme
        spec = APP_THEMES[name]
        active = self._var.get() == name
        hovered = name in self._hovered
        outer_bg = c.cget("bg")
        fg = t.accent_hi if (active and t.name != "Modern") else (t.text if (active or hovered) else t.muted)
        items = self._tile_items.get(name)

        if not rebuild and items is not None and items.get("geom") == (w, h, _UI_CORNERS):
            if ImageTk is not None:
                c.itemconfigure(items["bg"], image=self._bg_photo(c, name, w, h, outer_bg, active, hovered))
            else:
                base_bg = mix_hex(t.panel_2, spec.primary, 0.22) if active else t.panel_2
                fill = mix_hex(base_bg, t.panel_3, 0.45 if (hovered and not active) else (0.18 if hovered else 0.0))
                rim = spec.accent_hi if active else (mix_hex(t.line, spec.accent, 0.65) if hovered else t.line)
                c.itemconfigure(items["bg"], fill=fill, outline=rim)
            c.itemconfigure(items["txt"], fill=fg)
            return

        self._painted_corners = _UI_CORNERS
        c.delete("all")
        if ImageTk is not None:
            bg_id = c.create_image(0, 0, image=self._bg_photo(c, name, w, h, outer_bg, active, hovered), anchor="nw")
        else:
            base_bg = mix_hex(t.panel_2, spec.primary, 0.22) if active else t.panel_2
            rim = spec.accent_hi if active else t.line
            bg_id = c.create_rectangle(1, 1, w - 2, h - 2, fill=base_bg, outline=rim)

        logo_sz = 20 if self._horizontal else (18 if self._compact else 24)
        lkey = (name, logo_sz)
        lph = self._logo_photos.get(lkey)
        if lph is None and ImageTk is not None:
            logo_img = load_theme_logo_icon(name, logo_sz)
            if logo_img is not None:
                lph = ImageTk.PhotoImage(logo_img, master=c)
                self._logo_photos[lkey] = lph
        font_sz = 8 if self._horizontal else (7 if (self._compact or len(name) >= 9 or w < 68) else 8)

        if self._horizontal:
            tw = _measure_text(font_sz, True, name, c)
            total_w = (logo_sz + 6 if lph is not None else 0) + tw
            x0 = max(6, (w - total_w) / 2.0)
            cy = h / 2.0
            if lph is not None:
                c.create_image(round(x0), round(cy), image=lph, anchor="w")
                x0 += logo_sz + 6
            txt_id = c.create_text(round(x0), round(cy), text=name, fill=fg, font=("Segoe UI", font_sz, "bold"), anchor="w")
        else:
            if lph is not None:
                c.create_image(w // 2, 13 if self._compact else 18, image=lph, anchor="center")
            else:
                r = 6
                cx, cy = w // 2, 13 if self._compact else 16
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=spec.primary, outline=spec.accent, width=2)
            txt_id = c.create_text(w // 2, h - (10 if self._compact else 12), text=name, fill=fg, font=("Segoe UI", font_sz, "bold"))
        self._tile_items[name] = {"geom": (w, h, _UI_CORNERS), "bg": bg_id, "txt": txt_id}


def make_surface_card(
    parent,
    theme: AppTheme,
    title: str | None = None,
    *,
    bg: str | None = None,
    pady: tuple[int, int] = (0, 10),
    padx: int = 12,
    inner_pady: int = 9,
    radius: int = 9,
) -> tuple[RoundedFrame, tk.Frame]:
    """Create a calm 1px-bordered rounded layered card returning (outer_card, header_row_or_card)."""
    card_bg = bg or theme.panel_2
    card = RoundedFrame(
        parent, bg=card_bg, border=theme.line, outer_bg=parent.cget("bg"),
        radius=radius, padx=padx, pady=inner_pady,
    )
    card.pack(fill="x", pady=pady)
    if title is None:
        return card, card
    head = tk.Frame(card, bg=card_bg)
    head.pack(fill="x", pady=(0, 4))
    title_fg = theme.muted if theme.name == "Modern" else theme.accent
    tk.Label(
        head, text=title.upper(), bg=card_bg, fg=title_fg,
        font=("Segoe UI", 8, "bold"), anchor="w",
    ).pack(side="left")
    return card, head


class RoundedPillLabel(tk.Canvas):
    """Crisp 4x-rounded pill badge label supporting dynamic .configure(text=..., fg=..., bg=..., border=...)."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        *,
        bg: str,
        fg: str,
        border: str,
        outer_bg: str | None = None,
        font_size: int = 8,
        bold: bool = True,
        padx: int = 8,
        pady: int = 3,
        radius: int = 6,
        capsule: bool = False,
        dot_color: str | None = None,
        min_width: int = 0,
        fixed_height: int | None = None,
        backdrop_crop: Image.Image | None = None,
    ):
        self._text = str(text)
        self._fill = bg
        self._fg = fg
        self._border = border
        self._outer_bg = outer_bg or parent.cget("bg")
        self._font_size = int(font_size)
        self._bold = bool(bold)
        self._padx = int(padx)
        self._pady = int(pady)
        self._radius = int(radius)
        self._capsule = bool(capsule)
        self._dot_color = dot_color
        self._min_width = int(min_width)
        self._fixed_height = int(fixed_height) if fixed_height is not None else None
        self._backdrop_crop = backdrop_crop
        self._pill_photo = None
        self._painted_corners: str | None = None
        w, h = self._measure()
        super().__init__(parent, width=w, height=h, bg=self._outer_bg, bd=0, highlightthickness=0)
        self.bind("<Map>", self._on_map, add="+")

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self._render()

    def refresh_corners(self):
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render()

    def _measure(self) -> tuple[int, int]:
        f = _get_font(self._font_size, self._bold, self)
        tw = _measure_text(self._font_size, self._bold, self._text, self) if self._text else 12
        th = f.metrics("linespace")
        dot_extra = 14 if self._dot_color else 0
        w = max(self._min_width, 18, tw + self._padx * 2 + dot_extra)
        h = self._fixed_height if self._fixed_height is not None else max(16, th + self._pady * 2)
        return w, h

    def set_backdrop_crop(self, crop: Image.Image | None):
        self._backdrop_crop = crop
        self._render()

    def _render(self):
        if not self.winfo_exists():
            return
        self._painted_corners = _UI_CORNERS
        w, h = self._measure()
        super().configure(width=w, height=h)
        rad = ui_radius((h // 2) if self._capsule else self._radius)
        self.delete("all")
        weight = "bold" if self._bold else "normal"
        tw = _measure_text(self._font_size, self._bold, self._text, self) if self._text else 0
        dot_d = 8
        dot_gap = 6 if self._dot_color else 0
        total_w = tw + (dot_d + dot_gap if self._dot_color else 0)
        cx = max(float(self._padx), (w - total_w) / 2.0)

        if ImageTk is not None:
            if self._backdrop_crop is not None:
                img = render_rounded_pill_on_backdrop(
                    w, h, self._fill, self._border, self._backdrop_crop,
                    outer_bg=self._outer_bg, alpha=218, radius=rad,
                ).convert("RGBA")
            else:
                img = _render_rounded_box_img(w, h, self._outer_bg, self._fill, self._border, rad, 1).convert("RGBA")
            if self._dot_color:
                aa = 4
                ds = dot_d * aa
                dot_im = Image.new("RGBA", (ds, ds), (0, 0, 0, 0))
                ImageDraw.Draw(dot_im).ellipse((aa // 2, aa // 2, ds - aa // 2 - 1, ds - aa // 2 - 1), fill=hex_to_rgba(self._dot_color, 255))
                dot_small = dot_im.resize((dot_d, dot_d), Image.Resampling.LANCZOS)
                img.alpha_composite(dot_small, (round(cx), round(h / 2.0 - dot_d / 2.0)))
            ph = ImageTk.PhotoImage(img, master=self)
            self._pill_photo = ph
            self.create_image(0, 0, image=ph, anchor="nw")
        else:
            self.create_rectangle(1, 1, w - 2, h - 2, fill=self._fill, outline=self._border)
            if self._dot_color:
                self.create_oval(cx, h / 2.0 - 4, cx + 8, h / 2.0 + 4, fill=self._dot_color, outline="")

        if self._dot_color:
            self.create_text(round(cx + dot_d + dot_gap), h / 2.0, text=self._text, fill=self._fg, font=("Segoe UI", self._font_size, weight), anchor="w")
        else:
            self.create_text(w / 2.0, h / 2.0, text=self._text, fill=self._fg, font=("Segoe UI", self._font_size, weight))

    def configure(self, cnf=None, **kw):
        changed = False
        if "text" in kw:
            self._text = str(kw.pop("text"))
            changed = True
        if "fg" in kw:
            self._fg = kw.pop("fg")
            changed = True
        if "bg" in kw:
            self._fill = kw.pop("bg")
            changed = True
        if "border" in kw:
            self._border = kw.pop("border")
            changed = True
        if "dot_color" in kw:
            self._dot_color = kw.pop("dot_color")
            changed = True
        res = super().configure(cnf, **kw) if (cnf or kw) else None
        if changed:
            self._render()
        return res

    config = configure

    def cget(self, key: str):
        if key == "text":
            return self._text
        if key in ("fg", "foreground"):
            return self._fg
        if key in ("bg", "background"):
            return self._fill
        return super().cget(key)


def make_rounded_pill_label(
    parent: tk.Misc,
    text: str,
    *,
    bg: str,
    fg: str,
    border: str,
    outer_bg: str | None = None,
    font_size: int = 8,
    bold: bool = True,
    padx: int = 8,
    pady: int = 3,
    radius: int = 6,
    capsule: bool = False,
    backdrop_crop: Image.Image | None = None,
) -> RoundedPillLabel:
    """Render a crisp 4x-rounded pill badge label with zero harsh square edges."""
    return RoundedPillLabel(
        parent, text, bg=bg, fg=fg, border=border, outer_bg=outer_bg,
        font_size=font_size, bold=bold, padx=padx, pady=pady,
        radius=radius, capsule=capsule, backdrop_crop=backdrop_crop,
    )


def make_keycap(parent, text: str, theme: AppTheme, *, bg: str | None = None, fg: str | None = None, border: str | None = None) -> RoundedPillLabel:
    """Create a subtle rounded tactile keycap badge (e.g. Shift+1, F8)."""
    chip_bg = bg or theme.panel_3
    return RoundedPillLabel(
        parent, text,
        bg=chip_bg, fg=fg or theme.muted, border=border or theme.panel_border,
        outer_bg=parent.cget("bg"), font_size=8, bold=True, padx=7, pady=2, radius=5,
    )


class RoundedDropdown(tk.Canvas):
    """Crisp rounded (or square) dropdown with instant dark borderless popup menu & ttk.Combobox compatibility."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar | None,
        values: tuple[str, ...] | list[str],
        theme: AppTheme,
        *,
        command=None,
        fg: str | None = None,
        bg: str | None = None,
        outer_bg: str | None = None,
        font_size: int = 8,
        min_width: int = 58,
        height: int = 28,
        fill_x: bool = False,
    ):
        self._theme = theme
        self._var = variable if variable is not None else tk.StringVar(master=parent)
        self._values = tuple(str(v) for v in values)
        self._command = command
        self._fg = fg or theme.text
        self._fill = bg or theme.panel_2
        self._outer_bg = outer_bg or parent.cget("bg")
        self._font_size = int(font_size)
        self._min_width = int(min_width)
        self._height = int(height)
        self._fill_x = bool(fill_x)
        self._hovered = False
        self._photo = None
        self._chev_photo = None
        self._popup: tk.Toplevel | None = None
        self._popup_anim_job = None
        self._disabled = False
        self._select_callbacks: list = []
        self._painted_corners: str | None = None

        max_tw = max((_measure_text(self._font_size, True, v, parent) for v in (self._values or (self._var.get() or " ",))), default=36)
        w = max(self._min_width, min(220, max_tw + 34))
        super().__init__(
            parent, width=w, height=self._height, bg=self._outer_bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._open_menu)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_map, add="+")
        self._trace_id = self._var.trace_add("write", lambda *_: self._render())
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_configure(self, event=None):
        w = max(self._min_width, event.width if (event is not None and event.width > 4) else int(self["width"]))
        if getattr(self, "_last_render_key", None) == (w, self._height, self._hovered, self._disabled, self._var.get(), _UI_CORNERS):
            return
        self._render()

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self._render()

    def refresh_corners(self):
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render()

    def cget(self, key: str):
        if key == "values":
            return self._values
        return super().cget(key)

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<ComboboxSelected>>" and callable(func):
            if not add:
                self._select_callbacks.clear()
            self._select_callbacks.append(func)
        return super().bind(sequence, func, add)

    def event_generate(self, sequence, **kw):
        if sequence == "<<ComboboxSelected>>":
            if self._select_callbacks:
                for fn in tuple(self._select_callbacks):
                    fn(None)
            elif callable(self._command):
                self._command()
            return None
        return super().event_generate(sequence, **kw)

    def get(self) -> str:
        return str(self._var.get())

    def set(self, value: str):
        self._var.set(str(value))
        self._render()

    def current(self, index: int | None = None) -> int:
        if index is not None and 0 <= int(index) < len(self._values):
            self.set(self._values[int(index)])
            return int(index)
        cur = self.get()
        try:
            return self._values.index(cur)
        except ValueError:
            return -1

    def __getitem__(self, key: str):
        if key == "values":
            return self._values
        return super().__getitem__(key)

    def __setitem__(self, key: str, value):
        if key == "values":
            self.configure(values=value)
            return
        super().__setitem__(key, value)

    def configure(self, cnf=None, **kw):
        if "values" in kw:
            self._values = tuple(str(v) for v in kw.pop("values"))
            self._render()
        if "state" in kw:
            st = str(kw.pop("state"))
            self._disabled = (st == "disabled")
            super().configure(cursor="" if self._disabled else "hand2")
            self._render()
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure

    def _on_destroy(self, event):
        if event.widget is self:
            self._close_popup()
            if self._trace_id:
                try:
                    self._var.trace_remove("write", self._trace_id)
                except tk.TclError:
                    pass
                self._trace_id = None

    def _set_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if self._hovered != nh:
            self._hovered = nh
            self._render()

    def _close_popup(self):
        job = getattr(self, "_popup_anim_job", None)
        self._popup_anim_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
            release_hires_timer()
        pop = self._popup
        self._popup = None
        if pop is not None and pop.winfo_exists():
            try:
                pop.grab_release()
            except tk.TclError:
                pass
            try:
                pop.destroy()
            except tk.TclError:
                pass

    def _choose(self, value: str):
        self._close_popup()
        self._var.set(value)
        try:
            self.event_generate("<<ComboboxSelected>>")
        except tk.TclError:
            if callable(self._command):
                self._command()
        self._render()

    def _open_menu(self, _event=None):
        if self._disabled or not self._values:
            return
        if self._popup is not None and self._popup.winfo_exists():
            self._close_popup()
            return
        t = self._theme
        top = tk.Toplevel(self)
        top.withdraw()
        top.overrideredirect(True)
        try:
            top.attributes("-topmost", True)
        except tk.TclError:
            pass
        top.configure(bg=t.panel_border)
        self._popup = top

        f = _get_font(self._font_size + 1, False, self)
        trig_w = max(self.winfo_width(), int(self["width"]))
        max_item_w = max((f.measure(v) for v in self._values), default=60) + 28
        pop_w = max(trig_w, min(320, max_item_w))

        shell = RoundedFrame(
            top, bg=t.panel_2, border=t.panel_border, outer_bg=t.panel_border,
            radius=7, padx=4, pady=4,
        )
        shell.pack(fill="both", expand=True)
        cur = self.get()
        scroll_canvas = None
        if len(self._values) > 10:
            scroll_canvas = tk.Canvas(shell, bg=t.panel_2, bd=0, highlightthickness=0, width=pop_w - 8, height=280)
            scroll_canvas.pack(fill="both", expand=True)
            item_host = tk.Frame(scroll_canvas, bg=t.panel_2)
            win_id = scroll_canvas.create_window((0, 0), window=item_host, anchor="nw")
            item_host.bind("<Configure>", lambda _e: scroll_canvas.configure(scrollregion=scroll_canvas.bbox("all")))
            scroll_canvas.bind("<Configure>", lambda e: scroll_canvas.itemconfigure(win_id, width=e.width))
        else:
            item_host = shell

        def _scroll_pop(ev):
            if scroll_canvas is not None and scroll_canvas.winfo_exists():
                delta = -1 if getattr(ev, "delta", 0) > 0 else 1
                scroll_canvas.yview_scroll(delta * 2, "units")

        for val in self._values:
            is_cur = (val == cur)
            r_bg = mix_hex(t.panel_2, t.primary, 0.28) if is_cur else t.panel_2
            r_fg = t.accent_hi if (is_cur and t.name != "Modern") else t.text
            lbl = tk.Label(
                item_host, text=val, bg=r_bg, fg=r_fg,
                font=("Segoe UI", self._font_size + 1, "bold" if is_cur else "normal"),
                anchor="w", padx=9, pady=4, cursor="hand2",
            )
            lbl.pack(fill="x")
            lbl.bind("<Enter>", lambda _e, w=lbl, c=is_cur: w.configure(bg=t.primary if c else t.panel_3))
            lbl.bind("<Leave>", lambda _e, w=lbl, b=r_bg: w.configure(bg=b))
            lbl.bind("<ButtonRelease-1>", lambda _e, v=val: self._choose(v))
            if scroll_canvas is not None:
                lbl.bind("<MouseWheel>", _scroll_pop)

        if scroll_canvas is not None:
            scroll_canvas.bind("<MouseWheel>", _scroll_pop)
            top.bind("<MouseWheel>", _scroll_pop)

        top.update_idletasks()
        pop_h = min(300, top.winfo_reqheight())
        rx = self.winfo_rootx()
        ry = self.winfo_rooty() + self.winfo_height() + 2
        scr_h = self.winfo_screenheight()
        drop_up = False
        if ry + pop_h > scr_h - 16:
            ry = max(8, self.winfo_rooty() - pop_h - 2)
            drop_up = True

        if self.winfo_viewable() and pop_h > 36:
            start_h = max(18, pop_h // 4)
            sy = (ry + pop_h - start_h) if drop_up else ry
            top.geometry(f"{pop_w}x{start_h}+{rx}+{sy}")
            top.deiconify()
            top.lift()
            top.focus_set()
            acquire_hires_timer()
            t0 = time.perf_counter()
            dur = 0.095

            def _slide_pop():
                self._popup_anim_job = None
                if self._popup is not top or not top.winfo_exists():
                    release_hires_timer()
                    return
                u = min(1.0, (time.perf_counter() - t0) / dur)
                cur_h = max(start_h, round(start_h + (pop_h - start_h) * ease_out_quart(u)))
                cy = (ry + pop_h - cur_h) if drop_up else ry
                try:
                    top.geometry(f"{pop_w}x{cur_h}+{rx}+{cy}")
                except tk.TclError:
                    release_hires_timer()
                    return
                if u < 1.0:
                    self._popup_anim_job = self.after(8, _slide_pop)
                else:
                    release_hires_timer()

            self._popup_anim_job = self.after(8, _slide_pop)
        else:
            top.geometry(f"{pop_w}x{pop_h}+{rx}+{ry}")
            top.deiconify()
            top.lift()
            top.focus_set()

        def _outside_click(ev):
            if top.winfo_exists():
                px, py = top.winfo_rootx(), top.winfo_rooty()
                if not (px <= ev.x_root <= px + top.winfo_width() and py <= ev.y_root <= py + top.winfo_height()):
                    self._close_popup()

        top.bind("<Escape>", lambda _e: self._close_popup())
        top.bind("<FocusOut>", lambda _e: self.after(10, lambda: self._close_popup() if (self._popup is top and not top.focus_get()) else None))
        top.bind("<Button-1>", _outside_click)
        try:
            top.grab_set()
        except tk.TclError:
            pass

    def _render(self):
        if not self.winfo_exists():
            return
        self._painted_corners = _UI_CORNERS
        w = max(self._min_width, self.winfo_width() if self.winfo_width() > 4 else int(self["width"]))
        h = self._height
        self._last_render_key = (w, h, self._hovered, self._disabled, self._var.get(), _UI_CORNERS)
        t = self._theme
        fill = t.panel_3 if self._hovered else self._fill
        rim = t.panel_border if self._hovered else t.line
        self.delete("all")
        if ImageTk is not None:
            ph = ImageTk.PhotoImage(_render_rounded_box_img(w, h, self._outer_bg, fill, rim, 6, 1), master=self)
            self._photo = ph
            self.create_image(0, 0, image=ph, anchor="nw")
            chev = ImageTk.PhotoImage(render_vector_icon("chevron_down", 10, t.muted), master=self)
            self._chev_photo = chev
            self.create_image(w - 11, h / 2.0, image=chev, anchor="center")
        else:
            self.create_rectangle(1, 1, w - 2, h - 2, fill=fill, outline=rim)
        txt = self._var.get()
        f = _get_font(self._font_size, True, self)
        avail = max(24, w - 28)
        while len(txt) > 3 and f.measure(txt) > avail:
            txt = txt[:-2].rstrip() + "…"
        self.create_text(10, h / 2.0, text=txt, fill=(t.muted if self._disabled else self._fg), font=("Segoe UI", self._font_size, "bold"), anchor="w")


class RoundedEntry(RoundedFrame):
    """Themed text input obeying global rounded/square corners with subtle focus and hover rings."""

    def __init__(
        self,
        parent: tk.Misc,
        theme: AppTheme,
        *,
        textvariable: tk.Variable | None = None,
        width: int = 12,
        justify: str = "left",
        fg: str | None = None,
        bg: str | None = None,
        outer_bg: str | None = None,
        insertbackground: str | None = None,
        font: tuple = ("Segoe UI", 9),
        radius: int = 6,
        padx: int = 7,
        pady: int = 3,
        state: str = "normal",
    ):
        self._theme = theme
        self._fill = bg or theme.panel_2
        self._fg = fg or theme.text
        self._focused = False
        self._hovered = False
        self._disabled = (str(state) == "disabled")
        super().__init__(
            parent, bg=self._fill, border=theme.line,
            outer_bg=outer_bg or parent.cget("bg"),
            radius=radius, padx=padx, pady=pady,
        )
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            width=width,
            justify=justify,
            bg=self._fill,
            fg=self._fg,
            disabledbackground=self._fill,
            disabledforeground=theme.muted,
            insertbackground=insertbackground or theme.accent_hi,
            selectbackground=theme.primary,
            selectforeground=theme.primary_fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=font,
            state=state,
        )
        self.entry.pack(fill="both", expand=True)
        self.entry.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.entry.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.entry.bind("<Leave>", lambda _e: self._set_hover(False), add="+")

    def _sync_border(self):
        t = self._theme
        if self._disabled:
            col = t.line
        elif self._focused:
            col = t.accent
        elif self._hovered:
            col = t.panel_border
        else:
            col = t.line
        self.set_style(border=col)

    def _set_focus(self, focused: bool):
        if self._focused != focused:
            self._focused = focused
            self._sync_border()

    def _set_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if self._hovered != nh:
            self._hovered = nh
            self._sync_border()

    def get(self) -> str:
        return self.entry.get()

    def insert(self, index, string):
        return self.entry.insert(index, string)

    def delete(self, first, last=None):
        return self.entry.delete(first, last)

    def selection_range(self, start, end):
        return self.entry.selection_range(start, end)

    def icursor(self, index):
        return self.entry.icursor(index)

    def focus_set(self):
        return self.entry.focus_set()

    def bind(self, sequence=None, func=None, add=None):
        if sequence in ("<Configure>", "<Map>", "<Destroy>", "<Enter>", "<Leave>"):
            return super().bind(sequence, func, add)
        return self.entry.bind(sequence, func, add)

    def configure(self, cnf=None, **kw):
        entry_keys = {"state", "fg", "foreground", "font", "justify", "width", "textvariable", "show", "insertbackground"}
        entry_kw = {k: kw.pop(k) for k in list(kw) if k in entry_keys}
        if "state" in entry_kw:
            self._disabled = (str(entry_kw["state"]) == "disabled")
            self._sync_border()
        if entry_kw:
            self.entry.configure(**entry_kw)
        if cnf or kw:
            return super().configure(cnf, **kw)
        return None

    config = configure


class RoundedSpinbox(RoundedFrame):
    """Crisp rounded/square numeric stepper with 4x-supersampled PIL vector chevrons (tk.Spinbox drop-in)."""

    def __init__(
        self,
        parent: tk.Misc,
        theme: AppTheme,
        *,
        from_: float = 0,
        to: float = 100,
        increment: float = 1,
        textvariable: tk.Variable | None = None,
        width: int = 6,
        command=None,
        bg: str | None = None,
        outer_bg: str | None = None,
        font: tuple = ("Segoe UI", 9),
        radius: int = 6,
        height: int = 26,
        state: str = "normal",
    ):
        self._theme = theme
        self._low = float(from_)
        self._high = float(to)
        self._step = float(increment or 1)
        self._is_float = any(isinstance(v, float) and not v.is_integer() for v in (from_, to, increment)) or isinstance(increment, float)
        self._var = textvariable if textvariable is not None else tk.StringVar(master=parent, value=self._fmt(self._low))
        self._command = command
        self._fill = bg or theme.panel_2
        self._disabled = (str(state) == "disabled")
        self._focused = False
        self._hovered = False
        self._step_hover = 0  # 1 = up, -1 = down, 0 = none
        self._repeat_job = None
        self._up_photo = None
        self._dn_photo = None
        self._stepper_h = max(18, int(height) - 6)
        super().__init__(
            parent, bg=self._fill, border=theme.line,
            outer_bg=outer_bg or parent.cget("bg"),
            radius=radius, padx=5, pady=2,
        )
        inner = tk.Frame(self, bg=self._fill, bd=0, highlightthickness=0)
        inner.pack(fill="both", expand=True)
        self.entry = tk.Entry(
            inner,
            textvariable=self._var,
            width=max(3, int(width)),
            justify="left",
            bg=self._fill,
            fg=theme.text,
            disabledbackground=self._fill,
            disabledforeground=theme.muted,
            insertbackground=theme.accent_hi,
            selectbackground=theme.primary,
            selectforeground=theme.primary_fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=font,
            state=state,
        )
        self.entry.pack(side="left", fill="both", expand=True, padx=(2, 3))

        self._sep = tk.Frame(inner, bg=theme.line, width=1)
        self._sep.pack(side="left", fill="y", pady=1)

        self._stepper = tk.Canvas(
            inner, width=16, height=self._stepper_h, bg=self._fill,
            bd=0, highlightthickness=0, cursor="" if self._disabled else "hand2",
        )
        self._stepper.pack(side="right", fill="y", padx=(2, 0))
        self._render_stepper()

        self.entry.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.entry.bind("<Up>", lambda _e: (self._step_by(1), "break")[1])
        self.entry.bind("<Down>", lambda _e: (self._step_by(-1), "break")[1])
        self.entry.bind("<MouseWheel>", self._on_wheel)
        self._stepper.bind("<Motion>", self._on_stepper_motion)
        self._stepper.bind("<Leave>", lambda _e: self._set_step_hover(0))
        self._stepper.bind("<ButtonPress-1>", self._on_stepper_press)
        self._stepper.bind("<ButtonRelease-1>", self._on_stepper_release)
        self._stepper.bind("<MouseWheel>", self._on_wheel)
        self._stepper.bind("<Configure>", lambda _e: self._render_stepper())
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.entry.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.entry.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<Destroy>", lambda _e: self._cancel_repeat(), add="+")

    def _fmt(self, val: float) -> str:
        if not self._is_float:
            return str(int(round(val)))
        decimals = 2 if abs(self._step * 10 - round(self._step * 10)) > 1e-6 else 1
        rounded = round(val, decimals)
        return f"{rounded:g}" if rounded != 0 else "0"

    def _sync_border(self):
        t = self._theme
        if self._disabled:
            col = t.line
        elif self._focused:
            col = t.accent
        elif self._hovered or self._step_hover:
            col = t.panel_border
        else:
            col = t.line
        self.set_style(border=col)

    def _set_focus(self, focused: bool):
        if self._focused != focused:
            self._focused = focused
            self._sync_border()

    def _set_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if self._hovered != nh:
            self._hovered = nh
            self._sync_border()

    def _set_step_hover(self, zone: int):
        nz = 0 if self._disabled else zone
        if self._step_hover != nz:
            self._step_hover = nz
            self._render_stepper()
            self._sync_border()

    def _on_stepper_motion(self, event):
        if self._disabled:
            return
        mid = max(1, self._stepper.winfo_height()) / 2.0
        self._set_step_hover(1 if event.y < mid else -1)

    def _on_stepper_press(self, event):
        if self._disabled:
            return
        mid = max(1, self._stepper.winfo_height()) / 2.0
        direction = 1 if event.y < mid else -1
        self._set_step_hover(direction)
        self._step_by(direction)
        self._cancel_repeat()
        self._repeat_job = self.after(340, lambda d=direction: self._repeat_step(d))

    def _repeat_step(self, direction: int):
        self._repeat_job = None
        if self._disabled or not self.winfo_exists():
            return
        self._step_by(direction)
        self._repeat_job = self.after(70, lambda d=direction: self._repeat_step(d))

    def _on_stepper_release(self, _event=None):
        self._cancel_repeat()

    def _cancel_repeat(self):
        job = self._repeat_job
        self._repeat_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass

    def _on_wheel(self, event):
        if self._disabled:
            return None
        delta = getattr(event, "delta", 0)
        if delta:
            self._step_by(1 if delta > 0 else -1)
            return "break"
        return None

    def _step_by(self, direction: int):
        if self._disabled:
            return
        try:
            cur = float(str(self._var.get()).strip() or self._low)
        except (ValueError, tk.TclError):
            cur = self._low
        nxt = max(self._low, min(self._high, cur + direction * self._step))
        if isinstance(self._var, tk.IntVar):
            self._var.set(int(round(nxt)))
        elif isinstance(self._var, tk.DoubleVar):
            self._var.set(round(nxt, 3))
        else:
            self._var.set(self._fmt(nxt))
        if callable(self._command):
            try:
                self._command()
            except Exception:
                pass

    def _render_stepper(self):
        c = self._stepper
        if not c.winfo_exists():
            return
        w = max(18, c.winfo_width() if c.winfo_width() > 4 else 18)
        h = max(20, c.winfo_height() if c.winfo_height() > 4 else self._stepper_h)
        mid = h // 2
        t = self._theme
        c.delete("all")
        if self._step_hover == 1:
            c.create_rectangle(0, 0, w, mid, fill=t.panel_3, outline="")
        elif self._step_hover == -1:
            c.create_rectangle(0, mid, w, h, fill=t.panel_3, outline="")
        c.create_line(2, mid, w - 2, mid, fill=t.line)
        up_col = t.line if self._disabled else (t.accent_hi if self._step_hover == 1 else t.muted)
        dn_col = t.line if self._disabled else (t.accent_hi if self._step_hover == -1 else t.muted)
        if ImageTk is not None:
            self._up_photo = ImageTk.PhotoImage(render_vector_icon("chevron_up", 9, up_col), master=c)
            self._dn_photo = ImageTk.PhotoImage(render_vector_icon("chevron_down", 9, dn_col), master=c)
            c.create_image(w / 2.0, mid / 2.0 + 0.5, image=self._up_photo, anchor="center")
            c.create_image(w / 2.0, mid + (h - mid) / 2.0 - 0.5, image=self._dn_photo, anchor="center")
        else:
            c.create_text(w / 2.0, mid / 2.0, text="^", fill=up_col, font=("Segoe UI", 7))
            c.create_text(w / 2.0, mid + (h - mid) / 2.0, text="v", fill=dn_col, font=("Segoe UI", 7))

    def get(self) -> str:
        return str(self.entry.get())

    def bind(self, sequence=None, func=None, add=None):
        if sequence in ("<Configure>", "<Map>", "<Destroy>", "<Enter>", "<Leave>"):
            return super().bind(sequence, func, add)
        return self.entry.bind(sequence, func, add)

    def configure(self, cnf=None, **kw):
        if "state" in kw:
            st = str(kw.pop("state"))
            self._disabled = (st == "disabled")
            self.entry.configure(state=st)
            self._stepper.configure(cursor="" if self._disabled else "hand2")
            if self._disabled:
                self._cancel_repeat()
                self._step_hover = 0
            self._render_stepper()
            self._sync_border()
        entry_keys = {"width", "font", "textvariable", "justify"}
        entry_kw = {k: kw.pop(k) for k in list(kw) if k in entry_keys}
        if entry_kw:
            self.entry.configure(**entry_kw)
        if cnf or kw:
            return super().configure(cnf, **kw)
        return None

    config = configure


class RoundedCombobox(RoundedFrame):
    """Editable rounded/square combobox with instant scrollable borderless dark popup & ttk.Combobox compatibility."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar | None,
        values: tuple[str, ...] | list[str],
        theme: AppTheme,
        *,
        command=None,
        postcommand=None,
        width: int = 14,
        bg: str | None = None,
        outer_bg: str | None = None,
        font_size: int = 8,
        height: int = 26,
        radius: int = 6,
    ):
        self._theme = theme
        self._var = variable if variable is not None else tk.StringVar(master=parent)
        self._values = tuple(str(v) for v in values)
        self._command = command
        self._postcommand = postcommand
        self._fill = bg or theme.panel_2
        self._font_size = int(font_size)
        self._height = int(height)
        self._focused = False
        self._hovered = False
        self._chev_hovered = False
        self._disabled = False
        self._popup: tk.Toplevel | None = None
        self._chev_photo = None
        self._select_callbacks: list = []
        super().__init__(
            parent, bg=self._fill, border=theme.line,
            outer_bg=outer_bg or parent.cget("bg"),
            radius=radius, padx=5, pady=2,
        )
        inner = tk.Frame(self, bg=self._fill, bd=0, highlightthickness=0)
        inner.pack(fill="both", expand=True)
        self.entry = tk.Entry(
            inner,
            textvariable=self._var,
            width=width,
            bg=self._fill,
            fg=theme.text,
            disabledbackground=self._fill,
            disabledforeground=theme.muted,
            insertbackground=theme.accent_hi,
            selectbackground=theme.primary,
            selectforeground=theme.primary_fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI", self._font_size),
        )
        self.entry.pack(side="left", fill="both", expand=True, padx=(2, 2))

        self._chev = tk.Canvas(
            inner, width=18, height=max(16, self._height - 6), bg=self._fill,
            bd=0, highlightthickness=0, cursor="hand2",
        )
        self._chev.pack(side="right", fill="y")
        self._render_chev()

        self.entry.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.entry.bind("<Down>", lambda _e: (self._open_menu(), "break")[1])
        self._chev.bind("<Enter>", lambda _e: self._set_chev_hover(True))
        self._chev.bind("<Leave>", lambda _e: self._set_chev_hover(False))
        self._chev.bind("<ButtonRelease-1>", self._open_menu)
        self._chev.bind("<Configure>", lambda _e: self._render_chev())
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.entry.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.entry.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _sync_border(self):
        t = self._theme
        if self._disabled:
            col = t.line
        elif self._focused or (self._popup is not None and self._popup.winfo_exists()):
            col = t.accent
        elif self._hovered or self._chev_hovered:
            col = t.panel_border
        else:
            col = t.line
        self.set_style(border=col)

    def _set_focus(self, focused: bool):
        if self._focused != focused:
            self._focused = focused
            self._sync_border()

    def _set_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if self._hovered != nh:
            self._hovered = nh
            self._sync_border()

    def _set_chev_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if self._chev_hovered != nh:
            self._chev_hovered = nh
            self._render_chev()
            self._sync_border()

    def _render_chev(self):
        c = self._chev
        if not c.winfo_exists():
            return
        w = max(20, c.winfo_width() if c.winfo_width() > 4 else 20)
        h = max(18, c.winfo_height() if c.winfo_height() > 4 else max(18, self._height - 4))
        t = self._theme
        c.delete("all")
        if self._chev_hovered:
            c.create_rectangle(1, 1, w - 1, h - 1, fill=t.panel_3, outline="")
        col = t.line if self._disabled else (t.accent_hi if self._chev_hovered else t.muted)
        if ImageTk is not None:
            self._chev_photo = ImageTk.PhotoImage(render_vector_icon("chevron_down", 10, col), master=c)
            c.create_image(w / 2.0, h / 2.0, image=self._chev_photo, anchor="center")
        else:
            c.create_text(w / 2.0, h / 2.0, text="v", fill=col, font=("Segoe UI", 8))

    def _on_destroy(self, event):
        if event.widget is self:
            self._close_popup()

    def _close_popup(self):
        pop = self._popup
        self._popup = None
        if pop is not None and pop.winfo_exists():
            try:
                pop.grab_release()
            except tk.TclError:
                pass
            try:
                pop.destroy()
            except tk.TclError:
                pass
        self._sync_border()

    def _choose(self, value: str):
        self._close_popup()
        self._var.set(value)
        try:
            self.event_generate("<<ComboboxSelected>>")
        except tk.TclError:
            if callable(self._command):
                self._command()

    def _open_menu(self, _event=None):
        if self._disabled:
            return
        if self._popup is not None and self._popup.winfo_exists():
            self._close_popup()
            return
        if callable(self._postcommand):
            try:
                self._postcommand()
            except Exception:
                pass
        if not self._values:
            return
        t = self._theme
        top = tk.Toplevel(self)
        top.withdraw()
        top.overrideredirect(True)
        try:
            top.attributes("-topmost", True)
        except tk.TclError:
            pass
        top.configure(bg=t.panel_border)
        self._popup = top
        self._sync_border()

        f = _get_font(self._font_size + 1, False, self)
        trig_w = max(self.winfo_width(), 120)
        sample_vals = self._values[:80]
        max_item_w = max((f.measure(v) for v in sample_vals), default=60) + 28
        pop_w = max(trig_w, min(320, max_item_w))

        shell = RoundedFrame(
            top, bg=t.panel_2, border=t.panel_border, outer_bg=t.panel_border,
            radius=7, padx=4, pady=4,
        )
        shell.pack(fill="both", expand=True)

        visible_vals = self._values[:160]
        cur = self.get()
        scroll_canvas = None
        if len(visible_vals) > 9:
            scroll_canvas = tk.Canvas(shell, bg=t.panel_2, bd=0, highlightthickness=0, width=pop_w - 8, height=240)
            scroll_canvas.pack(fill="both", expand=True)
            item_host = tk.Frame(scroll_canvas, bg=t.panel_2)
            win_id = scroll_canvas.create_window((0, 0), window=item_host, anchor="nw")
            item_host.bind("<Configure>", lambda _e: scroll_canvas.configure(scrollregion=scroll_canvas.bbox("all")))
            scroll_canvas.bind("<Configure>", lambda e: scroll_canvas.itemconfigure(win_id, width=e.width))
        else:
            item_host = shell

        def _scroll_pop(ev):
            if scroll_canvas is not None and scroll_canvas.winfo_exists():
                delta = -1 if getattr(ev, "delta", 0) > 0 else 1
                scroll_canvas.yview_scroll(delta * 2, "units")

        for val in visible_vals:
            is_cur = (val == cur)
            r_bg = mix_hex(t.panel_2, t.primary, 0.28) if is_cur else t.panel_2
            r_fg = t.accent_hi if (is_cur and t.name != "Modern") else t.text
            lbl = tk.Label(
                item_host, text=val, bg=r_bg, fg=r_fg,
                font=("Segoe UI", self._font_size + 1, "bold" if is_cur else "normal"),
                anchor="w", padx=9, pady=4, cursor="hand2",
            )
            lbl.pack(fill="x")
            lbl.bind("<Enter>", lambda _e, w=lbl, c=is_cur: w.configure(bg=t.primary if c else t.panel_3))
            lbl.bind("<Leave>", lambda _e, w=lbl, b=r_bg: w.configure(bg=b))
            lbl.bind("<ButtonRelease-1>", lambda _e, v=val: self._choose(v))
            if scroll_canvas is not None:
                lbl.bind("<MouseWheel>", _scroll_pop)

        if scroll_canvas is not None:
            scroll_canvas.bind("<MouseWheel>", _scroll_pop)
            top.bind("<MouseWheel>", _scroll_pop)

        top.update_idletasks()
        pop_h = min(260, top.winfo_reqheight())
        rx = self.winfo_rootx()
        ry = self.winfo_rooty() + self.winfo_height() + 2
        scr_h = self.winfo_screenheight()
        if ry + pop_h > scr_h - 16:
            ry = max(8, self.winfo_rooty() - pop_h - 2)

        top.geometry(f"{pop_w}x{pop_h}+{rx}+{ry}")
        top.deiconify()
        top.lift()
        top.focus_set()

        def _outside_click(ev):
            if top.winfo_exists():
                px, py = top.winfo_rootx(), top.winfo_rooty()
                if not (px <= ev.x_root <= px + top.winfo_width() and py <= ev.y_root <= py + top.winfo_height()):
                    self._close_popup()

        top.bind("<Escape>", lambda _e: self._close_popup())
        top.bind("<FocusOut>", lambda _e: self.after(10, lambda: self._close_popup() if (self._popup is top and not top.focus_get()) else None))
        top.bind("<Button-1>", _outside_click)
        try:
            top.grab_set()
        except tk.TclError:
            pass

    def get(self) -> str:
        return str(self._var.get())

    def set(self, value: str):
        self._var.set(str(value))

    def cget(self, key: str):
        if key == "values":
            return self._values
        return super().cget(key)

    def __getitem__(self, key: str):
        if key == "values":
            return self._values
        return super().__getitem__(key)

    def __setitem__(self, key: str, value):
        if key == "values":
            self.configure(values=value)
            return
        super().__setitem__(key, value)

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<ComboboxSelected>>" and callable(func):
            if not add:
                self._select_callbacks.clear()
            self._select_callbacks.append(func)
            return super().bind(sequence, func, add)
        if sequence in ("<Configure>", "<Map>", "<Destroy>", "<Enter>", "<Leave>"):
            return super().bind(sequence, func, add)
        return self.entry.bind(sequence, func, add)

    def event_generate(self, sequence, **kw):
        if sequence == "<<ComboboxSelected>>":
            if self._select_callbacks:
                for fn in tuple(self._select_callbacks):
                    fn(None)
            elif callable(self._command):
                self._command()
            return None
        return super().event_generate(sequence, **kw)

    def configure(self, cnf=None, **kw):
        if "values" in kw:
            self._values = tuple(str(v) for v in kw.pop("values"))
        if "postcommand" in kw:
            self._postcommand = kw.pop("postcommand")
        if "state" in kw:
            st = str(kw.pop("state"))
            self._disabled = (st == "disabled")
            self.entry.configure(state=st)
            self._chev.configure(cursor="" if self._disabled else "hand2")
            self._render_chev()
            self._sync_border()
        if cnf or kw:
            return super().configure(cnf, **kw)
        return None

    config = configure


class RoundedColorSwatch(tk.Canvas):
    """Crisp rounded/square color swatch button obeying global corner mode with tk.Button bg/config compatibility."""

    def __init__(
        self,
        parent: tk.Misc,
        color: str,
        theme: AppTheme,
        *,
        command=None,
        text: str = "",
        fg: str | None = None,
        width: int = 34,
        height: int = 22,
        radius: int = 5,
        outer_bg: str | None = None,
    ):
        self._color = str(color)
        self._theme = theme
        self._command = command
        self._text = str(text)
        self._fg = fg
        self._swatch_w = max(24, int(width))
        self._swatch_h = max(18, int(height))
        self._radius = int(radius)
        self._outer_bg = outer_bg or parent.cget("bg")
        self._hovered = False
        self._photo = None
        self._painted_corners: str | None = None
        super().__init__(
            parent, width=self._swatch_w, height=self._swatch_h, bg=self._outer_bg,
            bd=0, highlightthickness=0, cursor="hand2",
        )
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Map>", self._on_map, add="+")
        self._render()

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self._render()

    def refresh_corners(self):
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render()

    def _set_hover(self, hovered: bool):
        if self._hovered != hovered:
            self._hovered = hovered
            self._render()

    def _on_click(self, _event=None):
        if callable(self._command):
            self._command()

    def _render(self):
        if not self.winfo_exists():
            return
        self._painted_corners = _UI_CORNERS
        t = self._theme
        rim = t.accent_hi if self._hovered else t.line
        self.delete("all")
        if ImageTk is not None:
            ph = ImageTk.PhotoImage(
                _render_rounded_box_img(self._swatch_w, self._swatch_h, self._outer_bg, self._color, rim, self._radius, 1),
                master=self,
            )
            self._photo = ph
            self.create_image(0, 0, image=ph, anchor="nw")
        else:
            self.create_rectangle(1, 1, self._swatch_w - 2, self._swatch_h - 2, fill=self._color, outline=rim)
        if self._text:
            ink = self._fg or "#ffffff"
            self.create_text(self._swatch_w / 2.0, self._swatch_h / 2.0, text=self._text, fill=ink, font=("Segoe UI", 8, "bold"))

    def cget(self, key: str):
        if key in ("bg", "background"):
            return self._color
        return super().cget(key)

    def configure(self, cnf=None, **kw):
        changed = False
        for k in ("bg", "background", "activebackground"):
            if k in kw:
                self._color = str(kw.pop(k))
                changed = True
        if "text" in kw:
            self._text = str(kw.pop("text"))
            changed = True
        if "fg" in kw:
            self._fg = str(kw.pop("fg"))
            changed = True
        if changed:
            self._render()
        if cnf or kw:
            return super().configure(cnf, **kw)
        return None

    config = configure


class RoundedSlider(tk.Canvas):
    """Lush gradient-track custom slider obeying global rounded/square corners (zero flicker on drag)."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.DoubleVar,
        theme: AppTheme,
        *,
        from_: float = 0.0,
        to: float = 100.0,
        length: int = 235,
        command=None,
        on_press=None,
        on_release=None,
        bg: str | None = None,
    ):
        self._theme = theme
        self._var = variable
        self._from = float(from_)
        self._to = float(to)
        self._command = command
        self._on_press = on_press
        self._on_release = on_release
        self._bg = bg or parent.cget("bg")
        self._hovered = False
        self._dragging = False
        self._disabled = False
        self._geom_w = 0
        self._track_id = None
        self._fill_id = None
        self._thumb_id = None
        self._painted_corners: str | None = None
        super().__init__(
            parent, width=int(length), height=20, bg=self._bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_map, add="+")
        self._trace_id = self._var.trace_add("write", lambda *_: self._render(rebuild=False))
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_configure(self, event=None):
        w = max(24, event.width if (event is not None and event.width > 4) else int(self["width"]))
        if self._geom_w == w and self._track_id is not None and self._painted_corners == _UI_CORNERS:
            return
        self._render(rebuild=True)

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self._render(rebuild=True)

    def refresh_corners(self):
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render(rebuild=True)

    def _on_destroy(self, event):
        if event.widget is self and self._trace_id:
            try:
                self._var.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    def configure(self, cnf=None, **kw):
        if "state" in kw:
            st = str(kw.pop("state"))
            self._disabled = (st == "disabled")
            super().configure(cursor="" if self._disabled else "hand2")
            self._render(rebuild=False)
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure

    def _set_hover(self, hovered: bool):
        nh = bool(hovered and not self._disabled)
        if self._hovered != nh:
            self._hovered = nh
            self._render(rebuild=False)

    def _value_from_x(self, x: float) -> float:
        w = max(24, self.winfo_width() if self.winfo_width() > 4 else int(self["width"]))
        pad = 9.0
        frac = max(0.0, min(1.0, (x - pad) / max(1.0, w - pad * 2.0)))
        return self._from + frac * (self._to - self._from)

    def _update_from_x(self, x: float):
        if self._disabled:
            return
        val = self._value_from_x(x)
        self._var.set(val)
        if callable(self._command):
            self._command(val)
        self._render(rebuild=False)

    def _press(self, event):
        if self._disabled:
            return
        self._dragging = True
        if callable(self._on_press):
            self._on_press(event)
        self._update_from_x(event.x)

    def _drag(self, event):
        if self._dragging:
            self._update_from_x(event.x)

    def _release(self, event):
        if self._dragging:
            self._dragging = False
            self._render(rebuild=False)
            if callable(self._on_release):
                self._on_release(event)

    def _render(self, rebuild: bool = False):
        if not self.winfo_exists():
            return
        w = max(24, self.winfo_width() if self.winfo_width() > 4 else int(self["width"]))
        h = 20
        try:
            cur = float(self._var.get())
        except (TypeError, ValueError, tk.TclError):
            cur = self._from
        span = max(1e-6, self._to - self._from)
        frac = max(0.0, min(1.0, (cur - self._from) / span))
        t = self._theme
        pad = 9.0
        cy = h * 0.5
        th = 5.0
        tx = pad + frac * max(1.0, w - pad * 2.0)

        if self._disabled:
            fill_col = t.line
            thumb_fill = t.panel_3
            thumb_rim = t.line
        else:
            fill_col = mix_hex(t.primary, t.accent, 0.36 if t.name != "Modern" else 0.12)
            if self._hovered or self._dragging:
                fill_col = mix_hex(fill_col, t.accent_hi, 0.22)
            thumb_fill = "#f6e7cf" if t.name != "Modern" else "#f4f5f8"
            thumb_rim = t.accent_hi if (self._hovered or self._dragging) else t.accent
        tr = 6.5 if ((self._hovered or self._dragging) and not self._disabled) else 6.0

        if rebuild or self._geom_w != w or self._track_id is None or self._painted_corners != _UI_CORNERS:
            self._painted_corners = _UI_CORNERS
            self._geom_w = w
            self.delete("all")
            self._track_id = self.create_polygon(
                rounded_rect_points(pad, cy - th * 0.5, w - pad, cy + th * 0.5, th * 0.5),
                smooth=False, fill=t.panel_3, outline="",
            )
            self._fill_id = self.create_polygon(
                rounded_rect_points(pad, cy - th * 0.5, max(pad + 2.0, tx), cy + th * 0.5, th * 0.5),
                smooth=False, fill=fill_col, outline="",
            )
            if is_rounded_ui():
                self._thumb_id = self.create_oval(
                    tx - tr, cy - tr, tx + tr, cy + tr,
                    fill=thumb_fill, outline=thumb_rim, width=2,
                )
            else:
                self._thumb_id = self.create_rectangle(
                    tx - tr, cy - tr, tx + tr, cy + tr,
                    fill=thumb_fill, outline=thumb_rim, width=2,
                )
        else:
            if tx > pad + 1.5:
                self.coords(self._fill_id, *rounded_rect_points(pad, cy - th * 0.5, tx, cy + th * 0.5, th * 0.5))
                self.itemconfigure(self._fill_id, fill=fill_col, state="normal")
            else:
                self.itemconfigure(self._fill_id, state="hidden")
            self.coords(self._thumb_id, tx - tr, cy - tr, tx + tr, cy + tr)
            self.itemconfigure(self._thumb_id, fill=thumb_fill, outline=thumb_rim)


class NavRailRow(tk.Canvas):
    """Single-canvas nav rail item with smooth sliding collapse width, cached hover states & zero flicker."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        icon_key: str,
        accent_hex: str,
        theme: AppTheme,
        command,
        *,
        collapsed: bool = False,
        count_text: str | None = None,
    ):
        self._title = title
        self._icon_key = icon_key
        self._accent_hex = accent_hex
        self._theme = theme
        self._command = command
        self._collapsed = bool(collapsed)
        self._count_text = count_text
        self._active = False
        self._hovered = False
        self._bg_photos: dict[tuple, object] = {}
        self._icon_photos: dict[tuple, object] = {}
        self._items_built = False
        self._painted_corners: str | None = None
        self._h = 34
        super().__init__(
            parent, height=self._h, width=42 if collapsed else 158,
            bg=theme.panel, bd=0, highlightthickness=0, cursor="hand2",
        )
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_map, add="+")
        self._render()

    def _on_configure(self, event=None):
        w = max(34, event.width if (event is not None and event.width > 4) else int(self["width"]))
        if getattr(self, "_last_render_w", None) == w and self._painted_corners == _UI_CORNERS:
            return
        self._render()

    def _on_map(self, _event=None):
        if self._painted_corners != _UI_CORNERS:
            self.refresh_corners()

    def refresh_corners(self):
        self._bg_photos.clear()
        self._icon_photos.clear()
        self._painted_corners = None
        if self.winfo_exists() and self.winfo_ismapped():
            self._render()

    def set_collapsed(self, collapsed: bool):
        collapsed = bool(collapsed)
        if self._collapsed != collapsed:
            self._collapsed = collapsed
            self.configure(width=42 if collapsed else 158)
            self._render()

    def _on_click(self, _e=None):
        if callable(self._command):
            self._command()
        return "break"

    def invoke(self):
        return self._on_click()

    def set_active(self, active: bool):
        if self._active != bool(active):
            self._active = bool(active)
            self._render()

    def set_count(self, count_text: str | None):
        text = str(count_text) if count_text else None
        if self._count_text != text:
            self._count_text = text
            self._render()

    def _set_hover(self, hovered: bool):
        if self._hovered != bool(hovered):
            self._hovered = bool(hovered)
            self._render()

    def cget(self, key: str):
        if key == "text":
            return "" if self._collapsed else self._title
        return super().cget(key)

    def _render(self):
        if not self.winfo_exists():
            return
        w = max(34, self.winfo_width() if self.winfo_width() > 4 else int(self["width"]))
        h = self._h
        t = self._theme
        self._painted_corners = _UI_CORNERS
        self._last_render_w = w

        if self._active:
            fill = mix_hex(t.panel_2, t.accent, 0.12) if t.name != "Modern" else t.panel_3
            rim = t.accent if t.name != "Modern" else t.panel_border
        elif self._hovered:
            fill = t.panel_2
            rim = t.line
        else:
            fill = t.panel
            rim = t.panel

        if not self._items_built:
            self._items_built = True
            self.delete("all")
            if ImageTk is not None:
                self._bg_id = self.create_image(0, 0, anchor="nw", state="hidden")
                self._icon_id = self.create_image(18, h // 2, anchor="center")
            else:
                self._bg_id = self.create_rectangle(1, 1, w - 2, h - 2, fill=fill, outline=rim, state="hidden")
                self._icon_id = None
            self._txt_id = self.create_text(36, h / 2.0, text=self._title, fill=t.muted, font=("Segoe UI", 9, "bold"), anchor="w")
            self._cnt_id = self.create_text(
                w - 10, h / 2.0, text=self._count_text or "", fill=t.muted,
                font=("Segoe UI", 8, "bold"), anchor="e", state="hidden",
            )

        rad = ui_radius(8)
        if self._active or self._hovered:
            if ImageTk is not None:
                bkey = (w, h, fill, rim, rad)
                ph = self._bg_photos.get(bkey)
                if ph is None:
                    ph = ImageTk.PhotoImage(_render_rounded_box_img(w, h, t.panel, fill, rim, rad, 1), master=self)
                    if len(self._bg_photos) > 24:
                        self._bg_photos.clear()
                    self._bg_photos[bkey] = ph
                self.itemconfigure(self._bg_id, image=ph, state="normal")
            else:
                self.coords(self._bg_id, 1, 1, w - 2, h - 2)
                self.itemconfigure(self._bg_id, fill=fill, outline=rim, state="normal")
        else:
            self.itemconfigure(self._bg_id, state="hidden")

        if ImageTk is not None and self._icon_id is not None:
            ikey = (self._active, fill, _UI_CORNERS)
            iph = self._icon_photos.get(ikey)
            if iph is None:
                im = render_nav_badge_icon(self._icon_key, 22, self._accent_hex, fill, active=self._active, pad_right=0)
                iph = ImageTk.PhotoImage(im, master=self)
                if len(self._icon_photos) > 12:
                    self._icon_photos.clear()
                self._icon_photos[ikey] = iph
            ix = (w // 2) if w <= 50 else 18
            self.itemconfigure(self._icon_id, image=iph)
            self.coords(self._icon_id, ix, h // 2)

        # Smoothly reveal/hide labels during horizontal sidebar slide without text clipping into the icon.
        label_alpha = 0.0 if (self._collapsed and w <= 56) else max(0.0, min(1.0, (w - 64.0) / 56.0))
        if label_alpha > 0.04:
            fg = (t.text if t.name == "Modern" else t.accent_hi) if self._active else (t.text if self._hovered else t.muted)
            self.itemconfigure(self._txt_id, fill=mix_hex(fill, fg, label_alpha), state="normal")
            if self._cnt_id is not None:
                if self._count_text and w >= 112:
                    cfg = t.accent_hi if self._active else mix_hex(t.panel, t.muted, 0.78)
                    self.coords(self._cnt_id, w - 10, h / 2.0)
                    self.itemconfigure(self._cnt_id, text=self._count_text, fill=mix_hex(fill, cfg, label_alpha), state="normal")
                else:
                    self.itemconfigure(self._cnt_id, state="hidden")
        else:
            self.itemconfigure(self._txt_id, state="hidden")
            if self._cnt_id is not None:
                self.itemconfigure(self._cnt_id, state="hidden")


def refresh_ui_corners(root: tk.Misc | None) -> None:
    """Repaint global rounded/square corners across existing widgets in-place (zero rebuild)."""
    if root is None or not root.winfo_exists():
        return
    stack = [root]
    while stack:
        w = stack.pop()
        fn = getattr(w, "refresh_corners", None)
        if callable(fn):
            try:
                fn()
            except tk.TclError:
                pass
        try:
            stack.extend(w.winfo_children())
        except tk.TclError:
            pass


class Win32SlideStage:
    """Zero-tear 120fps double-buffered Win32 BitBlt compositor for sliding multi-widget panels."""

    _SRCCOPY = 0x00CC0020

    def __init__(self, container: tk.Misc, bg_hex: str):
        self._container = container
        self._closed = False
        self._frame: tk.Frame | None = None
        self._stage_hwnd = 0
        self._hdc_dst = 0
        self._hdc_src = 0
        self._hbmp_src = 0
        self._old_src = 0
        self._hdc_buf = 0
        self._hbmp_buf = 0
        self._old_buf = 0
        self._brushes: dict[str, int] = {}
        self.width = 0
        self.height = 0
        self.ok = False

        if sys.platform != "win32" or not container.winfo_exists() or not container.winfo_viewable():
            return

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        rc = wintypes.RECT()
        pt = wintypes.POINT(0, 0)
        hwnd = container.winfo_id()
        if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
            return
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        w, h = int(rc.right), int(rc.bottom)
        if w < 16 or h < 16:
            return
        self.width, self.height = w, h

        # 1. Snapshot exact live screen pixels of container BEFORE covering it (~1-4 ms).
        hdc_scr = user32.GetDC(0)
        if not hdc_scr:
            return
        try:
            self._hdc_src = gdi32.CreateCompatibleDC(hdc_scr)
            self._hbmp_src = gdi32.CreateCompatibleBitmap(hdc_scr, w, h)
            self._old_src = gdi32.SelectObject(self._hdc_src, self._hbmp_src)
            gdi32.BitBlt(self._hdc_src, 0, 0, w, h, hdc_scr, pt.x, pt.y, self._SRCCOPY)

            self._hdc_buf = gdi32.CreateCompatibleDC(hdc_scr)
            self._hbmp_buf = gdi32.CreateCompatibleBitmap(hdc_scr, w, h)
            self._old_buf = gdi32.SelectObject(self._hdc_buf, self._hbmp_buf)
            gdi32.BitBlt(self._hdc_buf, 0, 0, w, h, self._hdc_src, 0, 0, self._SRCCOPY)
        finally:
            user32.ReleaseDC(0, hdc_scr)

        # 2. Place a single lightweight cover Frame over container & blit initial frame immediately.
        stage = tk.Frame(container, bg=bg_hex, bd=0, highlightthickness=0)
        stage.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        stage.lift()
        stage.update_idletasks()
        self._frame = stage
        self._stage_hwnd = stage.winfo_id()
        self._hdc_dst = user32.GetDC(self._stage_hwnd)
        if not self._hdc_dst:
            self.close()
            return
        self.present()
        stage.bind("<Expose>", lambda _e: self.present() if not self._closed else None)
        stage.bind("<Destroy>", lambda e: self.close() if e.widget is stage else None, add="+")
        self.ok = True

    def _brush(self, hex_col: str) -> int:
        b = self._brushes.get(hex_col)
        if b is None:
            r, g, bl, _ = hex_to_rgba(hex_col)
            colorref = (bl << 16) | (g << 8) | r
            b = ctypes.windll.gdi32.CreateSolidBrush(colorref)
            self._brushes[hex_col] = b
        return b

    def fill_rect(self, x0: int, y0: int, x1: int, y1: int, hex_col: str) -> None:
        if self._closed or not self._hdc_buf or x1 <= x0 or y1 <= y0:
            return
        rc = wintypes.RECT(int(x0), int(y0), int(x1), int(y1))
        ctypes.windll.user32.FillRect(self._hdc_buf, ctypes.byref(rc), self._brush(hex_col))

    def blit_src(self, dx: int, dy: int, w: int, h: int, sx: int, sy: int, src_dc: int | None = None) -> None:
        if self._closed or not self._hdc_buf or w <= 0 or h <= 0:
            return
        dc = self._hdc_src if src_dc is None else src_dc
        if dc:
            ctypes.windll.gdi32.BitBlt(
                self._hdc_buf, int(dx), int(dy), int(w), int(h), dc, int(sx), int(sy), self._SRCCOPY,
            )

    def snapshot_rect_to_dc(self, x: int, y: int, w: int, h: int) -> tuple[int, int, int] | None:
        """Copy a sub-rectangle from src into an independent HBITMAP/DC that outlives this stage."""
        if self._closed or not self._hdc_src or w <= 0 or h <= 0:
            return None
        gdi32 = ctypes.windll.gdi32
        dc = gdi32.CreateCompatibleDC(self._hdc_src)
        bmp = gdi32.CreateCompatibleBitmap(self._hdc_src, int(w), int(h))
        old = gdi32.SelectObject(dc, bmp)
        gdi32.BitBlt(dc, 0, 0, int(w), int(h), self._hdc_src, int(x), int(y), self._SRCCOPY)
        return (dc, bmp, old)

    @staticmethod
    def free_dc_snapshot(snap: tuple[int, int, int] | None) -> None:
        if not snap or sys.platform != "win32":
            return
        dc, bmp, old = snap
        gdi32 = ctypes.windll.gdi32
        try:
            gdi32.SelectObject(dc, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(dc)
        except Exception:
            pass

    def present(self) -> None:
        if self._closed or not self._hdc_dst or not self._hdc_buf:
            return
        ctypes.windll.gdi32.BitBlt(
            self._hdc_dst, 0, 0, self.width, self.height, self._hdc_buf, 0, 0, self._SRCCOPY,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.ok = False
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        if self._hdc_dst and self._stage_hwnd:
            try:
                user32.ReleaseDC(self._stage_hwnd, self._hdc_dst)
            except Exception:
                pass
            self._hdc_dst = 0
        for dc, bmp, old in ((self._hdc_buf, self._hbmp_buf, self._old_buf), (self._hdc_src, self._hbmp_src, self._old_src)):
            if dc:
                try:
                    gdi32.SelectObject(dc, old)
                    gdi32.DeleteObject(bmp)
                    gdi32.DeleteDC(dc)
                except Exception:
                    pass
        self._hdc_buf = self._hbmp_buf = self._old_buf = 0
        self._hdc_src = self._hbmp_src = self._old_src = 0
        for br in self._brushes.values():
            try:
                gdi32.DeleteObject(br)
            except Exception:
                pass
        self._brushes.clear()
        frame = self._frame
        self._frame = None
        if frame is not None:
            try:
                if frame.winfo_exists():
                    frame.destroy()
            except tk.TclError:
                pass


def slide_pack_widget(
    widget: tk.Misc,
    show: bool,
    *,
    pack_kwargs: dict | None = None,
    duration_ms: int = 160,
    on_done=None,
) -> None:
    """Smoothly slide a packed container open/closed vertically (120Hz paced; instant fallback when headless)."""
    if not widget.winfo_exists():
        return
    prev_job = getattr(widget, "_slide_pack_job", None)
    if prev_job is not None:
        try:
            widget.after_cancel(prev_job)
        except tk.TclError:
            pass
        widget._slide_pack_job = None
        if getattr(widget, "_slide_pack_hires", False):
            widget._slide_pack_hires = False
            release_hires_timer()

    if not getattr(widget, "_slide_pack_destroy_bound", False):
        widget._slide_pack_destroy_bound = True
        def _on_slide_destroy(ev, w=widget):
            if ev.widget is w and getattr(w, "_slide_pack_hires", False):
                w._slide_pack_hires = False
                w._slide_pack_job = None
                release_hires_timer()
        try:
            widget.bind("<Destroy>", _on_slide_destroy, add="+")
        except tk.TclError:
            pass

    kw = dict(pack_kwargs or {})
    parent = getattr(widget, "master", None)
    viewable = bool(parent is not None and parent.winfo_exists() and parent.winfo_viewable())

    def _release_slide():
        if getattr(widget, "_slide_pack_hires", False):
            widget._slide_pack_hires = False
            release_hires_timer()

    if show:
        if not viewable:
            widget.pack_propagate(True)
            if not widget.winfo_manager():
                widget.pack(**kw)
            if callable(on_done):
                on_done()
            return
        widget.pack_propagate(True)
        if not widget.winfo_manager():
            widget.pack(**kw)
        widget.update_idletasks()
        target_h = max(1, widget.winfo_reqheight())
        if target_h <= 8:
            if callable(on_done):
                on_done()
            return
        widget.pack_propagate(False)
        widget.configure(height=2)
        widget._slide_pack_hires = acquire_hires_timer()
        t0 = time.perf_counter()
        dur = max(0.05, duration_ms / 1000.0)

        def _tick_open():
            widget._slide_pack_job = None
            if not widget.winfo_exists():
                _release_slide()
                return
            u = min(1.0, (time.perf_counter() - t0) / dur)
            cur_h = max(2, round(2 + (target_h - 2) * ease_out_quart(u)))
            try:
                widget.configure(height=cur_h)
            except tk.TclError:
                _release_slide()
                return
            if u < 1.0:
                widget._slide_pack_job = widget.after(8, _tick_open)
            else:
                _release_slide()
                widget.pack_propagate(True)
                if callable(on_done):
                    on_done()

        widget._slide_pack_job = widget.after(8, _tick_open)
    else:
        if not widget.winfo_manager():
            if callable(on_done):
                on_done()
            return
        if not viewable:
            widget.pack_propagate(True)
            widget.pack_forget()
            if callable(on_done):
                on_done()
            return
        start_h = max(1, widget.winfo_height() or widget.winfo_reqheight())
        if start_h <= 8:
            widget.pack_propagate(True)
            widget.pack_forget()
            if callable(on_done):
                on_done()
            return
        widget.pack_propagate(False)
        widget.configure(height=start_h)
        widget._slide_pack_hires = acquire_hires_timer()
        t0 = time.perf_counter()
        dur = max(0.05, duration_ms / 1000.0)

        def _tick_close():
            widget._slide_pack_job = None
            if not widget.winfo_exists():
                _release_slide()
                return
            u = min(1.0, (time.perf_counter() - t0) / dur)
            cur_h = max(1, round(start_h * (1.0 - ease_out_quart(u))))
            if u < 1.0 and cur_h > 2:
                try:
                    widget.configure(height=cur_h)
                except tk.TclError:
                    _release_slide()
                    return
                widget._slide_pack_job = widget.after(8, _tick_close)
            else:
                _release_slide()
                widget.pack_propagate(True)
                widget.pack_forget()
                if callable(on_done):
                    on_done()

        widget._slide_pack_job = widget.after(8, _tick_close)
