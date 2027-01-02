"""Canvas rendering for resources, skills, charms, and status effects."""

import ctypes
import math
import sys
import threading
import time
import tkinter as tk
from collections import OrderedDict
from functools import lru_cache
from itertools import groupby
from tkinter import font as tkfont
from typing import NamedTuple

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageOps

from va_assets import open_asset_image, resolve_asset
from va_capture_backend import (
    _open_mss, clip_round_overlay_button, get_foreground_window, make_click_through, send_chat_command,
    set_foreground_window,
)
from va_charms import CHARM_ART_SIZE, sample_charms
from va_config import (
    DEFAULT_BADGE_OPACITY,
    DEFAULT_EXERTED_COLOR,
    DEFAULT_GLOBE_OVERFLOW_TEXTURE,
    DEFAULT_KEY_TEXT,
    DEFAULT_OVERFLOW_TEXTURE,
    DEFAULT_POLL_DELAY,
    DEFAULT_PROGRESS_BAR_COLORS,
    active_stack_bars,
    parse_stack_bar_key,
    BAR_LABELS,
    BAR_TEXT_ANCHORS,
    CD_GLOW_FRAMES,
    sustained_ready_frame,
    CD_GLOW_FRAME_SECONDS,
    CD_GLOW_SECONDS,
    CD_SWIPE_ALPHA,
    CD_SWIPE_STEPS,
    CHARM_SLOT_KEYS,
    EFFECT_GLOW_COLORS,
    effect_bars,
    CUSTOM_EFFECT_BARS,
    EFFECT_SLOT_GROUPS,
    EFFECT_SLOT_KEYS,
    FLASK_SLOT_KEYS,
    KEY_TEXT_RANGES,
    MAX_RESOURCE_VALUE,
    OVERLAY_ALPHA_MODULES,
    OVERLAY_GRAPHICS,
    OVERLAY_THEME_MODULES,
    OVERFLOW_COLORS,
    FILL_TEXTURES,
    GLOBE_FLOW_MATERIALS,
    APP_DIR,
    DATA_DIR,
    LIFE_GLOBE_TEXTURE,
    MANA_ENERGY_TEXTURE,
    REFERENCE_SIZE,
    RESOURCE_BORDER_GLOW_KEYS,
    RESOURCE_GLOW_KEYS,
    RESOURCE_ORNAMENT_BARS,
    SAMPLE_VALUES,
    DEFAULT_FUEL_COLOR,
    TIMER_TEXT_RANGES,
    active_fuel_skills,
    active_warcry_skills,
    exerted_bar_configs,
    exerted_counter_config,
    fuel_bar_configs,
    fuel_counter_config,
    is_fuel_skill,
    is_warcry_skill,
    overlay_theme,
    resource_globe_members,
    skill_name_key,
)
from va_debuff_rules import (
    DEBUFF_SLOTS,
    DEFAULT_EXPIRING_GLOW,
    DEFAULT_MISSING_GLOW,
    effect_is_expiring,
    effect_matches_threshold,
    place_debuffs,
)
from va_debuff_tracking import CAPTURED_ICON_SIZE, TrackedDebuff
from va_effect_glow import (
    DEFAULT_GLOW_STYLE, EFFECT_GLOW_FPS, configured_glow_style, effect_glow_image, ready_glow_image,
    effect_glow_frame, resource_globe_glow_image, resource_globe_pulse, resource_glow_image,
)
from va_flasks import sample_flasks
from va_hud_layout import (
    _editable_layout, _hidden_live_bars, _hidden_live_skills, _ordered_visible, divinity_wing_layout,
)
from va_overflow import (
    GLOBE_FLOW_FRAMES, OVERFLOW_FLOW_FRAMES, globe_fill_texture, globe_overflow_liquid,
    resource_texture_image,
)
from va_linux import configure_linux_overlay, set_linux_overlay_shape
from va_overlay_style import overlay_frame, resource_globe_art, resource_globe_liquid, resource_ornament_width, slot_recess
from va_preview_layer import _picture_font
from va_skill_profiles import skill_profile, slot_counter_position, slot_tracks_fuel, slot_tracks_glory
from va_skills import _GLORY_SKILLS, _skill_name_key
from va_theme import GOLD_HI, KEY, build_ornament_rail, get_app_theme
from va_ui_kit import RoundedEntry, RoundedFrame


try:
    from PIL import ImageTk
except ImportError:
    ImageTk = None


_OVERLAY_FRAME_CACHE_MAX = 64
_EFFECT_BADGE_CACHE_MAX = 64
_EFFECT_GLOW_CACHE_MAX = 168
_SWIPE_CACHE_MAX = CD_SWIPE_STEPS * 4
_ICON_CACHE_MAX = 256
_GLOW_CACHE_MAX = CD_GLOW_FRAMES * 4
_CD_FONT_CACHE_MAX = 64
_HIDEOUT_BUTTON_ART = "va_assets/va_artwork/hideout_button.png"
# Slot on a 1920x1080 frame, under the minimap and left of the quest list.
_HIDEOUT_BUTTON_REF_X = 1643
_HIDEOUT_BUTTON_REF_Y = 250
_HIDEOUT_BUTTON_REF_SIZE = 28


def _tk_master(widget):
    return widget if isinstance(widget, tk.Misc) else None


def _lru_get(cache, key):
    value = cache.get(key)
    if value is not None:
        if isinstance(cache, OrderedDict):
            cache.move_to_end(key)
        else:
            del cache[key]
            cache[key] = value
    return value


def _lru_put(cache, key, value, maxsize):
    if key in cache:
        if isinstance(cache, OrderedDict):
            cache[key] = value
            cache.move_to_end(key)
        else:
            del cache[key]
            cache[key] = value
    else:
        cache[key] = value
        while len(cache) > maxsize:
            if isinstance(cache, OrderedDict):
                cache.popitem(last=False)
            else:
                del cache[next(iter(cache))]
    return value


def _bar_points(x, y, w, h, radius):
    if radius <= 0:
        return (x, y, x + w, y, x + w, y + h, x, y + h)
    r = min(radius, w / 2, h / 2)
    return (
        x + r, y, x + w - r, y, x + w, y, x + w, y + r,
        x + w, y + h - r, x + w, y + h, x + w - r, y + h, x + r, y + h,
        x, y + h, x, y + h - r, x, y + r, x, y,
    )


def _glory_bar_points(rect, inset, percent):
    """Trace the clockwise Glory progress bar starting from 12 o'clock."""
    if not percent or percent <= 0:
        return ()
    x, y, w, h = rect
    left, top = x + inset, y + inset
    right, bottom = x + w - 1 - inset, y + h - 1 - inset
    if right <= left or bottom <= top:
        return ()
    cx = (left + right) / 2
    segments = (
        (cx, top, right, top),
        (right, top, right, bottom),
        (right, bottom, left, bottom),
        (left, bottom, left, top),
        (left, top, cx, top),
    )
    remaining = 2.0 * ((right - left) + (bottom - top)) * min(100.0, float(percent)) / 100.0
    points = [cx, top]
    for x0, y0, x1, y1 in segments:
        length = abs(x1 - x0) + abs(y1 - y0)
        if remaining >= length - 1e-6:
            points.extend((x1, y1))
            remaining -= length
            if remaining <= 1e-6:
                break
        else:
            frac = remaining / length
            points.extend((x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac))
            break
    return tuple(points)


@lru_cache(maxsize=256)
def _resource_label_image(family, pixels, text, color, room=None, fallback=None):
    """Sample font outlines at 4x and fit the visible ink, including the dark edge."""
    scale = 4
    stroke = 3
    requested_size = pixels
    while True:
        font = _picture_font(family, pixels * scale, True)
        left, top, right, bottom = font.getbbox(text, stroke_width=stroke)
        width = max(1, round((right - left) / scale))
        if room is None or width <= room:
            break
        if pixels > 5:
            pixels = max(5, pixels * room // width)
        elif fallback is None:
            break
        elif text != fallback:
            text, pixels = fallback, requested_size
        else:
            return None
    height = max(1, round((bottom - top) / scale))
    ink = Image.new("RGBA", (right - left, bottom - top))
    ImageDraw.Draw(ink).text((-left, -top), text, font=font, fill=color,
                             stroke_width=stroke, stroke_fill="#08070a")
    return ink.resize((width, height), Image.Resampling.BICUBIC)


def _set_resource_label(canvas, info, item, image):
    photos = info.setdefault("label_photos", {})
    if image is None:
        photos.pop(item, None)
        canvas.itemconfigure(item, state="hidden")
        return
    if item in photos and photos[item][0] is image:
        return
    photo = ImageTk.PhotoImage(image, master=_tk_master(canvas))
    photos[item] = image, photo
    canvas.itemconfigure(item, image=photo, state="normal")


def _overlay_skin_theme(rect, theme, *, include_modern=False):
    themes = OVERLAY_GRAPHICS if include_modern else tuple(t for t in OVERLAY_GRAPHICS if t != "Modern")
    if theme in themes and ImageTk is not None and min(rect[2:]) >= 4:
        return theme
    return None


def _overlay_skin(canvas, rect, theme, kind, *, visible=True, radius=0, selection=None, tags=()):
    theme = _overlay_skin_theme(rect, theme, include_modern=kind == "seal")
    if theme is None:
        return None
    x, y, w, h = rect
    photo = _overlay_frame_photo(canvas, (w, h, theme, kind, radius, selection))
    if photo is None:
        return None
    item = canvas.create_image(x, y, anchor="nw", image=photo, state="normal" if visible else "hidden", tags=tags)
    return item, photo


def _overlay_frame_photo(canvas, key):
    if not hasattr(canvas, "_overlay_frame_photos"):
        canvas._overlay_frame_photos = OrderedDict()
    cache = canvas._overlay_frame_photos
    photo = _lru_get(cache, key)
    if photo is None:
        frame = overlay_frame(*key)
        if frame is None:
            return None
        photo = ImageTk.PhotoImage(frame, master=_tk_master(canvas))
        _lru_put(cache, key, photo, _OVERLAY_FRAME_CACHE_MAX)
    return photo


def _draw_divinity_wings(canvas, wings, offset_x=0, offset_y=0):
    canvas._resource_wing_images = [
        _overlay_skin(canvas, (x + offset_x, y + offset_y, w, h), "Divinity", kind, tags="resource_wing")
        for kind, (x, y, w, h) in wings
    ]


def _bar_texture(canvas, rect, *, animated, orb=None):
    x, y, width, height = rect
    if ImageTk is None or min(width, height) <= 0:
        return None
    return {"item": canvas.create_image(x, y, anchor="nw", state="hidden"),
            "animated": animated, "orb": orb, "fill": None, "key": None, "photo": None}


def _create_resource_bar(canvas, name, rect, settings, sx, sy, border_color="#000000", *,
                         available_themes=OVERLAY_GRAPHICS):
    if members := resource_globe_members(settings).get(name):
        return _create_resource_globe(canvas, rect, settings, sy, members, border_color, available_themes)
    x, y, w, h = rect
    colors = settings["colors"]
    style = settings["bar_styles"][name]
    radius = max(2, round(5 * min(sx, sy))) if style["border"] == "Rounded" else 0
    theme = _overlay_skin_theme(rect, overlay_theme(settings, "bars", available=available_themes))
    if theme is None:
        # The Modern outline is part of its Canvas geometry.
        canvas.create_polygon(*_bar_points(x, y, w, h, radius), smooth=bool(radius), fill=border_color, outline="")
    fill_radius = max(0, radius - 1)
    if w > 2:
        canvas.create_polygon(*_bar_points(x + 1, y + 1, w - 2, h - 2, fill_radius), smooth=bool(fill_radius),
                              fill=colors["bg"], outline="")
    endcaps = name in RESOURCE_ORNAMENT_BARS
    ornament = resource_ornament_width(w, h) if theme and endcaps else 0
    inset = max(1, ornament)
    fill_rect = x + inset, y + 1, w - 2 * inset, h - 2
    fill_x, fill_y, _, fill_h = fill_rect
    fill_id = canvas.create_polygon(*_bar_points(fill_x, fill_y, 2, fill_h, fill_radius),
                                    smooth=bool(fill_radius), outline="", state="hidden")
    fill_texture = None
    material = style.get("fill_texture")
    if material in FILL_TEXTURES[1:]:
        fill_texture = _bar_texture(canvas, fill_rect, animated=True, orb=material)
    overflow_id = None
    texture = None
    if name in OVERFLOW_COLORS:
        overflow_id = canvas.create_polygon(*_bar_points(fill_x, fill_y, 2, fill_h, fill_radius),
                                            smooth=bool(fill_radius), outline="", state="hidden")
        texture_style = style.get("overflow_texture", DEFAULT_OVERFLOW_TEXTURE)
        if texture_style != "Solid":
            texture = _bar_texture(canvas, fill_rect, animated=texture_style == "Flowing")
    selection = border_color if border_color != "#000000" else None
    skin = _overlay_skin(canvas, rect, theme, "resource" if endcaps else "resource_border",
                         radius=radius, selection=selection)
    glow_item = (canvas.create_image(x, y, anchor="nw", state="hidden")
                 if name in RESOURCE_GLOW_KEYS and ImageTk is not None else None)
    text_id = label_style = None
    if settings["show_text"]:
        anchor = BAR_TEXT_ANCHORS[style["text_alignment"]]
        size = max(6, round(style["size"] * sy) if style["size"] else round(h * 0.61))
        family = canvas.tk.call("font", "actual", (style["font"], -size, "bold"), "-family")
        pad = min(w // 4, max(2, round(8 * sx), ornament + 3 if ornament else 0))
        tx = {"w": x + pad, "e": x + w - pad, "center": x + w / 2}[anchor]
        width = w - 2 * pad if anchor == "center" else w - pad - ornament - 3
        label_style = (family, size, "#ffecd1" if skin else "#ffffff", max(1, width) if skin else None)
        text_id = canvas.create_image(tx, y + h / 2, anchor=anchor, state="hidden")
    return {
        "rect": rect, "fill_rect": fill_rect, "radius": fill_radius, "fill_id": fill_id, "overflow_id": overflow_id,
        "text_id": text_id, "label_style": label_style, "overflow_texture": texture, "fill_texture": fill_texture,
        "last_state": None, "last_label": None, "skin": skin,
        "glow_item": glow_item, "glow_radius": radius, "glow_photo": None, "glow_key": None,
    }


def _resource_overflow_color(settings, name):
    return settings["bar_styles"][name].get("overflow_color", OVERFLOW_COLORS[name])


def _resource_ratio(current, maximum):
    return max(0.0, current / maximum) if current is not None and maximum and maximum > 0 else 0.0


def _resource_fill_key(settings, name, current, maximum, frac):
    color_key = name
    if current is not None and maximum and maximum > 0:
        if name == "life" and settings.get("show_low_life_color", True) and frac < settings["low_life"]:
            color_key = "life_low"
        elif (name in ("mana", "shield", "ward") and settings.get(f"show_low_{name}_color", True)
              and frac <= settings[f"low_{name}"]):
            color_key = f"{name}_low"
        elif (name in ("rage", "darkness", "valour") and settings.get(f"show_full_{name}_color", True)
              and current >= maximum):
            color_key = f"{name}_full"
    return color_key


def _resource_low_glow(settings, name, current, maximum):
    setting = RESOURCE_GLOW_KEYS.get(name)
    if not setting or not settings.get(setting, False) or current is None or maximum is None or maximum <= 0:
        return False
    if name == "valour":
        return current >= maximum
    return current / maximum <= settings[f"low_{name}"]


def _resource_label(settings, name, current, maximum, ratio):
    if current is None or maximum is None:
        return f"{BAR_LABELS[name]}   \u2014"
    text_format = settings["bar_styles"][name]["text_format"]
    numbers = f"{current:,} / {maximum:,}"
    percentage = f"{ratio:.0%}" if maximum else "\u2014"
    if text_format == "Percentage":
        return percentage
    if text_format == "Both":
        return f"{numbers} ({percentage})"
    return numbers


def _globe_label_padding(canvas, settings, members, scale, globe_width, values=None):
    """Reserve room for labels above or extending past the frame."""
    dx = dy = 0
    if not settings["show_text"]:
        return dx, dy
    for pos, name in members.items():
        style = settings["bar_styles"][name]
        above = pos == "top"
        manual_size = style["size"]
        if not (above or manual_size):
            continue
        size = max(1, round(manual_size * scale)) if manual_size else max(5, round(globe_width * .092))
        font = (style["font"], -size, "bold")
        if manual_size:
            current, maximum = ((MAX_RESOURCE_VALUE, MAX_RESOURCE_VALUE) if values is None
                                else values.get(name, (None, None)))
            ratio = MAX_RESOURCE_VALUE if values is None else _resource_ratio(current, maximum)
            label = _resource_label(settings, name, current, maximum, ratio)
            missing = _resource_label(settings, name, None, None, 0)
            width = max(int(canvas.tk.call("font", "measure", font, sample)) for sample in (label, missing))
            dx = max(dx, (width + 1) // 2 + 3)
        height = int(canvas.tk.call("font", "metrics", font, "-linespace"))
        dy = max(dy, height + 3 if above else (height + 1) // 2 + 3)
    return dx, dy


def _globe_shape(image, x, y):
    # X11 makes the overlay transparent outside these occupied spans.
    width, height = image.size
    alpha = image.getchannel("A").tobytes()
    spans = []
    for row in range(height):
        data = alpha[row * width:(row + 1) * width]
        start = data.find(b"\xff")
        while start >= 0:
            end = data.find(b"\x00", start)
            if end < 0:
                end = width
            spans.append((x + start, y + row, end - start, 1))
            start = data.find(b"\xff", end)
    return spans


def _create_globe_rim(canvas, x, y, coverage, opacity):
    """Keep fractional black edge pixels off Tk's binary color-key surface."""
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    pointer = ctypes.c_void_p
    gdi.CreateCompatibleDC.restype = gdi.CreateDIBSection.restype = gdi.SelectObject.restype = pointer
    user.CreateWindowExW.restype = pointer
    width, height = coverage.size
    dc = pointer(gdi.CreateCompatibleDC(None))
    if not dc:
        return False
    # Top-down 32-bit BITMAPINFOHEADER. Black is already premultiplied.
    header = (ctypes.c_int32 * 10)(40, width, -height, (32 << 16) | 1)
    bits = pointer()
    bitmap = pointer(gdi.CreateDIBSection(dc, header, 0, ctypes.byref(bits), None, 0))
    old = pointer(gdi.SelectObject(dc, bitmap)) if bitmap else None
    try:
        if not old or not bits:
            return False
        edge = Image.new("RGBA", coverage.size)
        edge.putalpha(coverage.point(lambda a: a if a < 255 else 0))
        ctypes.memmove(bits, edge.tobytes(), width * height * 4)
        # Layered, click-through, non-activating tool window owned by the HUD.
        owner = user.GetAncestor(canvas.winfo_id(), 2)
        hwnd = pointer(user.CreateWindowExW(
            0x080800A0, "STATIC", None, 0x80000000, 0, 0, width, height, pointer(owner), None, None, None
        ))
        if not hwnd:
            return False
        size = (ctypes.c_long * 2)(width, height)
        origin = (ctypes.c_long * 2)(0, 0)
        blend = (ctypes.c_ubyte * 4)(0, 0, round(255 * opacity / 100), 1)
        if not user.UpdateLayeredWindow(hwnd, None, None, size, dc, origin, 0, blend, 2):
            user.DestroyWindow(hwnd)
            return False
        canvas._globe_rims.append((hwnd, x, y))
        return True
    finally:
        if old:
            gdi.SelectObject(dc, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def _position_globe_rims(canvas):
    if not getattr(canvas, "_globe_rims", None) or not canvas.winfo_ismapped():
        return
    for hwnd, x, y in canvas._globe_rims:
        ctypes.windll.user32.SetWindowPos(hwnd, -1, canvas.winfo_rootx() + x, canvas.winfo_rooty() + y,
                                          0, 0, 0x0051)  # Show without resizing or activating.


def _set_globe_rim_alpha(canvas, alpha_0_to_1: float):
    if sys.platform != "win32":
        return
    rims = getattr(canvas, "_globe_rims", None)
    if not rims:
        return
    user = ctypes.windll.user32
    blend = (ctypes.c_ubyte * 4)(0, 0, max(1, min(255, round(255 * alpha_0_to_1))), 1)
    for hwnd, _, _ in rims:
        try:
            user.UpdateLayeredWindow(hwnd, None, None, None, None, None, 0, blend, 2)
        except Exception:
            pass


def _clear_globe_rims(canvas):
    rims = getattr(canvas, "_globe_rims", None)
    if not rims:
        return
    for hwnd, _, _ in rims:
        ctypes.windll.user32.DestroyWindow(hwnd)
    rims.clear()


def _create_resource_globe(canvas, rect, settings, sy, members, border_color, available_themes):
    x, y, width, height = rect
    theme = overlay_theme(settings, "bars", available=available_themes)
    selection = border_color if border_color != "#000000" else None
    layered = theme == "Modern" and sys.platform == "win32" and isinstance(getattr(canvas, "_globe_rims", None), list)
    shell, position_masks, glass, progress = resource_globe_art(
        width, height, theme, settings["colors"]["bg"], members, selection,
        keyed=not layered and str(canvas.cget("bg")) == KEY,
    )
    if layered:
        coverage = shell.getchannel("A")
        # Fully covered pixels stay on the canvas. Fall back to the usual
        # half-coverage cutoff if Windows cannot allocate the edge layer.
        cutoff = 255 if _create_globe_rim(canvas, x, y, coverage, settings["overlay_alpha"]["bars"]) else 128
        core = coverage.point(lambda a: 255 if a >= cutoff else 0)
        shell.putalpha(core)
        position_masks = {pos: ImageChops.multiply(mask, core) for pos, mask in position_masks.items()}
    masks = {name: position_masks[pos] for pos, name in members.items()}
    sweeps = {members[pos]: sweep for pos, sweep in progress.items()}
    photo = ImageTk.PhotoImage(shell, master=_tk_master(canvas))
    item = canvas.create_image(x, y, image=photo, anchor="nw")
    glows = {}
    for name in RESOURCE_GLOW_KEYS:
        if name in masks:
            mask = masks[name]
            rim = ImageChops.subtract(mask.filter(ImageFilter.MaxFilter(5)), mask)
            glows[name] = {
                "glow_item": canvas.create_image(x, y, anchor="nw", state="hidden"),
                "glow_mask": ImageChops.multiply(rim, shell.getchannel("A")),
                "glow_key": None, "glow_photo": None,
            }
    labels = {}
    above_label = members.get("top")
    if settings["show_text"]:
        for name in masks:
            mask = masks[name]
            bounds = mask.getbbox()
            if bounds is None:
                continue
            style = settings["bar_styles"][name]
            manual_size = style["size"]
            size = max(1, round(manual_size * sy)) if manual_size else max(5, round(width * .092))
            if name == above_label:
                tx, ty, space = width // 2, shell.getbbox()[1] - 1, max(1, width - 4)
            elif name in sweeps:
                middle = width // 2
                arc_peak = mask.crop((middle, 0, middle + 1, height)).getbbox()
                if arc_peak is None:
                    continue
                _, top, _, bottom = arc_peak
                tx, ty, space = width / 2, (top + bottom) / 2, round(width * .32)
                if not manual_size:
                    size = min(size, bottom - top - 1)
                    if size < 5:
                        continue
            else:
                _, top, _, bottom = bounds
                ty = (top + bottom) / 2
                left, _, right, _ = mask.crop((0, int(ty), width, int(ty) + 1)).getbbox()
                tx, space = (left + right) / 2, max(1, right - left - 3)
            family = canvas.tk.call("font", "actual", (style["font"], -size, "bold"), "-family")
            anchor = "s" if name == above_label else "center"
            item = canvas.create_image(x + tx, y + ty, anchor=anchor, state="hidden")
            labels[name] = (item, family, size, None if manual_size else space)
    return {
        "globe": True, "rect": rect, "photo": photo, "item": item, "shell": shell, "masks": masks,
        "sweeps": sweeps, "glows": glows, "above_label": above_label,
        "labels": labels, "text_shapes": {}, "last_values": {}, "last_state": None, "texture_frame": 0,
        "animated_textures": False, "glow_phase": 0,
        "fill_layers": {name: (box, mask.crop(box), glass.crop(box))
                        for name, mask in masks.items() if (box := mask.getbbox())},
        "fill_cache": {},
        "shape": _globe_shape(shell, x, y) if sys.platform != "win32" else (),
    }


def _update_resource_globe(canvas, info, values, settings):
    height = info["shell"].height
    globe_texture = settings.get("resource_globe_texture")
    state = []
    for name in info["masks"]:
        current, maximum = value = values.get(name, (None, None))
        ratio = _resource_ratio(*value)
        frac = min(1.0, ratio)
        color = settings["colors"][name]
        pulse = (_resource_fill_key(settings, name, current, maximum, frac) != name
                 or _resource_low_glow(settings, name, current, maximum))
        overflow = min(1.0, 2 * (ratio - 1)) if name in OVERFLOW_COLORS and ratio > 1 else 0.0
        overflow_color = _resource_overflow_color(settings, name) if overflow else None
        style = settings["bar_styles"][name]
        material = style.get("fill_texture", "Solid")
        if globe_texture == "Resource Flow":
            material = GLOBE_FLOW_MATERIALS.get(name, "Solid")
        overflow_texture = style.get("globe_overflow_texture", DEFAULT_GLOBE_OVERFLOW_TEXTURE)
        fill_scale = 255 if name in info["sweeps"] else height
        fill, surplus = round(frac * fill_scale), round(overflow * height)
        state.append((name, fill, color, material, surplus, overflow_color, overflow_texture, pulse))
        if name in info["labels"] and value != info["last_values"].get(name):
            item, family, size, room = info["labels"][name]
            label = _resource_label(settings, name, current, maximum, ratio)
            fallback = f"{ratio:.0%}" if maximum and current is not None else "\u2014"
            image = _resource_label_image(family, size, label, "#fff2df", room, fallback)
            _set_resource_label(canvas, info, item, image)
            if sys.platform != "win32" and (room is None or name == info["above_label"]) and (box := canvas.bbox(item)):
                x0, y0, x1, y1 = box
                info["text_shapes"][name] = (x0, y0, x1 - x0, y1 - y0)
            else:
                info["text_shapes"].pop(name, None)
        info["last_values"][name] = value
    if state == info["last_state"]:
        return
    info["last_state"] = state
    info["animated_textures"] = any(
        name in info["fill_layers"] and ((fill and (pulse or material != "Solid"))
                                        or (surplus and overflow_texture in ("Flowing", DEFAULT_GLOBE_OVERFLOW_TEXTURE)))
        for name, fill, _, material, surplus, _, overflow_texture, pulse in state
    )
    _paint_resource_globe(canvas, info, info["texture_frame"], info["glow_phase"])


def _remember_image(cache, key, build, limit=160):
    """Keep a rendered animation frame and return the same image on the next loop."""
    image = cache.pop(key, None)
    if image is None:
        image = build()
        if len(cache) >= limit:
            cache.pop(next(iter(cache)))
    cache[key] = image
    return image


def _globe_fill_layer(info, name, color, material, frame, *, overflow=False, glow_phase=None, top=0):
    _, mask, glass = info["fill_layers"][name]
    width, height = mask.size
    frames = info.setdefault("flow_cache", {})
    if material in GLOBE_FLOW_MATERIALS.values():
        tile_height = min(height, 96)
        tile_width = max(1, round(width * tile_height / height))
        surface = round(top * tile_height / height) if material in (LIFE_GLOBE_TEXTURE, MANA_ENERGY_TEXTURE) else 0
        flow_frame = frame % OVERFLOW_FLOW_FRAMES
        key = ("flow", name, tile_width, tile_height, surface, color, flow_frame, material, mask.size, glow_phase)

        def build():
            liquid = globe_fill_texture(tile_width, tile_height, surface, color, flow_frame, material)
            if glow_phase is not None:
                liquid = liquid.point(_globe_fill_glow_table(glow_phase, textured=True) * 3)
            liquid = liquid.resize(mask.size, Image.Resampling.BILINEAR)
            liquid.putalpha(mask)
            return liquid

        return _remember_image(frames, key, build)
    key = (name, overflow)
    previous, solid = info["fill_cache"].get(key, (None, None))
    if color != previous:
        solid = resource_globe_liquid(mask, glass, color)
        info["fill_cache"][key] = color, solid
    if material == "Solid":
        if glow_phase is not None:
            return solid.point(_globe_fill_glow_table(glow_phase, textured=False))
        return solid

    tile_height = min(height, 40)
    tile_width = max(1, round(width * tile_height / height))
    phase = frame // 2 % OVERFLOW_FLOW_FRAMES
    shade_key = ("shade", name, overflow, color, material, phase, mask.size, glow_phase)

    def build_shaded():
        texture = resource_texture_image(tile_width, tile_height, 0, 0, tile_width, color, phase, orb=material)
        shading = texture.convert("L").point(lambda value: 222 + value * 33 // 255)
        if glow_phase is not None:
            shading = shading.point(_globe_fill_glow_table(glow_phase, textured=True))
        shading = shading.resize(mask.size, Image.Resampling.BILINEAR)
        liquid = ImageChops.multiply(solid.convert("RGB"), shading.convert("RGB"))
        liquid.putalpha(mask)
        return liquid

    return _remember_image(frames, shade_key, build_shaded)


def _paint_resource_globe(canvas, info, frame, glow_phase):
    info["texture_frame"] = frame
    info["glow_phase"] = glow_phase
    image = info["shell"].copy()
    height = image.height
    for name, fill, color, material, surplus, overflow_color, overflow_texture, pulsing in info["last_state"]:
        if not (fill or surplus) or name not in info["fill_layers"]:
            continue
        box, mask, _ = info["fill_layers"][name]
        x, y = box[:2]
        layers = ((fill, color, material, False), (surplus, overflow_color, overflow_texture, True))
        for level, tint, texture, overflow in layers:
            if not level:
                continue
            width, depth = mask.size
            top = depth - round(depth * level / height)
            if overflow and texture != "Solid":
                if top < depth:
                    tile_height = min(depth, 96)
                    tile_width = max(1, round(width * tile_height / depth))
                    flow_frame = 0 if texture == "Still Flow" else frame % OVERFLOW_FLOW_FRAMES
                    surface = round(top * tile_height / depth)
                    surging = texture == DEFAULT_GLOBE_OVERFLOW_TEXTURE
                    overflow_key = (
                        "overflow", name, tile_width, tile_height, surface, tint,
                        flow_frame, surging, mask.size,
                    )

                    def build_overflow(tile_width=tile_width, tile_height=tile_height, surface=surface,
                                       tint=tint, flow_frame=flow_frame, surging=surging, mask=mask):
                        liquid = globe_overflow_liquid(
                            tile_width, tile_height, surface, tint, flow_frame, name, surging=surging,
                        )
                        liquid = liquid.resize(mask.size, Image.Resampling.BILINEAR)
                        liquid.putalpha(ImageChops.multiply(mask, liquid.getchannel("A")))
                        return liquid

                    liquid = _remember_image(info.setdefault("flow_cache", {}), overflow_key, build_overflow)
                    image.alpha_composite(liquid, (x, y))
                continue
            phase = glow_phase if pulsing and not overflow else None
            sweep = None if overflow else info["sweeps"].get(name)
            liquid = _globe_fill_layer(info, name, tint, texture, frame, overflow=overflow, glow_phase=phase,
                                       top=0 if sweep else top)
            if sweep:
                if level < 255:
                    liquid = liquid.copy()
                    coverage = sweep.crop(box).point(lambda value: 255 if value <= level else 0)
                    liquid.putalpha(ImageChops.multiply(mask, coverage))
                image.alpha_composite(liquid, (x, y))
                continue
            if top < depth:
                image.alpha_composite(liquid.crop((0, top, width, depth)), (x, y + top))
    info["photo"].paste(image)
    if hasattr(canvas, "invalidate_photo"):
        canvas.invalidate_photo(info["photo"])


@lru_cache(maxsize=168)
def _globe_fill_glow_table(frame, *, textured):
    pulse = resource_globe_pulse(frame)
    strength = .72 + .28 * pulse
    if textured:
        # Raise the light ridges as the rim peaks while preserving the resource hue.
        return tuple(round(value * strength + (255 - value) * pulse * max(0, (value - 165) / 90) * .72)
                     for value in range(256))
    channel = tuple(round(value * strength) for value in range(256))
    return channel * 3 + tuple(range(256))


def _update_resource_bar(canvas, name, info, values, settings):
    if info.get("globe"):
        _update_resource_globe(canvas, info, values, settings)
        return
    current, maximum = values.get(name, (None, None))
    ratio = _resource_ratio(current, maximum)
    frac = min(1.0, ratio)
    fill_x, fill_y, fill_w, fill_h = info["fill_rect"]
    filled = int(fill_w * frac)
    overflow_width = 0
    if name in OVERFLOW_COLORS and ratio > 1:
        # A single fill maps the first 50% above maximum to the bar's width.
        overflow_width = fill_w * min(maximum, 2 * (current - maximum)) // maximum
    base_color = settings["colors"][_resource_fill_key(settings, name, current, maximum, frac)]
    overflow_color = _resource_overflow_color(settings, name) if overflow_width else ""
    state = (filled, base_color, overflow_width, overflow_color)
    if state != info["last_state"]:
        info["last_state"] = state
        if filled > 0:
            points = _bar_points(fill_x, fill_y, filled, fill_h, info["radius"])
            canvas.coords(info["fill_id"], *points)
            canvas.itemconfigure(info["fill_id"], fill=base_color, state="normal")
        else:
            canvas.itemconfigure(info["fill_id"], state="hidden")
        if (texture := info.get("fill_texture")) is not None:
            texture["fill"] = (0, filled, base_color) if filled and overflow_width < fill_w else None
        overflow_offset = 0 if name == "mana" else fill_w - overflow_width
        if (overflow_id := info.get("overflow_id")) is not None:
            if overflow_width > 0:
                points = _bar_points(fill_x + overflow_offset, fill_y, overflow_width, fill_h, info["radius"])
                canvas.coords(overflow_id, *points)
                canvas.itemconfigure(overflow_id, fill=overflow_color, state="normal")
            else:
                canvas.itemconfigure(overflow_id, state="hidden")
        if (texture := info.get("overflow_texture")) is not None:
            texture["fill"] = (overflow_offset, overflow_width, overflow_color) if overflow_width else None
    if info["text_id"] is not None:
        label = _resource_label(settings, name, current, maximum, ratio)
        if label != info["last_label"]:
            info["last_label"] = label
            family, size, color, room = info["label_style"]
            image = _resource_label_image(family, size, label, color, room)
            _set_resource_label(canvas, info, info["text_id"], image)
    info["last_value"] = current, maximum


def _animate_resource_glows(canvas, bars, values, settings, phase):
    active = False
    glows = {name: bars[name] for name in RESOURCE_GLOW_KEYS if name in bars and not bars[name].get("globe")}
    for view in bars.values():
        glows.update(view.get("glows", ()))
    for name, info in glows.items():
        if info.get("glow_item") is None:
            continue
        setting = RESOURCE_GLOW_KEYS[name]
        current, maximum = values.get(name, (None, None))
        low = _resource_low_glow(settings, name, current, maximum)
        key = (settings["colors"][setting], phase) if low else None
        active |= key is not None
        previous = info["glow_key"]
        if key == previous:
            continue
        info["glow_key"] = key
        if key is None:
            canvas.itemconfigure(info["glow_item"], state="hidden")
            continue
        color = ImageColor.getrgb(key[0])
        if "glow_mask" in info:
            image = resource_globe_glow_image(info["glow_mask"], color, phase)
        else:
            _, _, width, height = info["rect"]
            image = resource_glow_image(width, height, info["glow_radius"], color, phase, framed=bool(info["skin"]))
        if info["glow_photo"] is None:
            info["glow_photo"] = ImageTk.PhotoImage(image, master=canvas)
            canvas.itemconfigure(info["glow_item"], image=info["glow_photo"])
        else:
            info["glow_photo"].paste(image)
            if hasattr(canvas, "invalidate_photo"):
                canvas.invalidate_photo(info["glow_photo"])
        if previous is None:
            canvas.itemconfigure(info["glow_item"], state="normal")
    return active


def _animate_bar_texture(canvas, info, texture, frame, *, resource=None):
    if texture is None:
        return False
    fill = texture["fill"]
    animated = fill is not None and texture["animated"]
    key = (fill, frame if animated else None) if fill is not None else None
    previous = texture["key"]
    if key != previous:
        texture["key"] = key
        if key is None:
            canvas.itemconfigure(texture["item"], state="hidden")
            return False
        width, height = info["fill_rect"][2:]
        image = resource_texture_image(width, height, info["radius"], *fill, frame=key[1],
                                       orb=texture["orb"], resource=resource)
        photo = texture["photo"]
        if photo is None:
            texture["photo"] = ImageTk.PhotoImage(image, master=canvas)
            canvas.itemconfigure(texture["item"], image=texture["photo"])
        else:
            photo.paste(image)
            if hasattr(canvas, "invalidate_photo"):
                canvas.invalidate_photo(photo)
        if previous is None:
            canvas.itemconfigure(texture["item"], state="normal")
    return animated


def _animate_resource_textures(canvas, bars, now, *, glow_phase=None):
    active = False
    tick = int(now * (EFFECT_GLOW_FPS / 2))
    frame = tick % OVERFLOW_FLOW_FRAMES
    glow_phase = effect_glow_frame(now) if glow_phase is None else glow_phase
    for name, info in bars.items():
        if info.get("globe"):
            if info["animated_textures"]:
                active = True
                globe_frame = tick % GLOBE_FLOW_FRAMES
                if (info["texture_frame"], info["glow_phase"]) != (globe_frame, glow_phase):
                    _paint_resource_globe(canvas, info, globe_frame, glow_phase)
            continue
        active |= _animate_bar_texture(canvas, info, info.get("fill_texture"), frame)
        flow_frame = -frame % OVERFLOW_FLOW_FRAMES if name == "mana" else frame
        active |= _animate_bar_texture(canvas, info, info.get("overflow_texture"), flow_frame, resource=name)
    return active


class _EffectSlotView(NamedTuple):
    artwork: str | bytes = ""
    swipe: int = 0
    timer: str = ""
    percent: str = ""
    glow: str = ""
    glow_style: str = DEFAULT_GLOW_STYLE
    name: str = ""
    automatic: bool = False
    dim: bool = False
    fast_glow: bool = False
    progress: float = 1.0


def _format_skill_cooldown(remaining, settings):
    if not settings["show_cd_text"]:
        return ""
    if remaining >= 60:
        return f"{math.ceil(remaining / 60)}m"
    if settings["cd_whole_seconds"]:
        return str(max(1, int(remaining)))
    if remaining >= 10:
        return str(math.ceil(remaining))
    return f"{max(0.1, remaining):.1f}"


def _glory_state_parts(state):
    """Unpack a Glory slot state into (dimmed, percent), accepting legacy bool values."""
    if isinstance(state, tuple):
        return state
    if isinstance(state, bool):
        return state, None
    return None, None


def _overlay_layer_plan(settings):
    """Use one surface for each run of equally opaque, visible modules."""
    alpha = settings.get("overlay_alpha", {})
    visible = (module for module in OVERLAY_ALPHA_MODULES if alpha.get(module, 100) > 0)
    return tuple((opacity, tuple(modules)) for opacity, modules in groupby(
        visible, key=lambda module: alpha.get(module, 100)
    )) or ((100, ()),)


def _hideout_button_image(size, *, hover=False):
    path = resolve_asset(_HIDEOUT_BUTTON_ART, APP_DIR, DATA_DIR)
    if not path or size <= 0:
        return None
    try:
        with open_asset_image(path) as source:
            image = source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    except OSError:
        return None
    if hover:
        pixels = image.load()
        for y in range(size):
            for x in range(size):
                red, green, blue, alpha = pixels[x, y]
                if alpha:
                    pixels[x, y] = (
                        min(255, int(red * 1.18)),
                        min(255, int(green * 1.18)),
                        min(255, int(blue * 1.18)),
                        alpha,
                    )
    key = ImageColor.getrgb(KEY)
    flat = Image.new("RGB", (size, size), key)
    src = image.load()
    out = flat.load()
    for y in range(size):
        for x in range(size):
            red, green, blue, alpha = src[x, y]
            if not alpha:
                continue
            blend = alpha / 255
            color = (
                int(red * blend + key[0] * (1 - blend)),
                int(green * blend + key[1] * (1 - blend)),
                int(blue * blend + key[2] * (1 - blend)),
            )
            if color == key:
                color = (min(255, key[0] + 1), key[1], key[2])
            out[x, y] = color
    return flat


class OverlayRenderer:
    """Draw and update the live overlay and shared HUD elements."""

    def _glory_dimmed(self, slot_id):
        glory = getattr(self, "_skill_glory", None)
        if not glory:
            return False
        return _glory_state_parts(glory.get(slot_id))[0] is True

    def _fuel_icon_enabled(self, slot):
        if not slot_tracks_fuel(slot):
            return False
        return fuel_counter_config(self.settings, slot.get("name", ""))["mode"] in ("Icon", "Both")

    def _fuel_percent(self, slot):
        if not slot_tracks_fuel(slot):
            return None
        glory = getattr(self, "_skill_glory", None)
        if not glory:
            return None
        return _glory_state_parts(glory.get(slot["id"]))[1]

    def _glory_percent(self, slot):
        if slot_tracks_glory(slot):
            glory = getattr(self, "_skill_glory", None)
            if not glory:
                return None
            return _glory_state_parts(glory.get(slot["id"]))[1]
        if self._fuel_icon_enabled(slot):
            return self._fuel_percent(slot)
        return None

    def _sample_glory_percent(self, slot):
        if not (slot_tracks_glory(slot) or self._fuel_icon_enabled(slot)):
            return None
        if self._early_glow_enabled(slot) and slot["id"] == self._sample_glow_slot():
            return 100
        return 65

    def _sample_ammo_count(self, slot):
        name = slot.get("name", "")
        profile = skill_profile(name)
        if profile.is_ammo:
            key = _skill_name_key(name)
            if key == "hailstorm rounds":
                return "40"
            if key in ("armour piercing rounds", "crossbow shot", "galvanic rounds",
                       "ice shards", "rapid shot", "stormblast bolts"):
                return "12"
            return "1"
        if profile.max_uses > 1:
            return str(profile.max_uses)
        return None

    def _slot_active_icon_path(self, slot):
        stages = getattr(self, "_skill_stages", None)
        if stages and slot["id"] in stages:
            _, icon_key = stages[slot["id"]]
            path = self.skill_catalog.icons.get(icon_key)
            if path:
                return path
        return self.skill_catalog.icon_path(slot.get("name", ""), slot.get("icon", ""))

    def _slot_counter_layout(self, rect, slot):
        x, y, w, h = rect
        cfg = self.settings["skills"]
        pos = slot_counter_position(slot, cfg)
        if pos == "Hidden":
            return None
        scale = h / max(1, cfg["slot_size"])
        dx = float(cfg.get("counter_x", 0) or 0) * scale
        dy = float(cfg.get("counter_y", 0) or 0) * scale
        pad = max(1, round(h * 0.04))
        if pos == "Center":
            return (pos, x + (w - 1) / 2.0 + dx, y + (h - 1) / 2.0 + dy, "center", max(11, round(h * 0.44)))
        anchors = {
            "Top-Left": (x + pad + dx, y + pad + dy, "nw"),
            "Top-Right": (x + w - pad + dx, y + pad + dy, "ne"),
            "Bottom-Left": (x + pad + dx, y + h - pad + dy, "sw"),
            "Bottom-Right": (x + w - pad + dx, y + h - pad + dy, "se"),
        }
        cx, cy, anchor = anchors.get(pos, anchors["Top-Left"])
        return (pos, cx, cy, anchor, max(7, round(h * 0.27)))

    def _slot_cd_view(self, slot, now):
        total = float(slot.get("cooldown", 0.0) or 0.0) * getattr(self, "_skill_cooldown_multiplier", 1.0)
        gauge_skill = slot_tracks_glory(slot) or self._fuel_icon_enabled(slot)
        if total <= 0 and not (gauge_skill or slot.get("dynamic_cd", False)):
            stage_cds = slot.get("stage_cooldowns")
            if not (isinstance(stage_cds, dict) and any(float(v or 0) > 0 for v in stage_cds.values())):
                return None
        if gauge_skill:
            percent = self._glory_percent(slot)
            text = (f"{percent}%" if percent is not None and self.settings["skills"].get("show_cd_text", True)
                    else "")
            glow = sustained_ready_frame(now) if percent == 100 and self._early_glow_enabled(slot) else 0
            return (0, text, glow) if glow or text else None
        state = self._skill_cooldown_states.get(slot["id"])
        glow = 0
        if state is not None:
            # Compare at the deadline to avoid rounding the glow's start past this frame.
            if now < state.glow_until <= now + CD_GLOW_SECONDS and self._early_glow_enabled(slot):
                elapsed = max(0.0, now - (state.glow_until - CD_GLOW_SECONDS))
                glow = min(CD_GLOW_FRAMES, 1 + int(elapsed / CD_GLOW_FRAME_SECONDS))
        if state is None:
            return None

        rem = state.timer_end - now
        step = state.swipe_step_at(now)
        if state.swipe_duration <= 0:
            if slot.get("dynamic_cd", False):
                rem = state.dynamic_timer.remaining_at(now) if state.dynamic_timer is not None else 0.0
            elif total > 1.0:
                rem -= 0.1
        text = _format_skill_cooldown(rem, self.settings["skills"]) if rem > 0 else ""
        return (step, text, glow) if step or text or glow else None

    def _cd_anim_sig(self):
        """Changes whenever a cooldown swipe, timer or glow changes."""
        if not self._skill_cooldown_states and not getattr(self, "_skill_glory", None):
            return ()
        now = time.monotonic()
        return tuple((slot["id"], *view) for slot in self.settings["skills"]["slots"]
                     if slot.get("enabled", True)
                     and (view := self._slot_cd_view(slot, now)) is not None)

    def _sample_glow_frame(self, now):
        elapsed = (now - self._sample_glow_start) % (CD_GLOW_SECONDS + 0.65)
        return min(CD_GLOW_FRAMES, 1 + int(elapsed / CD_GLOW_FRAME_SECONDS)) if elapsed < CD_GLOW_SECONDS else 0

    def _skill_glow_style(self, slot):
        enabled = slot.get("show_early_glow", self.settings["skills"].get("show_early_glow", False))
        return configured_glow_style(slot, enabled)

    def _early_glow_enabled(self, slot):
        return self._skill_glow_style(slot) != "Off"

    def _sample_glow_slot(self):
        slots = self.settings["skills"]["slots"]
        selected = getattr(self, "_sample_glow_slot_id", None)
        if any(slot["id"] == selected and slot.get("enabled", True)
               and self._early_glow_enabled(slot) for slot in slots):
            return selected
        eligible = [slot["id"] for slot in slots
                    if slot.get("enabled", True) and self._early_glow_enabled(slot)
                    and (slot.get("cooldown", 0) > 0 or slot_tracks_glory(slot) or self._fuel_icon_enabled(slot))]
        return "slot_f" if "slot_f" in eligible else next(iter(eligible), None)

    def _sample_cooldown(self, slot, now):
        gauge_skill = slot_tracks_glory(slot) or self._fuel_icon_enabled(slot)
        show_text = self.settings["skills"].get("show_cd_text", True)
        if self._early_glow_enabled(slot) and slot["id"] == self._sample_glow_slot():
            if gauge_skill:
                text = "100%" if show_text else ""
                return 0, text, sustained_ready_frame(now)
            frame = self._sample_glow_frame(now)
            return (0, "", frame) if frame else None
        if gauge_skill:
            return (0, "65%", 0) if show_text else None
        if not slot.get("cooldown", 0.0):
            return None
        sample = {"slot_e": (59, 3.2), "slot_rmb": (36, 1.8)}.get(slot["id"])
        if sample:
            step, rem = sample
            return step, _format_skill_cooldown(rem, self.settings["skills"]), 0
        return None

    def _cd_text_style(self, h):
        cfg = self.settings["skills"]
        scale = h / cfg["slot_size"]
        px = max(6, round(cfg["cd_text_size"] * scale)) if cfg["cd_text_size"] else max(9, int(h * 0.42))
        font, dy = self._cooldown_font(px)
        return font, cfg["cd_text_x"] * scale, cfg["cd_text_y"] * scale - dy

    def _cd_compact_font(self, h):
        cfg = self.settings["skills"]
        scale = h / cfg["slot_size"]
        px = max(6, round(cfg["cd_text_size"] * scale)) if cfg["cd_text_size"] else max(9, int(h * 0.42))
        compact_px = max(6, round(px * 0.72))
        return self._cooldown_font(compact_px)[0]

    def _cooldown_font(self, px):
        hit = _lru_get(self._cd_font_cache, px)
        if hit is None:
            root = _tk_master(getattr(self, "root", None))
            font = tkfont.Font(root=root, family="Segoe UI", size=-px, weight="bold")
            metrics = font.metrics()
            # Offset the line box so the ink of the digits is centered.
            dy = metrics["ascent"] - 0.35 * px - metrics["linespace"] / 2
            hit = (font, dy)
            _lru_put(self._cd_font_cache, px, hit, _CD_FONT_CACHE_MAX)
        return hit

    def _get_cd_swipe(self, w, h, step):
        """Semi-transparent dark wedge (WoW-style), sweeping clockwise from 12 o'clock."""
        if ImageTk is None:
            return None
        key = (w, h, step)
        img = _lru_get(self._swipe_cache, key)
        if img is not None:
            return img
        mask = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(mask)
        if step >= CD_SWIPE_STEPS:
            d.rectangle([0, 0, w, h], fill=CD_SWIPE_ALPHA)
        else:
            cx, cy, r = w / 2.0, h / 2.0, max(w, h)
            start = -90 + 360.0 * (1.0 - step / CD_SWIPE_STEPS)
            d.pieslice([cx - r, cy - r, cx + r, cy + r], start, 270, fill=CD_SWIPE_ALPHA)
        rgba = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        rgba.putalpha(mask)
        img = ImageTk.PhotoImage(rgba, master=_tk_master(getattr(self, "root", None)))
        return _lru_put(self._swipe_cache, key, img, _SWIPE_CACHE_MAX)

    def _get_hud_glow(self, w, h, frame, base, style):
        key = (w, h, frame, base, style)
        cached = _lru_get(self._glow_cache, key)
        if cached is not None:
            return cached

        color = tuple(value // 257 for value in self.root.winfo_rgb(base))
        rgba = ready_glow_image(w, h, color, frame, CD_GLOW_FRAMES, style)
        photo = ImageTk.PhotoImage(rgba, master=_tk_master(getattr(self, "root", None)))
        return _lru_put(self._glow_cache, key, photo, _GLOW_CACHE_MAX)

    def _get_hud_icon(self, path, size, *, dim=False):
        if ImageTk is None or not path:
            return None
        key = (path, size, dim)
        cached = _lru_get(self._icon_cache, key)
        if cached is not None:
            return cached
        try:
            with open_asset_image(path) as source:
                img = source.convert("RGBA")
            if dim:
                img.putalpha(img.getchannel("A").point(lambda opacity: opacity // 2))
            img = img.resize((size, size), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img, master=_tk_master(getattr(self, "root", None)))
            return _lru_put(self._icon_cache, key, photo, _ICON_CACHE_MAX)
        except (OSError, ValueError, tk.TclError):
            return None

    def _skill_key_text_layout(self, rect):
        x, y, w, h = rect
        cfg = self.settings["skills"]
        scale = h / max(1, cfg["slot_size"])
        size = int(cfg.get("key_text_size", 0) or 0)
        px = max(6, round(size * scale)) if size else max(7, round(h * 0.23))
        dx = float(cfg.get("key_text_x", 0) or 0) * scale
        dy = float(cfg.get("key_text_y", 0) or 0) * scale
        pad_x = max(3, round(w * 0.08))
        pad_y = max(2, round(h * 0.06))
        anchor_name = cfg.get("key_text_anchor", "Bottom")
        positions = {
            "Bottom": (x + w / 2, y + h - max(5, round(h * 0.14)), "center"),
            "Top": (x + w / 2, y + max(5, round(h * 0.14)), "center"),
            "Top-left": (x + pad_x, y + pad_y, "nw"),
            "Top-right": (x + w - pad_x, y + pad_y, "ne"),
            "Bottom-left": (x + pad_x, y + h - pad_y, "sw"),
            "Bottom-right": (x + w - pad_x, y + h - pad_y, "se"),
            "Center": (x + w / 2, y + h / 2, "center"),
        }
        bx, by, anchor = positions.get(anchor_name, positions["Bottom"])
        return ("Segoe UI", -px, "bold"), bx + dx, by + dy, anchor

    def _create_skill_slot(self, canvas, slot, rect):
        x, y, w, h = rect
        theme = overlay_theme(self.settings, "skills")
        recess = slot_recess(_overlay_skin_theme(rect, theme))
        canvas.create_rectangle(x, y, x + w - 1, y + h - 1, fill=recess or "#24191c", outline="")
        name = slot.get("name", "")
        path = self.skill_catalog.icon_path(name, slot.get("icon", ""))
        icon = self._get_hud_icon(path, min(w, h))
        dim_icon = self._get_hud_icon(path, min(w, h), dim=True) if icon else None
        icon_id = seal = None
        if icon:
            icon_id = canvas.create_image(x, y, anchor="nw", image=icon)
        else:
            seal = _overlay_skin(canvas, rect, theme, "seal")
        if not (icon or seal):
            cx, cy = x + (w - 1) / 2, y + h * 0.42
            radius = h * 0.29
            canvas.create_polygon(cx, cy - radius, cx + radius, cy, cx, cy + radius, cx - radius, cy,
                                  fill="#3a242a", outline="#68413c")
            canvas.create_line(cx - radius * 0.52, cy - radius * 0.16, cx, cy + radius * 0.6,
                               cx + radius * 0.52, cy - radius * 0.16, fill="#ba7267")

        cd_id = canvas.create_image(x, y, anchor="nw", state="hidden")
        skin = _overlay_skin(canvas, rect, theme, "skill")
        outline = "#000000" if theme == "Modern" else ("" if skin else "#785348")
        outline_id = canvas.create_rectangle(x, y, x + w - 1, y + h - 1, outline=outline, width=1)
        glory_w = max(1, round(min(w, h) * 0.06))
        glory_inset = 1 + glory_w // 2
        glory_bg_id = canvas.create_line(x, y, x, y, fill="#1a1408", width=glory_w + 2,
                                         capstyle="butt", joinstyle="miter", state="hidden")
        glory_id = canvas.create_line(x, y, x, y, fill="#f2d872", width=glory_w,
                                      capstyle="butt", joinstyle="miter", state="hidden")
        glow_id = canvas.create_image(x, y, anchor="nw", state="hidden")
        if theme == "Modern":
            canvas.tag_raise(outline_id, glow_id)
        key_id = key_shadow = None
        if self.settings["skills"].get("show_key_text", True) and slot.get("key"):
            key_font, tx, ty, key_anchor = self._skill_key_text_layout(rect)
            key_shadow = canvas.create_text(tx + 1, ty + 1, text=slot["key"], fill="#000000",
                                            font=key_font, anchor=key_anchor, tags="skill_key_text")
            key_id = canvas.create_text(tx, ty, text=slot["key"], fill="#f4e7d8",
                                        font=key_font, anchor=key_anchor, tags="skill_key_text")

        font, dx, dy = self._cd_text_style(h)
        compact_font = self._cd_compact_font(h)
        tx, ty = x + (w - 1) / 2 + dx, y + (h - 1) / 2 + dy
        shadow = canvas.create_text(tx + 1, ty + 1, fill="#000000", font=font, state="hidden",
                                    tags="cooldown_text")
        text = canvas.create_text(tx, ty, fill="#ffffff", font=font, state="hidden", tags="cooldown_text")
        offset = max(1, round(h * 0.04))
        count_id = canvas.create_image(x + offset, y + offset, anchor="nw", state="hidden")
        count_text_shadow = canvas.create_text(x + offset + 1, y + offset + 1, fill="#000000", state="hidden",
                                               tags="cooldown_text")
        count_text = canvas.create_text(x + offset, y + offset, fill="#ffffff", state="hidden",
                                        tags="cooldown_text")
        ex_font = ("Segoe UI", -max(9, round(h * 0.34)), "bold")
        ex_x, ex_y = x + (w - 1) / 2, y - max(2, round(h * 0.06))
        exerted_shadow = canvas.create_text(ex_x + 1, ex_y + 1, fill="#08070a", font=ex_font, anchor="s",
                                            state="hidden", tags="exerted_number")
        exerted_text = canvas.create_text(ex_x, ex_y, fill="#fff3d6", font=ex_font, anchor="s",
                                          state="hidden", tags="exerted_number")
        return {"cd_id": cd_id, "swipe_photo": None, "outline_id": outline_id, "glow_id": glow_id, "glow_photo": None,
                "rect": rect, "glory_inset": glory_inset, "glory_bg_id": glory_bg_id, "glory_id": glory_id,
                "last_glory": None,
                "key_id": key_id, "key_shadow": key_shadow, "shadow": shadow, "text": text,
                "font": font, "compact_font": compact_font, "w": w, "h": h, "last_view": None,
                "count": count_id, "count_photo": None, "last_count": None,
                "count_text_shadow": count_text_shadow, "count_text": count_text, "last_count_layout": None,
                "exerted_shadow": exerted_shadow, "exerted_text": exerted_text, "last_exerted": None,
                "icon_id": icon_id, "icon": icon, "dim_icon": dim_icon, "active_icon_path": path,
                "skin": skin, "seal": seal, "theme": theme}

    def _update_skill_slot(self, canvas, info, view, count=None, dimmed=False, *,
                           glow_style=DEFAULT_GLOW_STYLE, exerted=None, glory_percent=None,
                           active_icon_path=None, counter_layout=None):
        if active_icon_path and active_icon_path != info.get("active_icon_path") and info.get("icon_id") is not None:
            new_icon = self._get_hud_icon(active_icon_path, min(info["w"], info["h"]))
            if new_icon is not None:
                info["icon"] = new_icon
                info["dim_icon"] = self._get_hud_icon(active_icon_path, min(info["w"], info["h"]), dim=True)
                info["active_icon_path"] = active_icon_path
                canvas.itemconfigure(info["icon_id"], image=info["dim_icon"] if dimmed and info["dim_icon"] else new_icon)
        if "glory_id" in info and glory_percent != info.get("last_glory"):
            info["last_glory"] = glory_percent
            points = _glory_bar_points(info["rect"], info["glory_inset"], glory_percent) if glory_percent else ()
            for item in (info["glory_bg_id"], info["glory_id"]):
                if points:
                    canvas.coords(item, *points)
                    canvas.itemconfigure(item, state="normal")
                else:
                    canvas.itemconfigure(item, state="hidden")
        if "exerted_text" in info and exerted != info.get("last_exerted"):
            info["last_exerted"] = exerted
            label = str(exerted) if exerted else ""
            ex_state = "normal" if label else "hidden"
            canvas.itemconfigure(info["exerted_shadow"], text=label, state=ex_state)
            canvas.itemconfigure(info["exerted_text"], text=label, state=ex_state)
        step, text, glow = view or (0, "", 0)
        # When counter sits in the Center, automatically yield to an active Center cooldown timer.
        effective_count = count
        if counter_layout is None:
            effective_count = None
        elif counter_layout[0] == "Center" and text:
            effective_count = None
        count_key = (effective_count, counter_layout)
        if count_key != info["last_count"]:
            photo = None
            text_val = ""
            if effective_count is not None and counter_layout is not None:
                _pos, cx, cy, anchor, target_h = counter_layout
                if isinstance(effective_count, str):
                    text_val = effective_count
                    cfont = ("Segoe UI", -max(8, target_h), "bold")
                    canvas.coords(info["count_text_shadow"], cx + 1, cy + 1)
                    canvas.coords(info["count_text"], cx, cy)
                    canvas.itemconfigure(info["count_text_shadow"], text=text_val, font=cfont, anchor=anchor, state="normal")
                    canvas.itemconfigure(info["count_text"], text=text_val, font=cfont, anchor=anchor, state="normal")
                elif ImageTk is not None:
                    w, h, pixels = effective_count
                    height = max(7, target_h)
                    alpha = Image.frombytes("L", (w, h), pixels).resize(
                        (max(1, round(w * height / h)), height), Image.Resampling.BILINEAR)
                    alpha = ImageOps.expand(alpha, border=1)
                    badge = Image.new("RGBA", alpha.size, "black")
                    badge.putalpha(alpha.filter(ImageFilter.MaxFilter(3)))
                    white = Image.new("RGBA", alpha.size, "white")
                    white.putalpha(alpha)
                    badge.alpha_composite(white)
                    photo = ImageTk.PhotoImage(badge, master=canvas)
                    canvas.coords(info["count"], cx, cy)
                    canvas.itemconfigure(info["count"], anchor=anchor)
            if not text_val and "count_text" in info:
                canvas.itemconfigure(info["count_text_shadow"], state="hidden")
                canvas.itemconfigure(info["count_text"], state="hidden")
            canvas.itemconfigure(info["count"], image=photo or "", state="normal" if photo else "hidden")
            info["count_photo"], info["last_count"] = photo, count_key
        previous = info["last_view"]
        if (view, dimmed, glow_style) == previous:
            return
        if info["dim_icon"] is not None and (previous is None or previous[1] != dimmed):
            canvas.itemconfigure(info["icon_id"], image=info["dim_icon"] if dimmed else info["icon"])
        old_step, old_text, old_glow = (previous[0] or (0, "", 0)) if previous else (None, None, None)
        if step != old_step:
            swipe = self._get_cd_swipe(info["w"], info["h"], step) if step else None
            info["swipe_photo"] = swipe
            if swipe:
                canvas.itemconfigure(info["cd_id"], image=swipe, state="normal")
            else:
                canvas.itemconfigure(info["cd_id"], state="hidden")
        if text != old_text:
            style = {}
            if "compact_font" in info:
                style["font"] = info["compact_font"] if len(text) >= 4 else info["font"]
            for item in (info["shadow"], info["text"]):
                canvas.itemconfigure(item, text=text, state="normal" if text else "hidden", **style)
        if glow != old_glow or (glow and previous[2] != glow_style):
            photo = None
            if glow:
                photo = self._get_hud_glow(info["w"], info["h"], glow, self.settings["colors"]["early_glow"], glow_style)
            canvas.itemconfigure(info["glow_id"], image=photo or "", state="normal" if photo else "hidden")
            info["glow_photo"] = photo
        if previous is None or bool(step) != bool(old_step):
            if not info.get("skin") and info.get("theme") != "Modern":
                canvas.itemconfigure(info["outline_id"], outline="#bc7062" if step else "#785348")
            if info["key_id"] is not None:
                canvas.itemconfigure(info["key_id"], fill="#b8a29b" if step else "#f4e7d8")
        info["last_view"] = (view, dimmed, glow_style)

    def _effect_views(self, *, sample=False, include_examples=True):
        views = []
        in_combat_area = (
            getattr(self, "_in_safe_area", None) is not True
            and not getattr(self, "_skill_bar_gray", False)
        )
        for group, kind in effect_bars(self.settings):
            cfg = self.settings[group]
            if not cfg["enabled"]:
                continue
            rules = cfg["rules"]
            active = list(
                self._sample_effects(kind, rules, include_examples=include_examples and group == kind)
                if sample else self._effect_trackers[kind].current()
            )
            if group == kind:
                assigned = {name for custom, _ in effect_bars(self.settings, kind)
                            if custom != kind and self.settings[custom]["enabled"]
                            for name, rule in self.settings[custom]["rules"].items()
                            if rule.get("display") in (*DEBUFF_SLOTS, "auto") or
                            (rule.get("display") != "hidden" and (
                                rule.get("glow_enabled") or rule.get("show_when_missing")
                                or rule.get("expire_seconds") or rule.get("threshold_op")
                                or rule.get("weapon_set_dependency")
                            ))}
                active = [view for view in active if view.name not in assigned or view.name in rules]

            missing_names = set()
            if kind == "buffs" and (sample or in_combat_area):
                present = {view.name for view in active}
                icons = getattr(self, "_effect_catalog_icons", {}).get("buffs", {})
                for name, rule in rules.items():
                    if rule.get("show_when_missing") and rule.get("display") != "hidden":
                        if sample and name in present:
                            missing_names.add(name)
                        elif not sample and name not in present and name in icons:
                            missing_names.add(name)
                            active.append(TrackedDebuff(
                                name=name, icon_path=icons[name], source_slot=99,
                                duration_text="", remaining_seconds=None, swipe_fraction=0.0,
                                magnitude_percent=None, timer_visible=False,
                            ))

            show_unconfigured = group == kind and cfg["show_unconfigured"]
            for slot, view in place_debuffs(active, rules, show_unconfigured, cfg["slot_count"]):
                rule = rules.get(view.name, {})
                is_missing = view.name in missing_names
                is_expiring = (not is_missing) and effect_is_expiring(view, rule)
                base_style = configured_glow_style(rule, rule.get("glow_enabled"))
                threshold_ok = sample or effect_matches_threshold(view, rule)
                if is_missing:
                    style = DEFAULT_GLOW_STYLE if base_style == "Off" else base_style
                    glow = rule.get("glow", DEFAULT_MISSING_GLOW)
                elif is_expiring:
                    style = DEFAULT_GLOW_STYLE if base_style == "Off" else base_style
                    glow = rule.get("glow", DEFAULT_EXPIRING_GLOW)
                elif base_style != "Off" and threshold_ok:
                    style = base_style
                    glow = rule.get("glow", EFFECT_GLOW_COLORS[kind])
                else:
                    style = "Off"
                    glow = ""
                views.append((EFFECT_SLOT_KEYS[group][slot], _EffectSlotView(
                    artwork=view.icon_path or view.icon_rgb,
                    swipe=0 if is_missing else (math.ceil(view.swipe_fraction * CD_SWIPE_STEPS) if cfg["show_swipe"] else 0),
                    timer="" if is_missing else (view.duration_text if cfg["show_cd_text"] else ""),
                    percent="" if is_missing else view.magnitude_text,
                    glow=glow, glow_style=style,
                    name=view.name,
                    automatic=rule.get("display") != slot,
                    dim=is_missing,
                    fast_glow=is_expiring,
                    progress=0.0 if is_missing else (view.swipe_fraction if view.timer_visible else 1.0),
                )))
        return tuple(views)

    def _sample_effects(self, group, rules, *, include_examples):
        names = [name for name, rule in rules.items()
                 if rule.get("display") in (*DEBUFF_SLOTS, "auto") or rule.get("glow_enabled")
                 or rule.get("show_when_missing") or rule.get("expire_seconds") or rule.get("threshold_op")
                 or rule.get("weapon_set_dependency")]
        if group == "buffs":
            examples = {"Freezing Mark": (10, None, None), "Scavenged Plating": (8, None, 2), "Guard": (4, None, 242)}
        else:
            examples = {"Burning": (None, None, None), "Shocked": (None, 20, None), "Ignited": (4, None, None)}
        if include_examples:
            names.extend(examples)
        icons = self._effect_catalog_icons[group]
        for slot, name in enumerate(dict.fromkeys(names)):
            if name in icons:
                seconds, percent, count = examples.get(name, (None, None, None))
                yield TrackedDebuff(
                    name=name, icon_path=icons[name], source_slot=slot,
                    duration_text=str(seconds) if seconds else "", remaining_seconds=seconds,
                    swipe_fraction=59 / CD_SWIPE_STEPS if seconds else 0,
                    magnitude_percent=percent, timer_visible=bool(seconds), magnitude_flat=count,
                )

    def _create_charm_slots(self, canvas, rects, offset_x, offset_y, *, preview=False):
        slots = []
        theme = overlay_theme(self.settings, "charms")
        for key, (x, y, w, h) in rects.items():
            x, y = x + offset_x, y + offset_y
            outline = GOLD_HI if preview and key in self._selected_effect_slots else "#795a49"
            frame = canvas.create_rectangle(x, y, x + w - 1, y + h - 1, fill="#24191c",
                                            outline=outline, state="normal" if preview else "hidden")
            icon = canvas.create_image(x + 1, y + 1, anchor="nw", state="hidden")
            glow_item = canvas.create_image(x + 1, y + 1, anchor="nw", state="hidden") if ImageTk is not None else None
            skin = _overlay_skin(canvas, (x, y, w, h), theme, "charm", visible=preview)
            if skin and preview and key in self._selected_effect_slots:
                canvas.create_rectangle(x, y, x + w - 1, y + h - 1, outline=GOLD_HI)
            tx, ty = x + (w - 1) / 2, y + (h - 1) / 2
            font = ("Segoe UI", -max(7, round(h * 0.33) - 2), "bold")
            shadow = canvas.create_text(tx + 1, ty + 1, fill="#08070a", font=font, state="hidden")
            counter = canvas.create_text(tx, ty, fill=GOLD_HI, font=font, state="hidden")
            slots.append({"frame": frame, "icon": icon, "glow_item": glow_item, "glow_key": None, "glow_photo": None,
                          "shadow": shadow, "counter": counter, "depleted": False,
                          "size": h - 2, "view": None, "preview": preview, "skin": skin})
        return slots

    def _update_charm_slots(self, canvas, slots, views):
        for index, slot in enumerate(slots):
            view = views[index] if index < len(views) else None
            if view == slot["view"]:
                continue
            slot["view"] = view
            state = "normal" if view else "hidden"
            photo = None
            text = ""
            depleted = False
            if view:
                size = slot["size"]
                if view.charges is not None:
                    current, maximum = view.charges
                    depleted = current == 0
                    text = f"{current}/{maximum}"
                else:
                    text = "?"
                artwork_key = (view.artwork, size, depleted)
                if slot.get("photo") is not None and slot.get("artwork_key") == artwork_key:
                    photo = slot["photo"]
                elif isinstance(view.artwork, bytes) and ImageTk is not None:
                    img = Image.frombytes("RGB", (CHARM_ART_SIZE, CHARM_ART_SIZE), view.artwork).convert("RGBA")
                    if depleted:
                        img.putalpha(128)
                    photo = ImageTk.PhotoImage(
                        img.resize((size, size), Image.Resampling.LANCZOS),
                        master=_tk_master(canvas),
                    )
                else:
                    photo = self._get_hud_icon(view.artwork, size, dim=depleted)
                slot["artwork_key"] = artwork_key
            else:
                slot.pop("artwork_key", None)
            slot["photo"] = photo
            slot["depleted"] = bool(view and depleted)
            canvas.itemconfigure(slot["frame"], state="normal" if slot["preview"] else state)
            canvas.itemconfigure(slot["icon"], image=photo or "", state=state if photo else "hidden")
            if slot.get("skin"):
                canvas.itemconfigure(slot["skin"][0], state="normal" if slot["preview"] else state)
            canvas.itemconfigure(slot["shadow"], text=text, state=state)
            canvas.itemconfigure(slot["counter"], text=text, fill="#ba9b91" if depleted else GOLD_HI, state=state)

    def _create_flask_bars(self, canvas, rects, offset_x, offset_y, sx, sy, *, preview=False):
        bars = []
        cfg = self.settings["flasks"]
        horizontal = cfg.get("orientation") == "Horizontal"
        colors = self.settings["colors"]
        theme = overlay_theme(self.settings, "flasks")
        radius = max(2, round(4 * min(sx, sy))) if cfg.get("border", "Rounded") == "Rounded" else 0
        fill_radius = max(0, radius - 1)
        for index, (slot_name, key) in enumerate(FLASK_SLOT_KEYS.items()):
            rect = rects.get(key)
            if rect is None:
                continue
            x, y, w, h = rect
            x, y = x + offset_x, y + offset_y
            selected = preview and key in self._selected_effect_slots
            border_color = GOLD_HI if selected else "#000000"
            skin_theme = _overlay_skin_theme((x, y, w, h), theme)
            state = "normal" if preview else "hidden"
            frame = None
            if skin_theme is None:
                frame = canvas.create_polygon(*_bar_points(x, y, w, h, radius), smooth=bool(radius),
                                              fill=border_color, outline="", state=state)
            track = None
            if w > 2 and h > 2:
                track = canvas.create_polygon(*_bar_points(x + 1, y + 1, w - 2, h - 2, fill_radius),
                                              smooth=bool(fill_radius), fill=colors["bg"], outline="", state=state)
            fill_rect = (x + 1, y + 1, max(1, w - 2), max(1, h - 2))
            fill_id = canvas.create_polygon(*_bar_points(fill_rect[0], fill_rect[1], fill_rect[2], 2, fill_radius),
                                            smooth=bool(fill_radius), outline="", state="hidden")
            selection = GOLD_HI if selected else None
            kind = "flask_horizontal" if horizontal else "flask"
            skin = _overlay_skin(canvas, (x, y, w, h), skin_theme, kind, visible=preview,
                                 radius=radius, selection=selection)
            glow_item = canvas.create_image(x, y, anchor="nw", state="hidden") if ImageTk is not None else None
            shadow_id = text_id = None
            if cfg.get("show_text", False):
                px = (max(6, min(round(h * 0.62), w // 3)) if horizontal
                      else max(6, min(round(w * 0.52), round(h * 0.24))))
                font = ("Segoe UI", -px, "bold")
                tx, ty = x + w / 2, y + h / 2
                shadow_id = canvas.create_text(tx + 1, ty + 1, fill="#08070a", font=font, state="hidden")
                text_id = canvas.create_text(tx, ty, fill="#ffecd1" if skin else "#ffffff", font=font, state="hidden")
            bars.append({
                "index": index, "key": key, "color_key": f"flask_{slot_name}", "rect": (x, y, w, h),
                "frame": frame, "track": track, "fill_id": fill_id, "fill_rect": fill_rect,
                "radius": fill_radius, "bar_radius": radius, "skin": skin,
                "glow_item": glow_item, "glow_key": None, "glow_photo": None, "low": False,
                "shadow_id": shadow_id, "text_id": text_id,
                "preview": preview, "last_state": None, "horizontal": horizontal,
            })
        return bars

    def _update_flask_bars(self, canvas, bars, views):
        colors = self.settings["colors"]
        low_threshold = float(self.settings["flasks"].get("low_threshold", 0.25))
        for info in bars:
            index = info["index"]
            view = views[index] if index < len(views) else None
            fill = max(0.0, min(1.0, float(view.fill))) if view is not None else None
            info["low"] = bool(view is not None and fill is not None and fill <= low_threshold)
            color = colors[info["color_key"]]
            state_key = (fill, color)
            if state_key == info["last_state"]:
                continue
            info["last_state"] = state_key
            visible = info["preview"] or view is not None
            shell_state = "normal" if visible else "hidden"
            if info["frame"] is not None:
                canvas.itemconfigure(info["frame"], state=shell_state)
            if info["track"] is not None:
                canvas.itemconfigure(info["track"], state=shell_state)
            if info["skin"] is not None:
                canvas.itemconfigure(info["skin"][0], state=shell_state)
            fx, fy, fw, fh = info["fill_rect"]
            horizontal = info["horizontal"]
            filled = round((fw if horizontal else fh) * fill) if fill is not None else 0
            if visible and filled > 0:
                extent = (fx, fy, filled, fh) if horizontal else (fx, fy + fh - filled, fw, filled)
                points = _bar_points(*extent, info["radius"])
                canvas.coords(info["fill_id"], *points)
                canvas.itemconfigure(info["fill_id"], fill=color, state="normal")
            else:
                canvas.itemconfigure(info["fill_id"], state="hidden")
            if info["text_id"] is not None:
                label = (f"{fill:.0%}" if horizontal else str(round(fill * 100))) if fill is not None else ""
                text_state = "normal" if (visible and label) else "hidden"
                canvas.itemconfigure(info["shadow_id"], text=label, state=text_state)
                canvas.itemconfigure(info["text_id"], text=label, state=text_state)

    @staticmethod
    def _create_segmented_bar(canvas, rect, settings, *, segments, color, theme_module,
                              preview=False, border_color="#000000", label="", show_count=False):
        x, y, w, h = rect
        segments = max(1, int(segments))
        theme = _overlay_skin_theme(rect, overlay_theme(settings, theme_module))
        if theme is None:
            canvas.create_polygon(*_bar_points(x, y, w, h, 0), fill="#000000", outline="")
        fx, fy = x + 1, y + 1
        fw, fh = max(1, w - 2), max(1, h - 2)
        canvas.create_polygon(*_bar_points(fx, fy, fw, fh, 0), fill=settings["colors"]["bg"], outline="")
        fill_id = canvas.create_polygon(*_bar_points(fx, fy, 1, fh, 0), fill=color, outline="", state="hidden")
        divider = None
        if theme is not None and segments > 1:
            divider = _overlay_frame_photo(canvas, (w, h, theme, "resource_divider", 0, None))
        divider_width = divider.width() if divider is not None else 1
        last = x + divider_width - 1
        for idx in range(1, segments):
            dx = fx + round(fw * idx / segments) - divider_width // 2
            # At small zooms, omit lines that would merge into a thicker divider or the rim.
            if last + 1 < dx and dx + divider_width < x + w - divider_width:
                if divider is None:
                    canvas.create_polygon(*_bar_points(dx, fy, 1, fh, 0), fill="#000000", outline="")
                else:
                    canvas.create_image(dx, y, anchor="nw", image=divider)
                last = dx + divider_width - 1
        skin = None
        selection = border_color if preview and border_color != "#000000" else None
        if theme is not None:
            skin = _overlay_skin(canvas, rect, theme, "resource_border", selection=selection)
        elif selection:
            canvas.create_rectangle(x - 1, y - 1, x + w, y + h, outline=border_color, dash=(2, 2))
        name_shadow = name_text = count_shadow = count_text = None
        if show_count and h >= 11:
            px = max(7, min(14, round(h * 0.64)))
            font = ("Segoe UI", -px, "bold")
            cy = y + h / 2
            if label:
                max_chars = max(3, int((fw - 34) / max(5.5, px * 0.56)))
                clipped = label if len(label) <= max_chars else label[: max_chars - 1].rstrip() + "\u2026"
                name_shadow = canvas.create_text(fx + 5, cy + 1, text=clipped, anchor="w", fill="#08070a", font=font)
                name_text = canvas.create_text(fx + 4, cy, text=clipped, anchor="w", fill="#ffecd1", font=font)
            count_shadow = canvas.create_text(fx + fw - 3, cy + 1, text="", anchor="e", fill="#08070a", font=font)
            count_text = canvas.create_text(fx + fw - 4, cy, text="", anchor="e", fill="#ffffff", font=font)
        return {
            "rect": rect,
            "fill_rect": (fx, fy, fw, fh),
            "segments": segments,
            "color": color,
            "fill_id": fill_id,
            "skin": skin,
            "divider": divider,
            "name_shadow": name_shadow,
            "name_text": name_text,
            "count_shadow": count_shadow,
            "count_text": count_text,
            "last_state": None,
        }

    @classmethod
    def _create_exerted_bar(cls, canvas, skill_key, rect, settings, sx, sy, *, preview=False, border_color="#000000"):
        cfg = exerted_bar_configs(settings).get(skill_key)
        if cfg is None:
            cfg = exerted_counter_config(settings, skill_key)
        info = cls._create_segmented_bar(
            canvas, rect, settings,
            segments=cfg["segments"], color=cfg.get("color", DEFAULT_EXERTED_COLOR),
            theme_module="skills", preview=preview, border_color=border_color,
        )
        info["skill_key"] = skill_key
        return info

    @classmethod
    def _create_fuel_bar(cls, canvas, skill_key, rect, settings, sx, sy, *, preview=False, border_color="#000000"):
        cfg = fuel_bar_configs(settings).get(skill_key)
        if cfg is None:
            cfg = fuel_counter_config(settings, skill_key)
        x, y, w, h = rect
        color = cfg.get("color", DEFAULT_FUEL_COLOR)
        theme = _overlay_skin_theme(rect, overlay_theme(settings, "skills"))
        if theme is None:
            canvas.create_polygon(*_bar_points(x, y, w, h, 0), fill="#000000", outline="")
        fx, fy = x + 1, y + 1
        fw, fh = max(1, w - 2), max(1, h - 2)
        canvas.create_polygon(*_bar_points(fx, fy, fw, fh, 0), fill=settings["colors"]["bg"], outline="")
        fill_id = canvas.create_polygon(*_bar_points(fx, fy, 1, fh, 0), fill=color, outline="", state="hidden")
        skin = None
        selection = border_color if preview and border_color != "#000000" else None
        if theme is not None:
            skin = _overlay_skin(canvas, rect, theme, "resource_border", selection=selection)
        elif selection:
            canvas.create_rectangle(x - 1, y - 1, x + w, y + h, outline=border_color, dash=(2, 2))
        text_shadow = text_id = None
        if cfg.get("show_text", True) and h >= 10:
            px = max(7, min(14, round(h * 0.66)))
            font = ("Segoe UI", -px, "bold")
            cx, cy = x + w / 2, y + h / 2
            text_shadow = canvas.create_text(cx + 1, cy + 1, text="", fill="#08070a", font=font)
            text_id = canvas.create_text(cx, cy, text="", fill="#ffffff", font=font)
        return {
            "skill_key": skill_key,
            "rect": rect,
            "fill_rect": (fx, fy, fw, fh),
            "color": color,
            "fill_id": fill_id,
            "skin": skin,
            "text_shadow": text_shadow,
            "text_id": text_id,
            "last_state": None,
        }

    @staticmethod
    def _update_fuel_bar(canvas, info, percent):
        pct = max(0, min(100, int(percent))) if percent is not None else 0
        has_value = percent is not None
        color = info["color"]
        state = (pct, has_value, color)
        if state == info["last_state"]:
            return
        info["last_state"] = state
        fx, fy, fw, fh = info["fill_rect"]
        if pct > 0:
            fill_w = max(1, round(fw * pct / 100.0))
            canvas.coords(info["fill_id"], *_bar_points(fx, fy, fill_w, fh, 0))
            canvas.itemconfigure(info["fill_id"], fill=color, state="normal")
        else:
            canvas.itemconfigure(info["fill_id"], state="hidden")
        if info.get("text_id") is not None:
            txt = f"{pct}%" if has_value else ""
            canvas.itemconfigure(info["text_shadow"], text=txt)
            canvas.itemconfigure(info["text_id"], text=txt)

    def _sample_fuel_percents(self):
        return {skill_key: 65 for skill_key, _ in active_fuel_skills(self.settings)}

    def _live_fuel_percents(self):
        percents = {}
        for slot in self.settings["skills"]["slots"]:
            if not slot.get("enabled", True) or not slot_tracks_fuel(slot):
                continue
            key = skill_name_key(slot.get("name", ""))
            pct = self._fuel_percent(slot)
            if pct is not None:
                percents[key] = max(percents.get(key, 0), pct)
            elif key not in percents:
                percents[key] = 0
        return percents

    @classmethod
    def _create_stack_bar(cls, canvas, key, kind, name, cfg, rect, settings, *, preview=False, border_color="#000000"):
        info = cls._create_segmented_bar(
            canvas, rect, settings,
            segments=cfg.get("segments", 3), color=cfg.get("color", "#58c4ff"),
            theme_module=kind, preview=preview, border_color=border_color,
            label=name, show_count=True,
        )
        info["stack_key"] = key
        info["kind"] = kind
        info["name"] = name
        return info

    @staticmethod
    def _update_exerted_bar(canvas, info, count):
        segments = info["segments"]
        raw_count = max(0, int(count or 0))
        filled_segments = min(segments, raw_count)
        color = info["color"]
        state = (filled_segments, raw_count, color)
        if state == info["last_state"]:
            return
        info["last_state"] = state
        fx, fy, fw, fh = info["fill_rect"]
        if filled_segments > 0:
            fill_w = max(1, round(fw * filled_segments / segments))
            canvas.coords(info["fill_id"], *_bar_points(fx, fy, fill_w, fh, 0))
            canvas.itemconfigure(info["fill_id"], fill=color, state="normal")
        else:
            canvas.itemconfigure(info["fill_id"], state="hidden")
        if info.get("count_text") is not None:
            txt = f"{raw_count}/{segments}"
            canvas.itemconfigure(info["count_shadow"], text=txt)
            canvas.itemconfigure(info["count_text"], text=txt)

    def _sample_stack_bar_counts(self):
        return {
            key: max(1, min(cfg.get("segments", 3), round(cfg.get("segments", 3) * 0.67)))
            for key, _kind, _name, cfg in active_stack_bars(self.settings)
        }

    def _live_stack_bar_counts(self):
        counts = {}
        active_by_kind = {}
        for key, kind, name, _cfg in active_stack_bars(self.settings):
            if kind not in active_by_kind:
                tracker = self._effect_trackers.get(kind)
                active_by_kind[kind] = {e.name: e for e in (tracker.current() if tracker is not None else ())}
            effect = active_by_kind[kind].get(name)
            if effect is None:
                counts[key] = 0
            elif effect.magnitude_flat is not None:
                counts[key] = effect.magnitude_flat
            else:
                counts[key] = 1
        return counts

    def _sample_exerted_counts(self):
        samples = (3, 5, 4, 2, 6, 3, 4, 2)
        by_skill = {}
        for idx, (skill_key, name) in enumerate(active_warcry_skills(self.settings)):
            cfg = exerted_counter_config(self.settings, name)
            if cfg["mode"] != "Off":
                by_skill[skill_key] = min(samples[idx % len(samples)], cfg["segments"])
        by_slot = {}
        for slot in self.settings["skills"]["slots"]:
            if not slot.get("enabled", True):
                continue
            key = skill_name_key(slot.get("name", ""))
            if key in by_skill:
                by_slot[slot["id"]] = by_skill[key]
        return by_skill, by_slot

    def _live_exerted_counts(self):
        raw = getattr(self, "_skill_exerted", {}) or {}
        by_skill = {}
        by_slot = {}
        for slot in self.settings["skills"]["slots"]:
            if not slot.get("enabled", True):
                continue
            name = slot.get("name", "")
            if not is_warcry_skill(name):
                continue
            val = raw.get(slot["id"])
            if val:
                key = skill_name_key(name)
                by_slot[slot["id"]] = val
                by_skill[key] = max(val, by_skill.get(key, 0))
        return by_skill, by_slot

    def _create_effect_slot(self, canvas, rect, slot, *, preview=False):
        x, y, w, h = rect
        group, number = EFFECT_SLOT_GROUPS[slot]
        cfg = self.settings[group]
        kind = cfg.get("kind", group)
        is_progress_bar = cfg.get("display_mode") == "Bars" and w > h + 8
        theme = overlay_theme(self.settings, kind)
        frame_color = "#548969" if kind == "buffs" else "#905a52"
        outline = GOLD_HI if preview and slot in self._selected_effect_slots else frame_color
        recess = slot_recess(_overlay_skin_theme(rect, theme))
        if is_progress_bar:
            frame = canvas.create_rectangle(x, y, x + w - 1, y + h - 1,
                                            fill=self.settings["colors"]["bg"], outline=outline,
                                            state="normal" if preview else "hidden", tags="effect_frame")
            icon_size = max(1, h - 2)
            icon = canvas.create_image(x + 1, y + 1, anchor="nw", state="hidden")
            bar_x = x + h
            bar_y = y + 1
            bar_w = max(4, w - h - 1)
            bar_h = max(1, h - 2)
            bar_color = cfg.get("bar_color") or DEFAULT_PROGRESS_BAR_COLORS[kind]
            bar_fill = canvas.create_rectangle(bar_x, bar_y, bar_x + 1, bar_y + bar_h,
                                               fill=bar_color, outline="", state="hidden")
            glow = canvas.create_image(x, y, anchor="nw", state="hidden")
            skin = _overlay_skin(canvas, rect, theme, "resource_border", visible=preview,
                                 selection=GOLD_HI if preview and slot in self._selected_effect_slots else None)
            px = max(7, min(14, round(h * 0.44)))
            bar_font = ("Segoe UI", -px, "bold")
            cy = y + h / 2
            bar_name_shadow = canvas.create_text(bar_x + 6, cy + 1, anchor="w", fill="#000000", font=bar_font, state="hidden")
            bar_name = canvas.create_text(bar_x + 5, cy, anchor="w", fill="#ffffff", font=bar_font, state="hidden")
            shadow = canvas.create_text(x + w - 5, cy + 1, anchor="e", fill="#000000", font=bar_font, state="hidden", tags="effect_timer")
            timer = canvas.create_text(x + w - 6, cy, anchor="e", fill="#ffffff", font=bar_font, state="hidden", tags="effect_timer")
            caption, caption_items = "", ()
            if preview:
                caption = f"{CUSTOM_EFFECT_BARS.index(group) + 1}.{number}" if group in CUSTOM_EFFECT_BARS else number
                caption_items = (
                    canvas.create_text(bar_x + 6, cy + 1, text=f"Bar {caption}", anchor="w", fill="#000000", font=bar_font),
                    canvas.create_text(bar_x + 5, cy, text=f"Bar {caption}", anchor="w", fill="#b8a898", font=bar_font),
                )
            return {"frame": frame, "icon": icon, "swipe": None, "swipe_photo": None,
                    "shadow": shadow, "timer": timer, "timer_font": bar_font, "glow": glow,
                    "badge": None, "badge_is_image": False, "badge_photo": None, "badge_opacity": None,
                    "label_shadow": None, "label": None, "size": icon_size, "center": (x + w - 6, cy),
                    "caption": caption, "caption_items": caption_items,
                    "is_progress_bar": True, "bar_rect": (bar_x, bar_y, bar_w, bar_h),
                    "bar_fill": bar_fill, "bar_color": bar_color,
                    "bar_name_shadow": bar_name_shadow, "bar_name": bar_name,
                    "preview": preview, "view": _EffectSlotView(), "rect": rect, "skin": skin, "seal": None}
        frame = canvas.create_rectangle(x, y, x + w - 1, y + h - 1,
                                        fill=recess or "#24191c", outline=outline,
                                        state="normal" if preview else "hidden", tags="effect_frame")
        seal = _overlay_skin(canvas, rect, theme, "seal") if preview and recess else None
        icon = canvas.create_image(x + 1, y + 1, anchor="nw", state="hidden")
        swipe = canvas.create_image(x + 1, y + 1, anchor="nw", state="hidden")
        glow = canvas.create_image(x + 1, y + 1, anchor="nw", state="hidden")
        skin = _overlay_skin(canvas, rect, theme, "buff" if kind == "buffs" else "debuff", visible=preview)
        if skin and preview and slot in self._selected_effect_slots:
            canvas.create_rectangle(x, y, x + w - 1, y + h - 1, outline=GOLD_HI)
        tx, ty = x + (w - 1) / 2, y + (h - 1) / 2
        shadow = canvas.create_text(tx + 1, ty + 1, fill="#000000", state="hidden", tags="effect_timer")
        timer = canvas.create_text(tx, ty, fill="#ffffff", state="hidden", tags="effect_timer")
        badge_is_image = ImageTk is not None
        badge = (canvas.create_image(0, 0, anchor="nw", state="hidden")
                 if badge_is_image else canvas.create_rectangle(0, 0, 0, 0, fill="#130e17", outline="", state="hidden"))
        label_font = ("Segoe UI", -max(7, round(h * 0.23)), "bold")
        label_y = y + h - max(6, round(h * 0.15))
        label_shadow = canvas.create_text(tx + 1, label_y + 1, fill="#000000", font=label_font, state="hidden")
        label = canvas.create_text(tx, label_y, fill="#ffffff", font=label_font, state="hidden")
        caption, caption_items = "", ()
        if preview:
            offset = max(3, round(h * 0.07))
            caption = f"{CUSTOM_EFFECT_BARS.index(group) + 1}.{number}" if group in CUSTOM_EFFECT_BARS else number
            caption_items = (
                canvas.create_text(x + offset + 1, y + offset + 1, text=caption, anchor="nw",
                                   fill="#000000", font=label_font),
                canvas.create_text(x + offset, y + offset, text=caption, anchor="nw",
                                   fill="#f4e7d8", font=label_font),
            )
        return {"frame": frame, "icon": icon, "swipe": swipe, "swipe_photo": None,
                "shadow": shadow, "timer": timer, "timer_font": None, "glow": glow,
                "badge": badge, "badge_is_image": badge_is_image, "badge_photo": None, "badge_opacity": None,
                "label_shadow": label_shadow, "label": label, "size": max(1, min(w, h) - 2), "center": (tx, ty),
                "caption": caption, "caption_items": caption_items,
                "preview": preview, "view": _EffectSlotView(), "rect": rect, "skin": skin, "seal": seal}

    @staticmethod
    def _get_effect_badge(canvas, width, height, opacity):
        if ImageTk is None or opacity <= 0 or width <= 0 or height <= 0:
            return None
        key = (width, height, opacity)
        if not hasattr(canvas, "_effect_badge_photos"):
            canvas._effect_badge_photos = OrderedDict()
        cache = canvas._effect_badge_photos
        photo = _lru_get(cache, key)
        if photo is None:
            alpha = round(max(0, min(100, opacity)) * 255 / 100)
            img = Image.new("RGBA", (width, height), (19, 14, 23, alpha))
            photo = ImageTk.PhotoImage(img, master=_tk_master(canvas))
            _lru_put(cache, key, photo, _EFFECT_BADGE_CACHE_MAX)
        return photo

    def _effect_text_style(self, group, height, text=""):
        cfg = self.settings[group]
        scale = height / cfg["slot_size"]
        size = cfg["cd_text_size"]
        px = max(6, round(size * scale)) if size else max(8, round(height * 0.37))
        font, dy = self._cooldown_font(px)
        if not size and text:
            measured = font.measure(text)
            if measured > height - 4:
                font, dy = self._cooldown_font(max(5, px * (height - 4) // measured))
        return font, cfg["cd_text_x"] * scale, cfg["cd_text_y"] * scale - dy

    def _animate_canvas_effect_glows(self, canvas, slots, phase):
        active = False
        for info in slots.values():
            view = info["view"]
            frame_idx = (phase * 2) % 84 if view.fast_glow else phase
            if info.get("is_progress_bar"):
                _, _, rw, rh = info["rect"]
                key = ((rw, rh, view.glow, frame_idx, "bar") if view.glow and ImageTk is not None else None)
            else:
                key = ((info["size"], view.glow, frame_idx, view.glow_style)
                       if view.glow and ImageTk is not None else None)
            active |= key is not None
            if key == info.get("glow_key"):
                continue
            photo = None
            if key is not None:
                cache = self._effect_glow_photos
                photo = _lru_get(cache, key)
                if photo is None:
                    if info.get("is_progress_bar"):
                        rw, rh, color, frame, _ = key
                        image = resource_glow_image(rw, rh, 0, ImageColor.getrgb(color), frame, framed=bool(info["skin"]))
                    else:
                        size, color, frame, style = key
                        image = effect_glow_image(size, size, ImageColor.getrgb(color), frame, style)
                    photo = ImageTk.PhotoImage(image, master=_tk_master(canvas))
                    _lru_put(cache, key, photo, _EFFECT_GLOW_CACHE_MAX)
            info["glow_key"], info["glow_photo"] = key, photo
            canvas.itemconfigure(info["glow"], image=photo or "", state="normal" if photo else "hidden")
        return active

    def _animate_utility_glows(self, canvas, charms, flasks, phase):
        if canvas is None or ImageTk is None:
            return False
        active = False
        charm_glow_on = bool(self.settings.get("charms", {}).get("empty_glow", False))
        charm_color = self.settings["colors"].get("charm_empty_glow", "#ff5b45")
        for slot in charms or ():
            item = slot.get("glow_item")
            if item is None:
                continue
            key = (slot["size"], charm_color, phase, DEFAULT_GLOW_STYLE) if (charm_glow_on and slot.get("depleted")) else None
            active |= key is not None
            if key == slot.get("glow_key"):
                continue
            photo = None
            if key is not None:
                cache = self._effect_glow_photos
                photo = _lru_get(cache, key)
                if photo is None:
                    size, color, frame, style = key
                    image = effect_glow_image(size, size, ImageColor.getrgb(color), frame, style)
                    photo = ImageTk.PhotoImage(image, master=_tk_master(canvas))
                    _lru_put(cache, key, photo, _EFFECT_GLOW_CACHE_MAX)
            slot["glow_key"], slot["glow_photo"] = key, photo
            canvas.itemconfigure(item, image=photo or "", state="normal" if photo else "hidden")

        flask_glow_on = bool(self.settings.get("flasks", {}).get("low_glow", False))
        flask_color = self.settings["colors"].get("flask_low_glow", "#ff5b45")
        for info in flasks or ():
            item = info.get("glow_item")
            if item is None:
                continue
            key = (flask_color, phase) if (flask_glow_on and info.get("low")) else None
            active |= key is not None
            previous = info.get("glow_key")
            if key == previous:
                continue
            info["glow_key"] = key
            if key is None:
                canvas.itemconfigure(item, state="hidden")
                continue
            _, _, width, height = info["rect"]
            image = resource_glow_image(width, height, info["bar_radius"], ImageColor.getrgb(key[0]),
                                        phase, framed=bool(info["skin"]))
            if info["glow_photo"] is None:
                info["glow_photo"] = ImageTk.PhotoImage(image, master=_tk_master(canvas))
                canvas.itemconfigure(item, image=info["glow_photo"])
            else:
                info["glow_photo"].paste(image)
                if hasattr(canvas, "invalidate_photo"):
                    canvas.invalidate_photo(info["glow_photo"])
            if previous is None:
                canvas.itemconfigure(item, state="normal")
        return active

    def _create_boss_cull_badge(self, canvas, rect, offset_x, offset_y, *, preview=False):
        if canvas is None or rect is None:
            return None
        x, y, w, h = rect
        x, y = x + offset_x, y + offset_y
        cfg = self.settings.get("boss_tracking", {})
        color = cfg.get("cull_glow_color", "#ff3b3b")
        selected = preview and "boss_cull" in self._selected_effect_slots
        state = "normal" if preview else "hidden"
        frame = canvas.create_rectangle(
            x, y, x + w - 1, y + h - 1, fill="#1d0d10",
            outline=GOLD_HI if selected else color, width=2 if selected else 1, state=state,
        )
        glow_item = canvas.create_image(x, y, anchor="nw", state="hidden") if ImageTk is not None else None
        px = max(9, min(18, round(h * 0.56)))
        font = ("Segoe UI", -px, "bold")
        cx, cy = x + w / 2, y + h / 2
        shadow = canvas.create_text(cx + 1, cy + 1, text="", fill="#000000", font=font, state=state)
        label = canvas.create_text(cx, cy, text="", fill="#ffdede", font=font, state=state)
        return {
            "rect": (x, y, w, h), "frame": frame, "glow_item": glow_item,
            "glow_key": None, "glow_photo": None, "shadow": shadow, "label": label,
            "active": False, "color": color, "preview": preview, "last_state": None,
        }

    def _update_boss_cull_badge(self, canvas, info, hp_pct):
        if canvas is None or info is None:
            return
        cfg = self.settings.get("boss_tracking", {})
        color = cfg.get("cull_glow_color", "#ff3b3b")
        threshold = int(cfg.get("cull_threshold", 10))
        visible = info["preview"] or hp_pct is not None
        info["active"] = bool(visible)
        info["color"] = color
        text = (f"CULL  {hp_pct:.0f}%" if hp_pct is not None else f"CULL ≤{threshold}%") if visible else ""
        state_key = (visible, text, color)
        if state_key == info["last_state"]:
            return
        info["last_state"] = state_key
        vis = "normal" if visible else "hidden"
        canvas.itemconfigure(info["frame"], state=vis)
        canvas.itemconfigure(info["shadow"], text=text, state=vis)
        canvas.itemconfigure(info["label"], text=text, state=vis)

    def _animate_boss_cull_glow(self, canvas, info, phase):
        if canvas is None or info is None or ImageTk is None:
            return False
        item = info.get("glow_item")
        if item is None:
            return False
        key = (info["color"], phase) if info.get("active") else None
        if key == info.get("glow_key"):
            return key is not None
        info["glow_key"] = key
        if key is None:
            canvas.itemconfigure(item, state="hidden")
            return False
        _, _, width, height = info["rect"]
        image = resource_glow_image(width, height, 0, ImageColor.getrgb(key[0]), (phase * 2) % 84, framed=False)
        if info["glow_photo"] is None:
            info["glow_photo"] = ImageTk.PhotoImage(image, master=_tk_master(canvas))
            canvas.itemconfigure(item, image=info["glow_photo"], state="normal")
        else:
            info["glow_photo"].paste(image)
            if hasattr(canvas, "invalidate_photo"):
                canvas.invalidate_photo(info["glow_photo"])
            canvas.itemconfigure(item, state="normal")
        return True

    def _sample_boss_debuffs(self):
        icons = getattr(self, "_effect_catalog_icons", {}).get("debuffs", {})
        watched = self.settings.get("boss_tracking", {}).get("watched_debuffs", ())
        candidates = ("Conductivity", "Fire Exposure", "Shocked", "Armour Break", *watched)
        picked = []
        seen = set()
        for name in candidates:
            if name in seen or name not in icons:
                continue
            seen.add(name)
            picked.append((name, icons[name]))
            if len(picked) >= 3:
                break
        return tuple(picked)

    def _create_boss_debuff_row(self, canvas, rect, offset_x, offset_y, *, preview=False):
        if canvas is None or rect is None:
            return None
        x, y, w, h = rect
        x, y = x + offset_x, y + offset_y
        selected = preview and "boss_debuffs" in self._selected_effect_slots
        slots = []
        count = 6
        gap = max(2, round((w - count * h) / max(1, count - 1))) if w > count * h else 2
        icon_size = max(1, h - 2)
        for idx in range(count):
            sx = x + idx * (h + gap)
            frame = canvas.create_rectangle(
                sx, y, sx + h - 1, y + h - 1, fill="#24191c",
                outline=GOLD_HI if selected else "#905a52", state="normal" if preview else "hidden",
            )
            img_item = canvas.create_image(sx + 1, y + 1, anchor="nw", state="hidden")
            slots.append({"frame": frame, "icon": img_item, "size": icon_size, "artwork": None, "photo": None})
        return {"rect": (x, y, w, h), "slots": slots, "preview": preview, "last_views": None}

    def _update_boss_debuff_row(self, canvas, info, views):
        if canvas is None or info is None:
            return
        views = tuple(views or ())
        if views == info["last_views"]:
            return
        info["last_views"] = views
        for idx, slot in enumerate(info["slots"]):
            if idx < len(views):
                _name, path = views[idx]
                if path != slot["artwork"]:
                    slot["artwork"] = path
                    slot["photo"] = self._get_hud_icon(path, slot["size"])
                canvas.itemconfigure(slot["frame"], state="normal")
                canvas.itemconfigure(slot["icon"], image=slot["photo"] or "", state="normal" if slot["photo"] else "hidden")
            else:
                slot["artwork"] = None
                slot["photo"] = None
                canvas.itemconfigure(slot["frame"], state="normal" if info["preview"] else "hidden")
                canvas.itemconfigure(slot["icon"], image="", state="hidden")

    def _update_effect_slots(self, canvas, slots, views):
        placed = dict(views)
        empty = _EffectSlotView()
        for slot, info in slots.items():
            view = placed.get(slot, empty)
            group, _ = EFFECT_SLOT_GROUPS[slot]
            opacity = max(0, min(100, int(self.settings[group].get("badge_opacity", DEFAULT_BADGE_OPACITY))))
            if info["view"] == view and info.get("badge_opacity") == opacity:
                continue
            if info.get("is_progress_bar"):
                active_slot = bool(view.artwork or view.name)
                size = info["size"]
                if view.artwork != info["view"].artwork or view.dim != info["view"].dim:
                    if isinstance(view.artwork, bytes) and ImageTk is not None:
                        image = Image.frombytes("RGB", (CAPTURED_ICON_SIZE, CAPTURED_ICON_SIZE), view.artwork)
                        icon = ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS),
                                                  master=_tk_master(canvas))
                    else:
                        icon = self._get_hud_icon(view.artwork, size, dim=view.dim)
                    info["icon_photo"] = icon
                    canvas.itemconfigure(info["icon"], image=icon or "", state="normal" if icon else "hidden")
                vis_state = "normal" if (active_slot or info["preview"]) else "hidden"
                canvas.itemconfigure(info["frame"], state=vis_state)
                if info.get("skin"):
                    canvas.itemconfigure(info["skin"][0], state=vis_state)
                for item in info["caption_items"]:
                    canvas.itemconfigure(item, state="hidden" if active_slot else "normal")
                bx, by, bw, bh = info["bar_rect"]
                fill_frac = max(0.0, min(1.0, float(view.progress))) if active_slot else 0.0
                filled = round(bw * fill_frac)
                if active_slot and filled > 0:
                    fill_col = view.glow if (view.glow and not view.dim) else info["bar_color"]
                    canvas.coords(info["bar_fill"], bx, by, bx + filled, by + bh)
                    canvas.itemconfigure(info["bar_fill"], fill=fill_col, state="normal")
                else:
                    canvas.itemconfigure(info["bar_fill"], state="hidden")
                display_name = ""
                if active_slot:
                    display_name = f"{view.name} ({view.percent})" if view.percent else view.name
                    if view.dim:
                        display_name = f"{display_name} (Missing)"
                    px = abs(info["timer_font"][1])
                    reserve = 38 if view.timer else 12
                    max_chars = max(4, int((bw - reserve) / max(5.5, px * 0.56)))
                    if len(display_name) > max_chars:
                        display_name = display_name[: max_chars - 1].rstrip() + "\u2026"
                name_state = "normal" if display_name else "hidden"
                for item in (info["bar_name_shadow"], info["bar_name"]):
                    canvas.itemconfigure(item, text=display_name, state=name_state)
                t_state = "normal" if (active_slot and view.timer) else "hidden"
                for item in (info["shadow"], info["timer"]):
                    canvas.itemconfigure(item, text=view.timer, state=t_state)
                info["view"] = view
                info["badge_opacity"] = opacity
                continue
            if view.automatic != info["view"].automatic:
                for item in info["caption_items"]:
                    canvas.itemconfigure(item, text="Auto" if view.automatic else info["caption"])
            artwork, step, timer, percent = view[:4]
            previous_artwork, previous_step, previous_timer, previous_percent = info["view"][:4]
            opacity_changed = info.get("badge_opacity") != opacity
            size = info["size"]
            if artwork != previous_artwork or view.dim != info["view"].dim:
                inset = 0
                if info["skin"] and self.settings[group].get("kind", group) == "debuffs":
                    captured = isinstance(artwork, bytes)
                    inset = size // 8 if captured else 0
                    if captured != isinstance(previous_artwork, bytes):
                        x, y = info["rect"][:2]
                        canvas.coords(info["icon"], x + 1 + inset, y + 1 + inset)
                        # Captured HUD art includes a live perimeter meter. Keep the ornament outside it.
                        if captured:
                            canvas.tag_lower(info["skin"][0], info["icon"])
                        else:
                            canvas.tag_raise(info["skin"][0], info["glow"])
                if isinstance(artwork, bytes) and ImageTk is not None:
                    image = Image.frombytes("RGB", (CAPTURED_ICON_SIZE, CAPTURED_ICON_SIZE), artwork)
                    icon_size = size - 2 * inset
                    icon = ImageTk.PhotoImage(image.resize((icon_size, icon_size), Image.Resampling.LANCZOS),
                                              master=_tk_master(canvas))
                else:
                    icon = self._get_hud_icon(artwork, size, dim=view.dim)
                info["icon_photo"] = icon
                canvas.itemconfigure(info["icon"], image=icon or "", state="normal" if icon else "hidden")
                canvas.itemconfigure(info["frame"], state="normal" if icon or info["preview"] else "hidden")
                if info.get("skin"):
                    canvas.itemconfigure(info["skin"][0], state="normal" if icon or info["preview"] else "hidden")
                if info.get("seal"):
                    canvas.itemconfigure(info["seal"][0], state="hidden" if icon else "normal")
            if step != previous_step:
                swipe = self._get_cd_swipe(size, size, step) if step else None
                info["swipe_photo"] = swipe
                canvas.itemconfigure(info["swipe"], image=swipe or "", state="normal" if swipe else "hidden")
            if timer != previous_timer:
                style = {}
                if timer:
                    font, dx, dy = self._effect_text_style(group, size + 2, timer)
                    tx, ty = info["center"]
                    canvas.coords(info["timer"], tx + dx, ty + dy)
                    canvas.coords(info["shadow"], tx + dx + 1, ty + dy + 1)
                    style["font"] = font
                    info["timer_font"] = font
                else:
                    info["timer_font"] = None
                for item in (info["shadow"], info["timer"]):
                    canvas.itemconfigure(item, text=timer, state="normal" if timer else "hidden", **style)
            if percent != previous_percent or opacity_changed:
                if percent:
                    px = max(7, round((size + 2) * 0.23))
                    font = ("Segoe UI", -px, "bold")
                    canvas.itemconfigure(info["label"], text=percent, state="normal", font=font)
                    bbox = canvas.bbox(info["label"])
                    if bbox:
                        x0, y0, x1, y1 = bbox
                        if x1 - x0 > size:
                            px = max(5, px * size // (x1 - x0))
                            font = ("Segoe UI", -px, "bold")
                            canvas.itemconfigure(info["label"], font=font)
                            bbox = canvas.bbox(info["label"])
                    canvas.itemconfigure(info["label_shadow"], text=percent, state="normal", font=font)
                    if opacity > 0 and bbox:
                        x0, y0, x1, y1 = bbox
                        if info.get("badge_is_image"):
                            bw, bh = max(1, (x1 - x0) + 2), max(1, y1 - y0)
                            photo = self._get_effect_badge(canvas, bw, bh, opacity)
                            info["badge_photo"] = photo
                            canvas.coords(info["badge"], x0 - 1, y0)
                            canvas.itemconfigure(info["badge"], image=photo or "", state="normal" if photo else "hidden")
                        else:
                            canvas.coords(info["badge"], x0 - 1, y0, x1 + 1, y1)
                            canvas.itemconfigure(info["badge"], state="normal")
                    else:
                        info["badge_photo"] = None
                        if info.get("badge_is_image"):
                            canvas.itemconfigure(info["badge"], image="", state="hidden")
                        else:
                            canvas.itemconfigure(info["badge"], state="hidden")
                else:
                    info["badge_photo"] = None
                    canvas.itemconfigure(info["label_shadow"], text="", state="hidden")
                    canvas.itemconfigure(info["label"], text="", state="hidden")
                    if info.get("badge_is_image"):
                        canvas.itemconfigure(info["badge"], image="", state="hidden")
                    else:
                        canvas.itemconfigure(info["badge"], state="hidden")
                info["badge_opacity"] = opacity
            info["view"] = view


    def _show_hotkey_notice(self, text):
        monitor = self._current_monitor()
        if not monitor:
            return
        self._dismiss_hotkey_notice()
        theme = get_app_theme(overlay_theme(self.settings, "bars"))
        window = tk.Toplevel(self.root, bg=theme.panel, takefocus=False)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        if sys.platform == "win32":
            window.attributes("-transparentcolor", KEY)

        card = tk.Frame(window, bg=theme.panel, highlightthickness=1, highlightbackground=theme.panel_border)
        card.pack(fill="both", expand=True)
        build_ornament_rail(card, theme, height=5).pack(fill="x")
        tk.Label(card, text=text, bg=theme.panel, fg=theme.accent_hi, font=("Segoe UI", 12, "bold"),
                 padx=18, pady=8).pack()
        window.update_idletasks()
        x = monitor["left"] + (monitor["width"] - window.winfo_reqwidth()) // 2
        y = monitor["top"] + round(monitor["height"] * 0.08)
        window.geometry(f"+{x}+{y}")
        if sys.platform == "win32":
            make_click_through(window, no_activate=True)
        window.deiconify()
        window.lift()
        if sys.platform != "win32":
            configure_linux_overlay(window)
        self._hotkey_toast = window, self.root.after(1800, self._dismiss_hotkey_notice)

    def _dismiss_hotkey_notice(self):
        notice = getattr(self, "_hotkey_toast", None)
        if notice is not None:
            self._hotkey_toast = None
            window, job = notice
            self.root.after_cancel(job)
            window.destroy()

    def _show_cooldown_modifier_input(self, game_window, apply):
        window = self.overlay
        canvas = self.overlay_canvas
        theme = get_app_theme(overlay_theme(self.settings, "skills"))
        card = RoundedFrame(
            window, bg=theme.panel, border=theme.panel_border, outer_bg=window.cget("bg"),
            radius=8, padx=10, pady=6,
        )
        tk.Label(card, text="Less cooldown recovery rate (%)", bg=theme.panel, fg=theme.accent_hi,
                 font=("Segoe UI", 10, "bold")).grid(row=0, columnspan=2, sticky="w")
        entry = RoundedEntry(
            card, theme, width=8, bg=theme.panel_2, outer_bg=theme.panel,
            font=("Segoe UI", 11), padx=6, pady=3,
        )
        entry.grid(row=1, column=0, sticky="w", pady=(4, 0), padx=(0, 8))
        hint = tk.Label(card, text="", bg=theme.panel, fg=theme.muted)
        hint.grid(row=1, column=1, sticky="w")

        def submit(_event):
            error = apply(entry.get())
            if error:
                hint.configure(text=error, fg=theme.red)
                entry.selection_range(0, tk.END)
            else:
                self._dismiss_cooldown_modifier_input(restore_focus=True)
            return "break"

        def cancel(_event):
            self._dismiss_cooldown_modifier_input(restore_focus=True)
            return "break"

        entry.bind("<Return>", submit)
        entry.bind("<KP_Enter>", submit)
        entry.bind("<Escape>", cancel)
        entry.bind("<FocusOut>", lambda _event: self._dismiss_cooldown_modifier_input())
        window.update_idletasks()
        width, height = card.winfo_reqwidth(), card.winfo_reqheight()
        geometry = window.geometry()
        overlay_width, overlay_height = max(window.winfo_width(), width), max(window.winfo_height(), height)
        window.geometry(f"{overlay_width}x{overlay_height}")
        x, y = (overlay_width - width) // 2, (overlay_height - height) // 2
        card.place(x=x, y=y, width=width, height=height)
        if sys.platform != "win32":
            shape = self._overlay_cache.get("linux_shapes", {}).get(canvas, ())
            set_linux_overlay_shape(window, (*shape, (x, y, width, height)))
        self._cooldown_modifier_input = card, geometry, game_window
        window.lift()
        card.update_idletasks()
        entry.focus_force()

    def _dismiss_cooldown_modifier_input(self, *, restore_focus=False):
        prompt = getattr(self, "_cooldown_modifier_input", None)
        if prompt is None:
            return
        self._cooldown_modifier_input = None
        card, geometry, game_window = prompt
        card.destroy()
        self.overlay.geometry(geometry)
        if sys.platform != "win32":
            shape = self._overlay_cache.get("linux_shapes", {}).get(self.overlay_canvas, ())
            set_linux_overlay_shape(self.overlay, shape)
        for window, _ in self._overlay_surfaces[1:]:
            if window.winfo_viewable():
                window.lift()
        if restore_focus:
            set_foreground_window(game_window)

    def _create_overlay_surface(self):
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.overrideredirect(True)
        try:
            window.attributes("-topmost", True)
        except tk.TclError:
            pass
        if sys.platform == "win32":
            window.attributes("-transparentcolor", KEY)
        canvas = tk.Canvas(window, bg=KEY, highlightthickness=0)
        canvas.pack()
        if sys.platform == "win32":
            canvas._globe_rims = []
            window.bind("<Configure>", lambda event: _position_globe_rims(canvas))
        return window, canvas

    def _create_overlay(self):
        self._destroy_overlay()
        self.overlay, self.overlay_canvas = self._create_overlay_surface()
        self._overlay_surfaces = [(self.overlay, self.overlay_canvas)]
        self._overlay_shown = False
        self._apply_overlay_geometry()
        self.overlay.update_idletasks()
        if sys.platform != "win32":
            configure_linux_overlay(self.overlay)

    def _sync_overlay_surfaces(self, plan):
        surfaces = self._overlay_surfaces
        while len(surfaces) > len(plan):
            window, _ = surfaces.pop()
            window.destroy()
        while len(surfaces) < len(plan):
            surfaces.append(self._create_overlay_surface())
            self._overlay_shown = False
        canvases = {}
        self._overlay_surface_alphas = []
        self._overlay_last_fade_alphas = []
        fade_factor = getattr(self, "_overlay_fade_factor", 1.0)
        for (window, canvas), (alpha, modules) in zip(surfaces, plan):
            eff = max(0.05, min(1.0, round(alpha * fade_factor) / 100.0))
            window.attributes("-alpha", eff)
            self._overlay_surface_alphas.append(alpha)
            self._overlay_last_fade_alphas.append(eff)
            canvases.update(dict.fromkeys(modules, canvas))
        return canvases

    def _apply_overlay_fade(self, factor: float) -> None:
        self._overlay_fade_factor = max(0.05, min(1.0, float(factor)))
        surfaces = getattr(self, "_overlay_surfaces", ())
        base_alphas = getattr(self, "_overlay_surface_alphas", ())
        last_alphas = getattr(self, "_overlay_last_fade_alphas", None)
        if not surfaces or len(base_alphas) != len(surfaces):
            return
        if last_alphas is None or len(last_alphas) != len(surfaces):
            last_alphas = self._overlay_last_fade_alphas = [None] * len(surfaces)
        for idx, ((window, canvas), base_alpha) in enumerate(zip(surfaces, base_alphas)):
            eff = max(0.05, min(1.0, round(base_alpha * self._overlay_fade_factor) / 100.0))
            if eff != last_alphas[idx]:
                last_alphas[idx] = eff
                try:
                    window.attributes("-alpha", eff)
                except tk.TclError:
                    pass
                _set_globe_rim_alpha(canvas, eff)

    def _show_overlay(self):
        if getattr(self, "_overlay_shown", False):
            return
        shapes = self._overlay_cache.get("linux_shapes", {})
        raised = False
        for window, canvas in self._overlay_surfaces:
            if window.winfo_viewable():
                continue
            window.deiconify()
            window.update_idletasks()
            window.lift()
            raised = True
            if sys.platform == "win32":
                make_click_through(window)
                _position_globe_rims(canvas)
            else:
                configure_linux_overlay(window)
                if canvas in shapes:
                    set_linux_overlay_shape(window, shapes[canvas])
        self._overlay_shown = True
        if raised and (notice := getattr(self, "_hotkey_toast", None)) is not None:
            notice[0].lift()

    def _check_overlay_incidents(self, incidents, cooldowns, render_pending):
        now = time.monotonic()
        if now < incidents.next_overlay_check:
            return
        incidents.next_overlay_check = now + 0.25
        missing = []
        if (render_pending or self.overlay_canvas is None or self._last_overlay_ver is None
                or not all(window.winfo_viewable() for window, _ in self._overlay_surfaces)):
            missing.append(("overlay_not_rendered", None))
            incidents.observe_overlay(now, missing)
            return

        alpha = self.settings["overlay_alpha"]
        if alpha["bars"]:
            values = self._values()
            hidden_bars = _hidden_live_bars(self.settings, values)
            canvas = self._overlay_cache["canvases"].get("bars")
            globes = {name: self._overlay_cache["bars"].get(anchor, {}) for anchor, members in
                      resource_globe_members(self.settings).items() for name in members.values()}
            names = (globes if self.settings["resource_display"] == "Globe" else
                     [name for side in ("left", "right") for name in _ordered_visible(self.settings, side)])
            for name in names:
                value = values.get(name, (None, None))
                if name in hidden_bars or None in value:
                    continue
                if name in globes:
                    globe = globes[name]
                    if (canvas is None or globe.get("last_values", {}).get(name) != value
                            or canvas.itemcget(globe["item"], "state") == "hidden"):
                        missing.append(("resource_globe_not_rendered", name))
                    continue
                info = self._overlay_cache["bars"].get(name)
                if (canvas is None or info is None or info.get("last_value") != value
                        or (info["last_state"][0] > 0
                            and canvas.itemcget(info["fill_id"], "state") == "hidden")
                        or ((text_id := info["text_id"]) is not None
                            and (canvas.itemcget(text_id, "state") == "hidden"
                                 or canvas.itemcget(text_id, "image") != str(info["label_photos"][text_id][1])))):
                    missing.append(("resource_bar_not_rendered", name))
        if self.settings["skills"]["enabled"] and alpha["skills"]:
            canvas = self._overlay_cache["canvases"].get("skills")
            for slot, step, text, glow in cooldowns:
                info = self._overlay_cache["skills"].get(slot)
                if (canvas is None or info is None
                        or (step and (not info.get("swipe_photo")
                                     or canvas.itemcget(info["cd_id"], "state") == "hidden"))
                        or (text and (canvas.itemcget(info["text"], "state") == "hidden"
                                     or canvas.itemcget(info["text"], "text") != text))
                        or (glow and (not info.get("glow_photo")
                                     or canvas.itemcget(info["glow_id"], "state") == "hidden"))):
                    missing.append(("cooldown_not_rendered", slot))
        incidents.observe_overlay(now, missing)

    def _hideout_button_photo(self, size, hover):
        cache = getattr(self, "_hideout_photos", None)
        if cache is None:
            cache = self._hideout_photos = {}
        key = (size, bool(hover))
        photo = cache.get(key)
        if photo is None and ImageTk is not None:
            image = _hideout_button_image(size, hover=bool(hover))
            if image is not None:
                photo = ImageTk.PhotoImage(image, master=_tk_master(getattr(self, "root", None)))
                cache[key] = photo
        return photo

    def _set_hideout_button_hover(self, hover):
        label = getattr(self, "_hideout_button_label", None)
        size = getattr(label, "_photo_size", None) if label is not None else None
        if not size:
            return
        photo = self._hideout_button_photo(size, hover)
        if photo is None:
            return
        try:
            label.configure(image=photo)
        except tk.TclError:
            pass

    def _on_hideout_button(self, _event=None):
        if getattr(self, "_hideout_command_busy", False):
            return
        self._hideout_command_busy = True
        game_window = getattr(self, "_hideout_game_window", None)
        threading.Thread(
            target=self._send_hideout_command, args=(game_window,), name="va-hideout", daemon=True,
        ).start()

    def _send_hideout_command(self, game_window):
        try:
            send_chat_command("/hideout", game_window=game_window)
        finally:
            self._hideout_command_busy = False

    def _hide_hideout_button(self, *, destroy=False):
        window = getattr(self, "_hideout_button", None)
        if window is None:
            return
        try:
            if destroy:
                window.destroy()
                self._hideout_button = None
                self._hideout_button_label = None
                self._hideout_button_place = None
            elif window.winfo_viewable():
                window.withdraw()
        except tk.TclError:
            self._hideout_button = None
            self._hideout_button_label = None

    def _sync_hideout_button(self, visible):
        if not visible or ImageTk is None:
            self._hide_hideout_button()
            return
        try:
            monitor = self._current_monitor()
        except (OSError, tk.TclError):
            self._hide_hideout_button()
            return
        if not monitor:
            self._hide_hideout_button()
            return
        sx = monitor["width"] / REFERENCE_SIZE[0]
        sy = monitor["height"] / REFERENCE_SIZE[1]
        size = max(16, round(_HIDEOUT_BUTTON_REF_SIZE * sy))
        x = int(monitor["left"] + round(_HIDEOUT_BUTTON_REF_X * sx))
        y = int(monitor["top"] + round(_HIDEOUT_BUTTON_REF_Y * sy))
        normal = self._hideout_button_photo(size, False)
        if normal is None:
            self._hide_hideout_button()
            return
        window = getattr(self, "_hideout_button", None)
        created = window is None
        if created:
            window = tk.Toplevel(self.root)
            window.withdraw()
            window.overrideredirect(True)
            try:
                window.attributes("-topmost", True)
                if sys.platform == "win32":
                    window.attributes("-transparentcolor", KEY)
            except tk.TclError:
                pass
            window.configure(bg=KEY)
            label = tk.Label(window, image=normal, bg=KEY, bd=0, highlightthickness=0, cursor="hand2")
            label.pack()
            label.bind("<Button-1>", self._on_hideout_button)
            label.bind("<Enter>", lambda _event: self._set_hideout_button_hover(True))
            label.bind("<Leave>", lambda _event: self._set_hideout_button_hover(False))
            self._hideout_button = window
            self._hideout_button_label = label
        else:
            label = self._hideout_button_label
        label._normal_photo = normal
        if getattr(label, "_photo_size", None) != size:
            try:
                label.configure(image=normal)
            except tk.TclError:
                self._hide_hideout_button(destroy=True)
                return
        label._photo_size = size
        place = (size, x, y)
        try:
            shown = bool(window.winfo_viewable())
        except tk.TclError:
            self._hide_hideout_button(destroy=True)
            return
        if created or not shown or getattr(self, "_hideout_button_place", None) != place:
            try:
                window.geometry(f"{size}x{size}+{x}+{y}")
                window.deiconify()
                window.attributes("-topmost", True)
                window.lift()
                window.update_idletasks()
                clip_round_overlay_button(window, size)
            except tk.TclError:
                self._hide_hideout_button(destroy=True)
                return
            self._hideout_button_place = place
        self._hideout_game_window = get_foreground_window()

    def _destroy_overlay(self):
        self._hide_hideout_button(destroy=True)
        self._dismiss_cooldown_modifier_input()
        for window, canvas in getattr(self, "_overlay_surfaces", ()):
            _clear_globe_rims(canvas)
            for attr in ("_overlay_frame_photos", "_effect_badge_photos", "_resource_wing_images"):
                if hasattr(canvas, attr):
                    delattr(canvas, attr)
            try:
                window.destroy()
            except tk.TclError:
                pass
        self._overlay_surfaces = []
        self.overlay = None
        self.overlay_canvas = None
        self._overlay_cache = {
            "ui_key": None, "layout_sig": None, "bars": {}, "skills": {}, "exerted": {}, "effects": {},
            "last_stats_ver": -1,
        }
        self._last_overlay_ver = None
        self._overlay_shown = False
        self._last_overlay_glow_phase = None

    def _hide_overlay(self):
        self._dismiss_cooldown_modifier_input()
        self._last_overlay_glow_phase = None
        if not getattr(self, "_overlay_shown", True):
            return
        for window, canvas in getattr(self, "_overlay_surfaces", ()):
            if window.winfo_viewable():
                for hwnd, _, _ in getattr(canvas, "_globe_rims", ()):
                    ctypes.windll.user32.ShowWindow(hwnd, 0)
                window.withdraw()
        self._overlay_shown = False

    def _render_effect_glows(self, phase):
        cache = self._overlay_cache
        active = False
        for module, items in cache.get("effect_modules", {}).items():
            active |= self._animate_canvas_effect_glows(cache["canvases"][module], items, phase)
        utility_canvas = cache.get("canvases", {}).get("utility")
        if utility_canvas is not None:
            active |= self._animate_utility_glows(utility_canvas, cache.get("charms"), cache.get("flasks"), phase)
            active |= self._animate_boss_cull_glow(utility_canvas, cache.get("boss_cull"), phase)
        return active

    def _effect_module(self, slot):
        group, _ = EFFECT_SLOT_GROUPS[slot]
        return self.settings[group].get("kind", group)

    def _current_monitor(self):
        if self._cached_monitor is not None:
            return self._cached_monitor
        if self.monitor_options:
            idx = max(0, min(int(self.settings.get("monitor", 1)) - 1, len(self.monitor_options) - 1))
            self._cached_monitor = self.monitor_options[idx]
            return self._cached_monitor
        with _open_mss() as capture:
            self._cached_monitor = self._selected_monitor(capture)
            return self._cached_monitor

    def _overlay_scene(self, monitor, hidden_bars=None, hidden_skills=None):
        sx = monitor["width"] / REFERENCE_SIZE[0]
        sy = monitor["height"] / REFERENCE_SIZE[1]
        if hidden_bars is None:
            hidden_bars = self._overlay_hidden_bars()
        if hidden_skills is None:
            hidden_skills = self._overlay_hidden_skills()
        bars, rows, slots, icons, _ = _editable_layout(
            self.settings, sx, sy, hidden_bars=hidden_bars, hidden_skills=hidden_skills
        )
        alpha = self.settings["overlay_alpha"]
        if not alpha["bars"]:
            bars = {}
        if not alpha["skills"]:
            rows, slots = {}, {}
        charms = {key: icons[key] for key in CHARM_SLOT_KEYS.values() if key in icons and alpha["utility"]}
        flasks = {key: icons[key] for key in FLASK_SLOT_KEYS.values() if key in icons and alpha["utility"]}
        effects = {key: rect for key, rect in icons.items()
                   if key in EFFECT_SLOT_GROUPS and alpha[self._effect_module(key)]}
        exerted_bars = {key: rect for key, rect in icons.items()
                        if key.startswith("exerted:") and alpha["skills"]}
        fuel_bars = {key: rect for key, rect in icons.items()
                     if key.startswith("fuel:") and alpha["skills"]}
        stack_bars = {key: rect for key, rect in icons.items()
                      if (parsed := parse_stack_bar_key(key)) is not None and alpha[parsed[0]]}
        boss_widgets = {key: icons[key] for key in ("boss_cull", "boss_debuffs") if key in icons and alpha["utility"]}
        left, top, right, bottom = 0, 0, 1, 1
        wings = divinity_wing_layout(self.settings, bars, sx, sy)
        globe_members = resource_globe_members(self.settings)
        for x, y, w, h in (*charms.values(), *flasks.values(), *exerted_bars.values(), *fuel_bars.values(),
                           *stack_bars.values(), *boss_widgets.values(), *(rect for _, rect in wings)):
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x + w), max(bottom, y + h)
        for name, (x, y, w, h) in bars.items():
            if name in globe_members:
                px, py = _globe_label_padding(self.root, self.settings, globe_members[name], sy, w)
            else:
                text_size = round(self.settings["bar_styles"][name]["size"] * sy)
                px = 0
                py = max(0, math.ceil((text_size * 1.4 - h) / 2)) if self.settings["show_text"] else 0
            left, top = min(left, x - px), min(top, y - py)
            right, bottom = max(right, x + w + px), max(bottom, y + h + py)
        for x, y, w, h in (*rows.values(), *slots.values()):
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x + w), max(bottom, y + h)
        for slot, (x, y, w, h) in effects.items():
            group, _ = EFFECT_SLOT_GROUPS[slot]
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x + w), max(bottom, y + h)
            cfg_effect = self.settings[group]
            if cfg_effect["show_cd_text"] and any(cfg_effect[field] for field in TIMER_TEXT_RANGES):
                font, dx, dy = self._effect_text_style(group, h)
                tx, ty = x + (w - 1) / 2 + dx, y + (h - 1) / 2 + dy
                pad_x = font.measure("00:00") / 2 + 3
                pad_y = font.metrics("linespace") / 2 + 2
                left, top = min(left, math.floor(tx - pad_x)), min(top, math.floor(ty - pad_y))
                right, bottom = max(right, math.ceil(tx + pad_x)), max(bottom, math.ceil(ty + pad_y))

        skill_cfg = self.settings["skills"]
        if slots and skill_cfg["show_cd_text"]:
            longest = max((slot.get("cooldown", 0) for slot in skill_cfg["slots"] if slot.get("enabled", True)), default=0)
            minutes = f"{math.ceil(longest / 60)}m" if longest >= 60 else ""
            cd_styles = {}
            for x, y, w, h in slots.values():
                if h not in cd_styles:
                    font, dx, dy = self._cd_text_style(h)
                    pad_x = math.ceil(max(font.measure("8.8"), font.measure(minutes)) / 2)
                    pad_y = math.ceil(font.metrics("linespace") / 2)
                    cd_styles[h] = (dx, dy, pad_x, pad_y)
                dx, dy, pad_x, pad_y = cd_styles[h]
                center_x, center_y = x + (w - 1) / 2 + dx, y + (h - 1) / 2 + dy
                left, top = min(left, math.floor(center_x - pad_x)), min(top, math.floor(center_y - pad_y))
                right = max(right, math.ceil(center_x + pad_x))
                bottom = max(bottom, math.ceil(center_y + pad_y))
        if slots and skill_cfg.get("show_key_text", True) and any(skill_cfg.get(field, 0) for field in KEY_TEXT_RANGES):
            for rect in slots.values():
                key_font, tx, ty, _ = self._skill_key_text_layout(rect)
                px = abs(key_font[1])
                pad_x, pad_y = math.ceil(px * 2.4), math.ceil(px * 1.1)
                left, top = min(left, math.floor(tx - pad_x)), min(top, math.floor(ty - pad_y))
                right, bottom = max(right, math.ceil(tx + pad_x)), max(bottom, math.ceil(ty + pad_y))
        if slots:
            for slot in skill_cfg["slots"]:
                sid = slot["id"]
                if sid in slots and is_warcry_skill(slot.get("name", "")):
                    if exerted_counter_config(self.settings, slot.get("name", ""))["mode"] == "Number":
                        _, sy0, _, sh0 = slots[sid]
                        top = min(top, sy0 - max(12, round(sh0 * 0.44)))

        return (sx, sy, bars, slots, effects, charms, flasks, exerted_bars, stack_bars, boss_widgets, fuel_bars,
                (left - 2, top - 2, right - left + 4, bottom - top + 4))

    def _apply_overlay_geometry(self):
        if self.overlay is None:
            return
        try:
            monitor = self._current_monitor()
            sx, sy, *_, bounds = self._overlay_scene(monitor)
            self._set_overlay_bounds(monitor, sx, sy, bounds)
        except (OSError, tk.TclError):
            pass

    def _set_overlay_bounds(self, monitor, sx, sy, bounds):
        left, top, width, height = bounds
        x = monitor["left"] + round(self.settings["center_x"] * sx) + left
        y = monitor["top"] + round(self.settings["frame_y"] * sy) + top
        for window, canvas in self._overlay_surfaces:
            window.geometry(f"{width}x{height}+{x}+{y}")
            canvas.configure(width=width, height=height)

    def _overlay_hidden_bars(self, values=None):
        return () if self.overlay_test_mode else _hidden_live_bars(self.settings, values or self._values())

    def _overlay_hidden_skills(self):
        return () if getattr(self, "overlay_test_mode", False) else _hidden_live_skills(self.settings)

    def _sample_resource_values(self):
        values = SAMPLE_VALUES.copy()
        globes = self.settings.get("resource_display") == "Globe"
        for name in ("life", "mana", "shield", "ward"):
            glow_key = RESOURCE_GLOW_KEYS.get(name)
            if (glow_key and self.settings.get(glow_key)) or (globes and self.settings.get(f"show_low_{name}_color", True)):
                _, maximum = values[name]
                values[name] = int(maximum * self.settings[f"low_{name}"] * 0.78), maximum
        for name in ("rage", "darkness", "valour"):
            glow_key = RESOURCE_GLOW_KEYS.get(name)
            if (glow_key and self.settings.get(glow_key)) or (globes and self.settings.get(f"show_full_{name}_color", True)):
                maximum = values[name][1]
                values[name] = maximum, maximum
        return values

    def _render_resource_bar_effects(self, phase):
        values = {}
        if any(self.settings.get(key) for key in RESOURCE_BORDER_GLOW_KEYS):
            values = self._sample_resource_values() if self.overlay_test_mode else self._values()
        cache = self._overlay_cache
        canvas = cache.get("canvases", {}).get("bars")
        glow = _animate_resource_glows(canvas, cache["bars"], values, self.settings, phase)
        textures = _animate_resource_textures(canvas, cache["bars"], time.monotonic(), glow_phase=phase)
        return glow or textures

    def _values(self):
        stale_after = max(2.5, float(self.settings.get("poll_delay", DEFAULT_POLL_DELAY)) * 3.5)
        now = time.monotonic()
        values = {}
        for name, stat in self.stats.items():
            if stat.cur is None or stat.max is None or stat.last_good <= 0 or now - stat.last_good > stale_after:
                values[name] = (None, None)
            else: values[name] = (stat.cur, stat.max)
        return values


    def _render_overlay_inplace(self, monitor, effect_views, hidden_bars, *, resource_values=None, hidden_skills=None):
        canvas = self.overlay_canvas
        if canvas is None:
            return
        if hidden_skills is None:
            hidden_skills = self._overlay_hidden_skills()
        cache = self._overlay_cache
        ui_key = (self._ui_dirty_counter, monitor["width"], monitor["height"], hidden_bars, hidden_skills)
        appearance_changed = cache["ui_key"] != ui_key
        if appearance_changed:
            cache["ui_key"] = ui_key
            sx, sy, bars, slots, effects, charms, flasks, exerted_bars, stack_bars, boss_widgets, fuel_bars, bounds = self._overlay_scene(
                monitor, hidden_bars, hidden_skills
            )
            left, top, width, height = bounds
            cfg = self.settings["skills"]
            flask_cfg = self.settings["flasks"]
            visible_slots = [slot for slot in cfg["slots"] if slot["id"] in slots]
            wings = divinity_wing_layout(self.settings, bars, sx, sy)
            globe_members = resource_globe_members(self.settings)
            plan = _overlay_layer_plan(self.settings)
            exerted_sig = tuple(
                (k, tuple(sorted(exerted_counter_config(self.settings, k).items())))
                for k, _ in active_warcry_skills(self.settings)
            )
            fuel_sig = tuple(
                (k, tuple(sorted(fuel_counter_config(self.settings, k).items())))
                for k, _ in active_fuel_skills(self.settings)
            )
            layout_sig = (
                plan,
                sx, sy, left, top, width, height, tuple(bars.items()), tuple(slots.items()), tuple(effects.items()),
                tuple(charms.items()), tuple(flasks.items()), tuple(exerted_bars.items()), exerted_sig,
                tuple(fuel_bars.items()), fuel_sig,
                tuple(stack_bars.items()), tuple(boss_widgets.items()),
                self.settings.get("boss_tracking", {}).get("cull_glow_color"),
                self.settings.get("boss_tracking", {}).get("cull_threshold"),
                flask_cfg.get("border"), flask_cfg.get("show_text"),
                flask_cfg.get("orientation"),
                wings, globe_members,
                tuple(overlay_theme(self.settings, module) for module in OVERLAY_THEME_MODULES),
                self.settings["show_text"], self.settings["low_life"], self.settings["low_mana"],
                tuple(self.settings["colors"].items()),
                tuple(tuple(self.settings["bar_styles"][name].items()) for name in dict.fromkeys(
                    (*bars, *(name for globe in globe_members.values() for name in globe.values())))),
                cfg["cd_text_size"], cfg["cd_text_x"], cfg["cd_text_y"],
                tuple(cfg.get(field, DEFAULT_KEY_TEXT[field]) for field in DEFAULT_KEY_TEXT),
                tuple((group, kind,
                       *(self.settings[group][field] for field in TIMER_TEXT_RANGES),
                       self.settings[group].get("badge_opacity", DEFAULT_BADGE_OPACITY),
                       self.settings[group].get("display_mode", "Icons"),
                       self.settings[group].get("bar_width", 180),
                       self.settings[group].get("bar_color", ""))
                      for group, kind in effect_bars(self.settings)),
                tuple((k, tuple(sorted(c.items()))) for k, _kind, _name, c in active_stack_bars(self.settings)),
                tuple((s["id"], s["key"], s["name"], s["icon"]) for s in visible_slots),
            )
            if cache["layout_sig"] != layout_sig:
                for _, canvas in self._overlay_surfaces:
                    _clear_globe_rims(canvas)
                canvases = cache["canvases"] = self._sync_overlay_surfaces(plan)
                self._set_overlay_bounds(monitor, sx, sy, bounds)
                static_shapes = cache["shape_static"] = {canvas: [] for _, canvas in self._overlay_surfaces}
                for canvas in static_shapes:
                    canvas.delete("all")
                cache["layout_sig"] = layout_sig
                cache["bars"], cache["skills"], cache["exerted"], cache["fuel"], cache["stack_bars"], cache["effects"] = {}, {}, {}, {}, {}, {}
                cache["linux_shapes"] = {}
                bar_canvas = canvases.get("bars")
                if bar_canvas is not None:
                    _draw_divinity_wings(bar_canvas, wings, -left, -top)
                    static_shapes[bar_canvas].extend((wx - left, wy - top, ww, wh) for _, (wx, wy, ww, wh) in wings)
                    for name, (x, y, w, h) in bars.items():
                        rect = x - left, y - top, w, h
                        info = cache["bars"][name] = _create_resource_bar(bar_canvas, name, rect, self.settings, sx, sy)
                        if info.get("globe"):
                            static_shapes[bar_canvas].extend(info["shape"])
                            continue
                        text_size = round(self.settings["bar_styles"][name]["size"] * sy)
                        pad = max(0, math.ceil((text_size * 1.4 - h) / 2)) if self.settings["show_text"] else 0
                        static_shapes[bar_canvas].append((rect[0], rect[1] - pad, rect[2], rect[3] + 2 * pad))
                    _position_globe_rims(bar_canvas)
                skill_canvas = canvases.get("skills")
                for slot in visible_slots:
                    x, y, w, h = slots[slot["id"]]
                    rect = x - left, y - top, w, h
                    cache["skills"][slot["id"]] = self._create_skill_slot(skill_canvas, slot, rect)
                    static_shapes[skill_canvas].append(rect)
                    slot_name = slot.get("name", "")
                    if is_warcry_skill(slot_name) and exerted_counter_config(self.settings, slot_name)["mode"] == "Number":
                        num_h = max(12, round(h * 0.44))
                        static_shapes[skill_canvas].append((rect[0], rect[1] - num_h, rect[2], num_h))
                if skill_canvas is not None:
                    for key, (x, y, w, h) in exerted_bars.items():
                        rect = x - left, y - top, w, h
                        cache["exerted"][key] = self._create_exerted_bar(skill_canvas, key[8:], rect, self.settings, sx, sy)
                        static_shapes[skill_canvas].append(rect)
                    for key, (x, y, w, h) in fuel_bars.items():
                        rect = x - left, y - top, w, h
                        cache["fuel"][key] = self._create_fuel_bar(skill_canvas, key[5:], rect, self.settings, sx, sy)
                        static_shapes[skill_canvas].append(rect)
                stack_meta = {key: (kind, name, cfg) for key, kind, name, cfg in active_stack_bars(self.settings)}
                for key, (x, y, w, h) in stack_bars.items():
                    meta = stack_meta.get(key)
                    if meta is None:
                        continue
                    kind, name, sb_cfg = meta
                    sb_canvas = canvases.get(kind)
                    if sb_canvas is not None:
                        rect = x - left, y - top, w, h
                        cache["stack_bars"][key] = (
                            sb_canvas,
                            self._create_stack_bar(sb_canvas, key, kind, name, sb_cfg, rect, self.settings),
                        )
                        static_shapes[sb_canvas].append(rect)
                effect_modules = cache["effect_modules"] = {}
                for slot, (x, y, w, h) in effects.items():
                    module = self._effect_module(slot)
                    info = self._create_effect_slot(canvases[module], (x - left, y - top, w, h), slot)
                    cache["effects"][slot] = info
                    effect_modules.setdefault(module, {})[slot] = info
                utility_canvas = canvases.get("utility")
                cache["charms"] = self._create_charm_slots(utility_canvas, charms, -left, -top)
                cache["flasks"] = self._create_flask_bars(utility_canvas, flasks, -left, -top, sx, sy)
                cache["boss_cull"] = self._create_boss_cull_badge(utility_canvas, boss_widgets.get("boss_cull"), -left, -top)
                cache["boss_debuffs"] = self._create_boss_debuff_row(utility_canvas, boss_widgets.get("boss_debuffs"), -left, -top)
                cache["shape_charms"] = tuple((x - left, y - top, w, h) for x, y, w, h in charms.values())
                cache["shape_flasks"] = tuple(
                    (flasks[key][0] - left, flasks[key][1] - top, flasks[key][2], flasks[key][3])
                    for key in FLASK_SLOT_KEYS.values() if key in flasks
                )
                for canvas in static_shapes:
                    canvas.tag_raise("cooldown_text")
                    canvas.tag_raise("exerted_number")
                    canvas.tag_raise("effect_timer")

        canvases = cache["canvases"]
        globe_values_changed = resource_values is not None and any(
            resource_values.get(name) != view["last_values"].get(name)
            for view in cache["bars"].values() if view.get("globe") for name in view["masks"]
        )
        if (appearance_changed or cache["last_stats_ver"] != self._stats_version
                or self.overlay_test_mode or globe_values_changed):
            cache["last_stats_ver"] = self._stats_version
            values = self._sample_resource_values() if self.overlay_test_mode else (resource_values or self._values())
            for name, info in cache["bars"].items():
                _update_resource_bar(canvases["bars"], name, info, values, self.settings)

        now = time.monotonic()
        exerted_by_skill, exerted_by_slot = (
            self._sample_exerted_counts() if self.overlay_test_mode else self._live_exerted_counts()
        )
        skill_canvas = canvases.get("skills")
        perf_mon = getattr(self, "perf_monitor", None)
        rendered_cooldowns = {}
        for slot in self.settings["skills"]["slots"]:
            info = cache["skills"].get(slot["id"])
            if info is not None and skill_canvas is not None:
                view = self._sample_cooldown(slot, now) if self.overlay_test_mode else self._slot_cd_view(slot, now)
                count = self._sample_ammo_count(slot) if self.overlay_test_mode else self._slot_ammo_count(slot)
                dimmed = False if self.overlay_test_mode else self._glory_dimmed(slot["id"])
                glory_pct = self._sample_glory_percent(slot) if self.overlay_test_mode else self._glory_percent(slot)
                slot_name = slot.get("name", "")
                show_num = is_warcry_skill(slot_name) and exerted_counter_config(self.settings, slot_name)["mode"] == "Number"
                ex_val = exerted_by_slot.get(slot["id"]) if show_num else None
                active_icon = None if self.overlay_test_mode else self._slot_active_icon_path(slot)
                c_layout = self._slot_counter_layout(info["rect"], slot)
                self._update_skill_slot(skill_canvas, info, view, count, dimmed=dimmed,
                                        glow_style=self._skill_glow_style(slot), exerted=ex_val,
                                        glory_percent=glory_pct, active_icon_path=active_icon,
                                        counter_layout=c_layout)
                if perf_mon is not None and view and not self.overlay_test_mode:
                    swipe, text, glow = view
                    rendered_cooldowns[slot["id"]] = [bool(swipe), bool(text), bool(glow)]
        previous_cooldowns = getattr(self, "_last_rendered_cooldowns", {})
        if perf_mon is not None and rendered_cooldowns != previous_cooldowns:
            self._last_rendered_cooldowns = rendered_cooldowns
            perf_mon.record_event("skill_render", "Rendered cooldown indicators changed",
                                  slots=rendered_cooldowns, cleared=sorted(previous_cooldowns.keys() - rendered_cooldowns.keys()))
        if skill_canvas is not None:
            for key, info in cache.get("exerted", {}).items():
                self._update_exerted_bar(skill_canvas, info, exerted_by_skill.get(key[8:], 0))
            if cache.get("fuel"):
                fuel_by_skill = self._sample_fuel_percents() if self.overlay_test_mode else self._live_fuel_percents()
                for key, info in cache["fuel"].items():
                    self._update_fuel_bar(skill_canvas, info, fuel_by_skill.get(key[5:], 0))
        if cache.get("stack_bars"):
            stack_counts = self._sample_stack_bar_counts() if self.overlay_test_mode else self._live_stack_bar_counts()
            for key, (sb_canvas, info) in cache["stack_bars"].items():
                self._update_exerted_bar(sb_canvas, info, stack_counts.get(key, 0))
        for module, items in cache["effect_modules"].items():
            self._update_effect_slots(canvases[module], items, effect_views)
        charm_views = sample_charms() if self.overlay_test_mode else self._charm_views
        flask_views = sample_flasks() if self.overlay_test_mode else self._flask_views
        utility_canvas = canvases.get("utility")
        self._update_charm_slots(utility_canvas, cache["charms"], charm_views)
        self._update_flask_bars(utility_canvas, cache["flasks"], flask_views)
        boss_cull_pct = (
            float(self.settings.get("boss_tracking", {}).get("cull_threshold", 10))
            if self.overlay_test_mode else getattr(self, "_boss_cull_view", None)
        )
        boss_debuff_views = (
            self._sample_boss_debuffs() if self.overlay_test_mode else getattr(self, "_boss_debuff_views", ())
        )
        self._update_boss_cull_badge(utility_canvas, cache.get("boss_cull"), boss_cull_pct)
        self._update_boss_debuff_row(utility_canvas, cache.get("boss_debuffs"), boss_debuff_views)

        if sys.platform != "win32":
            shapes = {canvas: list(rects) for canvas, rects in cache["shape_static"].items()}
            if bar_canvas := canvases.get("bars"):
                for info in cache["bars"].values():
                    shapes[bar_canvas].extend(info.get("text_shapes", {}).values())
            for slot, _ in effect_views:
                if slot in cache["effects"]:
                    shapes[canvases[self._effect_module(slot)]].append(cache["effects"][slot]["rect"])
            if utility_canvas is not None:
                shapes[utility_canvas].extend(
                    rect for rect, view in zip(cache["shape_charms"], charm_views) if view is not None
                )
                shapes[utility_canvas].extend(
                    rect for rect, view in zip(cache["shape_flasks"], flask_views) if view is not None
                )
                if cache.get("boss_cull") is not None and boss_cull_pct is not None:
                    shapes[utility_canvas].append(cache["boss_cull"]["rect"])
                if cache.get("boss_debuffs") is not None and boss_debuff_views:
                    shapes[utility_canvas].append(cache["boss_debuffs"]["rect"])
            for window, canvas in self._overlay_surfaces:
                shape = tuple(shapes[canvas])
                if shape != cache["linux_shapes"].get(canvas):
                    cache["linux_shapes"][canvas] = shape
                    set_linux_overlay_shape(window, shape)

    def _slot_ammo_count(self, slot):
        # Bright strokes in Fortifying Cry's icon can resemble an outlined ammo count.
        if _skill_name_key(slot.get("name", "")) == "fortifying cry":
            return None
        return self._skill_counts.get(slot["id"])
