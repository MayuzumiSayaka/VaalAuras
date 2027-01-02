"""Main window, settings tabs, and their controls."""

import ctypes
import math
import os
import re
import sys
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from types import SimpleNamespace

if sys.platform == "win32":
    from ctypes import wintypes
else:
    wintypes = None

from PIL import Image, ImageDraw, ImageEnhance

from va_assets import open_asset_image, resolve_asset
from va_brand import EYE_CENTER, EyeAnimationController, logo_with_gaze
from va_color_picker import ask_themed_color
from va_tray import apply_window_taskbar_identity, default_relaunch_command
from va_config import (
    APP_DIR,
    APP_THEMES,
    APP_USER_MODEL_ID,
    APP_VERSION,
    BADGE_OPACITY_RANGE,
    BAR_HEIGHT_RANGE,
    RESOURCE_DISPLAY_MODES,
    RESOURCE_GLOBE_POSITIONS,
    RESOURCE_GLOBE_SIZE_RANGE,
    RESOURCE_GLOBE_TEXTURES,
    GLOBE_OVERFLOW_TEXTURES,
    dedicated_globe_resources,
    resource_globe_members,
    BAR_LABELS,
    RESOURCE_BORDER_GLOW_KEYS,
    RESOURCE_CONDITIONAL_COLOR_KEYS,
    BAR_TEXT_ANCHORS,
    BAR_TEXT_FORMATS,
    BAR_W,
    BAR_WIDTH_RANGE,
    CHARM_LAYOUT_RANGES,
    COUNTER_OFFSET_RANGES,
    COUNTER_POSITIONS,
    DATA_DIR,
    DEBUFF_LAYOUT_RANGES,
    DETECTION_SYSTEM_CUDA,
    DETECTION_SYSTEM_DIRECTML,
    DETECTION_SYSTEM_ROCM,
    available_detection_systems,
    EFFECT_CATALOGS,
    EFFECT_DISPLAY_CHOICES,
    EFFECT_GLOW_COLORS,
    CUSTOM_EFFECT_BARS,
    COMBAT_FADE_ALPHA_RANGE,
    COMBAT_FADE_LINGER_RANGE,
    DEFAULT_PROGRESS_BAR_COLORS,
    DEFAULT_STACK_BAR,
    EFFECT_BAR_WIDTH_RANGE,
    EFFECT_DISPLAY_MODES,
    STACK_BAR_HEIGHT_RANGE,
    STACK_BAR_SEGMENTS_RANGE,
    STACK_BAR_WIDTH_RANGE,
    available_custom_effect_bar,
    effect_bars,
    effect_bar_label,
    effect_capture_enabled,
    new_effect_bar,
    EFFECT_SLOT_KEYS,
    DEFAULT_FUEL_COLOR,
    EXERTED_DISPLAY_MODES,
    EXERTED_HEIGHT_RANGE,
    EXERTED_SEGMENTS_RANGE,
    EXERTED_WIDTH_RANGE,
    FLASK_LAYOUT_RANGES,
    FLASK_ORIENTATIONS,
    FUEL_DISPLAY_MODES,
    FUEL_HEIGHT_RANGE,
    FUEL_WIDTH_RANGE,
    ICON_SLOT_KEYS,
    KEY_TEXT_ANCHORS,
    KEY_TEXT_RANGES,
    MIXED_VALUE,
    OVERLAY_GRAPHICS,
    OVERLAY_THEME_MODULES,
    OVERFLOW_TEXTURES,
    FILL_TEXTURES,
    OVERFLOW_COLORS,
    STAT_NAMES,
    SKILL_SLOT_SIZE_RANGE,
    SLOT_COUNTER_POSITIONS,
    TIMER_TEXT_RANGES,
    _read_buff_categories,
    active_fuel_skills,
    active_warcry_skills,
    app_theme_name,
    ui_corners_mode,
    clean_exerted_counter,
    clean_fuel_counter,
    exerted_bar_configs,
    exerted_counter_config,
    fuel_bar_configs,
    fuel_counter_config,
    overlay_theme,
)
from va_boss_tracking import (
    BOSS_CULL_THRESHOLD_RANGE,
    BOSS_DEBUFF_PRESETS,
    BOSS_DROP_COOLDOWN_RANGE,
    BOSS_ICON_SIZE_RANGE,
    normalize_boss_tracking,
)
from va_charms import charm_catalog_names
from va_debuff_detection import BuffDetector, DebuffDetector
from va_debuff_rules import (
    DAMAGE_TYPES,
    DEBUFF_CATEGORIES,
    DEBUFF_SLOTS,
    EXPIRE_SECONDS_RANGE,
    THRESHOLD_OP_LABELS,
    THRESHOLD_UNIT_LABELS,
    build_starter_pack_rules,
    debuff_categories,
    debuff_damage_types,
    normalize_debuff_rules,
    starter_rule_pack_names,
    weapon_set_dependency_enabled,
)
from va_hotkeys import DEFAULT_HOTKEYS, HOTKEY_LABELS, hotkey_from_event, hotkey_label
from va_tray import tray_supported
from va_hud_layout import (
    _center_gap_directions, _layout_elements, _move_center_gap, _move_layout_origin, _set_effect_geometry,
    migrate_skill_row_anchors,
)
from va_launcher import launch_poe2
from va_layout_presets import (
    CHARM_LAYOUT_FIELDS, EFFECT_LAYOUT_FIELDS, FLASK_LAYOUT_FIELDS, POSITION_FIELDS, SKILL_LAYOUT_FIELDS,
)
from va_overflow import OVERFLOW_FLOW_FRAMES, resource_texture_image
from va_overlay import ImageTk, _resource_overflow_color
from va_perf_monitor import PERF_OVERLAY_POSITIONS
from va_skill_profiles import (
    apply_skill_profile_defaults,
    is_native_glory_skill,
    skill_profile,
    slot_shows_cd_controls,
    slot_stage_cooldowns,
    slot_tracks_glory,
)
from va_skills import _GLORY_SKILLS, _skill_name_key, detect_skill_keybinds
from va_effect_glow import DEFAULT_GLOW_STYLE, GLOW_STYLES, configured_glow_style
from va_sound_alerts import (
    BOSS_ANY_DEBUFF_TARGET,
    BOSS_DEBUFF_SOUND_GROUPS,
    BUFF_SOUND_GROUPS,
    CHARM_ANY_TARGET,
    DEFAULT_ALERT_VOLUME,
    FLASK_TARGETS,
    MAX_ALERT_COOLDOWN,
    RESOURCE_SOUND_STATS,
    SOUND_EVENTS,
    sound_presets,
)
from va_theme import (
    AppTheme,
    SmoothCanvasScroller,
    build_ornament_rail,
    build_panel_sheen,
    get_app_theme,
    hex_to_rgba,
    render_header_backdrop,
    text_field_options,
)
from va_ui_kit import (
    NavRailRow,
    RoundedButton,
    RoundedColorSwatch,
    RoundedCombobox,
    RoundedDropdown,
    RoundedEntry,
    RoundedFrame,
    RoundedPillLabel,
    RoundedSlider,
    RoundedSpinbox,
    SegmentedControl,
    ThemeSwatchStrip,
    TogglePill,
    ToggleRow,
    Win32SlideStage,
    acquire_hires_timer,
    animate_hover,
    apply_dark_titlebar,
    ease_out_cubic,
    ease_out_quart,
    freeze_redraw,
    get_ui_corners,
    make_keycap,
    make_rounded_pill_label,
    make_surface_card,
    mix_hex,
    refresh_ui_corners,
    release_hires_timer,
    render_nav_badge_icon,
    render_rounded_pill_on_backdrop,
    render_status_dot,
    render_tinted_glass_social_button,
    render_vector_icon,
    set_ui_corners,
    slide_pack_widget,
    ui_radius,
)

_SCALE_TRACK_WIDTH = 240

# Each row ends at the center column, and the last row is the center row.
_SECTION_GLYPH_ROWS = {
    "Vaal": ("......", ".....h", "....hp", "...hpp", "..hppp", ".hpppp"),
    "Divinity": (".....a", ".....a", ".....h", "....ah", "...ahh", "aahhhh"),
    "Abyssal": (".....b", "....bh", "...bhh", "..bhhh", "...bhh", "....bh"),
    "Kalguuran": (".....a", ".....h", "....ha", "...h.a", "..h..a", "ahaaaa"),
    "Modern": ("......", "....aa", "....aa", "....aa", "....aa", "....aa"),
}


_BLOOD_PROGRESS_COLOR = "#b81220"
_BLOOD_DRIP_SPECS = (
    # (x_fraction, phase_offset, max_depth_px, radius_px)
    (0.13, 0.00, 6.5, 2.2),
    (0.31, 0.37, 8.0, 2.5),
    (0.49, 0.71, 5.5, 2.0),
    (0.69, 0.19, 7.5, 2.4),
    (0.86, 0.56, 6.0, 2.1),
)


WEBSITE_CHANGELOG_URL = "https://vaalauras.com/#changelog"
_UPDATE_NOTES_MAX_CHARS = 420
_UPDATE_NOTES_MAX_VISUAL_LINES = 10
_UPDATE_NOTES_CHARS_PER_LINE = 56


def _format_update_notes(
    raw_notes,
    *,
    max_chars=_UPDATE_NOTES_MAX_CHARS,
    max_lines=_UPDATE_NOTES_MAX_VISUAL_LINES,
    chars_per_line=_UPDATE_NOTES_CHARS_PER_LINE,
):
    """Clean release notes for the update dialog and clip with an ellipsis if they do not fit."""
    text = (raw_notes or "A new release of VaalAuras is ready to install.").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        text = "A new release of VaalAuras is ready to install."
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)

    kept_lines = []
    used_lines = 0
    used_chars = 0
    truncated = False
    for line in text.split("\n"):
        line_rows = max(1, (len(line) + chars_per_line - 1) // chars_per_line)
        sep = 1 if kept_lines else 0
        remaining_chars = max_chars - used_chars - sep
        if used_lines + line_rows <= max_lines and len(line) <= remaining_chars:
            kept_lines.append(line)
            used_lines += line_rows
            used_chars += sep + len(line)
            continue
        truncated = True
        room_rows = max_lines - used_lines
        room_chars = min(remaining_chars, room_rows * chars_per_line) - 3
        if room_rows > 0 and room_chars >= 12:
            snippet = line[:room_chars]
            if " " in snippet:
                snippet = snippet.rsplit(" ", 1)[0]
            snippet = snippet.rstrip(" ,;:-")
            if snippet:
                kept_lines.append(snippet)
        break

    result = "\n".join(kept_lines).rstrip()
    if truncated:
        result = result.rstrip(".,;:- ") + "..."
    return result, truncated


class _BloodProgressBar(tk.Canvas):
    """Animated flowing-blood progress bar with hanging crimson droplets for the auto-updater."""

    def __init__(self, master, *, width=380, bar_height=18, bg="#141114"):
        self._bar_h = max(14, int(bar_height))
        self._drip_pad = 10
        super().__init__(
            master,
            width=width,
            height=self._bar_h + self._drip_pad + 2,
            bg=bg,
            bd=0,
            highlightthickness=0,
        )
        self._value = 0.0
        self._running = False
        self._anim_job = None
        self._started_at = time.monotonic()
        self._photo = None
        self._last_render_key = None

        self._trough = self.create_rectangle(0, 1, width - 1, self._bar_h, fill="#160709", outline="#5c1721", width=1)
        self._top_shadow = self.create_line(2, 2, width - 2, 2, fill="#090203")
        self._bot_bevel = self.create_line(2, self._bar_h - 1, width - 2, self._bar_h - 1, fill="#2e0b11")
        self._fill_img = self.create_image(2, 2, anchor="nw", state="hidden")
        self._fill_rect = self.create_rectangle(2, 2, 2, self._bar_h - 1, fill="#a6101e", outline="", state="hidden")
        self._fill_sheen = self.create_line(2, 3, 2, 3, fill="#e03140", state="hidden")
        self._leading_edge = self.create_rectangle(0, 2, 0, self._bar_h - 1, fill="#ff4d5a", outline="", state="hidden")
        self._drips = []
        for _ in _BLOOD_DRIP_SPECS:
            stem = self.create_line(0, 0, 0, 0, fill="#7d0b17", width=2, capstyle="round", state="hidden")
            drop = self.create_oval(0, 0, 0, 0, fill="#9e0e1d", outline="#4a070e", width=1, state="hidden")
            glint = self.create_oval(0, 0, 0, 0, fill="#f25764", outline="", state="hidden")
            self._drips.append((stem, drop, glint))
        self._pct_shadow = self.create_text(
            width // 2 + 1, self._bar_h // 2 + 2, text="0%", fill="#240407", font=("Segoe UI", 8, "bold"),
        )
        self._pct_text = self.create_text(
            width // 2, self._bar_h // 2 + 1, text="0%", fill="#fae6e8", font=("Segoe UI", 8, "bold"),
        )

        self._last_cfg_size = (0, 0)

        def _on_bar_cfg(e):
            sz = (e.width, e.height)
            if sz != self._last_cfg_size:
                self._last_cfg_size = sz
                self._render(force=True)

        self.bind("<Configure>", _on_bar_cfg)
        self.bind("<Destroy>", lambda _e: self.stop(), add="+")
        self._render(force=True)

    @property
    def value(self) -> float:
        return self._value

    def set(self, pct: float) -> None:
        clamped = max(0.0, min(100.0, float(pct)))
        changed = abs(clamped - self._value) >= 1e-4
        self._value = clamped
        if changed:
            self._render()

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._started_at = time.monotonic()
        self._tick()

    def stop(self) -> None:
        self._running = False
        job = self._anim_job
        self._anim_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass

    def _tick(self) -> None:
        self._anim_job = None
        if not self._running:
            return
        try:
            if not self.winfo_exists():
                self._running = False
                return
        except tk.TclError:
            self._running = False
            return
        self._render()
        try:
            self._anim_job = self.after(45, self._tick)
        except tk.TclError:
            self._running = False

    def _render(self, *, force: bool = False) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        width = max(int(self.winfo_width()), int(self.cget("width")), 80)
        bar_h = self._bar_h
        inner_w = max(1, width - 4)
        inner_h = max(1, bar_h - 3)
        fill_w = min(inner_w, max(0, round(inner_w * (self._value / 100.0))))
        if self._value > 0.0 and fill_w == 0:
            fill_w = 1

        elapsed = time.monotonic() - self._started_at
        frame = int(elapsed * 12) % OVERFLOW_FLOW_FRAMES
        drip_step = int(elapsed * 20)
        render_key = (width, fill_w, frame if fill_w > 0 else 0, drip_step if fill_w > 0 else 0)
        if not force and render_key == self._last_render_key:
            return
        self._last_render_key = render_key

        self.coords(self._trough, 0, 1, width - 1, bar_h)
        self.coords(self._top_shadow, 2, 2, width - 2, 2)
        self.coords(self._bot_bevel, 2, bar_h - 1, width - 2, bar_h - 1)

        if fill_w <= 0:
            self.itemconfigure(self._fill_img, state="hidden")
            self.itemconfigure(self._fill_rect, state="hidden")
            self.itemconfigure(self._fill_sheen, state="hidden")
            self.itemconfigure(self._leading_edge, state="hidden")
        else:
            if ImageTk is not None:
                image = resource_texture_image(
                    inner_w, inner_h, 3, 0, fill_w, _BLOOD_PROGRESS_COLOR, frame=frame, orb="Currents",
                )
                if self._photo is None or self._photo.width() != inner_w or self._photo.height() != inner_h:
                    self._photo = ImageTk.PhotoImage(image, master=self)
                    self.itemconfigure(self._fill_img, image=self._photo)
                else:
                    self._photo.paste(image)
                self.coords(self._fill_img, 2, 2)
                self.itemconfigure(self._fill_img, state="normal")
                self.itemconfigure(self._fill_rect, state="hidden")
                self.itemconfigure(self._fill_sheen, state="hidden")
            else:
                self.itemconfigure(self._fill_img, state="hidden")
                self.coords(self._fill_rect, 2, 2, 2 + fill_w, bar_h - 1)
                self.coords(self._fill_sheen, 3, 3, max(3, 1 + fill_w), 3)
                self.itemconfigure(self._fill_rect, state="normal")
                self.itemconfigure(self._fill_sheen, state="normal")

            if 0 < fill_w < inner_w:
                edge_x = 2 + fill_w
                self.coords(self._leading_edge, max(2, edge_x - 2), 2, edge_x, bar_h - 1)
                self.itemconfigure(self._leading_edge, state="normal")
            else:
                self.itemconfigure(self._leading_edge, state="hidden")

        fill_right = 2 + fill_w
        lip_y = bar_h
        for (x_frac, phase_offset, max_depth, radius), (stem, drop, glint) in zip(_BLOOD_DRIP_SPECS, self._drips):
            dx = round(2 + inner_w * x_frac)
            if dx > fill_right - 4 or fill_w < 8:
                self.itemconfigure(stem, state="hidden")
                self.itemconfigure(drop, state="hidden")
                self.itemconfigure(glint, state="hidden")
                continue
            cycle = (elapsed * 0.28 + phase_offset) % 1.0
            # Swell down smoothly, pause full, then stretch briefly before reforming.
            swell = min(1.0, cycle / 0.78)
            depth = 1.8 + max_depth * (swell * swell * (3.0 - 2.0 * swell))
            if cycle > 0.85:
                depth += (cycle - 0.85) / 0.15 * 2.2
            r = radius * (0.55 + 0.45 * swell)
            cy = lip_y + depth
            self.coords(stem, dx, lip_y - 1, dx, max(lip_y, cy - r * 0.6))
            self.coords(drop, dx - r, cy - r * 1.15, dx + r, cy + r)
            self.coords(glint, dx - r * 0.45, cy - r * 0.55, dx + r * 0.05, cy - r * 0.05)
            self.itemconfigure(stem, state="normal")
            self.itemconfigure(drop, state="normal")
            self.itemconfigure(glint, state="normal")

        pct_label = f"{round(self._value)}%"
        cx = width // 2
        cy = bar_h // 2 + 1
        self.coords(self._pct_shadow, cx + 1, cy + 1)
        self.coords(self._pct_text, cx, cy)
        self.itemconfigure(self._pct_shadow, text=pct_label)
        self.itemconfigure(self._pct_text, text=pct_label)


class SettingsControls:
    """Build the app window and apply changes from its settings controls."""

    def _app_theme(self) -> AppTheme:
        return get_app_theme(app_theme_name(getattr(self, "settings", None)))

    def _style(self):
        self.root.title("VaalAuras")
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        win_w, win_h = min(1360, sw - 48), min(830, sh - 80)
        self.root.geometry(f"{win_w}x{win_h}+{max(0, (sw - win_w) // 2)}+{max(0, (sh - win_h) // 2)}")
        self.root.minsize(960, 580)
        self.root.protocol("WM_DELETE_WINDOW", self._request_close)

        style = ttk.Style(self.root)
        style.theme_use("clam")
        track = tk.PhotoImage(master=self.root, width=_SCALE_TRACK_WIDTH, height=14)
        track_card = tk.PhotoImage(master=self.root, width=_SCALE_TRACK_WIDTH, height=14)
        thumbs = [tk.PhotoImage(master=self.root, width=12, height=14) for _ in range(2)]
        thumbs_card = [tk.PhotoImage(master=self.root, width=12, height=14) for _ in range(2)]
        self._scale_art = (track, *thumbs)
        self._scale_card_art = (track_card, *thumbs_card)
        try:
            style.element_create("Vaal.Scale.trough", "image", track, border=(2, 0, 2, 0), sticky="ew")
            style.element_create("Vaal.Scale.slider", "image", thumbs[0],
                                 ("active", thumbs[1]), ("focus", thumbs[1]))
            style.element_create("VaalCard.Scale.trough", "image", track_card, border=(2, 0, 2, 0), sticky="ew")
            style.element_create("VaalCard.Scale.slider", "image", thumbs_card[0],
                                 ("active", thumbs_card[1]), ("focus", thumbs_card[1]))
        except tk.TclError:
            pass
        style.layout("Vaal.Horizontal.TScale", [
            ("Vaal.Scale.trough", {"sticky": "nswe", "children": [("Vaal.Scale.slider", {"side": "left", "sticky": ""})]}),
        ])
        style.layout("VaalCard.Horizontal.TScale", [
            ("VaalCard.Scale.trough", {"sticky": "nswe", "children": [("VaalCard.Scale.slider", {"side": "left", "sticky": ""})]}),
        ])
        self._apply_ttk_theme()

    def _repaint_scale_set(self, art_tuple, theme: AppTheme, bg_hex: str):
        track, thumb_normal, thumb_hi = art_tuple
        track_w = track.width()
        aa = 4
        bg_rgba = hex_to_rgba(bg_hex)
        t_img = Image.new("RGBA", (track_w * aa, 14 * aa), bg_rgba)
        td = ImageDraw.Draw(t_img)
        td.rounded_rectangle((1 * aa, 5 * aa, (track_w - 1) * aa - 1, 9 * aa - 1),
                             radius=2 * aa, fill=hex_to_rgba(theme.line),
                             outline=hex_to_rgba(theme.panel_border), width=aa // 2)
        t_small = t_img.resize((track_w, 14), Image.Resampling.LANCZOS).convert("RGB")
        tpx = t_small.load()
        track.put(
            " ".join("{" + " ".join(f"#{tpx[x, y][0]:02x}{tpx[x, y][1]:02x}{tpx[x, y][2]:02x}"
                                    for x in range(track_w)) + "}" for y in range(14))
        )
        for thumb, ring_hex, core_hex in (
            (thumb_normal, theme.accent, theme.accent_hi),
            (thumb_hi, theme.accent_hi, theme.primary_fg),
        ):
            k_img = Image.new("RGBA", (12 * aa, 14 * aa), bg_rgba)
            kd = ImageDraw.Draw(k_img)
            if theme.slider_shape == "diamond":
                pts = [(6 * aa, 1 * aa), (11 * aa, 7 * aa), (6 * aa, 13 * aa), (1 * aa, 7 * aa)]
                kd.polygon(pts, fill=hex_to_rgba(ring_hex), outline=hex_to_rgba(theme.primary, 220))
                inner = [(6 * aa, 4 * aa), (8.5 * aa, 7 * aa), (6 * aa, 10 * aa), (3.5 * aa, 7 * aa)]
                kd.polygon(inner, fill=hex_to_rgba(core_hex, 215))
            else:
                kd.ellipse((0, 1 * aa, 12 * aa - 1, 13 * aa - 1),
                           fill=hex_to_rgba(ring_hex), outline=hex_to_rgba(theme.primary, 220), width=aa // 2)
                kd.ellipse((3 * aa, 4 * aa, 9 * aa - 1, 10 * aa - 1), fill=hex_to_rgba(core_hex, 215))
            k_small = k_img.resize((12, 14), Image.Resampling.LANCZOS).convert("RGB")
            kpx = k_small.load()
            thumb.put(
                " ".join("{" + " ".join(f"#{kpx[x, y][0]:02x}{kpx[x, y][1]:02x}{kpx[x, y][2]:02x}"
                                        for x in range(12)) + "}" for y in range(14))
            )

    def _repaint_scale_art(self, theme: AppTheme):
        scale_art = getattr(self, "_scale_art", None)
        if scale_art:
            self._repaint_scale_set(scale_art, theme, theme.panel)
        card_art = getattr(self, "_scale_card_art", None)
        if card_art:
            self._repaint_scale_set(card_art, theme, theme.panel_2)

    def _apply_ttk_theme(self):
        theme = self._app_theme()
        self.root.configure(bg=theme.bg)
        self.root.option_add("*TCombobox*Listbox.background", theme.panel_2)
        self.root.option_add("*TCombobox*Listbox.foreground", theme.text)
        self.root.option_add("*TCombobox*Listbox.selectBackground", theme.primary)
        self.root.option_add("*TCombobox*Listbox.selectForeground", theme.primary_fg)

        style = ttk.Style(self.root)
        style.configure("Vaal.TCombobox", fieldbackground=theme.panel_2, background=theme.panel_3,
                        foreground=theme.text, arrowcolor=theme.accent, bordercolor=theme.line,
                        lightcolor=theme.panel_2, darkcolor=theme.panel_2, padding=(8, 5))
        style.map("Vaal.TCombobox",
                  fieldbackground=[("disabled", theme.panel_2), ("readonly", theme.panel_2)],
                  background=[("disabled", theme.panel_2)],
                  foreground=[("disabled", theme.muted), ("readonly", theme.text)],
                  arrowcolor=[("disabled", theme.muted)],
                  selectbackground=[("readonly", theme.panel_2)],
                  selectforeground=[("readonly", theme.text)],
                  bordercolor=[("focus", theme.accent), ("disabled", theme.line)])
        style.layout(
            "Vaal.Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [
                            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
        style.configure(
            "Vaal.Vertical.TScrollbar",
            background=mix_hex(theme.panel_3, theme.panel_border, 0.45),
            troughcolor=theme.panel,
            arrowcolor=theme.accent,
            bordercolor=theme.panel,
            lightcolor=theme.panel_3,
            darkcolor=theme.panel_3,
            gripcount=0,
            width=8,
            relief="flat",
        )
        style.map("Vaal.Vertical.TScrollbar", background=[("pressed", theme.accent_hi), ("active", theme.accent)])
        self._repaint_scale_art(theme)

    def _load_brand_image(self, filename):
        if ImageTk is None:
            return None
        path = resolve_asset(filename, APP_DIR, DATA_DIR)
        if not path:
            return None
        try:
            with open_asset_image(path) as image:
                return image.convert("RGBA")
        except OSError:
            return None

    def _load_theme_logo(self):
        theme = self._app_theme()
        return self._load_brand_image(theme.logo_file) or self._load_brand_image("va_assets/va_artwork/vaalauras_logo.png")

    def _load_theme_wordmark(self):
        theme = self._app_theme()
        return self._load_brand_image(theme.wordmark_file) or self._load_brand_image("va_assets/va_artwork/vaalauras_wordmark.png")

    def _set_window_icons(self, logo):
        artwork = None
        if logo is not None:
            artwork = ImageEnhance.Brightness(logo).enhance(1.20)
            window_icons = [
                ImageTk.PhotoImage(artwork.resize((size, size), Image.Resampling.LANCZOS), master=self.root)
                for size in (16, 24, 32, 48, 64, 128, 256)
            ]
            self.root.iconphoto(True, *window_icons)
            # Give the main HWND its own icon for the Windows taskbar.
            self.root.iconphoto(False, *window_icons)
            self._window_icons = window_icons
        theme = self._app_theme()
        self._window_icons_theme = theme.name
        apply_window_taskbar_identity(
            self.root,
            app_id=APP_USER_MODEL_ID,
            display_name="VaalAuras",
            relaunch_command=default_relaunch_command(
                APP_DIR, os.path.join("va_source", "va_bars.py"), "import va_bars; va_bars.main()",
            ),
            icon_image=artwork,
            app_folder="VaalAuras",
            theme_name=self._window_icons_theme,
            fallback_ico=os.path.join(os.path.dirname(APP_DIR), "vaalauras.ico"),
        )
        tray = getattr(self, "_tray_icon", None)
        if tray is not None:
            tray.set_icon(theme.logo_file)

    def _style_windows_title_bar(self, window):
        apply_dark_titlebar(window, self._app_theme())

    def _set_update_status(self, text, *, highlight=False):
        lbl = getattr(self, "_update_status_label", None)
        if lbl is None:
            return
        try:
            if not lbl.winfo_exists():
                return
        except tk.TclError:
            return
        theme = self._app_theme()
        message = text or ""
        lbl.configure(text=message, fg=theme.accent_hi if highlight else theme.muted)
        if message:
            if not lbl.winfo_ismapped():
                lbl.pack(anchor="w", pady=(2, 4))
        else:
            lbl.pack_forget()

    def _label(self, parent, text, color=None, size=10, bold=False, **kwargs):
        if color is None:
            color = self._app_theme().text
        return tk.Label(parent, text=text, bg=kwargs.pop("bg", parent["bg"]), fg=color,
                        font=("Segoe UI", size, "bold" if bold else "normal"), **kwargs)

    def _button(self, parent, text, command, primary=False, compact=False, **kwargs):
        theme = self._app_theme()
        return RoundedButton(
            parent, text, command, theme,
            primary=primary, compact=compact, **kwargs,
        )

    def _configured_alert_row(self, parent, name, details, action, command, *, delete=None):
        theme = self._app_theme()
        outer_bg = parent.cget("bg")
        row_bg = theme.panel if outer_bg == theme.panel_2 else theme.panel_2
        item = RoundedFrame(
            parent, bg=row_bg, border=theme.line, outer_bg=outer_bg,
            radius=7, padx=8, pady=6,
        )
        item.pack(fill="x", pady=(0, 5))
        self._button(item, action, command, compact=True, outer_bg=row_bg).pack(side="right", padx=(4, 0))
        if delete is not None:
            self._button(item, "Delete", delete, compact=True, outer_bg=row_bg).pack(side="right", padx=(4, 0))
        wraplength = 115 if delete is not None else 165
        labels = tk.Frame(item, bg=row_bg)
        labels.pack(side="left", fill="x", expand=True)
        self._label(labels, name, theme.text, 9, True, bg=row_bg, wraplength=wraplength, justify="left").pack(anchor="w")
        self._label(labels, details, theme.muted, 8, bg=row_bg, wraplength=wraplength, justify="left").pack(anchor="w")

    def _section_label(self, parent, text):
        theme = self._app_theme()
        row = tk.Frame(parent, bg=theme.panel)
        row.pack(fill="x", pady=(14, 6))
        palette = {".": theme.panel, "a": theme.accent, "h": theme.accent_hi,
                   "b": theme.primary_border, "p": theme.primary}
        upper_rows = [tuple(palette[pixel] for pixel in half + half[-2::-1])
                      for half in _SECTION_GLYPH_ROWS[theme.name]]
        image = tk.PhotoImage(master=row, width=11, height=11)
        image.put(tuple(upper_rows + upper_rows[-2::-1]))
        glyph = tk.Label(row, image=image, bg=theme.panel, bd=0, padx=0, pady=0, highlightthickness=0)
        glyph.image = image
        glyph.pack(side="left", padx=(0, 6))
        self._label(row, text, theme.accent, 9, True, bg=theme.panel).pack(side="left", padx=(0, 8))
        tk.Frame(row, bg=theme.line, height=1).pack(side="left", fill="x", expand=True, pady=(1, 0))
        return row

    def _panel(self, parent):
        theme = self._app_theme()
        panel = RoundedFrame(
            parent, bg=theme.panel, border=theme.line, outer_bg=theme.bg,
            radius=11, padx=0, pady=0,
        )
        return panel

    def _build_ui(self):
        set_ui_corners(ui_corners_mode(getattr(self, "settings", None)))
        theme = self._app_theme()
        shell = tk.Frame(self.root, bg=theme.bg)
        self._shell = shell
        shell.pack(fill="both", expand=True)
        header = tk.Frame(shell, bg=theme.bg)
        self._build_header(header)
        header.pack(fill="x")
        self._top_rail = tk.Frame(shell, bg=theme.line, height=1)
        self._top_rail.pack(fill="x")

        footer = tk.Frame(shell, bg=theme.bg)
        footer.pack(side="bottom", fill="x", padx=16, pady=(6, 10))
        self._build_footer(footer)

        content = tk.Frame(shell, bg=theme.bg)
        self._content_frame = content
        content.pack(fill="both", expand=True, padx=16, pady=(10, 4))
        self._nav_collapsed = bool(getattr(self, "_nav_collapsed", False))
        content.columnconfigure(0, minsize=58 if self._nav_collapsed else 184)
        content.columnconfigure(1, minsize=356)
        content.columnconfigure(2, weight=1)
        content.rowconfigure(0, weight=1)

        self._nav_panel = self._panel(content)
        self._nav_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self._settings_panel = self._panel(content)
        self._settings_panel.grid(row=0, column=1, sticky="nsew", padx=(0, 12))
        self._right_col = tk.Frame(content, bg=theme.bg)
        self._right_col.grid(row=0, column=2, sticky="nsew")
        self._preview_panel = self._panel(self._right_col)
        self._preview_panel.pack(fill="both", expand=True)
        self._build_settings_tabs(self._settings_panel)
        self._build_preview(self._preview_panel)
        if not getattr(self, "_wheel_bound", False):
            self._wheel_bound = True
            self.root.bind_all("<MouseWheel>", self._on_mousewheel)
            if sys.platform != "win32":
                self.root.bind_all("<Button-4>", self._on_mousewheel)
                self.root.bind_all("<Button-5>", self._on_mousewheel)

    def _build_header(self, header):
        theme = self._app_theme()
        size = round(54 * self.root.winfo_fpixels("1i") / 96)
        logo = self._load_theme_logo()
        if not getattr(self, "_defer_window_icons", False) and getattr(self, "_window_icons_theme", None) != theme.name:
            self._set_window_icons(logo)

        title_font = (theme.title_font, 27, "bold")
        wordmark = self._load_theme_wordmark()
        wm_photo = None
        wm_target_w = round(size * 4.35)
        wm_target_h = round(size * 1.63)
        wm_height = wm_target_h
        if wordmark is not None:
            wm_copy = wordmark.resize((wm_target_w, wm_target_h), Image.Resampling.LANCZOS)
            wm_photo = ImageTk.PhotoImage(wm_copy, master=self.root)
            self._header_wordmark = wm_photo
            wm_height = wm_copy.height

        banner_h = max(size + 30, wm_height)
        canvas = tk.Canvas(header, height=banner_h, bg=theme.bg, bd=0, highlightthickness=0)
        canvas.pack(fill="x")
        self._header_canvas = canvas

        logo_x = 18
        logo_y = (banner_h - size) // 2
        text_x = logo_x + (size + 10 if logo is not None else 0)
        text_y = logo_y + size // 2

        backdrop_item = canvas.create_image(0, 0, anchor="nw", tags="header_bg")
        if logo is not None:
            self._build_animated_logo(canvas, logo, size, logo_x, logo_y)
        if wm_photo is not None:
            canvas.create_image(text_x, text_y, image=wm_photo, anchor="w", tags="header_fg")
            ver_x = text_x + wm_photo.width() + 8
        else:
            canvas.create_text(text_x, text_y, text="VaalAuras", font=title_font,
                               fill=theme.text, anchor="w", tags="header_fg")
            ver_x = text_x + 178

        ver_pill = make_rounded_pill_label(
            canvas, f"v{APP_VERSION}",
            bg=theme.panel_2, fg=theme.muted, border=theme.panel_border,
            outer_bg=theme.bg, font_size=8, bold=True, padx=8, pady=2, capsule=True,
        )
        ver_win_id = canvas.create_window(ver_x, text_y + 1, window=ver_pill, anchor="w", tags="header_ver")

        self.status_badge = RoundedPillLabel(
            canvas, "Stopped",
            bg=theme.panel, fg=theme.muted, border=theme.panel_border,
            outer_bg=theme.bg, font_size=9, bold=True, padx=12, pady=4,
            capsule=True, dot_color=theme.muted, min_width=92, fixed_height=32,
        )
        badge = self.status_badge
        self.status_dot = self.status_badge
        self.status_text = self.status_badge

        self.death_recap_button = RoundedButton(
            canvas, "Death Recap", self._open_death_recap, theme,
            compact=True, icon="pulse", icon_color=theme.accent_hi, radius=8, padx=11, pady=5, outer_bg=theme.bg,
        )
        self.launch_poe2_button = RoundedButton(
            canvas, "Play PoE2", self._launch_poe2, theme,
            compact=True, icon="play", icon_color=theme.accent_hi, radius=8, padx=11, pady=5, outer_bg=theme.bg,
        )

        btn_h = max(32, int(self.death_recap_button["height"]))
        btn_w = max(34, btn_h + 2)
        icon_size = btn_h - 6
        self.discord_button = self._header_link(
            canvas, "Discord", "https://discord.com/invite/zQyRMTszXk", "#5865f2", "va_assets/va_artwork/vaalauras_discord.png", icon_size, btn_w, btn_h
        )
        self.twitch_button = self._header_link(
            canvas, "Twitch", "https://www.twitch.tv/icddsayaka", "#9146ff", "va_assets/va_artwork/vaalauras_twitch.png", icon_size, btn_w, btn_h
        )
        self.patreon_button = self._header_link(
            canvas, "Patreon", "https://patreon.com/SayakaNyokota", "#ff4d57", "va_assets/va_artwork/vaalauras_patreon.png", icon_size, btn_w, btn_h
        )
        self.website_button = self._header_website_button(
            canvas, "https://vaalauras.com", icon_size, btn_w, btn_h
        )

        # Mockup right-hand header order (left -> right):
        # [Website] [Patreon] [Twitch] [Discord]  |  [Death Recap] [Play PoE2]  [● Stopped]
        gap = 8
        divider_line = canvas.create_line(0, 0, 0, 0, fill=theme.panel_border, width=1, tags="header_div")
        right_items = (
            (badge, None),
            (self.launch_poe2_button, int(self.launch_poe2_button["width"])),
            (self.death_recap_button, int(self.death_recap_button["width"])),
            (self.discord_button, btn_w),
            (self.twitch_button, btn_w),
            (self.patreon_button, btn_w),
            (self.website_button, btn_w),
        )
        self._header_action_windows = []
        for widget, item_w in right_items:
            kwargs = {"window": widget, "height": btn_h, "anchor": "e"}
            if item_w is not None:
                kwargs["width"] = item_w
            self._header_action_windows.append((canvas.create_window(0, banner_h // 2, **kwargs), widget, item_w))
        bg_state = {"width": 0, "photo": None, "art": None, "recomp_job": None, "last_layout_w": 0}

        def _crop_backdrop(art, x0, y0, x1, y1):
            if art is None:
                return None
            aw, ah = art.size
            cx0 = max(0, min(aw - 1, int(round(x0))))
            cy0 = max(0, min(ah - 1, int(round(y0))))
            cx1 = max(cx0 + 1, min(aw, int(round(x1))))
            cy1 = max(cy0 + 1, min(ah, int(round(y1))))
            return art.crop((cx0, cy0, cx1, cy1))

        def _recomposite_header_widgets():
            bg_state["recomp_job"] = None
            art = bg_state.get("art")
            if art is None or ImageTk is None or not canvas.winfo_exists():
                return
            # Seamless backdrop composite for v1.1.9 pill
            vw, vh = int(ver_pill["width"]), int(ver_pill["height"])
            vx0, vy0 = ver_x, (text_y + 1) - vh // 2
            ver_pill.set_backdrop_crop(_crop_backdrop(art, vx0, vy0, vx0 + vw, vy0 + vh))
            # Seamless backdrop composite for every right-hand action widget
            for win_id, widget, _ in self._header_action_windows:
                coords = canvas.coords(win_id)
                if len(coords) < 2:
                    continue
                rx, cy = coords[0], coords[1]
                ww = int(canvas.itemcget(win_id, "width") or widget.winfo_reqwidth())
                wh = int(canvas.itemcget(win_id, "height") or btn_h)
                crop = _crop_backdrop(art, rx - ww, cy - wh / 2.0, rx, cy + wh / 2.0)
                if hasattr(widget, "set_backdrop_crop"):
                    widget.set_backdrop_crop(crop)

        def _schedule_recomposite():
            prev = bg_state.get("recomp_job")
            if prev is not None:
                try:
                    canvas.after_cancel(prev)
                except tk.TclError:
                    pass
            bg_state["recomp_job"] = canvas.after(65, _recomposite_header_widgets)

        def layout_actions(width=None, *, immediate_recomposite: bool = True):
            if not canvas.winfo_exists():
                return
            w = max(1, width if width is not None else canvas.winfo_width())
            cursor_x = max(18, w - 18)
            for win_id, widget, item_w in self._header_action_windows:
                actual_w = item_w
                if widget is badge:
                    actual_w = max(92, int(badge["width"]))
                    canvas.itemconfigure(win_id, width=actual_w)
                canvas.coords(win_id, cursor_x, banner_h // 2)
                if widget is self.death_recap_button:
                    div_x = cursor_x - actual_w - gap
                    canvas.coords(divider_line, div_x, banner_h // 2 - 11, div_x, banner_h // 2 + 11)
                    cursor_x -= actual_w + gap * 2
                else:
                    cursor_x -= actual_w + gap
            if immediate_recomposite or not canvas.winfo_viewable():
                _recomposite_header_widgets()
            else:
                _schedule_recomposite()

        self._layout_header_actions = layout_actions
        self._recomposite_header_widgets = _recomposite_header_widgets

        def redraw_header(event=None):
            width = max(1, event.width if event is not None else canvas.winfo_width())
            first_paint = bg_state["width"] == 0
            # Pre-render backdrop wide enough for 1440p/4K so live window resizing never re-renders PIL art.
            if width > bg_state["width"] and ImageTk is not None:
                target_w = max(width, 2560)
                bg_state["width"] = target_w
                art = render_header_backdrop(theme, target_w, banner_h)
                bg_state["art"] = art
                if art is not None:
                    photo = ImageTk.PhotoImage(art, master=canvas)
                    bg_state["photo"] = photo
                    canvas._header_bg_photo = photo
                    canvas.itemconfigure(backdrop_item, image=photo)
                    canvas.tag_lower(backdrop_item)
            if width != bg_state["last_layout_w"] or first_paint:
                bg_state["last_layout_w"] = width
                layout_actions(width, immediate_recomposite=first_paint)

        canvas.bind("<Configure>", redraw_header)
        return 0

    def _launch_poe2(self):
        try:
            launch_poe2()
        except OSError as error:
            messagebox.showerror("Couldn't launch Path of Exile 2", str(error), parent=self.root)

    def _header_website_button(self, parent, url, icon_size, btn_w=36, btn_h=32):
        theme = self._app_theme()
        accent = theme.accent
        tint_bg = mix_hex(theme.bg, accent, 0.24)
        button = tk.Button(
            parent, text="", command=lambda: webbrowser.open_new_tab(url),
            bg=tint_bg, activebackground=mix_hex(theme.bg, accent, 0.36),
            fg=theme.text, relief="flat", bd=0, padx=0, pady=0,
            highlightthickness=0, cursor="hand2",
        )
        glyph = self._website_icon(max(18, round(icon_size * 0.86)), color=theme.text)
        state = {"hovered": False}

        def set_backdrop_crop(crop=None):
            if glyph is None or ImageTk is None or not button.winfo_exists():
                return
            img_norm = render_tinted_glass_social_button(
                btn_w, btn_h, accent, theme.bg, glyph, hovered=False, backdrop_crop=crop,
            )
            img_hov = render_tinted_glass_social_button(
                btn_w, btn_h, accent, theme.bg, glyph, hovered=True, backdrop_crop=crop,
            )
            ph_norm = ImageTk.PhotoImage(img_norm, master=parent)
            ph_hov = ImageTk.PhotoImage(img_hov, master=parent)
            button._glass_photos = (ph_norm, ph_hov)
            button.image = ph_hov if state["hovered"] else ph_norm
            button.configure(image=button.image)

        def on_enter(_e):
            state["hovered"] = True
            if hasattr(button, "_glass_photos"):
                button.image = button._glass_photos[1]
                button.configure(image=button.image)

        def on_leave(_e):
            state["hovered"] = False
            if hasattr(button, "_glass_photos"):
                button.image = button._glass_photos[0]
                button.configure(image=button.image)

        button.set_backdrop_crop = set_backdrop_crop
        if glyph is not None and ImageTk is not None:
            set_backdrop_crop(None)
            button.bind("<Enter>", on_enter)
            button.bind("<Leave>", on_leave)
        else:
            button.configure(text="Web")
        return button

    @staticmethod
    def _website_icon(size, color=None):
        if ImageTk is None:
            return None
        scale = 4
        glyph = size * scale
        img = Image.new("RGBA", (glyph, glyph), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        ink = hex_to_rgba(color or get_app_theme().text)
        stroke = max(5, round(glyph * 0.085))
        thin = max(4, round(glyph * 0.07))
        pad = stroke // 2 + 2
        draw.ellipse([pad, pad, glyph - pad - 1, glyph - pad - 1], outline=ink, width=stroke)
        cx = (glyph - 1) / 2.0
        cy = (glyph - 1) / 2.0
        radius = (glyph - 2 * pad) / 2.0
        rx = radius * 0.48
        draw.ellipse([cx - rx, pad, cx + rx, glyph - pad - 1], outline=ink, width=thin)
        draw.line([(pad + 1, cy), (glyph - pad - 2, cy)], fill=ink, width=thin)
        return img.resize((size, size), Image.Resampling.LANCZOS)

    def _header_link(self, parent, text, url, color, filename, icon_size, btn_w=36, btn_h=32):
        theme = self._app_theme()
        tint_bg = mix_hex(theme.bg, color, 0.24)
        button = tk.Button(
            parent, text="", command=lambda: webbrowser.open_new_tab(url),
            bg=tint_bg, activebackground=mix_hex(theme.bg, color, 0.36),
            fg="#ffffff", relief="flat", bd=0, padx=0, pady=0,
            highlightthickness=0, cursor="hand2",
        )
        logo = self._load_brand_image(filename)
        state = {"hovered": False}

        def set_backdrop_crop(crop=None):
            if logo is None or ImageTk is None or not button.winfo_exists():
                return
            img_norm = render_tinted_glass_social_button(
                btn_w, btn_h, color, theme.bg, logo, hovered=False, backdrop_crop=crop,
            )
            img_hov = render_tinted_glass_social_button(
                btn_w, btn_h, color, theme.bg, logo, hovered=True, backdrop_crop=crop,
            )
            ph_norm = ImageTk.PhotoImage(img_norm, master=parent)
            ph_hov = ImageTk.PhotoImage(img_hov, master=parent)
            button._glass_photos = (ph_norm, ph_hov)
            button.image = ph_hov if state["hovered"] else ph_norm
            button.configure(image=button.image)

        def on_enter(_e):
            state["hovered"] = True
            if hasattr(button, "_glass_photos"):
                button.image = button._glass_photos[1]
                button.configure(image=button.image)

        def on_leave(_e):
            state["hovered"] = False
            if hasattr(button, "_glass_photos"):
                button.image = button._glass_photos[0]
                button.configure(image=button.image)

        button.set_backdrop_crop = set_backdrop_crop
        if logo is not None and ImageTk is not None:
            set_backdrop_crop(None)
            button.bind("<Enter>", on_enter)
            button.bind("<Leave>", on_leave)
        else:
            button.configure(text=text[:1], font=("Segoe UI", 9, "bold"),
                             highlightthickness=1, highlightbackground=color)
        return button

    def _open_hotkeys(self):
        self._select_settings_tab("Settings")

    def _dispatch_logo_pointer(self, event):
        tracker = getattr(self, "_logo_tracker", None)
        if tracker is not None:
            tracker(event)

    def _build_animated_logo(self, canvas, logo, size, x0, y0):
        prev_anim = getattr(self, "_logo_eye_anim", None)
        if prev_anim is not None:
            prev_anim.stop()
        neutral = logo.resize((size, size), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(neutral, master=self.root)
        canvas._logo_photo = photo
        canvas.create_image(x0, y0, image=photo, anchor="nw", tags="header_fg")

        eye_x, eye_y = EYE_CENTER
        center_x = x0 + eye_x * size / logo.width
        center_y = y0 + eye_y * size / logo.height

        def render_eye(dx, dy, blink):
            if not canvas.winfo_exists():
                return
            frame = neutral
            if dx or dy or blink > 0.005:
                frame = logo_with_gaze(logo, dx, dy, blink=blink).resize((size, size), Image.Resampling.LANCZOS)
            photo.paste(frame)

        anim = EyeAnimationController(canvas, render_eye, allow_twitch_lock=False)
        anim.start()
        self._logo_eye_anim = anim

        def track_pointer(event):
            if not canvas.winfo_exists():
                return
            x = event.x_root - self.root.winfo_rootx()
            y = event.y_root - self.root.winfo_rooty()
            if not (0 <= x < self.root.winfo_width() and 0 <= y < self.root.winfo_height()):
                anim.set_pointer_gaze(0, 0)
            elif event.type != tk.EventType.Leave:
                dx = event.x_root - canvas.winfo_rootx() - center_x
                dy = event.y_root - canvas.winfo_rooty() - center_y
                distance = max(size, math.hypot(dx, dy))
                anim.set_pointer_gaze(round(9 * dx / distance), round(9 * dy / distance))

        self._logo_tracker = track_pointer
        if not getattr(self, "_logo_pointer_bound", False):
            self._logo_pointer_bound = True
            for sequence in ("<Enter>", "<Motion>", "<Leave>"):
                self.root.bind(sequence, self._dispatch_logo_pointer, add="+")
        canvas.bind("<Unmap>", lambda _event: anim.set_pointer_gaze(0, 0), add="+")
        canvas.bind("<Destroy>", lambda event: anim.stop() if event.widget is canvas else None, add="+")

    def _build_footer(self, footer):
        theme = self._app_theme()
        tk.Frame(footer, bg=theme.line, height=1).pack(fill="x", pady=(0, 8))
        actions = tk.Frame(footer, bg=theme.bg)
        actions.pack(fill="x")
        toggle_hk = hotkey_label(self.settings.get("hotkeys", DEFAULT_HOTKEYS).get("overlay", DEFAULT_HOTKEYS["overlay"])).replace(" + ", "+")
        self.overlay_btn = RoundedButton(
            actions, "Start overlay", self._toggle_overlay, theme,
            primary=True, icon="play", kbd=toggle_hk, radius=8, padx=14, pady=7, min_width=190,
        )
        self.overlay_btn.pack(side="left")
        self._footer_toggle_kbd = None
        self.overlay_test_btn = self._button(actions, "Test overlay", self.toggle_test_overlay, radius=8)
        self.overlay_test_btn.pack(side="left", padx=(8, 0))
        self._button(actions, "Edit mode", self._open_layout_editor, radius=8).pack(side="left", padx=(6, 0))
        self.calibrate_btn = self._button(actions, "Recalibrate", self.request_calibration, radius=8)
        self.calibrate_btn.pack(side="left", padx=(6, 0))

        self.affiliation_note = tk.Label(
            actions,
            text="Not affiliated with or endorsed by Grinding Gear Games",
            bg=theme.bg,
            fg=mix_hex(theme.muted, theme.text, 0.25),
            font=("Segoe UI", 9, "bold"),
            anchor="e",
            justify="right",
        )
        self.affiliation_note.pack(side="right", padx=(12, 0))

        class _AutoHideNote(tk.Label):
            def configure(self, cnf=None, **kw):
                res = super().configure(cnf, **kw)
                txt = str(self.cget("text") or "").strip()
                if txt and not self.winfo_manager():
                    self.pack(fill="x", pady=(4, 0))
                elif not txt and self.winfo_manager():
                    self.pack_forget()
                return res
            config = configure

        self.detection_note = _AutoHideNote(
            footer, text="", bg=theme.bg, fg=theme.muted,
            font=("Segoe UI", 8), anchor="w", justify="left", width=1,
        )

        def wrap_note(event):
            if int(event.widget.cget("wraplength")) != event.width:
                event.widget.configure(wraplength=event.width)

        self.detection_note.bind("<Configure>", wrap_note)

    def _sync_overlay_button(self):
        if self.stop_event is None or self.stop_event.is_set():
            label, icon = "Start overlay", "play"
        elif self._calibration_only:
            label, icon = "Cancel calibration", "stop"
        else:
            label, icon = "Stop overlay", "stop"
        self.overlay_btn.configure(text=label, icon=icon)

    def _apply_nav_width(self, width: int):
        nav_panel = getattr(self, "_nav_panel", None)
        content = getattr(self, "_content_frame", None)
        if nav_panel is None or not nav_panel.winfo_exists():
            return
        theme = self._app_theme()
        w = max(58, min(184, int(round(width))))
        frac = max(0.0, min(1.0, (w - 58.0) / (184.0 - 58.0)))
        if content is not None and content.winfo_exists():
            content.columnconfigure(0, minsize=w)
        nav_panel.configure(width=w)

        title_lbl = getattr(self, "_nav_title_lbl", None)
        if title_lbl is not None and title_lbl.winfo_exists():
            alpha = max(0.0, min(1.0, (w - 82.0) / 56.0))
            if alpha > 0.04:
                title_lbl.configure(fg=mix_hex(theme.panel, theme.muted, alpha))
                if not title_lbl.winfo_manager():
                    title_lbl.place(x=8, rely=0.5, anchor="w")
            elif title_lbl.winfo_manager():
                title_lbl.place_forget()

        toggle_btn = getattr(self, "_nav_toggle_btn", None)
        if toggle_btn is not None and toggle_btn.winfo_exists():
            # Glide smoothly from right-aligned (expanded) to dead-center (collapsed).
            inner_w = max(36, w - 12)
            cx_exp = inner_w - 18
            cx_col = inner_w * 0.5
            cx = round(cx_col + (cx_exp - cx_col) * frac)
            toggle_btn.place(x=cx, rely=0.5, anchor="center")

        for kind, lbl, div in getattr(self, "_nav_group_headers", ()):
            alpha = max(0.0, min(1.0, (w - 84.0) / 54.0))
            if lbl is not None and lbl.winfo_exists():
                if alpha > 0.04:
                    base_fg = mix_hex(theme.panel, theme.muted, 0.72)
                    lbl.configure(fg=mix_hex(theme.panel, base_fg, alpha))
                    if not lbl.winfo_manager():
                        lbl.place(x=6, rely=0.5, anchor="w")
                elif lbl.winfo_manager():
                    lbl.place_forget()
            if div is not None and div.winfo_exists():
                if alpha <= 0.25 and kind == "system":
                    if not div.winfo_manager():
                        div.place(x=2, rely=0.5, relwidth=1.0, width=-4, height=1, anchor="w")
                elif div.winfo_manager():
                    div.place_forget()

        hw_full = getattr(self, "_hw_full", None)
        hw_mini = getattr(self, "_hw_mini", None)
        if hw_full is not None and hw_mini is not None and hw_full.winfo_exists() and hw_mini.winfo_exists():
            want_full = w >= 116
            if want_full:
                if hw_mini.winfo_manager():
                    hw_mini.pack_forget()
                if not hw_full.winfo_manager():
                    hw_full.pack(fill="x")
            else:
                if hw_full.winfo_manager():
                    hw_full.pack_forget()
                if not hw_mini.winfo_manager():
                    hw_mini.pack()

    def _cancel_nav_slide(self, *, snap_target: int | None = None):
        prev_job = getattr(self, "_nav_slide_job", None)
        self._nav_slide_job = None
        if prev_job is not None:
            try:
                self.root.after_cancel(prev_job)
            except tk.TclError:
                pass
        if getattr(self, "_nav_slide_hires", False):
            self._nav_slide_hires = False
            release_hires_timer()
        stage = getattr(self, "_nav_slide_stage", None)
        self._nav_slide_stage = None
        if stage is not None:
            stage.close()
        self._nav_sliding = False
        if snap_target is not None:
            self._nav_cur_width = snap_target
            self._apply_nav_width(snap_target)

    def _free_nav_exp_cache(self):
        cache = getattr(self, "_nav_exp_cache", None)
        self._nav_exp_cache = None
        if cache is not None:
            Win32SlideStage.free_dc_snapshot(cache[1])

    def _toggle_nav_collapse(self):
        self._nav_collapsed = not bool(getattr(self, "_nav_collapsed", False))
        nav_panel = getattr(self, "_nav_panel", None)
        content = getattr(self, "_content_frame", None)
        settings_panel = getattr(self, "_settings_panel", None)
        right_col = getattr(self, "_right_col", None)
        preview_panel = getattr(self, "_preview_panel", None)
        target_w = 58 if self._nav_collapsed else 184

        # If clicked mid-slide, settle the previous stage cleanly first.
        if getattr(self, "_nav_slide_stage", None) is not None or getattr(self, "_nav_slide_job", None) is not None:
            prev_target = 184 if self._nav_collapsed else 58
            self._cancel_nav_slide(snap_target=prev_target)
            if content is not None and content.winfo_exists():
                content.update_idletasks()

        toggle_btn = getattr(self, "_nav_toggle_btn", None)
        if toggle_btn is not None and toggle_btn.winfo_exists():
            toggle_btn.configure(icon="expand" if self._nav_collapsed else "collapse")
        for row in getattr(self, "_nav_items", {}).values():
            if row.winfo_exists():
                row.set_collapsed(self._nav_collapsed)

        if (
            nav_panel is None
            or content is None
            or not nav_panel.winfo_exists()
            or not nav_panel.winfo_viewable()
        ):
            self._nav_cur_width = target_w
            self._apply_nav_width(target_w)
            if hasattr(self, "_refresh_preview"):
                self._refresh_preview()
            return

        theme = self._app_theme()
        start_w = nav_panel.winfo_width() or getattr(self, "_nav_cur_width", None) or (184 if self._nav_collapsed else 58)

        # True 120fps Win32 double-buffered BitBlt composited slide (0.3ms/frame, zero HWND tearing!).
        stage = (
            Win32SlideStage(content, theme.bg)
            if (
                sys.platform == "win32"
                and settings_panel is not None
                and right_col is not None
                and preview_panel is not None
                and settings_panel.winfo_exists()
                and right_col.winfo_exists()
                and preview_panel.winfo_exists()
            )
            else None
        )

        if stage is not None and stage.ok:
            W, H = stage.width, stage.height
            sx0, sw = settings_panel.winfo_x(), settings_panel.winfo_width()
            rx0, rw0 = right_col.winfo_x(), right_col.winfo_width()
            gap1 = max(0, sx0 - start_w)
            gap2 = max(0, rx0 - (sx0 + sw))
            prev_h = preview_panel.winfo_height()
            preview_cv = getattr(self, "_preview_host", None) or getattr(self, "preview", None)
            tb_h = preview_cv.winfo_y() if (preview_cv is not None and preview_cv.winfo_exists()) else 54
            pad_x = preview_cv.winfo_x() if (preview_cv is not None and preview_cv.winfo_exists()) else 14
            prev_cv_h = preview_cv.winfo_height() if (preview_cv is not None and preview_cv.winfo_exists()) else max(40, prev_h - tb_h - 14)
            pad_b = max(0, prev_h - (tb_h + prev_cv_h))

            pos_bar = getattr(self, "_position_bar", None)
            has_pos = bool(pos_bar is not None and pos_bar.winfo_exists() and pos_bar.winfo_ismapped())
            pos_x_off = (pad_x + pos_bar.winfo_x()) if has_pos else 26
            pos_y = (tb_h + pos_bar.winfo_y()) if has_pos else max(tb_h, prev_h - 52)
            pos_w = pos_bar.winfo_width() if has_pos else 0
            pos_h = pos_bar.winfo_height() if has_pos else 0

            dock = getattr(self, "_perf_dock", None)
            has_dock = bool(dock is not None and dock.winfo_exists() and dock.winfo_manager() and dock.winfo_height() > 6)
            dock_y = dock.winfo_y() if has_dock else H
            dock_h = dock.winfo_height() if has_dock else 0

            btn_x0 = (toggle_btn.master.winfo_x() + toggle_btn.winfo_x()) if (toggle_btn is not None and toggle_btn.winfo_exists()) else (start_w - 30)
            btn_y0 = (toggle_btn.master.winfo_y() + toggle_btn.winfo_y()) if (toggle_btn is not None and toggle_btn.winfo_exists()) else 13
            btn_w = toggle_btn.winfo_width() if (toggle_btn is not None and toggle_btn.winfo_exists()) else 24
            btn_h = toggle_btn.winfo_height() if (toggle_btn is not None and toggle_btn.winfo_exists()) else 24

            hw_sub = getattr(self, "_hw_sub_lbl", None)
            hw_txt = hw_sub.cget("text") if (hw_sub is not None and hw_sub.winfo_exists()) else ""
            nav_key = (
                theme.name, getattr(self, "_active_nav_key", ""), get_ui_corners(), H,
                tuple(self._nav_tab_counts().items()), hw_txt,
            )
            exp_dc = None
            exp_w = 184
            if start_w >= 140:
                self._free_nav_exp_cache()
                snap = stage.snapshot_rect_to_dc(0, 0, start_w, H)
                if snap is not None:
                    self._nav_exp_cache = (nav_key, snap, start_w)
                    exp_dc = snap[0]
                    exp_w = start_w
                    if not getattr(self, "_nav_cache_bound", False):
                        self._nav_cache_bound = True
                        self.root.bind("<Destroy>", lambda e: self._free_nav_exp_cache() if e.widget is self.root else None, add="+")
            else:
                cached = getattr(self, "_nav_exp_cache", None)
                if cached is not None and cached[0] == nav_key:
                    exp_dc = cached[1][0]
                    exp_w = cached[2]

            self._nav_slide_stage = stage
            self._nav_sliding = True
            self._nav_slide_hires = acquire_hires_timer()
            t0 = time.perf_counter()
            dur = 0.205
            ew = 14

            def _compose(cur_w: int):
                sx = cur_w + gap1
                rx = sx + sw + gap2
                rw = max(40, W - rx)
                frac = max(0.0, min(1.0, (cur_w - 58.0) / 126.0))

                # 1. Outer background & gutters.
                stage.fill_rect(0, 0, W, H, theme.bg)

                # 2. Nav rail (rock-steady icons on left + smooth sliding right edge + gliding toggle button).
                if exp_dc is not None:
                    body_w = max(0, cur_w - ew)
                    stage.blit_src(0, 0, min(body_w, exp_w), H, 0, 0, src_dc=exp_dc)
                    stage.blit_src(cur_w - ew, 0, ew, H, exp_w - ew, 0, src_dc=exp_dc)
                    # Clear the static toggle-button spot inside header before drawing the gliding button.
                    stage.fill_rect(max(44, cur_w - 44), btn_y0, cur_w - 4, btn_y0 + btn_h, theme.panel)
                else:
                    stage.fill_rect(0, 0, cur_w, H, theme.panel)
                    left_w = min(start_w - ew, cur_w - ew)
                    if left_w > 0:
                        stage.blit_src(0, 0, left_w, H, 0, 0)
                    stage.fill_rect(ew, 0, cur_w - ew, 1, theme.line)
                    stage.fill_rect(ew, H - 1, cur_w - ew, H, theme.line)
                    stage.blit_src(cur_w - ew, 0, ew, H, start_w - ew, 0)
                inner_w = max(36, cur_w - 12)
                btn_cx = round(inner_w * 0.5 + (inner_w - 18 - inner_w * 0.5) * frac)
                btn_left = 6 + btn_cx - btn_w // 2
                if cur_w < 108:
                    stage.fill_rect(6, btn_y0, max(6, cur_w - 4), btn_y0 + btn_h, theme.panel)
                stage.blit_src(btn_left, btn_y0, btn_w, btn_h, btn_x0, btn_y0)

                # 3. Settings panel (100% rigid, zero tearing, zero child-HWND redraw).
                stage.blit_src(sx, 0, sw, H, sx0, 0)

                # 4. Right column: Edit Mode preview (3-slice smooth width composite) + optional Telemetry dock.
                stage.fill_rect(rx, 0, W, prev_h, theme.panel)
                stage.fill_rect(rx + ew, 0, W - ew, 1, theme.line)
                stage.fill_rect(rx + ew, prev_h - 1, W - ew, prev_h, theme.line)

                # 4a. Preview canvas interior (centered HUD smoothly glides to new horizontal center).
                cv_y0 = tb_h
                cv_y1 = prev_h - pad_b
                cv_h = max(0, cv_y1 - cv_y0)
                in_x0 = rx + pad_x + 1
                in_x1 = W - pad_x - 1
                in_w = max(0, in_x1 - in_x0)
                in_w0 = max(0, rw0 - pad_x * 2 - 2)
                stage.fill_rect(rx + pad_x, cv_y0, W - pad_x, cv_y1, theme.ink)
                if in_w > 0 and in_w0 > 0 and cv_h > 2:
                    shift_x = (in_w - in_w0) // 2
                    src_ix = rx0 + pad_x + 1
                    dst_l = in_x0 + shift_x
                    clip_l = max(in_x0, dst_l)
                    clip_r = min(in_x1, dst_l + in_w0)
                    if clip_r > clip_l:
                        stage.blit_src(clip_l, cv_y0 + 1, clip_r - clip_l, cv_h - 2, src_ix + (clip_l - dst_l), cv_y0 + 1)
                        # Erase shifted ghost of the bottom-left selection pill before pinning it to the live left edge.
                        if has_pos and pos_w > 0 and pos_h > 0 and shift_x != 0:
                            old_px = dst_l + (pos_x_off - pad_x - 1)
                            px0 = max(in_x0, old_px)
                            px1 = min(in_x1, old_px + pos_w)
                            if px1 > px0:
                                stage.fill_rect(px0, pos_y, px1, min(cv_y1 - 1, pos_y + pos_h), theme.ink)
                # Crisp 1px canvas outline.
                stage.fill_rect(rx + pad_x, cv_y0, W - pad_x, cv_y0 + 1, theme.line)
                stage.fill_rect(rx + pad_x, cv_y1 - 1, W - pad_x, cv_y1, theme.line)
                stage.fill_rect(rx + pad_x, cv_y0, rx + pad_x + 1, cv_y1, theme.line)
                stage.fill_rect(W - pad_x - 1, cv_y0, W - pad_x, cv_y1, theme.line)

                # Pin bottom-left selection pill to the sliding left edge.
                if has_pos and pos_w > 0 and pos_h > 0 and rx + pos_x_off + pos_w < W - pad_x:
                    stage.blit_src(rx + pos_x_off, pos_y, pos_w, pos_h, rx0 + pos_x_off, pos_y)

                # 4b. Edit Mode top toolbar (left title/res pill glides with rx; right controls stay pinned to W).
                left_tb = min(240, max(ew, rw // 2 - 4), rw0)
                right_tb = min(370, max(ew, rw - left_tb), rw0)
                stage.blit_src(rx, 0, left_tb, tb_h, rx0, 0)
                stage.blit_src(W - right_tb, 0, right_tb, tb_h, rx0 + rw0 - right_tb, 0)

                # 4c. Outer vertical borders & bottom rounded corners of Edit Mode panel.
                stage.blit_src(rx, tb_h, pad_x, prev_h - tb_h, rx0, tb_h)
                stage.blit_src(W - pad_x, tb_h, pad_x, prev_h - tb_h, rx0 + rw0 - pad_x, tb_h)

                # 4d. Optional Telemetry Strip dock below preview.
                if has_dock and dock_h > 0:
                    stage.fill_rect(rx, dock_y, W, dock_y + dock_h, theme.panel)
                    stage.fill_rect(rx + ew, dock_y, W - ew, dock_y + 1, theme.line)
                    stage.fill_rect(rx + ew, dock_y + dock_h - 1, W - ew, dock_y + dock_h, theme.line)
                    dock_r = min(225, rw // 2, rw0)
                    dock_l = min(max(ew, rw - dock_r), rw0)
                    stage.blit_src(rx, dock_y, dock_l, dock_h, rx0, dock_y)
                    stage.blit_src(W - dock_r, dock_y, dock_r, dock_h, rx0 + rw0 - dock_r, dock_y)

                stage.present()

            def _step():
                self._nav_slide_job = None
                if not content.winfo_exists() or stage._closed:
                    if getattr(self, "_nav_slide_hires", False):
                        self._nav_slide_hires = False
                        release_hires_timer()
                    self._nav_sliding = False
                    if self._nav_slide_stage is stage:
                        self._nav_slide_stage = None
                    stage.close()
                    return
                try:
                    u = min(1.0, (time.perf_counter() - t0) / dur)
                    cur_w = round(start_w + (target_w - start_w) * ease_out_quart(u))
                    self._nav_cur_width = cur_w
                    _compose(cur_w)
                except Exception:
                    if getattr(self, "_nav_slide_hires", False):
                        self._nav_slide_hires = False
                        release_hires_timer()
                    self._nav_sliding = False
                    if self._nav_slide_stage is stage:
                        self._nav_slide_stage = None
                    stage.close()
                    return
                if u < 1.0:
                    self._nav_slide_job = self.root.after(8, _step)
                else:
                    if getattr(self, "_nav_slide_hires", False):
                        self._nav_slide_hires = False
                        release_hires_timer()
                    self._nav_sliding = False
                    self._nav_slide_stage = None
                    with freeze_redraw(content):
                        self._nav_cur_width = target_w
                        self._apply_nav_width(target_w)
                        if hasattr(self, "_refresh_preview"):
                            self._refresh_preview()
                        stage.close()

            _step()
            return

        # Non-Windows fallback: direct ease-out width step.
        self._nav_sliding = True
        t0 = time.perf_counter()
        dur = 0.185

        def _step_fallback():
            self._nav_slide_job = None
            if not nav_panel.winfo_exists():
                self._nav_sliding = False
                return
            u = min(1.0, (time.perf_counter() - t0) / dur)
            cur_w = round(start_w + (target_w - start_w) * ease_out_quart(u))
            self._nav_cur_width = cur_w
            self._apply_nav_width(cur_w)
            content.update_idletasks()
            if u < 1.0:
                self._nav_slide_job = self.root.after(12, _step_fallback)
            else:
                self._nav_sliding = False
                self._nav_cur_width = target_w
                self._apply_nav_width(target_w)
                if hasattr(self, "_refresh_preview"):
                    self._refresh_preview()

        _step_fallback()

    def _sync_hardware_badge(self):
        title_lbl = getattr(self, "_hw_title_lbl", None)
        sub_lbl = getattr(self, "_hw_sub_lbl", None)
        if title_lbl is None or not title_lbl.winfo_exists():
            return
        system = self.settings.get("detection_system", "CPU")
        short_sys = "CUDA" if "CUDA" in system.upper() else ("DirectML" if "DIRECTML" in system.upper() else system)
        title_lbl.configure(text=f"{short_sys} Ready" if short_sys != "CPU" else "CPU Mode")
        gpu_text = ""
        raw_gpu = ""
        if hasattr(self, "gpu_combo") and self.gpu_combo.winfo_exists():
            raw_gpu = (self.gpu_combo.get() or "").strip()
        if not raw_gpu or raw_gpu.casefold().startswith("auto"):
            for opt in (getattr(self, "gpu_options", ()) or ()):
                if hasattr(opt, "name"):
                    cand = str(getattr(opt, "name", "") or "").strip()
                elif isinstance(opt, dict):
                    cand = str(opt.get("name", "") or "").strip()
                else:
                    cand = str(opt[1] if isinstance(opt, (tuple, list)) and len(opt) > 1 else opt).strip()
                if cand and not cand.casefold().startswith("auto"):
                    raw_gpu = cand
                    break
        if raw_gpu and not raw_gpu.casefold().startswith("auto"):
            raw = raw_gpu.split("(")[0].strip()
            for sep in (" · ", " - "):
                if sep in raw and raw.upper().startswith("GPU "):
                    raw = raw.split(sep, 1)[1].strip()
            for prefix in ("NVIDIA GeForce ", "AMD Radeon ", "Intel "):
                if raw.startswith(prefix):
                    raw = raw[len(prefix):]
                    break
            gpu_text = raw.strip()
        mon_idx = int(self.settings.get("monitor", 1))
        bits = [b for b in (gpu_text[:18] if gpu_text else "", f"Monitor {mon_idx}") if b]
        if sub_lbl is not None and sub_lbl.winfo_exists():
            sub_lbl.configure(text=" · ".join(bits))

    def _nav_tab_counts(self):
        skills = self.settings.get("skills", {})
        skill_cnt = (
            sum(1 for s in skills.get("slots", ()) if s.get("enabled", True))
            if skills.get("enabled", True) else 0
        )
        buffs = self.settings.get("buffs", {})
        buff_cnt = int(buffs.get("slot_count", 0)) if buffs.get("enabled", True) else 0
        debuffs = self.settings.get("debuffs", {})
        debuff_cnt = int(debuffs.get("slot_count", 0)) if debuffs.get("enabled", True) else 0
        return {
            "Skills": str(skill_cnt) if skill_cnt else None,
            "Buffs": str(buff_cnt) if buff_cnt else None,
            "Debuffs": str(debuff_cnt) if debuff_cnt else None,
        }

    def _sync_nav_counts(self):
        items = getattr(self, "_nav_items", None)
        if not items:
            return
        for title, count_text in self._nav_tab_counts().items():
            row = items.get(title)
            if row is not None and row.winfo_exists() and hasattr(row, "set_count"):
                row.set_count(count_text)

    def _rebuild_nav_rail(self):
        nav_panel = getattr(self, "_nav_panel", None)
        if nav_panel is None or not nav_panel.winfo_exists():
            return
        theme = self._app_theme()
        for child in nav_panel.winfo_children():
            if child is not getattr(nav_panel, "_bg_lbl", None):
                child.destroy()
        collapsed = bool(getattr(self, "_nav_collapsed", False))
        init_w = 58 if collapsed else 184
        self._nav_cur_width = init_w
        nav_panel.pack_propagate(False)
        nav_panel.configure(width=init_w)

        head = tk.Frame(nav_panel, bg=theme.panel, height=40)
        head.pack_propagate(False)
        head.pack(fill="x", padx=6, pady=(5, 0))
        self._nav_title_lbl = tk.Label(
            head, text="TABS", bg=theme.panel, fg=theme.muted, font=("Segoe UI", 8, "bold"),
        )
        self._nav_toggle_btn = RoundedButton(
            head, "", self._toggle_nav_collapse, theme,
            compact=True, icon="expand" if collapsed else "collapse", icon_color=theme.muted,
            radius=6, padx=4, pady=3, fixed_width=24, fixed_height=24, outer_bg=theme.panel,
        )

        tk.Frame(nav_panel, bg=theme.line, height=1).pack(fill="x", padx=1)

        body = tk.Frame(nav_panel, bg=theme.panel, padx=7, pady=8)
        body.pack(fill="both", expand=True, padx=1)

        self._nav_items = {}
        self._nav_icon_cache = []
        self._nav_group_headers = []
        self._settings_tabs = {}
        self._settings_tab_dividers = []

        nav_counts = self._nav_tab_counts()

        hud_specs = (
            ("Bars", "bars", "#e05c6a", None),
            ("Skills", "skills", "#e3a857", nav_counts["Skills"]),
            ("Buffs", "buffs", "#5ec98f", nav_counts["Buffs"]),
            ("Debuffs", "debuffs", "#eb756a", nav_counts["Debuffs"]),
            ("Utility", "utility", "#68b5f5", None),
            ("Sounds", "sounds", "#a985f5", None),
        )
        sys_specs = (
            ("Settings", "settings", theme.accent, None),
            ("Keybinds", "keybinds", theme.muted, None),
            ("Detection", "detection", theme.muted, None),
        )

        def add_group(group_label, specs, is_hud):
            hdr = tk.Frame(body, bg=theme.panel, height=18 if is_hud else 22)
            hdr.pack_propagate(False)
            hdr.pack(fill="x", pady=(0 if is_hud else 4, 2))
            lbl = tk.Label(
                hdr, text=group_label, bg=theme.panel, fg=mix_hex(theme.panel, theme.muted, 0.72),
                font=("Segoe UI", 7, "bold"), anchor="w",
            )
            div = tk.Frame(hdr, bg=theme.line, height=1) if not is_hud else None
            self._nav_group_headers.append(("hud" if is_hud else "system", lbl, div))

            for idx, (title, icon_key, accent_hex, count_text) in enumerate(specs):
                if is_hud and idx > 0:
                    div_item = tk.Frame(body, bg=theme.panel_border, height=0)
                    self._settings_tab_dividers.append(div_item)
                if title in ("Keybinds", "Detection"):
                    cmd = lambda target=title: self._jump_to_settings_section(target)
                else:
                    cmd = lambda page=title: self._select_settings_tab(page)
                row = NavRailRow(
                    body, title, icon_key, accent_hex, theme, cmd,
                    collapsed=collapsed, count_text=count_text,
                )
                row.pack(fill="x", pady=2)

                if title == "Settings":
                    self.setup_btn = row
                    self.settings_btn = row
                self._nav_items[title] = row
                if is_hud:
                    self._settings_tabs[title] = (row, row)

        add_group("HUD MODULES", hud_specs, True)
        add_group("SYSTEM", sys_specs, False)

        # Persistent bottom hardware slot hosting full card (expanded) or compact status dot (collapsed).
        hw_slot = tk.Frame(nav_panel, bg=theme.panel)
        hw_slot.pack(side="bottom", fill="x", padx=8, pady=(4, 10))

        self._hw_full = RoundedFrame(
            hw_slot, bg=theme.panel_2, border=theme.line, outer_bg=theme.panel,
            radius=8, padx=10, pady=8,
        )
        top_hw = tk.Frame(self._hw_full, bg=theme.panel_2)
        top_hw.pack(fill="x")
        self._hw_title_lbl = tk.Label(top_hw, text="Ready", bg=theme.panel_2, fg=theme.text,
                                      font=("Segoe UI", 9, "bold"), anchor="w")
        self._hw_title_lbl.pack(side="left")
        dot_c = tk.Canvas(top_hw, width=8, height=8, bg=theme.panel_2, bd=0, highlightthickness=0)
        if ImageTk is not None:
            dph = ImageTk.PhotoImage(render_status_dot(8, theme.green, theme.panel_2), master=dot_c)
            dot_c._ph = dph
            dot_c.create_image(0, 0, image=dph, anchor="nw")
        else:
            dot_c.create_oval(1, 1, 7, 7, fill=theme.green, outline="")
        dot_c.pack(side="right", pady=2)
        self._hw_sub_lbl = tk.Label(self._hw_full, text="Monitor 1", bg=theme.panel_2, fg=theme.muted,
                                    font=("Segoe UI", 8), anchor="w")
        self._hw_sub_lbl.pack(fill="x", pady=(2, 0))
        self._sync_hardware_badge()

        self._hw_mini = RoundedFrame(
            hw_slot, bg=theme.panel_2, border=theme.line, outer_bg=theme.panel,
            radius=7, padx=6, pady=6,
        )
        dot_m = tk.Canvas(self._hw_mini, width=10, height=10, bg=theme.panel_2, bd=0, highlightthickness=0)
        if ImageTk is not None:
            dph_m = ImageTk.PhotoImage(render_status_dot(10, theme.green, theme.panel_2), master=dot_m)
            dot_m._ph = dph_m
            dot_m.create_image(0, 0, image=dph_m, anchor="nw")
        else:
            dot_m.create_oval(1, 1, 9, 9, fill=theme.green, outline="")
        dot_m.pack()

        self._apply_nav_width(init_w)

    def _jump_to_settings_section(self, section: str):
        self._active_nav_key = section
        if getattr(self, "_settings_page", None) != "Settings":
            self._select_settings_tab("Settings")
        self._sync_nav_selection()
        target = getattr(self, "_settings_section_anchors", {}).get(section)
        if target is not None and target.winfo_exists() and self.scroll_canvas.winfo_exists():
            self.scroll_inner.update_idletasks()
            total_h = max(1, self.scroll_inner.winfo_height())
            frac = max(0.0, min(1.0, target.winfo_y() / total_h))
            self._scroll_settings_to(frac, immediate=False)

    def _sync_nav_selection(self):
        selected = getattr(self, "_active_nav_key", None) or getattr(self, "_settings_page", "Settings")
        for title, row in getattr(self, "_nav_items", {}).items():
            if row.winfo_exists():
                row.set_active(title == selected)

    def _build_settings_tabs(self, parent):
        theme = self._app_theme()
        pages = (("Bars", self._build_bar_settings), ("Skills", self._build_skill_settings),
                 ("Buffs", lambda p: self._build_effect_settings(p, "buffs")),
                 ("Debuffs", lambda p: self._build_effect_settings(p, "debuffs")),
                 ("Utility", self._build_utility_settings), ("Sounds", self._build_sound_settings))

        self._page_subtitles = {
            "Settings": "General & layout",
            "Bars": "Resource bars & globes",
            "Skills": "Cooldowns & charges",
            "Buffs": "Tracked player buffs",
            "Debuffs": "Ailments & warnings",
            "Utility": "Charms, flasks & boss",
            "Sounds": "Audio alert triggers",
        }
        self._rebuild_nav_rail()

        head = tk.Frame(parent, bg=theme.panel, padx=8, pady=5)
        head.pack(fill="x", padx=6, pady=(5, 0))
        self._inspector_title = tk.Label(
            head, text="Settings", bg=theme.panel, fg=theme.text,
            font=("Segoe UI", 15, "bold"), anchor="w",
        )
        self._inspector_title.pack(side="left")
        self._inspector_subtitle = tk.Label(
            head, text="General & layout", bg=theme.panel, fg=theme.muted,
            font=("Segoe UI", 8), anchor="e",
        )
        self._inspector_subtitle.pack(side="right", pady=(3, 0))
        tk.Frame(parent, bg=theme.line, height=1).pack(fill="x", padx=1)

        scroll_wrap = tk.Frame(parent, bg=theme.panel)
        scroll_wrap.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        self.scroll_canvas = tk.Canvas(scroll_wrap, bg=theme.panel, highlightthickness=0, bd=0, width=299)
        scrollbar = ttk.Scrollbar(scroll_wrap, orient="vertical", style="Vaal.Vertical.TScrollbar")
        self._scroll_controller = SmoothCanvasScroller(self.scroll_canvas, scrollbar)
        self._settings_scrollbar = scrollbar
        self._settings_sb_packed = False
        self.scroll_canvas.configure(yscrollcommand=scrollbar.set)
        self.scroll_canvas.pack(side="left", fill="both", expand=True)
        self.scroll_inner = tk.Frame(self.scroll_canvas, bg=theme.panel)
        self.scroll_window_id = self.scroll_canvas.create_window((0, 0), window=self.scroll_inner, anchor="nw")

        self._scroll_content_h = 0

        def _toggle_settings_sb(view_h: int | None = None):
            if not self.scroll_canvas.winfo_exists():
                return
            vh = self.scroll_canvas.winfo_height() if view_h is None else view_h
            need = self._scroll_content_h > max(10, vh + 4)
            if need and not self._settings_sb_packed:
                scrollbar.pack(side="right", fill="y", padx=(0, 2), pady=4)
                self._settings_sb_packed = True
            elif not need and self._settings_sb_packed:
                scrollbar.pack_forget()
                self._settings_sb_packed = False

        def _sync_scroll_width(width: int | None = None):
            if not self.scroll_canvas.winfo_exists() or not self.scroll_inner.winfo_exists():
                return
            cw = self.scroll_canvas.winfo_width() if width is None else int(width)
            if cw > 1 and (cw != self._scroll_last_w or self.scroll_inner.winfo_width() != cw):
                self._scroll_last_w = cw
                self.scroll_canvas.itemconfigure(self.scroll_window_id, width=cw)

        def _sync_settings_sb(_e=None):
            if not self.scroll_canvas.winfo_exists():
                return
            _sync_scroll_width()
            bbox = self.scroll_canvas.bbox("all")
            if bbox:
                self.scroll_canvas.configure(scrollregion=bbox)
                self._scroll_content_h = bbox[3] - bbox[1]
                _toggle_settings_sb()

        self._sync_settings_sb = _sync_settings_sb
        self._scroll_last_w = 0
        self._scroll_last_h = 0
        self.scroll_inner.bind("<Configure>", _sync_settings_sb)
        self.scroll_inner.bind("<Map>", lambda _e: _sync_scroll_width(), add="+")

        def _on_scroll_canvas_cfg(event):
            _sync_scroll_width(event.width)
            if event.height != self._scroll_last_h:
                self._scroll_last_h = event.height
                if self._scroll_content_h > 0:
                    _toggle_settings_sb(event.height)
                else:
                    _sync_settings_sb()

        self.scroll_canvas.bind("<Configure>", _on_scroll_canvas_cfg)
        self.scroll_canvas.bind("<Map>", lambda _e: _sync_scroll_width(), add="+")

        self._settings_pages = {}
        self._effect_bar_selectors = {}
        self._configured_effect_lists = {}
        for title, build in (*pages, ("Settings", self._build_setup_settings)):
            page = tk.Frame(self.scroll_inner, bg=theme.panel)
            self._settings_pages[title] = page
            build(page)
        self._select_settings_tab("Settings")

    def _scroll_settings_to(self, fraction=0, *, immediate=True):
        scroller = getattr(self, "_scroll_controller", None)
        if scroller is not None and scroller.canvas is self.scroll_canvas:
            scroller.moveto(fraction, immediate=immediate)
        elif self.scroll_canvas is not None:
            self.scroll_canvas.yview_moveto(fraction)

    def _select_settings_tab(self, selected):
        if selected == "Setup":
            selected = "Settings"
        self._active_nav_key = selected
        if getattr(self, "_settings_page", None) == selected:
            self._sync_nav_selection()
            # Clicking Settings while scrolled down at Keybinds or Detection smoothly returns to top!
            if selected == "Settings":
                self._scroll_settings_to(0.0, immediate=False)
            return
        with freeze_redraw(getattr(self, "_settings_panel", None)):
            if selected != "Settings":
                self._cancel_hotkey_capture()
            self._settings_page = selected
            if selected == "Settings":
                self._refresh_hotkey_rows()
            elif selected == "Sounds":
                self._refresh_sound_settings()
            elif selected.lower() in self._configured_effect_lists:
                self._refresh_configured_effects(selected.lower())
            if hasattr(self, "_inspector_title") and self._inspector_title.winfo_exists():
                self._inspector_title.configure(text=selected)
            if hasattr(self, "_inspector_subtitle") and self._inspector_subtitle.winfo_exists():
                self._inspector_subtitle.configure(text=self._page_subtitles.get(selected, ""))
            self._sync_nav_selection()
            for title, page in self._settings_pages.items():
                if selected == title:
                    page.pack(fill="both", padx=12, pady=(10, 14))
                else:
                    page.pack_forget()
            self._scroll_settings_to(0.0, immediate=True)
            if hasattr(self, "_sync_settings_sb"):
                self._sync_settings_sb()

    def _on_mousewheel(self, event):
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        if widget is None or widget.winfo_class() in ("TScale", "Spinbox", "TCombobox", "Entry"):
            return
        while widget is not None:
            if widget == self.scroll_canvas:
                if getattr(event, "num", None) == 4:
                    notches = -1
                elif getattr(event, "num", None) == 5:
                    notches = 1
                elif sys.platform == "darwin":
                    notches = -int(event.delta)
                else:
                    delta = getattr(self, "_wheel_remainder", 0) + event.delta
                    notches = -int(delta / 120)
                    self._wheel_remainder = delta + 120 * notches
                if notches:
                    scroller = getattr(self, "_scroll_controller", None)
                    if scroller is not None and scroller.canvas is self.scroll_canvas:
                        scroller.scroll(notches, "units")
                    else:
                        self.scroll_canvas.yview_scroll(notches, "units")
                return
            widget = getattr(widget, "master", None)

    def _field(self, parent, title):
        theme = self._app_theme()
        bg = parent.cget("bg")
        row = tk.Frame(parent, bg=bg)
        row.pack(fill="x", pady=4)
        self._label(row, title, theme.text, 9, bg=bg).pack(side="left", padx=(0, 8))
        return row

    def _choice(self, parent, title, variable, choices, callback, width=15, editable=False):
        theme = self._app_theme()
        row = self._field(parent, title)
        if editable:
            combo = RoundedCombobox(
                row, variable, choices, theme,
                command=callback, width=width,
                bg=theme.panel, outer_bg=row.cget("bg"),
                font_size=8, height=26,
            )
            combo.pack(side="right")
            combo.bind("<<ComboboxSelected>>", lambda _event: callback())
            return combo
        dd = RoundedDropdown(
            row, variable, choices, theme,
            command=callback, bg=theme.panel, outer_bg=row.cget("bg"),
            font_size=8, min_width=max(118, int(width) * 8), height=26,
        )
        dd.pack(side="right")
        dd.bind("<<ComboboxSelected>>", lambda _event: callback())
        return dd

    def _current_overlay_theme_label(self):
        themes = {overlay_theme(self.settings, module) for module in OVERLAY_THEME_MODULES}
        return next(iter(themes)) if len(themes) == 1 else MIXED_VALUE

    def _build_theme_settings(self, parent):
        theme = self._app_theme()
        overlay_var = tk.StringVar(value=self._current_overlay_theme_label())
        app_var = tk.StringVar(value=app_theme_name(self.settings))

        def update_wing_control(animate: bool = False):
            visible = overlay_theme(self.settings, "bars") == "Divinity"
            if animate:
                slide_pack_widget(
                    wings, visible,
                    pack_kwargs={"fill": "x", "pady": (4, 2), "after": overlay_row},
                    duration_ms=140,
                )
            elif visible:
                if not wings.winfo_manager():
                    wings.pack(fill="x", pady=(4, 2), after=overlay_row)
            else:
                wings.pack_forget()

        def change_overlay_theme():
            chosen = overlay_var.get()
            if chosen not in OVERLAY_GRAPHICS:
                overlay_var.set(self._current_overlay_theme_label())
                return
            self.settings["overlay_graphics"] = chosen
            self.settings["overlay_themes"].clear()
            update_wing_control(animate=True)
            self._appearance_changed()
            self._refresh_preview()

        def change_app_theme():
            chosen = app_var.get()
            if chosen not in APP_THEMES:
                app_var.set(app_theme_name(self.settings))
                return
            if chosen == self.settings.get("app_theme"):
                return
            self.settings["app_theme"] = chosen
            self._apply_app_theme()
            self._schedule_save()

        self.overlay_theme_combo = self._choice(
            parent, "Overlay theme", overlay_var, OVERLAY_GRAPHICS, change_overlay_theme, width=15
        )
        overlay_row = self.overlay_theme_combo.master
        wings = self._check(parent, "Show wing ornaments", "show_divinity_wings")
        self.divinity_wings_check = wings
        update_wing_control()
        # Keep hidden ttk.Combobox wired to app_var so automated callers can still drive <<ComboboxSelected>>,
        # while users see only the crisp 5-theme static-eye selector (saving vertical space above the fold).
        self._label(parent, "App theme", theme.text, 9, bg=parent.cget("bg")).pack(anchor="w", pady=(2, 2))
        self.app_theme_combo = ttk.Combobox(
            parent, state="readonly", values=tuple(APP_THEMES), textvariable=app_var, width=15, style="Vaal.TCombobox",
        )
        self.app_theme_combo.bind("<<ComboboxSelected>>", lambda _e: change_app_theme())
        ThemeSwatchStrip(
            parent, app_var, theme, command=change_app_theme, bg=parent.cget("bg"), compact=True,
        ).pack(fill="x", pady=(0, 4))

        # Global UI corner style: Rounded vs Square (applies to EVERY widget, card, button, and icon!)
        corners_row = tk.Frame(parent, bg=parent.cget("bg"))
        corners_row.pack(fill="x", pady=(2, 0))
        self._label(corners_row, "Corners", theme.text, 9, bg=parent.cget("bg")).pack(side="left")
        self._ui_corners_var = tk.StringVar(value=ui_corners_mode(self.settings))

        def change_ui_corners():
            mode = "square" if self._ui_corners_var.get() == "square" else "rounded"
            if self.settings.get("ui_corners", "rounded") == mode:
                return
            self.settings["ui_corners"] = mode
            set_ui_corners(mode)
            self._apply_ui_corners()
            self._schedule_save()

        SegmentedControl(
            corners_row,
            self._ui_corners_var,
            (("rounded", "Rounded"), ("square", "Square")),
            theme,
            command=change_ui_corners,
            compact=True,
            equal_width=False,
            bg=theme.panel,
            outer_bg=parent.cget("bg"),
        ).pack(side="right")

    def _apply_ui_corners(self):
        """Instant in-place corner mode repaint (keeps animations like SegmentedControl pill glide smooth)."""
        mode = ui_corners_mode(self.settings)
        set_ui_corners(mode)
        var = getattr(self, "_ui_corners_var", None)
        if var is not None and var.get() != mode:
            var.set(mode)
        refresh_ui_corners(self.root)
        if hasattr(self, "_refresh_preview"):
            self._refresh_preview()
        dr = getattr(self, "_death_recap_window", None)
        if dr is not None and dr.exists() and hasattr(dr, "refresh_corners"):
            dr.refresh_corners()

    def _apply_app_theme(self):
        set_ui_corners(ui_corners_mode(self.settings))
        self._cancel_hotkey_capture()
        self._cancel_nav_slide()
        cancel_dock = getattr(self, "_cancel_perf_dock_slide", None)
        if callable(cancel_dock):
            cancel_dock()
        self._free_nav_exp_cache()
        old_scroller = getattr(self, "_scroll_controller", None)
        if old_scroller is not None:
            old_scroller.cancel()
        old_eye = getattr(self, "_logo_eye_anim", None)
        if old_eye is not None:
            old_eye.stop()
        self._defer_window_icons = True
        try:
            with freeze_redraw(self.root):
                self._apply_ttk_theme()
                self._style_windows_title_bar(self.root)
                tab = getattr(self, "_settings_page", None) or "Settings"
                mode = self.preview_mode.get() if hasattr(self, "preview_mode") else "Sample"
                note_text = self.detection_note.cget("text") if hasattr(self, "detection_note") else ""
                selected_bars = getattr(self, "_selected_bars", ("life",))
                inspected_bar = getattr(self, "_inspected_bar", "life")
                selected_effects = getattr(self, "_selected_effect_slots", ())
                selected_skill_elements = getattr(self, "_selected_skill_elements", ())

                menu = getattr(self, "_preview_layout_menu", None)
                if menu is not None:
                    menu.dismiss(restore_focus=False)
                shell = getattr(self, "_shell", None)
                deferred_destroy = None
                if shell is not None and shell.winfo_exists():
                    if self.root.winfo_viewable():
                        old_pages = [p for p in getattr(self, "_settings_pages", {}).values() if p.winfo_exists()]
                        shell.pack_forget()
                        deferred_destroy = (shell, old_pages)
                    else:
                        shell.destroy()
                for controls in (
                    getattr(self, "_layout_controls", None),
                    getattr(self, "swatches", None),
                    getattr(self, "_effect_ui", None),
                    getattr(self, "_effect_add_buttons", None),
                    getattr(self, "_skill_name_vars", None),
                    getattr(self, "_skill_cd_vars", None),
                    getattr(self, "_skill_dynamic_cd_vars", None),
                    getattr(self, "_skill_key_labels", None),
                    getattr(self, "_skill_key_vars", None),
                    getattr(self, "_exerted_counter_widgets", None),
                    getattr(self, "_fuel_counter_widgets", None),
                ):
                    if controls is not None:
                        controls.clear()
                self._settings_page = None
                self._bar_drag = self._drag_source = self._drag_target = None
                self._preview_fit_key = self._last_preview_sig = None
                self._last_ui_status = None
                self._selected_bars = selected_bars
                self._inspected_bar = inspected_bar
                self._selected_effect_slots = selected_effects
                self._selected_skill_elements = selected_skill_elements

                self._build_ui()
                self._select_settings_tab(tab)
                if hasattr(self, "preview_mode"):
                    self.preview_mode.set(mode)
                if hasattr(self, "_sync_monitor_controls"):
                    self._sync_monitor_controls()
                if hasattr(self, "_sync_gpu_controls"):
                    self._sync_gpu_controls()
                if hasattr(self, "stop_event"):
                    self._sync_overlay_button()
                if hasattr(self, "overlay_test_btn"):
                    self.overlay_test_btn.configure(
                        text="Stop test" if getattr(self, "overlay_test_mode", False) else "Test overlay"
                    )
                if hasattr(self, "status"):
                    self._update_status()
                if hasattr(self, "detection_note"):
                    self.detection_note.config(text=note_text)
                self._refresh_preview()
        finally:
            self._defer_window_icons = False

        if getattr(self, "_window_icons_theme", None) != self._app_theme().name:
            self._set_window_icons(self._load_theme_logo())

        if deferred_destroy is not None:
            old_shell, old_pages = deferred_destroy
            # Destroy retired tab trees one small chunk per idle tick so the theme switch stays snappy.
            def _drain_old_shell():
                if not self.root.winfo_exists():
                    return
                if old_pages:
                    page = old_pages.pop()
                    if page.winfo_exists():
                        try:
                            page.destroy()
                        except tk.TclError:
                            pass
                    self.root.after(20, _drain_old_shell)
                    return
                if old_shell.winfo_exists():
                    try:
                        old_shell.destroy()
                    except tk.TclError:
                        pass

            self.root.after(25, _drain_old_shell)

    def _build_layout_specific_switch(self, parent, module):
        theme = self._app_theme()
        card = RoundedFrame(
            parent, bg=theme.panel_2, border=theme.line, outer_bg=parent.cget("bg"),
            radius=8, padx=10, pady=7,
        )
        card.pack(fill="x", pady=(6, 6))
        scoped = self.settings.setdefault("layout_specific_config", {})
        var = tk.BooleanVar(value=bool(scoped.get(module, False)))
        state_badge = make_rounded_pill_label(
            card, "Per layout" if var.get() else "Shared",
            bg=theme.panel, fg=theme.accent_hi if var.get() else theme.muted,
            border=theme.accent if var.get() else theme.line, outer_bg=theme.panel_2,
            font_size=7, bold=True, padx=7, pady=1, radius=5,
        )
        state_badge.pack(side="right", padx=(6, 0))

        def sync_visual():
            enabled = bool(var.get())
            state_badge.configure(
                text="Per layout" if enabled else "Shared",
                fg=theme.accent_hi if enabled else theme.muted,
                border=theme.accent if enabled else theme.line,
            )
            card.set_style(border=theme.accent if enabled else theme.line)

        def toggle():
            scoped[module] = bool(var.get())
            sync_visual()
            self._schedule_save()

        row = ToggleRow(card, "Layout-specific config", var, theme, command=toggle, bg=theme.panel_2, bold=True)
        row.pack(side="left", fill="x", expand=True)
        sync_visual()
        return row

    def _build_bar_settings(self, parent):
        theme = self._app_theme()
        top_card, _ = make_surface_card(parent, theme, "Resource bars", pady=(0, 8), inner_pady=8)
        self._slider(top_card, "Alpha", "overlay_alpha.bars", 0, 100, 1, "%")
        self._build_layout_specific_switch(top_card, "bars")

        app_card, _ = make_surface_card(parent, theme, "Appearance", pady=(0, 8), inner_pady=8)
        card_bg = app_card.cget("bg")
        display_mode = tk.StringVar(value=self.settings["resource_display"])

        def sync_resource_display(value, *, animate: bool = False):
            display_mode.set(value)
            want_globe = value == "Globe"
            if animate:
                slide_pack_widget(
                    globe_controls, want_globe,
                    pack_kwargs={"fill": "x", "after": display_picker.master},
                    duration_ms=165,
                )
            elif want_globe:
                globe_controls.pack(fill="x", after=display_picker.master)
            else:
                globe_controls.pack_forget()
            self._sync_bar_editor()

        def set_resource_display():
            value = display_mode.get()
            self.settings["resource_display"] = value
            sync_resource_display(value, animate=True)
            self._render_bar_controls()
            self._settings_changed()
            self._refresh_preview()

        display_picker = self._choice(app_card, "Resource display", display_mode, RESOURCE_DISPLAY_MODES,
                                      set_resource_display)
        globe_controls = tk.Frame(app_card, bg=card_bg)
        self._slider(globe_controls, "Globe diameter (both)", "resource_globe_size", *RESOURCE_GLOBE_SIZE_RANGE, 1, " px")
        globe_texture = tk.StringVar(value=self.settings["resource_globe_texture"])

        def set_globe_texture():
            self.settings["resource_globe_texture"] = globe_texture.get()
            self._sync_bar_editor()
            self._appearance_changed()
            self._refresh_preview()

        self._choice(globe_controls, "Globe texture", globe_texture, RESOURCE_GLOBE_TEXTURES, set_globe_texture)
        self._layout_controls["resource_globe_texture"] = globe_texture.set
        assignments = [tk.StringVar() for _ in STAT_NAMES]
        split_pickers = []
        resources = {BAR_LABELS[name]: name for name in STAT_NAMES}
        split_label = "Split resources"
        whole_globes, whole_pickers, split_controls = {}, {}, {}
        top_arcs, top_pickers = {}, {}

        def sync_assignments(order):
            dedicated = dedicated_globe_resources(self.settings)
            choices = tuple(label for label, name in resources.items() if name not in dedicated)
            for name, control, picker in zip(order, assignments, split_pickers):
                control.set("Used elsewhere" if name in dedicated else BAR_LABELS[name])
                picker.configure(values=choices)

        def swap_assignment(index):
            order = self.settings["resource_globe_order"].copy()
            other = order.index(resources[assignments[index].get()])
            order[index], order[other] = order[other], order[index]
            self.settings["resource_globe_order"] = order
            sync_assignments(order)
            self._render_bar_controls()
            self._settings_changed()
            self._refresh_preview()

        def sync_whole_globes(single):
            top = self.settings["resource_globe_top"]
            dedicated = dedicated_globe_resources(self.settings)
            for globe, variable in whole_globes.items():
                resource = single.get(globe)
                arc = top.get(globe)
                variable.set(BAR_LABELS[resource] if resource else split_label)
                whole_pickers[globe].configure(values=(
                    split_label, *(label for label, name in resources.items()
                                   if name in (resource, arc) or name not in dedicated),
                ))
                top_arcs[globe].set(BAR_LABELS[arc] if arc else "None")
                picker = top_pickers[globe]
                picker.configure(values=("None", *(label for label, name in resources.items()
                                                   if name == arc or name not in dedicated)))
                if resource:
                    split_controls[globe].pack_forget()
                    picker.master.pack(fill="x", pady=4)
                else:
                    picker.master.pack_forget()
                    split_controls[globe].pack(fill="x")
            sync_assignments(self.settings["resource_globe_order"])

        def refresh_globe_choice(globe, resource):
            sync_whole_globes(self.settings["resource_globe_single"])
            self._render_bar_controls()
            self._settings_changed()
            self._select_bars((globe,), resource=resource)

        def set_whole_globe(globe):
            single = self.settings["resource_globe_single"]
            top = self.settings["resource_globe_top"]
            resource = resources.get(whole_globes[globe].get())
            if resource:
                single[globe] = resource
                if top.get(globe) == resource:
                    top.pop(globe)
            else:
                single.pop(globe, None)
                top.pop(globe, None)
            refresh_globe_choice(globe, resource)

        def set_top_arc(globe):
            top = self.settings["resource_globe_top"]
            resource = resources.get(top_arcs[globe].get())
            if resource:
                top[globe] = resource
            else:
                top.pop(globe, None)
            refresh_globe_choice(globe, resource or self.settings["resource_globe_single"][globe])

        globe_size_vars = {}

        def sync_globe_size_controls(_value=None):
            base = self.settings["resource_globe_size"]
            overrides = self.settings.get("resource_globe_sizes") or {}
            for g, var in globe_size_vars.items():
                target = str(overrides.get(g, base))
                if var.get() != target:
                    var.set(target)

        def commit_globe_size(globe, _event=None):
            low, high = RESOURCE_GLOBE_SIZE_RANGE
            overrides = self.settings.setdefault("resource_globe_sizes", {})
            base = self.settings["resource_globe_size"]
            try:
                val = max(low, min(high, int(globe_size_vars[globe].get().strip())))
            except ValueError:
                val = overrides.get(globe, base)
            else:
                if val == base:
                    overrides.pop(globe, None)
                else:
                    overrides[globe] = val
                self._appearance_changed()
                self._refresh_preview()
            globe_size_vars[globe].set(str(val))

        index = 0
        for (globe, positions), side in zip(RESOURCE_GLOBE_POSITIONS.items(), ("Left globe", "Right globe")):
            group = RoundedFrame(
                globe_controls, bg=theme.panel, border=theme.line, outer_bg=card_bg,
                radius=7, padx=9, pady=7,
            )
            group.pack(fill="x", pady=(6, 2))
            self._label(group, side.upper(), theme.muted, 7, True, bg=theme.panel).pack(anchor="w", pady=(0, 3))
            globe_size_vars[globe] = tk.StringVar(
                value=str((self.settings.get("resource_globe_sizes") or {}).get(globe, self.settings["resource_globe_size"]))
            )
            g_size_row = self._field(group, "Diameter (px)")
            g_spin = self._spinbox(g_size_row, globe_size_vars[globe], *RESOURCE_GLOBE_SIZE_RANGE, 1,
                                   command=lambda g=globe: commit_globe_size(g))
            g_spin.bind("<Return>", lambda e, g=globe: commit_globe_size(g, e))
            g_spin.bind("<FocusOut>", lambda e, g=globe: commit_globe_size(g, e))
            whole_globes[globe] = tk.StringVar()
            whole_pickers[globe] = self._choice(group, "Whole globe", whole_globes[globe], (),
                                                lambda key=globe: set_whole_globe(key))
            top_arcs[globe] = tk.StringVar()
            top_pickers[globe] = self._choice(group, "Top arc", top_arcs[globe], (),
                                              lambda key=globe: set_top_arc(key))
            split = split_controls[globe] = tk.Frame(group, bg=theme.panel)
            for position in positions:
                split_pickers.append(self._choice(split, position.title(), assignments[index], (),
                                                  lambda i=index: swap_assignment(i)))
                index += 1
        self._sync_globe_size_controls = sync_globe_size_controls
        self._layout_controls["resource_globe_sizes"] = sync_globe_size_controls
        tk.Frame(globe_controls, bg=theme.line, height=1).pack(fill="x", pady=(8, 4))
        self._label(globe_controls, "STYLING", theme.muted, 7, True, bg=card_bg).pack(anchor="w", pady=(0, 2))
        self._layout_controls["resource_globe_order"] = sync_assignments
        self._layout_controls["resource_globe_single"] = sync_whole_globes
        sync_whole_globes(self.settings["resource_globe_single"])
        self._layout_controls["resource_display"] = sync_resource_display
        self.bar_name = tk.StringVar()
        self.bar_border = tk.StringVar()
        self.bar_height = tk.StringVar()
        self.bar_width = tk.StringVar()
        self.bar_font = tk.StringVar()
        self.bar_font_size = tk.StringVar()
        self.bar_text_format = tk.StringVar()
        self.bar_text_alignment = tk.StringVar()
        self.bar_keep_width = tk.StringVar()
        self._choice(app_card, "Bar", self.bar_name, tuple(BAR_LABELS.values()), self._select_bar_from_menu)
        border_picker = self._choice(app_card, "Border", self.bar_border, ("Rounded", "Square"),
                                     lambda: self._apply_bar_style("border", self.bar_border.get()))
        height_row = self._field(app_card, "Height (px)")
        height_picker = self._spinbox(height_row, self.bar_height, *BAR_HEIGHT_RANGE, 1,
                                      command=self._commit_bar_height)
        height_picker.bind("<Return>", self._commit_bar_height)
        height_picker.bind("<FocusOut>", self._commit_bar_height)
        width_picker = self._spinbox(self._field(app_card, "Width (px, 0 = auto)"), self.bar_width,
                                     *BAR_WIDTH_RANGE, 1, command=self._commit_bar_width)
        width_picker.bind("<Return>", self._commit_bar_width)
        width_picker.bind("<FocusOut>", self._commit_bar_width)
        if not getattr(self, "_font_families", None):
            self._font_families = sorted({f for f in tkfont.families(self.root) if not f.startswith("@")}, key=str.casefold)
        font_picker = self._choice(app_card, "Font", self.bar_font, self._font_families,
                                   self._commit_bar_font, editable=True)
        font_picker.configure(postcommand=lambda: font_picker.configure(values=self._font_matches_for_menu()))
        font_picker.bind("<Return>", self._commit_bar_font)
        font_picker.bind("<Escape>", lambda _event: self.bar_font.set(self._bar_style_value("font")))
        self._choice(app_card, "Font size", self.bar_font_size, ("Auto", *range(8, 37)), self._commit_bar_font_size)
        self._choice(app_card, "Text format", self.bar_text_format, BAR_TEXT_FORMATS,
                     lambda: self._apply_bar_style("text_format", self.bar_text_format.get()))
        alignment_picker = self._choice(app_card, "Text alignment", self.bar_text_alignment, tuple(BAR_TEXT_ANCHORS),
                                        lambda: self._apply_bar_style("text_alignment", self.bar_text_alignment.get()))
        color_row = self._field(app_card, "Fill color")
        self.bar_color = self._button(color_row, "", lambda: self._pick_color(self._bar_editor_selection()[-1]),
                                      compact=True)
        self.bar_color.pack(side="right")
        self.bar_fill_texture = tk.StringVar()
        self.bar_fill_texture_picker = self._choice(
            app_card, "Fill texture", self.bar_fill_texture, FILL_TEXTURES,
            lambda: self._apply_bar_style("fill_texture", self.bar_fill_texture.get()),
        )
        self.bar_overflow_controls = tk.Frame(app_card, bg=card_bg)
        overflow_row = self._field(self.bar_overflow_controls, "Overflow color")
        self.bar_overflow_color = self._button(overflow_row, "", self._pick_overflow_color, compact=True)
        self.bar_overflow_color.pack(side="right")
        self._button(overflow_row, "Reset", self._reset_overflow_color, compact=True).pack(side="right", padx=(0, 5))
        self.bar_overflow_texture = tk.StringVar()
        self.bar_overflow_picker = self._choice(
            self.bar_overflow_controls, "Overflow texture", self.bar_overflow_texture, OVERFLOW_TEXTURES,
            self._commit_overflow_texture,
        )
        self.bar_preview_overflow = tk.BooleanVar(value=False)
        self._themed_checkbox(self.bar_overflow_controls, "Preview overflow", self.bar_preview_overflow,
                              self._refresh_preview).pack(fill="x", pady=2)
        keep_bool = tk.BooleanVar(value=(self.bar_keep_width.get() == "1"))

        def _sync_keep_bool(*_):
            want = self.bar_keep_width.get() == "1"
            if bool(keep_bool.get()) != want:
                keep_bool.set(want)

        def _toggle_keep_width():
            self.bar_keep_width.set("1" if keep_bool.get() else "0")
            self._set_keep_bar_width()

        self.bar_keep_width.trace_add("write", _sync_keep_bool)
        keep_width = ToggleRow(app_card, "Keep width when snapping", keep_bool, theme, command=_toggle_keep_width, bg=card_bg)
        keep_width.pack(fill="x", pady=3)
        self._bar_only_controls = ((border_picker, "readonly"), (alignment_picker, "readonly"),
                                   (height_picker, "normal"), (width_picker, "normal"), (keep_width, "normal"))
        sync_resource_display(display_mode.get())
        self._check(app_card, "Show resource values", "show_text")
        self._slider(app_card, "Low life threshold", "low_life", 0.05, 0.95, 0.05, "%")
        self._slider(app_card, "Low mana threshold", "low_mana", 0.05, 0.95, 0.05, "%")
        self._slider(app_card, "Low Energy Shield threshold", "low_shield", 0.05, 0.95, 0.05, "%")
        self._slider(app_card, "Low Ward threshold", "low_ward", 0.05, 0.95, 0.05, "%")

        colors_card, _ = make_surface_card(parent, theme, "Colors", pady=(0, 8), inner_pady=8)
        color_grid = tk.Frame(colors_card, bg=colors_card.cget("bg"))
        color_grid.pack(fill="x")
        for index, (color, label, toggle) in enumerate((
            ("life_low", "Low life", "show_low_life_color"),
            ("mana_low", "Low mana", "show_low_mana_color"),
            ("shield_low", "Low shield", "show_low_shield_color"),
            ("ward_low", "Low ward", "show_low_ward_color"),
            ("rage_full", "Full Rage", "show_full_rage_color"),
            ("darkness_full", "Full Darkness", "show_full_darkness_color"),
            ("valour_full", "Full Valour", "show_full_valour_color"),
        )):
            self._color_swatch(color_grid, color, label, index, toggle=toggle, columns=1)
        self._color_swatch(color_grid, "bg", "Bar background", 7, columns=1)

        glow_card, _ = make_surface_card(parent, theme, "Resource border glow", pady=(0, 8), inner_pady=8)
        self._check(glow_card, "Glow on low life", "life_low_glow")
        self._check(glow_card, "Glow on low mana", "mana_low_glow")
        self._check(glow_card, "Glow on low Energy Shield", "shield_low_glow")
        self._check(glow_card, "Glow on low Ward", "ward_low_glow")
        self._check(glow_card, "Glow on full Valour", "valour_full_glow")
        glow_grid = tk.Frame(glow_card, bg=glow_card.cget("bg"))
        glow_grid.pack(fill="x", pady=(2, 0))
        self._color_swatch(glow_grid, "life_low_glow", "Life glow", 0)
        self._color_swatch(glow_grid, "mana_low_glow", "Mana glow", 1)
        self._color_swatch(glow_grid, "shield_low_glow", "Shield glow", 2)
        self._color_swatch(glow_grid, "ward_low_glow", "Ward glow", 3)
        self._color_swatch(glow_grid, "valour_full_glow", "Valour glow", 4)

        vis_card, _ = make_surface_card(parent, theme, "Resource visibility & order", pady=(0, 8), inner_pady=8)
        self.bar_controls = tk.Frame(vis_card, bg=vis_card.cget("bg"))
        self.bar_controls.pack(fill="x")
        self._bar_visibility_vars = {name: tk.BooleanVar() for name in STAT_NAMES}
        self._render_bar_controls()

    def _select_bar_from_menu(self):
        name = next(name for name, label in BAR_LABELS.items() if label == self.bar_name.get())
        if self.settings["resource_display"] == "Globe":
            anchor = next((key for key, members in resource_globe_members(self.settings).items()
                           if name in members.values()), None)
            self._select_bars((anchor,) if anchor else (), resource=name)
        else:
            self._select_bars((name,))
        self.preview.focus_set()

    def _select_bars(self, names, *, resource=None):
        self._selected_effect_slots = ()
        self._selected_skill_elements = ()
        self._selected_bars = names
        if resource is not None:
            self._inspected_bar = resource
        elif names and self.settings["resource_display"] == "Globe":
            members = resource_globe_members(self.settings).get(names[-1], {}).values()
            if self._inspected_bar not in members:
                self._inspected_bar = next(iter(members), self._inspected_bar)
        self._sync_bar_editor()
        self._refresh_preview()

    @staticmethod
    def _common_value(values):
        values = iter(values)
        first = next(values)
        return first if all(value == first for value in values) else MIXED_VALUE

    def _bar_editor_selection(self):
        if self.settings["resource_display"] == "Globe":
            return (self._inspected_bar,)
        return self._selected_bars or (self._inspected_bar,)

    def _bar_style_value(self, field):
        return self._common_value(self.settings["bar_styles"][name][field] for name in self._bar_editor_selection())

    def _apply_bar_style(self, field, value):
        if value == self._bar_style_value(field):
            return
        for name in self._bar_editor_selection():
            self.settings["bar_styles"][name][field] = value
        if field == "height":
            self._render_bar_controls()
        self._appearance_changed()
        self._refresh_preview()

    def _commit_bar_height(self, _event=None):
        low, high = BAR_HEIGHT_RANGE
        try:
            height = max(low, min(high, int(self.bar_height.get())))
        except ValueError:
            height = self._bar_style_value("height")
        else:
            self._apply_bar_style("height", height)
        self.bar_height.set(str(height))

    def _commit_bar_width(self, _event=None):
        low, high = BAR_WIDTH_RANGE
        try:
            width = max(low, min(high, int(self.bar_width.get())))
        except ValueError:
            width = self._bar_style_value("fixed_width")
        else:
            self._apply_bar_style("fixed_width", width)
        self.bar_width.set(str(width))
        self._sync_bar_editor()

    def _set_keep_bar_width(self):
        keep = self.bar_keep_width.get() == "1"
        bars, _, _, _, _ = self._layout_geometry()
        for name in self._bar_editor_selection():
            style = self.settings["bar_styles"][name]
            if keep:
                style["fixed_width"] = style["fixed_width"] or bars.get(name, (0, 0, BAR_W))[2]
            else:
                style["fixed_width"] = 0
        self._sync_bar_editor()
        self._appearance_changed()
        self._refresh_preview()

    def _font_matches(self):
        query = self.bar_font.get().strip().casefold()
        matches = [font for font in self._font_families if query in font.casefold()]
        return sorted(matches, key=lambda font: (font.casefold() != query, not font.casefold().startswith(query)))

    def _font_matches_for_menu(self):
        query = self.bar_font.get().strip()
        if not query or query == self._bar_style_value("font"):
            return self._font_families
        return self._font_matches()

    def _commit_bar_font(self, _event=None):
        if self.bar_font.get().strip():
            matches = self._font_matches()
            if matches:
                self._apply_bar_style("font", matches[0])
        self.bar_font.set(self._bar_style_value("font"))
        return "break"

    def _commit_bar_font_size(self):
        size = self.bar_font_size.get()
        self._apply_bar_style("size", 0 if size == "Auto" else int(size))

    def _sync_bar_editor(self):
        globe = self.settings["resource_display"] == "Globe"
        for control, bar_state in self._bar_only_controls:
            control.configure(state="disabled" if globe else bar_state)
        self.bar_fill_texture_picker.configure(
            state="disabled" if globe and self.settings["resource_globe_texture"] == "Resource Flow" else "readonly"
        )
        names = self._bar_editor_selection()
        self._inspected_bar = names[-1]
        self.bar_name.set(BAR_LABELS[names[0]] if len(names) == 1 else f"{len(names)} selected")
        self.bar_border.set(self._bar_style_value("border"))
        self.bar_height.set(str(self._bar_style_value("height")))
        self.bar_width.set(str(self._bar_style_value("fixed_width")))
        self.bar_font.set(self._bar_style_value("font"))
        size = self._bar_style_value("size")
        self.bar_font_size.set(str(size) if size else "Auto")
        self.bar_text_format.set(self._bar_style_value("text_format"))
        self.bar_text_alignment.set(self._bar_style_value("text_alignment"))
        self.bar_fill_texture.set(self._bar_style_value("fill_texture"))
        if all(name in OVERFLOW_COLORS for name in names):
            self.bar_overflow_controls.pack(fill="x", after=self.bar_fill_texture_picker.master)
            self.bar_overflow_picker.configure(values=GLOBE_OVERFLOW_TEXTURES if globe else OVERFLOW_TEXTURES)
            self.bar_overflow_texture.set(self._bar_style_value(self._overflow_texture_field()))
        else:
            self.bar_overflow_controls.pack_forget()
            self.bar_preview_overflow.set(False)
        keep_width = self._common_value(bool(self.settings["bar_styles"][name]["fixed_width"]) for name in names)
        self.bar_keep_width.set(MIXED_VALUE if keep_width == MIXED_VALUE else str(int(keep_width)))
        self._update_bar_swatch()

    def _update_bar_swatch(self):
        theme = self._app_theme()
        value = self._common_value(self.settings["colors"][name] for name in self._bar_editor_selection())
        color = theme.panel_2 if value == MIXED_VALUE else value
        r, g, b = self.root.winfo_rgb(color)
        ink = "#160e0e" if (299 * r + 587 * g + 114 * b) > 36000000 else "#ffffff"
        self.bar_color.config(text=MIXED_VALUE if value == MIXED_VALUE else color.upper(),
                              bg=color, activebackground=color, fg=ink, activeforeground=ink)
        self.bar_color.bind("<Leave>", lambda _e: self.bar_color.config(bg=color))
        self.bar_color.bind("<Enter>", lambda _e: self.bar_color.config(bg=color))
        self._update_overflow_swatch()

    def _update_overflow_swatch(self):
        if not self.bar_overflow_controls.winfo_manager():
            return
        value = self._common_value(_resource_overflow_color(self.settings, name)
                                   for name in self._bar_editor_selection())
        color = self._app_theme().panel_2 if value == MIXED_VALUE else value
        r, g, b = self.root.winfo_rgb(color)
        ink = "#160e0e" if 299 * r + 587 * g + 114 * b > 36000000 else "#ffffff"
        swatch = self.bar_overflow_color
        swatch.config(text=MIXED_VALUE if value == MIXED_VALUE else color.upper(),
                      bg=color, activebackground=color, fg=ink, activeforeground=ink)
        for event in ("<Enter>", "<Leave>"):
            swatch.bind(event, lambda _, shade=color: swatch.config(bg=shade))

    def _preview_bar_overflow(self):
        self.bar_preview_overflow.set(True)
        self._update_overflow_swatch()
        self._refresh_preview()

    def _overflow_texture_field(self):
        return "globe_overflow_texture" if self.settings["resource_display"] == "Globe" else "overflow_texture"

    def _commit_overflow_texture(self):
        self.bar_preview_overflow.set(True)
        texture = self.bar_overflow_texture.get()
        field = self._overflow_texture_field()
        if texture == self._bar_style_value(field):
            self._refresh_preview()
        else:
            self._apply_bar_style(field, texture)

    def _pick_overflow_color(self):
        names = self._bar_editor_selection()
        color = ask_themed_color(
            self.root, initial_color=_resource_overflow_color(self.settings, names[-1]),
            title="Choose overflow color", theme=self._app_theme(),
            style_window=self._style_windows_title_bar,
        )
        if color:
            for name in names:
                self.settings["bar_styles"][name]["overflow_color"] = color
            self._appearance_changed()
            self._preview_bar_overflow()

    def _reset_overflow_color(self):
        for name in self._bar_editor_selection():
            self.settings["bar_styles"][name]["overflow_color"] = OVERFLOW_COLORS[name]
        self._appearance_changed()
        self._preview_bar_overflow()

    def _build_setup_settings(self, parent):
        theme = self._app_theme()
        self._settings_section_anchors = {}

        # 1. Appearance card
        app_card, _ = make_surface_card(parent, theme, "Appearance", pady=(0, 4), inner_pady=5)
        self._build_theme_settings(app_card)

        # 2. Overlay position card (side-by-side X & Y)
        pos_card, _ = make_surface_card(parent, theme, "Overlay position", pady=(0, 4), inner_pady=5)
        self._slider(pos_card, "Center gap", "gap", 0, 600, 5, " px")
        xy_row = tk.Frame(pos_card, bg=theme.panel_2)
        xy_row.pack(fill="x", pady=(2, 3))
        for idx, (axis_lbl, key, low, high, step) in enumerate((
            ("X", "center_x", 0, 3840, 10),
            ("Y", "frame_y", 0, 2160, 10),
        )):
            col = RoundedFrame(
                xy_row, bg=theme.panel, border=theme.panel_border, outer_bg=theme.panel_2,
                radius=6, padx=8, pady=4,
            )
            col.grid(row=0, column=idx, sticky="ew", padx=(0, 6) if idx == 0 else 0)
            xy_row.columnconfigure(idx, weight=1, uniform="pos_xy")
            self._label(col, axis_lbl, theme.muted, 8, True, bg=theme.panel).pack(side="left", padx=(0, 6))
            var = tk.StringVar(value=str(self.settings[key]))

            def _xy_changed(*_, k=key, v=var, lo=low, hi=high):
                try:
                    number = int(v.get())
                except ValueError:
                    return
                number = max(lo, min(hi, number))
                if number != self.settings[k]:
                    _move_layout_origin(self.settings, k, number)
                    self._settings_changed()

            var.trace_add("write", _xy_changed)
            if key in POSITION_FIELDS:
                self._layout_controls[key] = lambda value, v=var: v.set(str(value))
            ent = tk.Entry(
                col, textvariable=var, width=6, justify="right",
                bg=theme.panel, fg=theme.text, insertbackground=theme.accent_hi,
                relief="flat", bd=0, highlightthickness=0, font=("Segoe UI", 9, "bold"),
            )
            ent.pack(side="right")
        self._check(pos_card, "Show in hideouts & towns", "show_overlay_in_hideouts")

        # 3. Combat fade card (master toggle in card header)
        fade_card, fade_head = make_surface_card(parent, theme, "Combat fade", pady=(0, 4), inner_pady=7)
        fade_var = tk.BooleanVar(value=bool(self._get_nested("combat_fade.enabled")))

        def _toggle_combat_fade():
            self._set_nested("combat_fade.enabled", bool(fade_var.get()))
            self._appearance_changed()

        TogglePill(fade_head, fade_var, theme, command=_toggle_combat_fade, bg=theme.panel_2).pack(side="right", pady=(1, 0))
        self._slider(fade_card, "Out-of-combat opacity", "combat_fade.idle_alpha", *COMBAT_FADE_ALPHA_RANGE, 1, "%")
        self._slider(fade_card, "Combat linger", "combat_fade.linger_seconds", *COMBAT_FADE_LINGER_RANGE, 0.5, " s")

        # 4. App behavior card
        beh_card, _ = make_surface_card(parent, theme, "App behavior", pady=(0, 5), inner_pady=6)
        self._label(beh_card, "When minimizing", theme.muted, 8, True, bg=theme.panel_2).pack(anchor="w", pady=(0, 4))
        self._minimize_mode_var = tk.StringVar(
            value="tray" if (bool(self.settings.get("minimize_to_tray", False)) and tray_supported()) else "taskbar"
        )

        def on_minimize_mode_changed():
            use_tray = self._minimize_mode_var.get() == "tray" and tray_supported()
            self.settings["minimize_to_tray"] = use_tray
            sync_tray = getattr(self, "_sync_tray_icon", None)
            if callable(sync_tray):
                sync_tray()
            self._schedule_save()

        SegmentedControl(
            beh_card,
            self._minimize_mode_var,
            (("taskbar", "Taskbar"), ("tray", "System tray")),
            theme,
            command=on_minimize_mode_changed,
            disabled_values=frozenset() if tray_supported() else frozenset({"tray"}),
            compact=False,
            bg=theme.panel,
            outer_bg=theme.panel_2,
        ).pack(fill="x", pady=(0, 6))

        self._check(beh_card, "Auto-start with PoE2", "auto_start_on_poe2")
        self._check(beh_card, "Auto-save logs on exit", "auto_save_logs")

        # 4b. Logs & setup tools card (keeps the top 4 cards completely unclipped above the fold!)
        tools_card, _ = make_surface_card(parent, theme, "Logs & setup", pady=(0, 8), inner_pady=7)
        self._log_folder_label = self._label(
            tools_card, self._effective_log_dir_display(), theme.muted, 8,
            bg=theme.panel_2, wraplength=245, justify="left",
        )
        self._log_folder_label.pack(anchor="w", pady=(0, 6))
        beh_btns = tk.Frame(tools_card, bg=theme.panel_2)
        beh_btns.pack(fill="x")
        self._button(beh_btns, "Log folder", self._choose_log_folder, compact=True).pack(side="left", padx=(0, 6))
        self._button(beh_btns, "Setup wizard", lambda: self._choose_resource_layout(manual=True), compact=True).pack(side="left")

        # 5. Keybinds card
        kb_card, _ = make_surface_card(parent, theme, "Keybinds", pady=(0, 10))
        self._settings_section_anchors["Keybinds"] = kb_card
        self._build_keybinds_settings(kb_card)

        # 6. Detection card (wide crisp RoundedDropdowns so Monitor & GPU labels never clip mid-word!)
        det_card, _ = make_surface_card(parent, theme, "Detection", pady=(0, 10))
        self._settings_section_anchors["Detection"] = det_card
        row = self._field(det_card, "Monitor")
        self.monitor_combo = RoundedDropdown(
            row, None, (), theme, bg=theme.panel, outer_bg=row.cget("bg"),
            font_size=8, min_width=192, height=26,
        )
        self.monitor_combo.pack(side="right")
        self.monitor_combo.bind("<<ComboboxSelected>>", self._monitor_changed)
        sys_row = self._field(det_card, "Detection system")
        self.detection_system_combo = RoundedDropdown(
            sys_row, None, available_detection_systems(gpus=getattr(self, "gpu_options", None)), theme,
            bg=theme.panel, outer_bg=sys_row.cget("bg"), font_size=8, min_width=155, height=26,
        )
        self.detection_system_combo.pack(side="right")
        self.detection_system_combo.bind("<<ComboboxSelected>>", self._detection_system_changed)
        gpu_row = self._field(det_card, "GPU")
        self.gpu_combo = RoundedDropdown(
            gpu_row, None, (), theme, bg=theme.panel, outer_bg=gpu_row.cget("bg"),
            font_size=8, min_width=210, height=26,
        )
        self.gpu_combo.pack(side="right")
        self.gpu_combo.bind("<<ComboboxSelected>>", self._gpu_changed)
        self.detection_system_hint = self._label(
            det_card, "", theme.accent, 8, bg=theme.panel_2, wraplength=245, justify="left"
        )
        self._sync_gpu_controls()
        if getattr(self, "monitor_options", None):
            self._sync_monitor_controls()
        elif hasattr(self, "_refresh_monitors"):
            self._refresh_monitors()
        self._slider(det_card, "Reading interval", "poll_delay", 0.01, 2.00, 0.01, " s")
        self._button(det_card, "Debug dump", self.debug_dump_zones, compact=True).pack(anchor="w", pady=(6, 0))

        # 7. Performance & session card
        perf_card, _ = make_surface_card(parent, theme, "Performance & session", pady=(0, 10))
        perf_cfg = self.settings.get("perf_monitor", {})
        self._perf_enabled_var = tk.BooleanVar(value=bool(perf_cfg.get("enabled", False)))
        self._perf_overlay_var = tk.BooleanVar(value=bool(perf_cfg.get("show_overlay", False)))
        self._perf_pos_var = tk.StringVar(value=perf_cfg.get("overlay_position", PERF_OVERLAY_POSITIONS[0]))
        self._perf_enabled_chk = ToggleRow(
            perf_card, "Enable telemetry strip", self._perf_enabled_var, theme,
            command=self._on_perf_settings_changed, bg=theme.panel_2,
        )
        self._perf_enabled_chk.pack(fill="x", pady=3)
        self._perf_overlay_chk = ToggleRow(
            perf_card, "Show on in-game overlay", self._perf_overlay_var, theme,
            command=lambda: self._on_perf_settings_changed(enable_if_overlay=True), bg=theme.panel_2,
        )
        self._perf_overlay_chk.pack(fill="x", pady=3)
        pos_row = self._field(perf_card, "Overlay corner")
        self.perf_pos_combo = RoundedDropdown(
            pos_row, self._perf_pos_var, PERF_OVERLAY_POSITIONS, theme,
            command=self._on_perf_settings_changed, bg=theme.panel, outer_bg=pos_row.cget("bg"),
            font_size=8, min_width=126, height=26,
        )
        self.perf_pos_combo.pack(side="right")
        self.perf_pos_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_perf_settings_changed())
        perf_actions = tk.Frame(perf_card, bg=theme.panel_2)
        perf_actions.pack(fill="x", pady=(4, 2))
        self.save_session_btn = self._button(perf_actions, "Save session log", self.save_session_log, compact=True)
        self.save_session_btn.pack(side="left")
        self.reset_perf_btn = self._button(perf_actions, "Reset stats", self._reset_perf_session, compact=True)
        self.reset_perf_btn.pack(side="left", padx=(6, 0))
        self._perf_session_note = self._label(
            perf_card, "", theme.muted, 8, bg=theme.panel_2, wraplength=245, justify="left",
        )
        self._perf_session_note.pack(anchor="w", pady=(2, 0))

        # 8. Death recap & replay card
        dr_card, _ = make_surface_card(parent, theme, "Death recap & replay", pady=(0, 10))
        dr_cfg = self.settings.get("death_recap", {})
        self._dr_enabled_var = tk.BooleanVar(value=bool(dr_cfg.get("enabled", True)))
        self._dr_replay_var = tk.BooleanVar(value=bool(dr_cfg.get("record_replay", True)))
        self._dr_near_var = tk.BooleanVar(value=bool(dr_cfg.get("capture_near_deaths", True)))
        self._dr_toast_var = tk.BooleanVar(value=bool(dr_cfg.get("show_toast", True)))
        self._dr_secs_var = tk.DoubleVar(value=float(dr_cfg.get("replay_seconds", 5.0)))
        self._dr_fps_var = tk.IntVar(value=int(dr_cfg.get("replay_fps", 30)))
        self._dr_drop_var = tk.IntVar(value=int(dr_cfg.get("near_death_drop_pct", 25)))
        self._dr_max_var = tk.IntVar(value=int(dr_cfg.get("max_saved_deaths", 30)))

        for label, var in (
            ("Enable Death Recap", self._dr_enabled_var),
            ("Record visual replay", self._dr_replay_var),
            ("Bookmark near-deaths", self._dr_near_var),
            ("In-game notification", self._dr_toast_var),
        ):
            ToggleRow(dr_card, label, var, theme, command=self._on_death_recap_settings_changed, bg=theme.panel_2).pack(fill="x", pady=3)

        for label, var, low, high, inc, suffix in (
            ("Replay length", self._dr_secs_var, 2.0, 10.0, 0.5, " s"),
            ("Replay FPS", self._dr_fps_var, 6, 60, 1, " fps"),
            ("Near-death drop", self._dr_drop_var, 10, 90, 5, "%"),
            ("Max saved recaps", self._dr_max_var, 5, 100, 5, ""),
        ):
            row = self._field(dr_card, label)
            spin = RoundedSpinbox(
                row, theme, from_=low, to=high, increment=inc, textvariable=var, width=6,
                command=self._on_death_recap_settings_changed,
                bg=theme.panel, outer_bg=row.cget("bg"),
            )
            spin.bind("<FocusOut>", lambda _e: self._on_death_recap_settings_changed())
            spin.bind("<Return>", lambda _e: self._on_death_recap_settings_changed())
            if suffix:
                self._label(row, suffix, theme.muted, 8, bg=theme.panel_2).pack(side="right", padx=(4, 0))
            spin.pack(side="right")

        dr_actions = tk.Frame(dr_card, bg=theme.panel_2)
        dr_actions.pack(fill="x", pady=(6, 2))
        self._button(dr_actions, "Open Death Recap", self._open_death_recap, compact=True).pack(side="left")
        self._death_recap_note = self._label(
            dr_card, "", theme.muted, 8, bg=theme.panel_2, wraplength=245, justify="left",
        )
        self._death_recap_note.pack(anchor="w", pady=(2, 0))

        # 9. Updates card
        upd_card, _ = make_surface_card(parent, theme, "Updates", pady=(0, 6))
        upd_row = tk.Frame(upd_card, bg=theme.panel_2)
        upd_row.pack(fill="x", pady=(0, 2))
        self._label(upd_row, f"Version v{APP_VERSION}", theme.text, 9, True, bg=theme.panel_2).pack(side="left")
        self.check_updates_btn = self._button(
            upd_row,
            "Check for updates",
            lambda: self._check_for_updates_async(manual=True),
            compact=True,
        )
        self.check_updates_btn.pack(side="right")
        self._check(upd_card, "Check for updates automatically", "auto_update_check")
        self._update_status_label = self._label(
            upd_card, "", theme.muted, 8, bg=theme.panel_2, wraplength=245, justify="left",
        )
        avail = getattr(self, "_available_update", None)
        if avail is not None:
            self._set_update_status(f"Update v{avail.version} available!", highlight=True)
        self._sync_update_check_button()

    def _effective_log_dir_display(self):
        raw = str(self.settings.get("auto_save_log_dir", "") or "").strip()
        if raw:
            return f"Folder: {raw}"
        docs = Path.home() / "Documents"
        default_dir = (docs if docs.is_dir() else Path.home()) / "VaalAuras Logs"
        return f"Folder: {default_dir} (default)"

    def _choose_log_folder(self):
        eff = getattr(self, "_effective_log_dir", None)
        initial = eff() if callable(eff) else Path.home()
        if not initial.exists():
            initial = Path.home()
        chosen = filedialog.askdirectory(
            parent=self.root,
            title="Select folder for auto-saved VaalAuras session logs",
            initialdir=str(initial),
        )
        if not chosen:
            return
        self.settings["auto_save_log_dir"] = chosen
        lbl = getattr(self, "_log_folder_label", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(text=self._effective_log_dir_display())
        self._schedule_save()

    def _build_keybinds_settings(self, parent):
        theme = self._app_theme()
        self._hotkey_active_action = None
        self._hotkey_rows = {}

        def begin(action):
            if self._hotkey_active_action is None:
                begin_cap = getattr(self, "_begin_hotkey_capture", None)
                if callable(begin_cap):
                    begin_cap()
            self._hotkey_active_action = action
            self._refresh_hotkey_rows()
            if self._hotkey_notice.winfo_exists():
                self._hotkey_notice.configure(text="")
            if self._hotkey_cancel_btn.winfo_exists():
                self._hotkey_cancel_btn.configure(state="normal")
            self._hotkey_rows[action][1].focus_set()

        def finish(binding=None):
            action = self._hotkey_active_action
            if action is None:
                return
            self._hotkey_active_action = None
            finish_cap = getattr(self, "_finish_hotkey_capture", None)
            message = finish_cap(action if binding else None, binding) if callable(finish_cap) else None
            if self._hotkey_notice.winfo_exists():
                self._hotkey_notice.configure(text=message or "")
            if self._hotkey_cancel_btn.winfo_exists():
                self._hotkey_cancel_btn.configure(state="disabled")
            self._refresh_hotkey_rows()

        def capture(event, action):
            if action != self._hotkey_active_action:
                return None
            if getattr(event, "keysym", "") == "Escape":
                finish()
                return "break"
            binding = hotkey_from_event(event)
            if binding is not None:
                finish(binding)
            elif self._hotkey_notice.winfo_exists():
                self._hotkey_notice.configure(text="Press one key with up to two modifiers.")
            return "break"

        def cancel_if_focus_moved(action):
            if self._hotkey_active_action != action:
                return
            btn = self._hotkey_rows.get(action, (None, None))[1]
            if btn is None or not btn.winfo_exists() or self.root.focus_displayof() != btn:
                finish()

        self._finish_inline_hotkey_capture = finish

        card_bg = parent.cget("bg")
        for action, description in HOTKEY_LABELS.items():
            row = RoundedFrame(
                parent, bg=theme.panel, border=theme.line, outer_bg=card_bg,
                radius=7, padx=8, pady=6,
            )
            row.pack(fill="x", pady=(0, 5))
            self._label(row, description, theme.text, 9, True, bg=theme.panel, wraplength=220, justify="left").pack(anchor="w")
            line = tk.Frame(row, bg=theme.panel)
            line.pack(fill="x", pady=(4, 0))
            label = make_keycap(line, "", theme, bg=theme.panel_2)
            label.pack(side="left")
            button = self._button(line, "Rebind", lambda name=action: begin(name), compact=True)
            button.configure(width=9)
            button.pack(side="right")
            button.bind("<KeyPress>", lambda event, name=action: capture(event, name))
            button.bind("<FocusOut>", lambda _event, name=action: self.root.after_idle(cancel_if_focus_moved, name))
            self._hotkey_rows[action] = (label, button)

        self._hotkey_notice = self._label(parent, "", theme.red, 8, bg=card_bg, wraplength=240, justify="left")
        self._hotkey_notice.pack(anchor="w", pady=(2, 4))
        self._hotkey_cancel_btn = self._button(parent, "Cancel rebind", finish, compact=True)
        self._hotkey_cancel_btn.configure(state="disabled")
        self._hotkey_cancel_btn.pack(anchor="w", pady=(0, 2))
        self._refresh_hotkey_rows()

    def _cancel_hotkey_capture(self):
        finish = getattr(self, "_finish_inline_hotkey_capture", None)
        if callable(finish) and getattr(self, "_hotkey_active_action", None) is not None:
            finish()

    def _refresh_hotkey_rows(self):
        rows = getattr(self, "_hotkey_rows", None)
        if not rows:
            return
        theme = self._app_theme()
        listener = getattr(self, "_hotkeys", None)
        unavailable = listener.unavailable if listener is not None else ()
        bindings = self.settings.get("hotkeys", DEFAULT_HOTKEYS)
        active = getattr(self, "_hotkey_active_action", None)
        for action, (label, button) in rows.items():
            if not label.winfo_exists() or not button.winfo_exists():
                continue
            chord = hotkey_label(bindings.get(action, DEFAULT_HOTKEYS[action]))
            available = action not in unavailable or (action == "unlock" and sys.platform == "win32")
            label.configure(
                text=chord if available else f"{chord} (unavailable)",
                fg=theme.accent_hi if available else theme.muted,
            )
            button.configure(text="Press keys" if action == active else "Rebind")
            if action == "overlay":
                compact_chord = chord.replace(" + ", "+")
                if hasattr(self, "overlay_btn") and self.overlay_btn.winfo_exists():
                    self.overlay_btn.configure(kbd=compact_chord)
                kbd = getattr(self, "_footer_toggle_kbd", None)
                if kbd is not None and kbd.winfo_exists():
                    kbd.configure(text=compact_chord)

    def _build_utility_settings(self, parent):
        theme = self._app_theme()
        top_card, _ = make_surface_card(parent, theme, "Utility overlay", pady=(0, 8), inner_pady=8)
        self._slider(top_card, "Alpha", "overlay_alpha.utility", 0, 100, 1, "%")
        self._build_layout_specific_switch(top_card, "utility")

        charms_card, _ = make_surface_card(parent, theme, "Charms", pady=(0, 8), inner_pady=8)
        self._build_charm_settings(charms_card)

        flasks_card, _ = make_surface_card(parent, theme, "Flasks", pady=(0, 8), inner_pady=8)
        self._build_flask_settings(flasks_card)

        self._build_boss_tracking_settings(parent)

    def _build_charm_settings(self, parent):
        card_bg = parent.cget("bg")
        self._check(parent, "Show charms", "show_charms")
        self._check(parent, "Glow when charm empty", "charms.empty_glow", nested=True)
        for label, field in (("Icon size", "slot_size"), ("Spacing", "gap")):
            self._slider(parent, label, f"charms.{field}", *CHARM_LAYOUT_RANGES[field], 1, " px")
        charm_colors = tk.Frame(parent, bg=card_bg)
        charm_colors.pack(fill="x", pady=(2, 0))
        self._color_swatch(charm_colors, "charm_empty_glow", "Empty glow", 0)
        self._button(parent, "Reset charm positions", lambda: self._reset_effect_positions("charms"),
                     compact=True).pack(anchor="w", pady=(8, 2))

    def _build_flask_settings(self, parent):
        theme = self._app_theme()
        card_bg = parent.cget("bg")
        self._check(parent, "Show flasks", "show_flasks")
        self._check(parent, "Show percentage", "flasks.show_text", nested=True)
        self._check(parent, "Glow on low flask", "flasks.low_glow", nested=True)
        self._slider(parent, "Low flask threshold", "flasks.low_threshold", 0.0, 0.50, 0.05, "%")
        border = tk.StringVar(value=self.settings["flasks"].get("border", "Rounded"))

        def change_border():
            self.settings["flasks"]["border"] = border.get()
            self._appearance_changed()
            self._refresh_preview()

        self._choice(parent, "Border", border, ("Rounded", "Square"), change_border, width=16)
        orientation = tk.StringVar(value=self.settings["flasks"]["orientation"])

        def change_orientation():
            self.settings["flasks"]["orientation"] = orientation.get()
            self._appearance_changed()
            self._refresh_preview()

        self._choice(parent, "Fill direction", orientation, FLASK_ORIENTATIONS, change_orientation, width=16)
        self._layout_controls["flasks.orientation"] = orientation.set
        for label, field in (("Bar thickness", "width"), ("Bar length", "height"), ("Spacing", "gap")):
            self._slider(parent, label, f"flasks.{field}", *FLASK_LAYOUT_RANGES[field], 1, " px")
        tk.Frame(parent, bg=theme.line, height=1).pack(fill="x", pady=(8, 4))
        self._label(parent, "COLORS", theme.muted, 7, True, bg=card_bg).pack(anchor="w", pady=(0, 2))
        color_grid = tk.Frame(parent, bg=card_bg)
        color_grid.pack(fill="x")
        self._color_swatch(color_grid, "flask_life", "Life flask", 0)
        self._color_swatch(color_grid, "flask_mana", "Mana flask", 1)
        self._color_swatch(color_grid, "flask_low_glow", "Low glow", 2)
        self._button(parent, "Reset flask positions", lambda: self._reset_effect_positions("flasks"),
                     compact=True).pack(anchor="w", pady=(8, 2))

    def _build_boss_tracking_settings(self, parent):
        theme = self._app_theme()
        cfg = self.settings["boss_tracking"] = normalize_boss_tracking(self.settings.get("boss_tracking"))
        sound_files = tuple(sorted(sound_presets(DATA_DIR, APP_DIR), key=str.casefold)) or ("Alarm.ogg", "Chime.ogg")

        boss_card, _ = make_surface_card(parent, theme, "Boss tracking", pady=(0, 8), inner_pady=8)
        self._check(boss_card, "Enable top-center boss tracking", "boss_tracking.enabled", nested=True)

        cull_card, _ = make_surface_card(parent, theme, "Culling strike range", pady=(0, 8), inner_pady=8)
        self._check(cull_card, "Enable Culling Strike alert", "boss_tracking.cull_enabled", nested=True)
        self._slider(cull_card, "Cull threshold", "boss_tracking.cull_threshold", *BOSS_CULL_THRESHOLD_RANGE, 1, "%")
        self._check(cull_card, "Show pulsing CULL badge", "boss_tracking.cull_glow", nested=True)
        cull_color_row = self._field(cull_card, "Cull badge color")

        def pick_cull_color():
            cur = self.settings["boss_tracking"].get("cull_glow_color", "#ff3b3b")
            picked = ask_themed_color(
                self.root, initial_color=cur, title="Boss Cull badge color",
                theme=self._app_theme(), style_window=self._style_windows_title_bar,
            )
            if picked:
                self.settings["boss_tracking"]["cull_glow_color"] = picked.lower()
                cull_color_btn.configure(bg=picked, activebackground=picked)
                self._appearance_changed()
                self._refresh_preview()

        cur_cull_col = cfg.get("cull_glow_color", "#ff3b3b")
        cull_color_btn = RoundedColorSwatch(
            cull_color_row, cur_cull_col, theme, command=pick_cull_color,
            width=36, height=22, outer_bg=cull_color_row.cget("bg"),
        )
        cull_color_btn.pack(side="right")

        self._check(cull_card, "Play sound in cull range", "boss_tracking.cull_sound", nested=True)
        cull_snd_var = tk.StringVar(value=cfg.get("cull_sound_preset", "Alarm.ogg"))
        cull_snd_row = self._field(cull_card, "Cull sound")
        self._button(cull_snd_row, "Test", lambda: self._play_preset_sound(cull_snd_var.get()), compact=True).pack(side="right", padx=(4, 0))
        cull_snd_combo = RoundedDropdown(
            cull_snd_row, cull_snd_var, sound_files, theme,
            command=lambda: (
                self.settings["boss_tracking"].__setitem__("cull_sound_preset", cull_snd_var.get()),
                self._schedule_save(),
            ),
            bg=theme.panel, outer_bg=cull_snd_row.cget("bg"), font_size=8, min_width=108, height=26,
        )
        cull_snd_combo.pack(side="right")

        uptime_card, _ = make_surface_card(parent, theme, "Boss debuff & ailment uptime", pady=(0, 8), inner_pady=8)
        u_bg = uptime_card.cget("bg")
        self._check(uptime_card, "Track boss debuffs & ailments", "boss_tracking.debuffs_enabled", nested=True)
        self._check(uptime_card, "Sound when debuff drops off boss", "boss_tracking.debuff_drop_sound", nested=True)
        drop_snd_var = tk.StringVar(value=cfg.get("debuff_drop_preset", "Chime.ogg"))
        drop_snd_row = self._field(uptime_card, "Drop-off sound")
        self._button(drop_snd_row, "Test", lambda: self._play_preset_sound(drop_snd_var.get()), compact=True).pack(side="right", padx=(4, 0))
        drop_snd_combo = RoundedDropdown(
            drop_snd_row, drop_snd_var, sound_files, theme,
            command=lambda: (
                self.settings["boss_tracking"].__setitem__("debuff_drop_preset", drop_snd_var.get()),
                self._schedule_save(),
            ),
            bg=theme.panel, outer_bg=drop_snd_row.cget("bg"), font_size=8, min_width=108, height=26,
        )
        drop_snd_combo.pack(side="right")
        self._slider(uptime_card, "Drop alert cooldown", "boss_tracking.debuff_drop_cooldown", *BOSS_DROP_COOLDOWN_RANGE, 0.5, " s")
        self._check(uptime_card, "Show active boss debuffs on overlay", "boss_tracking.debuff_show_overlay", nested=True)
        self._slider(uptime_card, "Boss icon size", "boss_tracking.debuff_icon_size", *BOSS_ICON_SIZE_RANGE, 1, " px")

        preset_row = tk.Frame(uptime_card, bg=u_bg)
        preset_row.pack(fill="x", pady=(4, 4))
        watched_list = tk.Frame(uptime_card, bg=u_bg)

        all_debuffs = sorted(self._effect_catalog_icons.get("debuffs", ()), key=str.casefold)
        if not all_debuffs:
            all_debuffs = sorted(BOSS_DEBUFF_PRESETS["Defaults"], key=str.casefold)

        add_var = tk.StringVar(value=all_debuffs[0] if all_debuffs else "")
        search_var = tk.StringVar()
        add_combo = None

        def render_watched():
            for child in watched_list.winfo_children():
                child.destroy()
            names = self.settings["boss_tracking"].get("watched_debuffs", [])
            for eff_name in names:
                row = RoundedFrame(
                    watched_list, bg=theme.panel, border=theme.line, outer_bg=u_bg,
                    radius=6, padx=8, pady=4,
                )
                row.pack(fill="x", pady=2)
                self._label(row, eff_name, theme.text, 8, bg=theme.panel).pack(side="left")
                self._button(row, "×", lambda n=eff_name: remove_watched(n), compact=True, outer_bg=theme.panel).pack(side="right")

        def set_watched(items):
            self.settings["boss_tracking"]["watched_debuffs"] = sorted(set(items), key=str.casefold)
            self._schedule_save()
            render_watched()
            self._refresh_preview()

        def remove_watched(name):
            cur = [n for n in self.settings["boss_tracking"].get("watched_debuffs", []) if n != name]
            set_watched(cur)

        def add_watched():
            chosen = add_var.get().strip()
            if not chosen:
                return
            cur = list(self.settings["boss_tracking"].get("watched_debuffs", []))
            if chosen not in cur:
                cur.append(chosen)
                set_watched(cur)

        for lbl, key in (("Curses+", "Curses & Exposure"), ("Ailments", "Ailments & Breaks"), ("Defaults", "Defaults")):
            self._button(preset_row, lbl, lambda k=key: set_watched(BOSS_DEBUFF_PRESETS[k]), compact=True).pack(side="left", padx=(0, 4))
        self._button(preset_row, "Clear", lambda: set_watched(()), compact=True).pack(side="left")

        filter_row = tk.Frame(uptime_card, bg=u_bg)
        filter_row.pack(fill="x", pady=(2, 2))
        RoundedEntry(
            filter_row, theme, textvariable=search_var, width=9,
            bg=theme.panel, outer_bg=u_bg, pady=3,
        ).pack(side="left", padx=(0, 4))
        self._button(filter_row, "Add", add_watched, compact=True).pack(side="right")
        add_combo = RoundedDropdown(
            filter_row, add_var, all_debuffs, theme,
            bg=theme.panel, outer_bg=u_bg, font_size=8, min_width=100, height=26,
        )
        add_combo.pack(side="left", fill="x", expand=True, padx=(0, 4))

        def filter_add(*_args):
            q = search_var.get().strip().casefold()
            filtered = [n for n in all_debuffs if q in n.casefold()]
            add_combo.configure(values=filtered)
            if filtered and add_var.get() not in filtered:
                add_var.set(filtered[0])

        search_var.trace_add("write", filter_add)
        watched_list.pack(fill="x", pady=(4, 2))
        render_watched()

    def _build_sound_settings(self, parent):
        theme = self._app_theme()
        panel, _ = make_surface_card(parent, theme, "Sound alerts", pady=(0, 8), inner_pady=8)
        card_bg = panel.cget("bg")
        self._build_layout_specific_switch(panel, "sounds")
        event = tk.StringVar(value=next(iter(SOUND_EVENTS)))
        target = tk.StringVar()
        search = tk.StringVar()
        sound = tk.StringVar()
        volume = tk.DoubleVar(value=DEFAULT_ALERT_VOLUME)
        cooldown_var = tk.StringVar(value="0")
        options = {}
        presets = {}
        flask_names = {key: name for name, key in FLASK_TARGETS.items()}
        charm_names = {"Any Charm": CHARM_ANY_TARGET, **{name: name for name in charm_catalog_names()}}

        def assigned_skills(group):
            return {key: name for slot in self.settings["skills"]["slots"]
                    if (name := slot["name"].strip()) and (key := _skill_name_key(name))
                    and slot_tracks_glory(slot) == (group == "glory")}

        def selection():
            return SOUND_EVENTS[event.get()], options.get(target.get())

        def show_sound():
            group, key = selection()
            reference = self.settings["sound_alerts"].get(group, {}).get(key, {})
            saved = reference.get("preset")
            choices = {"Off": None, **{name: name for name in presets}}
            if saved and saved not in presets:
                choices[f"Missing preset ({saved})"] = saved
            if "file" in reference:
                choices[f"File ({Path(reference['file']).name})"] = None
                sound.set(next(reversed(choices)))
            else:
                sound.set(next((label for label, name in choices.items() if name == saved), "Off"))
            sound_picker.configure(values=tuple(choices), state="readonly" if key else "disabled")
            browse.configure(state="normal" if key else "disabled")
            preview.configure(state="normal" if reference else "disabled")
            level = reference.get("volume", DEFAULT_ALERT_VOLUME)
            volume.set(level)
            volume_label.configure(text=f"{level}%" if reference else "Off")
            volume_slider.configure(state="normal" if reference else "disabled")
            cd_val = reference.get("cooldown", 0.0)
            cooldown_var.set(f"{cd_val:g}" if cd_val else "0")
            cooldown_spin.configure(state="normal" if reference else "disabled")
            self._sound_presets = presets

        def set_sound(group, key, reference):
            if not key:
                return
            if reference and group in ("skills", "glory") and key not in assigned_skills(group):
                filter_targets()
                self._sound_alert_notice.set("Assign this ability in Skills first.")
                return
            alerts = self.settings["sound_alerts"]
            targets = alerts.setdefault(group, {})
            if reference:
                previous = targets.get(key, {})
                if "volume" in previous:
                    reference = {**reference, "volume": previous["volume"]}
                if "cooldown" in previous:
                    reference = {**reference, "cooldown": previous["cooldown"]}
                targets[key] = reference
            else:
                targets.pop(key, None)
                if not targets:
                    alerts.pop(group)
            self._sound_alert_state.reset(group)
            self._layout_version += 1
            self._schedule_save()
            self._sound_alert_notice.set("")
            show_sound()
            show_saved_alerts()

        def change_volume(value):
            group, key = selection()
            targets = self.settings["sound_alerts"].get(group, {})
            if key not in targets:
                return
            level = round(float(value))
            volume.set(level)
            volume_label.configure(text=f"{level}%")
            if targets[key].get("volume", DEFAULT_ALERT_VOLUME) != level:
                targets[key] = {**targets[key], "volume": level}
                self._schedule_save()

        def change_cooldown(_event=None):
            group, key = selection()
            targets = self.settings["sound_alerts"].get(group, {})
            if key not in targets:
                return
            try:
                cd_val = round(max(0.0, min(MAX_ALERT_COOLDOWN, float(cooldown_var.get().strip() or 0))), 1)
            except ValueError:
                cd_val = targets[key].get("cooldown", 0.0)
            cooldown_var.set(f"{cd_val:g}" if cd_val else "0")
            updated = dict(targets[key])
            if cd_val > 0:
                updated["cooldown"] = cd_val
            else:
                updated.pop("cooldown", None)
            if updated != targets[key]:
                targets[key] = updated
                self._schedule_save()
                show_saved_alerts()

        def choose_sound():
            selected = sound.get()
            if selected == "Off":
                set_sound(*selection(), None)
            elif selected in presets:
                set_sound(*selection(), {"preset": selected})

        def browse_sound():
            group, key = selection()
            if not key:
                return
            filename = filedialog.askopenfilename(parent=self.root, title="Choose an alert sound",
                                                  filetypes=(("Ogg audio", "*.ogg"),))
            if filename:
                path = Path(filename)
                if path.suffix.lower() != ".ogg":
                    self._sound_alert_notice.set("Choose an .ogg file.")
                    return
                try:
                    self._sound_player.load(path)
                except RuntimeError as error:
                    self._sound_alert_notice.set(str(error))
                else:
                    set_sound(group, key, {"file": str(path)})

        def filter_targets(*_args):
            group = SOUND_EVENTS[event.get()]
            if group in ("skills", "glory"):
                options_by_name = {name: key for key, name in assigned_skills(group).items()}
            elif group in BUFF_SOUND_GROUPS and "buffs" in self._effect_sound_names:
                options_by_name = self._effect_sound_names["buffs"].copy()
                saved = self.settings["sound_alerts"].get(group, {})
                for key in saved.keys() - options_by_name.values():
                    options_by_name[key] = key
            elif group in BOSS_DEBUFF_SOUND_GROUPS and "debuffs" in self._effect_sound_names:
                options_by_name = {"Any Watched Boss Debuff": BOSS_ANY_DEBUFF_TARGET, **self._effect_sound_names["debuffs"]}
                saved = self.settings["sound_alerts"].get(group, {})
                for key in saved.keys() - options_by_name.values():
                    options_by_name[key] = key
            elif group == "boss_cull":
                options_by_name = {"Boss in Culling Strike range": "boss_cull"}
            elif group in self._effect_sound_names:
                options_by_name = self._effect_sound_names[group].copy()
                saved = self.settings["sound_alerts"].get(group, {})
                for key in saved.keys() - options_by_name.values():
                    options_by_name[key] = key
            elif group in ("flasks", "flasks_low"):
                options_by_name = FLASK_TARGETS
            elif group == "charms_empty":
                options_by_name = charm_names.copy()
                saved = self.settings["sound_alerts"].get(group, {})
                for key in saved.keys() - options_by_name.values():
                    options_by_name[key] = key
            else:
                options_by_name = {BAR_LABELS[group]: group}
            query = search.get().strip().casefold()
            options.clear()
            for name in sorted(options_by_name, key=lambda n: (n not in ("Any Charm", "Any Watched Boss Debuff"), n.casefold())):
                if query in name.casefold():
                    options[name] = options_by_name[name]
            target_picker.configure(values=tuple(options), state="readonly" if options else "disabled")
            if target.get() not in options:
                target.set(next(iter(options), ""))
            show_sound()

        def choose_event():
            target.set("")
            search.set("")
            group = SOUND_EVENTS[event.get()]
            searchable = ("skills", "glory", *BUFF_SOUND_GROUPS, "debuffs", "charms_empty", *BOSS_DEBUFF_SOUND_GROUPS)
            search_entry.configure(state="normal" if group in searchable else "disabled")

        def edit_alert(event_name, key):
            event.set(event_name)
            choose_event()
            if options.get(key) == key:
                name = key
            else:
                name = next((name for name, value in options.items() if value == key), "")
            if name:
                target.set(name)
                show_sound()
                self._scroll_settings_to()
                sound_picker.focus_set()

        def show_saved_alerts():
            for child in saved_list.winfo_children():
                child.destroy()
            alerts = self.settings["sound_alerts"]
            if not alerts:
                self._label(saved_list, "No sound alerts set.", theme.muted, 9).pack(anchor="w")
                return
            for event_name, group in SOUND_EVENTS.items():
                skill_event = group in ("skills", "glory")
                skills = assigned_skills(group) if skill_event else {}
                for key, reference in sorted(alerts.get(group, {}).items(), key=lambda entry: entry[0].casefold()):
                    available = not skill_event or key in skills
                    if skill_event:
                        name = skills.get(key) or self.skill_catalog.names.get(key, key)
                    elif group in ("flasks", "flasks_low"):
                        name = flask_names[key]
                    elif group == "charms_empty":
                        name = "Any Charm" if key == CHARM_ANY_TARGET else key
                    elif group in BOSS_DEBUFF_SOUND_GROUPS:
                        name = "Any Watched Boss Debuff" if key == BOSS_ANY_DEBUFF_TARGET else key
                    elif group == "boss_cull":
                        name = "Boss in Culling Strike range"
                    elif group in RESOURCE_SOUND_STATS:
                        name = BAR_LABELS[key]
                    else:
                        name = key
                    filename = reference.get("preset") or Path(reference["file"]).name
                    cd_tag = f" · {reference['cooldown']:g}s CD" if reference.get("cooldown") else ""
                    details = (f"{event_name} · {filename}{cd_tag}" if available
                               else f"Unassigned in Skills · {filename}{cd_tag}")
                    if available:
                        self._configured_alert_row(saved_list, name, details, "Edit",
                                                   lambda event=event_name, key=key: edit_alert(event, key))
                    else:
                        self._configured_alert_row(saved_list, name, details, "Remove",
                                                   lambda group=group, key=key: set_sound(group, key, None))

        def refresh():
            presets.clear()
            presets.update(sound_presets(DATA_DIR, APP_DIR))
            filter_targets()
            show_saved_alerts()

        self._choice(panel, "Event", event, tuple(SOUND_EVENTS), choose_event, width=18)
        search_row = self._field(panel, "Search")
        search_entry = RoundedEntry(search_row, theme, textvariable=search, bg=theme.panel, outer_bg=search_row.cget("bg"), pady=3)
        search_entry.pack(side="right", fill="x", expand=True)
        target_picker = self._choice(panel, "Target", target, (), show_sound, width=18)
        sound_picker = self._choice(panel, "Sound", sound, (), choose_sound, width=18)
        vol_block = tk.Frame(panel, bg=card_bg)
        vol_block.pack(fill="x", pady=2)
        vol_top = tk.Frame(vol_block, bg=card_bg)
        vol_top.pack(fill="x")
        self._label(vol_top, "Volume", theme.text, 9, bg=card_bg).pack(side="left")
        volume_label = RoundedPillLabel(
            vol_top, "Off", bg=theme.panel, fg=theme.accent_hi, border=theme.line,
            outer_bg=card_bg, font_size=8, bold=True, padx=7, pady=1, radius=5,
        )
        volume_label.pack(side="right")
        volume_slider = RoundedSlider(
            vol_block, volume, theme,
            from_=0, to=DEFAULT_ALERT_VOLUME, length=210,
            command=change_volume, bg=card_bg,
        )
        volume_slider.pack(fill="x", pady=(3, 1))
        cd_row = self._field(panel, "Cooldown (s)")
        self._label(cd_row, "s", theme.muted, 8, bg=card_bg).pack(side="right", padx=(4, 0))
        cooldown_spin = RoundedSpinbox(
            cd_row, theme, from_=0.0, to=60.0, increment=0.5, textvariable=cooldown_var, width=6,
            command=change_cooldown, bg=theme.panel, outer_bg=cd_row.cget("bg"),
        )
        cooldown_spin.bind("<FocusOut>", change_cooldown)
        cooldown_spin.bind("<Return>", change_cooldown)
        cooldown_spin.pack(side="right")
        row = tk.Frame(panel, bg=card_bg)
        row.pack(fill="x", pady=(6, 4))
        browse = self._button(row, "Browse .ogg", browse_sound, compact=True)
        browse.pack(side="left", padx=(0, 6))
        preview = self._button(row, "Preview sound",
                               lambda: self._play_sound_alert(*selection(), preview=True), compact=True)
        preview.pack(side="left")
        self._sound_alert_notice = tk.StringVar()
        notice = self._label(panel, "", theme.red, 8, bg=card_bg, textvariable=self._sound_alert_notice, wraplength=240, justify="left")
        notice.pack(anchor="w")
        saved_card, _ = make_surface_card(parent, theme, "Saved alerts", pady=(0, 8), inner_pady=8)
        saved_list = tk.Frame(saved_card, bg=saved_card.cget("bg"))
        saved_list.pack(fill="x")
        search.trace_add("write", filter_targets)
        self._refresh_sound_settings = refresh
        choose_event()

    def _confirm_delete_bar(self, name):
        theme = self._app_theme()
        previous_focus = self.root.focus_get()
        prompt = RoundedFrame(
            self.root, bg=theme.panel, border=theme.accent, outer_bg=theme.bg,
            radius=10, padx=14, pady=12,
        )
        confirmed = False

        def close(delete=False):
            nonlocal confirmed
            confirmed = delete
            prompt.destroy()

        self._label(prompt, "Delete bar", theme.accent_hi, 10, True).pack(anchor="w")
        tk.Frame(prompt, bg=theme.line, height=1).pack(fill="x", pady=(8, 10))
        self._label(prompt, f"Delete {name} and its rules?", theme.text, 9,
                    wraplength=245, justify="left").pack(anchor="w")
        actions = tk.Frame(prompt, bg=theme.panel)
        actions.pack(anchor="e", pady=(14, 0))
        cancel = self._button(actions, "Cancel", close, compact=True)
        delete = self._button(actions, "Delete", lambda: close(True), primary=True, compact=True)
        cancel.pack(side="left", padx=(0, 6))
        delete.pack(side="left")
        for button, other in ((cancel, delete), (delete, cancel)):
            def change_focus(_event, target=other):
                target.focus_set()
                return "break"

            button.bind("<Tab>", change_focus)
            button.bind("<Shift-Tab>", change_focus)
            button.bind("<Return>", lambda _event, target=button: target.invoke())
            button.bind("<Escape>", lambda _event: close())

        prompt.place(relx=0.5, rely=0.5, anchor="center")
        prompt.lift()
        prompt.update_idletasks()
        prompt.grab_set()
        cancel.focus_set()
        self.root.wait_window(prompt)
        if previous_focus is not None and previous_focus.winfo_exists():
            previous_focus.focus_set()
        return confirmed

    def _build_effect_settings(self, parent, kind):
        theme = self._app_theme()
        top_card, _ = make_surface_card(parent, theme, f"{kind.title()} overlay", pady=(0, 8), inner_pady=8)
        self._slider(top_card, "Alpha", f"overlay_alpha.{kind}", 0, 100, 1, "%")
        self._build_layout_specific_switch(top_card, kind)

        layout_card, _ = make_surface_card(parent, theme, "Slot layout", pady=(0, 8), inner_pady=8)
        l_bg = layout_card.cget("bg")
        selection = tk.StringVar()
        layout_body = tk.Frame(layout_card, bg=l_bg)
        extra_body = tk.Frame(parent, bg=theme.panel)
        selected = kind
        detector = DebuffDetector if kind == "debuffs" else BuffDetector
        cat_cache = getattr(self, "_effect_catalog_raw", None)
        if cat_cache is None:
            cat_cache = self._effect_catalog_raw = {}
        cat_key = (kind, EFFECT_CATALOGS[kind])
        if cat_key in cat_cache:
            entries, aliases, catalog_error = cat_cache[cat_key]
        else:
            catalog_error = None
            try:
                entries, aliases = detector.load_icons(*EFFECT_CATALOGS[kind])
            except (OSError, ValueError) as error:
                entries, aliases = (), {}
                catalog_error = str(error)
            cat_cache[cat_key] = (entries, aliases, catalog_error)
        self._effect_catalog_icons[kind] = {name: path for name, path, _ in entries}
        self._effect_sound_names[kind] = aliases

        def options():
            return {effect_bar_label(key, source): key for key, source in
                    effect_bars(self.settings, kind)}

        def choose(group, *, clear_selection=True):
            nonlocal selected
            for key in tuple(self._layout_controls):
                if key.startswith(selected + "."):
                    self._layout_controls.pop(key)
            self._effect_ui.pop(selected, None)
            for child in layout_body.winfo_children():
                child.destroy()
            for child in extra_body.winfo_children():
                child.destroy()
            selected = group
            if clear_selection:
                self._selected_effect_slots = ()
            picker.config(values=tuple(options()))
            selection.set(effect_bar_label(group, kind))
            for bar_kind, button in self._effect_add_buttons.items():
                available = available_custom_effect_bar(self.settings, bar_kind) is not None
                button.config(state="normal" if available else "disabled")
            delete_button.config(state="normal" if group != kind else "disabled")
            self._build_effect_bar_controls(layout_body, group, kind, aliases, catalog_error, extra_parent=extra_body)

        def select():
            choose(options().get(selection.get(), kind))
            self._refresh_preview()

        def add():
            group = available_custom_effect_bar(self.settings, kind)
            if group is not None:
                self.settings[group] = new_effect_bar(kind)
                choose(group)
                self._appearance_changed()

        def delete():
            if selected in CUSTOM_EFFECT_BARS:
                if not self._confirm_delete_bar(effect_bar_label(selected, kind)):
                    return
                keys = set(EFFECT_SLOT_KEYS[selected].values())
                sources = [self.settings, *self.settings["layout_presets"].values()]
                for source in sources:
                    anchors = source.get("layout_anchors", {})
                    for key in tuple(anchors):
                        links = anchors[key]
                        if key in keys:
                            anchors.pop(key)
                            continue
                        for role in tuple(links):
                            if links[role]["target"] in keys:
                                links.pop(role)
                        if "primary" not in links:
                            if "fallback" in links:
                                links["primary"] = links.pop("fallback")
                            else:
                                anchors.pop(key)
                    if source is not self.settings:
                        source.pop(selected, None)
                self.settings[selected] = new_effect_bar()
                if not effect_capture_enabled(self.settings, kind):
                    self._effect_trackers[kind].clear()
                choose(kind)
                self._refresh_configured_effects(kind)
                self._appearance_changed()

        picker = self._choice(layout_card, "Bar", selection, (), select, width=19)
        row = tk.Frame(layout_card, bg=l_bg)
        row.pack(fill="x", pady=(2, 4))
        add_button = self._button(row, "Add bar", add, compact=True)
        self._effect_add_buttons[kind] = add_button
        delete_button = self._button(row, "Delete bar", delete, compact=True)
        share_button = self._button(row, "Share", lambda: self._open_bar_export(selected), compact=True)
        import_button = self._button(row, "Import", lambda: self._open_bar_import(selected), compact=True)
        add_button.pack(side="left", padx=(0, 4))
        delete_button.pack(side="left", padx=(0, 4))
        share_button.pack(side="left", padx=(0, 4))
        import_button.pack(side="left")
        layout_body.pack(fill="x")
        extra_body.pack(fill="x")

        cfg_card, _ = make_surface_card(parent, theme, f"Configured {kind}", pady=(0, 8), inner_pady=8)
        configured_list = tk.Frame(cfg_card, bg=cfg_card.cget("bg"))
        configured_list.pack(fill="x")
        self._configured_effect_lists[kind] = configured_list
        self._effect_bar_selectors[kind] = choose
        choose(kind)

    def _refresh_configured_effects(self, kind):
        parent = self._configured_effect_lists[kind]
        for child in parent.winfo_children():
            child.destroy()
        rows = []
        positions = {value: label for label, value in EFFECT_DISPLAY_CHOICES.items()}
        for group, _ in effect_bars(self.settings, kind):
            for name, rule in self.settings[group]["rules"].items():
                details = [effect_bar_label(group, kind), positions.get(rule.get("display"), "Automatic")]
                glow = configured_glow_style(rule, rule.get("glow_enabled"))
                if glow != "Off":
                    details.append(glow)
                if rule.get("show_when_missing"):
                    details.append("Missing")
                if rule.get("weapon_set_dependency"):
                    details.append("Weapon set")
                if rule.get("expire_seconds"):
                    details.append(f"≤{rule['expire_seconds']:g}s")
                if rule.get("threshold_op"):
                    op_lbl = next((lbl for lbl, op in THRESHOLD_OP_LABELS.items() if op == rule["threshold_op"]),
                                  rule["threshold_op"])
                    unit_s = "%" if rule.get("threshold_unit") == "percent" else ""
                    details.append(f"{op_lbl}{rule.get('threshold_value', 0)}{unit_s}")
                if isinstance(rule.get("stack_bar"), dict):
                    details.append(f"Stack bar ({rule['stack_bar'].get('segments', 3)})")
                rows.append((name, group, " · ".join(details)))
        if not rows:
            self._label(parent, f"No configured {kind}.", self._app_theme().muted, 9).pack(anchor="w")
        for name, group, details in sorted(rows, key=lambda row: row[0].casefold()):
            self._configured_alert_row(
                parent, name, details, "Edit", lambda group=group, name=name: self._open_effect_rule(group, name),
                delete=lambda name=name: self._delete_effect_rules(kind, name),
            )

    def _delete_effect_rules(self, kind, name):
        for group, _ in effect_bars(self.settings, kind):
            removed = self.settings[group]["rules"].pop(name, None)
            if removed is not None and group in self._effect_ui:
                self._select_catalog_effect(group)
        self._refresh_configured_effects(kind)
        self._appearance_changed()

    def _build_effect_bar_controls(self, parent, group, kind, aliases, catalog_error, *, extra_parent=None):
        theme = self._app_theme()
        singular = kind[:-1]
        ui = self._effect_ui[group] = SimpleNamespace(kind=kind)
        is_debuff = kind == "debuffs"
        card_host = extra_parent if extra_parent is not None else parent
        self._check(parent, "Show this bar", f"{group}.enabled", nested=True)
        if group == kind:
            self._check(parent, f"Show unconfigured {kind}", f"{group}.show_unconfigured", nested=True)
        self._check(parent, "Show timer swipe", f"{group}.show_swipe", nested=True)
        if group in CUSTOM_EFFECT_BARS:
            mode_var = tk.StringVar(value=self.settings[group].get("display_mode", "Icons"))

            def change_display_mode():
                chosen = mode_var.get()
                if chosen not in EFFECT_DISPLAY_MODES:
                    return
                if chosen == "Bars" and self.settings[group].get("icons_per_row", 4) > 1:
                    self.settings[group]["icons_per_row"] = 1
                    sync_ipr = self._layout_controls.get(f"{group}.icons_per_row")
                    if callable(sync_ipr):
                        sync_ipr(1)
                _set_effect_geometry(self.settings, group, "display_mode", chosen)
                self._appearance_changed()
                self._refresh_preview()

            self._choice(parent, "Display mode", mode_var, EFFECT_DISPLAY_MODES, change_display_mode, width=12)
            self._slider(parent, "Progress bar width", f"{group}.bar_width", *EFFECT_BAR_WIDTH_RANGE, 5, " px")
            bar_color_row = self._field(parent, "Progress bar color")

            def pick_progress_color():
                cur = self.settings[group].get("bar_color") or DEFAULT_PROGRESS_BAR_COLORS[kind]
                picked = ask_themed_color(
                    self.root, initial_color=cur, title=f"{singular.title()} progress bar color",
                    theme=self._app_theme(), style_window=self._style_windows_title_bar,
                )
                if picked:
                    self.settings[group]["bar_color"] = picked.lower()
                    progress_color_btn.configure(bg=picked, activebackground=picked)
                    self._appearance_changed()
                    self._refresh_preview()

            cur_pcol = self.settings[group].get("bar_color") or DEFAULT_PROGRESS_BAR_COLORS[kind]
            progress_color_btn = RoundedColorSwatch(
                bar_color_row, cur_pcol, theme, command=pick_progress_color,
                width=36, height=22, outer_bg=bar_color_row.cget("bg"),
            )
            progress_color_btn.pack(side="right")
        for label, key, suffix in (("Maximum displayed", "slot_count", ""), ("Icons per row", "icons_per_row", ""),
                                   ("Icon size", "slot_size", " px"),
                                   ("Horizontal gap", "column_gap", " px"), ("Row gap", "row_gap", " px")):
            self._slider(parent, label, f"{group}.{key}", *DEBUFF_LAYOUT_RANGES[key], 1, suffix)
        self._button(parent, "Reset slot positions", lambda: self._reset_effect_positions(group),
                     compact=True).pack(anchor="w", pady=(8, 2))

        timer_card, _ = make_surface_card(card_host, theme, "Timer text", pady=(0, 8), inner_pady=8)
        self._build_timer_text_settings(timer_card, group, None)
        self._slider(timer_card, "Number box opacity", f"{group}.badge_opacity", *BADGE_OPACITY_RANGE, 1, "%")

        rules_card, _ = make_surface_card(card_host, theme, f"{singular.title()} rules", pady=(0, 8), inner_pady=8)
        r_bg = rules_card.cget("bg")
        ui.rules_heading = rules_card
        pack_names = starter_rule_pack_names(kind)
        if pack_names:
            pack_var = tk.StringVar(value=pack_names[0])
            self._label(rules_card, "Starter pack", theme.muted, 8, True, bg=r_bg).pack(anchor="w", pady=(2, 2))
            pack_row = tk.Frame(rules_card, bg=r_bg)
            pack_row.pack(fill="x", pady=(0, 6))

            def apply_starter_pack():
                chosen = pack_var.get()
                available = set(self._effect_catalog_icons.get(kind, ())) or None
                buff_cats = _read_buff_categories() if kind == "buffs" else None
                pack_rules = build_starter_pack_rules(kind, chosen, available_names=available, buff_categories=buff_cats)
                if not pack_rules:
                    return
                existing = self.settings[group]["rules"]
                added = 0
                for eff_name, eff_rule in pack_rules.items():
                    if eff_name not in existing:
                        existing[eff_name] = eff_rule
                        added += 1
                self.settings[group]["rules"] = normalize_debuff_rules(existing)
                self.settings[group]["enabled"] = True
                if (sync_enabled := self._layout_controls.get(f"{group}.enabled")) is not None:
                    sync_enabled(True)
                self._select_catalog_effect(group)
                self._refresh_configured_effects(kind)
                self._appearance_changed()
                self._refresh_preview()
                bar_lbl = effect_bar_label(group, kind)
                if added:
                    self.detection_note.config(
                        text=f"Applied '{chosen}' (+{added} rule{'s' if added != 1 else ''}) to {bar_lbl}."
                    )
                else:
                    self.detection_note.config(text=f"All rules from '{chosen}' are already on {bar_lbl}.")

            self._button(pack_row, "Apply", apply_starter_pack, compact=True).pack(side="right")
            pack_picker = RoundedDropdown(
                pack_row, pack_var, pack_names, theme,
                bg=theme.panel, outer_bg=r_bg, font_size=8, min_width=140, height=26,
            )
            pack_picker.pack(side="left", fill="x", expand=True, padx=(0, 6))
        if catalog_error is not None:
            self._label(rules_card, f"{singular.title()} catalog could not load: {catalog_error}", theme.red, 8,
                        bg=r_bg, wraplength=240, justify="left").pack(anchor="w")
        ui.aliases = aliases.copy()
        for name in self.settings[group]["rules"].keys() - ui.aliases.values():
            ui.aliases.setdefault(name, name)
        ui.display_choices = EFFECT_DISPLAY_CHOICES.copy()
        if group != kind:
            ui.display_choices.update({"Automatic": "auto", "Not on this bar": ""})
        if is_debuff:
            ui.metadata = sorted(
                ((name, debuff_categories(name), debuff_damage_types(name)) for name in ui.aliases),
                key=lambda entry: (DEBUFF_CATEGORIES.index(entry[1][0]), entry[0].casefold()),
            )
            categories = DEBUFF_CATEGORIES
        else:
            catalog_categories = _read_buff_categories()
            for name in catalog_categories:
                ui.aliases.setdefault(name, name)
            ui.metadata = [(name, catalog_categories.get(name, catalog_categories.get(ui.aliases[name], ())), ())
                           for name in sorted(ui.aliases, key=str.casefold)]
            categories = sorted({category for _, tags, _ in ui.metadata for category in tags}, key=str.casefold)
        ui.category = tk.StringVar(value="All categories")
        ui.damage = tk.StringVar(value="Any type")
        ui.search = tk.StringVar()
        ui.choice = tk.StringVar()
        ui.display = tk.StringVar()
        ui.glow = tk.StringVar(value="Off")
        self._choice(rules_card, "Category", ui.category, ("All categories", *categories),
                     lambda: self._filter_effect_catalog(group), width=18)
        if is_debuff:
            self._choice(rules_card, "Damage type", ui.damage, ("Any type", *DAMAGE_TYPES, "Unspecified"),
                         lambda: self._filter_effect_catalog(group), width=15)
        row = self._field(rules_card, "Search")
        RoundedEntry(row, theme, textvariable=ui.search, bg=theme.panel, outer_bg=row.cget("bg"), pady=3).pack(
            side="right", fill="x", expand=True)
        ui.picker = self._choice(rules_card, singular.title(), ui.choice, (),
                                 lambda: self._select_catalog_effect(group), width=18)
        ui.display_picker = self._choice(rules_card, "Overlay position", ui.display,
                                         tuple(ui.display_choices), lambda: self._set_effect_display(group), width=14)
        row = tk.Frame(rules_card, bg=r_bg)
        row.pack(fill="x", pady=(4, 4))
        self._label(row, "Glow while active", theme.text, 9, bg=r_bg).pack(side="left")
        ui.glow_color = self._button(row, "Color", lambda: self._choose_effect_glow(group), compact=True)
        ui.glow_color.pack(side="right")
        ui.glow_picker = RoundedDropdown(
            row, ui.glow, GLOW_STYLES, theme,
            command=lambda: self._save_effect_rule(group, glow_style=ui.glow.get()),
            bg=theme.panel, outer_bg=r_bg, font_size=8, min_width=64, height=26,
        )
        ui.glow_picker.pack(side="right", padx=(0, 5))

        ui.show_missing = tk.BooleanVar(value=False)
        ui.show_missing_chk = None
        if not is_debuff:
            ui.show_missing_chk = self._themed_checkbox(
                rules_card, "Show when missing (in combat)", ui.show_missing,
                lambda: self._save_effect_rule(group, show_when_missing=bool(ui.show_missing.get())),
            )
            ui.show_missing_chk.pack(fill="x", pady=(2, 2))

        ui.weapon_set = tk.BooleanVar(value=False)
        ui.weapon_set_chk = None
        if not is_debuff:
            ui.weapon_set_chk = self._themed_checkbox(
                rules_card, "Weapon Set Dependency", ui.weapon_set,
                lambda: self._save_effect_rule(
                    group, weapon_set_dependency=bool(ui.weapon_set.get()),
                ),
            )
            ui.weapon_set_chk.pack(fill="x", pady=(2, 2))

        ui.expire_var = tk.StringVar(value="0")
        exp_row = self._field(rules_card, "Flash when expiring ≤")
        self._label(exp_row, "s", theme.muted, 8, bg=r_bg).pack(side="right", padx=(4, 0))

        def commit_expire(_event=None):
            try:
                sec = round(max(0.0, min(EXPIRE_SECONDS_RANGE[1], float(ui.expire_var.get().strip() or 0))), 1)
            except ValueError:
                sec = 0.0
            ui.expire_var.set(f"{sec:g}" if sec else "0")
            self._save_effect_rule(group, expire_seconds=sec)

        ui.expire_spin = RoundedSpinbox(
            exp_row, theme, from_=0.0, to=EXPIRE_SECONDS_RANGE[1], increment=0.5, textvariable=ui.expire_var, width=5,
            command=commit_expire, bg=theme.panel, outer_bg=exp_row.cget("bg"),
        )
        ui.expire_spin.bind("<FocusOut>", commit_expire)
        ui.expire_spin.bind("<Return>", commit_expire)
        ui.expire_spin.pack(side="right")

        ui.thr_op = tk.StringVar(value="Off")
        ui.thr_val = tk.StringVar(value="0")
        ui.thr_unit = tk.StringVar(value="Auto")
        thr_row = tk.Frame(rules_card, bg=r_bg)
        thr_row.pack(fill="x", pady=(4, 4))
        self._label(thr_row, "Threshold", theme.text, 9, bg=r_bg).pack(side="left")

        def commit_threshold(_event=None):
            op = THRESHOLD_OP_LABELS.get(ui.thr_op.get(), "")
            try:
                val = max(0, min(999_999, int(ui.thr_val.get().strip() or 0)))
            except ValueError:
                val = 0
            unit = THRESHOLD_UNIT_LABELS.get(ui.thr_unit.get(), "auto")
            self._save_effect_rule(group, threshold_op=op, threshold_value=val, threshold_unit=unit)

        ui.thr_unit_picker = RoundedDropdown(
            thr_row, ui.thr_unit, tuple(THRESHOLD_UNIT_LABELS), theme,
            command=commit_threshold, bg=theme.panel, outer_bg=r_bg, font_size=8, min_width=56, height=26,
        )
        ui.thr_unit_picker.pack(side="right", padx=(3, 0))
        ui.thr_val_entry = RoundedEntry(
            thr_row, theme, textvariable=ui.thr_val, width=5, justify="center",
            bg=theme.panel, outer_bg=r_bg, padx=5, pady=3,
        )
        ui.thr_val_entry.pack(side="right", padx=(3, 0))
        ui.thr_val_entry.bind("<FocusOut>", commit_threshold)
        ui.thr_val_entry.bind("<Return>", commit_threshold)
        ui.thr_op_picker = RoundedDropdown(
            thr_row, ui.thr_op, tuple(THRESHOLD_OP_LABELS), theme,
            command=commit_threshold, bg=theme.panel, outer_bg=r_bg, font_size=8, min_width=46, height=26,
        )
        ui.thr_op_picker.pack(side="right", padx=(4, 0))

        ui.sb_enabled = tk.BooleanVar(value=False)
        ui.sb_segments = tk.StringVar(value=str(DEFAULT_STACK_BAR["segments"]))
        ui.sb_width = tk.StringVar(value=str(DEFAULT_STACK_BAR["width"]))
        ui.sb_height = tk.StringVar(value=str(DEFAULT_STACK_BAR["height"]))

        def commit_stack_bar(_event=None):
            if not ui.sb_enabled.get():
                self._save_effect_rule(group, stack_bar=None)
                return
            name_cur = ui.aliases.get(ui.choice.get())
            existing = (self.settings[group]["rules"].get(name_cur, {}).get("stack_bar") or {}) if name_cur else {}
            sb = dict(DEFAULT_STACK_BAR, **existing)
            for key_f, var_f, (lo, hi) in (
                ("segments", ui.sb_segments, STACK_BAR_SEGMENTS_RANGE),
                ("width", ui.sb_width, STACK_BAR_WIDTH_RANGE),
                ("height", ui.sb_height, STACK_BAR_HEIGHT_RANGE),
            ):
                try:
                    sb[key_f] = max(lo, min(hi, int(var_f.get().strip() or sb[key_f])))
                except ValueError:
                    pass
            self._save_effect_rule(group, stack_bar=sb)

        def pick_stack_bar_color():
            name_cur = ui.aliases.get(ui.choice.get())
            existing = (self.settings[group]["rules"].get(name_cur, {}).get("stack_bar") or {}) if name_cur else {}
            cur_col = existing.get("color", DEFAULT_STACK_BAR["color"])
            picked = ask_themed_color(
                self.root, initial_color=cur_col, title="Segmented stack bar color",
                theme=self._app_theme(), style_window=self._style_windows_title_bar,
            )
            if picked:
                sb = dict(DEFAULT_STACK_BAR, **existing, color=picked.lower())
                ui.sb_enabled.set(True)
                self._save_effect_rule(group, stack_bar=sb)

        ui.sb_chk = self._themed_checkbox(
            rules_card, "Segmented stack / charge bar", ui.sb_enabled, commit_stack_bar,
        )
        ui.sb_chk.pack(fill="x", pady=(4, 2))
        sb_row = tk.Frame(rules_card, bg=r_bg)
        sb_row.pack(fill="x", pady=(0, 4))
        self._label(sb_row, "Seg", theme.muted, 8, bg=r_bg).pack(side="left")
        field_font = ("Segoe UI", 8)
        ui.sb_seg_entry = RoundedEntry(
            sb_row, theme, textvariable=ui.sb_segments, width=3, justify="center",
            font=field_font, bg=theme.panel, outer_bg=r_bg, padx=4, pady=2,
        )
        ui.sb_seg_entry.pack(side="left", padx=(2, 6))
        self._label(sb_row, "W", theme.muted, 8, bg=r_bg).pack(side="left")
        ui.sb_w_entry = RoundedEntry(
            sb_row, theme, textvariable=ui.sb_width, width=4, justify="center",
            font=field_font, bg=theme.panel, outer_bg=r_bg, padx=4, pady=2,
        )
        ui.sb_w_entry.pack(side="left", padx=(2, 6))
        self._label(sb_row, "H", theme.muted, 8, bg=r_bg).pack(side="left")
        ui.sb_h_entry = RoundedEntry(
            sb_row, theme, textvariable=ui.sb_height, width=3, justify="center",
            font=field_font, bg=theme.panel, outer_bg=r_bg, padx=4, pady=2,
        )
        ui.sb_h_entry.pack(side="left", padx=(2, 6))
        for ent in (ui.sb_seg_entry, ui.sb_w_entry, ui.sb_h_entry):
            ent.bind("<FocusOut>", commit_stack_bar)
            ent.bind("<Return>", commit_stack_bar)
        ui.sb_color_btn = self._button(sb_row, "Color", pick_stack_bar_color, compact=True)
        ui.sb_color_btn.pack(side="right")

        ui.rule_note = self._label(rules_card, "", theme.muted, 8, bg=r_bg, wraplength=240, justify="left")
        ui.search.trace_add("write", lambda *_: self._filter_effect_catalog(group))
        self._filter_effect_catalog(group)

    def _open_effect_rule(self, group, name):
        kind = self.settings[group].get("kind", group)
        self._select_settings_tab(kind.title())
        if group not in self._effect_ui:
            self._effect_bar_selectors[kind](group, clear_selection=False)
        ui = self._effect_ui[group]
        names = [label for label, canonical in ui.aliases.items() if canonical == name]
        if not names:
            return
        available = [label for label in ui.picker.cget("values") if label in names]
        if not available:
            ui.category.set("All categories")
            ui.damage.set("Any type")
            ui.search.set("")
            available = names
        ui.choice.set(name if name in available else available[0])
        self._select_catalog_effect(group)
        self.root.update_idletasks()
        bounds = self.scroll_canvas.bbox("all")
        if bounds and bounds[3] > bounds[1]:
            offset = ui.rules_heading.winfo_rooty() - self.scroll_inner.winfo_rooty()
            self._scroll_settings_to(offset / (bounds[3] - bounds[1]))

    def _filter_effect_catalog(self, group):
        ui = self._effect_ui[group]
        category = ui.category.get()
        damage = ui.damage.get()
        search = ui.search.get().strip().casefold().replace("_", " ")
        names = tuple(name for name, categories, types in ui.metadata
                      if (category == "All categories" or category in categories)
                      and (damage == "Any type" or damage in types or (damage == "Unspecified" and not types))
                      and search in name.casefold())
        ui.picker.config(values=names, state="readonly" if names else "disabled")
        selected = ui.choice.get()
        exact_match = next((name for name in names if name.casefold() == search), None)
        if exact_match is not None:
            ui.choice.set(exact_match)
        elif selected not in names:
            ui.choice.set(names[0] if names else "")
        self._select_catalog_effect(group)

    def _select_catalog_effect(self, group):
        ui = self._effect_ui[group]
        selected = ui.choice.get()
        name = ui.aliases.get(selected)
        cfg = self.settings[group]
        rule = cfg["rules"].get(name, {})
        display = rule.get("display", "")
        inactive_slots = DEBUFF_SLOTS[cfg["slot_count"]:]
        ui.display.set(next((label for label, value in ui.display_choices.items() if value == display),
                            "Automatic"))
        ui.display_picker.config(state="readonly" if name else "disabled",
                                 values=tuple(label for label, slot in ui.display_choices.items()
                                              if slot not in inactive_slots))
        ui.glow_picker.config(state="readonly" if name else "disabled")
        ui.glow.set(configured_glow_style(rule, rule.get("glow_enabled")))
        color = rule.get("glow", EFFECT_GLOW_COLORS[ui.kind])
        r, g, b = self.root.winfo_rgb(color)
        ink = "#160e0e" if 299 * r + 587 * g + 114 * b > 36000000 else "#ffffff"
        ui.glow_color.config(text=color.upper(), bg=color, activebackground=color, fg=ink,
                                       activeforeground=ink, state="normal" if name else "disabled")
        for event in ("<Enter>", "<Leave>"):
            ui.glow_color.bind(event, lambda _event: ui.glow_color.config(bg=color))
        if ui.show_missing_chk is not None:
            ui.show_missing.set(bool(rule.get("show_when_missing", False)))
            ui.show_missing_chk.config(state="normal" if name else "disabled")
        if ui.weapon_set_chk is not None:
            ui.weapon_set.set(bool(name) and weapon_set_dependency_enabled(name, rule))
            ui.weapon_set_chk.config(state="normal" if name else "disabled")
        exp_val = rule.get("expire_seconds", 0)
        ui.expire_var.set(f"{exp_val:g}" if exp_val else "0")
        ui.expire_spin.config(state="normal" if name else "disabled")
        op_code = rule.get("threshold_op", "")
        ui.thr_op.set(next((lbl for lbl, code in THRESHOLD_OP_LABELS.items() if code == op_code), "Off"))
        ui.thr_val.set(str(rule.get("threshold_value", 0)) if op_code else "")
        unit_code = rule.get("threshold_unit", "auto")
        ui.thr_unit.set(next((lbl for lbl, code in THRESHOLD_UNIT_LABELS.items() if code == unit_code), "Auto"))
        ui.thr_op_picker.config(state="readonly" if name else "disabled")
        thr_active = bool(name and op_code)
        ui.thr_val_entry.config(state="normal" if thr_active else "disabled")
        ui.thr_unit_picker.config(state="readonly" if thr_active else "disabled")
        sb = rule.get("stack_bar") if isinstance(rule.get("stack_bar"), dict) else None
        ui.sb_enabled.set(sb is not None)
        ui.sb_chk.config(state="normal" if name else "disabled")
        ui.sb_segments.set(str((sb or DEFAULT_STACK_BAR)["segments"]))
        ui.sb_width.set(str((sb or DEFAULT_STACK_BAR)["width"]))
        ui.sb_height.set(str((sb or DEFAULT_STACK_BAR)["height"]))
        sb_on = bool(name and sb is not None)
        for ent in (ui.sb_seg_entry, ui.sb_w_entry, ui.sb_h_entry):
            ent.config(state="normal" if sb_on else "disabled")
        sb_col = (sb or DEFAULT_STACK_BAR)["color"]
        r_sb, g_sb, b_sb = self.root.winfo_rgb(sb_col)
        ink_sb = "#160e0e" if 299 * r_sb + 587 * g_sb + 114 * b_sb > 36000000 else "#ffffff"
        ui.sb_color_btn.config(
            text=sb_col.upper(), bg=sb_col, activebackground=sb_col, fg=ink_sb, activeforeground=ink_sb,
            state="normal" if name else "disabled",
        )
        for event in ("<Enter>", "<Leave>"):
            ui.sb_color_btn.bind(event, lambda _e, c=sb_col: ui.sb_color_btn.config(bg=c))
        aliases = sorted(alias for alias, canonical in ui.aliases.items()
                         if canonical == name and alias != selected)
        note = ""
        if aliases:
            note = "Shares this rule with " + ", ".join(aliases) + " because the HUD icons match."
        if display in inactive_slots:
            note = f"Slot {display} is outside the current display limit."
        if name and name not in self._effect_catalog_icons[ui.kind]:
            note = "Automatic tracking requires a HUD icon."
        if not name:
            note = f"No {ui.kind} match these filters." if ui.aliases else f"{ui.kind[:-1].title()} catalog unavailable."
        ui.rule_note.config(text=note)
        if note:
            ui.rule_note.pack(anchor="w")
        else:
            ui.rule_note.pack_forget()

    def _set_effect_display(self, group):
        ui = self._effect_ui[group]
        display = ui.display_choices.get(ui.display.get())
        if display is None:
            return
        self._save_effect_rule(group, display=display)
        slot = EFFECT_SLOT_KEYS[group].get(display)
        self._selected_effect_slots = (slot,) if slot else ()
        if slot:
            self._selected_skill_elements = ()
        self._refresh_preview()

    def _choose_effect_glow(self, group):
        ui = self._effect_ui[group]
        name = ui.aliases.get(ui.choice.get())
        rule = self.settings[group]["rules"].get(name, {})
        color = ask_themed_color(
            self.root,
            initial_color=rule.get("glow", EFFECT_GLOW_COLORS[ui.kind]),
            title=f"{ui.kind[:-1].title()} glow color",
            theme=self._app_theme(),
            style_window=self._style_windows_title_bar,
        )
        if color:
            style = configured_glow_style(rule, rule.get("glow_enabled"))
            self._save_effect_rule(group, glow=color, glow_style=DEFAULT_GLOW_STYLE if style == "Off" else style)

    def _save_effect_rule(self, group, **changes):
        ui = self._effect_ui[group]
        name = ui.aliases.get(ui.choice.get())
        if name is None:
            return
        rules = self.settings[group]["rules"]
        rule = rules.setdefault(name, {})
        display = changes.get("display")
        if display in DEBUFF_SLOTS and rule.get("display") != display:
            for other_name, other_rule in rules.items():
                if other_rule.get("display") == display:
                    old_slot = rule.get("display")
                    if old_slot in DEBUFF_SLOTS:
                        other_rule["display"] = old_slot
                        message = f"Moved {other_name} to slot {old_slot}."
                    else:
                        other_rule.pop("display")
                        message = f"{other_name} will now be placed automatically."
                    self.detection_note.config(text=message)
                    break
        if display == "" and group in CUSTOM_EFFECT_BARS:
            rules.pop(name, None)
        else:
            rule.update(changes)
        self.settings[group]["rules"] = normalize_debuff_rules(rules)
        self._select_catalog_effect(group)
        self._refresh_configured_effects(ui.kind)
        self._appearance_changed()

    def _reset_effect_positions(self, group):
        for key in ICON_SLOT_KEYS[group].values():
            self.settings["layout_anchors"].pop(key, None)
        self.settings[group]["positions"].clear()
        self._appearance_changed()
        self._cancel_preview_drag()

    def _build_timer_text_settings(self, parent, group, heading):
        if heading:
            self._section_label(parent, heading)
        self._check(parent, "Show timer", f"{group}.show_cd_text", nested=True)
        if group == "skills":
            self._check(parent, "Whole seconds only", "skills.cd_whole_seconds", nested=True)
        for label, field in (("Font size", "cd_text_size"), ("Horizontal offset", "cd_text_x"),
                             ("Vertical offset", "cd_text_y")):
            low, high = TIMER_TEXT_RANGES[field]
            self._slider(parent, label, f"{group}.{field}", low, high, 1, " px")

    def _build_skill_settings(self, parent):
        theme = self._app_theme()

        # 1. Skill display & layout quick card
        top_card, _ = make_surface_card(parent, theme, "Skill bar", pady=(0, 8), inner_pady=8)
        self._check(top_card, "Show skills", "skills.enabled", nested=True)
        self._check(top_card, "Separate skill icons", "skills.separate_slots", nested=True)
        self._slider(top_card, "Alpha", "overlay_alpha.skills", 0, 100, 1, "%")
        self._build_layout_specific_switch(top_card, "skills")

        # 2. Skill slot assignments promoted above the fold so users immediately see slots & Clear
        assign_card, assign_head = make_surface_card(parent, theme, "Skill slots", pady=(0, 8), inner_pady=8)
        self._label(assign_head, "Click slot to edit", theme.muted, 8, bg=theme.panel_2).pack(side="right")
        self._check(assign_card, "Auto-identify skills", "skills.auto_identify", nested=True)
        self._check(assign_card, "Show skill change alerts", "show_skill_change_alerts")
        self._check(assign_card, "Auto-switch matching layout", "auto_switch_layout")
        glow_colors = tk.Frame(assign_card, bg=theme.panel_2)
        glow_colors.pack(fill="x", pady=(2, 2))
        self._color_swatch(glow_colors, "early_glow", "Glow color", 0)
        detect_row = tk.Frame(assign_card, bg=theme.panel_2)
        detect_row.pack(fill="x", pady=(4, 6))
        self._button(detect_row, "Detect keybinds", self._detect_and_apply_keybinds, compact=True).pack(side="left")
        self._button(detect_row, "Show all slots", self._restore_all_skill_slots, compact=True).pack(side="right")

        self._skill_key_vars = {}
        self._skill_name_vars = {}
        self._skill_cd_vars = {}
        self._skill_size_vars = {}
        self._skill_dynamic_cd_vars = {}
        self._skill_key_labels = {}
        skill_slot_sizes = self.settings["skills"].get("slot_sizes") or {}
        for i, slot in enumerate(self.settings["skills"]["slots"]):
            sid = slot["id"]
            key_var = tk.StringVar(value=slot.get("key", ""))
            key_var.trace_add("write", lambda *_, idx=i, var=key_var: self._on_skill_key_changed(idx, var.get()))
            self._skill_key_vars[sid] = key_var

            name_var = tk.StringVar(value=slot.get("name", ""))
            name_var.trace_add("write", lambda *_, idx=i, var=name_var: self._on_skill_name_changed(idx, var.get()))
            self._skill_name_vars[sid] = name_var

            cooldown = slot.get("cooldown", 0.0)
            cd_var = tk.StringVar(value=str(cooldown) if cooldown else "")
            cd_var.trace_add("write", lambda *_, idx=i, var=cd_var: self._on_skill_cd_changed(idx, var.get()))
            self._skill_cd_vars[sid] = cd_var

            sz_val = skill_slot_sizes.get(sid)
            self._skill_size_vars[sid] = tk.StringVar(value=str(sz_val) if sz_val else "")

        self._skill_assignments_frame = tk.Frame(assign_card, bg=theme.panel_2)
        self._skill_assignments_frame.pack(fill="x")
        self._render_skill_assignment_rows()

        # 3. Geometry, Keybind & Cooldown text cards
        geom_card, _ = make_surface_card(parent, theme, "Slot geometry", pady=(0, 8), inner_pady=8)
        self._slider(geom_card, "Slot size", "skills.slot_size", *SKILL_SLOT_SIZE_RANGE, 1, " px")
        self._slider(geom_card, "Slot gap", "skills.gap", 1, 16, 1, " px")
        self._button(geom_card, "Reset skill positions", self._reset_skill_positions,
                     compact=True).pack(anchor="w", pady=(6, 2))

        kb_card, _ = make_surface_card(parent, theme, "Keybind text", pady=(0, 8), inner_pady=8)
        self._check(kb_card, "Show keybinds", "skills.show_key_text", nested=True)
        key_anchor_var = tk.StringVar(value=self.settings["skills"].get("key_text_anchor", "Bottom"))

        def change_key_anchor():
            chosen = key_anchor_var.get()
            if chosen in KEY_TEXT_ANCHORS:
                self.settings["skills"]["key_text_anchor"] = chosen
                self._appearance_changed()
                self._refresh_preview()

        self._choice(kb_card, "Position", key_anchor_var, KEY_TEXT_ANCHORS, change_key_anchor, width=14)
        self._layout_controls["skills.key_text_anchor"] = key_anchor_var.set
        for label, field in (("Font size", "key_text_size"), ("Horizontal offset", "key_text_x"),
                             ("Vertical offset", "key_text_y")):
            low, high = KEY_TEXT_RANGES[field]
            self._slider(kb_card, label, f"skills.{field}", low, high, 1, " px")

        cd_card, _ = make_surface_card(parent, theme, "Cooldown text", pady=(0, 8), inner_pady=8)
        self._check(cd_card, "Show timer", "skills.show_cd_text", nested=True)
        self._check(cd_card, "Whole seconds only", "skills.cd_whole_seconds", nested=True)
        for label, field in (("Font size", "cd_text_size"), ("Horizontal offset", "cd_text_x"),
                             ("Vertical offset", "cd_text_y")):
            low, high = TIMER_TEXT_RANGES[field]
            self._slider(cd_card, label, f"skills.{field}", low, high, 1, " px")

        cnt_card, _ = make_surface_card(parent, theme, "Ammo & counter", pady=(0, 8), inner_pady=8)
        cnt_pos_var = tk.StringVar(value=self.settings["skills"].get("counter_position", "Top-Left"))

        def change_counter_pos():
            chosen = cnt_pos_var.get()
            if chosen in COUNTER_POSITIONS:
                self.settings["skills"]["counter_position"] = chosen
                self._appearance_changed()
                self._refresh_preview()

        self._choice(cnt_card, "Position", cnt_pos_var, COUNTER_POSITIONS, change_counter_pos, width=14)
        self._layout_controls["skills.counter_position"] = cnt_pos_var.set
        for label, field in (("Horizontal offset", "counter_x"), ("Vertical offset", "counter_y")):
            low, high = COUNTER_OFFSET_RANGES[field]
            self._slider(cnt_card, label, f"skills.{field}", low, high, 1, " px")

        ex_card, _ = make_surface_card(parent, theme, "Exerted attack counter", pady=(0, 8), inner_pady=8)
        self._exerted_card = ex_card
        self._exerted_counters_frame = tk.Frame(ex_card, bg=theme.panel_2)
        self._exerted_counters_frame.pack(fill="x", pady=(2, 2))
        self._exerted_counter_widgets = {}
        self._rendered_warcry_keys = ()

        fuel_card, _ = make_surface_card(parent, theme, "Fuel gauge", pady=(0, 8), inner_pady=8)
        self._fuel_card = fuel_card
        self._fuel_counters_frame = tk.Frame(fuel_card, bg=theme.panel_2)
        self._fuel_counters_frame.pack(fill="x", pady=(2, 2))
        self._fuel_counter_widgets = {}
        self._rendered_fuel_keys = ()
        self._render_exerted_counter_controls()
        self._render_fuel_counter_controls()

    def _render_skill_assignment_rows(self):
        frame = getattr(self, "_skill_assignments_frame", None)
        if frame is None or not frame.winfo_exists():
            return
        theme = self._app_theme()
        for child in frame.winfo_children():
            child.destroy()
        self._skill_key_labels.clear()
        if not hasattr(self, "_skill_dynamic_cd_vars"):
            self._skill_dynamic_cd_vars = {}
        self._skill_dynamic_cd_vars.clear()
        if not hasattr(self, "_skill_glory_vars"):
            self._skill_glory_vars = {}
        self._skill_glory_vars.clear()
        if not hasattr(self, "_expanded_cd_slots"):
            self._expanded_cd_slots = set()
        if not hasattr(self, "_skill_stage_cd_vars"):
            self._skill_stage_cd_vars = {}
        self._skill_stage_cd_vars.clear()

        for slot in self.settings["skills"]["slots"]:
            sid = slot["id"]
            profile = skill_profile(slot.get("name", ""))
            tracks_glory = slot_tracks_glory(slot)
            has_stages = len(profile.stages) >= 2 and not tracks_glory
            show_cd = (slot_shows_cd_controls(slot) or sid in self._expanded_cd_slots) and not tracks_glory

            card = RoundedFrame(
                frame, bg=theme.panel, border=theme.line, outer_bg=frame.cget("bg"),
                radius=7, padx=6, pady=6,
            )
            card.pack(fill="x", pady=(0, 5))
            card.columnconfigure(1, weight=1)
            key_entry = RoundedEntry(
                card, theme, textvariable=self._skill_key_vars[sid], width=4, justify="center",
                fg=theme.accent_hi, insertbackground=theme.accent_hi,
                bg=theme.panel_2, outer_bg=theme.panel,
                font=("Segoe UI", 8, "bold"), radius=6, padx=4, pady=3,
            )
            key_entry.grid(row=0, column=0, sticky="ns")
            self._skill_key_labels[sid] = key_entry

            name_var = self._skill_name_vars[sid]
            picker = RoundedCombobox(
                card, name_var, self.skill_catalog.suggestions(name_var.get()), theme,
                width=12, bg=theme.panel_2, outer_bg=theme.panel, font_size=8, height=26,
            )
            picker.configure(postcommand=lambda combo=picker, var=name_var: combo.configure(
                values=self.skill_catalog.suggestions(var.get())
            ))
            picker.grid(row=0, column=1, sticky="ew", padx=5)

            visible = tk.BooleanVar(card, value=slot.get("enabled", True))
            vis_wrap = tk.Frame(card, bg=theme.panel)
            vis_wrap.grid(row=0, column=2, sticky="e")
            TogglePill(
                vis_wrap, visible, theme,
                command=lambda slot_id=sid, var=visible: self._set_skill_slot_enabled(slot_id, var.get()),
                bg=theme.panel, width=28, height=16,
            ).pack(side="right")

            options = tk.Frame(card, bg=theme.panel)
            options.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(5, 0))
            options.columnconfigure(0, weight=1)
            cooldown = tk.Frame(options, bg=theme.panel)
            cooldown.grid(row=0, column=0, sticky="w")
            if show_cd and not has_stages:
                self._label(cooldown, "CD", theme.muted, 8).pack(side="left", padx=(0, 3))
                cd_entry = RoundedEntry(
                    cooldown, theme, textvariable=self._skill_cd_vars[sid], width=3, justify="center",
                    bg=theme.panel_2, outer_bg=theme.panel, font=("Segoe UI", 8), radius=6, padx=4, pady=2,
                )
                cd_entry.pack(side="left")
                if not profile.has_native_cd:
                    cd_entry.bind("<FocusOut>", lambda _e, s=slot: self._maybe_collapse_cd_slot(s))
            elif not tracks_glory and not has_stages:
                RoundedButton(
                    cooldown, "+ CD", lambda s=sid: self._expand_cd_slot(s), theme,
                    compact=True, radius=5, font_size=7, padx=6, pady=1, fixed_height=20,
                    outer_bg=theme.panel,
                ).pack(side="left")
            self._label(cooldown, "Size", theme.muted, 8).pack(side="left", padx=(6 if cooldown.winfo_children() else 0, 3))
            size_entry = RoundedEntry(
                cooldown, theme, textvariable=self._skill_size_vars[sid], width=3, justify="center",
                bg=theme.panel_2, outer_bg=theme.panel, font=("Segoe UI", 8), radius=6, padx=4, pady=2,
            )
            size_entry.pack(side="left")
            size_entry.bind("<Return>", lambda e, s=sid: self._commit_skill_slot_size(s, e))
            size_entry.bind("<FocusOut>", lambda e, s=sid: self._commit_skill_slot_size(s, e))

            glow = tk.Frame(options, bg=theme.panel)
            glow.grid(row=0, column=1, sticky="e")
            self._label(glow, "Glow", theme.muted, 8).pack(side="left", padx=(0, 3))
            glow_var = tk.StringVar(card, value=self._skill_glow_style(slot))
            glow_picker = RoundedDropdown(
                glow, glow_var, GLOW_STYLES, theme,
                command=lambda skill=slot, var=glow_var: self._set_skill_glow_style(skill, var.get()),
                bg=theme.panel_2, outer_bg=theme.panel, font_size=8, min_width=64, height=24,
            )
            glow_picker.pack(side="left")

            next_row = 2
            if has_stages:
                stage_row = tk.Frame(card, bg=theme.panel)
                stage_row.grid(row=next_row, column=0, columnspan=3, sticky="ew", pady=(5, 0))
                next_row += 1
                resolved_cds = slot_stage_cooldowns(slot)
                self._skill_stage_cd_vars[sid] = {}
                for st_idx, stage in enumerate(profile.stages):
                    st_val = resolved_cds.get(stage.id, stage.default_cd)
                    st_var = tk.StringVar(card, value=str(st_val) if st_val else "")
                    self._skill_stage_cd_vars[sid][stage.id] = st_var
                    self._label(stage_row, f"{stage.label} CD", theme.muted, 8).pack(
                        side="left", padx=(0 if st_idx == 0 else 8, 3),
                    )
                    st_entry = RoundedEntry(
                        stage_row, theme, textvariable=st_var, width=4, justify="center",
                        bg=theme.panel_2, outer_bg=theme.panel, font=("Segoe UI", 8), radius=6, padx=4, pady=2,
                    )
                    st_entry.pack(side="left")
                    st_entry.bind("<Return>", lambda _e, sk=slot, st_id=stage.id, v=st_var: self._commit_stage_cd(sk, st_id, v.get()))
                    st_entry.bind("<FocusOut>", lambda _e, sk=slot, st_id=stage.id, v=st_var: self._commit_stage_cd(sk, st_id, v.get()))

            extras = tk.Frame(card, bg=theme.panel)
            extras.grid(row=next_row, column=0, columnspan=3, sticky="ew", pady=(5, 0))
            next_row += 1
            glory_var = tk.BooleanVar(card, value=tracks_glory)
            self._skill_glory_vars[sid] = glory_var
            TogglePill(
                extras, glory_var, theme,
                command=lambda skill=slot, var=glory_var: self._set_skill_glory(skill, var.get()),
                bg=theme.panel, width=26, height=15,
            ).pack(side="left", padx=(0, 4))
            tk.Label(extras, text="Glory", bg=theme.panel, fg=theme.text, font=("Segoe UI", 8), padx=0, bd=0).pack(side="left")

            if show_cd:
                dynamic = tk.BooleanVar(card, value=slot.get("dynamic_cd", False))
                self._skill_dynamic_cd_vars[sid] = dynamic
                dyn_wrap = tk.Frame(extras, bg=theme.panel)
                dyn_wrap.pack(side="left", padx=(12, 0))
                TogglePill(
                    dyn_wrap, dynamic, theme,
                    command=lambda skill=slot, var=dynamic: self._set_skill_dynamic_cd(skill, var.get()),
                    bg=theme.panel, width=26, height=15,
                ).pack(side="left", padx=(0, 4))
                tk.Label(dyn_wrap, text="Dynamic CD", bg=theme.panel, fg=theme.text, font=("Segoe UI", 8), padx=0, bd=0).pack(side="left")

            show_counter_picker = (
                profile.is_ammo or profile.max_uses > 1
                or (profile.group in ("gauge", "stored_pool", "invocation") and not profile.is_fuel)
                or bool(slot.get("counter_pos"))
            )
            if show_counter_picker:
                if show_cd:
                    cnt_host = tk.Frame(card, bg=theme.panel)
                    cnt_host.grid(row=next_row, column=0, columnspan=3, sticky="ew", pady=(5, 0))
                    cnt_wrap = tk.Frame(cnt_host, bg=theme.panel)
                    cnt_wrap.pack(side="left")
                else:
                    cnt_wrap = tk.Frame(extras, bg=theme.panel)
                    cnt_wrap.pack(side="right")
                self._label(cnt_wrap, "Counter", theme.muted, 8).pack(side="left", padx=(0, 3))
                cnt_var = tk.StringVar(card, value=slot.get("counter_pos") or "Default")
                RoundedDropdown(
                    cnt_wrap, cnt_var, SLOT_COUNTER_POSITIONS, theme,
                    command=lambda skill=slot, var=cnt_var: self._set_skill_counter_pos(skill, var.get()),
                    bg=theme.panel_2, outer_bg=theme.panel, font_size=8, min_width=76, height=22,
                ).pack(side="left")

    def _render_exerted_counter_controls(self):
        frame = getattr(self, "_exerted_counters_frame", None)
        if frame is None or not frame.winfo_exists():
            return
        theme = self._app_theme()
        for child in frame.winfo_children():
            child.destroy()
        self._exerted_counter_widgets = {}
        warcry_skills = active_warcry_skills(self.settings)
        self._rendered_warcry_keys = tuple(warcry_skills)
        card_host = getattr(self, "_exerted_card", None)
        if not warcry_skills:
            if card_host is not None and card_host.winfo_exists():
                card_host.pack_forget()
            if hasattr(self, "_sync_settings_sb"):
                self._sync_settings_sb()
            return
        if card_host is not None and card_host.winfo_exists() and not card_host.winfo_manager():
            fuel_host = getattr(self, "_fuel_card", None)
            if fuel_host is not None and fuel_host.winfo_exists() and fuel_host.winfo_manager():
                card_host.pack(fill="x", pady=(0, 8), before=fuel_host)
            else:
                card_host.pack(fill="x", pady=(0, 8))

        def update_counter(skill_key, **changes):
            counters = self.settings["skills"].setdefault("exerted_counters", {})
            merged = {**exerted_counter_config(self.settings, skill_key), **changes}
            counters[skill_key] = clean_exerted_counter(merged)
            # Appearance-only update: never bump _layout_version or reset live cooldown trackers.
            self._appearance_changed()
            if hasattr(self, "preview"):
                self._refresh_preview()

        bar_configs = exerted_bar_configs(self.settings)
        for skill_key, display_name in warcry_skills:
            cfg = exerted_counter_config(self.settings, skill_key)
            card = RoundedFrame(
                frame, bg=theme.panel_2, border=theme.line, outer_bg=frame.cget("bg"),
                radius=7, padx=8, pady=7,
            )
            card.pack(fill="x", pady=(0, 6))

            header = tk.Frame(card, bg=theme.panel_2)
            header.pack(fill="x", pady=(0, 4))
            self._label(header, display_name, theme.accent_hi, 9, True, bg=theme.panel_2).pack(side="left")
            mode_label = self._label(
                header, cfg["mode"], theme.accent if cfg["mode"] != "Off" else theme.muted, 8, True, bg=theme.panel_2
            )
            mode_label.pack(side="right")

            def card_field(title, parent_card=card):
                row = tk.Frame(parent_card, bg=theme.panel_2)
                row.pack(fill="x", pady=2)
                self._label(row, title, theme.text, 8, bg=theme.panel_2).pack(side="left", padx=(0, 6))
                return row

            mode_var = tk.StringVar(value=cfg["mode"])

            def on_mode_change(_event=None, sk=skill_key, var=mode_var):
                chosen = var.get()
                if chosen in EXERTED_DISPLAY_MODES:
                    update_counter(sk, mode=chosen)
                    self._render_exerted_counter_controls()

            mode_row = card_field("Display")
            mode_combo = RoundedDropdown(
                mode_row, mode_var, EXERTED_DISPLAY_MODES, theme,
                command=on_mode_change, bg=theme.panel, outer_bg=mode_row.cget("bg"),
                font_size=8, min_width=102, height=26,
            )
            mode_combo.pack(side="right")
            mode_combo.bind("<<ComboboxSelected>>", on_mode_change)

            widgets = {"card": card, "mode_var": mode_var, "mode_combo": mode_combo}
            if cfg["mode"] == "Bar":
                seg_var = tk.StringVar(value=str(cfg["segments"]))
                h_var = tk.StringVar(value=str(cfg["height"]))
                w_var = tk.StringVar(value=str(cfg["width"]))

                def commit_int(field, var, bounds, sk=skill_key):
                    low, high = bounds
                    try:
                        value = max(low, min(high, int(var.get().strip())))
                    except ValueError:
                        value = exerted_counter_config(self.settings, sk)[field]
                    else:
                        if value != exerted_counter_config(self.settings, sk)[field]:
                            update_counter(sk, **{field: value})
                    var.set(str(value))

                seg_spin = self._spinbox(
                    card_field("Divisions"), seg_var, *EXERTED_SEGMENTS_RANGE, 1,
                    command=lambda s=skill_key, v=seg_var: commit_int("segments", v, EXERTED_SEGMENTS_RANGE, s),
                )
                seg_spin.bind("<Return>", lambda _e, s=skill_key, v=seg_var: commit_int("segments", v, EXERTED_SEGMENTS_RANGE, s))
                seg_spin.bind("<FocusOut>", lambda _e, s=skill_key, v=seg_var: commit_int("segments", v, EXERTED_SEGMENTS_RANGE, s))

                h_spin = self._spinbox(
                    card_field("Height (px)"), h_var, *EXERTED_HEIGHT_RANGE, 1,
                    command=lambda s=skill_key, v=h_var: commit_int("height", v, EXERTED_HEIGHT_RANGE, s),
                )
                h_spin.bind("<Return>", lambda _e, s=skill_key, v=h_var: commit_int("height", v, EXERTED_HEIGHT_RANGE, s))
                h_spin.bind("<FocusOut>", lambda _e, s=skill_key, v=h_var: commit_int("height", v, EXERTED_HEIGHT_RANGE, s))

                w_spin = self._spinbox(
                    card_field("Width (px, 0 = auto)"), w_var, *EXERTED_WIDTH_RANGE, 5,
                    command=lambda s=skill_key, v=w_var: commit_int("width", v, EXERTED_WIDTH_RANGE, s),
                )
                w_spin.bind("<Return>", lambda _e, s=skill_key, v=w_var: commit_int("width", v, EXERTED_WIDTH_RANGE, s))
                w_spin.bind("<FocusOut>", lambda _e, s=skill_key, v=w_var: commit_int("width", v, EXERTED_WIDTH_RANGE, s))

                color_row = card_field("Fill color")
                color = bar_configs[skill_key]["color"]
                r, g, b = self.root.winfo_rgb(color)
                ink = "#160e0e" if (299 * r + 587 * g + 114 * b) > 36000000 else "#ffffff"

                def pick_exerted_color(sk=skill_key, title_name=display_name, current=color):
                    picked = ask_themed_color(
                        self.root,
                        initial_color=current,
                        title=f"Choose {title_name} bar color",
                        theme=self._app_theme(),
                        style_window=self._style_windows_title_bar,
                    )
                    if picked:
                        update_counter(sk, color=picked)
                        self._render_exerted_counter_controls()

                color_btn = RoundedColorSwatch(
                    color_row, color, theme, command=pick_exerted_color,
                    text=color.upper(), fg=ink, width=68, height=22,
                    outer_bg=color_row.cget("bg"),
                )
                color_btn.pack(side="right")
                widgets.update({
                    "segments_var": seg_var, "segments_spin": seg_spin,
                    "height_var": h_var, "height_spin": h_spin,
                    "width_var": w_var, "width_spin": w_spin,
                    "color_btn": color_btn,
                })
            self._exerted_counter_widgets[skill_key] = widgets
        if hasattr(self, "_sync_settings_sb"):
            self._sync_settings_sb()

    def _render_fuel_counter_controls(self):
        frame = getattr(self, "_fuel_counters_frame", None)
        if frame is None or not frame.winfo_exists():
            return
        theme = self._app_theme()
        for child in frame.winfo_children():
            child.destroy()
        self._fuel_counter_widgets = {}
        fuel_skills = active_fuel_skills(self.settings)
        self._rendered_fuel_keys = tuple(fuel_skills)
        card_host = getattr(self, "_fuel_card", None)
        if not fuel_skills:
            if card_host is not None and card_host.winfo_exists():
                card_host.pack_forget()
            if hasattr(self, "_sync_settings_sb"):
                self._sync_settings_sb()
            return
        if card_host is not None and card_host.winfo_exists() and not card_host.winfo_manager():
            card_host.pack(fill="x", pady=(0, 8))

        def update_fuel(skill_key, **changes):
            counters = self.settings["skills"].setdefault("fuel_counters", {})
            merged = {**fuel_counter_config(self.settings, skill_key), **changes}
            counters[skill_key] = clean_fuel_counter(merged)
            self._appearance_changed()
            if hasattr(self, "preview"):
                self._refresh_preview()

        bar_configs = fuel_bar_configs(self.settings)
        for skill_key, display_name in fuel_skills:
            cfg = fuel_counter_config(self.settings, skill_key)
            card = RoundedFrame(
                frame, bg=theme.panel_2, border=theme.line, outer_bg=frame.cget("bg"),
                radius=7, padx=8, pady=7,
            )
            card.pack(fill="x", pady=(0, 6))

            header = tk.Frame(card, bg=theme.panel_2)
            header.pack(fill="x", pady=(0, 4))
            self._label(header, display_name, theme.accent_hi, 9, True, bg=theme.panel_2).pack(side="left")
            self._label(header, cfg["mode"], theme.accent, 8, True, bg=theme.panel_2).pack(side="right")

            def card_field(title, parent_card=card):
                row = tk.Frame(parent_card, bg=theme.panel_2)
                row.pack(fill="x", pady=2)
                self._label(row, title, theme.text, 8, bg=theme.panel_2).pack(side="left", padx=(0, 6))
                return row

            mode_var = tk.StringVar(value=cfg["mode"])

            def on_mode_change(_event=None, sk=skill_key, var=mode_var):
                chosen = var.get()
                if chosen in FUEL_DISPLAY_MODES:
                    update_fuel(sk, mode=chosen)
                    self._render_fuel_counter_controls()

            mode_row = card_field("Display")
            mode_combo = RoundedDropdown(
                mode_row, mode_var, FUEL_DISPLAY_MODES, theme,
                command=on_mode_change, bg=theme.panel, outer_bg=mode_row.cget("bg"),
                font_size=8, min_width=102, height=26,
            )
            mode_combo.pack(side="right")
            mode_combo.bind("<<ComboboxSelected>>", on_mode_change)

            widgets = {"card": card, "mode_var": mode_var, "mode_combo": mode_combo}
            if cfg["mode"] in ("Bar", "Both"):
                h_var = tk.StringVar(value=str(cfg["height"]))
                w_var = tk.StringVar(value=str(cfg["width"]))
                text_var = tk.BooleanVar(value=bool(cfg.get("show_text", True)))

                def commit_int(field, var, bounds, sk=skill_key):
                    low, high = bounds
                    try:
                        value = max(low, min(high, int(var.get().strip())))
                    except ValueError:
                        value = fuel_counter_config(self.settings, sk)[field]
                    else:
                        if value != fuel_counter_config(self.settings, sk)[field]:
                            update_fuel(sk, **{field: value})
                    var.set(str(value))

                h_spin = self._spinbox(
                    card_field("Height (px)"), h_var, *FUEL_HEIGHT_RANGE, 1,
                    command=lambda s=skill_key, v=h_var: commit_int("height", v, FUEL_HEIGHT_RANGE, s),
                )
                h_spin.bind("<Return>", lambda _e, s=skill_key, v=h_var: commit_int("height", v, FUEL_HEIGHT_RANGE, s))
                h_spin.bind("<FocusOut>", lambda _e, s=skill_key, v=h_var: commit_int("height", v, FUEL_HEIGHT_RANGE, s))

                w_spin = self._spinbox(
                    card_field("Width (px, 0 = auto)"), w_var, *FUEL_WIDTH_RANGE, 5,
                    command=lambda s=skill_key, v=w_var: commit_int("width", v, FUEL_WIDTH_RANGE, s),
                )
                w_spin.bind("<Return>", lambda _e, s=skill_key, v=w_var: commit_int("width", v, FUEL_WIDTH_RANGE, s))
                w_spin.bind("<FocusOut>", lambda _e, s=skill_key, v=w_var: commit_int("width", v, FUEL_WIDTH_RANGE, s))

                text_row = card_field("Show percentage")
                TogglePill(
                    text_row, text_var, theme,
                    command=lambda s=skill_key, v=text_var: update_fuel(s, show_text=bool(v.get())),
                    bg=theme.panel_2, width=28, height=16,
                ).pack(side="right")

                color_row = card_field("Fill color")
                color = bar_configs.get(skill_key, cfg).get("color", DEFAULT_FUEL_COLOR)
                r, g, b = self.root.winfo_rgb(color)
                ink = "#160e0e" if (299 * r + 587 * g + 114 * b) > 36000000 else "#ffffff"

                def pick_fuel_color(sk=skill_key, title_name=display_name, current=color):
                    picked = ask_themed_color(
                        self.root,
                        initial_color=current,
                        title=f"Choose {title_name} fuel bar color",
                        theme=self._app_theme(),
                        style_window=self._style_windows_title_bar,
                    )
                    if picked:
                        update_fuel(sk, color=picked)
                        self._render_fuel_counter_controls()

                color_btn = RoundedColorSwatch(
                    color_row, color, theme, command=pick_fuel_color,
                    text=color.upper(), fg=ink, width=68, height=22,
                    outer_bg=color_row.cget("bg"),
                )
                color_btn.pack(side="right")
                widgets.update({
                    "height_var": h_var, "height_spin": h_spin,
                    "width_var": w_var, "width_spin": w_spin,
                    "show_text_var": text_var, "color_btn": color_btn,
                })
            self._fuel_counter_widgets[skill_key] = widgets
        if hasattr(self, "_sync_settings_sb"):
            self._sync_settings_sb()

    def _reset_skill_positions(self):
        anchors = self.settings["layout_anchors"]
        for key in tuple(anchors):
            if key.startswith(("row:", "skill:", "exerted:", "fuel:")):
                anchors.pop(key, None)
        self._selected_skill_elements = ()
        self._appearance_changed()
        self._cancel_preview_drag()

    def _set_skill_slot_enabled(self, slot_id, enabled):
        for slot in self.settings["skills"]["slots"]:
            if slot["id"] == slot_id:
                slot["enabled"] = bool(enabled)
                break
        if not enabled:
            self._selected_skill_elements = tuple(key for key in self._selected_skill_elements if key != f"skill:{slot_id}")
        self._render_exerted_counter_controls()
        self._render_fuel_counter_controls()
        self._settings_changed()
        self._refresh_preview()

    def _restore_all_skill_slots(self):
        for slot in self.settings["skills"]["slots"]:
            slot["enabled"] = True
        self._render_skill_assignment_rows()
        self._render_exerted_counter_controls()
        self._render_fuel_counter_controls()
        self._settings_changed()
        self._refresh_preview()

    def _on_skill_key_changed(self, idx, key_text):
        if getattr(self, "_syncing_skill_controls", False):
            return
        slots = self.settings["skills"]["slots"]
        if idx >= len(slots):
            return
        cleaned = " ".join(key_text.split())[:10]
        if slots[idx].get("key", "") == cleaned:
            return
        slots[idx]["key"] = cleaned
        slots[idx]["key_custom"] = True
        self._ui_dirty_counter += 1
        self._layout_version += 1
        self._schedule_save()
        if hasattr(self, "preview"):
            self._refresh_preview()

    def _apply_detected_keybinds(self, detected, *, force=False):
        if not detected:
            return 0
        updated = 0
        self._syncing_skill_controls = True
        try:
            key_vars = getattr(self, "_skill_key_vars", {})
            for slot in self.settings["skills"]["slots"]:
                detect_id = slot.get("detect_id") or slot.get("key", "")
                if detect_id not in detected:
                    continue
                if not force and slot.get("key_custom"):
                    continue
                new_key = detected[detect_id]
                if force:
                    slot.pop("key_custom", None)
                if slot.get("key", "") != new_key:
                    slot["key"] = new_key
                    updated += 1
                if slot["id"] in key_vars and key_vars[slot["id"]].get() != new_key:
                    key_vars[slot["id"]].set(new_key)
        finally:
            self._syncing_skill_controls = False
        if updated or force:
            self._render_skill_assignment_rows()
            self._ui_dirty_counter += 1
            self._layout_version += 1
            self._schedule_save()
            if hasattr(self, "preview"):
                self._refresh_preview()
        return updated

    def _detect_and_apply_keybinds(self):
        detected = detect_skill_keybinds()
        if not detected:
            if hasattr(self, "detection_note"):
                self.detection_note.config(text="Couldn’t find saved skill keys. Start the overlay to read them from the game.")
            return
        updated = self._apply_detected_keybinds(detected, force=True)
        if hasattr(self, "detection_note"):
            self.detection_note.config(
                text=(f"Found {len(detected)} skill keys. Updated {updated}." if updated
                      else f"All {len(detected)} skill keys already match.")
            )

    def _set_skill_glow_style(self, slot, style):
        slot["glow_style"] = style
        slot["show_early_glow"] = style != "Off"
        self._sample_glow_slot_id = slot["id"] if style != "Off" else None
        self._sample_glow_start = time.monotonic()
        self._appearance_changed()
        self._refresh_preview()

    def _on_skill_name_changed(self, idx, name):
        slots = self.settings["skills"]["slots"]
        if idx >= len(slots):
            return
        slot = slots[idx]
        old_key = _skill_name_key(slot.get("name", ""))
        new_key = _skill_name_key(name)
        path = self.skill_catalog.icon_path(name)
        slot["name"] = name
        slot["icon"] = os.path.basename(path) if path else ""
        known_skill = (not name.strip()) or (new_key in self.skill_catalog.names)
        if known_skill and new_key != old_key and not getattr(self, "_syncing_skill_controls", False):
            apply_skill_profile_defaults(slot, name)
            getattr(self, "_expanded_cd_slots", set()).discard(slot["id"])
            cd_var = getattr(self, "_skill_cd_vars", {}).get(slot["id"])
            if cd_var is not None:
                prev_sync = getattr(self, "_syncing_skill_controls", False)
                self._syncing_skill_controls = True
                try:
                    cd_val = float(slot.get("cooldown", 0.0) or 0.0)
                    cd_var.set(str(cd_val) if cd_val else "")
                finally:
                    self._syncing_skill_controls = prev_sync
            self._render_skill_assignment_rows()
        if tuple(active_warcry_skills(self.settings)) != getattr(self, "_rendered_warcry_keys", ()):
            self._render_exerted_counter_controls()
        if tuple(active_fuel_skills(self.settings)) != getattr(self, "_rendered_fuel_keys", ()):
            self._render_fuel_counter_controls()
        self._ui_dirty_counter += 1
        self._layout_version += 1
        self._schedule_save()
        if hasattr(self, "preview"):
            self._refresh_preview()
        if self._settings_page == "Sounds":
            self._refresh_sound_settings()

    def _apply_detected_skills(self, matches, *, only_unassigned=False, clear_empty=False):
        if not self.settings["skills"]["auto_identify"]:
            return False
        applied = False
        changed_with_cd = []
        cleared_ids = []
        for idx, slot in enumerate(self.settings["skills"]["slots"]):
            if not slot.get("enabled", True):
                continue
            old_name = slot.get("name", "").strip()
            if only_unassigned and old_name:
                continue
            key = slot.get("detect_id") or slot["key"]
            if key not in matches:
                continue
            name = matches[key]
            if not name:
                if not clear_empty or not old_name:
                    continue
                applied = True
                cleared_ids.append(slot["id"])
            elif _skill_name_key(name) == _skill_name_key(slot["name"]):
                continue
            else:
                applied = True
                old_cd = float(slot.get("cooldown", 0.0) or 0.0)
                old_dynamic = bool(slot.get("dynamic_cd", False))
                if old_name and (old_cd > 0 or old_dynamic):
                    tag = slot.get("key") or slot.get("detect_id") or slot["id"]
                    changed_with_cd.append((slot["id"], tag, old_name, name, old_cd, old_dynamic))
            if slot["id"] in self._skill_name_vars:
                self._skill_name_vars[slot["id"]].set(name)
            else:
                self._on_skill_name_changed(idx, name)
        if cleared_ids:
            self._reset_skill_cooldowns(cleared_ids)
        if changed_with_cd:
            if self.settings.get("show_skill_change_alerts", True):
                self._prompt_reset_changed_cooldowns(changed_with_cd)
            else:
                self._reset_skill_cooldowns([entry[0] for entry in changed_with_cd])
        return applied

    def _reset_skill_cooldowns(self, slot_ids):
        targets = set(slot_ids)
        if not targets:
            return
        changed = False
        for slot in self.settings["skills"]["slots"]:
            sid = slot["id"]
            if sid not in targets:
                continue
            if float(slot.get("cooldown", 0.0) or 0.0) > 0:
                slot["cooldown"] = 0.0
                changed = True
            if slot.get("dynamic_cd", False):
                slot["dynamic_cd"] = False
                changed = True
            cd_var = getattr(self, "_skill_cd_vars", {}).get(sid)
            if cd_var is not None and cd_var.get() != "":
                cd_var.set("")
            dyn_var = getattr(self, "_skill_dynamic_cd_vars", {}).get(sid)
            if dyn_var is not None and dyn_var.get():
                dyn_var.set(False)
            getattr(self, "_skill_cooldown_states", {}).pop(sid, None)
        if changed:
            self._ui_dirty_counter += 1
            self._layout_version += 1
            self._schedule_save()
            if hasattr(self, "preview"):
                self._refresh_preview()

    def _prompt_reset_changed_cooldowns(self, changed):
        existing = getattr(self, "_cd_reset_prompt", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
            except tk.TclError:
                pass
            self._cd_reset_prompt = None

        theme = self._app_theme()
        win = tk.Toplevel(self.root, bg=theme.bg)
        self._cd_reset_prompt = win
        win.withdraw()
        win.title("Skills changed")
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        def close():
            if getattr(self, "_cd_reset_prompt", None) is win:
                self._cd_reset_prompt = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        def reset_and_close():
            try:
                self._reset_skill_cooldowns([entry[0] for entry in changed])
            finally:
                close()

        win.protocol("WM_DELETE_WINDOW", close)
        build_ornament_rail(win, theme, height=7).pack(fill="x")
        body = tk.Frame(win, bg=theme.panel, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, "Skills changed", theme.accent_hi, 11, True).pack(anchor="w")
        tk.Frame(body, bg=theme.line, height=1).pack(fill="x", pady=(8, 10))
        self._label(
            body,
            "Skill assignments changed on slots with saved cooldowns.\nReset cooldowns for only the changed skills?",
            theme.text, 9, wraplength=330, justify="left",
        ).pack(anchor="w")

        list_box = RoundedFrame(
            body, bg=theme.panel_2, border=theme.line, outer_bg=theme.panel,
            radius=7, padx=10, pady=8,
        )
        list_box.pack(fill="x", pady=(10, 12))
        for _sid, tag, old_name, new_name, old_cd, *rest in changed:
            old_dynamic = bool(rest[0]) if rest else False
            cd_str = (f"{old_cd:g}s · Dynamic" if old_cd > 0 and old_dynamic
                      else (f"{old_cd:g}s" if old_cd > 0 else "Dynamic"))
            self._label(
                list_box, f"{tag}:  {old_name}  →  {new_name}  ({cd_str})",
                theme.accent_hi, 8, True, bg=theme.panel_2, wraplength=310, justify="left",
            ).pack(anchor="w", pady=1)

        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x")
        reset_btn = self._button(actions, "Reset cooldowns", reset_and_close, primary=True, compact=True)
        reset_btn.pack(side="right")
        keep_btn = self._button(actions, "Keep cooldowns", close, compact=True)
        keep_btn.pack(side="right", padx=(0, 8))
        win._reset_btn = reset_btn
        win._keep_btn = keep_btn

        win.bind("<Return>", lambda _e: reset_and_close())
        win.bind("<Escape>", lambda _e: close())
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
        except tk.TclError:
            x, y = 200, 200
        win.geometry(f"{w}x{h}+{x}+{y}")
        self._style_windows_title_bar(win)
        win.deiconify()
        win.lift()
        return win

    def _prompt_restart_after_cuda_switch(self, new_system, *, was_running=False, cuda_active=False):
        existing = getattr(self, "_cuda_restart_prompt", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
            except tk.TclError:
                pass
            self._cuda_restart_prompt = None

        theme = self._app_theme()
        win = tk.Toplevel(self.root, bg=theme.bg)
        self._cuda_restart_prompt = win
        win.withdraw()
        win.title("Restart VaalAuras")
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        def close(*, resume_worker=True):
            if getattr(self, "_cuda_restart_prompt", None) is win:
                self._cuda_restart_prompt = None
            if win.winfo_exists():
                win.destroy()
            if resume_worker and was_running:
                self._restart_worker_if_running()

        def restart_now():
            if getattr(self, "_cuda_restart_prompt", None) is win:
                self._cuda_restart_prompt = None
            if win.winfo_exists():
                win.destroy()
            self._restart_application()

        win.protocol("WM_DELETE_WINDOW", close)
        build_ornament_rail(win, theme, height=7).pack(fill="x")
        body = tk.Frame(win, bg=theme.panel, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, "Restart recommended", theme.accent_hi, 11, True).pack(anchor="w")
        tk.Frame(body, bg=theme.line, height=1).pack(fill="x", pady=(8, 10))
        if cuda_active:
            detail = (
                f"Switched from CUDA NVIDIA to {new_system}.\n\n"
                "NVIDIA's CUDA driver keeps ~300+ MB of VRAM and memory reserved until "
                "VaalAuras restarts. Restart now to fully release CUDA resources?"
            )
        else:
            detail = (
                f"Switched from CUDA NVIDIA to {new_system}.\n\n"
                "Restart VaalAuras now to start cleanly on the new detection backend?"
            )
        self._label(
            body, detail, theme.text, 9, wraplength=340, justify="left",
        ).pack(anchor="w", pady=(0, 14))

        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x")
        restart_btn = self._button(actions, "Restart now", restart_now, primary=True, compact=True)
        restart_btn.pack(side="right")
        later_btn = self._button(actions, "Later", close, compact=True)
        later_btn.pack(side="right", padx=(0, 8))
        win._restart_btn = restart_btn
        win._later_btn = later_btn

        win.bind("<Return>", lambda _e: restart_now())
        win.bind("<Escape>", lambda _e: close())
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
        except tk.TclError:
            x, y = 200, 200
        win.geometry(f"{w}x{h}+{x}+{y}")
        self._style_windows_title_bar(win)
        win.deiconify()
        win.lift()
        return win

    def _prompt_update_available(self, release):
        import queue
        import threading
        from va_updater import (
            launch_staged_update_and_relaunch,
            plan_delta_update,
            stage_delta_update,
        )

        existing = getattr(self, "_update_prompt", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
            except tk.TclError:
                pass
            self._update_prompt = None

        theme = self._app_theme()
        win = tk.Toplevel(self.root, bg=theme.bg)
        self._update_prompt = win
        win.withdraw()
        win.title(f"VaalAuras Update v{release.version}")
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        cancel_event = threading.Event()
        events = queue.SimpleQueue()
        state = {"plan": None, "busy": False, "poll_job": None}

        def close():
            cancel_event.set()
            progress_bar.stop()
            poll_job = state.get("poll_job")
            if poll_job is not None:
                state["poll_job"] = None
                try:
                    win.after_cancel(poll_job)
                except tk.TclError:
                    pass
            if getattr(self, "_update_prompt", None) is win:
                self._update_prompt = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        def skip_version():
            self.settings["skipped_update_version"] = release.version
            self._schedule_save()
            close()

        win.protocol("WM_DELETE_WINDOW", close)
        build_ornament_rail(win, theme, height=7).pack(fill="x")
        body = tk.Frame(win, bg=theme.panel, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, f"VaalAuras v{release.version} is available", theme.accent_hi, 12, True).pack(anchor="w")
        self._label(body, f"Installed version: v{APP_VERSION}", theme.muted, 9).pack(anchor="w", pady=(2, 0))
        tk.Frame(body, bg=theme.line, height=1).pack(fill="x", pady=(8, 10))

        notes_text, notes_truncated = _format_update_notes(release.notes)
        notes_lbl = self._label(body, notes_text, theme.text, 9, wraplength=380, justify="left")
        notes_lbl.pack(anchor="w", pady=(0, 6 if notes_truncated else 10))
        read_more_btn = None
        if notes_truncated:
            read_more_btn = self._button(
                body, "Read More", lambda: webbrowser.open_new_tab(WEBSITE_CHANGELOG_URL), compact=True,
            )
            read_more_btn.pack(anchor="w", pady=(0, 10))

        delta_lbl = self._label(
            body, "Calculating minimal update download...", theme.accent, 8, True, wraplength=380, justify="left",
        )
        delta_lbl.pack(anchor="w", pady=(0, 8))

        progress_bar = _BloodProgressBar(body, width=380, bg=theme.panel)

        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x", pady=(4, 0))

        def start_install():
            if state["busy"]:
                return
            plan = state["plan"]
            if plan is None:
                return
            if plan.needs_full_installer:
                target_url = (
                    plan.installer_asset.download_url
                    if (plan.installer_asset is not None
                        and str(plan.installer_asset.download_url).lower().startswith("https://"))
                    else "https://vaalauras.com"
                )
                webbrowser.open_new_tab(target_url)
                close()
                return

            state["busy"] = True
            delta_lbl.configure(fg=theme.accent)
            update_btn.configure(state="disabled", text="Downloading...")
            skip_btn.configure(state="disabled")
            later_btn.configure(text="Cancel")
            progress_bar.pack(fill="x", pady=(0, 10), before=actions)
            progress_bar.start()

            def _on_status(text, pct):
                events.put(("status", (text, pct)))

            def _dl_worker():
                import shutil
                try:
                    staging = stage_delta_update(plan, on_status=_on_status, cancel_event=cancel_event)
                    if cancel_event.is_set():
                        shutil.rmtree(staging, ignore_errors=True)
                        return
                    launch_staged_update_and_relaunch(plan, staging)
                    events.put(("done", None))
                except InterruptedError:
                    pass
                except Exception as err:
                    events.put(("error", str(err)))

            threading.Thread(target=_dl_worker, name="VaalAurasUpdateDownload", daemon=True).start()

        update_btn = self._button(actions, "Update & Restart", start_install, primary=True, compact=True)
        update_btn.configure(state="disabled")
        update_btn.pack(side="right")
        later_btn = self._button(actions, "Later", close, compact=True)
        later_btn.pack(side="right", padx=(0, 8))
        skip_btn = self._button(actions, f"Skip v{release.version}", skip_version, compact=True)
        skip_btn.pack(side="left")

        win._notes_lbl = notes_lbl
        win._read_more_btn = read_more_btn
        win._update_btn = update_btn
        win._later_btn = later_btn
        win._skip_btn = skip_btn
        win._progress_bar = progress_bar

        def _drain_events():
            state["poll_job"] = None
            try:
                if not win.winfo_exists():
                    return
            except tk.TclError:
                return
            try:
                while True:
                    kind, payload = events.get_nowait()
                    if kind == "plan":
                        plan = payload
                        state["plan"] = plan
                        mb = plan.estimated_download_bytes / 1_048_576.0
                        if plan.needs_full_installer:
                            delta_lbl.configure(
                                text=f"Installer update ({mb:.1f} MB) - existing Python & GPU runtime will be reused."
                                if mb > 0 else "Installer update ready to download from vaalauras.com."
                            )
                            update_btn.configure(state="normal", text="Download Installer")
                        else:
                            scope = "compiled app + updated assets" if plan.need_assets_pak else "compiled app only (assets unchanged)"
                            delta_lbl.configure(
                                text=f"Delta update: {mb:.1f} MB - {scope}. Python & GPU runtime reused."
                            )
                            update_btn.configure(state="normal", text="Update & Restart")
                    elif kind == "status":
                        text, pct = payload
                        delta_lbl.configure(text=text)
                        progress_bar.set(pct)
                    elif kind == "plan_error":
                        state["busy"] = False
                        progress_bar.stop()
                        delta_lbl.configure(text=f"Update verification failed: {payload}", fg=theme.red)
                        update_btn.configure(state="disabled", text="Update Blocked")
                        skip_btn.configure(state="normal")
                        later_btn.configure(text="Close")
                    elif kind == "error":
                        state["busy"] = False
                        progress_bar.stop()
                        delta_lbl.configure(text=f"Update failed: {payload}", fg=theme.red)
                        update_btn.configure(state="normal", text="Retry Update")
                        skip_btn.configure(state="normal")
                        later_btn.configure(text="Close")
                    elif kind == "done":
                        progress_bar.set(100.0)
                        progress_bar.stop()
                        self._close()
                        return
            except queue.Empty:
                pass
            try:
                if win.winfo_exists():
                    state["poll_job"] = win.after(50, _drain_events)
            except tk.TclError:
                pass

        def _plan_worker():
            try:
                plan = plan_delta_update(release)
                events.put(("plan", plan))
            except Exception as err:
                events.put(("plan_error", str(err)))

        threading.Thread(target=_plan_worker, name="VaalAurasUpdatePlan", daemon=True).start()
        state["poll_job"] = win.after(50, _drain_events)

        win.bind("<Escape>", lambda _e: close())
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            px = max(0, min(sw - w, rx + (rw - w) // 2)) if rw > 40 else (sw - w) // 2
            py = max(0, min(sh - h, ry + (rh - h) // 2)) if rh > 40 else (sh - h) // 2
            win.geometry(f"+{px}+{py}")
        except tk.TclError:
            pass
        self._style_windows_title_bar(win)
        win.deiconify()
        win.lift()
        return win

    def _prompt_rocm_unsupported(self, reason: str):
        existing = getattr(self, "_rocm_unsupported_prompt", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
            except tk.TclError:
                pass
            self._rocm_unsupported_prompt = None

        theme = self._app_theme()
        win = tk.Toplevel(self.root, bg=theme.bg)
        self._rocm_unsupported_prompt = win
        win.withdraw()
        win.title("ROCm AMD Not Supported")
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        def close():
            if getattr(self, "_rocm_unsupported_prompt", None) is win:
                self._rocm_unsupported_prompt = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        win.protocol("WM_DELETE_WINDOW", close)
        build_ornament_rail(win, theme, height=7).pack(fill="x")
        body = tk.Frame(win, bg=theme.panel, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, "AMD ROCm is not supported on this PC", theme.accent_hi, 11, True).pack(anchor="w")
        tk.Frame(body, bg=theme.line, height=1).pack(fill="x", pady=(8, 10))
        detail = (
            f"{reason}\n\n"
            "Supported GPUs for AMD ROCm on Windows (Windows 11 + Adrenalin 26.2.2+):\n"
            "• Radeon RX 9000 series (RX 9060 / 9070)\n"
            "• Radeon RX 7000 series (RX 7600 - 7900)\n"
            "• Radeon PRO R9700 & Radeon PRO W7000 series\n"
            "• Radeon 880M / 890M / 8040S - 8060S graphics\n\n"
            "VaalAuras has automatically switched you to DirectML."
        )
        self._label(body, detail, theme.text, 9, wraplength=400, justify="left").pack(anchor="w", pady=(0, 14))

        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x")
        ok_btn = self._button(actions, "OK", close, primary=True, compact=True)
        ok_btn.pack(side="right")
        win._ok_btn = ok_btn

        win.bind("<Return>", lambda _e: close())
        win.bind("<Escape>", lambda _e: close())
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            px = max(0, min(sw - w, rx + (rw - w) // 2)) if rw > 40 else (sw - w) // 2
            py = max(0, min(sh - h, ry + (rh - h) // 2)) if rh > 40 else (sh - h) // 2
            win.geometry(f"+{px}+{py}")
        except tk.TclError:
            pass
        self._style_windows_title_bar(win)
        win.deiconify()
        win.lift()
        return win

    def _prompt_install_gpu_backend(
        self,
        target_system: str,
        *,
        previous_sys: str = "",
        was_running: bool = False,
        auto_start: bool = False,
        wait_pid: int = 0,
    ):
        import queue
        import threading
        from va_updater import install_gpu_backend, wait_for_pid_exit

        existing = getattr(self, "_backend_install_prompt", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
            except tk.TclError:
                pass
            self._backend_install_prompt = None

        is_cuda = target_system == DETECTION_SYSTEM_CUDA
        backend_key = "cuda" if is_cuda else "rocm"
        short_label = "CUDA" if is_cuda else "ROCm"
        full_label = "NVIDIA CUDA" if is_cuda else "AMD ROCm"
        size_hint = "~2.5 GB" if is_cuda else ("~2.0 GB" if sys.platform == "win32" else "~2.5 GB")
        needs_restart_unlock = (sys.platform == "win32") and ("torch" in sys.modules) and (not auto_start)

        theme = self._app_theme()
        win = tk.Toplevel(self.root, bg=theme.bg)
        self._backend_install_prompt = win
        win.withdraw()
        win.title(f"Install {full_label}")
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        cancel_event = threading.Event()
        events = queue.SimpleQueue()
        state = {"busy": False, "done": False, "poll_job": None}

        def close():
            cancel_event.set()
            progress_bar.stop()
            poll_job = state.get("poll_job")
            if poll_job is not None:
                state["poll_job"] = None
                try:
                    win.after_cancel(poll_job)
                except tk.TclError:
                    pass
            if getattr(self, "_backend_install_prompt", None) is win:
                self._backend_install_prompt = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        win.protocol("WM_DELETE_WINDOW", close)
        build_ornament_rail(win, theme, height=7).pack(fill="x")
        body = tk.Frame(win, bg=theme.panel, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, f"Install {full_label} engine?", theme.accent_hi, 11, True).pack(anchor="w")
        tk.Frame(body, bg=theme.line, height=1).pack(fill="x", pady=(8, 10))

        lines = [
            f"Your GPU supports {full_label}, but the {short_label} engine isn't installed yet.",
            f"Download size: {size_hint}. Your settings, layouts, and OCR models will be kept.",
        ]
        if not is_cuda and sys.platform == "win32":
            lines.append("Requires AMD Adrenalin 26.2.2 or newer (falls back to DirectML if unavailable).")
        if needs_restart_unlock:
            lines.append("VaalAuras will briefly restart to unlock the active runtime and begin installing.")
        self._label(
            body, "\n\n".join(lines), theme.text, 9, wraplength=380, justify="left",
        ).pack(anchor="w", pady=(0, 10))

        status_lbl = self._label(body, "", theme.accent, 8, True, wraplength=380, justify="left")
        progress_bar = _BloodProgressBar(body, width=380, bg=theme.panel)
        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x", pady=(4, 0))

        def start_install():
            if state["busy"] or state["done"]:
                return
            if needs_restart_unlock:
                if self.stop_event is not None and not self.stop_event.is_set():
                    self.stop()
                close()
                self._restart_application(
                    extra_args=(f"--install-backend={backend_key}", f"--wait-pid={os.getpid()}"),
                )
                return

            if self.stop_event is not None and not self.stop_event.is_set():
                self.stop()
            state["busy"] = True
            cancel_event.clear()
            status_lbl.configure(fg=theme.accent, text=f"Preparing {full_label} download...")
            if not status_lbl.winfo_manager():
                status_lbl.pack(anchor="w", pady=(0, 6), before=actions)
            if not progress_bar.winfo_manager():
                progress_bar.pack(fill="x", pady=(0, 10), before=actions)
            progress_bar.set(2.0)
            progress_bar.start()
            install_btn.configure(state="disabled", text="Installing...")
            cancel_btn.configure(text="Cancel")

            def _on_status(text, pct):
                events.put(("status", (text, pct)))

            def _worker():
                try:
                    if wait_pid:
                        _on_status("Waiting for previous VaalAuras window to close...", 2.0)
                        wait_for_pid_exit(wait_pid, cancel_event=cancel_event)
                    version = install_gpu_backend(
                        backend_key, on_status=_on_status, cancel_event=cancel_event,
                    )
                    events.put(("done", version))
                except InterruptedError:
                    events.put(("cancelled", None))
                except Exception as err:
                    events.put(("error", str(err)))

            threading.Thread(target=_worker, name=f"VaalAurasInstall_{backend_key}", daemon=True).start()
            if state["poll_job"] is None:
                state["poll_job"] = win.after(50, _drain_events)

        def _drain_events():
            state["poll_job"] = None
            try:
                if not win.winfo_exists():
                    return
            except tk.TclError:
                return
            try:
                while True:
                    kind, payload = events.get_nowait()
                    if kind == "status":
                        text, pct = payload
                        status_lbl.configure(text=text)
                        progress_bar.set(pct)
                    elif kind == "done":
                        state["busy"] = False
                        state["done"] = True
                        progress_bar.set(100.0)
                        progress_bar.stop()
                        ver_suffix = f" ({payload})" if payload else ""
                        status_lbl.configure(fg=theme.accent_hi, text=f"{full_label}{ver_suffix} installed and ready!")
                        install_btn.configure(state="normal", text="Done", command=close)
                        cancel_btn.pack_forget()
                        self._apply_installed_detection_system(target_system, was_running=was_running)
                        return
                    elif kind == "cancelled":
                        state["busy"] = False
                        progress_bar.stop()
                        status_lbl.configure(fg=theme.muted, text="Installation cancelled.")
                        install_btn.configure(state="normal", text=f"Install {short_label}")
                        cancel_btn.configure(text="Close")
                        return
                    elif kind == "error":
                        state["busy"] = False
                        progress_bar.stop()
                        status_lbl.configure(fg=theme.red, text=f"Install failed: {payload}")
                        install_btn.configure(state="normal", text="Retry")
                        cancel_btn.configure(text="Close")
                        return
            except queue.Empty:
                pass
            if state["busy"]:
                try:
                    if win.winfo_exists():
                        state["poll_job"] = win.after(50, _drain_events)
                except tk.TclError:
                    pass

        install_btn = self._button(actions, f"Install {short_label}", start_install, primary=True, compact=True)
        install_btn.pack(side="right")
        cancel_btn = self._button(actions, "Cancel", close, compact=True)
        cancel_btn.pack(side="right", padx=(0, 8))
        win._install_btn = install_btn
        win._cancel_btn = cancel_btn
        win._status_lbl = status_lbl
        win._progress_bar = progress_bar

        win.bind("<Escape>", lambda _e: close())
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            px = max(0, min(sw - w, rx + (rw - w) // 2)) if rw > 40 else (sw - w) // 2
            py = max(0, min(sh - h, ry + (rh - h) // 2)) if rh > 40 else (sh - h) // 2
            win.geometry(f"+{px}+{py}")
        except tk.TclError:
            pass
        self._style_windows_title_bar(win)
        win.deiconify()
        win.lift()
        if auto_start:
            win.after(100, start_install)
        return win

    def _expand_cd_slot(self, sid):
        if not hasattr(self, "_expanded_cd_slots"):
            self._expanded_cd_slots = set()
        self._expanded_cd_slots.add(sid)
        self._render_skill_assignment_rows()

    def _maybe_collapse_cd_slot(self, slot):
        if not slot_shows_cd_controls(slot):
            getattr(self, "_expanded_cd_slots", set()).discard(slot["id"])
            self._render_skill_assignment_rows()

    def _set_skill_glory(self, slot, enabled):
        enabled = bool(enabled)
        native = is_native_glory_skill(slot.get("name", ""))
        if enabled == native:
            slot.pop("glory", None)
        else:
            slot["glory"] = enabled
        if enabled:
            getattr(self, "_expanded_cd_slots", set()).discard(slot["id"])
        self._skill_cooldown_states.pop(slot["id"], None)
        self._skill_glory.pop(slot["id"], None)
        self._render_skill_assignment_rows()
        self._settings_changed()
        if hasattr(self, "preview"):
            self._refresh_preview()
        if self._settings_page == "Sounds":
            self._refresh_sound_settings()

    def _set_skill_counter_pos(self, slot, pos):
        if pos in COUNTER_POSITIONS:
            slot["counter_pos"] = pos
        else:
            slot.pop("counter_pos", None)
        self._appearance_changed()
        if hasattr(self, "preview"):
            self._refresh_preview()

    def _commit_stage_cd(self, slot, stage_id, val_str):
        try:
            val = float(val_str.strip()) if val_str.strip() else 0.0
        except ValueError:
            val = 0.0
        val = max(0.0, val) if math.isfinite(val) else 0.0
        stage_cds = slot.setdefault("stage_cooldowns", {})
        stage_cds[stage_id] = val
        profile = skill_profile(slot.get("name", ""))
        if profile.stages and stage_id == profile.stages[0].id:
            slot["cooldown"] = val
            cd_var = getattr(self, "_skill_cd_vars", {}).get(slot["id"])
            if cd_var is not None:
                prev_sync = getattr(self, "_syncing_skill_controls", False)
                self._syncing_skill_controls = True
                try:
                    cd_var.set(str(val) if val else "")
                finally:
                    self._syncing_skill_controls = prev_sync
        self._settings_changed()
        if hasattr(self, "preview"):
            self._refresh_preview()

    def _set_skill_dynamic_cd(self, slot, enabled):
        slot["dynamic_cd"] = enabled
        self._skill_cooldown_states.pop(slot["id"], None)
        if not enabled and not slot_shows_cd_controls(slot):
            getattr(self, "_expanded_cd_slots", set()).discard(slot["id"])
            self._render_skill_assignment_rows()
        self._settings_changed()

    def _on_skill_cd_changed(self, idx, val_str):
        if getattr(self, "_syncing_skill_controls", False):
            return
        slots = self.settings["skills"]["slots"]
        if idx >= len(slots): return
        try:
            val = float(val_str.strip()) if val_str.strip() else 0.0
        except ValueError:
            val = 0.0
        val = max(0.0, val) if math.isfinite(val) else 0.0
        old_has = float(slots[idx].get("cooldown", 0.0) or 0.0) > 0
        slots[idx]["cooldown"] = val
        if val > 0 and not old_has and not slot_shows_cd_controls({**slots[idx], "cooldown": 0.0}):
            self._render_skill_assignment_rows()
        self._ui_dirty_counter += 1
        self._layout_version += 1
        self._schedule_save()

    def _commit_skill_slot_size(self, sid, _event=None):
        if getattr(self, "_syncing_skill_controls", False):
            return
        var = getattr(self, "_skill_size_vars", {}).get(sid)
        if var is None:
            return
        raw = var.get().strip()
        overrides = self.settings["skills"].setdefault("slot_sizes", {})
        low, high = SKILL_SLOT_SIZE_RANGE
        if not raw or raw == "0":
            changed = overrides.pop(sid, None) is not None
            var.set("")
        else:
            try:
                val = max(low, min(high, int(raw)))
            except ValueError:
                cur = overrides.get(sid)
                var.set(str(cur) if cur else "")
                return
            changed = overrides.get(sid) != val
            overrides[sid] = val
            var.set(str(val))
        if changed:
            self._appearance_changed()
            self._refresh_preview()

    def _check(self, parent, label, key, nested=False, *, inline=False):
        get = (lambda: self._get_nested(key)) if nested else (lambda: bool(self.settings[key]))
        def set_(v):
            if key == "skills.separate_slots" and v:
                migrate_skill_row_anchors(self.settings)
                self._selected_skill_elements = ()
            elif key == "skills.separate_slots":
                self._selected_skill_elements = ()
            elif key == "skills.auto_identify" and not v:
                self._clear_skill_switch()
            if nested: self._set_nested(key, v)
            else: self.settings[key] = v
            if key == "show_overlay_in_hideouts":
                self._layout_version += 1
                self._schedule_save()
            elif key == "show_skill_change_alerts":
                if not v:
                    self._dismiss_skill_switch_prompt()
                    self._skill_switch_signature = frozenset()
                    self._dismissed_skill_switches = set()
                self._schedule_save()
            elif key in ("preview_snap", "auto_switch_layout", "minimize_to_tray", "auto_save_logs",
                         "auto_start_on_poe2", "auto_update_check"):
                if key == "auto_switch_layout" and not v:
                    self._auto_switched_layout_sig = None
                elif key == "minimize_to_tray":
                    self._sync_tray_icon()
                elif key == "auto_start_on_poe2" and v:
                    self._manual_stop_while_poe2 = False
                elif key == "auto_update_check":
                    job = getattr(self, "_update_check_job", None)
                    if job is not None:
                        try:
                            self.root.after_cancel(job)
                        except tk.TclError:
                            pass
                        self._update_check_job = None
                    if v and not getattr(self, "_update_check_inflight", False):
                        self._update_check_job = self.root.after(
                            3500, lambda: self._check_for_updates_async(manual=False),
                        )
                self._schedule_save()
            elif (key in ("show_text", "show_charms", "charms.empty_glow", "show_flasks", "flasks.show_text",
                          "flasks.low_glow", "show_divinity_wings", "combat_fade.enabled",
                          "boss_tracking.enabled", "boss_tracking.cull_enabled", "boss_tracking.cull_glow",
                          "boss_tracking.cull_sound", "boss_tracking.debuffs_enabled",
                          "boss_tracking.debuff_drop_sound", "boss_tracking.debuff_show_overlay",
                          "skills.show_cd_text", "skills.cd_whole_seconds", "skills.auto_identify",
                          "skills.separate_slots", "skills.show_key_text")
                  or key in (*RESOURCE_BORDER_GLOW_KEYS, *RESOURCE_CONDITIONAL_COLOR_KEYS)
                  or key.split(".", 1)[0] in EFFECT_SLOT_KEYS):
                group, _, field = key.partition(".")
                if key in ("show_charms", "show_flasks") and not v:
                    self._prune_effect_selection()
                if group in EFFECT_SLOT_KEYS and field == "enabled":
                    kind = self._effect_ui[group].kind
                    if not effect_capture_enabled(self.settings, kind):
                        self._effect_trackers[kind].clear()
                    self._prune_effect_selection()
                self._appearance_changed()
            else:
                self._settings_changed()
        variable = tk.BooleanVar(value=bool(get()))
        group, _, field = key.partition(".")
        if (key in ("skills.enabled", "skills.separate_slots", "skills.show_key_text")
                or key in (*RESOURCE_BORDER_GLOW_KEYS, *RESOURCE_CONDITIONAL_COLOR_KEYS)
                or group in EFFECT_SLOT_KEYS and field in ("enabled", "show_cd_text")):
            self._layout_controls[key] = variable.set
        if inline:
            check = self._themed_checkbox(parent, label, variable, lambda: set_(variable.get()))
            check.pack(side="right", padx=(0, 4))
        else:
            check = ToggleRow(parent, label, variable, self._app_theme(), command=lambda: set_(variable.get()), bg=parent.cget("bg"))
            check.pack(fill="x", pady=4)
        return check

    def _themed_checkbox(self, parent, label, variable, command):
        theme = self._app_theme()
        bg = parent.cget("bg")
        if not label:
            pill = TogglePill(parent, variable, theme, command=command, bg=bg, width=28, height=16)
            return pill
        return ToggleRow(parent, label, variable, theme, command=command, bg=bg)

    def _themed_radiobutton(self, parent, label, variable, value, command, *, state="normal"):
        theme = self._app_theme()
        bg = parent.cget("bg")
        return tk.Radiobutton(
            parent, text=label, variable=variable, value=value, command=command,
            state=state, bg=bg, fg=theme.text, disabledforeground=theme.muted,
            selectcolor=theme.panel_2, activebackground=bg,
            activeforeground=theme.accent_hi, font=("Segoe UI", 9), bd=0,
            highlightthickness=0, cursor="hand2", anchor="w",
        )

    def _slider(self, parent, label, key, low, high, resolution, suffix=""):
        theme = self._app_theme()
        nested = "." in key
        get_val = (lambda: self._get_nested(key)) if nested else (lambda: self.settings[key])
        gap_directions = None

        def begin_gap_drag(_event):
            nonlocal gap_directions
            elements, _ = _layout_elements(self.settings)
            gap_directions = _center_gap_directions(elements)

        def end_gap_drag(_event):
            nonlocal gap_directions
            gap_directions = None

        def set_val(v):
            group, _, field = key.partition(".")
            if group in ICON_SLOT_KEYS and field in ("slot_size", "icons_per_row", "column_gap", "row_gap", "gap", "width", "height", "bar_width"):
                _set_effect_geometry(self.settings, group, field, v)
            elif key == "gap":
                _move_center_gap(self.settings, v, directions=gap_directions)
            elif key == "resource_globe_size":
                self.settings["resource_globe_size"] = v
                self.settings.setdefault("resource_globe_sizes", {}).clear()
                sync_globes = getattr(self, "_sync_globe_size_controls", None)
                if callable(sync_globes):
                    sync_globes()
            elif nested:
                self._set_nested(key, v)
            else:
                self.settings[key] = v
            if group in EFFECT_SLOT_KEYS and field == "slot_count":
                self._prune_effect_selection()
                self._select_catalog_effect(group)
            if (group in ICON_SLOT_KEYS or group in ("overlay_alpha", "combat_fade", "boss_tracking")
                    or key.startswith(("skills.cd_text_", "skills.key_text_", "skills.counter_"))
                    or key in ("low_life", "low_mana", "low_shield", "low_ward",
                               "flasks.low_threshold", "resource_globe_size")):
                self._appearance_changed()
                if key in ("resource_globe_size", "boss_tracking.cull_threshold", "boss_tracking.debuff_icon_size"):
                    self._refresh_preview()
            else:
                self._settings_changed()

        row_bg = parent.cget("bg")
        row = tk.Frame(parent, bg=row_bg)
        row.pack(fill="x", pady=2)
        top = tk.Frame(row, bg=row_bg)
        top.pack(fill="x")
        self._label(top, label, theme.text, 9, bg=row_bg).pack(side="left")
        chip_bg = theme.panel if row_bg == theme.panel_2 else theme.panel_2
        chip_rim = mix_hex(theme.line, theme.accent, 0.55) if key == "gap" else theme.line
        value_label = RoundedPillLabel(
            top, "", bg=chip_bg, fg=theme.accent_hi, border=chip_rim,
            outer_bg=row_bg, font_size=8, bold=True, padx=7, pady=1, radius=5,
        )
        value_label.pack(side="right")

        def display(value):
            v = float(value)
            if key in ("low_life", "low_mana", "low_shield", "low_ward", "flasks.low_threshold"):
                return f"{round(v * 100)}%"
            if key in ("combat_fade.linger_seconds", "boss_tracking.debuff_drop_cooldown"):
                return f"{v:.1f} s"
            if key == "poll_delay": return f"{v:.2f} s"
            if key.endswith((".cd_text_size", ".key_text_size")) and not v: return "Auto"
            return f"{int(round(v))}{suffix}"
        def changed(value):
            number = round(float(value) / resolution) * resolution
            if isinstance(get_val(), int): number = int(round(number))
            else: number = round(number, 4)
            variable.set(number)
            set_val(number)
            value_label.config(text=display(number))
        value_label.config(text=display(get_val()))

        variable = tk.DoubleVar(value=float(get_val()))
        group, _, field = key.partition(".")
        if (key in (*POSITION_FIELDS, "resource_globe_size") or group == "skills" and field in SKILL_LAYOUT_FIELDS
                or group in EFFECT_SLOT_KEYS and field in EFFECT_LAYOUT_FIELDS
                or group == "charms" and field in CHARM_LAYOUT_FIELDS
                or group == "flasks" and field in FLASK_LAYOUT_FIELDS):
            def sync(value):
                variable.set(value)
                value_label.configure(text=display(value))
            self._layout_controls[key] = sync
        scale = RoundedSlider(
            row, variable, theme,
            from_=low, to=high, length=235,
            command=changed,
            on_press=(begin_gap_drag if key == "gap" else None),
            on_release=(end_gap_drag if key == "gap" else None),
            bg=row_bg,
        )
        scale.pack(fill="x", pady=(3, 1))

    def _spin(self, parent, label, key, low, high, step):
        theme = self._app_theme()
        bg = parent.cget("bg")
        row = tk.Frame(parent, bg=bg)
        row.pack(fill="x", pady=3)
        self._label(row, label, theme.text, 9, bg=bg).pack(side="left")
        variable = tk.StringVar(value=str(self.settings[key]))
        def changed(*_):
            try: number = int(variable.get())
            except ValueError: return
            number = max(low, min(high, number))
            if number != self.settings[key]:
                _move_layout_origin(self.settings, key, number)
                self._settings_changed()
        variable.trace_add("write", changed)
        if key in POSITION_FIELDS:
            self._layout_controls[key] = lambda value: variable.set(str(value))
        self._spinbox(row, variable, low, high, step)

    def _text_field_options(self, *, spin=False, **overrides):
        return text_field_options(self._app_theme(), spin=spin, **overrides)

    def _spinbox(self, parent, variable, low, high, step, **options):
        theme = self._app_theme()
        row_bg = parent.cget("bg")
        fill = options.pop("bg", None) or (theme.panel if row_bg == theme.panel_2 else theme.panel_2)
        spinbox = RoundedSpinbox(
            parent, theme, from_=low, to=high, increment=step, textvariable=variable,
            width=options.pop("width", 8), bg=fill, outer_bg=row_bg, **options,
        )
        spinbox.pack(side="right")
        return spinbox

    def _color_swatch(self, parent, key, label, index, *, toggle=None, columns=2):
        theme = self._app_theme()
        row_bg = parent.cget("bg")
        row = tk.Frame(parent, bg=row_bg)
        cols = max(1, int(columns))
        col = index % cols
        row.grid(
            row=index // cols, column=col, sticky="ew",
            padx=(0, 10 if col < cols - 1 else 0), pady=4,
        )
        parent.columnconfigure(col, weight=1)
        self._label(row, label, theme.text, 8, bg=row_bg).pack(side="left")
        swatch = RoundedColorSwatch(
            row, self.settings["colors"][key], theme,
            command=lambda: self._pick_color(key, label),
            width=30, height=20, outer_bg=row_bg,
        )
        swatch.pack(side="right")
        if toggle is not None:
            self._check(row, "", toggle, inline=True)
        self.swatches[key] = swatch

    def _pick_color(self, key, label=None):
        color = ask_themed_color(
            self.root,
            initial_color=self.settings["colors"][key],
            title=f"{label or BAR_LABELS[key]} color" if key != "early_glow" else "Glow color",
            theme=self._app_theme(),
            style_window=self._style_windows_title_bar,
        )
        if color:
            if key in STAT_NAMES:
                for name in self._bar_editor_selection():
                    self.settings["colors"][name] = color
                self._update_bar_swatch()
            else:
                self.settings["colors"][key] = color
                self.swatches[key].config(bg=color)
                if key == "early_glow":
                    self._sample_glow_start = time.monotonic()
            self._appearance_changed()
            self._refresh_preview()


    def _bar_control_order(self, side, bars):
        order = self.settings[f"bar_order_{side}"]
        visible = iter(sorted((name for name in order if name in bars), key=lambda name: bars[name][1]))
        return [next(visible) if name in bars else name for name in order]

    def _render_bar_controls(self):
        theme = self._app_theme()
        outer_bg = self.bar_controls.cget("bg")
        well_bg = theme.panel if outer_bg == theme.panel_2 else theme.panel_2
        for child in self.bar_controls.winfo_children():
            child.destroy()
        columns = tk.Frame(self.bar_controls, bg=outer_bg)
        columns.pack(fill="x")
        bars, _, _, _, _ = self._layout_geometry()
        globe = self.settings["resource_display"] == "Globe"
        globe_members = resource_globe_members(self.settings)
        dedicated = dedicated_globe_resources(self.settings)
        for idx, (side, title) in enumerate((("left", "LEFT STACK"), ("right", "RIGHT STACK"))):
            panel = RoundedFrame(
                columns, bg=well_bg, border=theme.line, outer_bg=outer_bg,
                radius=7, padx=8, pady=6,
            )
            panel.pack(fill="x", pady=(0 if idx == 0 else 6, 0))
            self._label(panel, f"{side.upper()} GLOBE" if globe else title, theme.muted, 7, True,
                        bg=well_bg).pack(anchor="w", padx=2, pady=(0, 3))
            if globe:
                anchor = "life" if side == "left" else "mana"
                members = globe_members.get(anchor, {})
                if "full" in members:
                    for resource in members.values():
                        self._label(panel, BAR_LABELS[resource], theme.text, 8, bg=well_bg).pack(
                            anchor="w", padx=2, pady=(0, 4))
                    continue
                order = self.settings["resource_globe_order"]
                split = len(RESOURCE_GLOBE_POSITIONS["life"])
                order = order[:split] if side == "left" else order[split:]
                order = [name for name in order if name not in dedicated]
            else:
                order = self._bar_control_order(side, bars)
            visible = [name for name in order if name in bars]
            for name in order:
                row = tk.Frame(panel, bg=well_bg)
                row.pack(fill="x", pady=2)
                variable = self._bar_visibility_vars[name]
                variable.set(self.settings["bar_visibility"].get(name, True) if globe else name in bars)
                TogglePill(
                    row, variable, theme,
                    command=lambda n=name, v=variable: self._set_bar_visible(n, v.get()),
                    bg=well_bg, width=26, height=15,
                ).pack(side="left", padx=(0, 6))
                if not globe:
                    down = RoundedButton(
                        row, "↓", lambda s=side, n=name: self._move_bar(s, n, 1), theme,
                        compact=True, radius=5, font_size=8, padx=0, pady=0,
                        fixed_width=22, fixed_height=20, outer_bg=well_bg,
                    )
                    down.configure(state="normal" if name in bars and name != visible[-1] else "disabled")
                    down.pack(side="right")
                    up = RoundedButton(
                        row, "↑", lambda s=side, n=name: self._move_bar(s, n, -1), theme,
                        compact=True, radius=5, font_size=8, padx=0, pady=0,
                        fixed_width=22, fixed_height=20, outer_bg=well_bg,
                    )
                    up.configure(state="normal" if name in bars and name != visible[0] else "disabled")
                    up.pack(side="right", padx=(6, 3))
                tk.Label(row, text=BAR_LABELS[name], bg=well_bg, fg=theme.text,
                         font=("Segoe UI", 8), anchor="w").pack(side="left", fill="x", expand=True)

    def _set_bar_visible(self, name, visible):
        self.settings["bar_visibility"][name] = bool(visible)
        self._render_bar_controls()
        self._settings_changed()
        self._refresh_preview()

    def _move_bar(self, side, name, delta):
        bars, _, _, _, _ = self._layout_geometry()
        order = self._bar_control_order(side, bars)
        visible = [bar for bar in order if bar in bars]
        if name not in visible:
            return
        target = visible.index(name) + delta
        if not 0 <= target < len(visible):
            return
        other = visible[target]
        rename = {name: other, other: name}
        self.settings[f"bar_order_{side}"] = [rename.get(bar, bar) for bar in order]
        # Swap the two positions and keep the dock links attached to those positions.
        positions = {}
        for bar, placement in self.settings["bar_positions"].items():
            parent = placement.get("bar")
            if parent in rename:
                placement = {**placement, "bar": rename[parent]}
            positions[rename.get(bar, bar)] = placement
        self.settings["bar_positions"] = positions
        self.settings["layout_anchors"] = {
            rename.get(key, key): {role: {**link, "target": rename.get(link["target"], link["target"])}
                                   for role, link in links.items()}
            for key, links in self.settings["layout_anchors"].items()
        }
        self._render_bar_controls()
        self._appearance_changed()
        self._refresh_preview()


    def _update_status(self):
        if self.status == self._last_ui_status:
            return
        theme = self._app_theme()
        self._last_ui_status = self.status
        color, label = {"stopped": (theme.muted, "Stopped"), "calibrating": (theme.accent, "Calibrating"),
                        "running": (theme.green, "Tracking"), "warning": (theme.accent, "Partial detection"),
                        "error": (theme.red, "Detection error")}.get(self.status, (theme.muted, self.status.upper()))
        badge = getattr(self, "status_badge", None)
        if badge is not None and badge.winfo_exists():
            badge.configure(text=label, fg=color, dot_color=color)
        layout_actions = getattr(self, "_layout_header_actions", None)
        if layout_actions is not None:
            layout_actions()
