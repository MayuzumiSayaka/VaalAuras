"""Reusable Vaal design-system primitives for VaalAuras (Tkinter + 4x PIL)."""

from functools import lru_cache
import math
import sys
import tkinter as tk

from PIL import Image, ImageDraw

from va_theme import APP_THEMES, APP_THEME_NAMES, AppTheme, get_app_theme, hex_to_rgba

try:
    from PIL import ImageTk
except ImportError:
    ImageTk = None

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes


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
    # Try Windows 11/modern Win10 attribute 20, then legacy Win10 attribute 19.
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
        # Inner crisp check
        draw.line([(s * 0.36, s * 0.50), (s * 0.47, s * 0.62), (s * 0.66, s * 0.39)], fill=ink, width=w, joint="curve")
    elif name == "debuffs":
        pts = [(cx, s * 0.15), (s * 0.86, s * 0.82), (s * 0.14, s * 0.82)]
        draw.polygon(pts, outline=ink, width=w)
        draw.line([(cx, s * 0.38), (cx, s * 0.58)], fill=ink, width=w)
        r = max(2, round(s * 0.055))
        draw.ellipse((cx - r, s * 0.68 - r, cx + r, s * 0.68 + r), fill=ink)
    elif name == "utility":
        # Classic flask silhouette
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
        # Clean gear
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
    elif name == "snap":
        # Magnet U shape with crisp pole tips
        draw.arc((s * 0.22, s * 0.22, s * 0.78, s * 0.80), start=0, end=180, fill=ink, width=w)
        draw.line([(s * 0.22 + w * 0.45, s * 0.22), (s * 0.22 + w * 0.45, s * 0.52)], fill=ink, width=w)
        draw.line([(s * 0.78 - w * 0.45, s * 0.22), (s * 0.78 - w * 0.45, s * 0.52)], fill=ink, width=w)
        cap_h = max(3, round(s * 0.11))
        draw.rectangle((s * 0.17, s * 0.18, s * 0.35, s * 0.18 + cap_h), fill=ink)
        draw.rectangle((s * 0.65, s * 0.18, s * 0.83, s * 0.18 + cap_h), fill=ink)
    elif name == "reset":
        draw.arc((s * 0.18, s * 0.18, s * 0.82, s * 0.82), start=45, end=330, fill=ink, width=w)
        draw.polygon([(s * 0.78, s * 0.12), (s * 0.90, s * 0.42), (s * 0.58, s * 0.36)], fill=ink)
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
) -> Image.Image:
    """Render a luminous tinted-glass brand squircle button matching the Vaal design system."""
    scale = 4
    w, h = max(20, int(width)), max(20, int(height))
    sw, sh = w * scale, h * scale
    # Solid dark theme-grounded backdrop so Tk Button shows zero harsh corners.
    img = Image.new("RGBA", (sw, sh), hex_to_rgba(base_hex, 255))
    draw = ImageDraw.Draw(img)

    fill_hex = mix_hex(base_hex, accent_hex, 0.36 if hovered else 0.23)
    rim_hex = mix_hex(accent_hex, "#ffffff", 0.30 if hovered else 0.14)
    spec_hex = mix_hex(accent_hex, "#ffffff", 0.55)
    rad = round(min(sw, sh) * 0.22)
    pad = scale // 2

    draw.rounded_rectangle(
        (pad, pad, sw - pad - 1, sh - pad - 1),
        radius=rad,
        fill=hex_to_rgba(fill_hex, 255),
        outline=hex_to_rgba(rim_hex, 235 if hovered else 200),
        width=scale,
    )
    # Subtle top specular rim highlight for glass depth
    draw.line(
        [(rad, pad + scale), (sw - rad, pad + scale)],
        fill=hex_to_rgba(spec_hex, 95 if hovered else 60),
        width=max(2, scale // 2),
    )

    if glyph_img is not None:
        max_glyph = round(min(sw, sh) * 0.56)
        g = glyph_img.convert("RGBA")
        # Scale glyph proportionally to target size.
        ratio = min(max_glyph / max(1, g.width), max_glyph / max(1, g.height))
        gw = max(1, round(g.width * ratio))
        gh = max(1, round(g.height * ratio))
        g = g.resize((gw, gh), Image.Resampling.LANCZOS)
        # Ensure pure luminous brightness so glyphs stay crystal-clear on tinted dark glass.
        gx = (sw - gw) // 2
        gy = (sh - gh) // 2
        img.alpha_composite(g, (gx, gy))

    return img.resize((w, h), Image.Resampling.LANCZOS)


class TogglePill(tk.Canvas):
    """Smooth 4x-supersampled PIL pill switch bound to a tk.BooleanVar."""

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
        self._hovered = False
        self._disabled = False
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
        self._trace_id = self._var.trace_add("write", lambda *_: self._render())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._render()

    def _on_destroy(self, event):
        if event.widget is self and self._trace_id:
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
        if self._hovered != hovered:
            self._hovered = hovered
            self._render()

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
        on = bool(self._var.get())
        t = self._theme
        if ImageTk is None:
            self.delete("all")
            track = t.primary if on else t.panel_3
            self.create_rectangle(1, 1, self._pill_w - 1, self._pill_h - 1, fill=track, outline=t.accent if on else t.line)
            return

        aa = 4
        sw, sh = self._pill_w * aa, self._pill_h * aa
        img = Image.new("RGBA", (sw, sh), hex_to_rgba(self._bg, 255))
        draw = ImageDraw.Draw(img)
        if self._disabled:
            track_hex = t.panel_2
            rim_hex = t.line
            knob_hex = t.muted
        elif on:
            track_hex = t.primary_hover if self._hovered else t.primary
            rim_hex = t.accent_hi if self._hovered else t.primary_border
            knob_hex = t.primary_fg
        else:
            track_hex = t.btn_hover if self._hovered else t.panel_3
            rim_hex = t.panel_border if self._hovered else t.line
            knob_hex = t.text if self._hovered else t.muted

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
        kx0 = (sw - knob_d - 3 * aa) if on else (3 * aa)
        draw.ellipse((kx0, ky0, kx0 + knob_d, ky0 + knob_d), fill=hex_to_rgba(knob_hex, 255))

        small = img.resize((self._pill_w, self._pill_h), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(small, master=self)
        self.delete("all")
        self.create_image(0, 0, image=self._photo, anchor="nw")


class ToggleRow(tk.Frame):
    """Full-width settings row with crisp sentence-case label on left and pill toggle on right."""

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


class SegmentedControl(tk.Frame):
    """Recessed horizontal segmented pill control synced bi-directionally to a tk.StringVar."""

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
        bg: str | None = None,
    ):
        self._theme = theme
        self._var = variable
        self._command = command
        self._disabled = set(disabled_values)
        self._buttons: dict[str, tk.Button] = {}
        track_bg = bg or theme.panel_2
        super().__init__(
            parent, bg=track_bg, padx=2, pady=2,
            highlightthickness=1, highlightbackground=theme.line,
        )
        for idx, (value, text) in enumerate(options):
            disabled = value in self._disabled
            btn = tk.Button(
                self,
                text=text,
                command=(lambda v=value: self._select(v)),
                bg=track_bg,
                fg=theme.muted,
                activebackground=theme.panel_3,
                activeforeground=theme.text,
                disabledforeground=theme.muted,
                relief="flat",
                bd=0,
                padx=8 if compact else 10,
                pady=2 if compact else 4,
                font=("Segoe UI", 8 if compact else 9, "bold"),
                cursor="" if disabled else "hand2",
                state="disabled" if disabled else "normal",
                highlightthickness=0,
            )
            if equal_width:
                btn.grid(row=0, column=idx, sticky="ew", padx=(0, 2) if idx < len(options) - 1 else 0)
                self.columnconfigure(idx, weight=1, uniform="seg")
            else:
                btn.pack(side="left", padx=(0, 2) if idx < len(options) - 1 else 0)
            self._buttons[value] = btn
        self._trace_id = self._var.trace_add("write", lambda *_: self._sync())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._sync()

    def _on_destroy(self, event):
        if event.widget is self and self._trace_id:
            try:
                self._var.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    def _select(self, value: str):
        if value in self._disabled:
            return
        if self._var.get() != value:
            self._var.set(value)
        else:
            self._sync()
        if callable(self._command):
            self._command()

    def _sync(self):
        if not self.winfo_exists():
            return
        current = self._var.get()
        t = self._theme
        for value, btn in self._buttons.items():
            active = value == current
            disabled = value in self._disabled
            if disabled:
                btn.configure(bg=t.panel_2, fg=t.muted)
            elif active:
                btn.configure(
                    bg=t.panel_3 if t.name != "Modern" else t.panel_3,
                    fg=t.accent_hi if t.name != "Modern" else t.text,
                    highlightthickness=1,
                    highlightbackground=t.panel_border,
                )
            else:
                btn.configure(
                    bg=t.panel_2,
                    fg=t.muted,
                    highlightthickness=0,
                )


class ThemeSwatchStrip(tk.Frame):
    """5-theme visual palette swatch selector synced to a tk.StringVar."""

    def __init__(
        self,
        parent,
        variable: tk.StringVar,
        theme: AppTheme,
        *,
        command=None,
        bg: str | None = None,
        compact: bool = False,
    ):
        self._theme = theme
        self._var = variable
        self._command = command
        self._compact = bool(compact)
        strip_bg = bg or parent.cget("bg")
        super().__init__(parent, bg=strip_bg)
        self._cards: dict[str, tuple[tk.Frame, tk.Label, tk.Canvas]] = {}
        pad_x = 2 if compact else 6
        pad_y = 4 if compact else 6
        gap_x = 3 if compact else 6
        dot_sz = 12 if compact else 16
        font_sz = 7 if compact else 8
        for col, name in enumerate(APP_THEME_NAMES):
            spec = APP_THEMES[name]
            self.columnconfigure(col, weight=1, uniform="theme_swatch")
            card = tk.Frame(
                self, bg=theme.panel_2, padx=pad_x, pady=pad_y, cursor="hand2",
                highlightthickness=1, highlightbackground=theme.line,
            )
            card.grid(row=0, column=col, sticky="ew", padx=(0, gap_x) if col < len(APP_THEME_NAMES) - 1 else 0)
            dot = tk.Canvas(card, width=dot_sz, height=dot_sz, bg=theme.panel_2, bd=0, highlightthickness=0, cursor="hand2")
            dot.create_oval(1, 1, dot_sz - 2, dot_sz - 2, fill=spec.primary, outline=spec.accent, width=2)
            c0 = dot_sz // 2 - 2
            dot.create_oval(c0, c0, c0 + 4, c0 + 4, fill=spec.accent_hi, outline="")
            dot.pack(side="top", pady=(0, 2 if compact else 3))
            lbl = tk.Label(
                card, text=name, bg=theme.panel_2, fg=theme.text,
                font=("Segoe UI", font_sz, "bold"), cursor="hand2",
            )
            lbl.pack(side="top")
            for w in (card, dot, lbl):
                w.bind("<Button-1>", lambda _e, target=name: self._choose(target))
            self._cards[name] = (card, lbl, dot)
        self._trace_id = self._var.trace_add("write", lambda *_: self._sync())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._sync()

    def _on_destroy(self, event):
        if event.widget is self and self._trace_id:
            try:
                self._var.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = None

    def _choose(self, name: str):
        if self._var.get() != name:
            self._var.set(name)
            if callable(self._command):
                self._command()
        else:
            self._sync()

    def _sync(self):
        if not self.winfo_exists():
            return
        chosen = self._var.get()
        t = self._theme
        for name, (card, lbl, dot) in self._cards.items():
            active = name == chosen
            bg = t.panel_3 if active else t.panel_2
            border = t.accent_hi if active else t.line
            fg = t.accent_hi if (active and t.name != "Modern") else (t.text if active else t.muted)
            card.configure(bg=bg, highlightbackground=border, highlightthickness=2 if active else 1)
            lbl.configure(bg=bg, fg=fg)
            dot.configure(bg=bg)


def make_surface_card(
    parent,
    theme: AppTheme,
    title: str | None = None,
    *,
    bg: str | None = None,
    pady: tuple[int, int] = (0, 10),
    padx: int = 12,
    inner_pady: int = 10,
) -> tuple[tk.Frame, tk.Frame]:
    """Create a calm 1px-bordered layered card returning (outer_card, header_row_or_card)."""
    card_bg = bg or theme.panel_2
    card = tk.Frame(
        parent, bg=card_bg, padx=padx, pady=inner_pady,
        highlightthickness=1, highlightbackground=theme.line,
    )
    card.pack(fill="x", pady=pady)
    if title:
        head = tk.Frame(card, bg=card_bg)
        head.pack(fill="x", pady=(0, 8))
        tk.Label(
            head, text=title.upper(), bg=card_bg, fg=theme.accent,
            font=("Segoe UI", 8, "bold"), anchor="w",
        ).pack(side="left")
        return card, head
    return card, card


def make_keycap(parent, text: str, theme: AppTheme, *, bg: str | None = None) -> tk.Label:
    """Create a subtle tactile keycap badge (e.g. Shift+1, F7)."""
    chip_bg = bg or theme.panel_3
    return tk.Label(
        parent,
        text=text,
        bg=chip_bg,
        fg=theme.muted,
        font=("Segoe UI", 8, "bold"),
        padx=5,
        pady=1,
        highlightthickness=1,
        highlightbackground=theme.line,
    )
