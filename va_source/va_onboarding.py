"""Compact 3-step First-Run Setup Check wizard and build starter presets."""

import time
import tkinter as tk
from tkinter import ttk

from va_config import (
    APP_THEMES,
    CUSTOM_EFFECT_BARS,
    _read_buff_categories,
    app_theme_name,
    available_custom_effect_bar,
    new_effect_bar,
)
from va_debuff_rules import build_starter_pack_rules, normalize_debuff_rules
from va_effect_glow import EFFECT_GLOW_FPS
from va_layout_presets import apply_layout, default_layout
from va_overlay import _animate_resource_textures
from va_theme import APP_THEMES, build_ornament_rail, build_panel_sheen, get_app_theme, hex_to_rgba
from va_ui_kit import (
    RoundedButton,
    RoundedFrame,
    ThemeSwatchStrip,
    apply_dark_titlebar,
    mix_hex,
)

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = ImageDraw = ImageTk = None


BUILD_STARTERS = (
    (
        "life",
        "Life / Hybrid",
        "Life, Mana & ES bars, Low-Life glow, low flask & empty charm alerts, and lethal DoT/ailment highlights.",
    ),
    (
        "ci_es",
        "CI / Energy Shield",
        "Hides 1/1 Life, puts Energy Shield front and center, enables Low-ES glow, and highlights dangerous ailments.",
    ),
    (
        "minion",
        "Minion / Spirit",
        "Shows Spirit alongside Life/ES/Mana, plus a progress-bar tracker for Offerings, Banners, and uptime buffs.",
    ),
    (
        "warcry",
        "Warcry / Rage",
        "Shows Life, Mana, Rage & Valour with full-Rage/Valour highlights and a Charges & Infusions buff bar.",
    ),
)

_STARTER_KEYS = frozenset(item[0] for item in BUILD_STARTERS)


def _target_starter_bar(settings, kind):
    for group in CUSTOM_EFFECT_BARS:
        if settings[group].get("kind") == kind and not settings[group].get("rules"):
            return group
    free = available_custom_effect_bar(settings, kind)
    if free is not None:
        settings[free] = new_effect_bar(kind)
        return free
    return kind


def apply_build_starter(settings, starter_key: str, *, available_debuffs=None, available_buffs=None) -> str:
    """Apply a curated build starter preset onto `settings` without clobbering Bars/Globes choice."""
    if starter_key not in _STARTER_KEYS:
        raise ValueError(f"Unknown build starter: {starter_key}")
    vis = settings["bar_visibility"]
    globe_mode = settings.get("resource_display") == "Globe"

    if starter_key == "life":
        vis.update(life=True, mana=True, shield=True, ward=False, spirit=False,
                   rage=False, valour=False, darkness=False, **{"corrupted blood": False})
        settings["low_life_color"] = True
        settings["low_life_glow"] = True
        settings["low_shield_glow"] = False
        settings["low_shield_color"] = False
        settings["flasks"]["low_glow"] = True
        settings["charms"]["empty_glow"] = True
        if globe_mode:
            settings["resource_globe_single"] = {}
        dest = _target_starter_bar(settings, "debuffs")
        pack = build_starter_pack_rules("debuffs", "Lethal DoTs & Ailments", available_names=available_debuffs)
        settings[dest]["rules"] = normalize_debuff_rules({**settings[dest]["rules"], **pack})
        settings[dest]["enabled"] = True

    elif starter_key == "ci_es":
        vis.update(life=False, mana=True, shield=True, ward=False, spirit=False,
                   rage=False, valour=False, darkness=False, **{"corrupted blood": False})
        settings["low_life_color"] = False
        settings["low_life_glow"] = False
        settings["low_shield_color"] = True
        settings["low_shield_glow"] = True
        settings["flasks"]["low_glow"] = True
        settings["charms"]["empty_glow"] = True
        if globe_mode:
            settings["resource_globe_single"] = {"life": "shield"}
        dest = _target_starter_bar(settings, "debuffs")
        pack = build_starter_pack_rules("debuffs", "Lethal DoTs & Ailments", available_names=available_debuffs)
        settings[dest]["rules"] = normalize_debuff_rules({**settings[dest]["rules"], **pack})
        settings[dest]["enabled"] = True

    elif starter_key == "minion":
        vis.update(life=True, mana=True, shield=True, spirit=True, ward=False,
                   rage=False, valour=False, darkness=False, **{"corrupted blood": False})
        settings["low_life_color"] = True
        settings["low_life_glow"] = True
        settings["low_shield_glow"] = True
        settings["charms"]["empty_glow"] = True
        if globe_mode:
            settings["resource_globe_single"] = {}
        dest = _target_starter_bar(settings, "buffs")
        pack = build_starter_pack_rules(
            "buffs", "Combat Uptime (Offerings, Banners, Surge)",
            available_names=available_buffs, buff_categories=_read_buff_categories(),
        )
        settings[dest]["rules"] = normalize_debuff_rules({**settings[dest]["rules"], **pack})
        if dest in CUSTOM_EFFECT_BARS:
            settings[dest]["display_mode"] = "Bars"
            settings[dest]["icons_per_row"] = 1
        settings[dest]["enabled"] = True

    elif starter_key == "warcry":
        vis.update(life=True, mana=True, rage=True, valour=True, shield=False, ward=False,
                   spirit=False, darkness=False, **{"corrupted blood": False})
        settings["low_life_color"] = True
        settings["low_life_glow"] = True
        settings["rage_full_color"] = True
        settings["rage_full_glow"] = True
        settings["valour_full_color"] = True
        settings["valour_full_glow"] = True
        settings["flasks"]["low_glow"] = True
        settings["charms"]["empty_glow"] = True
        if globe_mode:
            settings["resource_globe_single"] = {}
        dest = _target_starter_bar(settings, "buffs")
        pack = build_starter_pack_rules(
            "buffs", "Charges & Infusions",
            available_names=available_buffs, buff_categories=_read_buff_categories(),
        )
        settings[dest]["rules"] = normalize_debuff_rules({**settings[dest]["rules"], **pack})
        settings[dest]["enabled"] = True

    return starter_key


def onboarding_readiness(app) -> dict:
    """Return live readiness checkmarks for Resources, Skills, Buffs, and Flasks."""
    tracking = bool(app.stop_event is not None and not app.stop_event.is_set() and not getattr(app, "_calibration_only", False))
    stats = getattr(app, "stats", {}) or {}
    live_res = [
        f"{name.title()} {int(stat.cur)}/{int(stat.max)}"
        for name, stat in stats.items()
        if stat.cur is not None and stat.max is not None and stat.last_good > 0
    ]
    res_ok = bool(live_res)
    res_detail = (", ".join(live_res[:3]) if res_ok else
                  ("Waiting for Path of Exile 2 HUD…" if tracking else "Start tracking to verify"))

    named_skills = [
        s.get("name", "").strip()
        for s in app.settings.get("skills", {}).get("slots", ())
        if s.get("enabled", True) and s.get("name", "").strip()
    ]
    skill_regions = bool(getattr(app, "regions", {}).get("skills"))
    skills_ok = bool(named_skills) or skill_regions
    skills_detail = (
        f"{len(named_skills)} skill{'s' if len(named_skills) != 1 else ''} identified" if named_skills else
        ("Skill bar located" if skill_regions else
         ("Waiting for skill bar…" if tracking else "Start tracking to verify"))
    )

    trackers = getattr(app, "_effect_trackers", {}) or {}
    buff_now = trackers["buffs"].current() if "buffs" in trackers else ()
    debuff_now = trackers["debuffs"].current() if "debuffs" in trackers else ()
    effect_count = len(buff_now) + len(debuff_now)
    buffs_ok = effect_count > 0
    buffs_detail = (
        f"{len(buff_now)} buff(s), {len(debuff_now)} debuff(s) reading" if buffs_ok else
        ("Listening - cast a buff or enter combat to confirm" if tracking else "Start tracking to verify")
    )

    flasks = getattr(app, "_flask_views", ()) or ()
    flasks_ok = len(flasks) > 0
    flasks_detail = (
        f"{len(flasks)} flask{'s' if len(flasks) != 1 else ''} reading" if flasks_ok else
        ("Waiting for flasks…" if tracking else "Start tracking to verify")
    )

    return {
        "tracking": tracking,
        "resources": (res_ok, res_detail),
        "skills": (skills_ok, skills_detail),
        "buffs": (buffs_ok, buffs_detail),
        "flasks": (flasks_ok, flasks_detail),
    }


class FirstRunSetupDialog:
    """Compact 3-step onboarding card: Display & Theme -> Build Starter -> Live Check."""

    def __init__(self, app, *, manual: bool = False):
        self.app = app
        self.manual = manual
        self.step = 1
        self.display_mode = tk.StringVar(value=app.settings.get("resource_display", "Bars"))
        self.theme_choice = tk.StringVar(value=app_theme_name(app.settings))
        self.starter_choice = tk.StringVar(value="life")
        self.corners_choice = tk.StringVar(value=str(app.settings.get("ui_corners", "rounded") or "rounded"))
        self._previews = []
        self._anim_job = None
        self._poll_job = None
        self._check_rows = {}
        self._step1_cards = {}
        self._step2_cards = {}
        self._applied_setup = False

        theme = app._app_theme()
        win = self.win = tk.Toplevel(app.root, bg=theme.panel)
        win.withdraw()
        win.transient(app.root)
        win.title("VaalAuras Setup")
        win.resizable(False, False)
        if icons := getattr(app, "_window_icons", None):
            win.iconphoto(False, *icons)

        self._stepper = tk.Frame(win, bg=theme.panel_2, padx=22, pady=12)
        self._stepper.pack(fill="x")
        tk.Frame(win, bg=theme.line, height=1).pack(fill="x")
        self._header = tk.Frame(win, bg=theme.panel, padx=22, pady=12)
        self._header.pack(fill="x")
        self._step_badge = tk.Label(self._header, text="", bg=theme.panel, fg=theme.accent,
                                    font=("Segoe UI", 8, "bold"))
        self._title_lbl = tk.Label(self._header, text="", bg=theme.panel, fg=theme.text,
                                   font=(theme.title_font, 18, "bold"))
        self._title_lbl.pack(anchor="w")
        self._sub_lbl = app._label(self._header, "", theme.muted, 9, bg=theme.panel, wraplength=600, justify="left")
        self._sub_lbl.pack(anchor="w", pady=(3, 0))

        self._content = tk.Frame(win, bg=theme.panel, padx=22, pady=4)
        self._content.pack(fill="both", expand=True)

        tk.Frame(win, bg=theme.line, height=1).pack(fill="x", pady=(14, 0))
        self._footer = tk.Frame(win, bg=theme.panel, padx=22, pady=12)
        self._footer.pack(fill="x")

        win.protocol("WM_DELETE_WINDOW", self.finish)
        win.bind("<Escape>", lambda _e: self.finish())
        self._render_step()

        win.update_idletasks()
        x = app.root.winfo_rootx() + max(0, (app.root.winfo_width() - win.winfo_reqwidth()) // 2)
        y = app.root.winfo_rooty() + max(0, (app.root.winfo_height() - win.winfo_reqheight()) // 2)
        win.geometry(f"{x:+d}{y:+d}")
        win.deiconify()
        win.update_idletasks()
        apply_dark_titlebar(win, theme)
        app._style_windows_title_bar(win)
        win.lift()
        win.grab_set()
        win.focus_set()

    def _cancel_jobs(self):
        for attr in ("_anim_job", "_poll_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.win.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def _clear(self):
        self._cancel_jobs()
        self._previews.clear()
        self._check_rows.clear()
        for frame in (self._content, self._footer):
            for child in frame.winfo_children():
                child.destroy()

    def _render_stepper(self):
        theme = self.app._app_theme()
        for child in self._stepper.winfo_children():
            child.destroy()
        self._stepper.configure(bg=theme.panel_2)
        self._step_dot_photos = []
        steps = ((1, "Display & theme"), (2, "Build starter"), (3, "Live check"))
        for idx, (num, label) in enumerate(steps):
            done = num < self.step
            active = num == self.step
            item = tk.Frame(self._stepper, bg=theme.panel_2)
            item.pack(side="left")
            pill_bg = mix_hex(theme.primary, "#e04856", 0.35) if active else (mix_hex(theme.panel_2, theme.green, 0.28) if done else theme.panel_3)
            pill_fg = "#ffffff" if active else (theme.green if done else theme.muted)
            pill_rim = mix_hex(theme.primary, "#ff8890", 0.35) if active else (theme.green if done else theme.line)
            dot = tk.Canvas(item, width=22, height=22, bg=theme.panel_2, bd=0, highlightthickness=0)
            if ImageTk is not None and Image is not None:
                aa = 4
                s = 22 * aa
                im = Image.new("RGBA", (s, s), hex_to_rgba(theme.panel_2, 255))
                d = ImageDraw.Draw(im)
                d.ellipse((aa, aa, s - aa - 1, s - aa - 1), fill=hex_to_rgba(pill_bg, 255), outline=hex_to_rgba(pill_rim, 255), width=aa)
                ph = ImageTk.PhotoImage(im.resize((22, 22), Image.Resampling.LANCZOS), master=dot)
                self._step_dot_photos.append(ph)
                dot.create_image(0, 0, image=ph, anchor="nw")
            else:
                dot.create_oval(1, 1, 20, 20, fill=pill_bg, outline=pill_rim)
            dot.create_text(11, 11, text="✓" if done else str(num), fill=pill_fg, font=("Segoe UI", 8, "bold"))
            dot.pack(side="left", padx=(0, 8))
            tk.Label(
                item, text=label, bg=theme.panel_2,
                fg=theme.accent_hi if active else (theme.text if done else theme.muted),
                font=("Segoe UI", 9, "bold" if active else "normal"),
            ).pack(side="left")
            if idx < len(steps) - 1:
                line_col = theme.accent if done else theme.line
                tk.Frame(self._stepper, bg=line_col, height=1).pack(side="left", fill="x", expand=True, padx=14)

    def _render_step(self):
        self._clear()
        self._render_stepper()
        if self.step == 1:
            self._build_step1()
        elif self.step == 2:
            self._build_step2()
        else:
            self._build_step3()
        self.win.update_idletasks()

    def _build_step1(self):
        app = self.app
        theme = app._app_theme()
        preview_theme = get_app_theme(self.theme_choice.get())
        self._step_badge.configure(text="STEP 1 OF 3 · DISPLAY & THEME")
        self._title_lbl.configure(text="Choose your HUD style")
        self._sub_lbl.configure(text="Pick Globes or Bars and a visual theme. You can fine-tune every element later.")

        cards = tk.Frame(self._content, bg=theme.panel)
        cards.pack(fill="x")
        for col in range(2):
            cards.columnconfigure(col, weight=1, uniform="setup_display")

        self._step1_cards = {}
        self._step1_checks = {}
        self._step1_canvases = {}
        self._step1_chk_photos = []
        for col, (mode, title, desc, legend_items) in enumerate((
            (
                "Globe",
                "Globes",
                "Split dual PoE globes combining Life, ES, and Ward on the left with Mana, Darkness, and Spirit on the right.",
                (
                    (("Life", "#ff5a52"), ("ES", "#65e9ff"), ("Ward", "#74a9ff")),
                    (("Mana", "#4da6ff"), ("Dark", "#b684d4"), ("Spirit", "#92ff00")),
                ),
            ),
            (
                "Bars",
                "Bars",
                "Full split bars on both flanks showing Ward, ES, Life on the left and Rage, Darkness, Mana, Valour, and Spirit on the right.",
                (
                    (("Ward", "#74a9ff"), ("ES", "#65e9ff"), ("Life", "#ff5a52")),
                    (("Rage", "#ff5c54"), ("Spirit", "#92ff00"), ("Mana", "#4da6ff"), ("Valour", "#d6a94f"), ("Dark", "#b684d4")),
                ),
            ),
        )):
            layout = self._step1_preview_layout(mode, preview_theme)
            card = RoundedFrame(
                cards, bg=theme.panel_2, border=theme.line, outer_bg=theme.panel,
                radius=10, padx=12, pady=12, cursor="hand2",
            )
            card.grid(row=0, column=col, padx=(0, 8) if col == 0 else (8, 0), sticky="nsew")
            self._step1_cards[mode] = card

            well = RoundedFrame(
                card, bg=preview_theme.ink, border=theme.line, outer_bg=theme.panel_2,
                radius=8, padx=6, pady=6, cursor="hand2",
            )
            well.pack(fill="x")
            preview = tk.Canvas(well, width=286, height=140, bg=preview_theme.ink, highlightthickness=0, bd=0, takefocus=False)
            preview.pack()
            self._step1_canvases[mode] = preview
            self._previews.append((preview, app._resource_layout_preview(preview, layout, preview_theme)))

            # Floating circular warm gold checkmark badge in top-right corner of selected preview well
            chk_badge = tk.Canvas(well, width=22, height=22, bg=preview_theme.ink, bd=0, highlightthickness=0, cursor="hand2")
            if ImageTk is not None and Image is not None:
                aa = 4
                s = 22 * aa
                im = Image.new("RGBA", (s, s), hex_to_rgba(preview_theme.ink, 255))
                d = ImageDraw.Draw(im)
                d.ellipse((aa, aa, s - aa - 1, s - aa - 1), fill=hex_to_rgba(theme.accent, 255))
                ph = ImageTk.PhotoImage(im.resize((22, 22), Image.Resampling.LANCZOS), master=chk_badge)
                self._step1_chk_photos.append(ph)
                chk_badge.create_image(0, 0, image=ph, anchor="nw")
            else:
                chk_badge.create_oval(1, 1, 20, 20, fill=theme.accent, outline="")
            chk_badge.create_text(11, 11, text="✓", fill="#160f0b", font=("Segoe UI", 9, "bold"))
            self._step1_checks[mode] = chk_badge

            # Clean per-resource semantic colored legend strip right below the preview
            leg_row = tk.Frame(well, bg=preview_theme.ink)
            leg_row.pack(fill="x", pady=(3, 1))
            leg_children = [leg_row]
            for l_idx, group_tokens in enumerate(legend_items):
                grp = tk.Frame(leg_row, bg=preview_theme.ink, cursor="hand2")
                grp.pack(side="left" if l_idx == 0 else "right", padx=(4, 10) if l_idx == 0 else (10, 4))
                leg_children.append(grp)
                for t_idx, (tok_txt, tok_col) in enumerate(group_tokens):
                    if t_idx > 0:
                        sep = tk.Label(grp, text="·", bg=preview_theme.ink, fg=theme.muted, font=("Segoe UI", 7), padx=2, bd=0, cursor="hand2")
                        sep.pack(side="left")
                        leg_children.append(sep)
                    tlbl = tk.Label(grp, text=tok_txt, bg=preview_theme.ink, fg=tok_col, font=("Segoe UI", 7, "bold"), padx=0, bd=0, cursor="hand2")
                    tlbl.pack(side="left")
                    leg_children.append(tlbl)

            details = tk.Frame(card, bg=theme.panel_2)
            details.pack(fill="both", expand=True, pady=(10, 0))
            lbl = tk.Label(details, text=title, bg=theme.panel_2, fg=theme.text,
                           font=(theme.title_font, 14, "bold"), anchor="w")
            lbl.pack(fill="x")
            sub = app._label(details, desc, theme.muted, 8, bg=theme.panel_2, wraplength=278, justify="left")
            sub.pack(anchor="w", pady=(3, 0))
            for widget in (card, well, preview, *leg_children, details, lbl, sub, chk_badge):
                widget.bind("<Button-1>", lambda _e, m=mode: self._select_display(m))

        self._sync_step1_borders()

        theme_wrap = tk.Frame(self._content, bg=theme.panel)
        theme_wrap.pack(fill="x", pady=(12, 0))
        app._label(theme_wrap, "OVERLAY & APP THEME", theme.muted, 8, True, bg=theme.panel).pack(anchor="w", pady=(0, 6))
        ThemeSwatchStrip(
            theme_wrap, self.theme_choice, theme, command=self._refresh_step1_theme_previews,
            bg=theme.panel, horizontal=True,
        ).pack(fill="x")

        corners_wrap = tk.Frame(self._content, bg=theme.panel)
        corners_wrap.pack(fill="x", pady=(12, 2))
        app._label(corners_wrap, "CORNER STYLE (APPLIES TO EVERYTHING)", theme.muted, 8, True, bg=theme.panel).pack(side="left")

        def _on_corners_pick():
            from va_ui_kit import set_ui_corners
            mode = "square" if self.corners_choice.get() == "square" else "rounded"
            app.settings["ui_corners"] = mode
            set_ui_corners(mode)
            self._render_step()

        from va_ui_kit import SegmentedControl
        SegmentedControl(
            corners_wrap,
            self.corners_choice,
            (("rounded", "Rounded corners"), ("square", "Square corners")),
            theme,
            command=_on_corners_pick,
            compact=False,
            equal_width=False,
            bg=theme.panel_2,
            outer_bg=theme.panel,
        ).pack(side="right")

        RoundedButton(
            self._footer, "Skip setup", self.finish, theme,
            ghost=True, compact=True, outer_bg=theme.panel,
        ).pack(side="left")
        RoundedButton(
            self._footer, "Next: Build starter  →", self._goto_step2, theme,
            primary=True, compact=False, radius=8, padx=16, pady=7, outer_bg=theme.panel,
        ).pack(side="right")
        self._animate_step1()

    @staticmethod
    def _step1_preview_layout(mode: str, preview_theme):
        layout = default_layout(mode)
        layout["overlay_graphics"] = preview_theme.name
        if mode == "Globe":
            # Match right globe legend (Mana left, Darkness right, Spirit purple crown arc on top).
            layout["bar_visibility"].update(darkness=True, rage=False, spirit=True, valour=False)
            layout["resource_globe_order"] = (
                "life", "shield", "ward", "mana", "darkness", "spirit", "rage", "valour", "corrupted blood",
            )
        else:
            layout["_preview_show_text"] = True
        return layout

    def _refresh_step1_theme_previews(self):
        if self.step != 1:
            return
        preview_theme = get_app_theme(self.theme_choice.get())
        self._previews.clear()
        for mode, canvas in getattr(self, "_step1_canvases", {}).items():
            if not canvas.winfo_exists():
                continue
            canvas.delete("all")
            canvas.configure(bg=preview_theme.ink)
            layout = self._step1_preview_layout(mode, preview_theme)
            self._previews.append((canvas, self.app._resource_layout_preview(canvas, layout, preview_theme)))

    def _select_display(self, mode):
        self.display_mode.set(mode)
        self._sync_step1_borders()

    def _sync_step1_borders(self):
        theme = self.app._app_theme()
        chosen = self.display_mode.get()
        for mode, card in self._step1_cards.items():
            active = mode == chosen
            if hasattr(card, "set_style"):
                card.set_style(border=theme.accent_hi if active else theme.line, border_w=2 if active else 1)
            else:
                card.configure(highlightbackground=theme.accent_hi if active else theme.line)
            badge = getattr(self, "_step1_checks", {}).get(mode)
            if badge is not None and badge.winfo_exists():
                if active:
                    badge.place(relx=1.0, x=-6, y=6, anchor="ne")
                    tk.Misc.lift(badge)
                else:
                    badge.place_forget()

    def _animate_step1(self):
        now = time.monotonic()
        for preview, views in self._previews:
            _animate_resource_textures(preview, views, now)
        self._anim_job = self.win.after(round(1000 / EFFECT_GLOW_FPS), self._animate_step1)

    def _goto_step2(self):
        self.step = 2
        self._render_step()

    def _build_step2(self):
        app = self.app
        theme = app._app_theme()
        self._step_badge.configure(text="STEP 2 OF 3  ·  BUILD STARTER")
        self._title_lbl.configure(text="Pick a build starter")
        self._sub_lbl.configure(text="Configures sensible resource bars, alerts, and starter buff/debuff tracking for your build.")

        grid = tk.Frame(self._content, bg=theme.panel)
        grid.pack(fill="x", pady=(4, 0))
        for col in range(2):
            grid.columnconfigure(col, weight=1, uniform="starter_cards")

        self._step2_cards = {}
        self._step2_checks = {}
        for idx, (key, title, desc) in enumerate(BUILD_STARTERS):
            row, col = divmod(idx, 2)
            card = tk.Frame(grid, bg=theme.panel_2, padx=14, pady=12,
                            highlightthickness=2, highlightbackground=theme.line, cursor="hand2")
            card.grid(row=row, column=col, padx=(0, 6) if col == 0 else (6, 0),
                      pady=(0, 8) if row == 0 else (0, 0), sticky="nsew")
            self._step2_cards[key] = card
            top_row = tk.Frame(card, bg=theme.panel_2)
            top_row.pack(fill="x")
            lbl = tk.Label(top_row, text=title, bg=theme.panel_2, fg=theme.text,
                           font=(theme.title_font, 13, "bold"))
            lbl.pack(side="left")
            chk = tk.Label(
                top_row, text="✓", bg=theme.primary, fg=theme.primary_fg,
                font=("Segoe UI", 8, "bold"), padx=6, pady=0,
                highlightthickness=1, highlightbackground=theme.primary_border,
            )
            self._step2_checks[key] = chk
            sub = app._label(card, desc, theme.muted, 9, bg=theme.panel_2, wraplength=260, justify="left")
            sub.pack(anchor="w", pady=(5, 0))
            for widget in (card, top_row, lbl, sub, chk):
                widget.bind("<Button-1>", lambda _e, k=key: self._select_starter(k))

        self._sync_step2_borders()

        app._button(self._footer, "‹  Back", self._goto_step1, compact=True).pack(side="left")
        app._button(self._footer, "Apply & check live  ›", self._apply_and_goto_step3,
                    primary=True, compact=True).pack(side="right")
        app._button(self._footer, "Skip starter", self._apply_display_only_and_step3,
                    compact=True).pack(side="right", padx=(0, 6))

    def _select_starter(self, key):
        self.starter_choice.set(key)
        self._sync_step2_borders()

    def _sync_step2_borders(self):
        theme = self.app._app_theme()
        chosen = self.starter_choice.get()
        for key, card in self._step2_cards.items():
            active = key == chosen
            card.configure(highlightbackground=theme.accent_hi if active else theme.line)
            chk = getattr(self, "_step2_checks", {}).get(key)
            if chk is not None and chk.winfo_exists():
                if active:
                    if not chk.winfo_manager():
                        chk.pack(side="right")
                else:
                    chk.pack_forget()

    def _goto_step1(self):
        self.step = 1
        self._render_step()

    def _apply_step1_and_starter(self, *, with_starter: bool):
        app = self.app
        mode = self.display_mode.get()
        chosen_theme = self.theme_choice.get()
        layout = default_layout(mode)
        app._apply_saved_layout(layout)
        if with_starter:
            avail_debuffs = set(getattr(app, "_effect_catalog_icons", {}).get("debuffs", ())) or None
            avail_buffs = set(getattr(app, "_effect_catalog_icons", {}).get("buffs", ())) or None
            apply_build_starter(
                app.settings, self.starter_choice.get(),
                available_debuffs=avail_debuffs, available_buffs=avail_buffs,
            )
        rebuilt = False
        if chosen_theme in APP_THEMES:
            app.settings["overlay_graphics"] = chosen_theme
            app.settings["overlay_themes"].clear()
            if chosen_theme != app.settings.get("app_theme"):
                app.settings["app_theme"] = chosen_theme
                app.settings["ui_corners"] = "square" if self.corners_choice.get() == "square" else "rounded"
                app._apply_app_theme()
                rebuilt = True
        if not rebuilt:
            desired_corners = "square" if self.corners_choice.get() == "square" else "rounded"
            if app.settings.get("ui_corners", "rounded") != desired_corners:
                app.settings["ui_corners"] = desired_corners
                app._apply_app_theme()
                rebuilt = True
        if with_starter and not rebuilt and getattr(app, "_settings_panel", None) is not None and app._settings_panel.winfo_exists():
            app._rebuild_layout_controls()
        app._appearance_changed()
        app._save_settings()
        self._applied_setup = True
        theme = app._app_theme()
        self.win.configure(bg=theme.panel)
        for frame in (self._header, self._content, self._footer):
            frame.configure(bg=theme.panel)
        self._step_badge.configure(bg=theme.panel, fg=theme.accent)
        self._title_lbl.configure(bg=theme.panel, fg=theme.text)
        self._sub_lbl.configure(bg=theme.panel, fg=theme.muted)
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.lift()

    def _apply_and_goto_step3(self):
        self._apply_step1_and_starter(with_starter=True)
        self.step = 3
        self._render_step()

    def _apply_display_only_and_step3(self):
        self._apply_step1_and_starter(with_starter=False)
        self.step = 3
        self._render_step()

    def _build_step3(self):
        app = self.app
        theme = app._app_theme()
        self._step_badge.configure(text="STEP 3 OF 3  ·  LIVE SETUP CHECK")
        self._title_lbl.configure(text="Verify live tracking")
        self._sub_lbl.configure(
            text="Start tracking and switch to Path of Exile 2 - checkmarks turn green automatically as each HUD group reads cleanly."
        )

        card = RoundedFrame(
            self._content, bg=theme.panel_2, border=theme.panel_border, outer_bg=theme.panel,
            radius=10, padx=16, pady=12,
        )
        card.pack(fill="x", pady=(4, 0))

        self._check_rows = {}
        for key, label in (
            ("resources", "Resources (Life / ES / Mana)"),
            ("skills", "Skill Bar"),
            ("buffs", "Buffs & Debuffs"),
            ("flasks", "Flasks"),
        ):
            row = tk.Frame(card, bg=theme.panel_2)
            row.pack(fill="x", pady=5)
            mark = tk.Label(row, text="○", bg=theme.panel_2, fg=theme.muted,
                            font=("Segoe UI", 12, "bold"), width=2)
            mark.pack(side="left")
            tk.Label(row, text=label, bg=theme.panel_2, fg=theme.text,
                     font=("Segoe UI", 10, "bold"), width=24, anchor="w").pack(side="left")
            detail = tk.Label(row, text="", bg=theme.panel_2, fg=theme.muted,
                              font=("Segoe UI", 9), anchor="w")
            detail.pack(side="left", fill="x", expand=True)
            self._check_rows[key] = (mark, detail)

        self._start_btn = app._button(self._footer, "Start Tracking", self._start_tracking, compact=True)
        app._button(self._footer, "‹  Back", self._goto_step2, compact=True).pack(side="left")
        self._start_btn.pack(side="left", padx=(8, 0))
        app._button(self._footer, "Finish", self.finish, primary=True, compact=True).pack(side="right")

        self._poll_step3()

    def _start_tracking(self):
        self.app.start()
        self._poll_step3()

    def _poll_step3(self):
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        if not self.win.winfo_exists():
            return
        theme = self.app._app_theme()
        status = onboarding_readiness(self.app)
        for key, (mark, detail) in self._check_rows.items():
            ok, text = status[key]
            mark.configure(text="✓" if ok else "○", fg="#5ee08a" if ok else theme.muted)
            detail.configure(text=text, fg=theme.text if ok else theme.muted)
        if status["tracking"]:
            self._start_btn.configure(text="Tracking active", state="disabled")
        else:
            self._start_btn.configure(text="Start Tracking", state="normal")
        self._poll_job = self.win.after(400, self._poll_step3)

    def finish(self):
        self._cancel_jobs()
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except tk.TclError:
            pass
        desired_corners = "square" if self.corners_choice.get() == "square" else "rounded"
        if not self._applied_setup and self.app.settings.get("ui_corners", "rounded") != desired_corners:
            self.app.settings["ui_corners"] = desired_corners
            self.app._apply_app_theme()
            self.app._save_settings()
        if not self.manual:
            self.app._save_settings()
            if self.app.settings.get("auto_update_check", True):
                self.app._update_check_job = self.app.root.after(
                    3500, lambda: self.app._check_for_updates_async(manual=False),
                )
