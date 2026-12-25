"""Dark, in-window popovers for the layout editor."""

import tkinter as tk
from tkinter import ttk

from va_layout_share import IMPORT_SECTIONS
from va_theme import SmoothCanvasScroller, get_app_theme


class LayoutMenu:
    def __init__(self, window, canvas, theme=None):
        self.window = window
        self.canvas = canvas
        self.theme = theme or get_app_theme()
        self.frame = None

    def dismiss(self, restore_focus=True):
        if self.frame is None:
            return False
        self.frame.grab_release()
        self.frame.destroy()
        self.frame = None
        if restore_focus:
            self.canvas.focus_set()
        return True

    def _start(self, x, y):
        theme = self.theme
        self.dismiss(restore_focus=False)
        self.location = (x, y)
        self.frame = tk.Frame(self.window, bg=theme.panel, padx=5, pady=5,
                              highlightbackground=theme.panel_glow, highlightthickness=1)
        self.frame.bind("<Button-1>", self._outside)
        self.frame.bind("<Button-3>", self._outside)

    def _outside(self, event):
        if not (0 <= event.x < self.frame.winfo_width() and 0 <= event.y < self.frame.winfo_height()):
            self.dismiss()
            return "break"

    def _place(self, focus):
        self.frame.update_idletasks()
        x, y = self.location
        x = max(0, min(x, self.window.winfo_width() - self.frame.winfo_reqwidth()))
        y = max(0, min(y, self.window.winfo_height() - self.frame.winfo_reqheight()))
        self.frame.place(x=x, y=y)
        self.frame.lift()
        self.frame.update_idletasks()
        self.frame.grab_set()
        focus.focus_set()

    def open(self, x, y, title, entries):
        self._start(x, y)
        self._page(title, entries)

    def _page(self, title, entries, back=None):
        theme = self.theme
        for child in self.frame.winfo_children():
            child.destroy()
        tk.Frame(self.frame, bg=theme.panel_glow, height=2).pack(fill="x", pady=(0, 3))
        header = tk.Label(self.frame, text=title, bg=theme.panel, fg=theme.accent, anchor="w", padx=7, pady=5,
                          font=("Segoe UI", 9, "bold"))
        header.pack(fill="x")
        tk.Frame(self.frame, bg=theme.line, height=1).pack(fill="x")
        if back is not None:
            entries = [("‹  Back", back), *entries]
        height = min(max(1, len(entries)) * 27, max(80, self.window.winfo_height() - 65), 384)
        body = tk.Frame(self.frame, bg=theme.panel)
        body.pack(fill="x")
        listing = tk.Canvas(body, width=224, height=height, bg=theme.panel, highlightthickness=0)
        listing.pack(side="left", fill="x", expand=True)
        scrollbar = None
        if len(entries) * 27 > height:
            scrollbar = ttk.Scrollbar(body, style="Vaal.Vertical.TScrollbar")
            scrollbar.pack(side="right", fill="y")
            listing.configure(yscrollcommand=scrollbar.set)
        scroller = SmoothCanvasScroller(listing, scrollbar)
        rows = tk.Frame(listing, bg=theme.panel)
        listing.create_window(0, 0, window=rows, anchor="nw", width=224)
        listing.configure(scrollregion=(0, 0, 224, len(entries) * 27), yscrollincrement=27)
        buttons = []

        def scroll(event):
            scroller.scroll(-max(1, abs(event.delta) // 120) if event.delta > 0 else
                            max(1, abs(event.delta) // 120), "units")
            return "break"

        def navigate(index, step):
            if buttons:
                index = (index + step) % len(buttons)
                scroller.moveto(index / len(buttons))
                buttons[index].focus_set()
            return "break"

        def choose(label, action):
            if isinstance(action, list):
                self._page(label, action, back=lambda: self._page(title, entries[int(back is not None):], back))
            elif action is back:
                action()
            else:
                self.dismiss()
                action()

        def escape(_event):
            self.dismiss()
            return "break"

        for index, (label, action) in enumerate(entries):
            row = tk.Frame(rows, bg=theme.panel, height=27)
            row.pack(fill="x")
            row.pack_propagate(False)
            button = tk.Button(row, text=label + ("  ›" if isinstance(action, list) else ""),
                               command=lambda l=label, a=action: choose(l, a),
                               anchor="w", bg=theme.panel, fg=theme.text,
                               activebackground=theme.panel_3, activeforeground=theme.text,
                               relief="flat", bd=0, padx=7, font=("Segoe UI", 9))
            button.pack(fill="both", expand=True)
            button.bind("<Enter>", lambda _, b=button: b.configure(bg=theme.panel_2))
            button.bind("<Leave>", lambda _, b=button: b.configure(bg=theme.panel))
            button.bind("<Up>", lambda _, i=index: navigate(i, -1))
            button.bind("<Down>", lambda _, i=index: navigate(i, 1))
            button.bind("<Return>", lambda _, b=button: b.invoke())
            button.bind("<Escape>", escape)
            button.bind("<MouseWheel>", scroll)
            buttons.append(button)
        listing.bind("<MouseWheel>", scroll)
        self._place(buttons[0] if buttons else self.frame)

    def edit_number(self, x, y, title, value, low, high, apply):
        theme = self.theme
        self._start(x, y)
        tk.Label(self.frame, text=title, bg=theme.panel, fg=theme.accent, padx=7, pady=5).pack(anchor="w")
        field = tk.Entry(self.frame, bg=theme.panel_3, fg=theme.text, insertbackground=theme.text,
                         relief="flat", width=22)
        field.insert(0, str(value))
        field.selection_range(0, "end")
        field.pack(fill="x", padx=7)
        hint = tk.Label(self.frame, text=f"{low} to {high}", bg=theme.panel, fg=theme.muted, pady=4)
        hint.pack()

        def submit(_event=None):
            try:
                number = int(field.get())
                if low <= number <= high:
                    self.dismiss()
                    apply(number)
                    return "break"
            except ValueError:
                pass
            hint.configure(text=f"Enter a whole number from {low} to {high}.")
            return "break"

        tk.Button(self.frame, text="Apply", command=submit, bg=theme.panel_3, fg=theme.text,
                  activebackground=theme.btn_hover, activeforeground=theme.text, relief="flat").pack(fill="x", padx=7)
        field.bind("<Return>", submit)
        self._place(field)

    def edit_text(self, x, y, title, value, apply, *, hint="", max_length=32, action_label="Save"):
        theme = self.theme
        self._start(x, y)
        tk.Frame(self.frame, bg=theme.panel_glow, height=2).pack(fill="x", pady=(0, 3))
        tk.Label(self.frame, text=title, bg=theme.panel, fg=theme.accent, padx=7, pady=5,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        field = tk.Entry(self.frame, bg=theme.panel_3, fg=theme.text, insertbackground=theme.text,
                         relief="flat", width=26, font=("Segoe UI", 9))
        field.insert(0, str(value or ""))
        field.selection_range(0, "end")
        field.pack(fill="x", padx=7, ipady=3)
        if hint:
            tk.Label(self.frame, text=hint, bg=theme.panel, fg=theme.muted, padx=7, pady=4,
                     font=("Segoe UI", 8), wraplength=210, justify="left").pack(anchor="w")

        def submit(_event=None):
            cleaned = " ".join(field.get().split())[:max_length]
            self.dismiss()
            apply(cleaned)
            return "break"

        actions = tk.Frame(self.frame, bg=theme.panel)
        actions.pack(fill="x", padx=7, pady=(4, 2))
        tk.Button(actions, text=action_label, command=submit, bg=theme.primary, fg=theme.primary_fg,
                  activebackground=theme.primary_hover, activeforeground=theme.primary_fg,
                  relief="flat", padx=8, pady=3, font=("Segoe UI", 9, "bold")).pack(side="left")
        tk.Button(actions, text="Cancel", command=self.dismiss, bg=theme.panel_3, fg=theme.text,
                  activebackground=theme.btn_hover, activeforeground=theme.text,
                  relief="flat", padx=8, pady=3, font=("Segoe UI", 9)).pack(side="left", padx=(6, 0))
        field.bind("<Return>", submit)
        field.bind("<Escape>", lambda _event: self.dismiss() and "break")
        self._place(field)

    def share_layout(self, *, code=None, import_code=None, export_error=None,
                     preview_code=None, title=None, message=None, show_sections=True, location=None):
        theme = self.theme
        exporting = import_code is None
        loc = location or getattr(self, "location", None)
        if loc is None:
            loc = (max(24, (self.window.winfo_width() - 440) // 2),
                   max(24, (self.window.winfo_height() - 320) // 2))
        self._start(*loc)
        frame = self.frame
        heading = title or ("Export layout" if exporting else "Import layout")
        subtitle = message or ("Copy this code to share your layout and settings." if exporting else
                               "Paste a layout or bar share code to preview and import.")
        tk.Label(frame, text=heading, bg=theme.panel, fg=theme.accent, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=5)
        tk.Label(frame, text=subtitle, bg=theme.panel, fg=theme.muted, wraplength=400, justify="left").pack(anchor="w", padx=5)
        field = tk.Text(frame, width=54, height=5, wrap="char", undo=not exporting, bg=theme.panel_2, fg=theme.text,
                        insertbackground=theme.text, font=("Consolas", 9), relief="flat", padx=5, pady=5)
        field.pack(fill="x", padx=5, pady=6)
        sections = {}
        choices_wrap = None
        detected_type = {"value": None}

        preview_frame = preview_title = preview_body = None
        if not exporting and preview_code is not None:
            preview_frame = tk.Frame(frame, bg=theme.panel_2, padx=8, pady=6,
                                     highlightbackground=theme.line, highlightthickness=1)
            preview_title = tk.Label(preview_frame, text="", bg=theme.panel_2, fg=theme.accent,
                                     font=("Segoe UI", 9, "bold"), anchor="w", justify="left")
            preview_title.pack(anchor="w", fill="x")
            preview_body = tk.Label(preview_frame, text="", bg=theme.panel_2, fg=theme.text,
                                    font=("Segoe UI", 8), wraplength=386, anchor="w", justify="left")
            preview_body.pack(anchor="w", fill="x", pady=(2, 0))

        def update_import_button():
            if exporting:
                return
            if not show_sections or detected_type["value"] == "effect_bar":
                has_text = bool(field.get("1.0", "end-1c").strip())
                wrong_kind = (not show_sections and detected_type["value"] == "layout")
                submit_button.configure(
                    text="Import bar",
                    state="normal" if (has_text and not wrong_kind) else "disabled",
                )
            else:
                submit_button.configure(
                    text="Import selected",
                    state="normal" if any(choice.get() for choice in sections.values()) else "disabled",
                )

        if not exporting and show_sections:
            choices_wrap = tk.Frame(frame, bg=theme.panel)
            choices_wrap.pack(fill="x", padx=5)
            choices = tk.Frame(choices_wrap, bg=theme.panel)
            choices.pack(fill="x")
            for index, section in enumerate(IMPORT_SECTIONS):
                sections[section] = tk.BooleanVar(frame, value=True)
                tk.Checkbutton(choices, text=section.title(), variable=sections[section], command=update_import_button,
                               bg=theme.panel, fg=theme.text, activebackground=theme.panel, activeforeground=theme.text,
                               selectcolor=theme.panel_2, anchor="w", relief="flat").grid(
                    row=index // 3, column=index % 3, padx=(0, 10), sticky="w")
            tk.Label(choices_wrap, text="Positioning includes the overlay origin and placements for checked sections. "
                     "Selecting all sections also replaces setup and saved layouts.", bg=theme.panel, fg=theme.muted,
                     wraplength=400, justify="left").pack(anchor="w", pady=(3, 6))
        note = tk.Label(frame, text=export_error or "", bg=theme.panel, fg=theme.red if export_error else theme.muted,
                        wraplength=400, justify="left")

        def refresh_preview(_event=None):
            if exporting or preview_code is None or self.frame is None:
                return
            raw = field.get("1.0", "end-1c").strip()
            if not raw:
                detected_type["value"] = None
                if preview_frame is not None and preview_frame.winfo_ismapped():
                    preview_frame.pack_forget()
                if choices_wrap is not None and not choices_wrap.winfo_ismapped():
                    choices_wrap.pack(fill="x", padx=5, before=actions)
                note.configure(text="", fg=theme.muted)
                update_import_button()
                return
            try:
                summary = preview_code(raw)
            except ValueError as error:
                detected_type["value"] = None
                if preview_frame is not None and preview_frame.winfo_ismapped():
                    preview_frame.pack_forget()
                note.configure(text=str(error), fg=theme.muted)
                update_import_button()
                return
            detected_type["value"] = summary.get("type")
            if preview_frame is not None:
                preview_title.configure(text=summary.get("title", "Preview"))
                preview_body.configure(text="\n".join(summary.get("lines", ())))
                if not preview_frame.winfo_ismapped():
                    anchor_widget = choices_wrap if (choices_wrap is not None and choices_wrap.winfo_ismapped()) else actions
                    preview_frame.pack(fill="x", padx=5, pady=(0, 6), before=anchor_widget)
            if choices_wrap is not None:
                if detected_type["value"] == "effect_bar":
                    if choices_wrap.winfo_ismapped():
                        choices_wrap.pack_forget()
                elif not choices_wrap.winfo_ismapped():
                    choices_wrap.pack(fill="x", padx=5, before=actions)
            if not show_sections and detected_type["value"] == "layout":
                note.configure(text="This is a full layout code. Use Layouts → Import layout to import it.", fg=theme.red)
            else:
                note.configure(text="", fg=theme.muted)
            update_import_button()
            self._place(field)

        def select_all(_event=None):
            field.tag_add("sel", "1.0", "end-1c")
            return "break"

        def submit():
            if exporting:
                self.window.clipboard_clear()
                self.window.clipboard_append(code)
                note.configure(text="Copied to clipboard.", fg=theme.accent)
                return
            try:
                import_code(field.get("1.0", "end-1c"), tuple(key for key, choice in sections.items() if choice.get()))
            except ValueError as error:
                note.configure(text=str(error), fg=theme.red)
                self._place(field)
            else:
                self.dismiss()

        actions = tk.Frame(frame, bg=theme.panel)
        actions.pack(fill="x", padx=5)
        submit_text = "Copy code" if exporting else ("Import selected" if show_sections else "Import bar")
        submit_button = tk.Button(actions, text=submit_text, command=submit,
                                  bg=theme.primary, fg=theme.primary_fg, activebackground=theme.primary_hover,
                                  activeforeground=theme.primary_fg,
                                  state="disabled" if (export_error or (not exporting and not show_sections)) else "normal",
                                  relief="flat", padx=8, pady=4)
        submit_button.pack(side="left")
        tk.Button(actions, text="Close" if exporting else "Cancel", command=self.dismiss,
                  bg=theme.panel_3, fg=theme.text, activebackground=theme.btn_hover, activeforeground=theme.text,
                  relief="flat", padx=8, pady=4).pack(side="left", padx=5)
        note.pack(anchor="w", padx=5)
        field.bind("<Control-a>", select_all)
        field.bind("<Escape>", lambda _event: self.dismiss() and "break")
        if not exporting and preview_code is not None:
            field.bind("<KeyRelease>", lambda _e: frame.after_idle(refresh_preview))
            field.bind("<<Paste>>", lambda _e: frame.after_idle(refresh_preview))
        if exporting:
            field.insert("1.0", code or "")
            field.configure(state="disabled")
            select_all()
        self._place(field)
