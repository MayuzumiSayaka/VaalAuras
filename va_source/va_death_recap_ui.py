"""Themed Death Recap, synced 100 Hz telemetry timeline, visual replay scrubber, and build analytics viewer."""

from __future__ import annotations

import io
import math
import os
import time
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image, ImageDraw

try:
    from PIL import ImageTk
except ImportError:
    ImageTk = None

from va_assets import asset_join, is_asset_uri, list_packed_dir, open_asset_image
from va_config import BUNDLED_ICON_DIRS, EFFECT_CATALOGS
from va_death_recap import (
    DAMAGE_ELEMENTS,
    ELEMENT_COLORS,
    ELEMENT_LABELS,
    REPLAY_HEIGHT,
    REPLAY_WIDTH,
    DeathRecapStore,
    export_recap_gif,
    export_recap_png,
    interpolate_curve_at,
    pattern_from_entry,
    summarize_death_history,
)
from va_skills import _skill_name_key
from va_theme import SmoothCanvasScroller, get_app_theme, hex_to_rgba, text_area_options
from va_ui_kit import (
    RoundedButton,
    RoundedDropdown,
    RoundedFrame,
    SegmentedControl,
    _render_rounded_box_img,
    apply_dark_titlebar,
    get_ui_corners,
    load_theme_logo_icon,
    make_rounded_pill_label,
    mix_hex,
    render_status_dot,
    render_transparent_rounded_pill,
    ui_radius,
)


class _StructuredCardList(tk.Frame):
    """Scrollable structured row + pill-footer card panel matching death_recap_after.png (with .get() shim)."""

    def __init__(self, parent, theme, *, bg: str):
        super().__init__(parent, bg=bg)
        self._theme = theme
        self._bg = bg
        self._plain_text = ""
        self._canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0, yscrollincrement=24)
        self._scroll = ttk.Scrollbar(self, orient="vertical", style="DeathRecap.Vertical.TScrollbar")
        self._scroller = SmoothCanvasScroller(self._canvas, self._scroll)
        self._canvas.configure(yscrollcommand=self._on_yscroll)
        self._inner = tk.Frame(self._canvas, bg=bg)
        self._win_id = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._canvas.pack(side="left", fill="both", expand=True)
        self._last_w = 0
        self._last_h = 0
        self._content_h = 0
        self._inner.bind("<Configure>", self._sync_scrollregion)
        self._inner.bind("<Map>", lambda _e: self._sync_inner_width(), add="+")
        self._canvas.bind("<Configure>", self._on_canvas_cfg)
        self._canvas.bind("<Map>", lambda _e: self._sync_inner_width(), add="+")
        self._scroll_packed = False

    def _sync_inner_width(self, width: int | None = None) -> None:
        if not self._canvas.winfo_exists() or not self._inner.winfo_exists():
            return
        w = max(10, self._canvas.winfo_width() if width is None else int(width))
        if w > 10 and (w != self._last_w or self._inner.winfo_width() != w):
            self._last_w = w
            self._canvas.itemconfigure(self._win_id, width=w)

    def _toggle_scrollbar(self, view_h: int | None = None) -> None:
        if not self._canvas.winfo_exists():
            return
        vh = self._canvas.winfo_height() if view_h is None else view_h
        need = self._content_h > max(10, vh + 2)
        if need and not self._scroll_packed:
            self._scroll.pack(side="right", fill="y")
            self._scroll_packed = True
        elif not need and self._scroll_packed:
            self._scroll.pack_forget()
            self._scroll_packed = False

    def _on_canvas_cfg(self, event):
        self._sync_inner_width(event.width)
        if event.height != self._last_h:
            self._last_h = event.height
            if self._content_h > 0:
                self._toggle_scrollbar(event.height)
            else:
                self._sync_scrollregion()

    def _sync_scrollregion(self, _event=None):
        if not self._canvas.winfo_exists():
            return
        bbox = self._canvas.bbox("all")
        if bbox:
            self._canvas.configure(scrollregion=bbox)
            self._content_h = bbox[3] - bbox[1]
            self._toggle_scrollbar()

    def _on_yscroll(self, lo, hi):
        self._scroll.set(lo, hi)

    @property
    def body(self) -> tk.Frame:
        return self._inner

    def clear(self) -> None:
        self._plain_text = ""
        for child in self._inner.winfo_children():
            child.destroy()
        self._canvas.yview_moveto(0)
        self._sync_scrollregion()

    def set_plain_text(self, text: str) -> None:
        self._plain_text = text

    def get(self, _start="1.0", _end="end") -> str:
        return self._plain_text

    def yview_scroll(self, number: int, what: str = "units") -> None:
        if self._scroll_packed:
            self._scroller.scroll(int(number), what)

    def yview_moveto(self, frac: float) -> None:
        self._scroller.moveto(frac, immediate=True)


_PLAYBACK_SPEEDS = ("0.25x", "0.5x", "1.0x")
_STATUS_ICON_PX = 16
_VIDEO_DEBUFF_PX = 28
_ICON_INDEXES: dict[str, dict[str, str]] | None = None


def _speed_factor(label: str) -> float:
    try:
        return max(0.1, float(str(label).rstrip("x")))
    except ValueError:
        return 1.0


def _fmt_num(value) -> str:
    if value is None:
        return "-"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


_DEBUFF_HOVER_R = 14
_HIT_HOVER_X = 8


def timeline_marker_text(markers, x: float, y: float) -> str | None:
    """Text for the timeline marker under the pointer. Debuff diamonds win over hit lines."""
    names = []
    for marker in markers:
        if marker.get("kind") != "debuff":
            continue
        dx = float(marker["x"]) - x
        dy = float(marker["y"]) - y
        if dx * dx + dy * dy <= _DEBUFF_HOVER_R * _DEBUFF_HOVER_R:
            name = marker.get("text") or ""
            if name and name not in names:
                names.append(name)
    if names:
        return ", ".join(names)

    best = None
    best_dx = None
    for marker in markers:
        if marker.get("kind") != "hit":
            continue
        if y < float(marker["y0"]) - 6 or y > float(marker["y1"]) + 6:
            continue
        dx = abs(float(marker["x"]) - x)
        if dx <= _HIT_HOVER_X and (best_dx is None or dx < best_dx):
            best = marker.get("text") or ""
            best_dx = dx
    return best or None


def _marker_debuff_text(ev: dict) -> str:
    name = str(ev.get("name") or "").strip() or "Debuff"
    extra = []
    if ev.get("magnitude_flat") is not None:
        extra.append(f"{ev['magnitude_flat']} stacks")
    if ev.get("magnitude_percent") is not None:
        extra.append(f"{ev['magnitude_percent']}%")
    if extra:
        return f"{name} ({', '.join(extra)})"
    return name


def _marker_hit_text(chunk: dict) -> str:
    parts = []
    if chunk.get("shield_delta"):
        parts.append(f"{_fmt_num(abs(int(chunk['shield_delta'])))} ES")
    if chunk.get("ward_delta"):
        parts.append(f"{_fmt_num(abs(int(chunk['ward_delta'])))} Ward")
    if chunk.get("life_delta"):
        parts.append(f"{_fmt_num(abs(int(chunk['life_delta'])))} Life")
    size = ", ".join(parts)
    if not size:
        size = f"{_fmt_num(abs(int(chunk.get('ehp_delta') or 0)))} EHP"
    pct = chunk.get("ehp_pct")
    if pct:
        return f"{size} ({float(pct):.1f}% EHP)"
    return size


def debuffs_active_at(entry: dict | None, t_rel: float) -> list[str]:
    """Debuff names on the player at a replay time.

    A debuff shows from when it appears until it drops. One that is still on at
    the end, with no appear event in the clip, stays visible the whole time.
    """
    if not entry:
        return []
    changes = []
    for ev in entry.get("events") or ():
        if not isinstance(ev, dict):
            continue
        kind = ev.get("kind")
        if kind not in ("debuff_gained", "debuff_expired", "debuff_updated"):
            continue
        name = str(ev.get("name") or "").strip()
        if not name:
            continue
        try:
            when = float(ev["t_rel"])
        except (KeyError, TypeError, ValueError):
            continue
        changes.append((when, kind, name))
    changes.sort(key=lambda item: item[0])

    first_event: dict[str, str] = {}
    for _when, kind, name in changes:
        first_event.setdefault(name, kind)

    active: list[str] = []
    seen: set[str] = set()
    for name, kind in first_event.items():
        if kind != "debuff_gained" and name not in seen:
            active.append(name)
            seen.add(name)
    for debuff in entry.get("debuffs") or ():
        if not isinstance(debuff, dict):
            continue
        name = str(debuff.get("name") or "").strip()
        if not name or name in first_event or name in seen:
            continue
        if debuff.get("active_at_end", True):
            active.append(name)
            seen.add(name)

    shown = list(active)
    for when, kind, name in changes:
        if when > t_rel + 1e-4:
            break
        if kind in ("debuff_gained", "debuff_updated"):
            if name not in shown:
                shown.append(name)
        elif kind == "debuff_expired":
            shown = [item for item in shown if item != name]
    return shown


_VIDEO_RESOURCE_BARS = (
    ("life", "max_life", "#ff2a22", "#2a1214"),
    ("shield", "max_shield", "#5ce1ff", "#102428"),
    ("ward", "max_ward", "#74a9ff", "#141a2a"),
)


_VIDEO_BAR_OUTLINES = {
    "life": "#6e2424",
    "shield": "#255d6b",
    "ward": "#2f4570",
}


def _positive_number(value) -> bool:
    try:
        return value is not None and float(value) > 0
    except (TypeError, ValueError):
        return False


def replay_resource_bars(curve) -> list[tuple[str, str, str, str]]:
    """Life, Energy Shield, and Ward bars to draw, from the bottom up.

    Life is omitted for 1/1 Chaos Inoculation characters (including the 0/1 death
    sample). Energy Shield and Ward are included only when present.
    """
    points = [point for point in (curve or ()) if isinstance(point, dict)]
    life_samples = [
        point for point in points
        if point.get("life") is not None or point.get("max_life") is not None
    ]
    life_locked = bool(life_samples) and all(
        point.get("max_life") == 1 and point.get("life") in (0, 1, None)
        for point in life_samples
    )
    shown = []
    for cur_key, max_key, fill, track in _VIDEO_RESOURCE_BARS:
        if cur_key == "life":
            if life_locked or not life_samples:
                continue
        elif not any(
            _positive_number(point.get(cur_key)) or _positive_number(point.get(max_key))
            for point in points
        ):
            continue
        shown.append((cur_key, max_key, fill, track))
    return shown


def _icon_match_keys(name: str) -> tuple[str, ...]:
    spaced = " ".join(str(name).replace("_", " ").split()).casefold()
    plain = spaced.replace("'", "").replace("’", "")
    if plain and plain != spaced:
        return (spaced, plain)
    return (spaced,) if spaced else ()


def _remember_icon(index: dict[str, str], stem: str, path: str) -> None:
    for key in _icon_match_keys(stem):
        index.setdefault(key, path)


def _index_icon_dir(directory: str) -> dict[str, str]:
    index: dict[str, str] = {}
    if not directory:
        return index
    if is_asset_uri(directory):
        for filename in list_packed_dir(directory):
            if str(filename).casefold().endswith(".png"):
                _remember_icon(index, str(filename)[:-4], asset_join(directory, filename))
        return index
    if not os.path.isdir(directory):
        return index
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_file() and entry.name.casefold().endswith(".png"):
                    _remember_icon(index, entry.name[:-4], entry.path)
    except OSError:
        return index
    return index


def _status_icon_indexes() -> dict[str, dict[str, str]]:
    global _ICON_INDEXES
    if _ICON_INDEXES is None:
        skills: dict[str, str] = {}
        for directory in BUNDLED_ICON_DIRS:
            for key, path in _index_icon_dir(directory).items():
                skills.setdefault(key, path)
        buff_dir, _buff_list = EFFECT_CATALOGS["buffs"]
        debuff_dir, _debuff_list = EFFECT_CATALOGS["debuffs"]
        _ICON_INDEXES = {
            "skills": skills,
            "buffs": _index_icon_dir(buff_dir),
            "debuffs": _index_icon_dir(debuff_dir),
        }
    return _ICON_INDEXES


def _status_icon_path(kind: str, name: str) -> str | None:
    index = _status_icon_indexes().get(kind) or {}
    lookup = _skill_name_key(name) if kind == "skills" else name
    for key in _icon_match_keys(lookup):
        path = index.get(key)
        if path:
            return path
    return None


def _debuff_detail(debuff: dict) -> str:
    mags = []
    if debuff.get("magnitude_flat") is not None:
        mags.append(f"{debuff['magnitude_flat']} stacks")
    if debuff.get("magnitude_percent") is not None:
        mags.append(f"{debuff['magnitude_percent']}%")
    mag_s = f" ({', '.join(mags)})" if mags else ""
    dts = f" [{', '.join(debuff['damage_types'])}]" if debuff.get("damage_types") else ""
    return f"{debuff.get('name', '')}{mag_s}{dts}"


class DeathRecapWindow:
    """Interactive VaalAuras Death Recap & Replay Viewer window."""

    def __init__(self, parent, store: DeathRecapStore, *, theme=None,
                 style_title_bar=None, on_close=None, initial_id: str | None = None):
        self.parent = parent
        self.store = store
        self.theme = theme or get_app_theme()
        self._style_title_bar = style_title_bar
        self._on_close = on_close

        self._entries: list[dict] = []
        self._filtered: list[dict] = []
        self._selected_id: str | None = initial_id
        self._selected_entry: dict | None = None
        self._frames: list[tuple[float, bytes]] = []
        self._frame_photos: dict[int, object] = {}
        self._current_frame_idx: int = 0
        self._playhead_t: float = 0.0
        self._playing: bool = False
        self._play_after_id: str | None = None
        self._view_mode = "recap"  # "recap" | "analytics"
        self._curve_bounds: tuple[float, float, int, int, int, int] | None = None
        self._timeline_markers: list[dict] = []
        self._timeline_drag = False
        self._timeline_tip_state: tuple[int, int, str] | None = None
        self._replay_bars: list[tuple[str, str, str, str]] = []
        self._nameplate_photo = None
        self._panel_photo = None
        self._status_photos: dict[tuple[str, str, int], object] = {}
        self._video_debuff_photos: list = []
        self._list_row_widgets: dict[str, tk.Frame] = {}

        t = self.theme
        self.win = tk.Toplevel(parent, bg=t.bg)
        self.win.title("VaalAuras - Death Recap & Replay")
        win_w = min(1240, max(980, self.win.winfo_screenwidth() - 40))
        win_h = min(800, max(640, self.win.winfo_screenheight() - 120))
        self.win.geometry(f"{win_w}x{win_h}")
        self.win.minsize(960, 640)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        apply_dark_titlebar(self.win, self.theme)
        if callable(self._style_title_bar):
            try:
                self._style_title_bar(self.win)
            except Exception:
                pass
        self.win.after_idle(lambda: apply_dark_titlebar(self.win, self.theme) if self.win.winfo_exists() else None)

        self._view_mode_var = tk.StringVar(master=self.win, value="recap")
        self._filter_kind = tk.StringVar(master=self.win, value="All")
        self._filter_char = tk.StringVar(master=self.win, value="All characters")
        self._speed_var = tk.StringVar(master=self.win, value="0.5x")
        self._status_var = tk.StringVar(master=self.win, value="")

        self._build_layout()
        self.win.bind("<MouseWheel>", self._on_window_wheel)
        self.win.bind("<Button-4>", self._on_window_wheel)
        self.win.bind("<Button-5>", self._on_window_wheel)
        self.win.bind("<space>", self._on_space_key)
        self.win.bind("<Left>", lambda _e: self.step_frame(-1))
        self.win.bind("<Right>", lambda _e: self.step_frame(1))
        self.win.bind("<Escape>", lambda _e: self.close())

        self.refresh(select_id=initial_id)

    def exists(self) -> bool:
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def lift(self) -> None:
        if self.exists():
            self.win.deiconify()
            apply_dark_titlebar(self.win, self.theme)
            self.win.lift()
            self.win.focus_force()

    def close(self) -> None:
        self._stop_playback()
        self._frame_photos.clear()
        self._status_photos.clear()
        self._video_debuff_photos.clear()
        self._nameplate_photo = None
        self._panel_photo = None
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except tk.TclError:
            pass
        if callable(self._on_close):
            self._on_close()

    def _btn(self, parent, text: str, command, *, primary: bool = False, compact: bool = True, ghost: bool = False, accent_tint: str | None = None):
        return RoundedButton(
            parent, text, command, self.theme,
            primary=primary, compact=compact, ghost=ghost, accent_tint=accent_tint,
            radius=7, font_size=8 if compact else 9,
            padx=9 if compact else 12, pady=4 if compact else 6,
            outer_bg=parent.cget("bg"),
        )

    def _prompt(self, title: str, message: str, *, confirm: bool = False, error: bool = False) -> bool:
        """Themed stand-in for a native message box, centered on this window."""
        t = self.theme
        result = {"value": False}
        dialog = tk.Toplevel(self.win, bg=t.panel)
        dialog.withdraw()
        dialog.transient(self.win)
        dialog.title(title)
        dialog.resizable(False, False)

        def finish(value: bool) -> None:
            result["value"] = value
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        dialog.bind("<Escape>", lambda _event: finish(False))
        body = tk.Frame(dialog, bg=t.panel, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        tk.Label(
            body, text=title, bg=t.panel, fg=t.red if error else t.accent_hi,
            font=("Segoe UI", 11, "bold"), anchor="w",
        ).pack(anchor="w")
        tk.Label(
            body, text=message, bg=t.panel, fg=t.text, font=("Segoe UI", 9),
            wraplength=360, justify="left", anchor="w",
        ).pack(anchor="w", pady=(6, 0))
        actions = tk.Frame(body, bg=t.panel)
        actions.pack(anchor="e", pady=(14, 0))
        if confirm:
            yes_btn = self._btn(actions, "Yes", lambda: finish(True), primary=True)
            no_btn = self._btn(actions, "No", lambda: finish(False))
            yes_btn.pack(side="left")
            no_btn.pack(side="left", padx=(6, 0))
            focused = yes_btn
            dialog.bind("<Return>", lambda _event: finish(True))
        else:
            ok_btn = self._btn(actions, "OK", lambda: finish(True), primary=True)
            ok_btn.pack(side="left")
            focused = ok_btn
            dialog.bind("<Return>", lambda _event: finish(True))
        dialog.update_idletasks()
        width = max(dialog.winfo_reqwidth(), 320)
        height = dialog.winfo_reqheight()
        x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - width) // 2)
        y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - height) // 2)
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        if callable(self._style_title_bar):
            try:
                self._style_title_bar(dialog)
            except Exception:
                pass
        dialog.deiconify()
        apply_dark_titlebar(dialog, self.theme)
        dialog.lift()
        try:
            dialog.grab_set()
        except tk.TclError:
            pass
        focused.focus_set()
        self.win.wait_window(dialog)
        return bool(result["value"])

    def _install_theme_chrome(self) -> None:
        """Color menus, dropdowns, and scrollbars from the window's app theme.

        ttk builds each combobox menu as its own popdown. The clam theme leaves
        that frame and its scrollbar on the default light gray unless restyled.
        """
        t = self.theme
        style = ttk.Style(self.win)
        # Native vista drawing ignores these colors. Clam is the same theme the main window uses.
        try:
            if style.theme_use() != "clam":
                style.theme_use("clam")
        except tk.TclError:
            pass
        style.layout(
            "DeathRecap.Vertical.TScrollbar",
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
            "DeathRecap.Vertical.TScrollbar",
            background=t.panel_3,
            troughcolor=t.panel,
            arrowcolor=t.accent,
            bordercolor=t.panel_border,
            lightcolor=t.panel_3,
            darkcolor=t.panel_3,
            gripcount=0,
            width=8,
            relief="flat",
        )
        style.map("DeathRecap.Vertical.TScrollbar", background=[("pressed", t.accent_hi), ("active", t.panel_border)])
        style.configure(
            "DeathRecap.TCombobox",
            fieldbackground=t.panel_2,
            background=t.panel_3,
            foreground=t.text,
            arrowcolor=t.accent,
            bordercolor=t.line,
            lightcolor=t.panel_2,
            darkcolor=t.panel_2,
            padding=(8, 5),
        )
        style.map(
            "DeathRecap.TCombobox",
            fieldbackground=[("disabled", t.panel_2), ("readonly", t.panel_2)],
            background=[("disabled", t.panel_2)],
            foreground=[("disabled", t.muted), ("readonly", t.text)],
            arrowcolor=[("disabled", t.muted)],
            selectbackground=[("readonly", t.panel_2)],
            selectforeground=[("readonly", t.text)],
            bordercolor=[("focus", t.accent), ("disabled", t.line), ("readonly", t.line)],
        )
        style.configure(
            "DeathRecap.ComboboxPopdownFrame",
            background=t.panel_2,
            bordercolor=t.panel_border,
            lightcolor=t.panel_2,
            darkcolor=t.panel_2,
            relief="flat",
            borderwidth=1,
        )
        spec = str(self.win)
        for option, value in (
            ("background", t.panel_2),
            ("foreground", t.text),
            ("activeBackground", t.primary),
            ("activeForeground", t.primary_fg),
            ("disabledForeground", t.muted),
            ("selectColor", t.accent),
            ("relief", "flat"),
            ("borderWidth", 0),
            ("font", "{Segoe UI} 9"),
        ):
            self.win.option_add(f"{spec}*Menu.{option}", value)
        for option, value in (
            ("background", t.panel_2),
            ("foreground", t.text),
            ("selectBackground", t.primary),
            ("selectForeground", t.primary_fg),
            ("highlightThickness", 0),
            ("highlightBackground", t.panel_2),
            ("relief", "flat"),
            ("borderWidth", 0),
            ("selectBorderWidth", 0),
            ("font", "{Segoe UI} 9"),
        ):
            self.win.option_add(f"{spec}*Listbox.{option}", value)
            self.win.option_add(f"{spec}*Menu*Listbox.{option}", value)

    def _attach_combo(self, combo: ttk.Combobox) -> ttk.Combobox:
        combo.configure(postcommand=lambda c=combo: self._skin_combo_popdown(c))
        self._skin_combo_popdown(combo)
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            combo.bind(sequence, lambda event, widget=combo: self._on_combo_wheel(event, widget))
        return combo

    def _skin_combo_popdown(self, combo: ttk.Combobox) -> None:
        t = self.theme
        try:
            popdown = combo.tk.eval(f"ttk::combobox::PopdownWindow {combo}")
        except tk.TclError:
            return
        frame = f"{popdown}.f"
        listbox = f"{frame}.l"
        scrollbar = f"{frame}.sb"
        try:
            combo.tk.call(popdown, "configure", "-background", t.panel_border)
            combo.tk.call(frame, "configure", "-style", "DeathRecap.ComboboxPopdownFrame")
            combo.tk.call(scrollbar, "configure", "-style", "DeathRecap.Vertical.TScrollbar")
            combo.tk.call(
                listbox, "configure",
                "-background", t.panel_2,
                "-foreground", t.text,
                "-selectbackground", t.primary,
                "-selectforeground", t.primary_fg,
                "-highlightthickness", 0,
                "-highlightbackground", t.panel_2,
                "-relief", "flat",
                "-borderwidth", 0,
                "-selectborderwidth", 0,
                "-activestyle", "none",
                "-font", "{Segoe UI} 9",
            )
        except tk.TclError:
            return

    def _wheel_notches(self, event) -> int:
        number = getattr(event, "num", None)
        if number == 4:
            return -1
        if number == 5:
            return 1
        delta = getattr(event, "delta", 0) or 0
        if delta == 0:
            return 0
        return -1 if delta > 0 else 1

    def _pointer_widget(self, event):
        try:
            return self.win.winfo_containing(event.x_root, event.y_root)
        except tk.TclError:
            return None

    def _widget_is_under(self, widget, ancestor) -> bool:
        while widget is not None:
            if widget == ancestor:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _scroll_under_pointer(self, event) -> bool:
        notches = self._wheel_notches(event)
        if not notches:
            return False
        widget = self._pointer_widget(event)
        while widget is not None:
            if widget in (self._list_canvas, self._list_inner, getattr(self, "_list_scroll", None)):
                scroller = getattr(self, "_list_scroller", None)
                if scroller is not None:
                    scroller.scroll(notches, "units")
                return True
            if isinstance(widget, tk.Text):
                # Delivered to the text itself: its own binding already scrolled.
                if getattr(event, "widget", None) is widget:
                    return False
                widget.yview_scroll(notches * 3, "units")
                return True
            for card, text in (
                (getattr(self, "_hits_card", None), getattr(self, "_hits_text", None)),
                (getattr(self, "_audit_card", None), getattr(self, "_audit_text", None)),
            ):
                if card is not None and text is not None and self._widget_is_under(widget, card):
                    text.yview_scroll(notches * 3, "units")
                    return True
            widget = getattr(widget, "master", None)
        return False

    def _on_window_wheel(self, event):
        if self._scroll_under_pointer(event):
            return "break"
        return None

    def _on_combo_wheel(self, event, combo):
        pointer = self._pointer_widget(event)
        popdown = f"{combo}.popdown"
        pointer_name = "" if pointer is None else str(pointer)
        over_combo = pointer is not None and self._widget_is_under(pointer, combo)
        over_menu = pointer_name == popdown or pointer_name.startswith(popdown + ".")
        if over_combo or over_menu:
            return None
        self._scroll_under_pointer(event)
        return "break"

    def _build_layout(self) -> None:
        t = self.theme
        self._install_theme_chrome()
        top = tk.Frame(self.win, bg=t.panel, padx=16, pady=10,
                       highlightthickness=0, bd=0)
        top.pack(fill="x")
        tk.Frame(self.win, bg=t.line, height=1).pack(fill="x")

        logo_img = load_theme_logo_icon(t.name, 26)
        if logo_img is not None and ImageTk is not None:
            self._header_logo_ph = ImageTk.PhotoImage(logo_img, master=self.win)
            tk.Label(top, image=self._header_logo_ph, bg=t.panel, bd=0).pack(side="left", padx=(0, 8))

        tk.Label(
            top, text="Death Recap", bg=t.panel, fg=t.accent_hi,
            font=("Segoe UI", 15, "bold"),
        ).pack(side="left")

        mode_seg = SegmentedControl(
            top,
            self._view_mode_var,
            (("recap", "Recap & replay"), ("analytics", "Build analytics")),
            t,
            command=lambda: self._set_view_mode(self._view_mode_var.get()),
            compact=True,
            equal_width=False,
            primary_active=True,
            bg=t.panel_2,
            outer_bg=t.panel,
        )
        mode_seg.pack(side="left", padx=(18, 0))

        right_top = tk.Frame(top, bg=t.panel)
        right_top.pack(side="right")
        tk.Label(
            right_top, textvariable=self._status_var, bg=t.panel, fg=t.muted,
            font=("Segoe UI", 8), padx=4,
        ).pack(side="left", padx=(0, 10))
        self._btn(right_top, "Refresh", lambda: self.refresh(select_id=self._selected_id)).pack(side="left")

        main = tk.Frame(self.win, bg=t.bg)
        main.pack(fill="both", expand=True, padx=14, pady=12)

        # Left rounded sidebar: pill filters + history list + subtle bottom actions
        sidebar = RoundedFrame(
            main, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=10, pady=10,
        )
        sidebar.configure(width=286)
        sidebar.pack(side="left", fill="y", padx=(0, 12))
        sidebar.pack_propagate(False)

        filter_box = tk.Frame(sidebar, bg=t.panel)
        filter_box.pack(fill="x", pady=(0, 8))
        SegmentedControl(
            filter_box,
            self._filter_kind,
            (("All", "All"), ("Deaths", "Deaths"), ("Near-Deaths", "Near")),
            t,
            command=self._apply_filters,
            compact=True,
            bg=t.panel_2,
            outer_bg=t.panel,
        ).pack(fill="x", pady=(0, 8))

        self._char_cb = RoundedDropdown(
            filter_box, self._filter_char, ("All characters",), t,
            command=self._apply_filters, bg=t.panel_2, outer_bg=t.panel,
            font_size=8, min_width=240, height=28, fill_x=True,
        )
        self._char_cb.pack(fill="x")

        list_wrap = tk.Frame(sidebar, bg=t.panel)
        list_wrap.pack(fill="both", expand=True, pady=(2, 8))
        self._list_canvas = tk.Canvas(
            list_wrap, bg=t.panel, highlightthickness=0, bd=0, yscrollincrement=24,
        )
        self._list_scroll = ttk.Scrollbar(
            list_wrap, orient="vertical", style="DeathRecap.Vertical.TScrollbar",
        )
        self._list_scroller = SmoothCanvasScroller(self._list_canvas, self._list_scroll)
        self._list_scroll_packed = False
        self._list_content_h = 0

        def _toggle_list_sb(view_h: int | None = None):
            if not self._list_canvas.winfo_exists():
                return
            vh = self._list_canvas.winfo_height() if view_h is None else view_h
            need = self._list_content_h > max(10, vh + 2)
            if need and not self._list_scroll_packed:
                self._list_scroll.pack(side="right", fill="y")
                self._list_scroll_packed = True
            elif not need and self._list_scroll_packed:
                self._list_scroll.pack_forget()
                self._list_scroll_packed = False

        def _sync_list_scroll(_e=None):
            if not self._list_canvas.winfo_exists():
                return
            bbox = self._list_canvas.bbox("all")
            if bbox:
                self._list_canvas.configure(scrollregion=bbox)
                self._list_content_h = bbox[3] - bbox[1]
                _toggle_list_sb()

        self._list_canvas.configure(yscrollcommand=self._list_scroll.set)
        self._list_canvas.pack(side="left", fill="both", expand=True)
        self._list_inner = tk.Frame(self._list_canvas, bg=t.panel)
        self._list_win_id = self._list_canvas.create_window((0, 0), window=self._list_inner, anchor="nw")
        self._list_last_w = 0
        self._list_last_h = 0
        self._list_inner.bind("<Configure>", _sync_list_scroll)

        def _sync_list_w(width: int | None = None):
            if not self._list_canvas.winfo_exists() or not self._list_inner.winfo_exists():
                return
            w = self._list_canvas.winfo_width() if width is None else int(width)
            if w > 1 and (w != self._list_last_w or self._list_inner.winfo_width() != w):
                self._list_last_w = w
                self._list_canvas.itemconfigure(self._list_win_id, width=w)

        def _on_list_cfg(e):
            _sync_list_w(e.width)
            if e.height != self._list_last_h:
                self._list_last_h = e.height
                if self._list_content_h > 0:
                    _toggle_list_sb(e.height)
                else:
                    _sync_list_scroll()

        self._list_inner.bind("<Map>", lambda _e: _sync_list_w(), add="+")
        self._list_canvas.bind("<Configure>", _on_list_cfg)
        self._list_canvas.bind("<Map>", lambda _e: _sync_list_w(), add="+")

        side_foot = tk.Frame(sidebar, bg=t.panel)
        side_foot.pack(fill="x")
        self._delete_btn = self._btn(side_foot, "Delete", self._delete_selected)
        self._delete_btn.pack(side="left")
        self._btn(side_foot, "Clear all", self._clear_all, ghost=True).pack(side="right")

        # Right content container: switches between Recap stage and Analytics stage
        self._stage_wrap = tk.Frame(main, bg=t.bg)
        self._stage_wrap.pack(side="left", fill="both", expand=True)

        self._recap_stage = tk.Frame(self._stage_wrap, bg=t.bg)
        self._analytics_stage = RoundedFrame(
            self._stage_wrap, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=14, pady=12,
        )
        self._build_recap_stage(self._recap_stage)
        self._build_analytics_stage(self._analytics_stage)
        self._recap_stage.pack(fill="both", expand=True)

    def _build_recap_stage(self, parent) -> None:
        t = self.theme

        # 1. Top Context Banner Card
        self._detail_head = RoundedFrame(
            parent, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=12, pady=8,
        )
        self._detail_head.pack(fill="x", pady=(0, 10))
        head_left = tk.Frame(self._detail_head, bg=t.panel)
        head_left.pack(side="left", fill="x", expand=True)
        self._head_kind_pill = make_rounded_pill_label(
            head_left, "FATAL",
            bg=mix_hex(t.panel, t.red, 0.25), fg=t.red, border=mix_hex(t.panel, t.red, 0.62),
            outer_bg=t.panel, font_size=8, bold=True, padx=8, pady=2, radius=5,
        )
        self._head_kind_pill.pack(side="left", padx=(0, 10))
        self._head_title = tk.Label(
            head_left, text="No death recaps recorded yet",
            bg=t.panel, fg=t.text, font=("Segoe UI", 11, "bold"), anchor="w",
        )
        self._head_title.pack(side="left")
        self._head_zone_pill = make_rounded_pill_label(
            head_left, "",
            bg=mix_hex(t.panel, t.accent, 0.16), fg=t.accent_hi, border=mix_hex(t.panel, t.accent, 0.48),
            outer_bg=t.panel, font_size=8, bold=True, padx=9, pady=2, capsule=True,
        )

        head_right = tk.Frame(self._detail_head, bg=t.panel)
        head_right.pack(side="right")
        self._head_metrics_wrap = tk.Frame(head_right, bg=t.panel)
        self._head_metrics_wrap.pack(side="left")
        self._view_panel_btn = self._btn(head_right, "PoE2 snapshot", self._open_panel_snapshot)
        self._view_panel_btn.pack(side="left", padx=(6, 0))
        self._view_panel_btn.configure(state="disabled")
        self._head_badges = tk.Label(head_right, text="", bg=t.panel, fg=t.muted, font=("Segoe UI", 8))

        # 2. Middle row: Replay Card (left) + Damage Breakdown Card (right)
        mid = tk.Frame(parent, bg=t.bg)
        mid.pack(fill="x", pady=(0, 10))

        video_card = RoundedFrame(
            mid, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=10, pady=10,
        )
        video_card.pack(side="left", fill="y", padx=(0, 10))

        video_well = RoundedFrame(
            video_card, bg="#09080c", border=t.line, outer_bg=t.panel,
            radius=8, padx=2, pady=2,
        )
        video_well.pack()
        self._video_canvas = tk.Canvas(
            video_well, width=528, height=272, bg="#09080c",
            highlightthickness=0, bd=0,
        )
        self._video_canvas.pack()

        ctrl = tk.Frame(video_card, bg=t.panel)
        ctrl.pack(fill="x", pady=(8, 0))
        self._play_btn = self._btn(ctrl, "▶  Play", self.toggle_play, primary=True)
        self._play_btn.pack(side="left", padx=(0, 5))
        self._btn(ctrl, "◀ -1f", lambda: self.step_frame(-1)).pack(side="left", padx=(0, 4))
        self._btn(ctrl, "+1f ▶", lambda: self.step_frame(1)).pack(side="left", padx=(0, 6))
        self._btn(ctrl, "Fatal hit", self._jump_fatal, accent_tint=t.red).pack(side="left", padx=(0, 6))

        speed_cb = RoundedDropdown(
            ctrl, self._speed_var, _PLAYBACK_SPEEDS, t,
            bg=t.panel_2, outer_bg=t.panel, font_size=8, min_width=58, height=28,
        )
        speed_cb.pack(side="left", padx=(0, 6))

        self._btn(ctrl, "PNG", self._export_png).pack(side="right", padx=(4, 0))
        self._btn(ctrl, "GIF", self._export_gif).pack(side="right")
        self._frame_readout = tk.Label(video_card, text="", bg=t.panel, fg=t.muted, font=("Segoe UI", 8))

        # Right side of middle row: Damage breakdown + Top damage sources
        poe_card = RoundedFrame(
            mid, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=12, pady=10,
        )
        poe_card.pack(side="left", fill="both", expand=True)

        poe_top = tk.Frame(poe_card, bg=t.panel)
        poe_top.pack(fill="x", pady=(0, 6))
        tk.Label(poe_top, text="Damage breakdown", bg=t.panel, fg=t.text,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        self._poe_meta = tk.Label(
            poe_top, text="", bg=t.panel, fg=t.muted, font=("Segoe UI", 8, "bold"), anchor="e",
        )
        self._poe_meta.pack(side="right")

        self._damage_bars_canvas = tk.Canvas(
            poe_card, height=156, bg=t.panel, highlightthickness=0, bd=0,
        )
        self._damage_bars_canvas.pack(fill="x")
        self._dmg_last_size = (0, 0)
        self._dmg_resize_job = None

        def _on_dmg_cfg(e):
            sz = (e.width, e.height)
            if sz == self._dmg_last_size or not self._selected_entry:
                return
            self._dmg_last_size = sz
            if not self._damage_bars_canvas.winfo_viewable():
                self._render_poe_damage_card()
                return
            if self._dmg_resize_job is not None:
                try:
                    self._damage_bars_canvas.after_cancel(self._dmg_resize_job)
                except tk.TclError:
                    pass
            self._dmg_resize_job = self._damage_bars_canvas.after(60, lambda: (
                setattr(self, "_dmg_resize_job", None),
                self._render_poe_damage_card() if (self._selected_entry and self._damage_bars_canvas.winfo_exists()) else None,
            ))

        self._damage_bars_canvas.bind("<Configure>", _on_dmg_cfg)

        self._sources_header = tk.Label(
            poe_card, text="TOP DAMAGE SOURCES", bg=t.panel, fg=t.muted,
            font=("Segoe UI", 7, "bold"), anchor="w",
        )
        self._sources_header.pack(fill="x", pady=(8, 4))
        self._sources_wrap = tk.Frame(poe_card, bg=t.panel)
        self._sources_wrap.pack(fill="x")
        self._attackers_lbl = tk.Label(poe_card, text="", bg=t.panel, fg=t.text, font=("Segoe UI", 8))

        self._nameplate_lbl = tk.Label(poe_card, bg=t.panel, bd=0)
        self._nameplate_lbl.pack(fill="x", pady=(4, 0))

        # 3. Resource Timeline Card
        graph_card = RoundedFrame(
            parent, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=12, pady=8,
        )
        graph_card.pack(fill="x", pady=(0, 10))

        g_head = tk.Frame(graph_card, bg=t.panel)
        g_head.pack(fill="x")
        tk.Label(
            g_head, text="Resource Timeline",
            bg=t.panel, fg=t.text, font=("Segoe UI", 10, "bold"),
        ).pack(side="left")
        legend = tk.Frame(g_head, bg=t.panel)
        legend.pack(side="right")
        for sym, sym_col, lbl_txt in (
            ("━", "#ff3b38", "Life"),
            ("━", "#5ce1ff", "ES"),
            ("━", "#9480ff", "Ward"),
            ("━", "#3a8dff", "Mana"),
            ("▼", "#ff5544", "Hit"),
            ("◆", "#e59a3c", "Debuff"),
        ):
            tk.Label(legend, text=sym, bg=t.panel, fg=sym_col, font=("Segoe UI", 8, "bold")).pack(side="left", padx=(10, 3))
            tk.Label(legend, text=lbl_txt, bg=t.panel, fg=t.muted, font=("Segoe UI", 8)).pack(side="left")

        timeline_well = RoundedFrame(
            graph_card, bg="#0d0b0e", border=t.line, outer_bg=t.panel,
            radius=8, padx=3, pady=3,
        )
        timeline_well.pack(fill="x", pady=(6, 0))
        self._timeline_canvas = tk.Canvas(
            timeline_well, height=114, bg="#0d0b0e",
            highlightthickness=0, bd=0, cursor="sb_h_double_arrow",
        )
        self._timeline_canvas.pack(fill="x")
        self._timeline_canvas.bind("<Button-1>", self._on_timeline_press)
        self._timeline_canvas.bind("<B1-Motion>", self._on_timeline_drag)
        self._timeline_canvas.bind("<ButtonRelease-1>", self._on_timeline_release)
        self._timeline_canvas.bind("<Motion>", self._on_timeline_motion)
        self._timeline_canvas.bind("<Leave>", lambda _e: self._hide_timeline_tip())
        self._tl_last_size = (0, 0)
        self._tl_resize_job = None

        def _on_tl_cfg(e):
            sz = (e.width, e.height)
            if sz == self._tl_last_size:
                return
            self._tl_last_size = sz
            if not self._timeline_canvas.winfo_viewable():
                self._draw_timeline()
                return
            if self._tl_resize_job is not None:
                try:
                    self._timeline_canvas.after_cancel(self._tl_resize_job)
                except tk.TclError:
                    pass
            self._tl_resize_job = self._timeline_canvas.after(60, lambda: (
                setattr(self, "_tl_resize_job", None),
                self._draw_timeline() if self._timeline_canvas.winfo_exists() else None,
            ))

        self._timeline_canvas.bind("<Configure>", _on_tl_cfg)

        # 4. Bottom 2-column structured detail cards: Hits & active debuffs | Defense audit
        bottom = tk.Frame(parent, bg=t.bg)
        bottom.pack(fill="both", expand=True)
        bottom.columnconfigure(0, weight=1, uniform="dr_bottom")
        bottom.columnconfigure(1, weight=1, uniform="dr_bottom")
        bottom.rowconfigure(0, weight=1)

        self._hits_card = RoundedFrame(
            bottom, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=12, pady=10,
        )
        self._hits_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        hits_head = tk.Frame(self._hits_card, bg=t.panel)
        hits_head.pack(fill="x", pady=(0, 6))
        tk.Label(hits_head, text="Hits & active debuffs", bg=t.panel, fg=t.text,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        self._hits_count_lbl = tk.Label(hits_head, text="", bg=t.panel, fg=t.muted, font=("Segoe UI", 8))
        self._hits_count_lbl.pack(side="right")
        self._hits_text = _StructuredCardList(self._hits_card, t, bg=t.panel)
        self._hits_text.pack(fill="both", expand=True)

        self._audit_card = RoundedFrame(
            bottom, bg=t.panel, border=t.panel_border, outer_bg=t.bg,
            radius=10, padx=12, pady=10,
        )
        self._audit_card.grid(row=0, column=1, sticky="nsew")
        audit_head = tk.Frame(self._audit_card, bg=t.panel)
        audit_head.pack(fill="x", pady=(0, 6))
        tk.Label(audit_head, text="Defense audit", bg=t.panel, fg=t.text,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        self._audit_sub_lbl = tk.Label(audit_head, text="Missed mitigations", bg=t.panel, fg=t.muted, font=("Segoe UI", 8))
        self._audit_sub_lbl.pack(side="right")
        self._audit_text = _StructuredCardList(self._audit_card, t, bg=t.panel)
        self._audit_text.pack(fill="both", expand=True)

    def _build_analytics_stage(self, parent) -> None:
        t = self.theme
        wrap = tk.Frame(parent, bg=t.panel, padx=16, pady=14)
        wrap.pack(fill="both", expand=True)
        self._analytics_head = tk.Label(
            wrap, text="Build Weakness Analytics", bg=t.panel, fg=t.accent_hi,
            font=("Segoe UI", 12, "bold"), anchor="w",
        )
        self._analytics_head.pack(fill="x", pady=(0, 8))
        analytics_well = RoundedFrame(
            wrap, bg=t.panel_2, border=t.line, outer_bg=t.panel,
            radius=8, padx=4, pady=4,
        )
        analytics_well.pack(fill="x", pady=(0, 10))
        self._analytics_canvas = tk.Canvas(
            analytics_well, height=175, bg=t.panel_2, highlightthickness=0, bd=0,
        )
        self._analytics_canvas.pack(fill="x")
        self._ana_last_size = (0, 0)
        self._ana_resize_job = None

        def _on_ana_cfg(e):
            sz = (e.width, e.height)
            if sz == self._ana_last_size:
                return
            self._ana_last_size = sz
            if not self._analytics_canvas.winfo_viewable():
                self._render_analytics()
                return
            if self._ana_resize_job is not None:
                try:
                    self._analytics_canvas.after_cancel(self._ana_resize_job)
                except tk.TclError:
                    pass
            self._ana_resize_job = self._analytics_canvas.after(60, lambda: (
                setattr(self, "_ana_resize_job", None),
                self._render_analytics() if self._analytics_canvas.winfo_exists() else None,
            ))

        self._analytics_canvas.bind("<Configure>", _on_ana_cfg)
        self._analytics_text = self._make_scroll_text(wrap, font=("Segoe UI", 9), padx=12, pady=10, top_pad=0)

    def _set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        if hasattr(self, "_view_mode_var") and self._view_mode_var.get() != mode:
            self._view_mode_var.set(mode)
        if mode == "analytics":
            self._stop_playback()
            self._recap_stage.pack_forget()
            self._analytics_stage.pack(fill="both", expand=True)
            self._render_analytics()
        else:
            self._analytics_stage.pack_forget()
            self._recap_stage.pack(fill="both", expand=True)

    def refresh(self, *, select_id: str | None = None) -> None:
        self._entries = self.store.list_entries()
        chars = sorted({e.get("character", "") for e in self._entries if e.get("character")})
        self._char_cb.configure(values=("All characters", *chars))
        if self._filter_char.get() not in ("All characters", *chars):
            self._filter_char.set("All characters")
        self._apply_filters(prefer_id=select_id)
        if self._view_mode == "analytics":
            self._render_analytics()

    def _apply_filters(self, *, prefer_id: str | None = None) -> None:
        kind_filter = self._filter_kind.get()
        char_filter = self._filter_char.get()
        filtered = []
        for e in self._entries:
            k = e.get("kind", "death")
            if kind_filter == "Deaths" and k != "death":
                continue
            if kind_filter == "Near-Deaths" and k != "near_death":
                continue
            if char_filter != "All characters" and (e.get("character") or "") != char_filter:
                continue
            filtered.append(e)
        self._filtered = filtered
        n_deaths = sum(1 for e in filtered if e.get("kind", "death") != "near_death")
        n_near = sum(1 for e in filtered if e.get("kind") == "near_death")
        self._status_var.set(
            f"{len(filtered)} saved · {n_deaths} death{'s' if n_deaths != 1 else ''}, {n_near} near-death"
        )
        self._rebuild_sidebar_list()

        target_id = prefer_id or self._selected_id
        if target_id and any(e["id"] == target_id for e in self._filtered):
            self.select_entry(target_id)
        elif self._filtered:
            self.select_entry(self._filtered[0]["id"])
        else:
            self.select_entry(None)
        if self._view_mode == "analytics":
            self._render_analytics()

    def _rebuild_sidebar_list(self) -> None:
        t = self.theme
        for child in self._list_inner.winfo_children():
            child.destroy()
        self._list_row_widgets.clear()
        if not self._filtered:
            tk.Label(
                self._list_inner,
                text="No recaps match this filter.",
                bg=t.panel, fg=t.muted, font=("Segoe UI", 8), wraplength=245, justify="left",
                padx=12, pady=14,
            ).pack(anchor="w")
            return

        for entry in self._filtered:
            rid = entry["id"]
            is_near = entry.get("kind") == "near_death"
            active = rid == self._selected_id
            card_bg = mix_hex(t.panel_2, t.primary, 0.22) if active else t.panel_2
            card_rim = t.primary_border if active else t.line
            card = RoundedFrame(
                self._list_inner, bg=card_bg, border=card_rim, outer_bg=t.panel,
                radius=9, padx=10, pady=8, cursor="hand2",
            )
            card.pack(fill="x", pady=(6, 0))
            self._list_row_widgets[rid] = card

            top_line = tk.Frame(card, bg=card_bg)
            top_line.pack(fill="x")
            pat = pattern_from_entry(entry)
            if is_near:
                tag = "NEAR-DEATH"
                tag_accent = t.accent_hi
            else:
                short_pat = "DOT" if "dot" in pat.lower() or "bleed" in pat.lower() else ("ONE-SHOT" if "one" in pat.lower() else "BURST")
                tag = f"DEATH · {short_pat}"
                tag_accent = t.red
            pill = make_rounded_pill_label(
                top_line, tag,
                bg=mix_hex(card_bg, tag_accent, 0.24), fg=tag_accent,
                border=mix_hex(card_bg, tag_accent, 0.56), outer_bg=card_bg,
                font_size=7, bold=True, padx=6, pady=1, radius=4,
            )
            pill.pack(side="left")
            ts_lbl = tk.Label(
                top_line, text=entry.get("logged_at", "")[-8:], bg=card_bg, fg=t.muted,
                font=("Segoe UI", 7), anchor="e",
            )
            ts_lbl.pack(side="right")

            area = entry.get("area_name") or "Unknown area"
            lvl = f" (Lv {entry['area_level']})" if entry.get("area_level") else ""
            lbl1 = tk.Label(
                card, text=f"{area}{lvl}", bg=card_bg, fg=t.text,
                font=("Segoe UI", 9, "bold"), anchor="w",
            )
            lbl1.pack(fill="x", pady=(4, 2))

            bot_line = tk.Frame(card, bg=card_bg)
            bot_line.pack(fill="x")
            poe = entry.get("poe_summary")
            dom_text = f"-{_fmt_num(entry.get('total_ehp_lost'))} EHP"
            dom_col = t.accent_hi
            right_sub = ""
            if isinstance(poe, dict) and poe.get("total_damage") is not None:
                elems = poe.get("elements") or {}
                top_el = max(DAMAGE_ELEMENTS, key=lambda el: int(elems.get(el, 0) or 0), default=None)
                if top_el and int(elems.get(top_el, 0) or 0) > 0:
                    dom_text = f"{ELEMENT_LABELS[top_el]} {_fmt_num(poe['total_damage'])} dmg"
                    dom_col = ELEMENT_COLORS.get(top_el, t.accent_hi)
                else:
                    dom_text = f"{_fmt_num(poe['total_damage'])} dmg"
                bits = []
                if poe.get("hits_taken") is not None:
                    bits.append(f"{poe['hits_taken']} hits")
                if poe.get("window_seconds") is not None:
                    bits.append(f"{poe['window_seconds']:g}s")
                right_sub = " · ".join(bits)
            else:
                chunks = entry.get("chunks") or ()
                if chunks:
                    right_sub = f"{len(chunks)} hits"

            lbl2 = tk.Label(bot_line, text=dom_text, bg=card_bg, fg=dom_col, font=("Segoe UI", 8, "bold"), anchor="w")
            lbl2.pack(side="left")
            lbl3 = tk.Label(bot_line, text=right_sub, bg=card_bg, fg=t.muted, font=("Segoe UI", 7), anchor="e")
            lbl3.pack(side="right")

            for w in (card, top_line, pill, ts_lbl, lbl1, bot_line, lbl2, lbl3):
                w.bind("<Button-1>", lambda _e, target=rid: self.select_entry(target))

    def _highlight_selected_row(self) -> None:
        self._rebuild_sidebar_list()

    def select_entry(self, recap_id: str | None) -> None:
        self._stop_playback()
        self._timeline_drag = False
        self._hide_timeline_tip()
        self._selected_id = recap_id
        self._selected_entry = self.store.get_entry(recap_id) if recap_id else None
        self._replay_bars = replay_resource_bars((self._selected_entry or {}).get("curve") or ())
        self._frame_photos.clear()
        self._frames = self.store.load_replay(recap_id) if recap_id else []
        self._highlight_selected_row()

        t = self.theme
        for child in self._head_metrics_wrap.winfo_children():
            child.destroy()

        entry = self._selected_entry
        if entry is None:
            self._head_kind_pill.configure(text="EMPTY", bg=t.panel_2, fg=t.muted, border=t.line)
            self._head_title.configure(text="No death recap selected")
            self._head_zone_pill.pack_forget()
            self._head_badges.configure(text="")
            self._video_canvas.delete("all")
            self._video_canvas.create_text(
                264, 136, text="No replay loaded", fill=t.muted, font=("Segoe UI", 10),
            )
            self._poe_meta.configure(text="")
            self._damage_bars_canvas.delete("all")
            for w in self._sources_wrap.winfo_children():
                w.destroy()
            self._nameplate_lbl.configure(image="", text="")
            self._view_panel_btn.configure(state="disabled")
            self._timeline_canvas.delete("all")
            self._hits_text.clear()
            self._audit_text.clear()
            self._hits_count_lbl.configure(text="")
            return

        is_near = entry.get("kind") == "near_death"
        kind_col = t.accent_hi if is_near else t.red
        self._head_kind_pill.configure(
            text="NEAR-DEATH" if is_near else "FATAL",
            bg=mix_hex(t.panel, kind_col, 0.25), fg=kind_col, border=mix_hex(t.panel, kind_col, 0.62),
        )
        poe = entry.get("poe_summary") if isinstance(entry.get("poe_summary"), dict) else {}
        attackers = poe.get("attackers") or ()
        top_killer = str(attackers[0].get("name") or "").strip() if attackers else ""
        char = entry.get("character") or "Character"
        area = entry.get("area_name") or "Unknown Area"
        lvl = f"Lv {entry['area_level']}" if entry.get("area_level") else ""
        self._head_title.configure(text=top_killer or char)
        zone_txt = f"{area} · {lvl}" if lvl else area
        self._head_zone_pill.configure(text=zone_txt)
        if not self._head_zone_pill.winfo_manager():
            self._head_zone_pill.pack(side="left", padx=(10, 0))

        # Metric pills on right of top banner (bold bright number + muted unit label)
        metrics: list[tuple[str, str]] = []
        if poe.get("total_damage") is not None:
            metrics.append((_fmt_num(poe["total_damage"]), "dmg taken"))
        elif entry.get("total_ehp_lost"):
            metrics.append((f"-{_fmt_num(entry['total_ehp_lost'])}", "EHP"))
        if poe.get("window_seconds") is not None:
            metrics.append((f"{poe['window_seconds']:g} s", "window"))
        if poe.get("hits_taken") is not None:
            metrics.append((str(poe["hits_taken"]), "hits"))
        elif entry.get("chunks"):
            metrics.append((str(len(entry["chunks"])), "hits"))
        for val_txt, unit_txt in metrics:
            mp = RoundedFrame(
                self._head_metrics_wrap, bg=t.panel_2, border=t.line, outer_bg=t.panel,
                radius=6, padx=8, pady=3,
            )
            mp.pack(side="left", padx=(0, 6))
            tk.Label(mp, text=val_txt, bg=t.panel_2, fg=t.text, font=("Segoe UI", 8, "bold"), padx=0, bd=0).pack(side="left")
            tk.Label(mp, text=f" {unit_txt}", bg=t.panel_2, fg=t.muted, font=("Segoe UI", 8), padx=0, bd=0).pack(side="left")

        # Jump initially to the fatal hit frame (or last frame).
        if self._frames:
            target_t = float(entry.get("fatal_t_rel", 0.0))
            self._current_frame_idx = min(
                range(len(self._frames)), key=lambda i: abs(self._frames[i][0] - target_t),
            )
            self._playhead_t = self._frames[self._current_frame_idx][0]
        else:
            self._current_frame_idx = 0
            self._playhead_t = float(entry.get("fatal_t_rel", 0.0))

        self._render_video_frame()
        self._render_poe_damage_card()
        self._render_nameplate()
        self._draw_timeline()
        self._render_hits_and_audit()

    def _bind_wheel_scroll(self, widget, text: tk.Text) -> None:
        def on_wheel(event, target=text):
            notches = self._wheel_notches(event)
            if notches:
                target.yview_scroll(notches * 3, "units")
            return "break"

        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(sequence, on_wheel)

    def _make_scroll_text(
        self, parent, *, spacing1: int = 0, font=("Segoe UI", 8), padx: int = 8, pady: int = 6, top_pad: int = 5,
    ) -> tk.Text:
        t = self.theme
        body = RoundedFrame(
            parent, bg=t.panel_2, border=t.line, outer_bg=t.panel,
            radius=8, padx=4, pady=4,
        )
        body.pack(fill="both", expand=True, pady=(top_pad, 0))
        scroll = ttk.Scrollbar(body, orient="vertical", style="DeathRecap.Vertical.TScrollbar")
        text = tk.Text(
            body, wrap="word", height=7, padx=padx, pady=pady,
            **text_area_options(t, font=font, highlightthickness=0),
        )
        scroll.configure(command=text.yview)
        text.configure(yscrollcommand=scroll.set, spacing1=spacing1)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.configure(state="disabled")
        self._bind_wheel_scroll(text, text)
        self._bind_wheel_scroll(parent, text)
        self._bind_wheel_scroll(body, text)
        self._bind_wheel_scroll(scroll, text)
        return text

    def _set_text(self, widget: tk.Text, content: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", content)
        widget.configure(state="disabled")

    def _status_icon(self, kind: str, name: str, size: int = _STATUS_ICON_PX):
        key = (kind, " ".join(str(name).split()).casefold(), size)
        cached = self._status_photos.get(key)
        if cached is not None or key in self._status_photos:
            return cached
        photo = None
        path = _status_icon_path(kind, name) if ImageTk is not None else None
        if path:
            try:
                with open_asset_image(path) as source:
                    image = source.convert("RGBA")
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(image, master=self.win)
            except (OSError, ValueError, tk.TclError):
                photo = None
        self._status_photos[key] = photo
        return photo

    def _set_runs(self, widget: tk.Text, runs: list) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for run in runs:
            if isinstance(run, tuple):
                kind, name = run
                photo = self._status_icon(kind, name)
                if photo is not None:
                    widget.image_create("end", image=photo, padx=2)
            else:
                widget.insert("end", run)
        widget.configure(state="disabled")
        widget.yview_moveto(0)

    def _render_video_frame(self) -> None:
        c = self._video_canvas
        c.delete("all")
        cw, ch = 528, 272
        t = self.theme
        if not self._frames or ImageTk is None:
            c.create_text(
                cw // 2, ch // 2,
                text="Visual replay not recorded for this entry.\nEnable 'Record visual replay' in Settings -> Death Recap.",
                fill=t.muted, font=("Segoe UI", 9), justify="center",
            )
            return

        idx = max(0, min(len(self._frames) - 1, self._current_frame_idx))
        self._current_frame_idx = idx
        t_rel, jpeg = self._frames[idx]
        self._playhead_t = t_rel

        photo = self._frame_photos.get(idx)
        if photo is None:
            img = Image.open(io.BytesIO(jpeg)).convert("RGB").resize((cw, ch), Image.Resampling.BILINEAR)
            photo = ImageTk.PhotoImage(img, master=self.win)
            self._frame_photos[idx] = photo
            if len(self._frame_photos) > 90:
                oldest = next(iter(self._frame_photos))
                if oldest != idx:
                    self._frame_photos.pop(oldest, None)

        c.create_image(0, 0, image=photo, anchor="nw")

        # Top-left overlaid transparent-corner rounded pill: Frame X / Y · speed
        from va_ui_kit import _measure_text
        pill_cache = getattr(self, "_replay_pill_photos", None)
        if pill_cache is None:
            pill_cache = self._replay_pill_photos = {}
        speed_txt = (self._speed_var.get() or "0.5x").replace("x", "×")
        tl_txt = f"Frame {idx + 1} / {len(self._frames)} · {speed_txt}"
        tl_w, tl_h = max(72, _measure_text(8, True, tl_txt, c) + 20), 22
        if ImageTk is not None:
            tl_key = (tl_w, tl_h, "#151014", t.panel_border, 7, get_ui_corners())
            tl_ph = pill_cache.get(tl_key)
            if tl_ph is None:
                if len(pill_cache) > 48:
                    pill_cache.clear()
                tl_ph = ImageTk.PhotoImage(
                    render_transparent_rounded_pill(tl_w, tl_h, "#151014", t.panel_border, radius=7, border_w=1),
                    master=c,
                )
                pill_cache[tl_key] = tl_ph
            self._replay_tl_photo = tl_ph
            c.create_image(10, 10, image=tl_ph, anchor="nw")
        else:
            c.create_rectangle(10, 10, 10 + tl_w, 10 + tl_h, fill="#151014", outline=t.panel_border)
        c.create_text(10 + tl_w // 2, 10 + tl_h // 2, text=tl_txt, fill=t.text, font=("Segoe UI", 8, "bold"))

        # Top-right overlaid transparent-corner rounded crimson pill: timestamp + Fatal hit
        is_fatal_area = abs(t_rel - float(self._selected_entry.get("fatal_t_rel", 0.0))) < 0.20
        t_lbl = f"{t_rel:+.2f} s" if abs(t_rel) >= 0.005 else "0.00 s"
        tr_txt = f"{t_lbl} · Fatal hit" if is_fatal_area and self._selected_entry.get("kind") != "near_death" else t_lbl
        tr_w, tr_h = max(62, _measure_text(8, True, tr_txt, c) + 20), 22
        tr_bg = "#3e1318" if is_fatal_area else "#151014"
        tr_rim = t.red if is_fatal_area else t.panel_border
        if ImageTk is not None:
            tr_key = (tr_w, tr_h, tr_bg, tr_rim, 7, get_ui_corners())
            tr_ph = pill_cache.get(tr_key)
            if tr_ph is None:
                if len(pill_cache) > 48:
                    pill_cache.clear()
                tr_ph = ImageTk.PhotoImage(
                    render_transparent_rounded_pill(tr_w, tr_h, tr_bg, tr_rim, radius=7, border_w=1, fill_alpha=230),
                    master=c,
                )
                pill_cache[tr_key] = tr_ph
            self._replay_tr_photo = tr_ph
            c.create_image(cw - 10 - tr_w, 10, image=tr_ph, anchor="nw")
        else:
            c.create_rectangle(cw - 10 - tr_w, 10, cw - 10, 10 + tr_h, fill=tr_bg, outline=tr_rim)
        c.create_text(cw - 10 - tr_w // 2, 10 + tr_h // 2, text=tr_txt, fill="#ff9ca3" if is_fatal_area else t.text, font=("Segoe UI", 8, "bold"))

        # Integrated bottom HUD bar inside viewport (LIFE + full-span bar + ES / MANA)
        hud_h = 28
        hud_y0 = ch - hud_h
        c.create_rectangle(0, hud_y0, cw, ch, fill="#100c0e", outline="")
        c.create_line(0, hud_y0, cw, hud_y0, fill=t.line)
        point = interpolate_curve_at(self._selected_entry.get("curve", ()), t_rel) or {}
        life_cur, life_max = point.get("life"), point.get("max_life")
        es_cur = point.get("shield")
        mana_cur = point.get("mana")
        life_str = f"LIFE {_fmt_num(life_cur)} / {_fmt_num(life_max)}" if life_cur is not None else "LIFE --"
        life_tid = c.create_text(12, hud_y0 + hud_h // 2, text=life_str, fill="#ff9090", font=("Segoe UI", 8, "bold"), anchor="w")
        lbb = c.bbox(life_tid)
        left_end = (lbb[2] if lbb else 108) + 12

        right_hud = []
        if es_cur is not None:
            right_hud.append((f"ES {_fmt_num(es_cur)}", "#5ce1ff"))
        if mana_cur is not None:
            right_hud.append((f"MANA {_fmt_num(mana_cur)}", "#6aaeff"))
        rx = cw - 12
        for txt, col in reversed(right_hud):
            tid = c.create_text(rx, hud_y0 + hud_h // 2, text=txt, fill=col, font=("Segoe UI", 8, "bold"), anchor="e")
            bb = c.bbox(tid)
            if bb:
                rx = bb[0] - 12

        bx0, bx1 = left_end, max(left_end + 32, rx)
        by0, by1 = hud_y0 + 11, hud_y0 + 17
        c.create_rectangle(bx0, by0, bx1, by1, fill="#24171a", outline=t.line)
        if life_cur is not None and life_max:
            frac = max(0.0, min(1.0, float(life_cur) / max(1.0, float(life_max))))
            fw = round((bx1 - bx0 - 2) * frac)
            if fw > 0:
                c.create_rectangle(bx0 + 1, by0 + 1, bx0 + 1 + fw, by1 - 1, fill="#e5353c", outline="")

        self._draw_video_debuffs(c, t_rel, cw, hud_y0 - 2)

    def _draw_video_debuffs(self, canvas, t_rel: float, width: int, height: int) -> int | None:
        """Draw debuff icons along the bottom above the HUD bar."""
        names = debuffs_active_at(self._selected_entry, t_rel)
        photos = []
        for name in names:
            photo = self._status_icon("debuffs", name, _VIDEO_DEBUFF_PX)
            if photo is not None:
                photos.append(photo)
        self._video_debuff_photos = photos
        if not photos:
            return None
        size = _VIDEO_DEBUFF_PX
        gap = 6
        per_row = max(1, (width - 16 + gap) // (size + gap))
        rows = [photos[i:i + per_row] for i in range(0, len(photos), per_row)]
        max_cols = max(len(row) for row in rows)
        box_w = max_cols * size + (max_cols - 1) * gap
        box_h = len(rows) * size + (len(rows) - 1) * gap
        box_x0 = max(8, (width - box_w) // 2)
        box_y0 = max(36, height - 8 - box_h)
        if ImageTk is not None:
            db_w, db_h = box_w + 12, box_h + 10
            db_ph = ImageTk.PhotoImage(
                render_transparent_rounded_pill(db_w, db_h, "#0d0c12", self.theme.panel_border, radius=7, border_w=1, fill_alpha=220),
                master=canvas,
            )
            self._video_debuff_box_photo = db_ph
            canvas.create_image(box_x0 - 6, box_y0 - 5, image=db_ph, anchor="nw")
        else:
            canvas.create_rectangle(
                box_x0 - 6, box_y0 - 5, box_x0 + box_w + 6, box_y0 + box_h + 5,
                fill="#0d0c12", outline=self.theme.panel_border,
            )
        for row_idx, row in enumerate(rows):
            row_w = len(row) * size + (len(row) - 1) * gap
            rx0 = max(8, (width - row_w) // 2)
            ry = box_y0 + row_idx * (size + gap)
            for col_idx, photo in enumerate(row):
                canvas.create_image(rx0 + col_idx * (size + gap), ry, image=photo, anchor="nw")
        return box_y0 - 5

    def _render_poe_damage_card(self) -> None:
        entry = self._selected_entry
        t = self.theme
        c = self._damage_bars_canvas
        c.delete("all")
        for child in self._sources_wrap.winfo_children():
            child.destroy()
        self._view_panel_btn.configure(state="normal" if entry and entry.get("has_panel") else "disabled")
        if not entry:
            return
        poe = entry.get("poe_summary")
        if not isinstance(poe, dict) or not poe.get("elements"):
            inferred = [ELEMENT_LABELS[e] for e in entry.get("inferred_elements", ()) if e in ELEMENT_LABELS]
            self._poe_meta.configure(text=f"Inferred: {', '.join(inferred)}" if inferred else "No PoE2 summary")
            self._sources_header.pack_forget()
            return

        total = poe.get("total_damage")
        self._poe_meta.configure(text=f"{_fmt_num(total)} post-mit" if total is not None else "")

        elems = poe.get("elements") or {}
        mits = poe.get("mitigation_pct") or {}
        # Sort descending by post-mitigation damage (matching death_recap_after.png)
        ordered = sorted(DAMAGE_ELEMENTS, key=lambda e: int(elems.get(e, 0) or 0), reverse=True)
        nonzero = [e for e in ordered if int(elems.get(e, 0) or 0) > 0]
        shown = nonzero[:5] if nonzero else ordered[:4]
        max_val = max((int(elems.get(e, 0) or 0) for e in shown), default=1) or 1

        cw = max(210, c.winfo_width() if c.winfo_width() > 20 else 300)
        row_h = 30
        c.configure(height=max(96, len(shown) * row_h + 6))

        if ImageTk is not None:
            aa = 2
            ch_px = max(96, len(shown) * row_h + 6)
            bar_layer = Image.new("RGBA", (cw * aa, ch_px * aa), hex_to_rgba(t.panel, 255))
            draw = ImageDraw.Draw(bar_layer)
            for idx, elem in enumerate(shown):
                amt = int(elems.get(elem, 0) or 0)
                col = ELEMENT_COLORS.get(elem, t.accent)
                y = 4 + idx * row_h
                # Colored element dot
                dot_cy = (y + 6) * aa
                draw.ellipse((2 * aa, dot_cy - 3 * aa, 8 * aa, dot_cy + 3 * aa), fill=hex_to_rgba(col, 255))
                # Sleek rounded/square capsule bar track + fill (honors global UI corners mode)
                by0 = (y + 17) * aa
                by1 = (y + 24) * aa
                bar_r = ui_radius(4) * aa
                if bar_r > 0:
                    draw.rounded_rectangle((2 * aa, by0, (cw - 4) * aa, by1), radius=bar_r, fill=hex_to_rgba(t.panel_2, 255))
                else:
                    draw.rectangle((2 * aa, by0, (cw - 4) * aa, by1), fill=hex_to_rgba(t.panel_2, 255))
                if amt > 0:
                    fill_w = max(8, int((cw - 6) * amt / max_val))
                    if bar_r > 0:
                        draw.rounded_rectangle((2 * aa, by0, (2 + fill_w) * aa, by1), radius=bar_r, fill=hex_to_rgba(col, 255))
                    else:
                        draw.rectangle((2 * aa, by0, (2 + fill_w) * aa, by1), fill=hex_to_rgba(col, 255))
            ph = ImageTk.PhotoImage(bar_layer.resize((cw, ch_px), Image.Resampling.LANCZOS), master=c)
            self._damage_bars_photo = ph
            c.create_image(0, 0, image=ph, anchor="nw")

        for idx, elem in enumerate(shown):
            y = 4 + idx * row_h
            amt = int(elems.get(elem, 0) or 0)
            mit = mits.get(elem)
            c.create_text(
                14, y, text=ELEMENT_LABELS[elem],
                fill=t.text if amt > 0 else t.muted, font=("Segoe UI", 8, "bold"), anchor="nw",
            )
            right_x = cw - 4
            if mit is not None and amt > 0:
                mit_id = c.create_text(right_x, y, text=f"{mit}% mit", fill=t.muted, font=("Segoe UI", 8), anchor="ne")
                bb = c.bbox(mit_id)
                right_x = (bb[0] - 8) if bb else (right_x - 46)
            c.create_text(
                right_x, y, text=_fmt_num(amt),
                fill=t.text if amt > 0 else t.muted, font=("Segoe UI", 8, "bold"), anchor="ne",
            )

        attackers = poe.get("attackers") or ()
        if attackers:
            if not self._sources_header.winfo_manager():
                self._sources_header.pack(fill="x", pady=(8, 4), before=self._sources_wrap)
            for att in attackers[:3]:
                row = RoundedFrame(
                    self._sources_wrap, bg=t.panel_2, border=t.line, outer_bg=t.panel,
                    radius=7, padx=10, pady=5,
                )
                row.pack(fill="x", pady=(0, 4))
                tk.Label(row, text=str(att.get("name") or "Unknown"), bg=t.panel_2, fg=t.text,
                         font=("Segoe UI", 8, "bold"), anchor="w").pack(side="left")
                tk.Label(row, text=_fmt_num(att.get("total")), bg=t.panel_2, fg=t.red,
                         font=("Segoe UI", 8, "bold"), anchor="e").pack(side="right")
        else:
            self._sources_header.pack_forget()

    def _render_nameplate(self) -> None:
        self._nameplate_photo = None
        if not self._selected_entry or not self._selected_entry.get("has_nameplate") or ImageTk is None:
            self._nameplate_lbl.configure(image="", text="")
            return
        raw = self.store.load_nameplate(self._selected_entry["id"])
        if not raw:
            self._nameplate_lbl.configure(image="", text="")
            return
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        img.thumbnail((270, 62), Image.Resampling.LANCZOS)
        self._nameplate_photo = ImageTk.PhotoImage(img, master=self.win)
        self._nameplate_lbl.configure(image=self._nameplate_photo, text="")

    def _open_panel_snapshot(self) -> None:
        if not self._selected_entry or ImageTk is None:
            return
        raw = self.store.load_panel(self._selected_entry["id"])
        if not raw:
            return
        top = tk.Toplevel(self.win, bg=self.theme.bg)
        top.title("Captured PoE2 Death Summary")
        apply_dark_titlebar(top, self.theme)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        photo = ImageTk.PhotoImage(img, master=top)
        lbl = tk.Label(top, image=photo, bg=self.theme.bg)
        lbl.image = photo
        lbl.pack(padx=8, pady=8)

    def _hide_timeline_tip(self) -> None:
        self._timeline_tip_state = None
        canvas = getattr(self, "_timeline_canvas", None)
        if canvas is not None:
            canvas.delete("timeline_tip")

    def _show_timeline_tip(self, x: int, y: int, text: str) -> None:
        state = (x, y, text)
        if self._timeline_tip_state == state:
            return
        self._timeline_tip_state = state
        c = self._timeline_canvas
        c.delete("timeline_tip")
        t = self.theme
        tid = c.create_text(
            0, 0, text=text, fill=t.text, font=("Segoe UI", 8),
            anchor="nw", tags=("timeline_tip",),
        )
        bbox = c.bbox(tid)
        if not bbox:
            c.delete("timeline_tip")
            return
        pad_x, pad_y = 8, 4
        tw = (bbox[2] - bbox[0]) + pad_x * 2
        th = (bbox[3] - bbox[1]) + pad_y * 2
        width = max(1, c.winfo_width())
        height = max(1, c.winfo_height())
        left = x + 14
        top = y - th - 10
        if left + tw > width - 2:
            left = x - tw - 14
        if left < 2:
            left = 2
        if top < 2:
            top = y + 16
        if top + th > height - 2:
            top = max(2, height - th - 2)
        c.coords(tid, left + pad_x, top + pad_y)
        rid = c.create_rectangle(
            left, top, left + tw, top + th,
            fill=t.panel, outline=t.accent_hi, width=1, tags=("timeline_tip",),
        )
        c.tag_raise(tid, rid)

    def _on_timeline_motion(self, event) -> None:
        if self._timeline_drag:
            self._hide_timeline_tip()
            return
        text = timeline_marker_text(self._timeline_markers, event.x, event.y)
        if not text:
            self._hide_timeline_tip()
            return
        self._show_timeline_tip(event.x, event.y, text)

    def _on_timeline_press(self, event) -> None:
        self._timeline_drag = True
        self._hide_timeline_tip()
        self._on_timeline_scrub(event)

    def _on_timeline_drag(self, event) -> None:
        self._timeline_drag = True
        self._hide_timeline_tip()
        self._on_timeline_scrub(event)

    def _on_timeline_release(self, _event) -> None:
        self._timeline_drag = False

    def _draw_timeline(self) -> None:
        c = self._timeline_canvas
        c.delete("all")
        self._timeline_tip_state = None
        self._timeline_markers = []
        entry = self._selected_entry
        if not entry:
            self._hide_timeline_tip()
            return
        curve = entry.get("curve") or []
        w = max(200, c.winfo_width())
        h = max(80, c.winfo_height())
        pad_l, pad_r, pad_t, pad_b = 42, 14, 14, 22
        plot_w = max(1, w - pad_l - pad_r)
        plot_h = max(1, h - pad_t - pad_b)

        t_min = min((p["t"] for p in curve), default=-5.0)
        if self._frames:
            t_min = min(t_min, self._frames[0][0])
        t_max = max((p["t"] for p in curve), default=0.0)
        if self._frames:
            t_max = max(t_max, self._frames[-1][0])
        if t_max - t_min < 0.5:
            t_min = t_max - 1.0
        self._curve_bounds = (t_min, t_max, pad_l, pad_t, plot_w, plot_h)

        def x_of(t_val: float) -> float:
            return pad_l + (t_val - t_min) / (t_max - t_min) * plot_w

        # Grid lines
        grid_col = mix_hex(self.theme.panel, self.theme.line, 0.72)
        for frac in (0.0, 0.5, 1.0):
            yy = pad_t + plot_h * (1.0 - frac)
            c.create_line(pad_l, yy, pad_l + plot_w, yy, fill=grid_col, dash=(2, 4) if frac == 0.5 else ())
            c.create_text(pad_l - 6, yy, text=f"{int(frac * 100)}%", fill=self.theme.muted,
                          font=("Segoe UI", 7, "bold"), anchor="e")

        # Time ticks
        tick_col = mix_hex(self.theme.ink, self.theme.line, 0.45)
        for step in range(6):
            tv = t_min + (t_max - t_min) * (step / 5.0)
            xx = x_of(tv)
            c.create_line(xx, pad_t, xx, pad_t + plot_h, fill=tick_col)
            c.create_text(xx, h - 8, text=f"{tv:.1f}s", fill=self.theme.muted, font=("Segoe UI", 7))

        # Plot normalized resource curves with translucent vertical area fills (matching death_recap_after.png)
        series = (
            ("mana", "max_mana", "#3a8dff", 1.5, 22),
            ("ward", "max_ward", "#9480ff", 1.6, 24),
            ("shield", "max_shield", "#5ce1ff", 2.0, 28),
            ("life", "max_life", "#ff3b38", 2.4, 34),
        )
        if ImageTk is not None:
            fill_img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            fdraw = ImageDraw.Draw(fill_img)
            base_y = pad_t + plot_h
            for cur_k, max_k, color, _width, alpha in series:
                xy = []
                for p in curve:
                    cur, mx = p.get(cur_k), p.get(max_k)
                    if cur is not None and mx and mx > 0:
                        frac = max(0.0, min(1.0, cur / mx))
                        xy.append((x_of(p["t"]), pad_t + plot_h * (1.0 - frac)))
                if len(xy) >= 2:
                    poly = [(xy[0][0], base_y), *xy, (xy[-1][0], base_y)]
                    fdraw.polygon(poly, fill=hex_to_rgba(color, alpha))
            self._timeline_fill_photo = ImageTk.PhotoImage(fill_img, master=c)
            c.create_image(0, 0, image=self._timeline_fill_photo, anchor="nw")

        for cur_k, max_k, color, width, _alpha in series:
            pts = []
            for p in curve:
                cur, mx = p.get(cur_k), p.get(max_k)
                if cur is not None and mx and mx > 0:
                    frac = max(0.0, min(1.0, cur / mx))
                    pts.extend((x_of(p["t"]), pad_t + plot_h * (1.0 - frac)))
            if len(pts) >= 4:
                c.create_line(*pts, fill=color, width=width)

        # Plot damage chunk markers
        for chunk in entry.get("chunks", ()):
            xx = x_of(chunk["t_rel"])
            tri_x = max(pad_l + 4, min(pad_l + plot_w - 4, xx))
            c.create_line(xx, pad_t, xx, pad_t + plot_h, fill="#6e2424", dash=(2, 2))
            c.create_polygon(tri_x - 4, pad_t, tri_x + 4, pad_t, tri_x, pad_t + 7, fill="#ff5544", outline="")
            self._timeline_markers.append({
                "kind": "hit",
                "x": xx,
                "y0": pad_t,
                "y1": pad_t + plot_h,
                "text": _marker_hit_text(chunk),
            })

        # Plot debuff gained markers
        for ev in entry.get("events", ()):
            if ev.get("kind") == "debuff_gained":
                xx = x_of(ev["t_rel"])
                cy = pad_t + plot_h - 4
                c.create_polygon(xx, pad_t + plot_h - 8, xx + 4, cy,
                                 xx, pad_t + plot_h, xx - 4, cy,
                                 fill="#e59a3c", outline="")
                self._timeline_markers.append({
                    "kind": "debuff",
                    "x": xx,
                    "y": cy,
                    "text": _marker_debuff_text(ev),
                })

        # Playhead cursor
        px = x_of(max(t_min, min(t_max, self._playhead_t)))
        c.create_line(px, pad_t - 4, px, pad_t + plot_h + 2, fill=self.theme.accent_hi, width=2)

    def _on_timeline_scrub(self, event) -> None:
        if not self._curve_bounds:
            return
        self._stop_playback()
        t_min, t_max, pad_l, _pad_t, plot_w, _plot_h = self._curve_bounds
        frac = max(0.0, min(1.0, (event.x - pad_l) / plot_w))
        target_t = t_min + frac * (t_max - t_min)
        self._playhead_t = target_t
        if self._frames:
            self._current_frame_idx = min(
                range(len(self._frames)), key=lambda i: abs(self._frames[i][0] - target_t),
            )
        self._render_video_frame()
        self._draw_timeline()

    def _render_hits_and_audit(self) -> None:
        entry = self._selected_entry
        t = self.theme
        self._hits_text.clear()
        self._audit_text.clear()
        if not entry:
            self._hits_count_lbl.configure(text="")
            return

        # 1. Hits & active debuffs - structured rounded dark rows + bottom amber debuff pills
        chunks = sorted(entry.get("chunks") or (), key=lambda item: item["t_rel"], reverse=True)
        self._hits_count_lbl.configure(text=f"{len(chunks)} major drop{'s' if len(chunks) != 1 else ''}" if chunks else "")
        hit_plain: list[str] = []
        hb = self._hits_text.body
        if chunks:
            for ch in chunks:
                parts = []
                if ch.get("life_delta"):
                    parts.append(f"{ch['life_delta']:,} Life")
                if ch.get("shield_delta"):
                    parts.append(f"{ch['shield_delta']:,} ES")
                if ch.get("ward_delta"):
                    parts.append(f"{ch['ward_delta']:,} Ward")
                detail = " · ".join(parts) or f"{ch['ehp_delta']:,} EHP"
                deb = f"  [{', '.join(ch['debuffs'])}]" if ch.get("debuffs") else ""
                t_ch = float(ch["t_rel"])
                t_fmt = f"{t_ch:+.2f}s" if abs(t_ch) >= 0.005 else "0.00s"
                hit_plain.append(f"{t_fmt} {detail} (-{ch['ehp_pct']:.1f}% EHP){deb}")

                row = RoundedFrame(
                    hb, bg=t.panel_2, border=t.line, outer_bg=t.panel,
                    radius=7, padx=10, pady=5,
                )
                row.pack(fill="x", pady=(0, 5))
                tk.Label(
                    row, text=t_fmt, bg=t.panel_2, fg=t.text,
                    font=("Segoe UI", 8, "bold"), width=7, anchor="w",
                ).pack(side="left")
                tk.Label(
                    row, text=detail, bg=t.panel_2, fg=t.text if ch.get("ehp_pct", 0) >= 15 else t.muted,
                    font=("Segoe UI", 8, "bold" if ch.get("ehp_pct", 0) >= 15 else "normal"), anchor="w",
                ).pack(side="left", fill="x", expand=True, padx=(4, 6))
                make_rounded_pill_label(
                    row, f"-{ch['ehp_pct']:.1f}% EHP",
                    bg=mix_hex(t.panel_2, t.red, 0.22), fg="#ff9ca3",
                    border=mix_hex(t.panel_2, t.red, 0.52), outer_bg=t.panel_2,
                    font_size=7, bold=True, padx=7, pady=1, radius=5,
                ).pack(side="right")
        else:
            hit_plain.append("No large discrete EHP drops captured in telemetry.")
            tk.Label(
                hb, text="No large discrete EHP drops captured in telemetry.",
                bg=t.panel, fg=t.muted, font=("Segoe UI", 8), anchor="w",
            ).pack(anchor="w", pady=4)

        debuffs = entry.get("debuffs") or []
        debuff_pills = []
        for debuff in debuffs:
            name = str(debuff.get("name") or "").strip()
            if not name:
                continue
            detail = _debuff_detail(debuff)
            hit_plain.append(detail)
            debuff_pills.append((name, detail))
        if debuff_pills:
            pill_wrap = tk.Frame(hb, bg=t.panel)
            pill_wrap.pack(fill="x", pady=(4, 0))
            amber = "#e59a3c"
            row_f = tk.Frame(pill_wrap, bg=t.panel)
            row_f.pack(fill="x", pady=(0, 3))
            cur_w = 0
            for _name, detail in debuff_pills:
                est_w = len(detail) * 6 + 24
                if cur_w > 0 and cur_w + est_w > 410:
                    row_f = tk.Frame(pill_wrap, bg=t.panel)
                    row_f.pack(fill="x", pady=(0, 3))
                    cur_w = 0
                make_rounded_pill_label(
                    row_f, detail,
                    bg=mix_hex(t.panel, amber, 0.18), fg="#f6c478",
                    border=mix_hex(t.panel, amber, 0.52), outer_bg=t.panel,
                    font_size=8, bold=True, padx=9, pady=2, capsule=True,
                ).pack(side="left", padx=(0, 6))
                cur_w += est_w + 6
        self._hits_text.set_plain_text("\n".join(hit_plain))

        # 2. Defense audit - structured rounded dark rows with crisp semantic dots + emerald active buff pills
        audit = entry.get("defense_audit") or {}
        audit_plain: list[str] = []
        self._audit_dot_photos = []
        ab = self._audit_text.body
        findings: list[tuple[str, str, str, tuple[str, str] | None]] = []

        if audit.get("es_broke_at") is not None:
            findings.append(("#5ce1ff", "ES broke", f"at {audit['es_broke_at']:+.2f}s", None))
        if audit.get("mana_emptied_at") is not None:
            findings.append(("#3a8dff", "Mana emptied", f"at {audit['mana_emptied_at']:+.2f}s", None))
        for buff in audit.get("expired_buffs", ()):
            bname = str(buff.get("name") or "").strip()
            findings.append((t.accent_hi, f"{bname} expired" if bname else "Buff expired", f"({buff['t_rel']:+.1f}s before end)", ("buffs", bname) if bname else None))
        for note in audit.get("flask_notes", ()):
            findings.append((t.red, str(note), "", None))
        for note in audit.get("charm_notes", ()):
            findings.append(("#e5a950", str(note), "", None))
        for note in audit.get("skill_notes", ()):
            sname, sep, rest = str(note).partition(": ")
            if sep and sname.strip():
                findings.append((t.accent_hi, sname.strip(), rest, ("skills", sname.strip())))
            else:
                findings.append((t.accent_hi, str(note), "", None))

        for dot_col, head_txt, tail_txt, icon_spec in findings:
            full = f"{head_txt} {tail_txt}".strip()
            audit_plain.append(full)
            row = RoundedFrame(
                ab, bg=t.panel_2, border=t.panel_2, outer_bg=t.panel,
                radius=7, padx=10, pady=5,
            )
            row.pack(fill="x", pady=(0, 4))
            photo = self._status_icon(icon_spec[0], icon_spec[1], 14) if icon_spec else None
            if photo is not None:
                tk.Label(row, image=photo, bg=t.panel_2, bd=0).pack(side="left", padx=(0, 7))
            elif ImageTk is not None:
                dph = ImageTk.PhotoImage(render_status_dot(8, dot_col, t.panel_2), master=row)
                self._audit_dot_photos.append(dph)
                tk.Label(row, image=dph, bg=t.panel_2, bd=0).pack(side="left", padx=(1, 7))
            else:
                tk.Label(row, text="●", bg=t.panel_2, fg=dot_col, font=("Segoe UI", 9), padx=0, bd=0).pack(side="left", padx=(0, 6))
            tk.Label(row, text=head_txt, bg=t.panel_2, fg=t.text, font=("Segoe UI", 8, "bold"), padx=0, bd=0, anchor="w").pack(side="left")
            if tail_txt:
                tk.Label(row, text=f" {tail_txt}", bg=t.panel_2, fg=t.muted, font=("Segoe UI", 8), padx=0, bd=0, anchor="w").pack(side="left")

        active_buffs = [str(name).strip() for name in (audit.get("active_buffs") or ()) if str(name).strip()]
        named_debuffs = [
            debuff for debuff in debuffs
            if str(debuff.get("name") or "").strip() and debuff.get("active_at_end", True)
        ]
        # Preserve active-at-end debuffs in audit plain-text record while keeping visual pills de-duplicated (shown in Hits & active debuffs).
        for debuff in named_debuffs:
            audit_plain.append(_debuff_detail(debuff))

        if active_buffs:
            pill_wrap = tk.Frame(ab, bg=t.panel)
            pill_wrap.pack(fill="x", pady=(4, 0))
            row_f = tk.Frame(pill_wrap, bg=t.panel)
            row_f.pack(fill="x", pady=(0, 3))
            cur_w = 0
            for bname in active_buffs:
                txt = f"Active: {bname}"
                audit_plain.append(txt)
                est_w = len(txt) * 6 + 24
                if cur_w > 0 and cur_w + est_w > 410:
                    row_f = tk.Frame(pill_wrap, bg=t.panel)
                    row_f.pack(fill="x", pady=(0, 3))
                    cur_w = 0
                make_rounded_pill_label(
                    row_f, txt,
                    bg=mix_hex(t.panel, t.green, 0.18), fg=t.green,
                    border=mix_hex(t.panel, t.green, 0.50), outer_bg=t.panel,
                    font_size=8, bold=True, padx=9, pady=2, capsule=True,
                ).pack(side="left", padx=(0, 6))
                cur_w += est_w + 6

        if not findings and not active_buffs and not named_debuffs:
            audit_plain.append("No defensive state notes captured.")
            tk.Label(
                ab, text="No defensive state notes captured.",
                bg=t.panel, fg=t.muted, font=("Segoe UI", 8), anchor="w",
            ).pack(anchor="w", pady=4)
        self._audit_text.set_plain_text("\n".join(audit_plain))

    def _render_analytics(self) -> None:
        t = self.theme
        kind_map = {"All": "all", "Deaths": "death", "Near-Deaths": "near_death"}
        summary = summarize_death_history(
            self._entries,
            character=self._filter_char.get(),
            kind=kind_map.get(self._filter_kind.get(), "death"),
        )
        n_entries = summary["total_entries"]
        entry_word = "entry" if n_entries == 1 else "entries"
        self._analytics_head.configure(
            text=f"Build Weakness Analytics - {n_entries} {entry_word} "
                 f"({summary['scraped_count']} with PoE2 Death Summary)"
        )
        c = self._analytics_canvas
        c.delete("all")
        cw = max(360, c.winfo_width())
        ch_px = max(175, c.winfo_height() if c.winfo_height() > 20 else 175)
        shares = summary["element_shares"]
        max_total = max((shares[e]["total"] for e in DAMAGE_ELEMENTS), default=1) or 1
        bar_w = max(140, cw - 305)
        if ImageTk is not None:
            aa = 2
            bar_r = ui_radius(5) * aa
            fill_r = max(0, bar_r - aa)
            bar_img = Image.new("RGBA", (cw * aa, ch_px * aa), hex_to_rgba(t.panel_2, 255))
            draw = ImageDraw.Draw(bar_img)
            bg_rgba = hex_to_rgba(t.bg, 255)
            line_rgba = hex_to_rgba(t.line, 255)
            for idx, elem in enumerate(DAMAGE_ELEMENTS):
                info = shares[elem]
                y = 38 + idx * 26
                bx0, by0, bx1, by1 = 95 * aa, (y + 3) * aa, (95 + bar_w) * aa, (y + 17) * aa
                if bar_r > 0:
                    draw.rounded_rectangle((bx0, by0, bx1, by1), radius=bar_r, fill=bg_rgba, outline=line_rgba, width=aa)
                else:
                    draw.rectangle((bx0, by0, bx1, by1), fill=bg_rgba, outline=line_rgba, width=aa)
                if info["total"] > 0:
                    fw = max(6, int((bar_w - 2) * info["total"] / max_total))
                    fx0, fy0, fx1, fy1 = 96 * aa, (y + 4) * aa, (96 + fw) * aa, (y + 16) * aa
                    fcol = hex_to_rgba(ELEMENT_COLORS[elem], 255)
                    if fill_r > 0:
                        draw.rounded_rectangle((fx0, fy0, fx1, fy1), radius=fill_r, fill=fcol)
                    else:
                        draw.rectangle((fx0, fy0, fx1, fy1), fill=fcol)
            ph = ImageTk.PhotoImage(bar_img.resize((cw, ch_px), Image.Resampling.LANCZOS), master=c)
            self._analytics_bars_photo = ph
            c.create_image(0, 0, image=ph, anchor="nw")

        c.create_text(14, 12, text="Cumulative Damage Taken by Element",
                      fill=t.accent_hi, font=("Segoe UI", 9, "bold"), anchor="nw")
        for idx, elem in enumerate(DAMAGE_ELEMENTS):
            info = shares[elem]
            y = 38 + idx * 26
            c.create_text(14, y + 2, text=ELEMENT_LABELS[elem], fill=t.text, font=("Segoe UI", 9, "bold"), anchor="nw")
            if ImageTk is None:
                c.create_rectangle(95, y + 3, 95 + bar_w, y + 17, fill=t.bg, outline=t.line)
                if info["total"] > 0:
                    fw = max(4, int(bar_w * info["total"] / max_total))
                    c.create_rectangle(96, y + 4, 96 + fw, y + 16, fill=ELEMENT_COLORS[elem], outline="")
            mit_s = f" · avg {info['avg_mitigation_pct']}% mit" if info["avg_mitigation_pct"] is not None else ""
            c.create_text(
                105 + bar_w, y + 2,
                text=f"{info['share_pct']:.0f}% ({_fmt_num(info['total'])}{mit_s})",
                fill=t.muted if info["total"] == 0 else t.text, font=("Segoe UI", 8), anchor="nw",
            )

        lines = []
        if summary["avg_hits"] is not None:
            lines.append(f"Average Hits Taken before death: {summary['avg_hits']}")
        lines.append(f"Unused Life Flask charges on death: {summary['unused_life_flask_pct']:.0f}%   |   "
                     f"Empty Life Flask: {summary['empty_life_flask_pct']:.0f}%   |   "
                     f"Empty Charm: {summary['empty_charm_pct']:.0f}%")
        if summary["patterns"]:
            lines.append("\nDeath Patterns:")
            for pat, cnt in summary["patterns"]:
                lines.append(f"  • {pat}: {cnt}")
        if summary["top_debuffs"]:
            lines.append("\nTop Debuffs Present at Death:")
            for name, cnt in summary["top_debuffs"]:
                lines.append(f"  • {name}: {cnt}")
        if summary["top_attackers"]:
            lines.append("\nTop Recorded Attackers:")
            for name, cnt in summary["top_attackers"]:
                lines.append(f"  • {name}: {cnt}")
        if summary["top_areas"]:
            lines.append("\nDeadliest Areas:")
            for area, cnt in summary["top_areas"]:
                lines.append(f"  • {area}: {cnt}")
        self._set_text(self._analytics_text, "\n".join(lines))

    def refresh_corners(self) -> None:
        if not self.exists():
            return
        if self._selected_entry:
            self._render_poe_damage_card()
            self._render_video_frame()
        if self._view_mode == "analytics":
            self._render_analytics()

    def _on_space_key(self, _event=None):
        if self._view_mode == "recap":
            self.toggle_play()
            return "break"
        return None

    def toggle_play(self) -> None:
        if not self._frames:
            return
        if self._playing:
            self._stop_playback()
        else:
            if self._current_frame_idx >= len(self._frames) - 1:
                self._current_frame_idx = 0
            self._playing = True
            self._play_btn.configure(text="⏸ Pause")
            self._schedule_next_frame()

    def _stop_playback(self) -> None:
        self._playing = False
        if self._play_after_id is not None:
            try:
                self.win.after_cancel(self._play_after_id)
            except tk.TclError:
                pass
            self._play_after_id = None
        if self.exists() and hasattr(self, "_play_btn"):
            self._play_btn.configure(text="▶ Play")

    def _schedule_next_frame(self) -> None:
        if not self._playing or not self._frames or not self.exists():
            self._stop_playback()
            return
        t0 = time.perf_counter()
        idx = self._current_frame_idx
        self._render_video_frame()
        self._draw_timeline()
        if idx >= len(self._frames) - 1:
            self._stop_playback()
            return
        speed = _speed_factor(self._speed_var.get())
        elapsed = time.perf_counter() - t0
        next_idx = idx + 1
        target_dt = max(0.01, self._frames[next_idx][0] - self._frames[idx][0]) / speed
        while next_idx + 1 < len(self._frames) and target_dt < elapsed:
            next_idx += 1
            target_dt = max(0.01, self._frames[next_idx][0] - self._frames[idx][0]) / speed
        delay_ms = max(1, round((target_dt - elapsed) * 1000.0))
        self._current_frame_idx = next_idx
        self._play_after_id = self.win.after(delay_ms, self._schedule_next_frame)

    def step_frame(self, delta: int) -> None:
        if not self._frames:
            return
        self._stop_playback()
        self._current_frame_idx = max(0, min(len(self._frames) - 1, self._current_frame_idx + delta))
        self._render_video_frame()
        self._draw_timeline()

    def _jump_fatal(self) -> None:
        if not self._selected_entry:
            return
        self._stop_playback()
        target_t = float(self._selected_entry.get("fatal_t_rel", 0.0))
        self._playhead_t = target_t
        if self._frames:
            self._current_frame_idx = min(
                range(len(self._frames)), key=lambda i: abs(self._frames[i][0] - target_t),
            )
        self._render_video_frame()
        self._draw_timeline()

    def _export_gif(self) -> None:
        if not self._selected_entry or not self._frames:
            self._prompt("Export GIF", "No visual replay frames are saved for this entry.")
            return
        default_name = f"vaalauras_death_{self._selected_entry['id']}.gif"
        path = filedialog.asksaveasfilename(
            parent=self.win, title="Export Death Replay GIF",
            initialfile=default_name, defaultextension=".gif",
            filetypes=[("Animated GIF", "*.gif")],
        )
        if not path:
            return
        try:
            export_recap_gif(self._selected_entry, self._frames, path)
            self._status_var.set("Exported GIF!")
        except Exception as err:
            self._prompt("Export failed", str(err), error=True)

    def _export_png(self) -> None:
        if not self._selected_entry:
            return
        default_name = f"vaalauras_death_{self._selected_entry['id']}.png"
        path = filedialog.asksaveasfilename(
            parent=self.win, title="Export Death Recap PNG",
            initialfile=default_name, defaultextension=".png",
            filetypes=[("PNG Image", "*.png")],
        )
        if not path:
            return
        try:
            export_recap_png(self._selected_entry, self._frames, path)
            self._status_var.set("Exported PNG!")
        except Exception as err:
            self._prompt("Export failed", str(err), error=True)

    def _delete_selected(self) -> None:
        if not self._selected_id:
            return
        if self.store.delete_recap(self._selected_id):
            self._selected_id = None
            self.refresh()

    def _clear_all(self) -> None:
        if not self._entries:
            return
        if self._prompt(
            "Clear Death Recaps",
            "Delete all saved death recaps and replay clips?",
            confirm=True,
        ):
            self.store.clear_all()
            self._selected_id = None
            self.refresh()
