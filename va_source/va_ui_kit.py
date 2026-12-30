"""Reusable Vaal design-system primitives for VaalAuras (Tkinter + 4x PIL + 60fps animations)."""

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
    import ctypes
    from ctypes import wintypes


def ease_out_cubic(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 3


def mix_hex(color_a: str, color_b: str, weight: float) -> str:
    """Linearly blend two #rrggbb colors; weight=0 returns color_a, weight=1 returns color_b."""
    t = max(0.0, min(1.0, float(weight)))
    ra, ga, ba, _ = hex_to_rgba(color_a)
    rb, gb, bb, _ = hex_to_rgba(color_b)
    r = round(ra + (rb - ra) * t)
    g = round(ga + (gb - ga) * t)
    b = round(ba + (bb - ba) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def apply_dark_titlebar(window, theme: AppTheme | None = None) -> None:
    """Apply Windows DWM immersive dark mode and themed caption color to any Tk window."""
    if sys.platform != "win32":
        return
    resolved = theme or get_app_theme()
    try:
        window.update_idletasks()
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


@lru_cache(maxsize=256)
def render_vector_icon(name: str, size: int, color: str) -> Image.Image:
    """Return a 4x-supersampled transparent RGBA vector icon PIL image."""
    scale = 4
    s = max(12, int(size)) * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    _draw_vector_glyph(draw, name, s, hex_to_rgba(color, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def render_nav_badge_icon(
    name: str, size: int, accent_hex: str, surface_hex: str, active: bool = False, pad_right: int = 0,
) -> Image.Image:
    """Render a tinted squircle icon badge for navigation rail items."""
    scale = 4
    s = max(16, int(size)) * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fill_hex = mix_hex(surface_hex, accent_hex, 0.26 if active else 0.15)
    rim_hex = mix_hex(surface_hex, accent_hex, 0.68 if active else 0.42)
    glyph_hex = mix_hex(accent_hex, "#ffffff", 0.28 if active else 0.14)
    rad = round(s * 0.24)
    draw.rounded_rectangle(
        (2, 2, s - 3, s - 3),
        radius=rad,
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
    rad = round(min(sw, sh) * 0.25)
    pad = scale // 2

    fill_alpha = 222 if hovered else 192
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
    rad = (radius * scale) if radius is not None else (sh // 2)
    pad = max(1, scale // 2)
    draw.rounded_rectangle(
        (pad, pad, sw - pad - 1, sh - pad - 1),
        radius=min(rad, sh // 2),
        fill=hex_to_rgba(fill_hex, alpha),
        outline=hex_to_rgba(rim_hex, 235),
        width=scale,
    )
    base.alpha_composite(overlay)
    return base.resize((w, h), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def _render_rounded_box_img(
    w: int, h: int, outer_bg: str, fill_hex: str, border_hex: str, radius: int, border_w: int = 1,
) -> Image.Image:
    """Cached 2x-supersampled rounded rectangle surface."""
    aa = 2
    sw, sh = max(4, w) * aa, max(4, h) * aa
    img = Image.new("RGBA", (sw, sh), hex_to_rgba(outer_bg, 255))
    draw = ImageDraw.Draw(img)
    pad = max(1, (border_w * aa) // 2)
    draw.rounded_rectangle(
        (pad, pad, sw - pad - 1, sh - pad - 1),
        radius=min(radius * aa, min(sw, sh) // 2),
        fill=hex_to_rgba(fill_hex, 255),
        outline=hex_to_rgba(border_hex, 255),
        width=max(1, border_w * aa),
    )
    return img.resize((max(2, w), max(2, h)), Image.Resampling.LANCZOS)


class RoundedFrame(tk.Frame):
    """Real Tk Frame with native pack/grid auto-sizing AND smooth anti-aliased rounded corners."""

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
        super().__init__(parent, bg=self._outer_bg, padx=padx, pady=pady, bd=0, highlightthickness=0, cursor=cursor)
        self._bg_lbl = tk.Label(self, bg=self._outer_bg, bd=0, highlightthickness=0, cursor=cursor)
        self._bg_lbl.place(
            x=-self._padx, y=-self._pady,
            relwidth=1.0, relheight=1.0,
            width=self._padx * 2, height=self._pady * 2,
        )
        self._bg_lbl.lower()
        self.bind("<Configure>", self._on_resize, add="+")

    def cget(self, key: str):
        if key in ("bg", "background"):
            return self._fill_bg
        return super().cget(key)

    def __getitem__(self, key: str):
        return self.cget(key)

    def _on_resize(self, event=None):
        w = event.width if event is not None else self.winfo_width()
        h = event.height if event is not None else self.winfo_height()
        if w < 6 or h < 6 or (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        self._paint(w, h)

    def _paint(self, w: int, h: int):
        if ImageTk is None or not self.winfo_exists():
            return
        img = _render_rounded_box_img(w, h, self._outer_bg, self._fill_bg, self._border_col, self._radius, self._border_w)
        ph = ImageTk.PhotoImage(img, master=self)
        self._bg_photo = ph
        self._bg_lbl.configure(image=ph)
        self._bg_lbl.lower()

    def set_style(self, *, bg: str | None = None, border: str | None = None, outer_bg: str | None = None, border_w: int | None = None):
        changed = False
        if bg is not None and bg != self._fill_bg:
            self._fill_bg = bg
            changed = True
        if border is not None and border != self._border_col:
            self._border_col = border
            changed = True
        if outer_bg is not None and outer_bg != self._outer_bg:
            self._outer_bg = outer_bg
            super().configure(bg=outer_bg)
            self._bg_lbl.configure(bg=outer_bg)
            changed = True
        if border_w is not None and border_w != self._border_w:
            self._border_w = border_w
            changed = True
        if changed:
            w, h = self.winfo_width(), self.winfo_height()
            if w >= 6 and h >= 6:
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
        self.bind("<Configure>", lambda _e: self._render())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render()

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
            return (
                t.primary, t.primary_hover, t.primary_border, t.accent_hi, t.primary_fg, t.primary_fg,
            )
        if self._accent_tint:
            base = mix_hex(t.panel_2, self._accent_tint, 0.20)
            hov = mix_hex(t.panel_2, self._accent_tint, 0.34)
            rim = mix_hex(t.panel_2, self._accent_tint, 0.62)
            hrim = mix_hex(self._accent_tint, "#ffffff", 0.25)
            fg = mix_hex(self._accent_tint, "#ffffff", 0.25)
            return (base, hov, rim, hrim, fg, "#ffffff")
        return (
            t.panel_3, t.btn_hover, t.btn_border,
            t.panel_glow if t.name == "Modern" else t.panel_border,
            t.text, t.text,
        )

    def _measure(self) -> tuple[int, int]:
        f = tkfont.Font(family="Segoe UI", size=self._font_size, weight="bold")
        tw = f.measure(self._text) if self._text else 0
        th = f.metrics("linespace")
        w = self._padx * 2 + tw
        if self._dot_color:
            w += 13
        if self._icon is not None:
            w += 18 if self._text else 16
        if self._kbd:
            kf = tkfont.Font(family="Segoe UI", size=max(7, self._font_size - 1), weight="bold")
            w += kf.measure(self._kbd) + 20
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
        self._render()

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
        self._hover_target = target
        if not self.winfo_ismapped():
            self._hover_t = target
            self._render()
            return
        if self._anim_job is None:
            self._last_t = time.perf_counter()
            self._anim_job = self.after(16, self._step_hover)

    def _step_hover(self):
        self._anim_job = None
        if not self.winfo_exists():
            return
        now = time.perf_counter()
        dt = max(0.004, min(0.05, now - self._last_t))
        self._last_t = now
        rate = dt / 0.115
        if self._hover_t < self._hover_target:
            self._hover_t = min(self._hover_target, self._hover_t + rate)
        else:
            self._hover_t = max(self._hover_target, self._hover_t - rate)
        self._render()
        if abs(self._hover_t - self._hover_target) > 0.01:
            self._anim_job = self.after(16, self._step_hover)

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

    def _render(self):
        if not self.winfo_exists():
            return
        w = max(int(self["width"]), self.winfo_width() if self.winfo_width() > 2 else int(self["width"]))
        h = max(int(self["height"]), self.winfo_height() if self.winfo_height() > 2 else int(self["height"]))
        n_bg, h_bg, n_rim, h_rim, n_fg, h_fg = self._palette()
        eased = ease_out_cubic(self._hover_t) if self._hover_target > 0.5 else 1.0 - ease_out_cubic(1.0 - self._hover_t)
        if self._state == "disabled":
            fill = self._theme.panel_2
            rim = self._theme.line
            fg = self._theme.muted
        else:
            fill = mix_hex(n_bg, h_bg, eased)
            rim = mix_hex(n_rim, h_rim, eased)
            fg = mix_hex(n_fg, h_fg, eased)

        self.delete("all")
        rad = (h // 2) if self._capsule else self._radius
        if ImageTk is not None:
            if self._backdrop_crop is not None:
                alpha = 238 if self._primary else (236 if self._hover_t > 0.1 else 228)
                bg_img = render_rounded_pill_on_backdrop(
                    w, h, fill, rim, self._backdrop_crop, outer_bg=self._outer_bg, alpha=alpha, radius=rad,
                )
            else:
                bg_img = _render_rounded_box_img(w, h, self._outer_bg, fill, rim, rad, 1)
            ph = ImageTk.PhotoImage(bg_img, master=self)
            self._photo = ph
            self.create_image(0, 0, image=ph, anchor="nw")
        else:
            self.create_rectangle(1, 1, w - 2, h - 2, fill=fill, outline=rim)

        # Compute horizontal layout centered inside button
        f = tkfont.Font(family="Segoe UI", size=self._font_size, weight="bold")
        tw = f.measure(self._text) if self._text else 0
        kf = tkfont.Font(family="Segoe UI", size=max(7, self._font_size - 1), weight="bold")
        kw = (kf.measure(self._kbd) + 12) if self._kbd else 0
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
            self.create_text(round(cx), round(cy), text=self._text, fill=fg, font=("Segoe UI", self._font_size, "bold"), anchor="w")
            cx += tw

        if self._kbd:
            cx += 8
            kh = min(h - 10, 18)
            kx0, ky0 = round(cx), round(cy - kh / 2.0)
            kbd_bg = mix_hex(fill, "#000000", 0.34) if self._primary else self._theme.panel_2
            kbd_rim = mix_hex(rim, "#ffffff", 0.12) if self._primary else self._theme.line
            kbd_fg = mix_hex(fg, "#ffffff", 0.1) if self._primary else self._theme.muted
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


class TogglePill(tk.Canvas):
    """Silky 60fps animated 4x-supersampled PIL pill switch bound to a tk.BooleanVar."""

    def __init__(
        self,
        parent,
        variable: tk.BooleanVar,
        theme: AppTheme,
        *,
        command=None,
        bg: str | None = None,
        width: int = 36,
        height: int = 20,
    ):
        self._theme = theme
        self._bg = bg or parent.cget("bg")
        self._var = variable
        self._command = command
        self._pill_w = int(width)
        self._pill_h = int(height)
        self._pos = 1.0 if bool(variable.get()) else 0.0
        self._target_pos = self._pos
        self._hover_t = 0.0
        self._hover_target = 0.0
        self._disabled = False
        self._anim_job = None
        self._last_t = 0.0
        self._photo = None
        super().__init__(
            parent, width=self._pill_w, height=self._pill_h, bg=self._bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self._trace_id = self._var.trace_add("write", lambda *_: self._on_var_changed())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render()

    def _on_destroy(self, event):
        if event.widget is self:
            if self._anim_job is not None:
                try:
                    self.after_cancel(self._anim_job)
                except tk.TclError:
                    pass
                self._anim_job = None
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
        self._hover_target = 1.0 if (hovered and not self._disabled) else 0.0
        self._kick_anim()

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
            self._hover_t = self._hover_target
            self._render()
            return
        if self._anim_job is None:
            self._last_t = time.perf_counter()
            self._anim_job = self.after(16, self._step_anim)

    def _step_anim(self):
        self._anim_job = None
        if not self.winfo_exists():
            return
        now = time.perf_counter()
        dt = max(0.004, min(0.05, now - self._last_t))
        self._last_t = now
        dp = dt / 0.145
        dh = dt / 0.110
        if self._pos < self._target_pos:
            self._pos = min(self._target_pos, self._pos + dp)
        else:
            self._pos = max(self._target_pos, self._pos - dp)
        if self._hover_t < self._hover_target:
            self._hover_t = min(self._hover_target, self._hover_t + dh)
        else:
            self._hover_t = max(self._hover_target, self._hover_t - dh)
        self._render()
        if abs(self._pos - self._target_pos) > 0.005 or abs(self._hover_t - self._hover_target) > 0.01:
            self._anim_job = self.after(16, self._step_anim)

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
        p = ease_out_cubic(self._pos) if self._target_pos > 0.5 else 1.0 - ease_out_cubic(1.0 - self._pos)
        h = self._hover_t
        t = self._theme
        if ImageTk is None:
            self.delete("all")
            track = mix_hex(t.panel_3, t.primary, p)
            self.create_rectangle(1, 1, self._pill_w - 1, self._pill_h - 1, fill=track, outline=t.accent if p > 0.5 else t.line)
            return

        aa = 4
        sw, sh = self._pill_w * aa, self._pill_h * aa
        img = Image.new("RGBA", (sw, sh), hex_to_rgba(self._bg, 255))
        draw = ImageDraw.Draw(img)
        if self._disabled:
            track_hex = t.panel_2
            rim_hex = t.line
            knob_hex = t.muted
        else:
            off_track = mix_hex(t.panel_3, t.btn_hover, h)
            on_track = mix_hex(t.primary, t.primary_hover, h)
            track_hex = mix_hex(off_track, on_track, p)
            off_rim = mix_hex(t.line, t.panel_border, h)
            on_rim = mix_hex(t.primary_border, t.accent_hi, h)
            rim_hex = mix_hex(off_rim, on_rim, p)
            off_knob = mix_hex(t.muted, t.text, h)
            knob_hex = mix_hex(off_knob, t.primary_fg, p)

        rad = sh // 2
        pad = aa // 2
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

        small = img.resize((self._pill_w, self._pill_h), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(small, master=self)
        self.delete("all")
        self.create_image(0, 0, image=self._photo, anchor="nw")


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
        self.bind("<Configure>", lambda _e: self._render())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._trace_id = self._var.trace_add("write", lambda *_: self._on_var_changed())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render()

    def _compute_req_width(self) -> int:
        f = tkfont.Font(family="Segoe UI", size=self._font_size, weight="bold")
        pad = 16 if self._compact else 22
        if self._equal_width:
            max_w = max((f.measure(lbl) + pad for _, lbl in self._seg_options), default=56)
            return max_w * len(self._seg_options) + 8
        return sum(f.measure(lbl) + pad for _, lbl in self._seg_options) + 8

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
            self._last_t = time.perf_counter()
            self._anim_job = self.after(16, self._step_anim)

    def _step_anim(self):
        self._anim_job = None
        if not self.winfo_exists():
            return
        now = time.perf_counter()
        dt = max(0.004, min(0.05, now - self._last_t))
        self._last_t = now
        diff = self._target_idx - self._cur_idx
        if abs(diff) <= 0.012:
            self._cur_idx = self._target_idx
            self._render()
            return
        # Exponential ease-out glide (~155ms settle)
        step = diff * min(1.0, 1.0 - math.exp(-dt * 22.0))
        self._cur_idx += step
        self._render()
        self._anim_job = self.after(16, self._step_anim)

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

        # Compute segment bounds
        bounds = []
        if self._equal_width:
            seg_w = usable_w / n
            for i in range(n):
                bounds.append((inner_pad + i * seg_w, inner_pad + (i + 1) * seg_w))
        else:
            f = tkfont.Font(family="Segoe UI", size=self._font_size, weight="bold")
            widths = [f.measure(lbl) + (16 if self._compact else 22) for _, lbl in self._seg_options]
            tot = max(1, sum(widths))
            cx = float(inner_pad)
            for bw in widths:
                sw_i = usable_w * (bw / tot)
                bounds.append((cx, cx + sw_i))
                cx += sw_i
        self._seg_bounds = bounds

        # Interpolate sliding pill rectangle
        i0 = max(0, min(n - 1, int(math.floor(self._cur_idx))))
        i1 = max(0, min(n - 1, int(math.ceil(self._cur_idx))))
        frac = self._cur_idx - i0
        px0 = bounds[i0][0] + (bounds[i1][0] - bounds[i0][0]) * frac
        px1 = bounds[i0][1] + (bounds[i1][1] - bounds[i0][1]) * frac

        t = self._theme
        self.delete("all")
        if ImageTk is not None:
            aa = 2
            sw, sh = w * aa, h * aa
            img = Image.new("RGBA", (sw, sh), hex_to_rgba(self._outer_bg, 255))
            draw = ImageDraw.Draw(img)
            rad = 8 * aa
            draw.rounded_rectangle(
                (1, 1, sw - 2, sh - 2),
                radius=min(rad, sh // 2),
                fill=hex_to_rgba(self._track_bg, 255),
                outline=hex_to_rgba(t.line, 255),
                width=aa,
            )
            # Subtle hover capsule on hovered inactive tab
            if 0 <= self._hovered_idx < n and self._seg_options[self._hovered_idx][0] not in self._disabled:
                hx0, hx1 = bounds[self._hovered_idx]
                draw.rounded_rectangle(
                    (round(hx0 * aa), inner_pad * aa, round(hx1 * aa), sh - inner_pad * aa),
                    radius=6 * aa,
                    fill=hex_to_rgba(mix_hex(self._track_bg, t.panel_3, 0.55), 255),
                )
            # Sliding active pill
            pill_fill = t.primary if self._primary_active else t.panel_3
            pill_rim = t.primary_border if self._primary_active else t.panel_border
            draw.rounded_rectangle(
                (round(px0 * aa), inner_pad * aa, round(px1 * aa), sh - inner_pad * aa),
                radius=6 * aa,
                fill=hex_to_rgba(pill_fill, 255),
                outline=hex_to_rgba(pill_rim, 255),
                width=aa,
            )
            ph = ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS), master=self)
            self._photo = ph
            self.create_image(0, 0, image=ph, anchor="nw")
        else:
            self.create_rectangle(1, 1, w - 2, h - 2, fill=self._track_bg, outline=t.line)

        active_fg = t.primary_fg if self._primary_active else (t.accent_hi if t.name != "Modern" else t.text)
        for i, (val, label) in enumerate(self._seg_options):
            x0, x1 = bounds[i]
            dist = abs(self._cur_idx - i)
            weight = max(0.0, 1.0 - dist)
            if val in self._disabled:
                fg = mix_hex(self._track_bg, t.muted, 0.55)
            else:
                base_fg = t.text if i == self._hovered_idx else t.muted
                fg = mix_hex(base_fg, active_fg, weight)
            self.create_text(
                (x0 + x1) / 2.0, h / 2.0, text=label, fill=fg,
                font=("Segoe UI", self._font_size, "bold"),
            )


class ThemeSwatchStrip(tk.Frame):
    """5-theme visual selector showing each theme's static eye/emblem logo (no movement) with smooth hover."""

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
        self._hover_t: dict[str, float] = {n: 0.0 for n in APP_THEME_NAMES}
        self._hover_target: dict[str, float] = {n: 0.0 for n in APP_THEME_NAMES}
        self._anim_job = None
        self._last_t = 0.0
        self._photos: dict[str, object] = {}

        gap_x = 4 if compact else 7
        tile_h = 38 if horizontal else (42 if compact else 56)
        for col, name in enumerate(APP_THEME_NAMES):
            self.columnconfigure(col, weight=1, uniform="theme_swatch")
            c = tk.Canvas(
                self, height=tile_h, width=54 if compact else 84, bg=strip_bg,
                bd=0, highlightthickness=0, cursor="hand2",
            )
            c.grid(row=0, column=col, sticky="ew", padx=(0, gap_x) if col < len(APP_THEME_NAMES) - 1 else 0)
            c.bind("<Configure>", lambda _e, n=name: self._render_tile(n))
            c.bind("<Button-1>", lambda _e, n=name: self._choose(n))
            c.bind("<Enter>", lambda _e, n=name: self._set_hover(n, 1.0))
            c.bind("<Leave>", lambda _e, n=name: self._set_hover(n, 0.0))
            self._tiles[name] = c

        self._trace_id = self._var.trace_add("write", lambda *_: self._render_all())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render_all()

    def _on_destroy(self, event):
        if event.widget is self:
            if self._anim_job is not None:
                try:
                    self.after_cancel(self._anim_job)
                except tk.TclError:
                    pass
                self._anim_job = None
            if self._trace_id:
                try:
                    self._var.trace_remove("write", self._trace_id)
                except tk.TclError:
                    pass
                self._trace_id = None

    def _set_hover(self, name: str, target: float):
        self._hover_target[name] = target
        if not self.winfo_ismapped():
            self._hover_t[name] = target
            self._render_tile(name)
            return
        if self._anim_job is None:
            self._last_t = time.perf_counter()
            self._anim_job = self.after(16, self._step_anim)

    def _step_anim(self):
        self._anim_job = None
        if not self.winfo_exists():
            return
        now = time.perf_counter()
        dt = max(0.004, min(0.05, now - self._last_t))
        self._last_t = now
        rate = dt / 0.115
        active_any = False
        for name in APP_THEME_NAMES:
            cur, tgt = self._hover_t[name], self._hover_target[name]
            if abs(cur - tgt) > 0.01:
                cur = min(tgt, cur + rate) if cur < tgt else max(tgt, cur - rate)
                self._hover_t[name] = cur
                self._render_tile(name)
                if abs(cur - tgt) > 0.01:
                    active_any = True
        if active_any:
            self._anim_job = self.after(16, self._step_anim)

    def _choose(self, name: str):
        if self._var.get() != name:
            self._var.set(name)
            if callable(self._command):
                self._command()
        else:
            self._render_all()

    def _render_all(self):
        for name in APP_THEME_NAMES:
            self._render_tile(name)

    def _render_tile(self, name: str):
        c = self._tiles.get(name)
        if c is None or not c.winfo_exists():
            return
        w = max(44, c.winfo_width() if c.winfo_width() > 4 else int(c["width"]))
        h = int(c["height"])
        t = self._theme
        spec = APP_THEMES[name]
        active = self._var.get() == name
        hov = self._hover_t.get(name, 0.0)
        outer_bg = c.cget("bg")

        base_bg = mix_hex(t.panel_2, spec.primary, 0.22) if active else t.panel_2
        fill = mix_hex(base_bg, t.panel_3, 0.45 * hov if not active else 0.18 * hov)
        rim = spec.accent_hi if active else mix_hex(t.line, spec.accent, 0.65 * hov)
        border_w = 2 if active else 1
        fg = t.accent_hi if (active and t.name != "Modern") else (t.text if active else mix_hex(t.muted, t.text, hov))

        c.delete("all")
        if ImageTk is not None:
            box_img = _render_rounded_box_img(w, h, outer_bg, fill, rim, 8, border_w)
            ph = ImageTk.PhotoImage(box_img, master=c)
            self._photos[f"bg_{name}"] = ph
            c.create_image(0, 0, image=ph, anchor="nw")
        else:
            c.create_rectangle(1, 1, w - 2, h - 2, fill=fill, outline=rim)

        logo_sz = 20 if self._horizontal else (18 if self._compact else 24)
        logo_img = load_theme_logo_icon(name, logo_sz)
        font_sz = 8 if self._horizontal else (7 if self._compact else 8)

        if self._horizontal:
            f = tkfont.Font(family="Segoe UI", size=font_sz, weight="bold")
            tw = f.measure(name)
            total_w = (logo_sz + 6 if logo_img is not None else 0) + tw
            x0 = max(6, (w - total_w) / 2.0)
            cy = h / 2.0
            if logo_img is not None and ImageTk is not None:
                lph = ImageTk.PhotoImage(logo_img, master=c)
                self._photos[f"logo_{name}"] = lph
                c.create_image(round(x0), round(cy), image=lph, anchor="w")
                x0 += logo_sz + 6
            c.create_text(round(x0), round(cy), text=name, fill=fg, font=("Segoe UI", font_sz, "bold"), anchor="w")
        else:
            if logo_img is not None and ImageTk is not None:
                lph = ImageTk.PhotoImage(logo_img, master=c)
                self._photos[f"logo_{name}"] = lph
                c.create_image(w // 2, 14 if self._compact else 19, image=lph, anchor="center")
            else:
                r = 6
                cx, cy = w // 2, 14 if self._compact else 16
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=spec.primary, outline=spec.accent, width=2)
            c.create_text(w // 2, h - (8 if self._compact else 11), text=name, fill=fg, font=("Segoe UI", font_sz, "bold"))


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
        w, h = self._measure()
        super().__init__(parent, width=w, height=h, bg=self._outer_bg, bd=0, highlightthickness=0)
        self._render()

    def _measure(self) -> tuple[int, int]:
        weight = "bold" if self._bold else "normal"
        f = tkfont.Font(family="Segoe UI", size=self._font_size, weight=weight)
        tw = f.measure(self._text) if self._text else 12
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
        w, h = self._measure()
        super().configure(width=w, height=h)
        rad = (h // 2) if self._capsule else self._radius
        self.delete("all")
        weight = "bold" if self._bold else "normal"
        f = tkfont.Font(family="Segoe UI", size=self._font_size, weight=weight)
        tw = f.measure(self._text) if self._text else 0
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
    """Crisp rounded dropdown pill with themed popup menu (replaces square native ttk.Combobox)."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar,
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
        self._var = variable
        self._values = tuple(values)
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

        f = tkfont.Font(family="Segoe UI", size=self._font_size, weight="bold")
        max_tw = max((f.measure(str(v)) for v in (self._values or (self._var.get() or " ",))), default=36)
        w = max(self._min_width, max_tw + 32)
        super().__init__(
            parent, width=w, height=self._height, bg=self._outer_bg,
            bd=0, highlightthickness=0, cursor="hand2", takefocus=True,
        )
        self._menu = tk.Menu(
            self, tearoff=False, bg=theme.panel_2, fg=theme.text,
            activebackground=theme.primary, activeforeground=theme.primary_fg,
            bd=0, relief="flat", font=("Segoe UI", self._font_size + 1),
        )
        self._rebuild_menu()
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._open_menu)
        self.bind("<Configure>", lambda _e: self._render())
        self._trace_id = self._var.trace_add("write", lambda *_: self._render())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render()

    def _rebuild_menu(self):
        self._menu.delete(0, "end")
        for val in self._values:
            self._menu.add_command(label=str(val), command=lambda v=val: self._choose(str(v)))

    def configure(self, cnf=None, **kw):
        if "values" in kw:
            self._values = tuple(kw.pop("values"))
            self._rebuild_menu()
            self._render()
        return super().configure(cnf, **kw) if (cnf or kw) else None

    config = configure

    def _on_destroy(self, event):
        if event.widget is self and self._trace_id:
            try:
                self._var.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    def _set_hover(self, hovered: bool):
        if self._hovered != hovered:
            self._hovered = hovered
            self._render()

    def _choose(self, value: str):
        self._var.set(value)
        if callable(self._command):
            self._command()
        self._render()

    def _open_menu(self, _event=None):
        try:
            self._menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 2)
        finally:
            self._menu.grab_release()

    def _render(self):
        if not self.winfo_exists():
            return
        w = max(self._min_width, self.winfo_width() if self.winfo_width() > 4 else int(self["width"]))
        h = self._height
        t = self._theme
        fill = t.panel_3 if self._hovered else self._fill
        rim = t.panel_border if self._hovered else t.line
        self.delete("all")
        if ImageTk is not None:
            ph = ImageTk.PhotoImage(_render_rounded_box_img(w, h, self._outer_bg, fill, rim, 7, 1), master=self)
            self._photo = ph
            self.create_image(0, 0, image=ph, anchor="nw")
            chev = ImageTk.PhotoImage(render_vector_icon("chevron_down", 10, t.muted), master=self)
            self._chev_photo = chev
            self.create_image(w - 11, h / 2.0, image=chev, anchor="center")
        else:
            self.create_rectangle(1, 1, w - 2, h - 2, fill=fill, outline=rim)
        self.create_text(10, h / 2.0, text=self._var.get(), fill=self._fg, font=("Segoe UI", self._font_size, "bold"), anchor="w")
