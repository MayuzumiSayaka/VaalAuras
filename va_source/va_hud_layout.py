"""HUD geometry shared by the preview, layout editor, and live overlay."""

from va_config import (
    BAR_GAP_Y,
    BAR_LABELS,
    BAR_W,
    CHARM_SLOT_KEYS,
    DEFAULT_EFFECT_ICONS_PER_ROW,
    EFFECT_BAR_OFFSET,
    DEFAULT_SETTINGS,
    DOCK_GAP,
    EFFECT_SLOT_GROUPS,
    EFFECT_SLOT_KEYS,
    FLASK_SLOT_KEYS,
    ICON_SLOT_GROUPS,
    ICON_SLOT_KEYS,
    OVERLAY_GRAPHICS,
    REFERENCE_SIZE,
    RESOURCE_ORNAMENT_BARS,
    RESOURCE_GLOBE_TRIM,
    RESOURCE_GLOBE_ARC_HEIGHT,
    SIDE_ORDER,
    CUSTOM_EFFECT_BARS,
    DEFAULT_EFFECT_BAR_WIDTH,
    active_stack_bars,
    effect_bars,
    exerted_bar_configs,
    exerted_bar_key,
    exerted_counter_config,
    fuel_bar_configs,
    fuel_bar_key,
    is_warcry_skill,
    overlay_theme,
    parse_stack_bar_key,
    resource_globe_members,
)
from va_debuff_rules import DEBUFF_SLOTS
from va_layout_anchors import (
    SNAP_ROLES, active_anchor_link, active_anchor_role, anchor_link, depends_on, move_anchor_group,
    resolve_positions, snap_edge_position,
)


def _layout_selection_group(key):
    if key in BAR_LABELS:
        return "bars"
    if key.startswith(("row:", "skill:", "exerted:", "fuel:")):
        return "skills"
    if key in ("boss_cull", "boss_debuffs"):
        return "utility"
    parsed_stack = parse_stack_bar_key(key)
    if parsed_stack is not None:
        return parsed_stack[0]
    return ICON_SLOT_GROUPS.get(key, ("", ""))[0]


def _toggle_layout_selection(selected, visible, key):
    group = _layout_selection_group(key)
    if not group:
        return tuple(selected)
    members = tuple(name for name in visible if _layout_selection_group(name) == group)
    remaining = tuple(name for name in selected if name not in members)
    if all(name in selected for name in members):
        return remaining
    return remaining + tuple(name for name in members if name != key) + (key,)


def _unselected_icon_followers(selected, parents, anchors):
    """Find automatic siblings to hold in place when a selected lead slot moves."""
    followers = []
    for keys in ICON_SLOT_KEYS.values():
        first = next(iter(keys.values()))
        if first in selected:
            followers.extend(key for key in keys.values()
                             if parents.get(key) == first and key not in selected and key not in anchors)
    return tuple(followers)


def _move_layout_group(selected, rects, anchors, parents, screen, dx, dy, *, sx=1.0, sy=1.0,
                       snap_key=None, guides=(None, None)):
    if len(selected) != 1 or not any(guide is not None and guide.edge is not None for guide in guides):
        snap_key = None
    if not (dx or dy or snap_key):
        return {}
    held = {key: {"primary": anchor_link(rects[key], screen, sx=sx, sy=sy)}
            for key in _unselected_icon_followers(selected, parents, anchors) if key in rects}
    moved = move_anchor_group(selected, rects, {**anchors, **held}, parents, screen, dx, dy,
                              sx=sx, sy=sy, snap_key=snap_key, guides=guides)
    return {**held, **moved}


def _charm_parent(bars):
    if "life" in bars:
        return "life"
    return max((name for name in SIDE_ORDER["left"] if name in bars),
               key=lambda name: bars[name][1] + bars[name][3], default=None)


def _flask_parent(bars):
    if "life" in bars:
        return "life"
    return min((name for name in SIDE_ORDER["left"] if name in bars),
               key=lambda name: bars[name][1], default=None)


def _flask_slots(settings, bars, sx=1.0, sy=1.0, moving=None, draft=None):
    if not settings.get("show_flasks", True):
        return {}
    cfg = settings.get("flasks", DEFAULT_SETTINGS["flasks"])
    horizontal = cfg.get("orientation") == "Horizontal"
    slot_sizes = cfg.get("slot_sizes") or {}

    def flask_dims(slot):
        ov = slot_sizes.get(slot)
        ov = ov if isinstance(ov, dict) else {}
        raw_w = ov.get("width", cfg["width"])
        raw_h = ov.get("height", cfg["height"])
        w = max(16 if horizontal else 6, round((raw_h if horizontal else raw_w) * sx))
        h = max(6 if horizontal else 16, round((raw_w if horizontal else raw_h) * sy))
        return w, h

    dims = {slot: flask_dims(slot) for slot in FLASK_SLOT_KEYS}
    gap_px = round(cfg["gap"] * (sy if horizontal else sx))
    row_width = (max(w for w, _ in dims.values()) if horizontal
                 else sum(w for w, _ in dims.values()) + gap_px * (len(dims) - 1))
    row_height = (sum(h for _, h in dims.values()) + gap_px * (len(dims) - 1) if horizontal
                  else max(h for _, h in dims.values()))
    positions = cfg["positions"]
    if moving in FLASK_SLOT_KEYS.values() and draft is not None:
        positions = {**positions, ICON_SLOT_GROUPS[moving][1]: draft}
    if "life" in positions:
        x = round(positions["life"]["x"] * sx)
        y = round(positions["life"]["y"] * sy)
    else:
        left_bars = [bars[name] for name in SIDE_ORDER["left"] if name in bars]
        pad = max(4, round(6 * sx))
        if (overlay_theme(settings, "bars") == "Divinity"
                and settings.get("show_divinity_wings", True)
                and "life" in bars and settings.get("resource_display") != "Globe"):
            wing_h = round(bars["life"][3] * 1.48)
            wing_w = round(wing_h * .82)
            wing_out = wing_w - round(wing_w * .12)
            pad = max(pad, wing_out + max(4, round(6 * sx)))
        if left_bars:
            bar_left = min(rect[0] for rect in left_bars)
            bar_top = min(rect[1] for rect in left_bars)
            bar_bottom = max(rect[1] + rect[3] for rect in left_bars)
            x = bar_left - pad - row_width
            y = round((bar_top + bar_bottom - row_height) / 2)
        else:
            fallback_left = -round((BAR_W + settings.get("gap", DEFAULT_SETTINGS["gap"]) / 2) * sx)
            x = fallback_left - pad - row_width
            y = 0
    slots = {}
    cx, cy = x, y
    for slot, key in FLASK_SLOT_KEYS.items():
        fw, fh = dims[slot]
        position = positions.get(slot)
        sx0, sy0 = ((round(position["x"] * sx), round(position["y"] * sy))
                    if position is not None else (cx, cy))
        slots[key] = (sx0, sy0, fw, fh)
        if horizontal:
            cy += fh + gap_px
        else:
            cx += fw + gap_px
    return slots


def _charm_slots(settings, bars, sx=1.0, sy=1.0, moving=None, draft=None):
    if not settings.get("show_charms", True):
        return {}
    cfg = settings.get("charms", DEFAULT_SETTINGS["charms"])
    slot_sizes = cfg.get("slot_sizes") or {}
    base_size = cfg["slot_size"]
    sizes = {slot: max(14, round(slot_sizes.get(slot, base_size) * sy)) for slot in CHARM_SLOT_KEYS}
    gap_px = round(cfg["gap"] * sx)
    total_w = sum(sizes.values()) + gap_px * (len(CHARM_SLOT_KEYS) - 1)
    max_h = max(sizes.values())
    positions = cfg["positions"]
    if moving in CHARM_SLOT_KEYS.values() and draft is not None:
        positions = {**positions, ICON_SLOT_GROUPS[moving][1]: draft}
    if "1" in positions:
        x = round(positions["1"]["x"] * sx)
        y = round(positions["1"]["y"] * sy)
    else:
        fallback = (-round((BAR_W + settings.get("gap", DEFAULT_SETTINGS["gap"]) / 2) * sx), 0, 0, 0)
        x, y, _, height = bars.get(_charm_parent(bars), fallback)
        padding = max(2, round(3 * sy))
        right = x + total_w
        y += height + padding
        # Clear any resource docked directly below Life before adding the row.
        for ox, oy, ow, oh in sorted(bars.values(), key=lambda rect: rect[1]):
            if x < ox + ow and right > ox and oy < y + max_h and y < oy + oh + padding:
                y = oy + oh + padding
    slots = {}
    cx = x
    for slot, key in CHARM_SLOT_KEYS.items():
        size = sizes[slot]
        position = positions.get(slot)
        sx0, sy0 = ((round(position["x"] * sx), round(position["y"] * sy))
                    if position is not None else (cx, y))
        slots[key] = (sx0, sy0, size, size)
        cx += size + gap_px
    return slots


def _ordered_visible(settings, side):
    key = "bar_order_left" if side == "left" else "bar_order_right"
    order = settings.get(key, list(SIDE_ORDER[side]))
    valid = [name for name in order if name in SIDE_ORDER[side]]
    for name in SIDE_ORDER[side]:
        if name not in valid: valid.append(name)
    visibility = settings.get("bar_visibility", {})
    return [name for name in valid if visibility.get(name, name != "spirit")]

def _bar_parents(positions, visible):
    parents = {}
    for name in visible:
        target = positions.get(name, {}).get("bar")
        if target not in visible:
            continue
        ancestor = target
        while ancestor in parents:
            ancestor = parents[ancestor]
        if ancestor != name:
            parents[name] = target
    return parents


def _free_hud_position(x, y, width=None):
    placement = {"x": max(-1920, min(1920, x)), "y": max(-1080, min(1080, y))}
    if width is not None and width != BAR_W:
        placement["width"] = max(1, min(1920, width))
    return placement


def divinity_wing_layout(settings, bars, sx=1.0, sy=1.0, *, origin=(0, 0), available_themes=OVERLAY_GRAPHICS):
    """Fit one wing to the outside edge of each visible Life or Mana bar."""
    if (settings.get("resource_display") == "Globe"
            or overlay_theme(settings, "bars", available=available_themes) != "Divinity"
            or not settings.get("show_divinity_wings", True)):
        return ()

    center_x, center_y = origin
    screen_left = center_x - round(settings["center_x"] * sx)
    screen_top = center_y - round(settings["frame_y"] * sy)
    screen_right = screen_left + round(REFERENCE_SIZE[0] * sx)

    wings = []
    for name in RESOURCE_ORNAMENT_BARS:
        if name not in bars:
            continue
        x, y, w, h = bars[name]
        bottom = y + h
        wing_height = min(round(h * 1.48), bottom - screen_top)
        wing_width = round(wing_height * .82)
        left_room, right_room = x - screen_left, screen_right - x - w
        on_left = x + w / 2 < center_x
        room, alternate = (left_room, right_room) if on_left else (right_room, left_room)
        if room < wing_width * .88 and alternate > room:
            on_left, room = not on_left, alternate
        wing_width = min(wing_width, int(room / .88))
        if min(wing_width, wing_height) < 4:
            continue
        overlap = round(wing_width * .12)
        if on_left:
            wings.append(("wing_left", (x - wing_width + overlap, bottom - wing_height, wing_width, wing_height)))
        else:
            wings.append(("wing_right", (x + w - overlap, bottom - wing_height, wing_width, wing_height)))
    return tuple(wings)


def _hidden_live_bars(settings, values):
    if settings.get("resource_display") == "Globe":
        return ()
    hidden = ("valour",) if values.get("valour", (None, None))[1] in (None, 0) else ()
    if settings["bar_visibility"].get("corrupted blood") and not values.get("corrupted blood", (None,))[0]:
        hidden += ("corrupted blood",)
    if values["darkness"][1] in (None, 0):
        return (*hidden, "darkness")
    if settings["bar_visibility"]["darkness"] and values["rage"][1] in (None, 0):
        return (*hidden, "rage")
    return hidden


def _hidden_live_skills(settings):
    return tuple(
        slot["id"]
        for slot in settings["skills"]["slots"]
        if slot.get("enabled", True)
        and not (slot.get("name") or "").strip()
        and not (slot.get("icon") or "").strip()
    )


def _hud_layout(settings, sx=1.0, sy=1.0, moving=None, draft=None, hidden_bars=(), hidden_skills=()):
    """Return bar, skill-row and slot geometry relative to the overlay anchor."""
    bars, rows, slots = {}, {}, {}
    positions = settings["bar_positions"]
    if draft is not None:
        positions = {**positions, moving: draft}

    stacks = {side: _ordered_visible(settings, side) for side in SIDE_ORDER}
    globes = resource_globe_members(settings)
    if settings.get("resource_display") == "Globe":
        stacks = {"left": ["life"] if "life" in globes else [], "right": ["mana"] if "mana" in globes else []}
    globe_overrides = settings.get("resource_globe_sizes") or {}
    base_globe_size = settings.get("resource_globe_size", DEFAULT_SETTINGS["resource_globe_size"])
    globe_scale = min(sx, sy)

    def globe_metrics(name):
        raw = globe_overrides.get(name, base_globe_size)
        size = max(8, round(raw * globe_scale))
        return size, size + 2 * round(size * RESOURCE_GLOBE_TRIM)

    visible = [name for stack in stacks.values() for name in stack if name not in hidden_bars]
    parents = _bar_parents(positions, visible)

    if moving is not None and draft is None:
        # A dragged bar and its attached bars are excluded as snap targets.
        excluded = {moving}
        followers = [moving]
        while followers:
            target = followers.pop()
            children = [name for name, parent in parents.items() if parent == target]
            excluded.update(children)
            followers.extend(children)
        visible = [name for name in visible if name not in excluded]

    bar_w = max(1, round(BAR_W * sx))
    gap = settings["gap"]
    bar_gap = max(1, round(BAR_GAP_Y * sy))
    dock_gap = max(1, round(DOCK_GAP * sy))

    def height(name):
        if name in globes:
            gsize, gextent = globe_metrics(name)
            arcs = sum(pos in globes[name] for pos in ("top", "bottom"))
            return gextent + arcs * round(gsize * RESOURCE_GLOBE_ARC_HEIGHT)
        return max(3, round(settings["bar_styles"][name]["height"] * sy))

    def fixed_width(name):
        if name in globes:
            return globe_metrics(name)[1]
        width = settings["bar_styles"][name]["fixed_width"]
        return max(1, round(width * sx)) if width else 0

    cfg = settings["skills"]
    groups = {}
    if cfg["enabled"]:
        for slot in cfg["slots"]:
            if slot.get("enabled", True) and slot["id"] not in hidden_skills:
                groups.setdefault(slot["row"], []).append(slot)

    bar_docks, row_docks = {}, {}
    for name in sorted(visible, key=lambda name: positions.get(name, {}).get("rank", 0)):
        placement = positions.get(name, {})
        if name in parents:
            bar_docks.setdefault((parents[name], placement["edge"]), []).append(name)
        elif placement.get("row") in groups:
            row_docks.setdefault((placement["row"], placement["edge"]), []).append(name)

    def above_height(name):
        return sum(cluster_height(child) + bar_gap for child in bar_docks.get((name, "above"), ()))

    def cluster_height(name):
        return above_height(name) + height(name) + sum(
            cluster_height(child) + bar_gap for child in bar_docks.get((name, "below"), ())
        )

    def place(name, x, y, width):
        if own_width := fixed_width(name):
            x += (width - own_width) // 2
            width = own_width
        for child in bar_docks.get((name, "above"), ()):
            y = place(child, x, y, width) + bar_gap
        h = height(name)
        bars[name] = (x, y, width, h)
        y += h
        for child in bar_docks.get((name, "below"), ()):
            y = place(child, x, y + bar_gap, width)
        return y

    for side, x in (("left", -round((BAR_W + gap / 2) * sx)), ("right", round(gap / 2 * sx))):
        y = 0
        first = True
        for name in stacks[side]:
            placement = positions.get(name, {})
            if name not in visible or name in parents or "x" in placement or placement.get("row") in groups:
                continue
            if first:
                y -= above_height(name)
                first = False
            width = fixed_width(name) or bar_w
            bar_x = x + bar_w - width if side == "left" else x
            if name == "mana" and name in globes:
                # Align the stock right globe with the stock Life position.
                bar_x = x + bar_w - width
                y += round(DEFAULT_SETTINGS["bar_positions"]["life"]["y"] * sy)
            y = place(name, bar_x, y, width) + bar_gap

    scale = min(sx, sy)
    base_skill_size = cfg["slot_size"]
    skill_slot_sizes = cfg.get("slot_sizes") or {}
    slot_gap = round(cfg["gap"] * scale)
    y = 0
    for index, (row, members) in enumerate(sorted(groups.items())):
        member_sizes = [max(8, round(skill_slot_sizes.get(slot["id"], base_skill_size) * scale)) for slot in members]
        width = sum(member_sizes) + (len(members) - 1) * slot_gap
        row_h = max(member_sizes)
        x = -(width // 2)
        above = row_docks.get((row, "above"), ())
        below = row_docks.get((row, "below"), ())
        if above:
            above_space = sum(cluster_height(name) + bar_gap for name in above) - bar_gap + dock_gap
            if index:
                y += above_space
            top = y - above_space
            for name in above:
                top = place(name, x, top, width) + bar_gap

        rows[row] = (x, y, width, row_h)
        cursor_x = x
        for slot, slot_sz in zip(members, member_sizes):
            slots[slot["id"]] = (cursor_x, y + (row_h - slot_sz) // 2, slot_sz, slot_sz)
            cursor_x += slot_sz + slot_gap
        y += row_h
        spacing = dock_gap
        for name in below:
            y = place(name, x, y + spacing, width)
            spacing = bar_gap
        y += slot_gap

    for name in visible:
        placement = positions.get(name, {})
        if "x" in placement:
            x, y = round(placement["x"] * sx), round(placement["y"] * sy)
            width = fixed_width(name) or max(1, round(placement.get("width", BAR_W) * sx))
            place(name, x, y - above_height(name), width)
    return bars, rows, slots


def _effect_row_layout(settings, bars, group, side, sx, sy, moving, draft):
    cfg = settings[group]
    if not cfg["enabled"]:
        return {}
    scale = min(sx, sy)
    base_size = cfg["slot_size"]
    slot_sizes = cfg.get("slot_sizes") or {}
    bar_widths = cfg.get("bar_widths") or {}
    is_bars = cfg.get("display_mode") == "Bars"
    base_bar_w = cfg.get("bar_width", DEFAULT_EFFECT_BAR_WIDTH)
    col_gap = round(cfg["column_gap"] * scale)
    row_gap = round(cfg["row_gap"] * scale)
    active_slots = DEBUFF_SLOTS[:cfg["slot_count"]]

    def slot_dims(slot):
        s_px = max(8, round(slot_sizes.get(slot, base_size) * scale))
        if is_bars:
            bw = bar_widths.get(slot, base_bar_w)
            return max(s_px + round(40 * scale), round(bw * sx)), s_px
        return s_px, s_px

    dims = {slot: slot_dims(slot) for slot in active_slots}
    first = DEBUFF_SLOTS[0]
    first_w, first_h = dims[first]
    side_bars = (bars[name] for name in SIDE_ORDER[side] if name in bars)
    fallback_x = -(BAR_W + settings["gap"] / 2) if side == "left" else settings["gap"] / 2
    fallback = (round(fallback_x * sx), 0, round(BAR_W * sx), 0)
    left, top, width, _ = min(side_bars, key=lambda rect: rect[1], default=fallback)
    direction = 1 if side == "left" else -1
    origin_x = left if side == "left" else left + width - first_w
    origin_y = top - first_h - round(EFFECT_BAR_OFFSET * sy)
    if group in CUSTOM_EFFECT_BARS:
        column, row = divmod(CUSTOM_EFFECT_BARS.index(group), 3)
        origin_x += direction * round(column * 200 * sx)
        origin_y -= round((110 + row * 140) * sy)
    positions = cfg["positions"]
    if moving in EFFECT_SLOT_KEYS[group].values() and draft is not None:
        positions = {**positions, EFFECT_SLOT_GROUPS[moving][1]: draft}
    if first in positions:
        origin_x = round(positions[first]["x"] * sx)
        origin_y = round(positions[first]["y"] * sy)

    per_row = max(1, cfg.get("icons_per_row", DEFAULT_EFFECT_ICONS_PER_ROW))
    slots = {}
    row_bottom = origin_y + first_h
    for row_start in range(0, len(active_slots), per_row):
        row_slots = active_slots[row_start:row_start + per_row]
        row_h = max(dims[slot][1] for slot in row_slots)
        cursor_x = origin_x if direction > 0 else origin_x + first_w
        for slot in row_slots:
            key = EFFECT_SLOT_KEYS[group][slot]
            sw, sh = dims[slot]
            position = positions.get(slot)
            if position is not None:
                x, y = round(position["x"] * sx), round(position["y"] * sy)
            else:
                x = cursor_x if direction > 0 else cursor_x - sw
                y = row_bottom - sh
            slots[key] = (x, y, sw, sh)
            cursor_x += direction * (sw + col_gap)
        row_bottom -= row_h + row_gap
    return slots


def _stack_bar_slots(settings, bars, sx=1.0, sy=1.0):
    """Place one segmented stack/charge bar per configured buff/debuff stack_bar rule."""
    entries = active_stack_bars(settings)
    if not entries:
        return {}
    cursors = {}
    bar_gap = max(2, round(6 * sy))
    result = {}
    for key, kind, _name, cfg in entries:
        side = "left" if kind == "buffs" else "right"
        bar_w = max(40, round(cfg["width"] * sx))
        bar_h = max(6, round(cfg["height"] * sy))
        if side not in cursors:
            side_bars = [bars[name] for name in SIDE_ORDER[side] if name in bars]
            fallback_x = -(BAR_W + settings["gap"] / 2) if side == "left" else settings["gap"] / 2
            left, top, width, _ = min(side_bars, key=lambda r: r[1],
                                      default=(round(fallback_x * sx), 0, round(BAR_W * sx), 0))
            origin_x = left if side == "left" else left + width - bar_w
            cursors[side] = [origin_x, top - round(54 * sy)]
        ox, cy = cursors[side]
        by = cy - bar_h
        result[key] = (ox, by, bar_w, bar_h)
        cursors[side][1] = by - bar_gap
    return result


def _exerted_bar_slots(settings, rows, slots, sx=1.0, sy=1.0):
    """Place one Exerted Attack Counter bar per active Warcry skill using Bar mode above the CDM."""
    cfg = settings.get("skills", {})
    if not cfg.get("enabled", True) or not slots:
        return {}
    bar_skills = exerted_bar_configs(settings)
    if not bar_skills:
        return {}
    cdm_left = min(rect[0] for rect in slots.values())
    cdm_right = max(rect[0] + rect[2] for rect in slots.values())
    cdm_top = min(rect[1] for rect in slots.values())
    cdm_width = max(8, cdm_right - cdm_left)
    cdm_cx = (cdm_left + cdm_right) / 2.0

    top_row = min(rows) if rows else min(
        (slot["row"] for slot in cfg.get("slots", ()) if slot["id"] in slots),
        default=0,
    )
    has_top_number = any(
        slot["id"] in slots
        and slot["row"] == top_row
        and is_warcry_skill(slot.get("name", ""))
        and exerted_counter_config(settings, slot.get("name", ""))["mode"] == "Number"
        for slot in cfg.get("slots", ())
    )
    dock_gap = max(2, round(8 * sy))
    bar_gap = max(2, round(6 * sy))
    headroom = round(16 * sy) if has_top_number else 0
    cursor_y = cdm_top - dock_gap - headroom

    result = {}
    for skill_key, counter_cfg in bar_skills.items():
        bar_w = max(8, round(counter_cfg["width"] * sx)) if counter_cfg["width"] > 0 else cdm_width
        bar_h = max(4, round(counter_cfg["height"] * sy))
        bar_x = round(cdm_cx - bar_w / 2.0)
        bar_y = cursor_y - bar_h
        result[exerted_bar_key(skill_key)] = (bar_x, bar_y, bar_w, bar_h)
        cursor_y = bar_y - bar_gap
    return result


def _fuel_bar_slots(settings, rows, slots, exerted_bars, sx=1.0, sy=1.0):
    """Place one Fuel gauge bar per active Fuel skill using Bar or Both mode above the CDM."""
    cfg = settings.get("skills", {})
    if not cfg.get("enabled", True) or not slots:
        return {}
    bar_skills = fuel_bar_configs(settings)
    if not bar_skills:
        return {}
    cdm_left = min(rect[0] for rect in slots.values())
    cdm_right = max(rect[0] + rect[2] for rect in slots.values())
    cdm_top = min(rect[1] for rect in slots.values())
    cdm_width = max(8, cdm_right - cdm_left)
    cdm_cx = (cdm_left + cdm_right) / 2.0
    dock_gap = max(2, round(8 * sy))
    bar_gap = max(2, round(6 * sy))
    if exerted_bars:
        cursor_y = min(rect[1] for rect in exerted_bars.values()) - bar_gap
    else:
        top_row = min(rows) if rows else min(
            (slot["row"] for slot in cfg.get("slots", ()) if slot["id"] in slots),
            default=0,
        )
        has_top_number = any(
            slot["id"] in slots
            and slot["row"] == top_row
            and is_warcry_skill(slot.get("name", ""))
            and exerted_counter_config(settings, slot.get("name", ""))["mode"] == "Number"
            for slot in cfg.get("slots", ())
        )
        headroom = round(16 * sy) if has_top_number else 0
        cursor_y = cdm_top - dock_gap - headroom

    result = {}
    for skill_key, fuel_cfg in bar_skills.items():
        bar_w = max(8, round(fuel_cfg["width"] * sx)) if fuel_cfg["width"] > 0 else cdm_width
        bar_h = max(4, round(fuel_cfg["height"] * sy))
        bar_x = round(cdm_cx - bar_w / 2.0)
        bar_y = cursor_y - bar_h
        result[fuel_bar_key(skill_key)] = (bar_x, bar_y, bar_w, bar_h)
        cursor_y = bar_y - bar_gap
    return result


def _boss_widget_slots(settings, sx=1.0, sy=1.0):
    """Return default positions for the optional Boss Culling Strike badge and Boss Debuffs strip."""
    cfg = settings.get("boss_tracking")
    if not isinstance(cfg, dict) or not cfg.get("enabled", False):
        return {}
    result = {}
    if cfg.get("cull_enabled", True) and cfg.get("cull_glow", True):
        w = max(60, round(108 * sx))
        h = max(18, round(28 * sy))
        result["boss_cull"] = (-w // 2, -round(132 * sy), w, h)
    if cfg.get("debuffs_enabled", True) and cfg.get("debuff_show_overlay", True):
        icon = max(18, round(int(cfg.get("debuff_icon_size", 32)) * sy))
        gap = max(2, round(4 * sx))
        w = 6 * icon + 5 * gap
        result["boss_debuffs"] = (-w // 2, -round(96 * sy), w, icon)
    return result


def _editable_layout(settings, sx=1.0, sy=1.0, moving=None, draft=None, anchors=None, *, hidden_bars=(),
                     hidden_skills=(), include_custom=True):
    icon_drag = (moving in ICON_SLOT_GROUPS or moving in ("boss_cull", "boss_debuffs")
                 or (isinstance(moving, str) and moving.startswith(("exerted:", "fuel:", "stack:"))))
    bars, rows, slots = _hud_layout(settings, sx, sy, None if icon_drag else moving,
                                    None if icon_drag else draft, hidden_bars, hidden_skills)
    groups = [(group, "left" if kind == "buffs" else "right")
              for group, kind in effect_bars(settings, include_custom=include_custom)]
    icons = {}
    for group, side in groups:
        icons.update(_effect_row_layout(settings, bars, group, side, sx, sy, moving, draft))
    icons.update(_charm_slots(settings, bars, sx, sy, moving, draft))
    icons.update(_flask_slots(settings, bars, sx, sy, moving, draft))
    exerted_bars = _exerted_bar_slots(settings, rows, slots, sx, sy)
    icons.update(exerted_bars)
    fuel_bars = _fuel_bar_slots(settings, rows, slots, exerted_bars, sx, sy)
    icons.update(fuel_bars)
    stack_bars = _stack_bar_slots(settings, bars, sx, sy)
    icons.update(stack_bars)
    icons.update(_boss_widget_slots(settings, sx, sy))
    separate_skills = bool(settings["skills"].get("separate_slots", False))
    row_keys = {} if separate_skills else {row: f"row:{row}" for row in rows}
    skill_keys = {sid: f"skill:{sid}" for sid in slots} if separate_skills else {}
    if separate_skills:
        base = {**bars, **{skill_keys[sid]: rect for sid, rect in slots.items()}, **icons}
    else:
        base = {**bars, **{row_keys[row]: rect for row, rect in rows.items()}, **icons}
    positions = settings["bar_positions"]
    inherited = _bar_parents(positions, bars)
    for name in bars:
        row = positions.get(name, {}).get("row")
        if row in row_keys:
            inherited[name] = row_keys[row]
    if exerted_bars or fuel_bars:
        exerted_parent = None
        if row_keys:
            exerted_parent = row_keys[min(row_keys)]
        elif skill_keys:
            top_sid = min(skill_keys, key=lambda sid: (slots[sid][1], slots[sid][0]))
            exerted_parent = skill_keys[top_sid]
        if exerted_parent:
            for key in (*exerted_bars, *fuel_bars):
                if key != moving:
                    inherited[key] = exerted_parent
    if anchors is None:
        anchors = settings["layout_anchors"]
    if (settings.get("resource_display") == "Globe"
            and anchors.get("mana") == DEFAULT_SETTINGS["layout_anchors"]["mana"]):
        anchors = {key: link for key, link in anchors.items() if key != "mana"}
    first_charm = CHARM_SLOT_KEYS["1"]
    if ("life" in bars and settings.get("resource_display") == "Globe"
            and anchors.get(first_charm) == DEFAULT_SETTINGS["layout_anchors"][first_charm]):
        # The stock charm position fits below the bars. Let it follow the taller globe.
        anchors = {key: link for key, link in anchors.items() if key != first_charm}
    if moving is not None:
        anchors = {key: val for key, val in anchors.items() if key != moving}
    icon_parents = {}
    for group, side in (*groups, ("charms", "left"), ("flasks", "left")):
        available = [name for name in SIDE_ORDER[side] if name in bars]
        if group == "charms":
            parent = _charm_parent(bars)
        elif group == "flasks":
            parent = _flask_parent(bars)
        else:
            parent = min(available, key=lambda name: bars[name][1], default=None)
        keys = ICON_SLOT_KEYS[group]
        first_key = next(iter(keys.values()))
        for slot, key in keys.items():
            if key not in icons or key == moving or slot in settings[group]["positions"]:
                continue
            if key == first_key:
                if parent:
                    inherited[key] = parent
            else:
                icon_parents[key] = first_key, parent
    for key, (first_key, parent) in icon_parents.items():
        # Older layouts could anchor slot 1 to an automatic slot in the same row.
        if not anchors or not depends_on(first_key, key, anchors, inherited):
            inherited[key] = first_key
        elif parent:
            inherited[key] = parent
    if moving is not None:
        inherited.pop(moving, None)
        if draft and not icon_drag:
            parent = draft.get("bar") or row_keys.get(draft.get("row"))
            if parent:
                inherited[moving] = parent
    if not anchors:
        return bars, ({} if separate_skills else rows), slots, icons, inherited
    screen = (-round(settings["center_x"] * sx), -round(settings["frame_y"] * sy),
              round(REFERENCE_SIZE[0] * sx), round(REFERENCE_SIZE[1] * sy))
    placed = resolve_positions(base, anchors, inherited, screen, sx, sy)
    if (first_charm in icons and first_charm != moving and first_charm not in anchors
            and "1" not in settings["charms"]["positions"]):
        visible_bars = {key: placed[key] for key in bars if not depends_on(key, first_charm, anchors, inherited)}
        # An anchored bar can occupy the default row's space after the first pass.
        x, y, _, _ = _charm_slots(settings, visible_bars, sx, sy)[first_charm]
        dx, dy = x - placed[first_charm][0], y - placed[first_charm][1]
        if dx or dy:
            for slot, key in CHARM_SLOT_KEYS.items():
                if key != moving and slot not in settings["charms"]["positions"]:
                    cx, cy, w, h = base[key]
                    base[key] = cx + dx, cy + dy, w, h
            placed = resolve_positions(base, anchors, inherited, screen, sx, sy)
    if separate_skills:
        slots = {sid: placed[key] for sid, key in skill_keys.items()}
        return ({name: placed[name] for name in bars}, {},
                slots, {key: placed[key] for key in icons}, inherited)
    for slot in settings["skills"]["slots"]:
        key, row = slot["id"], slot["row"]
        if key in slots:
            x, y, w, h = slots[key]
            rx, ry = rows[row][:2]
            ax, ay = placed[row_keys[row]][:2]
            slots[key] = x + ax - rx, y + ay - ry, w, h
    return ({name: placed[name] for name in bars}, {row: placed[key] for row, key in row_keys.items()},
            slots, {key: placed[key] for key in icons}, inherited)


def _layout_elements(settings, sx=1.0, sy=1.0, *, anchors=None):
    bars, rows, slots, icons, parents = _editable_layout(settings, sx, sy, anchors=anchors)
    skills = ({f"skill:{sid}": rect for sid, rect in slots.items()} if settings["skills"]["separate_slots"]
              else {f"row:{row}": rect for row, rect in rows.items()})
    return {**bars, **skills, **icons}, parents


def _move_layout_origin(settings, field, value, *, anchors=None):
    delta = value - settings[field]
    if anchors is None:
        anchors = settings["layout_anchors"]
    if anchors:
        elements, _ = _layout_elements(settings, anchors={})
        axis = "x" if field == "center_x" else "y"
        for name in elements:
            for link in anchors.get(name, {}).values():
                # Screen anchors cancel changes to the layout origin unless their offsets move too.
                if link["target"] == "screen":
                    link[axis] += delta
    settings[field] = value


def _center_gap_directions(elements):
    directions = {}
    for name, (x, _, w, _) in elements.items():
        if name.startswith(("row:", "skill:", "exerted:", "fuel:")):
            continue
        if name.startswith("stack:buffs:"):
            directions[name] = -1
            continue
        if name.startswith("stack:debuffs:"):
            directions[name] = 1
            continue
        center = x + w / 2
        if abs(center) > .5:
            directions[name] = 1 if center > 0 else -1
    return directions


def _move_center_gap(settings, value, *, anchors=None, directions=None):
    delta = value - settings["gap"]
    if not delta:
        return
    if anchors is None:
        anchors = settings["layout_anchors"]
    before, _ = _layout_elements(settings, anchors=anchors)
    if directions is None:
        directions = _center_gap_directions(before)
    desired = {name: (x + delta * directions.get(name, 0), y, w, h)
               for name, (x, y, w, h) in before.items()}

    settings["gap"] = value
    current, parents = _layout_elements(settings, anchors=anchors)
    screen = (-settings["center_x"], -settings["frame_y"], *REFERENCE_SIZE)
    for name, (x, y, w, h) in current.items():
        placement = anchors.get(name, {})
        link = active_anchor_link(placement, current)
        target = link["target"] if link else None
        if not placement:
            target = parents.get(name)
        # Keep existing links when the target supplies the needed movement.
        if target in current:
            x += desired[target][0] - current[target][0]
            y += desired[target][1] - current[target][1]
        snap_x = placement.get(SNAP_ROLES[0])
        break_snap = False
        if snap_x and (snap_target := desired.get(snap_x["target"])) is not None:
            x = snap_edge_position(w, snap_target, 0, snap_x["edge"])
            break_snap = x != desired[name][0]
        if (x, y, w, h) == desired[name]:
            continue
        if break_snap:
            placement = placement.copy()
            placement.pop(SNAP_ROLES[0])
        if link and target != "screen":
            updated = anchor_link(desired[name], desired[target], target, link["edge"], gap=link.get("gap", False))
        else:
            updated = anchor_link(desired[name], screen, edge=link["edge"] if link else "center")
        role = active_anchor_role(placement, current)
        anchors[name] = {**placement, role: updated}


def migrate_skill_row_anchors(settings, anchors=None, sx=1.0, sy=1.0):
    """Preserve placed skill positions when switching from grouped rows to individual boxes."""
    if anchors is None:
        anchors = settings["layout_anchors"]
    if not any(key.startswith("row:") for key in anchors):
        return
    grouped = {**settings, "skills": {**settings["skills"], "separate_slots": False}}
    _, _, placed_slots, _, _ = _editable_layout(grouped, sx, sy, anchors=anchors)
    screen = (-round(settings["center_x"] * sx), -round(settings["frame_y"] * sy),
              round(REFERENCE_SIZE[0] * sx), round(REFERENCE_SIZE[1] * sy))
    for slot in settings["skills"]["slots"]:
        sid = slot["id"]
        key = f"skill:{sid}"
        if sid in placed_slots and key not in anchors and f"row:{slot['row']}" in anchors:
            anchors[key] = {"primary": anchor_link(placed_slots[sid], screen, sx=sx, sy=sy)}


def _set_effect_geometry(settings, group, field, value, *, anchors=None, include_custom=True):
    """Reflow effect or charm slots around slot 1 after a size or spacing change."""
    cfg = settings[group]
    if cfg[field] == value:
        return
    if anchors is None:
        anchors = settings["layout_anchors"]
    keys = ICON_SLOT_KEYS[group]
    first, *followers = keys
    first_key = keys[first]
    follower_keys = [keys[slot] for slot in followers]
    if anchors:
        if group == "charms":
            source = {**settings, "show_charms": True}
        elif group == "flasks":
            source = {**settings, "show_flasks": True}
        else:
            source = settings if cfg["enabled"] else {**settings, group: {**cfg, "enabled": True}}
        _, _, _, slots, inherited = _editable_layout(source, anchors=anchors, include_custom=include_custom)
        if any(depends_on(first_key, key, anchors, inherited) for key in follower_keys):
            # Preserve slot 1's position when its old target is about to follow it.
            cfg["positions"][first] = _free_hud_position(*slots[first_key][:2])
            anchors.pop(first_key, None)
    for slot, key in zip(followers, follower_keys):
        cfg["positions"].pop(slot, None)
        anchors.pop(key, None)
    cfg[field] = value


def _migrate_effect_row_order(settings):
    """Relabel placements that match the old alternating grid."""
    anchors = settings["layout_anchors"]
    if not (anchors.keys() & EFFECT_SLOT_GROUPS.keys()
            or any(settings[group]["positions"] for group in ("buffs", "debuffs"))):
        return
    expanded = settings.copy()
    for group in ("buffs", "debuffs"):
        expanded[group] = {**settings[group], "enabled": True, "slot_count": len(DEBUFF_SLOTS)}
    _, _, _, placed, _ = _editable_layout(expanded)
    renamed = {}
    for group, side in (("buffs", "left"), ("debuffs", "right")):
        keys = EFFECT_SLOT_KEYS[group]
        positions = settings[group]["positions"]
        left, top = placed[keys["1"]][:2]
        regular = {**expanded, group: {**expanded[group], "positions": {"1": {"x": left, "y": top}}}}
        grid = _effect_row_layout(regular, {}, group, side, 1.0, 1.0, None, None)
        swapped = {}
        for start in range(4, len(DEBUFF_SLOTS), 8):
            row = DEBUFF_SLOTS[start:start + 4]
            for a, b in ((row[0], row[3]), (row[1], row[2])):
                overrides = [(source, target) for source, target in ((a, b), (b, a))
                             if source in positions or keys[source] in anchors]
                # Saved pixel positions can differ by one after moving a scaled layout.
                if overrides and all(abs(placed[keys[source]][axis] - grid[keys[target]][axis]) <= 1
                                     for source, target in overrides for axis in (0, 1)):
                    swapped.update({a: b, b: a})
        if swapped:
            settings[group]["positions"] = {swapped.get(slot, slot): value for slot, value in positions.items()}
            renamed.update({keys[source]: keys[target] for source, target in swapped.items()})
    if renamed:
        settings["layout_anchors"] = {
            renamed.get(key, key): {role: {**link, "target": renamed.get(link["target"], link["target"])}
                                    for role, link in placement.items()}
            for key, placement in anchors.items()
        }
