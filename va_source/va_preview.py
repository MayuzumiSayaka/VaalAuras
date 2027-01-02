"""Interactive HUD preview and drag-and-drop editing in the main window."""

import math
import time
import tkinter as tk
from collections import defaultdict
from tkinter import ttk

from PIL import Image, ImageDraw

from va_boss_tracking import BOSS_ICON_SIZE_RANGE
from va_charms import sample_charms
from va_config import (
    BAR_HEIGHT_RANGE,
    BAR_LABELS,
    BAR_WIDTH_RANGE,
    CHARM_LAYOUT_RANGES,
    CHARM_SLOT_KEYS,
    CONTROL_MASK,
    CUSTOM_EFFECT_BARS,
    DEBUFF_LAYOUT_RANGES,
    DEFAULT_SETTINGS,
    EFFECT_BAR_WIDTH_RANGE,
    EFFECT_GROUPS,
    EFFECT_SLOT_GROUPS,
    EXERTED_HEIGHT_RANGE,
    EXERTED_WIDTH_RANGE,
    FLASK_LABELS,
    FLASK_LAYOUT_RANGES,
    FLASK_SLOT_KEYS,
    FUEL_HEIGHT_RANGE,
    FUEL_WIDTH_RANGE,
    ICON_SLOT_GROUPS,
    ICON_SLOT_KEYS,
    LAYOUT_GRID,
    OVERLAY_ALPHA_MODULES,
    REFERENCE_SIZE,
    RESOURCE_GLOBE_SIZE_RANGE,
    SAMPLE_VALUES,
    SIDE_ORDER,
    SKILL_SLOT_SIZE_RANGE,
    STACK_BAR_HEIGHT_RANGE,
    STACK_BAR_WIDTH_RANGE,
    STAT_NAMES,
    active_fuel_skills,
    active_stack_bars,
    active_warcry_skills,
    app_theme_name,
    effect_bar_label,
    exerted_counter_config,
    fuel_counter_config,
    is_warcry_skill,
    parse_stack_bar_key,
    resource_globe_members,
)
from va_effect_glow import effect_glow_frame
from va_flasks import sample_flasks
from va_hud_layout import (
    _editable_layout, _hidden_live_bars, _hidden_live_skills, _layout_selection_group, _move_layout_group,
    _toggle_layout_selection, divinity_wing_layout,
)
from va_layout_anchors import centered_position_origin, limit_group_delta, snap_drag, snap_targets
from va_layout_menu import LayoutMenu
from va_layout_presets import SKILL_BINDING_FIELDS
from va_overlay import (
    ImageTk, _animate_resource_glows, _animate_resource_textures, _create_resource_bar, _draw_divinity_wings,
    _globe_label_padding, _update_resource_bar,
)
from va_perf_monitor import PerfGraphWidget
from va_preview_layer import PreviewOpacityLayer
from va_theme import get_app_theme, hex_to_rgba, render_modern_canvas_backdrop, text_field_options
from va_ui_kit import (
    RoundedButton,
    RoundedFrame,
    SegmentedControl,
    is_rounded_ui,
    make_rounded_pill_label,
    mix_hex,
    render_vector_icon,
    ui_radius,
)


def _preview_axis_pixels(rects, scale, axis):
    """Snap shared edges together and keep one-pixel seams between adjacent elements."""
    across = 1 - axis
    starts = defaultdict(list)
    ends = defaultdict(list)
    for rect, minimum in rects:
        start, end = rect[axis], rect[axis] + rect[axis + 2]
        low = rect[across]
        starts[start].append((low, low + rect[across + 2]))
        ends[end].append((start, minimum[axis]))
    seams = {
        rect[axis] + rect[axis + 2]
        for rect, _ in rects
        if any(low < rect[across] + rect[across + 2] and high > rect[across]
               for low, high in starts.get(rect[axis] + rect[axis + 2] + 1, ()))
    }
    step = max(1, round(scale))
    pixels = {}
    group = []
    last = -math.inf
    for edge in sorted(starts.keys() | ends.keys()):
        group.append(edge)
        if edge in seams:
            continue
        # Center a chain of protected seams on its original scaled position.
        span = (len(group) - 1) * step
        origin = max(last, round(((group[0] + edge) * scale - span) / 2))
        for i, coord in enumerate(group):
            for start, minimum in ends.get(coord, ()):
                if start in pixels:
                    origin = max(origin, pixels[start] + minimum - i * step)
        for i, coord in enumerate(group):
            pixels[coord] = origin + i * step
        last = pixels[edge]
        group.clear()
    return pixels


class LayoutPreview:
    """Draw the preview and handle edits to its layout."""

    def _preview_theme(self):
        return get_app_theme(app_theme_name(getattr(self, "settings", None)))

    def _layout_geometry(self, **kwargs):
        return _editable_layout(self.settings, **kwargs)

    def _build_preview(self, parent):
        theme = self._preview_theme()
        toolbar = tk.Frame(parent, bg=theme.panel)
        toolbar.pack(fill="x", padx=14, pady=(10, 8))

        left_head = tk.Frame(toolbar, bg=theme.panel)
        left_head.pack(side="left")
        tk.Label(
            left_head, text="Edit mode", bg=theme.panel, fg=theme.text,
            font=("Segoe UI", 15, "bold"),
        ).pack(side="left")
        res_pill = make_rounded_pill_label(
            left_head, f"{REFERENCE_SIZE[0]} × {REFERENCE_SIZE[1]}",
            bg=theme.panel_2, fg=theme.muted, border=theme.line,
            outer_bg=theme.panel, font_size=8, bold=True, padx=8, pady=2, radius=6,
        )
        res_pill.pack(side="left", padx=(8, 0), pady=(2, 0))

        right_head = tk.Frame(toolbar, bg=theme.panel)
        right_head.pack(side="right")

        reset_btn = RoundedButton(
            right_head, "Reset", self._reset_bar_layout, theme,
            compact=True, icon="reset", icon_color=theme.text, radius=7, padx=9, pady=4, outer_bg=theme.panel,
        )
        reset_btn.pack(side="right")

        layouts = RoundedButton(
            right_head, "Layouts  \u25be", self._open_preview_layouts, theme,
            compact=True, radius=7, padx=9, pady=4, outer_bg=theme.panel,
        )
        layouts.pack(side="right", padx=(0, 6))
        self._preview_layout_button = layouts

        snap_var = tk.BooleanVar(value=bool(self.settings.get("preview_snap", True)))
        self._preview_snap_var = snap_var
        snap_btn = RoundedButton(
            right_head, "Snap", lambda: toggle_snap(), theme,
            compact=True, icon="snap",
            icon_color=theme.accent_hi if snap_var.get() else theme.muted,
            accent_tint=theme.accent if snap_var.get() else None,
            radius=7, padx=9, pady=4, outer_bg=theme.panel,
        )

        def sync_snap_btn():
            active = bool(snap_var.get())
            snap_btn._icon_color = theme.accent_hi if active else theme.muted
            snap_btn.configure(accent_tint=theme.accent if active else None)

        def toggle_snap():
            val = not bool(snap_var.get())
            snap_var.set(val)
            self.settings["preview_snap"] = val
            sync_snap_btn()
            self._schedule_save()

        sync_snap_btn()
        snap_btn.pack(side="right", padx=(0, 6))

        self.preview_mode = tk.StringVar(value="Sample")
        self._preview_mode_seg = SegmentedControl(
            right_head,
            self.preview_mode,
            (("Sample", "Sample"), ("Live", "Live")),
            theme,
            command=self._refresh_preview,
            compact=True,
            equal_width=False,
        )
        self._preview_mode_seg.pack(side="right", padx=(0, 6))

        # Clipping host frame keeps self.preview pinned at (0,0) during live window drags so
        # Tk's Canvas ConfigureNotify never repaints all 500+ items on every resize pixel.
        self._preview_host = tk.Frame(
            parent, bg=theme.panel, bd=0, highlightthickness=0,
        )
        self.preview = tk.Canvas(
            self._preview_host, bg=theme.ink, bd=0, width=120, height=120, takefocus=True,
            highlightthickness=0,
        )
        self._preview_corner_cache = {}
        self._preview_alpha_layers = {}
        self._preview_layout_menu = LayoutMenu(self.root, self.preview, theme=theme)
        self.preview.bind("<ButtonPress-1>", self._preview_press)
        self.preview.bind("<Shift-ButtonPress-1>", lambda event: self._preview_press(event, extend=True))
        self.preview.bind("<Control-Shift-ButtonPress-1>", self._preview_select_module)
        self.preview.bind("<B1-Motion>", self._preview_drag)
        self.preview.bind("<ButtonRelease-1>", self._preview_release)
        self.preview.bind("<Motion>", self._preview_hover)
        self.preview.bind("<Leave>", lambda _event: self.preview.config(cursor=""))
        self.preview.bind("<Escape>", self._preview_escape)
        for key, (dx, dy) in {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.items():
            self.preview.bind(f"<{key}>", lambda _event, dx=dx, dy=dy: self._nudge_bars(dx, dy))

        # Floating rounded contextual selection pill inside bottom-left of the preview viewport
        self._position_bar = self._build_preview_position(self._preview_host)
        self._position_bar.place(x=12, rely=1.0, y=-12, anchor="sw")
        self._position_bar.lift()

        # Separate modular rounded Telemetry Strip card right below Edit mode (1:1 with vaalauras_after.png!)
        perf_cfg = self.settings.get("perf_monitor", {})
        perf_unit = "pct" if perf_cfg.get("unit") == "pct" else "ms"
        perf_parent = getattr(self, "_right_col", parent)
        perf_outer_bg = theme.bg if perf_parent is not parent else theme.panel
        self._perf_dock = RoundedFrame(
            perf_parent, bg=theme.panel, border=theme.line, outer_bg=perf_outer_bg,
            radius=11, padx=12, pady=8,
        )
        self._perf_metric_labels = {}

        def _on_strip_metrics(cpu_s, gpu_tag, gpu_s, ram_s, vram_s, fps_tag):
            labels = self._perf_metric_labels
            if not labels:
                return
            try:
                if "cpu" in labels and labels["cpu"].winfo_exists():
                    labels["cpu"].configure(text=cpu_s)
                if "gpu_tag" in labels and labels["gpu_tag"].winfo_exists():
                    labels["gpu_tag"].configure(text=gpu_tag)
                if "gpu" in labels and labels["gpu"].winfo_exists():
                    labels["gpu"].configure(text=gpu_s)
                if "ram" in labels and labels["ram"].winfo_exists():
                    labels["ram"].configure(text=ram_s)
                if "vram" in labels and labels["vram"].winfo_exists():
                    labels["vram"].configure(text=vram_s)
            except tk.TclError:
                pass

        spark_well = RoundedFrame(
            self._perf_dock, bg=theme.ink, border=theme.line, outer_bg=theme.panel,
            radius=6, padx=2, pady=2,
        )
        spark_well.pack(side="left", padx=(0, 12))
        self._perf_graph = PerfGraphWidget(
            spark_well, width=108, height=30, bg=theme.ink, border=theme.ink, show_border=False,
            unit_mode=perf_unit, compact=True, on_metrics=_on_strip_metrics,
        )
        self._perf_graph.pack()

        eng_col = tk.Frame(self._perf_dock, bg=theme.panel)
        eng_col.pack(side="left", padx=(0, 18))
        self._perf_engine_label = self._label(eng_col, "Engine Idle", theme.text, 9, True, bg=theme.panel)
        self._perf_engine_label.pack(anchor="w")
        self._perf_mode_label = self._label(
            eng_col,
            "System load (%)" if perf_unit == "pct" else "Frame eq. (ms)",
            theme.muted, 8, bg=theme.panel,
        )
        self._perf_mode_label.pack(anchor="w")

        metrics_row = tk.Frame(self._perf_dock, bg=theme.panel)
        metrics_row.pack(side="left", fill="x", expand=True)
        init_zero = "0.0%" if perf_unit == "pct" else "0.00 ms"
        for key, dot_col, tag, default_val in (
            ("cpu", "#e54d4d", "CPU", init_zero),
            ("gpu", "#4f86ff", "GPU", init_zero),
            ("ram", "#1fb59c", "RAM", "0 MB"),
            ("vram", "#e08a2e", "VRAM", "0 MB"),
        ):
            cell = tk.Frame(metrics_row, bg=theme.panel)
            cell.pack(side="left", padx=(0, 18))
            top_l = tk.Frame(cell, bg=theme.panel)
            top_l.pack(anchor="w")
            tk.Label(top_l, text="●", bg=theme.panel, fg=dot_col, font=("Segoe UI", 7)).pack(side="left", padx=(0, 3))
            tag_lbl = tk.Label(top_l, text=tag, bg=theme.panel, fg=theme.muted, font=("Segoe UI", 8, "bold"))
            tag_lbl.pack(side="left")
            val_lbl = tk.Label(cell, text=default_val, bg=theme.panel, fg=theme.text, font=("Segoe UI", 10, "bold"))
            val_lbl.pack(anchor="w")
            self._perf_metric_labels[key] = val_lbl
            if key == "gpu":
                self._perf_metric_labels["gpu_tag"] = tag_lbl

        perf_right = tk.Frame(self._perf_dock, bg=theme.panel)
        perf_right.pack(side="right")

        self._perf_pct_var = tk.BooleanVar(value=(perf_unit == "pct"))
        self._perf_unit_var = tk.StringVar(value=perf_unit)

        def _on_unit_seg_change():
            want_pct = self._perf_unit_var.get() == "pct"
            if bool(self._perf_pct_var.get()) != want_pct:
                self._perf_pct_var.set(want_pct)
            self._on_perf_settings_changed()

        self._perf_unit_seg = SegmentedControl(
            perf_right,
            self._perf_unit_var,
            (("ms", "ms"), ("pct", "%")),
            theme,
            command=_on_unit_seg_change,
            compact=True,
            equal_width=False,
            bg=theme.panel_2,
            outer_bg=theme.panel,
        )
        self._perf_unit_seg.pack(side="left", padx=(0, 6))
        self._perf_pct_chk = self._perf_unit_seg
        self._button(perf_right, "Save log", self.save_session_log, compact=True).pack(side="left", padx=(0, 5))
        self._button(perf_right, "Reset", self._reset_perf_session, compact=True).pack(side="left")

        if perf_cfg.get("enabled", False):
            if perf_parent is not parent:
                self._perf_dock.pack(side="bottom", fill="x", pady=(10, 0))
            else:
                self._perf_dock.pack(side="bottom", fill="x", padx=14, pady=(0, 10))
        self._preview_host.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.preview.place(x=0, y=0, anchor="nw", width=120, height=120)
        self._position_bar.lift()
        self._preview_last_w = 0
        self._preview_last_h = 0
        self._preview_applied_size = (0, 0)
        self._preview_resize_job = None

        def _apply_preview_viewport(w: int, h: int) -> None:
            if not self.preview.winfo_exists():
                return
            w_i, h_i = max(2, int(w)), max(2, int(h))
            if self._preview_applied_size != (w_i, h_i):
                self._preview_applied_size = (w_i, h_i)
                self.preview.place_configure(width=w_i, height=h_i)
                if self._position_bar.winfo_exists():
                    self._position_bar.lift()

        self._apply_preview_viewport = _apply_preview_viewport

        def _flush_preview_resize():
            self._preview_resize_job = None
            if not self._preview_host.winfo_exists() or getattr(self, "_nav_sliding", False):
                return
            iw = max(2, self._preview_host.winfo_width())
            ih = max(2, self._preview_host.winfo_height())
            _apply_preview_viewport(iw, ih)
            self._refresh_preview()

        def _on_preview_host_configure(event):
            new_w = max(2, getattr(event, "width", 0))
            new_h = max(2, getattr(event, "height", 0))
            old_w, old_h = self._preview_last_w, self._preview_last_h
            if new_w == old_w and new_h == old_h:
                return
            self._preview_last_w, self._preview_last_h = new_w, new_h
            if getattr(self, "_nav_sliding", False):
                return
            if old_w <= 0 or old_h <= 0 or not self._preview_host.winfo_viewable():
                _apply_preview_viewport(new_w, new_h)
                self._refresh_preview()
                return
            prev_job = self._preview_resize_job
            if prev_job is not None:
                try:
                    self._preview_host.after_cancel(prev_job)
                except tk.TclError:
                    pass
            self._preview_resize_job = self._preview_host.after(85, _flush_preview_resize)

        def _refresh_preview_corners():
            self._last_preview_sig = None
            self._refresh_preview()

        self._preview_host.refresh_corners = _refresh_preview_corners
        self._preview_host.bind("<Configure>", _on_preview_host_configure)
        self._preview_host.after_idle(
            lambda: _flush_preview_resize() if self._preview_host.winfo_exists() else None
        )

    def _build_preview_position(self, parent):
        theme = self._preview_theme()
        bar = RoundedFrame(
            parent, bg=theme.panel_2, border=theme.panel_border, outer_bg=theme.ink,
            radius=8, padx=10, pady=5,
        )
        self._preview_position = None
        tk.Label(bar, text=theme.section_glyph, bg=theme.panel_2, fg=theme.accent,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
        self._position_label = self._label(bar, "No selection", theme.text, 9, True, bg=theme.panel_2, anchor="w")
        self._position_label.pack(side="left")
        tk.Frame(bar, bg=theme.line, width=1, height=16).pack(side="left", padx=10)
        fields = []
        for axis in ("X", "Y"):
            self._label(bar, axis, theme.muted, 8, True, bg=theme.panel_2).pack(side="left", padx=(0, 4))
            value = tk.StringVar()
            pill = RoundedFrame(bar, bg=theme.panel, border=theme.panel_border, outer_bg=theme.panel_2, radius=5, padx=6, pady=2)
            pill.pack(side="left", padx=(0, 8))
            entry = tk.Entry(
                pill, width=5, textvariable=value, state="disabled", justify="center",
                bg=theme.panel, fg=theme.text, disabledbackground=theme.panel, disabledforeground=theme.muted,
                insertbackground=theme.accent_hi, relief="flat", bd=0, highlightthickness=0,
                font=("Segoe UI", 8, "bold"),
            )
            entry.pack(side="left")
            entry.bind("<Return>", self._apply_preview_position)
            entry.bind("<FocusOut>", self._apply_preview_position)
            entry.bind("<Escape>", self._preview_escape)
            fields.append((entry, value))
        self._position_fields = tuple(fields)
        self._position_apply = None
        tk.Frame(bar, bg=theme.line, width=1, height=16).pack(side="left", padx=(2, 10))
        self._size_bar_wrap = tk.Frame(bar, bg=theme.panel_2)
        self._size_bar_wrap.pack(side="left")
        size_fields = []
        for idx in range(2):
            lbl = self._label(self._size_bar_wrap, "Size" if idx == 0 else "H", theme.muted, 8, True, bg=theme.panel_2)
            value = tk.StringVar()
            pill = RoundedFrame(self._size_bar_wrap, bg=theme.panel, border=theme.panel_border,
                                outer_bg=theme.panel_2, radius=5, padx=6, pady=2)
            entry = tk.Entry(
                pill, width=4, textvariable=value, state="disabled", justify="center",
                bg=theme.panel, fg=theme.text, disabledbackground=theme.panel, disabledforeground=theme.muted,
                insertbackground=theme.accent_hi, relief="flat", bd=0, highlightthickness=0,
                font=("Segoe UI", 8, "bold"),
            )
            entry.pack(side="left")
            entry.bind("<Return>", self._apply_preview_size)
            entry.bind("<FocusOut>", self._apply_preview_size)
            entry.bind("<Escape>", self._preview_escape)
            if idx == 0:
                lbl.pack(side="left", padx=(0, 4))
                pill.pack(side="left", padx=(0, 6))
            size_fields.append((lbl, pill, entry, value))
        self._size_fields = tuple(size_fields)
        self._size_reset_btn = RoundedButton(
            self._size_bar_wrap, "Reset", command=self._reset_preview_size, theme=theme,
            compact=True, outer_bg=theme.panel_2, fixed_height=22, padx=8, font_size=8, radius=5,
        )
        self._preview_size_state = None
        tk.Frame(bar, bg=theme.line, width=1, height=16).pack(side="left", padx=(4, 10))
        self._label(bar, "Arrow keys to nudge", theme.muted, 8, bg=theme.panel_2).pack(side="left")
        return bar

    @staticmethod
    def _preview_elements(layout):
        bars, rows, slots, icons, _ = layout
        skill_items = ({f"row:{row}": rect for row, rect in rows.items()}
                       if rows else {f"skill:{sid}": rect for sid, rect in slots.items()})
        return {**bars, **skill_items, **icons}

    def _preview_position_key(self, rects):
        selected = self._selected_effect_slots or self._selected_skill_elements or self._selected_bars
        return selected[0] if len(selected) == 1 and selected[0] in rects else None

    def _preview_position_label(self, key):
        if key is None:
            return ""
        if key in BAR_LABELS:
            if self.settings["resource_display"] == "Globe":
                return "Left Resource Globe" if key == "life" else "Right Resource Globe"
            return f"{BAR_LABELS[key]} bar"
        if key in FLASK_LABELS:
            return FLASK_LABELS[key]
        if key.startswith("row:"):
            return f"Skill row {int(key[4:]) + 1}"
        if key.startswith("skill:"):
            sid = key[6:]
            slot = next((s for s in self.settings["skills"]["slots"] if s["id"] == sid), None)
            if slot is not None:
                tag = slot.get("key") or slot.get("name") or slot.get("detect_id") or sid
                return f"Skill {tag}"
            return "Skill"
        if key.startswith("exerted:"):
            skey = key[8:]
            name = next((n for k, n in active_warcry_skills(self.settings) if k == skey), skey.title())
            return f"{name} exerted bar"
        if key.startswith("fuel:"):
            skey = key[5:]
            name = next((n for k, n in active_fuel_skills(self.settings) if k == skey), skey.title())
            return f"{name} fuel bar"
        if key == "boss_cull":
            return "Boss Cull alert"
        if key == "boss_debuffs":
            return "Boss debuffs"
        parsed_stack = parse_stack_bar_key(key)
        if parsed_stack is not None:
            return f"{parsed_stack[1]} stack bar"
        group, slot = ICON_SLOT_GROUPS[key]
        if group in CUSTOM_EFFECT_BARS:
            return f"{effect_bar_label(group, self.settings[group]['kind'])} · {slot}"
        return f"{group[:-1].title()} {slot}"

    def _preview_size_spec(self, key):
        """Return (fields, reset_fn) for editing the selected element's size in the preview bar."""
        if key is None:
            return (), None
        if key in resource_globe_members(self.settings):
            overrides = self.settings.setdefault("resource_globe_sizes", {})
            base = self.settings["resource_globe_size"]
            cur = overrides.get(key, base)

            def apply_globe(vals, k=key):
                val = vals[0]
                if val == self.settings["resource_globe_size"]:
                    overrides.pop(k, None)
                else:
                    overrides[k] = val
                sync = getattr(self, "_sync_globe_size_controls", None)
                if callable(sync):
                    sync()

            def reset_globe(k=key):
                overrides.pop(k, None)
                sync = getattr(self, "_sync_globe_size_controls", None)
                if callable(sync):
                    sync()

            return (("Size", cur, *RESOURCE_GLOBE_SIZE_RANGE),), (reset_globe if key in overrides else None), apply_globe
        if key in STAT_NAMES:
            style = self.settings["bar_styles"][key]

            def apply_bar(vals, s=style):
                w, h = vals
                height_changed = s["height"] != h
                s["fixed_width"] = w
                s["height"] = h
                if height_changed:
                    self._render_bar_controls()
                self._sync_bar_editor()

            return (("W", style["fixed_width"], *BAR_WIDTH_RANGE), ("H", style["height"], *BAR_HEIGHT_RANGE)), None, apply_bar
        if key.startswith("skill:"):
            sid = key[6:]
            cfg = self.settings["skills"]
            overrides = cfg.setdefault("slot_sizes", {})
            cur = overrides.get(sid, cfg["slot_size"])

            def apply_skill(vals, s=sid):
                val = vals[0]
                if val == cfg["slot_size"]:
                    overrides.pop(s, None)
                else:
                    overrides[s] = val
                size_vars = getattr(self, "_skill_size_vars", {})
                if s in size_vars:
                    size_vars[s].set("" if s not in overrides else str(overrides[s]))

            def reset_skill(s=sid):
                overrides.pop(s, None)
                size_vars = getattr(self, "_skill_size_vars", {})
                if s in size_vars:
                    size_vars[s].set("")

            return (("Size", cur, *SKILL_SLOT_SIZE_RANGE),), (reset_skill if sid in overrides else None), apply_skill
        if key.startswith("row:"):
            cfg = self.settings["skills"]

            def apply_row(vals):
                cfg["slot_size"] = vals[0]
                sync = self._layout_controls.get("skills.slot_size")
                if callable(sync):
                    sync(vals[0])

            return (("Size", cfg["slot_size"], *SKILL_SLOT_SIZE_RANGE),), None, apply_row
        if key.startswith("exerted:"):
            skey = key[8:]
            counters = self.settings["skills"].setdefault("exerted_counters", {})
            entry = counters.setdefault(skey, exerted_counter_config(self.settings, skey))

            def apply_exerted(vals, e=entry):
                e["width"], e["height"] = vals
                refresh = getattr(self, "_render_exerted_counter_controls", None)
                if callable(refresh):
                    refresh()

            return (("W", entry["width"], *EXERTED_WIDTH_RANGE), ("H", entry["height"], *EXERTED_HEIGHT_RANGE)), None, apply_exerted
        if key.startswith("fuel:"):
            skey = key[5:]
            counters = self.settings["skills"].setdefault("fuel_counters", {})
            entry = counters.setdefault(skey, fuel_counter_config(self.settings, skey))

            def apply_fuel(vals, e=entry):
                e["width"], e["height"] = vals
                refresh = getattr(self, "_render_fuel_counter_controls", None)
                if callable(refresh):
                    refresh()

            return (("W", entry["width"], *FUEL_WIDTH_RANGE), ("H", entry["height"], *FUEL_HEIGHT_RANGE)), None, apply_fuel
        if parse_stack_bar_key(key) is not None:
            for sb_key, _kind, _name, sb in active_stack_bars(self.settings):
                if sb_key == key:
                    def apply_stack(vals, target=sb):
                        target["width"], target["height"] = vals

                    return (("W", sb["width"], *STACK_BAR_WIDTH_RANGE), ("H", sb["height"], *STACK_BAR_HEIGHT_RANGE)), None, apply_stack
            return (), None, None
        if key == "boss_debuffs":
            cfg = self.settings["boss_tracking"]

            def apply_boss(vals):
                cfg["debuff_icon_size"] = vals[0]
                sync = self._layout_controls.get("boss_tracking.debuff_icon_size")
                if callable(sync):
                    sync(vals[0])

            return (("Size", cfg["debuff_icon_size"], *BOSS_ICON_SIZE_RANGE),), None, apply_boss
        if key in ICON_SLOT_GROUPS:
            group, slot = ICON_SLOT_GROUPS[key]
            cfg = self.settings[group]
            if group == "charms":
                overrides = cfg.setdefault("slot_sizes", {})
                cur = overrides.get(slot, cfg["slot_size"])

                def apply_charm(vals, s=slot):
                    if vals[0] == cfg["slot_size"]:
                        overrides.pop(s, None)
                    else:
                        overrides[s] = vals[0]

                return (("Size", cur, *CHARM_LAYOUT_RANGES["slot_size"]),), (
                    (lambda s=slot: overrides.pop(s, None)) if slot in overrides else None
                ), apply_charm
            if group == "flasks":
                overrides = cfg.setdefault("slot_sizes", {})
                ov = overrides.get(slot) if isinstance(overrides.get(slot), dict) else {}
                horizontal = cfg.get("orientation") == "Horizontal"
                w_field, h_field = ("height", "width") if horizontal else ("width", "height")
                cur_w = ov.get(w_field, cfg[w_field])
                cur_h = ov.get(h_field, cfg[h_field])

                def apply_flask(vals, s=slot, wf=w_field, hf=h_field):
                    entry = dict(overrides.get(s) or {})
                    for f, v in ((wf, vals[0]), (hf, vals[1])):
                        if v == cfg[f]:
                            entry.pop(f, None)
                        else:
                            entry[f] = v
                    if entry:
                        overrides[s] = entry
                    else:
                        overrides.pop(s, None)

                return (
                    ("W", cur_w, *FLASK_LAYOUT_RANGES[w_field]),
                    ("H", cur_h, *FLASK_LAYOUT_RANGES[h_field]),
                ), ((lambda s=slot: overrides.pop(s, None)) if slot in overrides else None), apply_flask
            slot_sizes = cfg.setdefault("slot_sizes", {})
            bar_widths = cfg.setdefault("bar_widths", {})
            cur_sz = slot_sizes.get(slot, cfg["slot_size"])
            has_override = slot in slot_sizes or slot in bar_widths

            def reset_effect(s=slot):
                slot_sizes.pop(s, None)
                bar_widths.pop(s, None)

            if group in CUSTOM_EFFECT_BARS and cfg.get("display_mode") == "Bars":
                cur_bw = bar_widths.get(slot, cfg["bar_width"])

                def apply_effect_bar(vals, s=slot):
                    bw, sz = vals
                    if bw == cfg["bar_width"]:
                        bar_widths.pop(s, None)
                    else:
                        bar_widths[s] = bw
                    if sz == cfg["slot_size"]:
                        slot_sizes.pop(s, None)
                    else:
                        slot_sizes[s] = sz

                return (
                    ("W", cur_bw, *EFFECT_BAR_WIDTH_RANGE),
                    ("H", cur_sz, *DEBUFF_LAYOUT_RANGES["slot_size"]),
                ), (reset_effect if has_override else None), apply_effect_bar

            def apply_effect_icon(vals, s=slot):
                if vals[0] == cfg["slot_size"]:
                    slot_sizes.pop(s, None)
                else:
                    slot_sizes[s] = vals[0]

            return (("Size", cur_sz, *DEBUFF_LAYOUT_RANGES["slot_size"]),), (reset_effect if has_override else None), apply_effect_icon
        return (), None, None

    def _sync_preview_position(self, layout):
        rects = self._preview_elements(layout)
        key = self._preview_position_key(rects)
        position = None
        if key is not None:
            rect = rects[key]
            ax, ay = centered_position_origin(rect, self._preview_screen())
            position = key, rect[0] - ax, rect[1] - ay
        if position != self._preview_position:
            self._preview_position = position
            state = "normal" if position else "disabled"
            self._position_label.configure(text=self._preview_position_label(key) or "No selection")
            for (entry, value), coordinate in zip(self._position_fields, position[1:] if position else ("", "")):
                value.set(str(coordinate))
                entry.configure(state=state)
            if self._position_apply is not None:
                self._position_apply.configure(state=state)
        spec = self._preview_size_spec(key)
        fields_spec = spec[0]
        has_reset = spec[1] is not None if len(spec) > 1 else False
        size_state = (key, tuple((lbl, val) for lbl, val, *_ in fields_spec), has_reset)
        if size_state != self._preview_size_state:
            self._preview_size_state = size_state
            self._size_reset_btn.pack_forget()
            for idx, (lbl, pill, entry, var) in enumerate(self._size_fields):
                if idx < len(fields_spec):
                    f_label, f_val, *_ = fields_spec[idx]
                    lbl.configure(text=f_label)
                    var.set(str(f_val))
                    entry.configure(state="normal")
                    lbl.pack(side="left", padx=(0, 4))
                    pill.pack(side="left", padx=(0, 6))
                elif idx == 0 and not fields_spec:
                    lbl.configure(text="Size")
                    var.set("")
                    entry.configure(state="disabled")
                    lbl.pack(side="left", padx=(0, 4))
                    pill.pack(side="left", padx=(0, 6))
                else:
                    var.set("")
                    entry.configure(state="disabled")
                    lbl.pack_forget()
                    pill.pack_forget()
            if has_reset:
                self._size_reset_btn.pack(side="left", padx=(2, 0))

    def _apply_preview_size(self, _event=None):
        layout = self._layout_geometry(
            hidden_bars=self._preview_hidden_bars,
            hidden_skills=getattr(self, "_preview_hidden_skills", ()),
        )
        rects = self._preview_elements(layout)
        key = self._preview_position_key(rects)
        spec = self._preview_size_spec(key)
        fields_spec = spec[0]
        apply_fn = spec[2] if len(spec) > 2 else None
        if not fields_spec or apply_fn is None:
            return "break"
        parsed = []
        for idx, (_lbl, _cur, low, high) in enumerate(fields_spec):
            _, _, _, var = self._size_fields[idx]
            try:
                val = int(var.get().strip())
            except ValueError:
                self.root.bell()
                self._preview_size_state = None
                self._sync_preview_position(layout)
                return "break"
            parsed.append(max(low, min(high, val)))
        if parsed != [cur for _, cur, *_ in fields_spec]:
            apply_fn(parsed)
            self._appearance_changed()
        self._preview_position = None
        self._preview_size_state = None
        self._last_preview_sig = None
        self._refresh_preview()
        if _event is None or getattr(_event, "type", None) == tk.EventType.KeyPress:
            self.preview.focus_set()
        return "break"

    def _reset_preview_size(self):
        layout = self._layout_geometry(
            hidden_bars=self._preview_hidden_bars,
            hidden_skills=getattr(self, "_preview_hidden_skills", ()),
        )
        rects = self._preview_elements(layout)
        key = self._preview_position_key(rects)
        spec = self._preview_size_spec(key)
        reset_fn = spec[1] if len(spec) > 1 else None
        if reset_fn is None:
            return
        reset_fn()
        self._appearance_changed()
        self._preview_position = None
        self._preview_size_state = None
        self._last_preview_sig = None
        self._refresh_preview()

    def _apply_preview_position(self, _event=None):
        layout = self._layout_geometry(
            hidden_bars=self._preview_hidden_bars,
            hidden_skills=getattr(self, "_preview_hidden_skills", ()),
        )
        rects = self._preview_elements(layout)
        key = self._preview_position_key(rects)
        if key is None:
            return "break"
        try:
            x, y = (int(value.get().strip()) for _, value in self._position_fields)
        except ValueError:
            self.root.bell()
            return "break"
        rect = rects[key]
        move = self._preview_move_context(layout, (key,))
        ax, ay = centered_position_origin(rect, move["screen"])
        anchors = self._preview_move_anchors(move, ax + x - rect[0], ay + y - rect[1])
        if anchors:
            self.settings["layout_anchors"].update(anchors)
            self._appearance_changed()
        self._preview_position = None
        self._last_preview_sig = None
        self._refresh_preview()
        if _event is None or getattr(_event, "type", None) == tk.EventType.KeyPress:
            self.preview.focus_set()
        return "break"

    def _open_preview_layouts(self):
        button = self._preview_layout_button
        x = button.winfo_rootx() - self.root.winfo_rootx()
        y = button.winfo_rooty() - self.root.winfo_rooty() + button.winfo_height() + 3
        menu = self._preview_layout_menu
        menu.open(x, y, "Layouts", self._layout_entries(self.settings, self._apply_saved_layout, menu=menu))

    def _reset_bar_layout(self):
        self.settings["layout_anchors"].clear()
        self.settings["bar_positions"].clear()
        for group in ICON_SLOT_KEYS:
            self.settings[group]["positions"].clear()
        for side in SIDE_ORDER:
            key = f"bar_order_{side}"
            self.settings[key] = DEFAULT_SETTINGS[key].copy()
        self._render_bar_controls()
        self._appearance_changed()
        self._cancel_preview_drag()

    def _preview_fit(self, width, height, hidden_bars, hidden_skills=()):
        bars, rows, slots, icons, _ = self._layout_geometry(hidden_bars=hidden_bars, hidden_skills=hidden_skills)
        wings = divinity_wing_layout(self.settings, bars)
        rects = [*bars.values(), *rows.values(), *slots.values(), *icons.values(), *(rect for _, rect in wings)]
        if globes := resource_globe_members(self.settings):
            values = SAMPLE_VALUES if self.preview_mode.get() == "Sample" else self._values()
            for name, members in globes.items():
                if name in bars:
                    x, y, w, h = bars[name]
                    px, py = _globe_label_padding(self.preview, self.settings, members, 1, w, values)
                    rects.append((x - px, y - py, w + 2 * px, h + 2 * py))
        # Leave comfortable drag room around the HUD while scaling up crisply in fullscreen (no giant dead void!).
        left = min([-380] + [rect[0] - 42 for rect in rects])
        right = max([380] + [rect[0] + rect[2] + 42 for rect in rects])
        top = min([-135] + [rect[1] - 54 for rect in rects])
        bottom = max([165] + [rect[1] + rect[3] + 54 for rect in rects])
        scale = min(width / (right - left), height / (bottom - top), 1.85)
        return round((width - (left + right) * scale) / 2), round((height - (top + bottom) * scale) / 2), scale

    @staticmethod
    def _scale_preview_rect(rect, scale, minimum=(1, 1), edge_pixels=None):
        x, y, w, h = rect
        xs, ys = edge_pixels if edge_pixels is not None else ({}, {})
        left, top = xs.get(x, round(x * scale)), ys.get(y, round(y * scale))
        right = xs.get(x + w, round((x + w) * scale))
        bottom = ys.get(y + h, round((y + h) * scale))
        return left, top, max(minimum[0], right - left), max(minimum[1], bottom - top)

    def _preview_icon_minimum(self, slot):
        if slot in FLASK_SLOT_KEYS.values():
            return (16, 6) if self.settings["flasks"].get("orientation") == "Horizontal" else (6, 16)
        if slot in CHARM_SLOT_KEYS.values():
            return 14, 14
        if slot in ("boss_cull", "boss_debuffs"):
            return (42, 14) if slot == "boss_cull" else (54, 14)
        if slot.startswith(("exerted:", "fuel:", "stack:")):
            return 16, 6
        if slot in EFFECT_SLOT_GROUPS:
            group, _ = EFFECT_SLOT_GROUPS[slot]
            if self.settings[group].get("display_mode") == "Bars":
                return 48, 12
        return 8, 8

    def _draw_preview_grid(self, width, height, ox, oy, scale):
        theme = self._preview_theme()
        canvas = self.preview
        shape = theme.reticle_shape
        if shape == "crosshair" and ImageTk is not None and width > 1 and height > 1:
            bg_key = (theme.name, width, height)
            if getattr(self, "_preview_bg_key", None) != bg_key:
                art = render_modern_canvas_backdrop(theme, width, height)
                self._preview_bg_photo = ImageTk.PhotoImage(art, master=canvas) if art is not None else None
                self._preview_bg_key = bg_key
            if getattr(self, "_preview_bg_photo", None) is not None:
                canvas.create_image(0, 0, anchor="nw", image=self._preview_bg_photo)
        step = 20 if scale < 0.6 else 10
        for i in range(math.floor(-ox / (scale * step)), math.ceil((width - ox) / (scale * step)) + 1):
            x = round(ox + i * step * scale)
            ink = theme.grid_axis if i == 0 else (theme.grid_major if i * step % 50 == 0 else theme.grid_minor)
            canvas.create_line(x, 0, x, height, fill=ink)
        for i in range(math.floor(-oy / (scale * step)), math.ceil((height - oy) / (scale * step)) + 1):
            y = round(oy + i * step * scale)
            ink = theme.grid_axis if i == 0 else (theme.grid_major if i * step % 50 == 0 else theme.grid_minor)
            canvas.create_line(0, y, width, y, fill=ink)

        cy = oy + 45 * scale
        rings = ((98, theme.reticle_outer), (86, theme.reticle_mid), (75, theme.reticle_inner))
        if shape == "crosshair":
            for radius, ink in rings:
                r = radius * scale
                canvas.create_oval(ox - r, cy - r, ox + r, cy + r, fill="", outline=ink, width=1)
            tick = 110 * scale
            canvas.create_line(ox - tick, cy, ox - 70 * scale, cy, fill=theme.reticle_mid)
            canvas.create_line(ox + 70 * scale, cy, ox + tick, cy, fill=theme.reticle_mid)
            canvas.create_line(ox, cy - tick, ox, cy - 70 * scale, fill=theme.reticle_mid)
            canvas.create_line(ox, cy + 70 * scale, ox, cy + tick, fill=theme.reticle_mid)
        elif shape == "halo":
            for radius, ink in rings:
                r = radius * scale
                canvas.create_oval(ox - r, cy - r, ox + r, cy + r, fill="", outline=ink, width=1)
            outer, inner = 108 * scale, 24 * scale
            star = (
                ox, cy - outer, ox + inner, cy - inner, ox + outer, cy, ox + inner, cy + inner,
                ox, cy + outer, ox - inner, cy + inner, ox - outer, cy, ox - inner, cy - inner,
            )
            canvas.create_polygon(*star, fill="", outline=theme.reticle_mid, width=1)
            diag = 74 * scale
            canvas.create_line(ox - diag, cy - diag, ox + diag, cy + diag, fill=theme.reticle_outer)
            canvas.create_line(ox - diag, cy + diag, ox + diag, cy - diag, fill=theme.reticle_outer)
        elif shape == "fissure":
            for radius, ink in rings:
                r = radius * scale
                c = r * 0.72
                pts = (
                    ox, cy - r, ox + c, cy - c * 0.65, ox + r, cy, ox + c, cy + c * 0.65,
                    ox, cy + r, ox - c, cy + c * 0.65, ox - r, cy, ox - c, cy - c * 0.65,
                )
                canvas.create_polygon(*pts, fill="", outline=ink, width=1)
            # Jagged subterranean Abyssal fissure veins radiating from center
            for ang_deg in (20, 115, 205, 300):
                ang = math.radians(ang_deg)
                x1, y1 = ox + math.cos(ang) * 44 * scale, cy + math.sin(ang) * 44 * scale
                x2, y2 = ox + math.cos(ang + 0.18) * 76 * scale, cy + math.sin(ang + 0.18) * 76 * scale
                x3, y3 = ox + math.cos(ang - 0.10) * 104 * scale, cy + math.sin(ang - 0.10) * 104 * scale
                canvas.create_line(ox, cy, x1, y1, x2, y2, x3, y3, fill=theme.reticle_mid, width=1)
        elif shape == "compass":
            for radius, ink in rings:
                r = radius * scale
                oct_pts = []
                for idx in range(8):
                    ang = math.radians(idx * 45 + 22.5)
                    oct_pts.extend((ox + r * math.cos(ang), cy + r * math.sin(ang)))
                canvas.create_polygon(*oct_pts, fill="", outline=ink, width=1)
            r = 86 * scale
            canvas.create_polygon(ox, cy - r, ox + r, cy, ox, cy + r, ox - r, cy,
                                  fill="", outline=theme.reticle_mid, width=1)
            # Verisium star-chart cardinal nodes
            for nx, ny in ((ox, cy - 102 * scale), (ox, cy + 102 * scale),
                           (ox - 102 * scale, cy), (ox + 102 * scale, cy)):
                canvas.create_oval(nx - 4, ny - 4, nx + 4, ny + 4, outline=theme.corner_accent, width=1)
        else:
            for radius, ink in rings:
                r = radius * scale
                canvas.create_polygon(ox, cy - r, ox + r, cy, ox, cy + r, ox - r, cy,
                                      fill="", outline=ink, width=1)
            # Stepped Vaal inner temple cross
            s = 32 * scale
            canvas.create_line(ox - s, cy, ox + s, cy, fill=theme.reticle_mid)
            canvas.create_line(ox, cy - s, ox, cy + s, fill=theme.reticle_mid)

        def _draw_bracket(x0, y0, dx, dy, arm, radius, color):
            if radius <= 0:
                canvas.create_line(x0 + arm * dx, y0, x0, y0, x0, y0 + arm * dy, fill=color, width=1)
                return
            r = min(radius, arm - 1)
            cx0, cy0 = x0 + r * dx, y0 + r * dy
            pts = [x0 + arm * dx, y0]
            steps = 6
            for i in range(steps + 1):
                theta = (math.pi / 2.0) * (i / steps)
                # Sweep from (cx0, y0) around the corner to (x0, cy0).
                px = cx0 - math.sin(theta) * r * dx
                py = cy0 - math.cos(theta) * r * dy
                pts.extend((px, py))
            pts.extend((x0, y0 + arm * dy))
            canvas.create_line(*pts, fill=color, width=1)

        rounded_ui = is_rounded_ui()
        outer_r = 6 if rounded_ui else 0
        inner_r = 3 if rounded_ui else 0
        for x, dx in ((10, 1), (width - 11, -1)):
            for y, dy in ((10, 1), (height - 11, -1)):
                _draw_bracket(x, y, dx, dy, 22, outer_r, theme.corner_accent)
                if shape == "halo":
                    _draw_bracket(x + 5 * dx, y + 5 * dy, dx, dy, 10, inner_r, theme.reticle_mid)
                    canvas.create_polygon(x + 9 * dx, y + 7 * dy, x + 11 * dx, y + 9 * dy,
                                          x + 9 * dx, y + 11 * dy, x + 7 * dx, y + 9 * dy,
                                          fill=theme.corner_accent, outline="")
                elif shape == "compass":
                    _draw_bracket(x + 6 * dx, y + 6 * dy, dx, dy, 10, inner_r, theme.reticle_mid)
                    canvas.create_oval(x + 4 * dx - 2, y + 4 * dy - 2, x + 4 * dx + 2, y + 4 * dy + 2,
                                       outline=theme.corner_accent, width=1)
                    canvas.create_line(x + 18 * dx, y + 3 * dy, x + 18 * dx, y - 1 * dy, fill=theme.corner_accent)
                    canvas.create_line(x + 3 * dx, y + 18 * dy, x - 1 * dx, y + 18 * dy, fill=theme.corner_accent)
                elif shape == "fissure":
                    canvas.create_line(x + 2 * dx, y + 2 * dy, x + 10 * dx, y + 7 * dy,
                                       x + 16 * dx, y + 14 * dy, fill=theme.corner_accent)
                    canvas.create_line(x + 10 * dx, y + 7 * dy, x + 18 * dx, y + 5 * dy, fill=theme.reticle_mid)
                    canvas.create_line(x + 7 * dx, y + 10 * dy, x + 5 * dx, y + 18 * dy, fill=theme.reticle_mid)
                elif shape == "crosshair":
                    _draw_bracket(x + 4 * dx, y + 4 * dy, dx, dy, 11, inner_r, theme.reticle_mid)
                    if rounded_ui:
                        canvas.create_oval(x + 6 * dx, y + 6 * dy, x + 8 * dx, y + 8 * dy,
                                           fill=theme.corner_accent, outline="")
                    else:
                        canvas.create_rectangle(x + 6 * dx, y + 6 * dy, x + 8 * dx, y + 8 * dy,
                                                fill=theme.corner_accent, outline="")
                else:
                    # Stepped Vaal Mesoamerican corner fret
                    canvas.create_line(x + 14 * dx, y + 4 * dy, x + 14 * dx, y + 8 * dy,
                                       x + 8 * dx, y + 8 * dy, x + 8 * dx, y + 14 * dy,
                                       x + 4 * dx, y + 14 * dy, fill=theme.reticle_mid)

    def _get_preview_corner_masks(self, radius: int, outer_bg: str, border_color: str):
        key = (radius, outer_bg, border_color)
        cache = getattr(self, "_preview_corner_cache", None)
        if cache is None:
            cache = self._preview_corner_cache = {}
        hit = cache.get(key)
        if hit is not None:
            return hit
        aa = 4
        span = radius + 2
        full = span * 2
        sw = full * aa
        im = Image.new("RGBA", (sw, sw), hex_to_rgba(outer_bg, 255))
        draw = ImageDraw.Draw(im)
        inset = aa // 2
        draw.rounded_rectangle(
            (inset, inset, sw - 1 - inset, sw - 1 - inset),
            radius=radius * aa,
            fill=(0, 0, 0, 0),
            outline=hex_to_rgba(border_color, 255),
            width=aa,
        )
        small = im.resize((full, full), Image.Resampling.LANCZOS)
        sprites = tuple(
            ImageTk.PhotoImage(small.crop(box), master=self.preview)
            for box in (
                (0, 0, span, span),
                (span, 0, full, span),
                (0, span, span, full),
                (span, span, full, full),
            )
        )
        if len(cache) > 12:
            cache.clear()
        cache[key] = (span, sprites)
        return span, sprites

    def _draw_preview_border(self, width: int, height: int):
        theme = self._preview_theme()
        canvas = self.preview
        r = ui_radius(10)
        if r > 0 and ImageTk is not None and min(width, height) > 2 * (r + 2):
            span, (nw, ne, sw, se) = self._get_preview_corner_masks(r, theme.panel, theme.line)
            canvas.create_image(0, 0, image=nw, anchor="nw", tags="preview_border")
            canvas.create_image(width - span, 0, image=ne, anchor="nw", tags="preview_border")
            canvas.create_image(0, height - span, image=sw, anchor="nw", tags="preview_border")
            canvas.create_image(width - span, height - span, image=se, anchor="nw", tags="preview_border")
            canvas.create_line(span, 0, width - span, 0, fill=theme.line, width=1, tags="preview_border")
            canvas.create_line(span, height - 1, width - span, height - 1, fill=theme.line, width=1, tags="preview_border")
            canvas.create_line(0, span, 0, height - span, fill=theme.line, width=1, tags="preview_border")
            canvas.create_line(width - 1, span, width - 1, height - span, fill=theme.line, width=1, tags="preview_border")
        else:
            canvas.create_rectangle(0, 0, width - 1, height - 1, outline=theme.line, width=1, tags="preview_border")

    def _preview_module_canvas(self, module, opacity):
        if opacity == 0:
            return None
        if opacity == 100:
            return self.preview
        layer = self._preview_alpha_layers[module] = PreviewOpacityLayer(self.preview, opacity)
        return layer

    def _draw_preview(self, width, height, hidden_bars, hidden_skills=()):
        theme = self._preview_theme()
        canvas = self.preview
        drag = self._bar_drag
        fit_key = (width, height, hidden_bars, hidden_skills)
        if drag is None and self._preview_fit_key != fit_key:
            self._preview_transform = self._preview_fit(width, height, hidden_bars, hidden_skills)
            self._preview_fit_key = fit_key
        ox, oy, scale = self._preview_transform
        for layer in self._preview_alpha_layers.values():
            layer.destroy()
        self._preview_alpha_layers.clear()
        canvas.delete("all")
        self._draw_preview_grid(width, height, ox, oy, scale)
        alpha = self.settings["overlay_alpha"]
        canvases = self._preview_module_canvases = {}
        bar_canvas = canvases["bars"] = self._preview_module_canvas("bars", alpha["bars"])

        settings = self.settings
        anchors = {**settings["layout_anchors"], **drag["placement"]} if drag and drag["placement"] else None
        layout = self._layout_geometry(anchors=anchors, hidden_bars=hidden_bars, hidden_skills=hidden_skills)
        bars, rows, slots, icon_slots, _ = layout
        bar_minimum, skill_minimum = (1, 3), (8, 8)
        icon_minimums = {key: self._preview_icon_minimum(key) for key in icon_slots}
        rects = (
            *((rect, bar_minimum) for rect in bars.values()),
            *((rect, skill_minimum) for rect in slots.values()),
            *((rect, icon_minimums[key]) for key, rect in icon_slots.items()),
        )
        edge_pixels = tuple(_preview_axis_pixels(rects, scale, axis) for axis in (0, 1))

        def scale_rect(rect, minimum=(1, 1)):
            return self._scale_preview_rect(rect, scale, minimum, edge_pixels)

        wings = divinity_wing_layout(settings, bars)
        if bar_canvas is not None:
            _draw_divinity_wings(
                bar_canvas, ((kind, scale_rect(rect)) for kind, rect in wings), ox, oy
            )
        if drag and drag.get("guides"):
            gx, gy = drag["guides"]
            if gx is not None:
                x = ox + edge_pixels[0].get(gx.coordinate, round(gx.coordinate * scale))
                canvas.create_line(x, 0, x, height, fill=theme.accent)
            if gy is not None:
                y = oy + edge_pixels[1].get(gy.coordinate, round(gy.coordinate * scale))
                canvas.create_line(0, y, width, y, fill=theme.accent)
            targets = {guide.element for guide in (gx, gy) if guide is not None and guide.edge is not None}
            if targets:
                elements = self._preview_elements(layout)
                for name in targets & elements.keys():
                    minimum = icon_minimums.get(name, bar_minimum if name in bars else skill_minimum)
                    x, y, w, h = scale_rect(elements[name], minimum)
                    canvas.create_rectangle(ox + x - 3, oy + y - 3, ox + x + w + 3, oy + y + h + 3,
                                            outline=theme.accent, dash=(3, 3))
        self._preview_bars = {}
        self._preview_bar_views = {}
        self._preview_skills = {}
        for name, bar in bars.items():
            minimum = (10, 10) if settings.get("resource_display") == "Globe" else bar_minimum
            x, y, w, h = scale_rect(bar, minimum)
            rect = x + ox, y + oy, w, h
            selected = not (self._selected_effect_slots or self._selected_skill_elements) and name in self._selected_bars
            border = theme.accent_hi if selected else "#000000"
            if bar_canvas is not None:
                self._preview_bar_views[name] = _create_resource_bar(
                    bar_canvas, name, rect, self.settings, scale, scale, border_color=border
                )
                if selected:
                    bar_canvas.create_rectangle(
                        x + ox - 2, y + oy - 2, x + ox + w + 1, y + oy + h + 1,
                        outline=theme.accent_hi, width=2,
                    )
            elif selected:
                canvas.create_rectangle(x + ox, y + oy, x + ox + w, y + oy + h, outline=border, dash=(3, 3))
            self._preview_bars[name] = rect

        skill_canvas = canvases["skills"] = self._preview_module_canvas("skills", alpha["skills"])
        self._preview_skill_rows = {}
        if rows:
            for row, row_rect in rows.items():
                x, y, w, h = scale_rect(row_rect, skill_minimum)
                self._preview_skill_rows[f"row:{row}"] = x + ox, y + oy, w, h
        else:
            for sid, slot_rect in slots.items():
                x, y, w, h = scale_rect(slot_rect, skill_minimum)
                self._preview_skill_rows[f"skill:{sid}"] = x + ox, y + oy, w, h
        for key in self._selected_skill_elements:
            if rect := self._preview_skill_rows.get(key):
                x, y, w, h = rect
                canvas.create_rectangle(x - 2, y - 2, x + w + 1, y + h + 1, outline=theme.accent_hi)
        self._skill_slot_rects = {}
        for slot in self.settings["skills"]["slots"]:
            sid = slot["id"]
            if sid not in slots:
                continue
            x, y, w, h = scale_rect(slots[sid], skill_minimum)
            rect = x + ox, y + oy, w, h
            if skill_canvas is not None:
                info = self._create_skill_slot(skill_canvas, slot, rect)
                self._preview_skills[sid] = info
                if sid in (self._drag_source, self._drag_target):
                    skill_canvas.itemconfigure(info["outline_id"], outline=theme.accent_hi, width=2)
            self._skill_slot_rects[sid] = rect

        self._effect_slot_rects = {}
        for slot, slot_rect in icon_slots.items():
            x, y, w, h = scale_rect(slot_rect, icon_minimums[slot])
            self._effect_slot_rects[slot] = x + ox, y + oy, w, h
        self._preview_exerted = {}
        self._preview_fuel = {}
        if skill_canvas is not None:
            for key, rect in self._effect_slot_rects.items():
                if key.startswith("exerted:"):
                    selected = key in self._selected_effect_slots or key in self._selected_skill_elements
                    border = theme.accent_hi if selected else "#000000"
                    self._preview_exerted[key] = self._create_exerted_bar(
                        skill_canvas, key[8:], rect, self.settings, scale, scale, preview=True, border_color=border
                    )
                elif key.startswith("fuel:"):
                    selected = key in self._selected_effect_slots or key in self._selected_skill_elements
                    border = theme.accent_hi if selected else "#000000"
                    self._preview_fuel[key] = self._create_fuel_bar(
                        skill_canvas, key[5:], rect, self.settings, scale, scale, preview=True, border_color=border
                    )
        self._preview_effects = {}
        self._preview_stack_bars = {}
        stack_meta = {key: (kind, name, cfg) for key, kind, name, cfg in active_stack_bars(self.settings)}
        for module in EFFECT_GROUPS:
            surface = canvases[module] = self._preview_module_canvas(module, alpha[module])
            if surface is not None:
                self._preview_effects[module] = {
                    slot: self._create_effect_slot(surface, rect, slot, preview=True)
                    for slot, rect in self._effect_slot_rects.items()
                    if slot in EFFECT_SLOT_GROUPS and self._effect_module(slot) == module
                }
                for key, rect in self._effect_slot_rects.items():
                    meta = stack_meta.get(key)
                    if meta is not None and meta[0] == module:
                        selected = key in self._selected_effect_slots
                        border = theme.accent_hi if selected else "#000000"
                        self._preview_stack_bars[key] = (
                            surface,
                            self._create_stack_bar(
                                surface, key, meta[0], meta[1], meta[2], rect, self.settings,
                                preview=True, border_color=border,
                            ),
                        )
        utility_canvas = canvases["utility"] = self._preview_module_canvas("utility", alpha["utility"])
        self._preview_charms, self._preview_flasks = [], []
        self._preview_boss_cull = None
        self._preview_boss_debuffs = None
        if utility_canvas is not None:
            charms = {key: self._effect_slot_rects[key] for key in CHARM_SLOT_KEYS.values() if key in icon_slots}
            flasks = {key: self._effect_slot_rects[key] for key in FLASK_SLOT_KEYS.values() if key in icon_slots}
            self._preview_charms = self._create_charm_slots(utility_canvas, charms, 0, 0, preview=True)
            self._preview_flasks = self._create_flask_bars(utility_canvas, flasks, 0, 0, scale, scale, preview=True)
            self._preview_boss_cull = self._create_boss_cull_badge(
                utility_canvas, self._effect_slot_rects.get("boss_cull"), 0, 0, preview=True,
            )
            self._preview_boss_debuffs = self._create_boss_debuff_row(
                utility_canvas, self._effect_slot_rects.get("boss_debuffs"), 0, 0, preview=True,
            )
        for surface in set(canvases.values()) - {None}:
            surface.tag_raise("cooldown_text")
            surface.tag_raise("exerted_number")
            surface.tag_raise("effect_timer")
        for slot in (*self._selected_effect_slots, *self._selected_skill_elements):
            if slot not in self._effect_slot_rects:
                continue
            if slot.startswith(("exerted:", "fuel:")):
                module = "skills"
            elif (parsed_stack := parse_stack_bar_key(slot)) is not None:
                module = parsed_stack[0]
            elif slot in EFFECT_SLOT_GROUPS:
                module = self._effect_module(slot)
            else:
                module = "utility"
            if canvases[module] is None:
                x, y, w, h = self._effect_slot_rects[slot]
                canvas.create_rectangle(x, y, x + w, y + h, outline=theme.accent_hi, dash=(3, 3))
        self._draw_preview_border(width, height)
        self._sync_preview_position(layout)

    def _refresh_preview(self, effect_views=None, glow_phase=None):
        host = getattr(self, "_preview_host", None)
        if host is not None and host.winfo_exists():
            hw, hh = host.winfo_width(), host.winfo_height()
            if hw >= 2 and hh >= 2 and getattr(self, "_preview_resize_job", None) is None and not getattr(self, "_nav_sliding", False):
                apply_vp = getattr(self, "_apply_preview_viewport", None)
                if callable(apply_vp):
                    apply_vp(hw, hh)
                width, height = hw, hh
            else:
                width, height = self._preview_applied_size
                if width < 2 or height < 2:
                    width, height = self.preview.winfo_width(), self.preview.winfo_height()
        else:
            width, height = self.preview.winfo_width(), self.preview.winfo_height()
        if width < 2 or height < 2:
            return
        sample = self.preview_mode.get() == "Sample"
        values = self._sample_resource_values() if sample else self._values()
        if sample and self._settings_page == "Bars" and self.bar_preview_overflow.get():
            name = self._bar_editor_selection()[-1]
            _, maximum = values[name]
            values[name] = (maximum + max(1, maximum // 4), maximum)
        hidden_bars = () if sample else _hidden_live_bars(self.settings, values)
        hidden_skills = () if sample else _hidden_live_skills(self.settings)
        self._preview_hidden_bars = hidden_bars
        self._preview_hidden_skills = hidden_skills
        drag = self._bar_drag
        drag_view = (drag["name"], drag["placement"], drag.get("guides")) if drag else None
        signature = (
            width, height, sample, hidden_bars, hidden_skills,
            self._drag_source, self._drag_target, drag_view, self._selected_bars, self._selected_effect_slots,
            self._selected_skill_elements, self._ui_dirty_counter, is_rounded_ui(),
            tuple(self.settings["overlay_alpha"][module] for module in OVERLAY_ALPHA_MODULES),
        )
        if signature != self._last_preview_sig:
            self._last_preview_sig = signature
            self._draw_preview(width, height, hidden_bars, hidden_skills)
        canvases = self._preview_module_canvases
        for name, info in self._preview_bar_views.items():
            _update_resource_bar(canvases["bars"], name, info, values, self.settings)
        now = time.monotonic()
        exerted_by_skill, exerted_by_slot = (
            self._sample_exerted_counts() if sample else self._live_exerted_counts()
        )
        skill_canvas = canvases.get("skills")
        for slot in self.settings["skills"]["slots"]:
            sid = slot["id"]
            if sid in self._preview_skills and skill_canvas is not None:
                view = self._sample_cooldown(slot, now) if sample else self._slot_cd_view(slot, now)
                count = self._sample_ammo_count(slot) if sample else self._slot_ammo_count(slot)
                glory_pct = self._sample_glory_percent(slot) if sample else self._glory_percent(slot)
                slot_name = slot.get("name", "")
                show_num = is_warcry_skill(slot_name) and exerted_counter_config(self.settings, slot_name)["mode"] == "Number"
                ex_val = exerted_by_slot.get(sid) if show_num else None
                pinfo = self._preview_skills[sid]
                active_icon = None if sample else self._slot_active_icon_path(slot)
                c_layout = self._slot_counter_layout(pinfo["rect"], slot)
                self._update_skill_slot(skill_canvas, pinfo, view, count,
                                        dimmed=not sample and self._glory_dimmed(sid),
                                        glow_style=self._skill_glow_style(slot), exerted=ex_val,
                                        glory_percent=glory_pct, active_icon_path=active_icon,
                                        counter_layout=c_layout)
        if skill_canvas is not None:
            for key, info in getattr(self, "_preview_exerted", {}).items():
                self._update_exerted_bar(skill_canvas, info, exerted_by_skill.get(key[8:], 0))
            if getattr(self, "_preview_fuel", None):
                fuel_by_skill = self._sample_fuel_percents() if sample else self._live_fuel_percents()
                for key, info in self._preview_fuel.items():
                    self._update_fuel_bar(skill_canvas, info, fuel_by_skill.get(key[5:], 0))
        if getattr(self, "_preview_stack_bars", None):
            stack_counts = self._sample_stack_bar_counts() if sample else self._live_stack_bar_counts()
            for key, (sb_canvas, info) in self._preview_stack_bars.items():
                self._update_exerted_bar(sb_canvas, info, stack_counts.get(key, 0))
        if sample or effect_views is None:
            effect_views = self._effect_views(sample=sample, include_examples=False)
        if glow_phase is None:
            glow_phase = effect_glow_frame(now)
        effects_active = False
        for module, slots in self._preview_effects.items():
            self._update_effect_slots(canvases[module], slots, effect_views)
            effects_active |= self._animate_canvas_effect_glows(canvases[module], slots, glow_phase)
        utility_canvas = canvases["utility"]
        self._update_charm_slots(utility_canvas, self._preview_charms, sample_charms() if sample else self._charm_views)
        self._update_flask_bars(utility_canvas, self._preview_flasks, sample_flasks() if sample else self._flask_views)
        self._update_boss_cull_badge(
            utility_canvas, getattr(self, "_preview_boss_cull", None),
            None if sample else getattr(self, "_boss_cull_view", None),
        )
        self._update_boss_debuff_row(
            utility_canvas, getattr(self, "_preview_boss_debuffs", None),
            self._sample_boss_debuffs() if sample else getattr(self, "_boss_debuff_views", ()),
        )
        utility_active = self._animate_utility_glows(utility_canvas, self._preview_charms, self._preview_flasks, glow_phase)
        utility_active |= self._animate_boss_cull_glow(utility_canvas, getattr(self, "_preview_boss_cull", None), glow_phase)
        bars_active = _animate_resource_glows(
            canvases["bars"], self._preview_bar_views, values, self.settings, glow_phase
        )
        textures_active = _animate_resource_textures(canvases["bars"], self._preview_bar_views, now, glow_phase=glow_phase)
        for layer in self._preview_alpha_layers.values():
            layer.paint(width, height)
        return effects_active or utility_active or bars_active or textures_active

    def _preview_hit(self, event, rects):
        for name, (x, y, w, h) in reversed(tuple(rects.items())):
            if x <= event.x < x + w and y <= event.y < y + h:
                return name
        return None

    def _preview_bar_hit(self, event):
        for key, (x, y, w, h) in reversed(self._preview_bars.items()):
            point = (event.x - x, event.y - y)
            if not (0 <= point[0] < w and 0 <= point[1] < h):
                continue
            info = self._preview_bar_views.get(key, {})
            if not info.get("globe"):
                return key, None
            if not info["shell"].getpixel(point)[3]:
                continue
            masks = info["masks"]
            resource = max(masks, key=lambda name: masks[name].getpixel(point))
            return key, resource if masks[resource].getpixel(point) else None
        return None, None

    def _preview_hover(self, event):
        item = (self._preview_hit(event, self._effect_slot_rects) or self._preview_hit(event, self._preview_skill_rows)
                or self._preview_bar_hit(event)[0])
        self.preview.config(cursor="fleur" if item else "")

    def _preview_select_module(self, event):
        key = self._preview_hit(event, self._effect_slot_rects) or self._preview_hit(event, self._preview_skill_rows)
        resource = None
        if key is None:
            key, resource = self._preview_bar_hit(event)
        if key and (group := _layout_selection_group(key)):
            self.preview.focus_set()
            if group == "bars":
                current = () if self._selected_effect_slots or self._selected_skill_elements else self._selected_bars
                selected = _toggle_layout_selection(current, self._preview_bars, key)
                self._select_bars(selected, resource=resource)
            else:
                if group == "skills":
                    keys = (*self._preview_skill_rows, *self._effect_slot_rects)
                    self._selected_skill_elements = _toggle_layout_selection(self._selected_skill_elements, keys, key)
                    self._selected_effect_slots = ()
                else:
                    self._selected_effect_slots = _toggle_layout_selection(self._selected_effect_slots,
                                                                           self._effect_slot_rects, key)
                    self._selected_skill_elements = ()
                self._selected_bars = ()
                self._sync_bar_editor()
                self._refresh_preview()
        return "break"

    def _preview_press(self, event, extend=False):
        self.preview.focus_set()
        effect = self._preview_hit(event, self._effect_slot_rects)
        name, resource = self._preview_bar_hit(event)
        if extend:
            if effect:
                self._selected_skill_elements = ()
                selected = self._selected_effect_slots
                self._selected_effect_slots = (tuple(slot for slot in selected if slot != effect)
                                               if effect in selected else (*selected, effect))
                self._refresh_preview()
            elif name:
                selected = self._selected_bars
                if self._selected_effect_slots or self._selected_skill_elements:
                    self._select_bars((name,), resource=resource)
                elif name not in selected:
                    self._select_bars((*selected, name), resource=resource)
                elif len(selected) > 1:
                    self._select_bars(tuple(bar for bar in selected if bar != name))
                elif resource:
                    self._select_bars(selected, resource=resource)
            return
        if effect:
            if effect in self._selected_skill_elements:
                selected = self._selected_skill_elements
            else:
                self._selected_skill_elements = ()
                if effect not in self._selected_effect_slots:
                    self._selected_effect_slots = (effect,)
                selected = self._selected_effect_slots
            self._start_preview_drag(event, effect, selected)
            self._refresh_preview()
            return
        if event.state & CONTROL_MASK:
            self._drag_source = self._preview_hit(event, self._skill_slot_rects)
            if self._drag_source:
                self._selected_skill_elements = ()
                self._refresh_preview()
                return
        if row := self._preview_hit(event, self._preview_skill_rows):
            self._selected_effect_slots = ()
            if row not in self._selected_skill_elements:
                self._selected_skill_elements = (row,)
            self._start_preview_drag(event, row, self._selected_skill_elements)
            self._refresh_preview()
            return
        if name:
            if name not in self._selected_bars or self._selected_effect_slots or self._selected_skill_elements:
                self._select_bars((name,), resource=resource)
            elif resource:
                self._select_bars(self._selected_bars, resource=resource)
            self._start_preview_drag(event, name, self._selected_bars)

    def _start_preview_drag(self, event, name, selected):
        layout = self._layout_geometry(
            hidden_bars=self._preview_hidden_bars,
            hidden_skills=getattr(self, "_preview_hidden_skills", ()),
        )
        drag = self._preview_move_context(layout, selected)
        if name not in drag["rects"]:
            return
        targets = snap_targets(drag["rects"], drag["selected"], self.settings["layout_anchors"], drag["parents"])
        self._bar_drag = {**drag, "name": name, "start": (event.x, event.y),
                          "placement": None, "targets": targets, "guides": (None, None)}

    def _prune_effect_selection(self):
        if self._selected_effect_slots:
            _, _, _, icons, _ = self._layout_geometry()
            self._selected_effect_slots = tuple(key for key in self._selected_effect_slots if key in icons)

    def _preview_screen(self):
        return -self.settings["center_x"], -self.settings["frame_y"], *REFERENCE_SIZE

    def _preview_move_context(self, layout, selected):
        rects = self._preview_elements(layout)
        screen = self._preview_screen()
        selected = tuple(key for key in selected if key in rects)
        return {"rects": rects, "parents": layout[4], "screen": screen, "selected": selected}

    def _preview_move_anchors(self, move, dx, dy):
        selected, rects, parents, screen = (move[key] for key in ("selected", "rects", "parents", "screen"))
        if not selected:
            return {}
        dx, dy = limit_group_delta((rects[key] for key in selected), screen, dx, dy)
        if not (dx or dy):
            return {}
        return _move_layout_group(selected, rects, self.settings["layout_anchors"], parents, screen, dx, dy)

    def _nudge_bars(self, dx, dy):
        if self._bar_drag or self._drag_source:
            return "break"
        layout = self._layout_geometry(
            hidden_bars=self._preview_hidden_bars,
            hidden_skills=getattr(self, "_preview_hidden_skills", ()),
        )
        selected = self._selected_effect_slots or self._selected_skill_elements or self._selected_bars
        move = self._preview_move_context(layout, selected)
        if placements := self._preview_move_anchors(move, dx, dy):
            self.settings["layout_anchors"].update(placements)
            if placements.keys() & layout[0].keys():
                self._render_bar_controls()
            self._appearance_changed(refit_preview=False)
            self._refresh_preview()
        return "break"

    def _preview_drag(self, event):
        if self._drag_source:
            target = self._preview_hit(event, self._skill_slot_rects)
            self._drag_target = target if target != self._drag_source else None
            self._refresh_preview()
            return
        drag = self._bar_drag
        if not drag:
            return
        start_x, start_y = drag["start"]
        if drag["placement"] is None and max(abs(event.x - start_x), abs(event.y - start_y)) < 4:
            return

        scale = self._preview_transform[2]
        dx, dy = (event.x - start_x) / scale, (event.y - start_y) / scale
        snap = self.settings.get("preview_snap", True) and not (getattr(event, "state", 0) & CONTROL_MASK)
        name = drag["name"]
        rects, selected, screen = (drag[key] for key in ("rects", "selected", "screen"))
        (dx, dy), guides = snap_drag(rects[name], (rects[key] for key in selected), drag["targets"], screen,
                                     dx, dy, grid=LAYOUT_GRID if snap else 1, snap=snap,
                                     previous_guides=drag["guides"])
        placement = _move_layout_group(selected, rects, self.settings["layout_anchors"], drag["parents"],
                                       screen, dx, dy, snap_key=name, guides=guides)
        drag.update(placement=placement, guides=guides)
        self._refresh_preview()

    def _preview_release(self, event):
        self._preview_drag(event)
        if self._drag_source and self._drag_target:
            self._swap_skill_slots(self._drag_source, self._drag_target)
        if self._bar_drag and self._bar_drag["placement"]:
            name, placement = self._bar_drag["name"], self._bar_drag["placement"]
            self.settings["layout_anchors"].update(placement)
            if name in BAR_LABELS:
                self._render_bar_controls()
            self._appearance_changed(refit_preview=False)
        elif self._bar_drag and (slot := self._bar_drag["name"]) in EFFECT_SLOT_GROUPS:
            if self._preview_hit(event, self._effect_slot_rects) == slot:
                group, position = EFFECT_SLOT_GROUPS[slot]
                info = self._preview_effects.get(group, {}).get(slot)
                name = info["view"].name if info else ""
                if not name:
                    name = next((name for name, rule in self.settings[group]["rules"].items()
                                 if rule.get("display") == position), "")
                if name:
                    self._open_effect_rule(group, name)
        self._cancel_preview_drag()

    def _cancel_preview_drag(self, _event=None):
        self._drag_source = self._drag_target = None
        self._bar_drag = None
        self._last_preview_sig = None
        self._refresh_preview()

    def _preview_escape(self, _event=None):
        if self._preview_layout_menu.dismiss():
            return "break"
        if self._selected_effect_slots:
            self._selected_effect_slots = self._selected_effect_slots[:-1]
            if not self._selected_effect_slots:
                self._selected_bars = ()
        elif self._selected_skill_elements:
            self._selected_skill_elements = self._selected_skill_elements[:-1]
            if not self._selected_skill_elements:
                self._selected_bars = ()
        else:
            self._selected_bars = self._selected_bars[:-1]
        self._sync_bar_editor()
        self._cancel_preview_drag()
        self.preview.focus_set()
        return "break"


    def _swap_skill_slots(self, id_a, id_b):
        slots = self.settings["skills"]["slots"]
        idx_a = next((i for i, s in enumerate(slots) if s["id"] == id_a), None)
        idx_b = next((i for i, s in enumerate(slots) if s["id"] == id_b), None)
        if idx_a is None or idx_b is None: return
        a, b = slots[idx_a], slots[idx_b]
        for field in SKILL_BINDING_FIELDS:
            default = False if field == "dynamic_cd" else ""
            a_val = a.get(field, default)
            b_val = b.get(field, default)
            a[field] = b_val
            b[field] = a_val
        a_custom, b_custom = bool(a.get("key_custom", False)), bool(b.get("key_custom", False))
        if b_custom:
            a["key_custom"] = True
        else:
            a.pop("key_custom", None)
        if a_custom:
            b["key_custom"] = True
        else:
            b.pop("key_custom", None)
        self._sync_skill_controls()
        self._ui_dirty_counter += 1
        self._layout_version += 1
        self._schedule_save()

    def _sync_skill_controls(self):
        self._syncing_skill_controls = True
        try:
            key_vars = getattr(self, "_skill_key_vars", {})
            for slot in self.settings["skills"]["slots"]:
                sid = slot["id"]
                if sid in key_vars:
                    if key_vars[sid].get() != slot["key"]:
                        key_vars[sid].set(slot["key"])
                elif sid in self._skill_key_labels:
                    self._skill_key_labels[sid].configure(text=slot["key"])
                name_var = self._skill_name_vars.get(sid)
                if name_var is not None and name_var.get() != slot["name"]:
                    icon = slot["icon"]
                    name_var.set(slot["name"])
                    slot["icon"] = icon
                cd_var = self._skill_cd_vars.get(sid)
                if cd_var is not None:
                    cooldown = str(slot["cooldown"]) if slot["cooldown"] else ""
                    if cd_var.get() != cooldown:
                        cd_var.set(cooldown)
                size_var = getattr(self, "_skill_size_vars", {}).get(sid)
                if size_var is not None:
                    sz = self.settings["skills"].get("slot_sizes", {}).get(sid)
                    sz_str = str(sz) if sz else ""
                    if size_var.get() != sz_str:
                        size_var.set(sz_str)
        finally:
            self._syncing_skill_controls = False
        refresh_rows = getattr(self, "_render_skill_assignment_rows", None)
        if refresh_rows is not None:
            refresh_rows()
        refresh_exerted = getattr(self, "_render_exerted_counter_controls", None)
        if refresh_exerted is not None:
            refresh_exerted()
        refresh_fuel = getattr(self, "_render_fuel_counter_controls", None)
        if refresh_fuel is not None:
            refresh_fuel()
