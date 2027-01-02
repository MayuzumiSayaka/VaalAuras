"""Encode and decode the settings carried by a shareable VaalAuras layout code."""

import base64
import binascii
import json
import math
import re
import zlib
from copy import deepcopy

from va_config import (
    BADGE_OPACITY_RANGE, CUSTOM_EFFECT_BARS, CUSTOM_EFFECT_BARS_PER_KIND, DEBUFF_LAYOUT_RANGES, DEFAULT_APP_THEME,
    DEFAULT_SETTINGS, EFFECT_BAR_WIDTH_RANGE, EFFECT_DISPLAY_MODES, EFFECT_GROUPS, EFFECT_SLOT_KEYS, ICON_SLOT_GROUPS,
    LAYOUT_CONFIG_MODULES, OVERLAY_ALPHA_MODULES, RESOURCE_BORDER_GLOW_KEYS, RESOURCE_CONDITIONAL_COLOR_KEYS,
    STAT_NAMES, TIMER_TEXT_RANGES, active_stack_bars, available_custom_effect_bar, clean_int_map, effect_bar_label,
    new_effect_bar, overlay_theme,
)
from va_debuff_rules import normalize_debuff_rules
from va_layout_presets import BAR_SIZE_FIELDS, CHARM_LAYOUT_FIELDS, FLASK_LAYOUT_FIELDS, LAYOUT_SLOTS, POSITION_FIELDS, layout_slot_label


PREFIX = "VaalAuras1:"
BAR_PREFIX = "VaalAurasBar1:"
MAX_SETTINGS_BYTES = 2 * 1024 * 1024
MAX_CODE_LENGTH = len(PREFIX) + (MAX_SETTINGS_BYTES * 4 // 3) + 4096
IMPORT_SECTIONS = ("bars", "skills", "buffs", "debuffs", "charms", "flasks", "positioning")
EFFECT_PLACEMENT_FIELDS = ("positions", "slot_size", "slot_sizes", "bar_widths", "icons_per_row",
                           "column_gap", "row_gap", "cd_text_x", "cd_text_y")
_OPTIONAL_KEYS = frozenset((
    "show_flasks", "flasks", "sound_alerts", "detection_system", "gpu_device", "app_theme",
    "layout_specific_config", "perf_monitor", "death_recap", "combat_fade", "boss_tracking",
    "low_mana", "low_shield", "low_ward",
    "overlay_alpha", "hotkeys", "last_manual_update_check",
    "resource_display", "resource_globe_size", "resource_globe_sizes", "resource_globe_order", "resource_globe_texture",
    "resource_globe_single", "resource_globe_top", "show_skill_change_alerts", "auto_switch_layout",
    "minimize_to_tray", "auto_save_logs", "auto_save_log_dir", "auto_start_on_poe2", "auto_update_check",
    *RESOURCE_BORDER_GLOW_KEYS, *RESOURCE_CONDITIONAL_COLOR_KEYS,
))


def _section_settings(current, incoming, placement_fields, positioning):
    if positioning:
        return incoming
    return {**incoming, **{field: current[field] for field in placement_fields}}


def _merge_custom_bars(settings, incoming, sections, positioning):
    if sections.isdisjoint(EFFECT_GROUPS):
        return {}
    available = [group for group in CUSTOM_EFFECT_BARS if not settings[group]["kind"] or settings[group]["kind"] in sections]
    sources = [group for group in CUSTOM_EFFECT_BARS if incoming[group]["kind"] in sections]
    if len(sources) > len(available):
        raise ValueError("There are not enough custom bar slots. Import fewer effect sections or free up a custom bar slot and try again.")

    targets = {source: source for source in sources if source in available}
    unused = iter(group for group in available if group not in targets)
    for source in sources:
        if source not in targets:
            targets[source] = next(unused)

    previous = {group: settings[group] for group in available}
    for group in available:
        settings[group] = new_effect_bar()
    for source, target in targets.items():
        settings[target] = _section_settings(previous[target], incoming[source], EFFECT_PLACEMENT_FIELDS, positioning)
    return targets


def _anchor_section(key, settings):
    if key in STAT_NAMES:
        return "bars"
    if key.startswith(("row:", "skill:", "exerted:")):
        return "skills"
    if key.startswith("stack:buffs:"):
        return "buffs"
    if key.startswith("stack:debuffs:"):
        return "debuffs"
    if key in ("boss_cull", "boss_debuffs"):
        return "utility"
    group, _ = ICON_SLOT_GROUPS.get(key, ("", ""))
    return settings[group]["kind"] if group in CUSTOM_EFFECT_BARS else group


def _merge_anchors(settings, current, incoming, sections, custom_targets):
    def remap(key):
        group, slot = ICON_SLOT_GROUPS.get(key, ("", ""))
        if group in custom_targets:
            return EFFECT_SLOT_KEYS[custom_targets[group]][slot]
        if group in CUSTOM_EFFECT_BARS and incoming[group]["kind"] != settings[group]["kind"]:
            return None
        return key

    effective = set(sections)
    if not effective.isdisjoint(("charms", "flasks", "positioning")):
        effective.add("utility")
    anchors = {key: link for key, link in settings["layout_anchors"].items()
               if _anchor_section(key, current) not in effective and _anchor_section(key, settings) not in effective}
    for key, links in incoming["layout_anchors"].items():
        if _anchor_section(key, incoming) not in effective:
            continue
        moved = {role: {**link, "target": target} for role, link in links.items()
                 if (target := remap(link["target"])) is not None}
        if "primary" not in moved and "fallback" in moved:
            moved["primary"] = moved.pop("fallback")
        if "primary" in moved:
            anchors[remap(key)] = moved
    return anchors


def copy_local_layout_sounds(settings, local):
    """Use local sound configs for matching layout slots while sharing settings."""
    scoped = settings.get("layout_specific_config", {})
    local_scope = local.get("layout_specific_config", {})
    if "sounds" in local_scope:
        settings.setdefault("layout_specific_config", {})["sounds"] = local_scope["sounds"]
    else:
        scoped.pop("sounds", None)

    local_presets = local.get("layout_presets", {})
    for slot, preset in settings.get("layout_presets", {}).items():
        configs = preset.get("module_configs", {})
        local_configs = local_presets.get(slot, {}).get("module_configs", {})
        if "sounds" in local_configs:
            preset.setdefault("module_configs", {})["sounds"] = deepcopy(local_configs["sounds"])
        elif "sounds" in configs:
            del configs["sounds"]
            if not configs:
                del preset["module_configs"]


def select_layout_settings(current, incoming, sections):
    """Apply the chosen sections of a normalized layout to a copy of current settings."""
    sections = frozenset(sections)
    supported = frozenset(IMPORT_SECTIONS)
    if not sections or not sections <= supported:
        raise ValueError("Select at least one layout section to import.")
    for kind in EFFECT_GROUPS:
        if kind in sections and sum(incoming[group]["kind"] == kind for group in CUSTOM_EFFECT_BARS) > CUSTOM_EFFECT_BARS_PER_KIND:
            raise ValueError(f"This layout has more than {CUSTOM_EFFECT_BARS_PER_KIND} custom {kind[:-1]} bars. "
                             "Ask the sender to remove the extras and export again.")
    incoming = deepcopy(incoming)
    for key in ("low_mana", "low_shield", "low_ward", "resource_display", "resource_globe_size", "resource_globe_order",
                "resource_globe_texture", "show_skill_change_alerts", "auto_switch_layout"):
        incoming.setdefault(key, deepcopy(DEFAULT_SETTINGS[key]))
    incoming.setdefault("resource_globe_sizes", {})
    incoming.setdefault("resource_globe_single", {})
    incoming.setdefault("resource_globe_top", {})
    incoming["overlay_alpha"] = {**DEFAULT_SETTINGS["overlay_alpha"], **incoming.get("overlay_alpha", {})}
    for key in (*RESOURCE_BORDER_GLOW_KEYS, *RESOURCE_CONDITIONAL_COLOR_KEYS):
        incoming.setdefault(key, DEFAULT_SETTINGS[key])
    for key in STAT_NAMES:
        incoming["bar_visibility"].setdefault(key, DEFAULT_SETTINGS["bar_visibility"][key])
        incoming["bar_styles"].setdefault(key, deepcopy(DEFAULT_SETTINGS["bar_styles"][key]))
        incoming["colors"].setdefault(key, DEFAULT_SETTINGS["colors"][key])
    for key in ("mana_low", "shield_low", "ward_low", "rage_full", "darkness_full", "valour_full",
                "flask_low_glow", "charm_empty_glow", *RESOURCE_BORDER_GLOW_KEYS):
        incoming["colors"].setdefault(key, DEFAULT_SETTINGS["colors"][key])
    incoming["charms"].setdefault("empty_glow", False)
    incoming["charms"].setdefault("slot_sizes", {})
    incoming["flasks"].setdefault("low_threshold", DEFAULT_SETTINGS["flasks"]["low_threshold"])
    incoming["flasks"].setdefault("low_glow", False)
    incoming["flasks"].setdefault("slot_sizes", {})
    incoming["skills"].setdefault("slot_sizes", {})
    incoming["skills"].setdefault("counter_position", "Top-Left")
    incoming["skills"].setdefault("counter_x", 0)
    incoming["skills"].setdefault("counter_y", 0)
    for group in (*EFFECT_GROUPS, *CUSTOM_EFFECT_BARS):
        if isinstance(incoming.get(group), dict):
            incoming[group].setdefault("display_mode", "Icons")
            incoming[group].setdefault("bar_width", DEFAULT_SETTINGS["buffs"]["bar_width"])
            incoming[group].setdefault("bar_color", "")
            incoming[group].setdefault("slot_sizes", {})
            incoming[group].setdefault("bar_widths", {})
    if sections == supported:
        for key in ("monitor", "poll_delay", "skipped_update_version"):
            incoming[key] = current.get(key, DEFAULT_SETTINGS[key])
        incoming["hotkeys"] = deepcopy(current.get("hotkeys", DEFAULT_SETTINGS["hotkeys"]))
        incoming["sound_alerts"] = deepcopy(current.get("sound_alerts", {}))
        copy_local_layout_sounds(incoming, current)
        incoming["detection_system"] = current.get("detection_system", "")
        incoming["gpu_device"] = current.get("gpu_device", "")
        incoming["app_theme"] = current.get("app_theme", DEFAULT_APP_THEME)
        incoming["last_manual_update_check"] = current.get("last_manual_update_check", 0.0)
        if "perf_monitor" in current:
            incoming["perf_monitor"] = deepcopy(current["perf_monitor"])
        if "death_recap" in current:
            incoming["death_recap"] = deepcopy(current["death_recap"])
        if "combat_fade" in current:
            incoming["combat_fade"] = deepcopy(current["combat_fade"])
        if "boss_tracking" in current and "boss_tracking" not in incoming:
            incoming["boss_tracking"] = deepcopy(current["boss_tracking"])
        incoming["minimize_to_tray"] = bool(current.get("minimize_to_tray", False))
        incoming["auto_save_logs"] = bool(current.get("auto_save_logs", False))
        incoming["auto_save_log_dir"] = str(current.get("auto_save_log_dir", "") or "")
        incoming["auto_start_on_poe2"] = bool(current.get("auto_start_on_poe2", False))
        incoming["auto_update_check"] = bool(current.get("auto_update_check", True))
        return incoming

    settings = deepcopy(current)
    alpha = settings.setdefault("overlay_alpha", DEFAULT_SETTINGS["overlay_alpha"].copy())
    for module in OVERLAY_ALPHA_MODULES:
        if module in sections or (module == "utility" and not sections.isdisjoint(("charms", "flasks"))):
            alpha[module] = incoming["overlay_alpha"][module]
    positioning = "positioning" in sections
    if positioning:
        for field in (*POSITION_FIELDS, "preview_snap"):
            settings[field] = incoming[field]

    if "bars" in sections:
        for field in ("show_text", "show_divinity_wings", "low_life", "low_mana", "low_shield", "low_ward",
                      "bar_visibility", "resource_display",
                      "resource_globe_order", "resource_globe_texture", "resource_globe_single", "resource_globe_top",
                      *RESOURCE_BORDER_GLOW_KEYS, *RESOURCE_CONDITIONAL_COLOR_KEYS):
            settings[field] = incoming[field]
        settings["colors"].update({key: color for key, color in incoming["colors"].items()
                                   if key not in ("early_glow", "flask_life", "flask_mana",
                                                  "flask_low_glow", "charm_empty_glow")})
        for name, style in incoming["bar_styles"].items():
            settings["bar_styles"][name] = _section_settings(settings["bar_styles"][name], style,
                                                            BAR_SIZE_FIELDS, positioning)
        if positioning:
            for field in ("bar_order_left", "bar_order_right", "bar_positions",
                          "resource_globe_size", "resource_globe_sizes"):
                settings[field] = incoming[field]

    if "skills" in sections:
        settings["colors"]["early_glow"] = incoming["colors"]["early_glow"]
        skills = incoming["skills"]
        skills.setdefault("exerted_counters", {})
        skills.setdefault("fuel_counters", {})
        settings["skills"] = _section_settings(
            settings["skills"], skills,
            ("separate_slots", "slot_size", "slot_sizes", "gap",
             "cd_text_x", "cd_text_y", "key_text_x", "key_text_y",
             "counter_position", "counter_x", "counter_y"),
            positioning,
        )
        if not positioning:
            rows = {slot["id"]: slot["row"] for slot in current["skills"]["slots"]}
            rows_by_key = {slot["detect_id"]: slot["row"] for slot in current["skills"]["slots"]}
            for slot in skills["slots"]:
                slot["row"] = rows.get(slot["id"], rows_by_key.get(slot["detect_id"], 0))

    for kind in EFFECT_GROUPS:
        if kind in sections:
            settings[kind] = _section_settings(settings[kind], incoming[kind], EFFECT_PLACEMENT_FIELDS, positioning)
    if "charms" in sections:
        settings["show_charms"] = incoming["show_charms"]
        settings["charms"] = _section_settings(settings["charms"], incoming["charms"], CHARM_LAYOUT_FIELDS, positioning)
        settings["colors"]["charm_empty_glow"] = incoming["colors"]["charm_empty_glow"]
    if "flasks" in sections:
        settings["show_flasks"] = incoming["show_flasks"]
        settings["flasks"] = _section_settings(settings["flasks"], incoming["flasks"],
                                               tuple(field for field in FLASK_LAYOUT_FIELDS if field != "orientation"),
                                               positioning)
        for key in ("flask_life", "flask_mana", "flask_low_glow"):
            settings["colors"][key] = incoming["colors"][key]

    custom_targets = _merge_custom_bars(settings, incoming, sections, positioning)
    if positioning:
        settings["layout_anchors"] = _merge_anchors(settings, current, incoming, sections, custom_targets)
    for module in sections - {"positioning"}:
        settings["overlay_themes"][module] = overlay_theme(incoming, module)
    return settings


def encode_layout(settings):
    payload = json.dumps(settings, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(payload) > MAX_SETTINGS_BYTES:
        raise ValueError("These settings are too large for a layout code.")
    return PREFIX + base64.urlsafe_b64encode(zlib.compress(payload)).decode("ascii").rstrip("=")


def _number(text, convert):
    value = convert(text)
    if not math.isfinite(value) or abs(value) > 10**12:
        raise ValueError("Invalid number in layout code")
    return value


def _check_setting_types(settings, defaults):
    for key in settings.keys() & defaults.keys():
        value, default = settings[key], defaults[key]
        expected = (int, float) if type(default) is float else (type(default),)
        if type(value) not in expected:
            raise ValueError(f"Invalid {key} setting in the layout code.")
        if isinstance(value, dict):
            _check_setting_types(value, default)


def _check_layout_settings(settings):
    _check_setting_types(settings, DEFAULT_SETTINGS)
    if "name" in settings and (not isinstance(settings["name"], str) or len(settings["name"]) > 64):
        raise ValueError("Invalid layout name in the layout code.")
    if "skill_fingerprint" in settings:
        fp = settings["skill_fingerprint"]
        if (not isinstance(fp, dict) or len(fp) > 32
                or any(not isinstance(k, str) or not isinstance(v, str) or len(k) > 32 or len(v) > 80
                       for k, v in fp.items())):
            raise ValueError("Invalid skill fingerprint in the layout code.")
    if "module_configs" in settings:
        mc = settings["module_configs"]
        if not isinstance(mc, dict) or any(k not in LAYOUT_CONFIG_MODULES or not isinstance(v, dict) for k, v in mc.items()):
            raise ValueError("Invalid module_configs in the layout code.")
    for field in ("gap", "center_x", "frame_y"):
        if abs(settings.get(field, 0)) > 10000:
            raise ValueError("An overlay position in this code is out of range.")
    skills = settings.get("skills", {})
    if not 1 <= skills.get("slot_size", 44) <= 128 or not 0 <= skills.get("gap", 6) <= 64:
        raise ValueError("The skill layout in this code is out of range.")
    slots = skills.get("slots", [])
    if len(slots) > 64 or any(not isinstance(slot, dict) for slot in slots):
        raise ValueError("The skill assignments in this code are invalid.")
    ids = [slot.get("id") for slot in slots]
    if any(not isinstance(slot_id, str) or not slot_id for slot_id in ids) or len(set(ids)) != len(ids):
        raise ValueError("The skill assignments in this code are invalid.")


def decode_layout(code):
    if len(code) > MAX_CODE_LENGTH:
        raise ValueError("This layout code is too large. Ask the sender to export a smaller layout.")
    code = "".join(code.split())
    if not code.startswith(PREFIX):
        prefix, separator, _ = code.partition(":")
        format_version = prefix.removeprefix("VaalAuras")
        if separator and format_version != prefix and format_version.isdecimal():
            raise ValueError("This layout code uses an unsupported format. Update VaalAuras or ask for an export compatible with your version.")
        raise ValueError("Paste a VaalAuras layout code.")
    encoded = code[len(PREFIX):]
    try:
        compressed = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        stream = zlib.decompressobj()
        payload = stream.decompress(compressed, MAX_SETTINGS_BYTES + 1)
        if len(payload) > MAX_SETTINGS_BYTES or not stream.eof or stream.unused_data:
            raise ValueError("Invalid compressed layout")
        settings = json.loads(payload, parse_int=lambda text: _number(text, int),
                              parse_float=lambda text: _number(text, float),
                              parse_constant=lambda text: _number(text, float))
    except (binascii.Error, zlib.error, ValueError, OverflowError, RecursionError) as error:
        raise ValueError("This layout code is incomplete or damaged. Copy the full code again.") from error

    version = settings.get("config_version") if isinstance(settings, dict) else None
    if type(version) is int and version > DEFAULT_SETTINGS["config_version"]:
        raise ValueError("This layout was exported by a newer version of VaalAuras. Update the app or ask for an export compatible with your version.")
    required_keys = DEFAULT_SETTINGS.keys() - _OPTIONAL_KEYS
    if not isinstance(settings, dict) or not required_keys <= settings.keys():
        raise ValueError("This code is missing VaalAuras settings. Ask the sender to export the layout again.")
    _check_layout_settings(settings)
    if version < 1:
        raise ValueError("Invalid settings version in the layout code. Ask the sender to export the layout again.")
    for preset in settings["layout_presets"].values():
        if not isinstance(preset, dict):
            raise ValueError("This code contains an invalid saved layout.")
        _check_layout_settings(preset)
    return settings


def encode_effect_bar(settings, group, *, name="") -> str:
    """Encode a single Buff/Debuff bar (rules + style) into a compact shareable code."""
    if group not in (*EFFECT_GROUPS, *CUSTOM_EFFECT_BARS):
        raise ValueError("Select a buff or debuff bar to share.")
    bar = settings.get(group)
    if not isinstance(bar, dict):
        raise ValueError("That effect bar is not configured.")
    kind = bar.get("kind", group) if group in CUSTOM_EFFECT_BARS else group
    if kind not in EFFECT_GROUPS:
        raise ValueError("That custom bar has no active type.")
    defaults = DEFAULT_SETTINGS[kind]
    exported = {
        "enabled": bool(bar.get("enabled", True)),
        "show_swipe": bool(bar.get("show_swipe", True)),
        "show_cd_text": bool(bar.get("show_cd_text", True)),
        "display_mode": bar.get("display_mode", "Icons") if group in CUSTOM_EFFECT_BARS else "Icons",
        "bar_color": bar.get("bar_color", ""),
        "rules": normalize_debuff_rules(bar.get("rules")),
    }
    for field in (*DEBUFF_LAYOUT_RANGES, *TIMER_TEXT_RANGES, "badge_opacity"):
        exported[field] = bar.get(field, defaults[field])
    if bar.get("slot_sizes"):
        exported["slot_sizes"] = dict(bar["slot_sizes"])
    if bar.get("bar_widths"):
        exported["bar_widths"] = dict(bar["bar_widths"])
    payload = {
        "v": 1,
        "kind": kind,
        "name": (str(name).strip() or effect_bar_label(group, kind))[:48],
        "bar": exported,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) > MAX_SETTINGS_BYTES:
        raise ValueError("This bar configuration is too large to share.")
    return BAR_PREFIX + base64.urlsafe_b64encode(zlib.compress(raw)).decode("ascii").rstrip("=")


def decode_effect_bar(code: str) -> dict:
    """Decode and validate a single-bar share code (`VaalAurasBar1:...`)."""
    if len(code) > MAX_CODE_LENGTH:
        raise ValueError("This share code is too large.")
    compact = "".join(code.split())
    if not compact.startswith(BAR_PREFIX):
        raise ValueError("Paste a VaalAuras bar share code (starts with VaalAurasBar1:).")
    encoded = compact[len(BAR_PREFIX):]
    try:
        compressed = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        stream = zlib.decompressobj()
        payload_bytes = stream.decompress(compressed, MAX_SETTINGS_BYTES + 1)
        if len(payload_bytes) > MAX_SETTINGS_BYTES or not stream.eof or stream.unused_data:
            raise ValueError("Invalid compressed bar")
        data = json.loads(
            payload_bytes,
            parse_int=lambda text: _number(text, int),
            parse_float=lambda text: _number(text, float),
            parse_constant=lambda text: _number(text, float),
        )
    except (binascii.Error, zlib.error, ValueError, OverflowError, RecursionError) as error:
        raise ValueError("This bar share code is incomplete or damaged. Copy the full code again.") from error

    if not isinstance(data, dict) or data.get("v") != 1:
        raise ValueError("This bar share code uses an unsupported format. Update VaalAuras or ask for a compatible export.")
    kind = data.get("kind")
    src = data.get("bar")
    if kind not in EFFECT_GROUPS or not isinstance(src, dict):
        raise ValueError("This bar share code is missing buff/debuff settings.")
    cleaned = new_effect_bar(kind)
    for field in ("enabled", "show_swipe", "show_cd_text"):
        if isinstance(src.get(field), bool):
            cleaned[field] = src[field]
    cleaned["display_mode"] = src["display_mode"] if src.get("display_mode") in EFFECT_DISPLAY_MODES else "Icons"
    bar_color = src.get("bar_color", "")
    cleaned["bar_color"] = bar_color.lower() if isinstance(bar_color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", bar_color) else ""
    ranges = {**DEBUFF_LAYOUT_RANGES, **TIMER_TEXT_RANGES, "badge_opacity": BADGE_OPACITY_RANGE}
    for field, (low, high) in ranges.items():
        if field in src:
            try:
                cleaned[field] = max(low, min(high, int(src[field])))
            except (TypeError, ValueError, OverflowError):
                pass
    cleaned["rules"] = normalize_debuff_rules(src.get("rules"))
    if "slot_sizes" in src:
        cleaned["slot_sizes"] = clean_int_map(
            src.get("slot_sizes"), EFFECT_SLOT_KEYS[kind], *DEBUFF_LAYOUT_RANGES["slot_size"],
        )
    if "bar_widths" in src:
        cleaned["bar_widths"] = clean_int_map(
            src.get("bar_widths"), EFFECT_SLOT_KEYS[kind], *EFFECT_BAR_WIDTH_RANGE,
        )
    raw_name = data.get("name", "")
    clean_name = " ".join(str(raw_name).split())[:48] if isinstance(raw_name, str) else ""
    return {"kind": kind, "name": clean_name or f"{kind[:-1].title()} bar", "bar": cleaned}


def apply_imported_effect_bar(settings, bar_payload, *, target_group=None) -> str:
    """Import a decoded single-bar payload into `target_group` or a free custom bar slot."""
    kind = bar_payload["kind"]
    incoming = deepcopy(bar_payload["bar"])
    if target_group in EFFECT_GROUPS and target_group == kind:
        dest = target_group
    elif target_group in CUSTOM_EFFECT_BARS and settings[target_group].get("kind") in ("", kind):
        dest = target_group
    else:
        dest = available_custom_effect_bar(settings, kind)
        if dest is None:
            raise ValueError(
                f"All {CUSTOM_EFFECT_BARS_PER_KIND} custom {kind[:-1]} bar slots are already in use. "
                "Delete one or select an existing bar before importing."
            )
    existing_positions = deepcopy(settings[dest].get("positions", {})) if settings[dest].get("kind", dest) == kind else {}
    if dest in EFFECT_GROUPS:
        # Preserve main bar display_mode and show_unconfigured flag while importing rules/style.
        incoming["display_mode"] = "Icons"
        incoming["show_unconfigured"] = settings[dest].get("show_unconfigured", True)
        incoming.pop("kind", None)
    else:
        incoming["kind"] = kind
    incoming["positions"] = existing_positions
    incoming["enabled"] = True
    settings[dest] = incoming
    return dest


def _sample_names(names, limit=5) -> str:
    ordered = sorted(names, key=str.casefold)
    if len(ordered) <= limit:
        return ", ".join(ordered)
    return f"{', '.join(ordered[:limit])} (+{len(ordered) - limit} more)"


def summarize_share_code(code: str) -> dict:
    """Return a user-friendly preview summary for either a full layout code or a single-bar code."""
    compact = "".join(code.split())
    if compact.startswith(BAR_PREFIX):
        payload = decode_effect_bar(code)
        kind = payload["kind"]
        bar = payload["bar"]
        rules = bar.get("rules", {})
        mode = bar.get("display_mode", "Icons")
        style = (f"{mode} · {bar['slot_count']} slots · {bar['bar_width']}×{bar['slot_size']}px"
                 if mode == "Bars" else f"{mode} · {bar['slot_count']} slots · {bar['slot_size']}px")
        lines = [
            f"Rules ({len(rules)}): {_sample_names(rules) if rules else 'None'}",
            f"Style: {style}",
        ]
        extras = []
        sb_count = sum(1 for r in rules.values() if isinstance(r.get("stack_bar"), dict))
        miss_count = sum(1 for r in rules.values() if r.get("show_when_missing"))
        exp_count = sum(1 for r in rules.values() if r.get("expire_seconds"))
        hold_count = sum(1 for r in rules.values() if r.get("weapon_set_dependency"))
        if sb_count:
            extras.append(f"{sb_count} stack bar(s)")
        if miss_count:
            extras.append(f"{miss_count} missing alert(s)")
        if exp_count:
            extras.append(f"{exp_count} expiring flash(es)")
        if hold_count:
            extras.append(f"{hold_count} weapon set buff(s)")
        if extras:
            lines.append(f"Extras: {', '.join(extras)}")
        return {
            "type": "effect_bar",
            "kind": kind,
            "title": f"Single {kind[:-1].title()} Bar - {payload['name']}",
            "lines": lines,
            "payload": payload,
        }

    loaded = decode_layout(code)
    display = loaded.get("resource_display", DEFAULT_SETTINGS["resource_display"])
    theme_name = loaded.get("overlay_graphics", DEFAULT_SETTINGS["overlay_graphics"])
    skill_names = [s.get("name", "").strip() for s in loaded.get("skills", {}).get("slots", ())
                   if isinstance(s, dict) and s.get("enabled", True) and s.get("name", "").strip()]
    buff_rules = len(loaded.get("buffs", {}).get("rules", {}))
    debuff_rules = len(loaded.get("debuffs", {}).get("rules", {}))
    custom_buffs = custom_debuffs = prog_bars = 0
    for grp in CUSTOM_EFFECT_BARS:
        cb = loaded.get(grp)
        if not isinstance(cb, dict):
            continue
        if cb.get("kind") == "buffs":
            custom_buffs += 1
            buff_rules += len(cb.get("rules", {}))
        elif cb.get("kind") == "debuffs":
            custom_debuffs += 1
            debuff_rules += len(cb.get("rules", {}))
        if cb.get("kind") in EFFECT_GROUPS and cb.get("display_mode") == "Bars":
            prog_bars += 1
    stack_count = len(active_stack_bars(loaded))
    presets = loaded.get("layout_presets", {})
    preset_labels = [layout_slot_label(slot, presets[slot]) for slot in LAYOUT_SLOTS if slot in presets]

    lines = [
        f"HUD: {display} display · {theme_name} theme",
        f"Skills ({len(skill_names)}): {_sample_names(skill_names, 4) if skill_names else 'None'}",
        (f"Effects: {buff_rules} buff rule(s)"
         + (f" ({custom_buffs} custom bar)" if custom_buffs else "")
         + f" · {debuff_rules} debuff rule(s)"
         + (f" ({custom_debuffs} custom bar)" if custom_debuffs else "")),
    ]
    extras = []
    if loaded.get("show_charms", True):
        extras.append("Charms")
    if loaded.get("show_flasks", True):
        extras.append("Flasks")
    if stack_count:
        extras.append(f"{stack_count} stack bar(s)")
    if prog_bars:
        extras.append(f"{prog_bars} progress bar(s)")
    if extras:
        lines.append(f"Modules: {', '.join(extras)}")
    if preset_labels:
        lines.append(f"Saved layouts ({len(preset_labels)}): {_sample_names(preset_labels, 3)}")
    return {
        "type": "layout",
        "title": "Full VaalAuras Layout",
        "lines": lines,
        "payload": loaded,
    }
