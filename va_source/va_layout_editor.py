"""Interactive, monitor-sized VaalAuras layout editor."""

import copy
import ctypes
import math
import random
import sys
import time
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

from va_brand import (
    BLINK_DURATION, EYE_CENTER, TWITCH_BLINK_DURATION, TWITCH_PHASE_DURATION, TWITCH_STEP_INTERVAL,
    TWITCH_TOTAL_DURATION, EyeAnimationController, blink_amount, build_twitch_sequence, logo_with_gaze,
)
from va_capture_backend import make_click_through
from va_config import CD_GLOW_FRAME_SECONDS, CONTROL_MASK, ICON_SLOT_GROUPS, LAYOUT_GRID, sustained_ready_frame
from va_hud_layout import _layout_selection_group, _move_layout_group, _toggle_layout_selection, _unselected_icon_followers
from va_layout_anchors import (
    EDGES, SCREEN_POINTS, SNAP_GAP, SNAP_ROLES, active_anchor_link, anchor_link, attachment_origin,
    centered_position_origin, depends_on, limit_group_delta, snap_drag, snap_targets,
)
from va_layout_menu import LayoutMenu
from va_linux import toplevel_window_id as _linux_toplevel_window_id
from va_theme import KEY, build_ornament_rail, build_panel_sheen, get_app_theme, hex_to_rgba, render_header_backdrop, text_field_options
from va_ui_kit import (
    RoundedButton, RoundedFrame, TogglePill, make_rounded_pill_label, mix_hex,
    render_vector_icon, rounded_rect_points, ui_radius,
)


GRID_SIZES = {"Small": (16, LAYOUT_GRID), "Medium": (32, 8), "Large": (64, 16)}
INTRO_DURATION = 1.25
INTRO_FADE_OUT = 0.40
INTRO_TWITCH_START = 0.10
INTRO_TWITCH_DURATION = INTRO_TWITCH_START + TWITCH_TOTAL_DURATION + INTRO_FADE_OUT
INTRO_BLINK_CHANCE = 0.22
INTRO_TWITCH_CHANCE = 0.01
INTRO_VERTICAL_SHIFT_RATIO = 0.08
INTRO_FPS = 60
# Tk's color-keyed window can show near-transparent pixels as dark specks.
_INTRO_ALPHA = tuple(alpha if alpha >= 16 else 0 for alpha in range(256))


class IntroBadge:
    def __init__(self, parent, monitor, logo, *, mode=None):
        self.logo = logo
        self.gazes = self._build_gazes()
        self.size = (240, 240)
        self._init_animation_mode(mode)
        width, height = self.size
        x, y = self._badge_origin(monitor, width, height)
        self.window = tk.Toplevel(parent, bg=KEY)
        self.window.withdraw()
        self.window.overrideredirect(True)
        try:
            self.window.attributes("-topmost", True)
        except tk.TclError:
            pass
        if sys.platform == "win32":
            self.window.attributes("-transparentcolor", KEY)
        try:
            self.window.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        canvas = tk.Canvas(self.window, bg=KEY, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        self.photo = ImageTk.PhotoImage("RGBA", self.size, master=self.window)
        canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.window.update_idletasks()
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(self.window.winfo_id(), 2) or self.window.winfo_id()
            style = user32.GetWindowLongW(hwnd, -20)
            # Layered, click-through, absent from Alt+Tab, and never activates.
            user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
        else:
            make_click_through(self.window)
        self.window.deiconify()
        self.window.lift()
        if sys.platform == "win32" and ctypes.windll.winmm.timeBeginPeriod(1) == 0:
            self.window.bind("<Destroy>", self.release_timer, add="+")

    @staticmethod
    def _badge_origin(monitor, width, height):
        x = monitor["left"] + (monitor["width"] - width) // 2
        # Shift slightly above monitor center so the emblem clears the overlay skill row.
        lift = round(monitor["height"] * INTRO_VERTICAL_SHIFT_RATIO)
        y = monitor["top"] + max(0, (monitor["height"] - height) // 2 - lift)
        return x, y

    def _init_animation_mode(self, mode=None):
        if mode is None:
            roll = random.random()
            if roll < INTRO_TWITCH_CHANCE:
                mode = "twitch"
            elif roll < INTRO_TWITCH_CHANCE + INTRO_BLINK_CHANCE:
                mode = "blink"
            else:
                mode = "normal"
        self.anim_mode = mode
        if mode == "twitch":
            self.duration = INTRO_TWITCH_DURATION
            steps = max(12, round(TWITCH_PHASE_DURATION / TWITCH_STEP_INTERVAL) + 2)
            self.twitch_offsets = build_twitch_sequence(steps)
            self.blink_at = INTRO_TWITCH_START + TWITCH_PHASE_DURATION
        else:
            self.duration = INTRO_DURATION
            self.twitch_offsets = ()
            self.blink_at = random.uniform(0.42, 0.62) if mode == "blink" else None

    @staticmethod
    def _build_gazes():
        """Build a randomized sequence of smooth eyeball glances across the intro animation."""
        direction = random.choice((-1, 1))
        return [(0, 0)] + [
            (direction * (-1) ** i * random.randint(7, 11), random.randint(-7, 7))
            for i in range(4)
        ] + [(0, 0)]

    def release_timer(self, event):
        if event.widget is self.window and sys.platform == "win32":
            ctypes.windll.winmm.timeEndPeriod(1)

    def gaze(self, elapsed):
        if getattr(self, "anim_mode", "normal") == "twitch":
            offsets = getattr(self, "twitch_offsets", ())
            if elapsed < INTRO_TWITCH_START or not offsets:
                return (0, 0)
            twitch_end = INTRO_TWITCH_START + TWITCH_PHASE_DURATION
            if elapsed < twitch_end:
                idx = min(len(offsets) - 1, int((elapsed - INTRO_TWITCH_START) / TWITCH_STEP_INTERVAL))
                return offsets[idx]
            blink_end = twitch_end + TWITCH_BLINK_DURATION
            if elapsed < blink_end and (elapsed - twitch_end) / TWITCH_BLINK_DURATION < 0.4:
                return offsets[-1]
            # Dead-locked onto screen center for the uncomfortable stare.
            return (0, 0)
        interval = INTRO_DURATION / (len(self.gazes) - 1)
        step = min(len(self.gazes) - 2, int(elapsed / interval))
        progress = max(0.0, min(1.0, (elapsed - step * interval) / 0.14))
        ease = progress ** 2 * (3 - 2 * progress)
        return tuple(
            round(start + (end - start) * ease)
            for start, end in zip(self.gazes[step], self.gazes[step + 1])
        )

    def blink(self, elapsed):
        blink_at = getattr(self, "blink_at", None)
        if blink_at is None:
            return 0.0
        span = TWITCH_BLINK_DURATION if getattr(self, "anim_mode", "normal") == "twitch" else BLINK_DURATION
        if blink_at <= elapsed < blink_at + span:
            return blink_amount((elapsed - blink_at) / span)
        return 0.0

    def draw(self, elapsed):
        width, height = self.size
        duration = getattr(self, "duration", INTRO_DURATION)
        frame = Image.new("RGBA", self.size)
        if self.logo is not None:
            settle = max(0.0, 1.0 - elapsed / 0.30)
            size = round(152 + 22 * settle ** 2)
            icon = logo_with_gaze(
                self.logo, *self.gaze(elapsed), blink=self.blink(elapsed)
            ).resize((size, size), Image.Resampling.LANCZOS)
            icon.putalpha(icon.getchannel("A").point(_INTRO_ALPHA))
            frame.alpha_composite(icon, ((width - size) // 2, (height - size) // 2))
        self.photo.paste(frame)

        # Fade the emblem smoothly on its click-through window.
        opacity = min(1.0, elapsed / 0.14, (duration - elapsed) / INTRO_FADE_OUT)
        self.window.attributes("-alpha", max(0.0, opacity))

    def close(self):
        self.window.destroy()
        self.photo = None
        self.logo = None


class LayoutEditor:
    def __init__(self, root, monitor, sx, sy, anchors, labels, scene, size_options, finish, layouts,
                 *, set_icon_geometry, paint_wings=None, source_window=None, logo=None, wordmark=None, theme=None,
                 extra_actions=None, extra_view_entries=None, position_entries=None, skill_glows=None):
        self.theme = theme or get_app_theme()
        theme = self.theme
        self.scene, self.finish = scene, finish
        self.sx, self.sy = sx, sy
        self._monitor = dict(monitor)
        self.screen = (0, 0, monitor["width"], monitor["height"])
        self._toolbar_eye_anim = None
        self.anchors = copy.deepcopy(anchors)
        self.labels = labels
        self.size_options = size_options
        self.set_icon_geometry = set_icon_geometry
        self.paint_wings = paint_wings
        self.skill_glows = skill_glows
        self.skill_glow_items = []
        self.skill_glow_photos = []
        self.skill_glow_job = None
        self.extra_actions = extra_actions
        self.extra_view_entries = extra_view_entries
        self.picking_target = False
        self.selected = self.drag = None
        self.group = []
        self.hidden = set()
        self.guides = (None, None)
        self.source_window = source_window
        self.visible = True
        self.intro_job = None
        self.intro = None
        self.scene_revealed = False
        self._intro_settled = False
        self._is_win32 = sys.platform == "win32"
        canvas_bg = KEY if self._is_win32 else theme.bg
        self._target_alpha = 1.0 if self._is_win32 else 0.82
        self.window = tk.Toplevel(root, bg=canvas_bg)
        self.window.withdraw()
        self.window.overrideredirect(True)
        try:
            self.window.attributes("-topmost", True)
        except tk.TclError:
            pass
        if self._is_win32:
            self.window.attributes("-transparentcolor", KEY)
            self.window.attributes("-alpha", 0.0)
        else:
            try:
                self.window.attributes("-alpha", self._target_alpha)
            except tk.TclError:
                pass
        self.window.geometry(f'{monitor["width"]}x{monitor["height"]}+{monitor["left"]}+{monitor["top"]}')
        self.canvas = tk.Canvas(self.window, bg=canvas_bg, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.menu = LayoutMenu(self.window, self.canvas, theme=theme)
        fonts = [tkfont.Font(root=self.window, family="Segoe UI", size=-size) for size in range(10, 3, -1)]
        self.coordinate_font = fonts[0]
        self.slot_coordinate_fonts = [(font, font.metrics("linespace")) for font in fonts]
        self.slot_label_height = tkfont.Font(root=self.window, family="Segoe UI", size=10).metrics("linespace")
        panel = tk.Frame(self.window, bg=canvas_bg, bd=0, highlightthickness=0)
        self.grid = tk.BooleanVar(self.window, True)
        self.grid_size = "Small"
        self.snap_elements = tk.BooleanVar(self.window, True)
        self.coordinates = tk.BooleanVar(self.window, True)
        self.dark_handles = tk.BooleanVar(self.window, True)
        self.bright_grid = tk.BooleanVar(self.window, False)
        self.cursor_light = tk.BooleanVar(self.window, False)
        self.hover_controls = tk.BooleanVar(self.window, False)
        self.cursor_job = None
        self.query = tk.StringVar(self.window)
        self._build_toolbar_header(panel, logo, wordmark, theme, layouts, position_entries)
        self.panel = panel
        self.tab = make_rounded_pill_label(
            self.window, "Layout controls", bg=theme.panel, fg=theme.accent,
            border=theme.panel_glow, outer_bg=canvas_bg, font_size=9, bold=True,
            padx=12, pady=4, radius=7,
        )
        self.tab.bind("<Enter>", lambda _: self.expand_toolbar())
        panel.bind("<Leave>", lambda _: self.window.after_idle(self.update_toolbar))

        # Contextual floating rounded bottom dock matching layout_editor_after.png
        bottom_dock = RoundedFrame(
            self.window, bg=theme.panel, border=theme.panel_border, outer_bg=canvas_bg,
            radius=10, padx=12, pady=6,
        )
        self.bottom_dock = bottom_dock
        self.selector = self.dropdown(bottom_dock, f"{theme.section_glyph}  Select element", self.selector_entries)
        tk.Frame(bottom_dock, bg=theme.line, width=1, height=18).pack(side="left", padx=8)
        self.entries = []
        for axis in ("X", "Y"):
            pill = RoundedFrame(bottom_dock, bg=theme.panel_2, border=theme.line, outer_bg=theme.panel,
                                radius=6, padx=7, pady=2)
            pill.pack(side="left", padx=(0, 6))
            tk.Label(pill, text=axis, fg=theme.muted, bg=theme.panel_2, font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 4))
            field = tk.Entry(
                pill, width=5, justify="center",
                bg=theme.panel_2, fg=theme.text, insertbackground=theme.accent_hi,
                relief="flat", bd=0, highlightthickness=0, font=("Segoe UI", 8, "bold"),
            )
            field.pack(side="left")
            field.bind("<Return>", self.apply_offsets)
            field.bind("<FocusOut>", self.apply_offsets)
            self.entries.append(field)
        tk.Frame(bottom_dock, bg=theme.line, width=1, height=18).pack(side="left", padx=(2, 8))
        self.note = self.dropdown(bottom_dock, "Screen center", self.action_entries)
        self.actions = self.dropdown(bottom_dock, "Options", self.action_entries)
        self.hide_button = self.button(bottom_dock, "Hide", self._hide_selected_btn, side="left")
        tk.Frame(bottom_dock, bg=theme.line, width=1, height=18).pack(side="left", padx=8)
        tk.Label(bottom_dock, text="Arrows nudge 1 px · Shift+click multi-select · Esc cancel", fg=theme.muted, bg=theme.panel,
                 font=("Segoe UI", 8)).pack(side="left")
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<Shift-Button-1>", self.extend_selection)
        self.canvas.bind("<Control-Shift-Button-1>", self.select_module)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Button-3>", self.context)
        self.canvas.bind("<Shift-Button-3>", self.hide)
        for key, delta in (("Left", (-1, 0)), ("Right", (1, 0)), ("Up", (0, -1)), ("Down", (0, 1))):
            self.window.bind("<" + key + ">", lambda e, d=delta: self.nudge(e, *d))
        self.window.bind("<Escape>", self.escape)
        self.window.protocol("WM_DELETE_WINDOW", lambda: self.close(False))
        self.draw()
        self.expand_toolbar(-150)
        self.window.update_idletasks()
        self.window.deiconify()
        self.window.update_idletasks()
        self.window.lift()
        self.canvas.focus_force()
        if self._is_win32:
            hwnd = self.window.winfo_id()
            self.hwnd = ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd
            self.intro = IntroBadge(self.window, monitor, logo)
            self.animate_intro(time.perf_counter())
        else:
            self.hwnd = _linux_toplevel_window_id(self.window) or self.window.winfo_id()
            self.reveal_scene()
            self.expand_toolbar()
            self.draw_grid()

    def _build_toolbar_header(self, parent, logo, wordmark, theme, layouts, position_entries=None):
        logo_size = 28
        wm_w = round(logo_size * 4.2)
        wm_h = round(logo_size * 1.56)
        banner_h = 46
        canvas_bg = KEY if self._is_win32 else theme.bg
        min_bar_w = min(max(910, self.screen[2] - 120), 990)
        canvas = tk.Canvas(parent, width=min_bar_w, height=banner_h, bg=canvas_bg, bd=0, highlightthickness=0)
        canvas.pack()
        self.toolbar_header = canvas
        bg_item = canvas.create_image(0, 0, anchor="nw")
        logo_x = 12
        logo_y = (banner_h - logo_size) // 2
        center_y = logo_y + logo_size // 2
        cursor_x = logo_x
        if logo is not None:
            neutral = logo.resize((logo_size, logo_size), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(neutral, master=self.window)
            self.toolbar_logo = photo
            canvas.create_image(logo_x, logo_y, image=photo, anchor="nw", tags="toolbar_logo")
            cursor_x = logo_x + logo_size + 7
            eye_x, eye_y = EYE_CENTER
            cx = logo_x + eye_x * logo_size / logo.width
            cy = logo_y + eye_y * logo_size / logo.height

            def render_eye(dx, dy, blink):
                if not canvas.winfo_exists():
                    return
                frame = neutral
                if dx or dy or blink > 0.005:
                    frame = logo_with_gaze(logo, dx, dy, blink=blink).resize((logo_size, logo_size), Image.Resampling.LANCZOS)
                photo.paste(frame)

            def screen_center_target():
                if not canvas.winfo_exists():
                    return (0, 9)
                mid_x = self._monitor["left"] + self._monitor["width"] / 2.0
                mid_y = self._monitor["top"] + self._monitor["height"] / 2.0
                dx = mid_x - (canvas.winfo_rootx() + cx)
                dy = mid_y - (canvas.winfo_rooty() + cy)
                distance = max(logo_size, math.hypot(dx, dy))
                return (round(9 * dx / distance), round(9 * dy / distance))

            anim = EyeAnimationController(
                canvas, render_eye, allow_twitch_lock=True, lock_target_fn=screen_center_target,
            )
            anim.start()
            self._toolbar_eye_anim = anim

            def track(event):
                if not canvas.winfo_exists():
                    return
                dx = event.x_root - canvas.winfo_rootx() - cx
                dy = event.y_root - canvas.winfo_rooty() - cy
                distance = max(logo_size, math.hypot(dx, dy))
                anim.set_pointer_gaze(round(9 * dx / distance), round(9 * dy / distance))

            self.window.bind("<Motion>", track, add="+")
            canvas.bind("<Destroy>", lambda event: anim.stop() if event.widget is canvas else None, add="+")

        # Render clean 4x-supersampled "Layout editor" title badge (matching layout_editor_after.png,
        # consistent dimensions across all 5 themes, zero raw Tk canvas text items on toolbar_header).
        title_w, title_h = 104, 28
        if ImageTk is not None:
            aa = 4
            title_im = Image.new("RGBA", (title_w * aa, title_h * aa), (0, 0, 0, 0))
            tdraw = ImageDraw.Draw(title_im)
            try:
                from PIL import ImageFont
                tfont = ImageFont.truetype("segoeuib.ttf", 13 * aa)
            except Exception:
                from PIL import ImageFont
                tfont = ImageFont.load_default()
            tb = tdraw.textbbox((0, 0), "Layout editor", font=tfont)
            th_px = tb[3] - tb[1]
            ty_px = (title_h * aa - th_px) // 2 - tb[1]
            tdraw.text((2 * aa, ty_px + aa), "Layout editor", font=tfont, fill=(0, 0, 0, 150))
            tdraw.text((2 * aa, ty_px), "Layout editor", font=tfont, fill=hex_to_rgba(theme.text, 255))
            wm_photo = ImageTk.PhotoImage(title_im.resize((title_w, title_h), Image.Resampling.LANCZOS), master=self.window)
            self.toolbar_wordmark = wm_photo
            canvas.create_image(cursor_x, center_y, image=wm_photo, anchor="w", tags="toolbar_wordmark")
            ctrl_x = cursor_x + title_w + 10
        else:
            ctrl_x = cursor_x + 12

        # Seamless borderless controls row blended straight into the unified rounded top pill bar
        controls = tk.Frame(canvas, bg=theme.panel, bd=0, highlightthickness=0)
        tk.Frame(controls, bg=theme.line, width=1, height=18).pack(side="left", padx=(0, 8))
        self.grid_choice = self.dropdown(controls, "Grid: Small", self.grid_entries)
        self.grid_choice.configure(accent_tint=theme.accent if self.grid.get() else None)
        self._toolbar_toggles = {}

        def _make_toolbar_toggle(lbl_text, var):
            def _toggle():
                var.set(not var.get())
                btn.configure(accent_tint=theme.accent if var.get() else None)
                self.draw()

            btn = RoundedButton(
                controls, lbl_text, _toggle, theme,
                compact=True, radius=7, font_size=8, padx=9, pady=4,
                accent_tint=theme.accent if var.get() else None,
                outer_bg=theme.panel,
            )
            btn.pack(side="left", padx=2)
            self._toolbar_toggles[lbl_text] = (btn, var)
            return btn

        _make_toolbar_toggle("Snap", self.snap_elements)
        _make_toolbar_toggle("Coords", self.coordinates)
        tk.Frame(controls, bg=theme.line, width=1, height=18).pack(side="left", padx=6)
        self.dropdown(controls, "View", self.view_entries)
        self.dropdown(controls, "Layouts", lambda: layouts(self.anchors))
        if position_entries is not None:
            self.dropdown(controls, "Position", position_entries)
        tk.Frame(controls, bg=theme.line, width=1, height=18).pack(side="left", padx=6)

        search_box = RoundedFrame(controls, bg=theme.panel_2, border=theme.line, outer_bg=theme.panel,
                                  radius=6, padx=7, pady=3)
        search_box.pack(side="left")
        if ImageTk is not None:
            s_ico = ImageTk.PhotoImage(render_vector_icon("search", 12, theme.muted), master=self.window)
            self._search_ico_photo = s_ico
            tk.Label(search_box, image=s_ico, bg=theme.panel_2, bd=0).pack(side="left", padx=(0, 5))
        self._query_placeholder = "Filter elements..."
        self._query_is_placeholder = True
        self.filter_entry = tk.Entry(
            search_box, textvariable=self.query, width=15,
            bg=theme.panel_2, fg=theme.muted, insertbackground=theme.accent_hi,
            relief="flat", bd=0, highlightthickness=0, font=("Segoe UI", 8),
        )
        self.filter_entry.insert(0, self._query_placeholder)

        def _search_focus_in(_e):
            if self._query_is_placeholder:
                self._query_is_placeholder = False
                self.filter_entry.delete(0, "end")
                self.filter_entry.configure(fg=theme.text)

        def _search_focus_out(_e):
            if not self.filter_entry.get().strip():
                self._query_is_placeholder = True
                self.filter_entry.configure(fg=theme.muted)
                self.filter_entry.insert(0, self._query_placeholder)

        self.filter_entry.bind("<FocusIn>", _search_focus_in)
        self.filter_entry.bind("<FocusOut>", _search_focus_out)
        self.filter_entry.pack(side="left")
        self.query.trace_add("write", self.filter_changed)
        ctrl_win_id = canvas.create_window(ctrl_x, center_y, window=controls, anchor="w")

        self.apply_button = RoundedButton(
            canvas, "Apply layout", lambda: self.close(True), theme,
            primary=True, compact=True, radius=7, font_size=8, padx=10, pady=4, outer_bg=theme.panel,
        )
        self.cancel_button = RoundedButton(
            canvas, "Cancel", lambda: self.close(False), theme,
            compact=True, radius=7, font_size=8, padx=9, pady=4, outer_bg=theme.panel,
        )
        right_items = [
            (canvas.create_window(0, center_y, window=self.apply_button, anchor="e"), self.apply_button),
            (canvas.create_window(0, center_y, window=self.cancel_button, anchor="e"), self.cancel_button),
        ]
        state = {"width": 0}

        def layout_header(event=None):
            req_ctrl_w = max(460, controls.winfo_reqwidth())
            req_right_w = sum(max(w.winfo_width(), w.winfo_reqwidth()) + 6 for _, w in right_items) + 18
            target_w = min(max(ctrl_x + req_ctrl_w + req_right_w, 860), max(860, self.screen[2] - 40))
            if target_w != int(canvas["width"]):
                canvas.configure(width=target_w)
            width = target_w
            if width != state["width"]:
                state["width"] = width
                art = render_header_backdrop(theme, width, banner_h)
                if art is not None:
                    # Smooth gradient: subtle theme banner behind logo/wordmark fading into solid theme.panel for seamless controls
                    panel_rgba = hex_to_rgba(theme.panel, 255)
                    bg_rgba = art.convert("RGBA")
                    overlay = Image.new("RGBA", (width, banner_h), panel_rgba)
                    fade = Image.new("L", (width, 1), 255)
                    fade_px = fade.load()
                    art_end = max(120, min(width - 40, ctrl_x + 12))
                    for px_x in range(width):
                        if px_x < art_end:
                            t_f = max(0.0, min(1.0, (px_x - 40) / max(1.0, float(art_end - 40))))
                            fade_px[px_x, 0] = int(round(115 + 140 * t_f))
                        else:
                            fade_px[px_x, 0] = 255
                    alpha_mask = fade.resize((width, banner_h))
                    merged = Image.composite(overlay, bg_rgba, alpha_mask)
                    # Clip to crisp 2x-supersampled pill (respects global rounded/square corners) with 1px panel_border
                    aa = 2
                    sw, sh = width * aa, banner_h * aa
                    bar_r = ui_radius(10) * aa
                    mask = Image.new("L", (sw, sh), 0)
                    if bar_r > 0:
                        ImageDraw.Draw(mask).rounded_rectangle((aa, aa, sw - aa - 1, sh - aa - 1), radius=bar_r, fill=255)
                    else:
                        ImageDraw.Draw(mask).rectangle((aa, aa, sw - aa - 1, sh - aa - 1), fill=255)
                    mask_small = mask.resize((width, banner_h), Image.Resampling.LANCZOS)
                    pill = Image.new("RGBA", (width, banner_h), hex_to_rgba(canvas_bg, 255))
                    pill.paste(merged, (0, 0), mask_small)
                    rim_im = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
                    if bar_r > 0:
                        ImageDraw.Draw(rim_im).rounded_rectangle(
                            (aa, aa, sw - aa - 1, sh - aa - 1), radius=bar_r,
                            outline=hex_to_rgba(theme.panel_border, 255), width=aa,
                        )
                    else:
                        ImageDraw.Draw(rim_im).rectangle(
                            (aa, aa, sw - aa - 1, sh - aa - 1),
                            outline=hex_to_rgba(theme.panel_border, 255), width=aa,
                        )
                    pill = Image.alpha_composite(pill, rim_im.resize((width, banner_h), Image.Resampling.LANCZOS))
                    bg_photo = ImageTk.PhotoImage(pill, master=self.window)
                    self._toolbar_backdrop_photo = bg_photo
                    canvas.itemconfigure(bg_item, image=bg_photo)
            cursor = width - 10
            for win_id, widget in right_items:
                canvas.coords(win_id, cursor, center_y)
                cursor -= max(widget.winfo_width(), widget.winfo_reqwidth()) + 6
            canvas.coords(ctrl_win_id, ctrl_x, center_y)

        canvas.bind("<Configure>", layout_header)
        canvas.after_idle(layout_header)

    def _hide_selected_btn(self):
        if self.selected:
            self.hidden.add(self.selected)
            self.selected = None
            self.group = []
            self.draw()

    def button(self, parent, label, callback, side="left", primary=False, pack=True):
        theme = getattr(self, "theme", None) or get_app_theme()
        button = RoundedButton(
            parent, label, callback, theme,
            primary=primary, compact=True, radius=7, font_size=8, padx=9, pady=4,
            outer_bg=parent.cget("bg"),
        )
        if pack:
            button.pack(side=side, padx=2)
        return button

    def dropdown(self, parent, title, entries):
        def open_menu():
            x = button.winfo_rootx() - self.window.winfo_rootx()
            y = button.winfo_rooty() - self.window.winfo_rooty() + button.winfo_height() + 3
            self.menu.open(x, y, title, entries())

        button = self.button(parent, title + "  \u25be", open_menu)
        return button

    def label(self, key):
        return self.labels.get(key, key.title())

    def select(self, name):
        self.picking_target = False
        self.selected = name
        self.group = [name]
        self.hidden.discard(name)
        self.canvas.focus_set()
        self.draw()

    def _deselect(self, name):
        if name in self.group:
            self.group.remove(name)
        if self.selected == name:
            self.selected = self.group[-1] if self.group else None

    def extend_selection(self, event):
        key = self.pick(event)
        if key:
            self.picking_target = False
            if key in self.group:
                self._deselect(key)
            else:
                self.group.append(key)
                self.selected = key
            self.canvas.focus_set()
            self.draw()
        return "break"

    def select_module(self, event):
        key = self.pick(event)
        if key and _layout_selection_group(key):
            self.picking_target = False
            self.end_drag()
            self.group = list(_toggle_layout_selection(self.group, self.hit_order, key))
            self.selected = self.group[-1] if self.group else None
            self.canvas.focus_set()
            self.draw()
        return "break"

    def escape(self, _event=None):
        if self.menu.dismiss():
            return "break"
        if self.group or self.picking_target:
            self.picking_target = False
            if self.group:
                self._deselect(self.group[-1])
            self.end_drag()
            self.draw()
        else:
            self.close(False)
        return "break"

    def expand_toolbar(self, y=8):
        self.tab.place_forget()
        self.panel.place(relx=0.5, y=y, anchor="n")
        dock = getattr(self, "bottom_dock", None)
        if dock is not None and dock.winfo_exists():
            if y >= 0:
                dock.place(relx=0.5, rely=1.0, y=-14, anchor="s")
            else:
                dock.place_forget()

    def update_toolbar(self):
        if self.intro is not None or self.menu.frame is not None:
            return
        p = self.panel
        x, y = (p.winfo_pointerx() - p.winfo_rootx(), p.winfo_pointery() - p.winfo_rooty())
        if self.hover_controls.get() and not (0 <= x < p.winfo_width() and 0 <= y < p.winfo_height()):
            p.place_forget()
            self.tab.place(relx=0.5, y=0, anchor="n")
        else:
            self.expand_toolbar()

    def animate_intro(self, started):
        self.intro_job = None
        elapsed = time.perf_counter() - started
        duration = getattr(self.intro, "duration", INTRO_DURATION)
        if elapsed >= duration:
            self.finish_intro()
            return
        entrance = max(0.0, min(1.0, (elapsed - 0.16) / 0.42))
        fade = entrance ** 2 * (3 - 2 * entrance)
        if entrance < 1 or self.window.attributes("-alpha") < 1:
            self.window.attributes("-alpha", fade)
            slide = 1 - (1 - entrance) ** 3
            self.expand_toolbar(round(8 - (1 - slide) * (self.panel.winfo_reqheight() + 12)))
        if elapsed >= 0.16 and not self.scene_revealed:
            self.reveal_scene()
        if entrance >= 1 and duration > INTRO_DURATION and not getattr(self, "_intro_settled", False):
            self._intro_settled = True
            self.draw_grid()
        self.intro.draw(elapsed)
        # Use absolute frame deadlines so rendering time does not accumulate into the interval.
        now = time.perf_counter()
        next_frame = math.floor((now - started) * INTRO_FPS) + 1
        deadline = started + next_frame / INTRO_FPS
        self.intro_job = self.window.after(max(1, math.ceil(1000 * (deadline - now))), self.animate_intro, started)

    def reveal_scene(self):
        self.scene_revealed = True
        self.canvas.itemconfigure("handles", state="normal")
        self.update_skill_glows()

    def owns_foreground(self, hwnd):
        return hwnd is not None and hwnd in (self.hwnd, self.source_window)

    def set_visible(self, visible):
        if visible == self.visible:
            return
        self.visible = visible
        if visible:
            self.window.deiconify()
            self.window.lift()
            self.update_cursor_light()
            self.update_skill_glows()
        else:
            self.menu.dismiss(restore_focus=False)
            self.finish_intro()
            self.end_drag()
            self.draw()
            self.update_cursor_light()
            self.window.withdraw()

    def finish_intro(self):
        if self.intro is None:
            return
        if self.intro_job is not None:
            self.window.after_cancel(self.intro_job)
            self.intro_job = None
        self.intro.close()
        self.intro = None
        self.window.attributes("-alpha", 1.0)
        self.reveal_scene()
        self.expand_toolbar()
        self.draw_grid()

    def update_cursor_light(self):
        if self.cursor_job is not None:
            self.window.after_cancel(self.cursor_job)
            self.cursor_job = None
        c = self.canvas
        c.delete("cursor_light")
        if self.visible and self.cursor_light.get():
            theme = getattr(self, "theme", None) or get_app_theme()
            x, y = c.winfo_pointerx() - c.winfo_rootx(), c.winfo_pointery() - c.winfo_rooty()
            for radius, color in ((15, theme.accent), (18, theme.cursor_ring)):
                c.create_oval(x-radius, y-radius, x+radius, y+radius, outline=color, tags="cursor_light")
            self.cursor_job = self.window.after(32, self.update_cursor_light)

    def update_skill_glows(self):
        if self.skill_glow_job is not None:
            self.window.after_cancel(self.skill_glow_job)
            self.skill_glow_job = None
        if not (self.visible and self.scene_revealed and self.skill_glow_items):
            return
        frame = sustained_ready_frame(time.monotonic())
        self.skill_glow_photos = [photo(frame) for _, photo in self.skill_glow_items]
        for (item, _), photo in zip(self.skill_glow_items, self.skill_glow_photos):
            self.canvas.itemconfigure(item, image=photo)
        self.skill_glow_job = self.window.after(round(CD_GLOW_FRAME_SECONDS * 1000), self.update_skill_glows)

    def filter_changed(self, *_):
        if getattr(self, "_query_is_placeholder", False):
            return
        self.group = [key for key in self.group if self.matches(key)]
        if self.selected not in self.group:
            self.picking_target = False
            self.selected = self.group[-1] if self.group else None
            self.end_drag()
        self.draw()

    def matches(self, key):
        if getattr(self, "_query_is_placeholder", False):
            return True
        return self.query.get().strip().casefold() in self.label(key).casefold()

    def draw_grid(self):
        c = self.canvas
        c.delete("grid")
        if self.grid.get() and (self.intro is None or getattr(self, "_intro_settled", False)):
            theme = getattr(self, "theme", None) or get_app_theme()
            _, _, width, height = self.screen
            ink = theme.accent if self.bright_grid.get() else mix_hex(theme.ink, theme.grid_dim, 0.24)
            step, _ = GRID_SIZES[self.grid_size]
            dot_step = max(step, 24)
            for x in range(0, width, dot_step):
                c.create_line(x, 0, x, height, fill=ink, dash=(1, 7), tags="grid")
            for y in range(0, height, dot_step):
                c.create_line(0, y, width, y, fill=ink, dash=(1, 7), tags="grid")
            # Crisp subtle solid center crosshair axes and diamond reticle (matching layout_editor_after.png)
            cx, cy = width // 2, height // 2
            axis_col = mix_hex(theme.ink, theme.accent, 0.34)
            c.create_line(cx, 0, cx, height, fill=axis_col, width=1, tags="grid")
            c.create_line(0, cy, width, cy, fill=axis_col, width=1, tags="grid")
            r = 18
            c.create_polygon(cx, cy - r, cx + r, cy, cx, cy + r, cx - r, cy, fill="", outline=axis_col, width=1, tags="grid")
            c.tag_lower("grid")

    def _fit_slot_coordinates(self, x, y, width, height):
        max_text_height = height - self.slot_coordinate_fonts[-1][1]
        for lines in ((f"{x}, {y}",), (f"{x},", str(y))):
            for font, line_height in self.slot_coordinate_fonts:
                text_height = line_height * len(lines)
                if text_height <= max_text_height and all(font.measure(line) <= width for line in lines):
                    return "\n".join(lines), font, text_height
        return None

    def draw(self):
        theme = getattr(self, "theme", None) or get_app_theme()
        self.rects, self.parents = self.scene(self.anchors)
        c = self.canvas
        c.delete("handles", "guides", "resource_wing")
        skill_glows = getattr(self, "skill_glows", None)
        if skill_glows is not None:
            self.skill_glow_items.clear()
            self.skill_glow_photos.clear()
        if self.paint_wings is not None:
            self.paint_wings(c, self.rects)
        gx, gy = self.guides
        _, _, width, height = self.screen
        if gx is not None:
            x = gx.coordinate
            c.create_line(x, 0, x, height, fill=theme.accent, tags="guides")
        if gy is not None:
            y = gy.coordinate
            c.create_line(0, y, width, y, fill=theme.accent, tags="guides")
        targets = {guide.element for guide in self.guides if guide is not None}
        names = [key for key in self.rects if key not in self.hidden and self.matches(key)]
        names.sort(key=lambda key: key == self.selected)
        self.hit_order = names
        coordinates = []
        show_coordinates = self.coordinates.get()
        _SEMANTIC_TINTS = {
            "life": "#b8353b",
            "shield": "#3db6d4",
            "mana": "#3878d4",
            "ward": "#7f68d4",
            "rage": "#d48538",
            "spirit": "#a97cd8",
        }
        for key in names:
            x, y, w, h = self.rects[key]
            selected = key in self.group
            target = key in targets
            base_body = theme.panel_2 if self.dark_handles.get() else theme.handle_light
            tint = _SEMANTIC_TINTS.get(key)
            if tint is None and "buff" in str(key).lower():
                tint = "#3b9c69"
            elif tint is None and "debuff" in str(key).lower():
                tint = "#b84444"
            if self.dark_handles.get() and tint is not None:
                body = mix_hex(base_body, tint, 0.24 if selected else 0.14)
                outline = theme.accent_hi if (selected or target) else mix_hex(theme.handle_outline, tint, 0.45)
            else:
                body = theme.panel_3 if (selected or target) else base_body
                outline = theme.accent_hi if (selected or target) else theme.handle_outline
            c.create_rectangle(x, y, x+w-1, y+h-1, fill=body,
                               outline=outline,
                               width=2 if selected else 1,
                               tags=("handles", "snap_target") if target else "handles")
            if selected:
                hs = 3
                for hx, hy in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)):
                    c.create_rectangle(hx - hs, hy - hs, hx + hs, hy + hs, fill=theme.accent_hi, outline=theme.bg, tags="handles")
            if str(key).startswith("row:") and w >= 90 and h >= 24:
                # Subtle dashed icon-free slot subdivisions inside skill rows for clear slot alignment.
                n_slots = max(2, min(6, round(w / max(24.0, float(h)))))
                slot_col = mix_hex(body, theme.muted, 0.38)
                for si in range(1, n_slots):
                    sx_i = round(x + si * w / n_slots)
                    c.create_line(sx_i, y + 3, sx_i, y + h - 3, fill=slot_col, dash=(2, 3), tags="handles")
            if skill_glows is not None:
                for glow_x, glow_y, photo in skill_glows(key):
                    item = c.create_image(glow_x, glow_y, anchor="nw", tags=("handles", "skill_glow"))
                    self.skill_glow_items.append((item, photo))
            label = self.label(key)
            if w < 75 and key in self.labels and " " in label:
                words = label.split()
                label = words[-1] if key.startswith("skill:") else words[0][:1] + words[-1]
            label_y = y + h / 2.0 - 1.0
            label_font = ("Segoe UI", max(6, min(9, h // 2)), "bold" if selected else "normal")
            rel_ax, rel_ay = centered_position_origin((x, y, w, h), self.screen)
            rel_x, rel_y = x - rel_ax, y - rel_ay
            wide_bar = (w >= 120 and h >= 18 and key not in ICON_SLOT_GROUPS and not key.startswith("skill:"))
            if show_coordinates:
                text, font = f"{rel_x}, {rel_y}", self.coordinate_font
                pad = 2 if min(w, h) >= 24 else 1
                available_height = h - 2 * pad - 1
                fitted = (self._fit_slot_coordinates(rel_x, rel_y, w - 2 * (pad + 1), available_height)
                          if (key in ICON_SLOT_GROUPS or key.startswith("skill:")) else None)
                if wide_bar:
                    coordinates.append((x + w - 7, y + h / 2.0 - 1.0, "e", text, font, selected))
                elif fitted:
                    text, font, text_height = fitted
                    ax, ay, anchor = x + pad + 1, y + pad, "nw"
                    name_room = available_height - text_height
                    label_height = self.slot_label_height
                    if label_height > name_room:
                        label_font, label_height = next(
                            (name_font, height) for name_font, height in self.slot_coordinate_fonts if height <= name_room
                        )
                    label_y = max(label_y, y + pad + 1 + text_height + label_height / 2)
                    coordinates.append((ax, ay, anchor, text, font, selected))
                else:
                    size = font.measure(text)
                    if h >= 30 and w >= size + 6:
                        ax, ay, anchor = x + 3, y + 2, "nw"
                    elif w >= 2 * size + 72:
                        ax, ay, anchor = x + 3, y + h / 2, "w"
                    else:
                        ax, ay, anchor = x, y - 1, "sw"
                    coordinates.append((ax, ay, anchor, text, font, selected))
            if wide_bar:
                c.create_text(x + 8, label_y, text=label, fill=theme.text, font=label_font, anchor="w", tags="handles")
            else:
                c.create_text(x+w/2, label_y, text=label, fill=theme.text, font=label_font, tags="handles")
        for ax, ay, anchor, text, font, selected in coordinates:
            c.create_text(ax, ay, anchor=anchor, text=text, fill=theme.accent_hi if selected else theme.accent,
                          font=font, tags="handles")
        # Floating Center gap pill above the center crosshair when flanking life & mana bars are visible
        if "life" in self.rects and "mana" in self.rects:
            lx, _, lw, _ = self.rects["life"]
            mx, _, _, _ = self.rects["mana"]
            gap_px = round((mx - (lx + lw)) / max(0.01, float(self.sx)))
            if gap_px > 0:
                cx, cy = width // 2, height // 2
                gap_txt = f"Center gap · {gap_px} px"
                gw, gh = max(116, len(gap_txt) * 6 + 20), 22
                gy = max(62, cy - 48)
                gap_r = ui_radius(7)
                if gap_r > 0:
                    c.create_polygon(
                        rounded_rect_points(cx - gw // 2, gy - gh // 2, cx + gw // 2, gy + gh // 2, gap_r),
                        smooth=False,
                        fill=mix_hex(theme.panel, theme.accent, 0.14),
                        outline=mix_hex(theme.panel, theme.accent, 0.65),
                        width=1, tags="handles",
                    )
                else:
                    c.create_rectangle(
                        cx - gw // 2, gy - gh // 2, cx + gw // 2, gy + gh // 2,
                        fill=mix_hex(theme.panel, theme.accent, 0.14),
                        outline=mix_hex(theme.panel, theme.accent, 0.65),
                        width=1, tags="handles",
                    )
                c.create_text(cx, gy, text=gap_txt, fill=theme.accent_hi, font=("Segoe UI", 8, "bold"), tags="handles")
        if not self.scene_revealed:
            c.itemconfigure("handles", state="hidden")
        if skill_glows is not None:
            self.update_skill_glows()
        count = len(self.group)
        label = f"{count} selected" if count > 1 else self.label(self.selected) if self.selected else "Select element"
        self.selector.configure(text=f"{theme.section_glyph}  {label}  \u25be")
        self.actions.configure(state="normal" if count == 1 else "disabled")
        if hasattr(self, "hide_button"):
            self.hide_button.configure(state="normal" if count == 1 else "disabled")
        if count > 1:
            self.note.configure(text="Multiple  \u25be", state="disabled")
            self.set_fields("", "")
        elif self.selected:
            placement = self.anchors.get(self.selected, {})
            links = [placement[role] for role in SNAP_ROLES if role in placement and placement[role]["target"] in self.rects]
            attachments = ", ".join(f'{self.label(link["target"])} {link["edge"]}' for link in links or [self.active_link()])
            rect = self.rects[self.selected]
            ax, ay = centered_position_origin(rect, self.screen)
            self.set_fields(rect[0] - ax, rect[1] - ay)
            self.note.configure(text=f"{attachments}  \u25be", state="normal")
        else:
            self.note.configure(text="Anchor  \u25be", state="disabled")
            self.set_fields("", "")

    def selector_entries(self):
        return [(self.label(key), lambda k=key: self.select(k)) for key in self.rects if self.matches(key)]

    def grid_entries(self):
        return [(("\u2713  " if self.grid.get() and size == self.grid_size else "") + size,
                 lambda s=size: self.choose_grid(s)) for size in GRID_SIZES] + [("Off", self.choose_grid)]

    def choose_grid(self, size=None):
        if size is not None:
            self.grid_size = size
        self.grid.set(size is not None)
        theme = getattr(self, "theme", None) or get_app_theme()
        self.grid_choice.configure(
            text=f"Grid: {size or 'Off'}  \u25be",
            accent_tint=theme.accent if self.grid.get() else None,
        )
        self.draw_grid()

    def view_entries(self):
        entries = [(("\u2713  " if variable.get() else "") + title, lambda v=variable, fn=callback: self.toggle_view(v, fn))
                   for title, variable, callback in (
                       ("Dark handles", self.dark_handles, self.draw),
                       ("Bright grid lines", self.bright_grid, self.draw_grid),
                       ("Cursor light", self.cursor_light, self.update_cursor_light),
                       ("Reveal toolbar on hover", self.hover_controls, self.update_toolbar),
                   )] + [("Show hidden handles", self.show_hidden)]
        if self.extra_view_entries is not None:
            entries.extend(self.extra_view_entries())
        return entries

    @staticmethod
    def toggle_view(variable, callback):
        variable.set(not variable.get())
        callback()

    def set_fields(self, x, y):
        for entry, value in zip(self.entries, (x, y)):
            if entry.get() != str(value):
                entry.delete(0, "end")
                entry.insert(0, str(value))

    def link_at(self, target="screen", edge="center", *, key=None):
        rect = self.rects[key or self.selected]
        dest = self.screen if target == "screen" else self.rects[target]
        return anchor_link(rect, dest, target, edge, sx=self.sx, sy=self.sy)

    def active_link(self, key=None):
        key = key or self.selected
        return active_anchor_link(self.anchors.get(key, {}), self.rects) or self.link_at(key=key)

    def limit_move(self, x, y, keys):
        origin_x, origin_y = self.rects[self.selected][:2]
        dx, dy = limit_group_delta((self.rects[key] for key in keys), self.screen, x - origin_x, y - origin_y)
        return origin_x + dx, origin_y + dy

    def move_to(self, x, y):
        origin_x, origin_y = self.rects[self.selected][:2]
        dx, dy = x - origin_x, y - origin_y
        self.anchors.update(_move_layout_group(self.group, self.rects, self.anchors, self.parents, self.screen,
                                               dx, dy, sx=self.sx, sy=self.sy))
        self.draw()

    def hold_icon_followers(self, selected):
        for key in _unselected_icon_followers(selected, self.parents, self.anchors):
            self.anchors[key] = {"primary": self.link_at(key=key)}

    def apply_offsets(self, event=None):
        if len(self.group) == 1:
            try:
                dx, dy = (int(entry.get()) for entry in self.entries)
            except ValueError:
                self.note.configure(text="Enter whole-pixel offsets for X and Y.")
                return "break"
            rect = self.rects[self.selected]
            ax, ay = centered_position_origin(rect, self.screen)
            if (rect[0] - ax, rect[1] - ay) != (dx, dy):
                self.move_to(*self.limit_move(ax + dx, ay + dy, self.group))
            if event is None or getattr(event, "type", None) == tk.EventType.KeyPress:
                self.canvas.focus_set()
        return "break"

    def pick(self, event):
        for key in reversed(self.hit_order):
            x, y, w, h = self.rects[key]
            if x <= event.x < x+w and y <= event.y < y+h:
                return key
        return None

    def press(self, event):
        key = self.pick(event)
        if key and self.picking_target:
            if depends_on(key, self.selected, self.anchors, self.parents):
                self.note.configure(text="Choose a target that does not follow this element.")
                return
            rect = self.rects[self.selected]
            def distance(edge):
                x, y = attachment_origin(rect, self.rects[key], edge, gap=SNAP_GAP)
                return (rect[0] - x)**2 + (rect[1] - y)**2
            self.picking_target = False
            self.anchor(key, min(EDGES, key=distance), "primary", True)
        elif key:
            if key in self.group:
                self.selected = key
                self.canvas.focus_set()
                self.draw()
            else:
                self.select(key)
            self.drag = event.x, event.y, self.rects, self.anchors.copy(), self.parents
            self.drag_moved = False
            visible = {name: self.rects[name] for name in self.hit_order}
            self.drag_targets = snap_targets(visible, self.group, self.anchors, self.parents)

    def move(self, event):
        if self.drag is None:
            return
        grab_x, grab_y, rects, anchors, parents = self.drag
        dx, dy = event.x - grab_x, event.y - grab_y
        if not self.drag_moved and max(abs(dx), abs(dy)) < 4:
            return
        self.drag_moved = True
        free_move = bool(getattr(event, "state", 0) & CONTROL_MASK)
        grid = GRID_SIZES[self.grid_size][1] if self.grid.get() and not free_move else 1
        (dx, dy), self.guides = snap_drag(rects[self.selected], (rects[key] for key in self.group),
                                         self.drag_targets, self.screen, dx, dy, grid=grid,
                                         snap=self.snap_elements.get() and not free_move, previous_guides=self.guides,
                                         scale=(self.sx, self.sy))
        moved = _move_layout_group(self.group, rects, anchors, parents, self.screen, dx, dy,
                                   sx=self.sx, sy=self.sy, snap_key=self.selected, guides=self.guides)
        self.anchors = {**anchors, **moved}
        self.draw()

    def release(self, event):
        if self.drag is None:
            return
        self.move(event)
        self.end_drag()
        self.draw()

    def end_drag(self):
        self.drag = None
        self.guides = (None, None)

    def nudge(self, event, dx, dy):
        if self.selected and self.menu.frame is None and event.widget not in (*self.entries, self.filter_entry):
            x, y, _, _ = self.rects[self.selected]
            self.move_to(*self.limit_move(x+dx, y+dy, self.group))
            return "break"

    def anchor(self, target, edge, role, snap=False):
        link = self.link_at(target, edge)
        if role == "primary" and snap:
            self.hold_icon_followers((self.selected,))
        placement = self.anchors.setdefault(self.selected, {})
        placement.setdefault("primary", self.link_at())
        if target != "screen":
            placement.setdefault("fallback", self.link_at())
        if snap:
            link.update(x=0, y=0)
            if target != "screen":
                link["gap"] = True
        if role == "primary":
            for snap_role in SNAP_ROLES:
                placement.pop(snap_role, None)
        placement[role] = link
        self.draw()

    def reset(self):
        self.anchors.pop(self.selected, None)
        self.draw()

    def pick_target(self):
        self.picking_target = True
        self.note.configure(text="")
        self.canvas.focus_set()

    def change_size(self, title, settings, field, low, high, on_apply=None):
        def apply(size):
            if on_apply is not None:
                on_apply(size)
            elif self.selected in ICON_SLOT_GROUPS:
                group, _ = ICON_SLOT_GROUPS[self.selected]
                self.set_icon_geometry(group, field, size, self.anchors)
            else:
                settings[field] = size
            self.draw()

        current = settings if on_apply is not None else settings[field]
        self.menu.edit_number(*self.menu.location, title, current, low, high, apply)

    def action_entries(self):
        entries = []
        for opt in self.size_options(self.selected):
            if len(opt) == 6:
                title, current_val, _field, low, high, on_apply = opt
                entries.append((f"{title}: {current_val}",
                                lambda t=title, v=current_val, lo=low, hi=high, cb=on_apply:
                                self.change_size(t, v, None, lo, hi, cb)))
            else:
                title, settings, field, low, high = opt
                entries.append((f"{title}: {settings[field]}",
                                lambda args=(title, settings, field, low, high): self.change_size(*args)))
        if self.extra_actions is not None:
            entries.extend(self.extra_actions(self.selected))
        entries.extend([
            ("Select snap target…", self.pick_target),
            ("Center on screen", lambda: self.anchor("screen", "center", "primary", True)),
            ("Relative to screen", [
                (edge.title(), lambda e=edge: self.anchor("screen", e, "primary")) for edge in SCREEN_POINTS
            ]),
        ])
        targets = [name for name in self.rects
                   if not depends_on(name, self.selected, self.anchors, self.parents)]
        for role, title in (("primary", "Snap to element"), ("fallback", "Fallback anchor")):
            choices = [(self.label(name), [
                (edge.title(), lambda n=name, e=edge, r=role: self.anchor(n, e, r, True)) for edge in EDGES
            ]) for name in targets]
            if role == "fallback":
                choices.insert(0, ("Screen center", lambda: self.anchor("screen", "center", "fallback")))
            if choices:
                entries.append((title, choices))
        entries.append(("Restore saved base position", self.reset))
        return entries

    def context(self, event):
        key = self.pick(event)
        if key:
            self.select(key)
            self.menu.open(event.x, event.y, self.label(key), self.action_entries())

    def hide(self, event):
        key = self.pick(event)
        if key:
            self.picking_target = False
            self.hidden.add(key)
            self._deselect(key)
            self.end_drag()
            self.draw()
        return "break"

    def show_hidden(self):
        self.hidden.clear()
        self.draw()

    def replace_anchors(self, anchors):
        self.anchors = copy.deepcopy(anchors)
        self.selected = None
        self.group.clear()
        self.hidden.clear()
        self.picking_target = False
        self.end_drag()
        self.draw()

    def close(self, save):
        self.menu.dismiss(restore_focus=False)
        self.finish_intro()
        if self.skill_glow_job is not None:
            self.window.after_cancel(self.skill_glow_job)
            self.skill_glow_job = None
        if self._toolbar_eye_anim is not None:
            self._toolbar_eye_anim.stop()
            self._toolbar_eye_anim = None
        if self.cursor_job is not None:
            self.window.after_cancel(self.cursor_job)
            self.cursor_job = None
        self.toolbar_logo = None
        self.toolbar_wordmark = None
        self._toolbar_backdrop_photo = None
        self.window.destroy()
        self.finish(self.anchors if save else None)
