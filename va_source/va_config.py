"""Default settings, HUD geometry constants, and asset locations."""

import math
import os
import re
import sys

from va_assets import (
    asset_join,
    asset_uri,
    list_packed_dir,
    read_asset_text,
    resolve_asset,
    resolve_asset_dir,
)
from va_debuff_rules import (
    DEBUFF_SLOTS,
    DEFAULT_DEBUFF_GLOW,
    DEFAULT_EFFECT_SLOT_COUNT,
    weapon_set_hold_names,
)
from va_hotkeys import DEFAULT_HOTKEYS
from va_skill_profiles import COUNTER_POSITIONS, FUEL_SKILLS, SLOT_COUNTER_POSITIONS


REFERENCE_SIZE = (1920, 1080)
# Resource-text scan windows measured from the supplied full-HUD 1080p reference.
# The 16:9 reference was displayed downscaled; these coordinates are converted back
# to the application's 1920x1080 reference space. Keep the scan bands tight so the
# detector does not waste time on unrelated bottom-HUD artwork.
LEGACY_DEFAULT_SEARCH = {
    "left": (24, 690, 430, 900),
    "right": (1490, 690, 1896, 900),
}
SEARCH = {
    "left": (0, 756, 270, 873),
    "right": (1650, 760, 1920, 918),
}

# Permanent starter anchors for the six native PoE2 resource readouts.
# Coordinates are in 1920x1080 reference space and cover only the numeric glyphs,
# not the nearby Life/Shield/Ward/Mana/Spirit/Rage labels. Saved user-learned anchors
# take precedence over these defaults on a per-resource basis.
DEFAULT_RESOURCE_ANCHORS = {
    "life": {
        "box": [112.0, 797.0, 210.0, 813.0], "xc": 161.0, "yc": 805.0,
        "glyph_h": 13.5, "halo_score": 0.85, "hits": 0, "locked": False, "reference": True,
    },
    "shield": {
        "box": [136.0, 823.0, 210.0, 839.0], "xc": 173.0, "yc": 831.0,
        "glyph_h": 13.5, "halo_score": 0.85, "hits": 0, "locked": False, "reference": True,
    },
    "ward": {
        "box": [146.0, 849.0, 210.0, 865.0], "xc": 178.0, "yc": 857.0,
        "glyph_h": 13.5, "halo_score": 0.85, "hits": 0, "locked": False, "reference": True,
    },
    "mana": {
        "box": [1826.0, 797.0, 1865.0, 813.0], "xc": 1845.5, "yc": 805.0,
        "glyph_h": 13.5, "halo_score": 0.85, "hits": 0, "locked": False, "reference": True,
    },
    "spirit": {
        "box": [1790.0, 823.0, 1865.0, 839.0], "xc": 1827.5, "yc": 831.0,
        "glyph_h": 13.5, "halo_score": 0.85, "hits": 0, "locked": False, "reference": True,
    },
    "rage": {
        "box": [1826.0, 849.0, 1865.0, 865.0], "xc": 1845.5, "yc": 857.0,
        "glyph_h": 13.5, "halo_score": 0.85, "hits": 0, "locked": False, "reference": True,
    },
}
STAT_NAMES = ("life", "shield", "ward", "mana", "spirit", "rage", "darkness", "valour", "corrupted blood")
LABEL_REQUIRED_RESOURCES = frozenset(("darkness", "valour", "corrupted blood"))
RESOURCE_DISPLAY_MODES = ("Bars", "Globe")
RESOURCE_GLOBE_TEXTURES = ("Bar textures", "Resource Flow")
RESOURCE_GLOBE_SIZE_RANGE = (64, 320)
RESOURCE_GLOBE_POSITIONS = {"life": ("left", "right", "top"), "mana": ("left", "right", "top", "bottom")}
RESOURCE_GLOBE_TRIM = 0.07
RESOURCE_GLOBE_ARC_HEIGHT = 0.12
RESOURCE_ORNAMENT_BARS = ("life", "mana")
RESOURCE_LOW_THRESHOLD_STATS = ("life", "mana", "shield", "ward")
RESOURCE_GLOW_KEYS = {
    "life": "life_low_glow",
    "mana": "mana_low_glow",
    "shield": "shield_low_glow",
    "ward": "ward_low_glow",
    "valour": "valour_full_glow",
}
RESOURCE_BORDER_GLOW_KEYS = tuple(RESOURCE_GLOW_KEYS.values())
RESOURCE_CONDITIONAL_COLOR_KEYS = (
    "show_low_life_color", "show_low_mana_color", "show_full_rage_color", "show_full_darkness_color",
    "show_low_shield_color", "show_low_ward_color", "show_full_valour_color",
)
REQUIRED = ("life", "shield", "ward", "mana", "rage")
SIDE_ORDER = {
    "left": ("corrupted blood", "life", "shield", "ward"),
    "right": ("mana", "spirit", "rage", "darkness", "valour"),
}
BAR_HEIGHTS = {
    "life": 25, "mana": 25,
    "ward": 15, "shield": 15, "spirit": 15, "rage": 15, "darkness": 15, "valour": 15, "corrupted blood": 15,
}
BAR_LABELS = {
    "life": "Life", "shield": "Shield", "ward": "Ward",
    "mana": "Mana", "spirit": "Spirit", "rage": "Rage", "darkness": "Darkness",
    "valour": "Valour", "corrupted blood": "Corrupted Blood",
}
BAR_COLORS = {
    "life": "#ff0b00", "shield": "#65e9ff", "ward": "#74a9ff",
    "mana": "#0087ff", "spirit": "#92ff00", "rage": "#ff0000", "darkness": "#8952a7",
    "valour": "#d6a94f", "corrupted blood": "#bd1745",
}

BAR_W = 250
BAR_GAP_Y = 2
LAYOUT_GRID = 4
DOCK_GAP = 4
CONTROL_MASK = 0x0004
MAX_RESOURCE_VALUE = 999_999_999
BAR_HEIGHT_RANGE = (10, 80)
BAR_WIDTH_RANGE = (0, 1920)
BAR_TEXT_FORMATS = ("Values", "Percentage", "Both")
BAR_TEXT_ANCHORS = {"Left": "w", "Middle": "center", "Right": "e"}
OVERFLOW_COLORS = {"life": "#af0800", "mana": "#00b0ff"}
OVERFLOW_TEXTURES = ("Solid", "Still Flow", "Flowing")
DEFAULT_OVERFLOW_TEXTURE = "Flowing"
DEFAULT_GLOBE_OVERFLOW_TEXTURE = "Surging"
GLOBE_OVERFLOW_TEXTURES = (DEFAULT_GLOBE_OVERFLOW_TEXTURE, *OVERFLOW_TEXTURES)
LIFE_GLOBE_TEXTURE = "Blood"
MANA_ENERGY_TEXTURE = "Inner Energy"
RESOURCE_MATERIALS = {
    "shield": "Crystal Plates", "ward": "Runic Seals", "spirit": "Wisps",
    "rage": "Wildfire", "darkness": "Void Ink",
}
GLOBE_FLOW_MATERIALS = {"life": LIFE_GLOBE_TEXTURE, "mana": MANA_ENERGY_TEXTURE, **RESOURCE_MATERIALS}
DEFAULT_FILL_TEXTURES = {
    "life": "Currents", "mana": MANA_ENERGY_TEXTURE, "valour": "Solid", "corrupted blood": "Solid", **RESOURCE_MATERIALS,
}
FILL_TEXTURES = ("Solid", "Currents", "Filaments", "Nebula", MANA_ENERGY_TEXTURE, *RESOURCE_MATERIALS.values())
BAR_STYLE = {"border": "Square", "font": "Segoe UI", "size": 0, "fixed_width": 0}
MIXED_VALUE = "Mixed"
SAMPLE_VALUES = {
    "life": (1872, 2450), "shield": (386, 620), "ward": (98, 160),
    "mana": (347, 580), "spirit": (72, 100), "rage": (26, 40), "darkness": (820, 1100),
    "valour": (28, 40), "corrupted blood": (207, 3018),
}

DEFAULT_SKILL_REGIONS = {
    # Skill artwork bounds in 1920x1080 reference coordinates.
    "Q":   [1434, 1021, 1476, 1063],
    "E":   [1486, 1021, 1528, 1063],
    "R":   [1537, 1021, 1579, 1063],
    "T":   [1589, 1021, 1631, 1063],
    "F":   [1640, 1021, 1682, 1063],
    "LMB": [1535, 955, 1577, 997],
    "MMB": [1587, 955, 1629, 997],
    "RMB": [1639, 955, 1681, 997],
}
LEGACY_V18_SKILL_REGIONS = {
    "Q":   [1436, 1013, 1478, 1055],
    "E":   [1487, 1013, 1529, 1055],
    "R":   [1536, 1013, 1578, 1055],
    "T":   [1590, 1013, 1632, 1055],
    "F":   [1641, 1013, 1683, 1055],
    "LMB": [1531, 946, 1576, 991],
    "MMB": [1586, 946, 1631, 991],
    "RMB": [1639, 946, 1684, 991],
}
SKILL_REGION_ROWS = (("Q", "E", "R", "T", "F"), ("LMB", "MMB", "RMB"))

# Only used to migrate layouts saved before the compact skill regions.
LEGACY_SKILL_ZONE_SCALE = 0.88

DEFAULT_SKILL_SLOTS = [
    {"id": "slot_q",   "key": "Q",   "name": "", "icon": "", "row": 0, "detect_id": "Q",   "cooldown": 0.0, "enabled": True},
    {"id": "slot_e",   "key": "E",   "name": "", "icon": "", "row": 0, "detect_id": "E",   "cooldown": 0.0, "enabled": True},
    {"id": "slot_r",   "key": "R",   "name": "", "icon": "", "row": 0, "detect_id": "R",   "cooldown": 0.0, "enabled": True},
    {"id": "slot_t",   "key": "T",   "name": "", "icon": "", "row": 0, "detect_id": "T",   "cooldown": 0.0, "enabled": True},
    {"id": "slot_f",   "key": "F",   "name": "", "icon": "", "row": 0, "detect_id": "F",   "cooldown": 0.0, "enabled": True},
    {"id": "slot_lmb", "key": "LMB", "name": "", "icon": "", "row": 1, "detect_id": "LMB", "cooldown": 0.0, "enabled": True},
    {"id": "slot_mmb", "key": "MB4", "name": "", "icon": "", "row": 1, "detect_id": "MMB", "cooldown": 0.0, "enabled": True},
    {"id": "slot_rmb", "key": "RMB", "name": "", "icon": "", "row": 1, "detect_id": "RMB", "cooldown": 0.0, "enabled": True},
]

# Warcry skills (from https://poe2db.tw/us/Skill_Gems using the 'Warcry' filter).
WARCRY_SKILLS = (
    "Ancestral Cry",
    "Arctic Howl",
    "Ferocious Roar",
    "Fortifying Cry",
    "Infernal Cry",
    "Intimidate",
    "Lunar Blessing",
    "Seismic Cry",
    "Skeletal Brute",
    "Whispers of the Damned",
)
WARCRY_SKILL_KEYS = frozenset(name.casefold() for name in WARCRY_SKILLS)
EXERTED_DISPLAY_MODES = ("Bar", "Number", "Off")
EXERTED_SEGMENTS_RANGE = (1, 30)
EXERTED_WIDTH_RANGE = (0, 1920)
EXERTED_HEIGHT_RANGE = (4, 64)
DEFAULT_EXERTED_COLOR = "#e87a35"
EXERTED_BAR_COLORS = (DEFAULT_EXERTED_COLOR, "#a66bea", "#a6bc38", "#f4da42")
DEFAULT_EXERTED_COUNTER = {
    "mode": "Bar",
    "segments": 12,
    "width": 0,
    "height": 10,
}
_EXERTED_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def skill_name_key(name) -> str:
    return " ".join(str(name or "").replace("_", " ").split()).casefold()


def is_warcry_skill(name) -> bool:
    return skill_name_key(name) in WARCRY_SKILL_KEYS


def exerted_bar_key(name) -> str:
    return f"exerted:{skill_name_key(name)}"


def clean_exerted_counter(raw) -> dict:
    """Validate and normalize a single Warcry Exerted Attack Counter configuration."""
    cfg = dict(DEFAULT_EXERTED_COUNTER)
    if not isinstance(raw, dict):
        return cfg
    mode = raw.get("mode")
    if mode in EXERTED_DISPLAY_MODES:
        cfg["mode"] = mode
    for field, (low, high) in (
        ("segments", EXERTED_SEGMENTS_RANGE),
        ("width", EXERTED_WIDTH_RANGE),
        ("height", EXERTED_HEIGHT_RANGE),
    ):
        if field in raw:
            try:
                cfg[field] = max(low, min(high, int(raw[field])))
            except (TypeError, ValueError, OverflowError):
                pass
    color = raw.get("color")
    if isinstance(color, str) and _EXERTED_HEX_RE.match(color):
        cfg["color"] = color
    return cfg


def clean_exerted_counters(raw) -> dict:
    """Validate a mapping of warcry skill keys to Exerted Attack Counter configs."""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for key, value in raw.items():
        norm = skill_name_key(key)
        if norm in WARCRY_SKILL_KEYS:
            cleaned[norm] = clean_exerted_counter(value)
    return cleaned


def exerted_counter_config(settings, name) -> dict:
    key = skill_name_key(name)
    counters = settings.get("skills", {}).get("exerted_counters", {})
    if isinstance(counters, dict):
        raw = counters.get(key)
        if raw is None:
            for k, v in tuple(counters.items()):
                if skill_name_key(k) == key:
                    raw = v
                    break
        if isinstance(raw, dict):
            return clean_exerted_counter(raw)
    return dict(DEFAULT_EXERTED_COUNTER)


def active_warcry_skills(settings) -> list[tuple[str, str]]:
    """Return ordered deduplicated (skill_key, display_name) pairs for enabled Warcry slots."""
    seen = set()
    result = []
    for slot in settings.get("skills", {}).get("slots", ()):
        if not slot.get("enabled", True):
            continue
        name = str(slot.get("name", "")).strip()
        key = skill_name_key(name)
        if key in WARCRY_SKILL_KEYS and key not in seen:
            seen.add(key)
            result.append((key, name))
    return result


def exerted_bar_configs(settings) -> dict:
    """Resolve fill defaults in the same order the exerted bars are placed."""
    bars = {}
    for key, _ in active_warcry_skills(settings):
        config = exerted_counter_config(settings, key)
        if config["mode"] == "Bar":
            config.setdefault("color", EXERTED_BAR_COLORS[len(bars) % len(EXERTED_BAR_COLORS)])
            bars[key] = config
    return bars


FUEL_DISPLAY_MODES = ("Both", "Bar", "Icon")
FUEL_WIDTH_RANGE = (0, 1920)
FUEL_HEIGHT_RANGE = (4, 64)
DEFAULT_FUEL_COLOR = "#f07b28"
DEFAULT_FUEL_COUNTER = {
    "mode": "Both",
    "width": 0,
    "height": 12,
    "color": DEFAULT_FUEL_COLOR,
    "show_text": True,
}


def is_fuel_skill(name) -> bool:
    return skill_name_key(name) in FUEL_SKILLS


def fuel_bar_key(name) -> str:
    return f"fuel:{skill_name_key(name)}"


def clean_fuel_counter(raw) -> dict:
    """Validate and normalize a Fuel bar gauge configuration."""
    cfg = dict(DEFAULT_FUEL_COUNTER)
    if not isinstance(raw, dict):
        return cfg
    if raw.get("mode") in FUEL_DISPLAY_MODES:
        cfg["mode"] = raw["mode"]
    for field, (low, high) in (("width", FUEL_WIDTH_RANGE), ("height", FUEL_HEIGHT_RANGE)):
        if field in raw:
            try:
                cfg[field] = max(low, min(high, int(raw[field])))
            except (TypeError, ValueError, OverflowError):
                pass
    color = raw.get("color")
    if isinstance(color, str) and _EXERTED_HEX_RE.match(color):
        cfg["color"] = color
    if isinstance(raw.get("show_text"), bool):
        cfg["show_text"] = raw["show_text"]
    return cfg


def clean_fuel_counters(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for key, value in raw.items():
        norm = skill_name_key(key)
        if norm in FUEL_SKILLS:
            cleaned[norm] = clean_fuel_counter(value)
    return cleaned


def fuel_counter_config(settings, name) -> dict:
    key = skill_name_key(name)
    counters = settings.get("skills", {}).get("fuel_counters", {})
    if isinstance(counters, dict):
        raw = counters.get(key)
        if isinstance(raw, dict):
            return clean_fuel_counter(raw)
    return dict(DEFAULT_FUEL_COUNTER)


def active_fuel_skills(settings) -> list[tuple[str, str]]:
    """Return ordered deduplicated (skill_key, display_name) pairs for enabled Fuel slots."""
    seen = set()
    result = []
    for slot in settings.get("skills", {}).get("slots", ()):
        if not slot.get("enabled", True):
            continue
        name = str(slot.get("name", "")).strip()
        key = skill_name_key(name)
        if key in FUEL_SKILLS and key not in seen:
            seen.add(key)
            result.append((key, name))
    return result


def fuel_bar_configs(settings) -> dict:
    bars = {}
    for key, _ in active_fuel_skills(settings):
        cfg = fuel_counter_config(settings, key)
        if cfg["mode"] in ("Bar", "Both"):
            bars[key] = cfg
    return bars


SKILL_SLOT_SIZE_RANGE = (24, 96)
DEBUFF_SLOT_SIZE = 40
DEBUFF_SLOT_GAP = 1
DEFAULT_EFFECT_ICONS_PER_ROW = 4
EFFECT_BAR_OFFSET = 6
EFFECT_DISPLAY_MODES = ("Icons", "Bars")
EFFECT_BAR_WIDTH_RANGE = (80, 500)
DEFAULT_EFFECT_BAR_WIDTH = 180
DEFAULT_PROGRESS_BAR_COLORS = {"buffs": "#4fb878", "debuffs": "#d95446"}
STACK_BAR_SEGMENTS_RANGE = (1, 30)
STACK_BAR_WIDTH_RANGE = (40, 600)
STACK_BAR_HEIGHT_RANGE = (6, 48)
DEFAULT_STACK_BAR = {"segments": 3, "width": 160, "height": 14, "color": "#58c4ff"}
COMBAT_FADE_ALPHA_RANGE = (10, 95)
COMBAT_FADE_LINGER_RANGE = (0.0, 15.0)
DEFAULT_COMBAT_FADE = {"enabled": True, "idle_alpha": 45, "linger_seconds": 3.0}
DEBUFF_LAYOUT_RANGES = {
    "slot_count": (1, len(DEBUFF_SLOTS)), "icons_per_row": (1, len(DEBUFF_SLOTS)),
    "slot_size": (24, 96), "column_gap": (0, 32), "row_gap": (0, 32),
    "bar_width": EFFECT_BAR_WIDTH_RANGE,
}


def clean_combat_fade(raw) -> dict:
    cfg = dict(DEFAULT_COMBAT_FADE)
    if not isinstance(raw, dict):
        return cfg
    if isinstance(raw.get("enabled"), bool):
        cfg["enabled"] = raw["enabled"]
    if "idle_alpha" in raw:
        try:
            cfg["idle_alpha"] = max(COMBAT_FADE_ALPHA_RANGE[0], min(COMBAT_FADE_ALPHA_RANGE[1], int(raw["idle_alpha"])))
        except (TypeError, ValueError, OverflowError):
            pass
    if "linger_seconds" in raw:
        try:
            val = float(raw["linger_seconds"])
            if math.isfinite(val):
                cfg["linger_seconds"] = round(max(COMBAT_FADE_LINGER_RANGE[0], min(COMBAT_FADE_LINGER_RANGE[1], val)), 1)
        except (TypeError, ValueError, OverflowError):
            pass
    return cfg


def stack_bar_key(kind: str, name: str) -> str:
    return f"stack:{kind}:{name}"


def parse_stack_bar_key(key: str) -> tuple[str, str] | None:
    if not isinstance(key, str) or not key.startswith("stack:"):
        return None
    parts = key.split(":", 2)
    if len(parts) == 3 and parts[1] in ("buffs", "debuffs") and parts[2]:
        return parts[1], parts[2]
    return None


def active_stack_bars(settings) -> list[tuple[str, str, str, dict]]:
    """Return deduplicated (key, kind, effect_name, bar_cfg) for enabled effect bars with segmented stack bars."""
    seen = set()
    result = []
    for group, kind in effect_bars(settings):
        cfg = settings.get(group, {})
        if not cfg.get("enabled", True):
            continue
        for name, rule in cfg.get("rules", {}).items():
            sb = rule.get("stack_bar") if isinstance(rule, dict) else None
            if not isinstance(sb, dict):
                continue
            key = stack_bar_key(kind, name)
            if key not in seen:
                seen.add(key)
                result.append((key, kind, name, sb))
    return result
EFFECT_SCAN_INTERVAL = 0.033
EFFECT_CAPTURE_PROBE_INTERVAL = 15.0
RESOURCE_MAX_CONFIRM_WINDOW = 0.45
RESOURCE_MAX_RECHECK_INTERVAL = 0.08
RESOURCE_LABEL_CHECK_INTERVAL = 2.0
EFFECT_GROUPS = ("debuffs", "buffs")
CUSTOM_EFFECT_BARS_PER_KIND = 3
CUSTOM_EFFECT_BARS = tuple(f"effect_bar_{n}" for n in range(1, 2 * CUSTOM_EFFECT_BARS_PER_KIND + 1))
EFFECT_SLOT_KEYS = {
    "debuffs": {slot: slot for slot in DEBUFF_SLOTS},
    "buffs": {slot: f"buff_{slot}" for slot in DEBUFF_SLOTS},
    **{group: {slot: f"{group}:{slot}" for slot in DEBUFF_SLOTS} for group in CUSTOM_EFFECT_BARS},
}
EFFECT_SLOT_GROUPS = {key: (group, slot) for group, keys in EFFECT_SLOT_KEYS.items() for slot, key in keys.items()}
CUSTOM_EFFECT_SLOT_KEYS = frozenset(key for group in CUSTOM_EFFECT_BARS for key in EFFECT_SLOT_KEYS[group].values())
CHARM_SLOT_COUNT = 3
CHARM_SLOT_KEYS = {str(slot): f"charm_{slot}" for slot in range(1, CHARM_SLOT_COUNT + 1)}
CHARM_LAYOUT_RANGES = {"slot_size": (24, 96), "gap": (0, 32)}
FLASK_SLOT_COUNT = 2
FLASK_SLOT_KEYS = {"life": "flask_life", "mana": "flask_mana"}
FLASK_LABELS = {"flask_life": "Life Flask", "flask_mana": "Mana Flask"}
FLASK_ORIENTATIONS = ("Vertical", "Horizontal")
FLASK_LAYOUT_RANGES = {"width": (8, 64), "height": (24, 180), "gap": (0, 32)}
ICON_SLOT_KEYS = {**EFFECT_SLOT_KEYS, "charms": CHARM_SLOT_KEYS, "flasks": FLASK_SLOT_KEYS}
ICON_SLOT_GROUPS = {key: (group, slot) for group, keys in ICON_SLOT_KEYS.items() for slot, key in keys.items()}
EFFECT_GLOW_COLORS = {"debuffs": DEFAULT_DEBUFF_GLOW, "buffs": "#65d889"}
TIMER_TEXT_RANGES = {"cd_text_size": (0, 48), "cd_text_x": (-48, 48), "cd_text_y": (-48, 48)}
DEFAULT_TIMER_TEXT = {"show_cd_text": True, **dict.fromkeys(TIMER_TEXT_RANGES, 0)}
KEY_TEXT_ANCHORS = ("Bottom", "Top", "Top-left", "Top-right", "Bottom-left", "Bottom-right", "Center")
KEY_TEXT_RANGES = {"key_text_size": (0, 32), "key_text_x": (-48, 48), "key_text_y": (-48, 48)}
DEFAULT_KEY_TEXT = {"show_key_text": True, "key_text_anchor": "Bottom", **dict.fromkeys(KEY_TEXT_RANGES, 0)}
COUNTER_OFFSET_RANGES = {"counter_x": (-48, 48), "counter_y": (-48, 48)}
DEFAULT_COUNTER_TEXT = {"counter_position": "Top-Left", **dict.fromkeys(COUNTER_OFFSET_RANGES, 0)}
BADGE_OPACITY_RANGE = (0, 100)
DEFAULT_BADGE_OPACITY = 0
EFFECT_DISPLAY_CHOICES = {"Automatic": "", **{f"Slot {slot}": slot for slot in DEBUFF_SLOTS}, "Hidden": "hidden"}
OVERLAY_GRAPHICS = ("Vaal", "Divinity", "Abyssal", "Kalguuran", "Modern")
OVERLAY_ALPHA_MODULES = ("bars", "skills", "buffs", "debuffs", "utility")
OVERLAY_THEME_MODULES = ("bars", "skills", "buffs", "debuffs", "charms", "flasks")
LAYOUT_CONFIG_MODULES = (*OVERLAY_ALPHA_MODULES, "sounds")
DEFAULT_LAYOUT_SPECIFIC_CONFIG = {module: False for module in LAYOUT_CONFIG_MODULES}
APP_THEMES = OVERLAY_GRAPHICS
DEFAULT_OVERLAY_THEME = "Vaal"
APP_VERSION = "1.1.9"
APP_USER_MODEL_ID = "VaalAuras.Poe2Overlay"
DEFAULT_APP_THEME = "Vaal"

DEFAULT_POLL_DELAY = 0.01
FOREGROUND_POLL_INTERVAL = 0.025
DETECTION_SYSTEM_CUDA = "CUDA NVIDIA"
DETECTION_SYSTEM_ROCM = "ROCm AMD"
DETECTION_SYSTEM_DIRECTML = "DirectML"
DETECTION_SYSTEMS = (DETECTION_SYSTEM_CUDA, DETECTION_SYSTEM_ROCM, DETECTION_SYSTEM_DIRECTML)
_LEGACY_DETECTION_SYSTEMS = {
    "CUDA": DETECTION_SYSTEM_CUDA,
    "ROCm": DETECTION_SYSTEM_ROCM,
    "ROCm/HIP": DETECTION_SYSTEM_ROCM,
    "HIP": DETECTION_SYSTEM_ROCM,
}


def normalize_detection_system(value) -> str:
    """Map current or legacy detection system names to canonical labels."""
    if value in DETECTION_SYSTEMS:
        return value
    return _LEGACY_DETECTION_SYSTEMS.get(value, "")


def available_detection_systems(platform: str | None = None, gpus=None) -> tuple[str, ...]:
    """Return detection systems available on the platform for the detected GPUs."""
    target = sys.platform if platform is None else platform
    if target != "win32":
        return (DETECTION_SYSTEM_CUDA, DETECTION_SYSTEM_ROCM)
    if gpus and any(getattr(gpu, "vendor", None) == "NVIDIA" or getattr(gpu, "supports_cuda", False) for gpu in gpus):
        return (DETECTION_SYSTEM_CUDA, DETECTION_SYSTEM_DIRECTML)
    return DETECTION_SYSTEMS


DEFAULT_SETTINGS = {
    "config_version": 23,
    "hotkeys": DEFAULT_HOTKEYS.copy(),
    "detection_system": "",
    "gpu_device": "",
    "show_text": True,
    "resource_display": "Bars",
    "resource_globe_size": 100,
    "resource_globe_sizes": {},
    "resource_globe_order": list(STAT_NAMES),
    "resource_globe_single": {},
    "resource_globe_top": {},
    "resource_globe_texture": "Resource Flow",
    "app_theme": DEFAULT_APP_THEME,
    "ui_corners": "rounded",
    "auto_update_check": True,
    "skipped_update_version": "",
    "last_manual_update_check": 0.0,
    "overlay_graphics": DEFAULT_OVERLAY_THEME,
    "overlay_themes": {},
    "perf_monitor": {
        "enabled": False,
        "show_overlay": False,
        "overlay_position": "Top-Right",
        "unit": "ms",
    },
    "death_recap": {
        "enabled": True,
        "record_replay": True,
        "replay_seconds": 5.0,
        "replay_fps": 30,
        "max_saved_deaths": 30,
        "capture_near_deaths": True,
        "near_death_drop_pct": 25,
        "show_toast": True,
    },
    "show_divinity_wings": False,
    "preview_snap": True,
    "show_skill_change_alerts": True,
    "auto_switch_layout": False,
    "minimize_to_tray": False,
    "auto_save_logs": False,
    "auto_save_log_dir": "",
    "auto_start_on_poe2": False,
    "show_charms": True,
    "charms": {"slot_size": 38, "gap": 1, "empty_glow": False, "positions": {}, "slot_sizes": {}},
    "show_flasks": True,
    "flasks": {"width": 21, "height": 51, "gap": 1, "border": "Square",
               "orientation": "Horizontal", "show_text": False,
               "low_threshold": 0.25, "low_glow": False, "positions": {}, "slot_sizes": {}},
    "overlay_alpha": dict.fromkeys(OVERLAY_ALPHA_MODULES, 100),
    "combat_fade": dict(DEFAULT_COMBAT_FADE),
    "boss_tracking": {
        "enabled": False,
        "cull_enabled": True,
        "cull_threshold": 10,
        "cull_glow": True,
        "cull_glow_color": "#ff3b3b",
        "cull_sound": True,
        "cull_sound_preset": "Alarm.ogg",
        "debuffs_enabled": True,
        "debuff_drop_sound": True,
        "debuff_drop_preset": "Chime.ogg",
        "debuff_drop_cooldown": 2.0,
        "debuff_show_overlay": True,
        "debuff_icon_size": 32,
        "watched_debuffs": [
            "Armour Break", "Bleeding", "Chilled", "Cold Exposure", "Conductivity",
            "Critical Weakness", "Despair", "Electrified", "Elemental Exposure",
            "Elemental Weakness", "Enfeeble", "Fire Exposure", "Flammability",
            "Frozen", "Fully Broken Armour", "Hypothermia", "Ignited", "Impaled",
            "Lightning Exposure", "Pinned", "Poisoned", "Punishment", "Shocked",
            "Temporal Chains", "Vulnerability", "Withered",
        ],
    },
    "show_overlay_in_hideouts": False,
    "remembered_locations": {name: dict(anchor) for name, anchor in DEFAULT_RESOURCE_ANCHORS.items()},
    "ocr_tuning": {
        "use_spatial_memory": True,
        "chroma_reject": 0.68,
        "corridor_margin": 0.52,
        "halo_weight": 0.45,
    },
    "gap": 280,
    "center_x": 960,
    "frame_y": 600,
    "low_life": 0.35,
    **dict.fromkeys(RESOURCE_CONDITIONAL_COLOR_KEYS, True),
    "low_mana": 0.35,
    "low_shield": 0.35,
    "low_ward": 0.35,
    **dict.fromkeys(RESOURCE_BORDER_GLOW_KEYS, False),
    "sound_alerts": {},
    "poll_delay": DEFAULT_POLL_DELAY,
    "monitor": 1,
    "search_zones": {key: list(value) for key, value in SEARCH.items()},
    "bar_visibility": {
        "life": True, "shield": True, "ward": True, "corrupted blood": False,
        "mana": True, "rage": True, "spirit": True, "darkness": True, "valour": True,
    },
    "bar_order_left": ["ward", "shield", "life", "corrupted blood"],
    "bar_order_right": ["rage", "darkness", "spirit", "mana", "valour"],
    "bar_styles": {
        name: dict(BAR_STYLE, height=BAR_HEIGHTS[name], text_format="Values",
                   fill_texture=DEFAULT_FILL_TEXTURES[name],
                   text_alignment="Right" if name in SIDE_ORDER["left"] else "Left",
                   **({"overflow_color": OVERFLOW_COLORS[name], "overflow_texture": DEFAULT_OVERFLOW_TEXTURE,
                       "globe_overflow_texture": DEFAULT_GLOBE_OVERFLOW_TEXTURE}
                      if name in OVERFLOW_COLORS else {}))
        for name in STAT_NAMES
    },
    "bar_positions": {"life": {"x": -363, "y": 32}},
    "layout_anchors": {
        **{key: {"primary": {"target": "screen", "edge": "center", "x": x, "y": y}} for key, (x, y) in {
            "buff_1": (-343.0, 39.0),
            "charm_1": (-344.0, 137.0),
            "flask_life": (-138.5, 49.0),
            "1": (343.0, 39.0),
            "row:1": (0.0, 127.0),
            "ward": (-238.0, 67.5),
            "shield": (-238.0, 83.5),
            "rage": (238.0, 67.5),
            "darkness": (238.0, 125.5),
            "spirit": (238.0, 83.5),
            "mana": (238.0, 104.5),
            "valour": (238.0, 143.5),
            "exerted:infernal cry": (0.0, 54.0),
            "exerted:fortifying cry": (0.0, 43.0),
        }.items()},
        "flask_mana": {
            "primary": {"target": "exerted:infernal cry", "edge": "right", "x": 1.0, "y": -5.5},
            "fallback": {"target": "screen", "edge": "center", "x": 137.5, "y": 54.5},
            "snap_x": {"target": "exerted:fortifying cry", "edge": "right"},
            "snap_y": {"target": "rage", "edge": "above"},
        },
        "buff_4": {
            "primary": {"target": "screen", "edge": "center", "x": -220.0, "y": 39.0},
            "snap_x": {"target": "buff_3", "edge": "right"},
            "snap_y": {"target": "ward", "edge": "above"},
        },
    },
    "layout_presets": {},
    "layout_specific_config": dict(DEFAULT_LAYOUT_SPECIFIC_CONFIG),
    "colors": {
        "life": BAR_COLORS["life"], "life_low": "#ff6b45", "life_low_glow": "#ff0600",
        "shield": BAR_COLORS["shield"], "shield_low": "#ff6b9d", "shield_low_glow": "#65e9ff",
        "ward": BAR_COLORS["ward"], "ward_low": "#b8a8ff", "ward_low_glow": "#74a9ff",
        "mana": BAR_COLORS["mana"], "mana_low": "#62c9ff", "mana_low_glow": "#50b0ff",
        "spirit": BAR_COLORS["spirit"],
        "rage": BAR_COLORS["rage"], "rage_full": "#ffd165",
        "darkness": BAR_COLORS["darkness"], "darkness_full": "#ca87ff",
        "valour": BAR_COLORS["valour"], "valour_full": "#ffe47a", "valour_full_glow": "#ffd165",
        "corrupted blood": BAR_COLORS["corrupted blood"],
        "flask_life": "#c83b35", "flask_mana": "#3868e8",
        "flask_low_glow": "#ff5b45", "charm_empty_glow": "#ff5b45",
        "bg": "#17151c", "line": "#09080c", "early_glow": "#5000ff",
    },
    "skills": {
        "enabled": True,
        "separate_slots": False,
        "slot_size": 44,
        "slot_sizes": {},
        "gap": 1,
        **DEFAULT_TIMER_TEXT,
        **DEFAULT_KEY_TEXT,
        **DEFAULT_COUNTER_TEXT,
        "cd_whole_seconds": False,
        "show_early_glow": False,
        "auto_identify": True,
        "detect_regions": {k: list(v) for k, v in DEFAULT_SKILL_REGIONS.items()},
        "slots": [dict(s, dynamic_cd=False, show_early_glow=False) for s in DEFAULT_SKILL_SLOTS],
        "exerted_counters": {},
        "fuel_counters": {},
    },
    "debuffs": {
        "enabled": True, "show_swipe": True, "positions": {}, "slot_sizes": {}, "bar_widths": {},
        **DEFAULT_TIMER_TEXT,
        "badge_opacity": DEFAULT_BADGE_OPACITY,
        "display_mode": "Icons", "bar_width": DEFAULT_EFFECT_BAR_WIDTH, "bar_color": "",
        "slot_count": DEFAULT_EFFECT_SLOT_COUNT, "icons_per_row": DEFAULT_EFFECT_ICONS_PER_ROW,
        "slot_size": DEBUFF_SLOT_SIZE, "column_gap": DEBUFF_SLOT_GAP, "row_gap": DEBUFF_SLOT_GAP,
        "show_unconfigured": True, "rules": {},
    },
    "buffs": {
        "enabled": True, "show_swipe": True, "positions": {}, "slot_sizes": {}, "bar_widths": {},
        **DEFAULT_TIMER_TEXT,
        "badge_opacity": DEFAULT_BADGE_OPACITY,
        "display_mode": "Icons", "bar_width": DEFAULT_EFFECT_BAR_WIDTH, "bar_color": "",
        "slot_count": DEFAULT_EFFECT_SLOT_COUNT, "icons_per_row": DEFAULT_EFFECT_ICONS_PER_ROW,
        "slot_size": DEBUFF_SLOT_SIZE, "column_gap": DEBUFF_SLOT_GAP, "row_gap": DEBUFF_SLOT_GAP,
        "show_unconfigured": True, "rules": {},
    },
}


def clean_globe_assignments(value, *, whole=None):
    """Keep unique resource assignments. Top arcs require a whole globe."""
    assignments = {}
    if isinstance(value, dict):
        reserved = set(whole.values()) if whole is not None else set()
        for globe in (RESOURCE_GLOBE_POSITIONS if whole is None else whole):
            resource = value.get(globe)
            if resource in STAT_NAMES and resource not in reserved:
                assignments[globe] = resource
                reserved.add(resource)
    return assignments


def dedicated_globe_resources(settings):
    whole = settings.get("resource_globe_single", {})
    top = settings.get("resource_globe_top", {})
    return set(whole.values()) | {top[globe] for globe in whole if globe in top}


def resource_globe_members(settings):
    if settings.get("resource_display") != "Globe":
        return {}
    visibility = settings["bar_visibility"]
    order = tuple(settings.get("resource_globe_order", STAT_NAMES))
    single = settings.get("resource_globe_single", {})
    top = settings.get("resource_globe_top", {})
    dedicated = dedicated_globe_resources(settings)
    globes = {}
    items = tuple(RESOURCE_GLOBE_POSITIONS.items())
    offset = 0
    for index, (globe, positions) in enumerate(items):
        group = order[offset:] if index == len(items) - 1 else order[offset:offset + len(positions)]
        offset += len(positions)
        if globe in single:
            members = {"full": single[globe]}
            if globe in top:
                members["top"] = top[globe]
            globes[globe] = members
            continue
        members = {pos: name for pos, name in zip(positions, group)
                   if name not in dedicated and visibility.get(name, name != "spirit")}
        for name in group[len(positions):]:
            if name in dedicated or not visibility.get(name, name != "spirit"):
                continue
            free = next((pos for pos in positions if pos not in members), None)
            if free is None:
                break
            members[free] = name
        if "bottom" in members and len(members) < len(positions):
            # Only the fourth visible resource occupies the lower arc.
            slot = next(pos for pos in ("top", "left", "right") if pos not in members)
            members[slot] = members.pop("bottom")
        if members:
            globes[globe] = members
    return globes


def clean_resource_textures(style, name, *, migrate_fill_defaults=False):
    """Validate resource textures and migrate legacy overflow settings."""
    result = {}
    fill = style.get("fill_texture")
    if fill == "Animated Orb":
        fill = DEFAULT_FILL_TEXTURES.get(name, "Solid")
    elif migrate_fill_defaults and fill == "Filaments" and name in RESOURCE_MATERIALS:
        fill = RESOURCE_MATERIALS[name]
    if fill in FILL_TEXTURES:
        result["fill_texture"] = fill
    if name not in OVERFLOW_COLORS:
        return result
    legacy = style.get("overflow_colors")
    color = style.get("overflow_color", legacy.get("1") if isinstance(legacy, dict) else None)
    if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        result["overflow_color"] = color.lower()
    texture = style.get("overflow_texture")
    if texture == "Animated Facets":
        texture = "Flowing"
    elif texture == "Faceted":
        texture = "Still Flow"
    if texture in OVERFLOW_TEXTURES:
        result["overflow_texture"] = texture
    globe_texture = style.get("globe_overflow_texture")
    if globe_texture == "Rising Ridges":
        globe_texture = DEFAULT_GLOBE_OVERFLOW_TEXTURE
    if globe_texture in GLOBE_OVERFLOW_TEXTURES:
        result["globe_overflow_texture"] = globe_texture
    return result


def overlay_theme(settings, module, *, available=OVERLAY_GRAPHICS):
    """Resolve a module theme, including the shared setting in older configs."""
    fallback = DEFAULT_OVERLAY_THEME if DEFAULT_OVERLAY_THEME in available else available[0]
    theme = settings.get("overlay_themes", {}).get(module, settings.get("overlay_graphics", fallback))
    return theme if theme in available else fallback


def app_theme_name(settings):
    """Resolve the active application UI theme name."""
    theme = settings.get("app_theme", DEFAULT_APP_THEME) if isinstance(settings, dict) else DEFAULT_APP_THEME
    return theme if theme in APP_THEMES else DEFAULT_APP_THEME


def ui_corners_mode(settings) -> str:
    """Resolve global UI corner style ('rounded' or 'square')."""
    raw = settings.get("ui_corners", "rounded") if isinstance(settings, dict) else "rounded"
    return "square" if str(raw).strip().lower() == "square" else "rounded"


def clean_int_map(raw, valid_keys, low, high) -> dict:
    """Validate and clamp a per-element integer override map."""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for key in valid_keys:
        if key in raw:
            try:
                cleaned[key] = max(low, min(high, int(raw[key])))
            except (TypeError, ValueError, OverflowError):
                pass
    return cleaned


def clean_flask_slot_sizes(raw) -> dict:
    """Validate per-flask width/height overrides."""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for slot in FLASK_SLOT_KEYS:
        entry = raw.get(slot)
        if not isinstance(entry, dict):
            continue
        item = {}
        for field in ("width", "height"):
            if field in entry:
                low, high = FLASK_LAYOUT_RANGES[field]
                try:
                    item[field] = max(low, min(high, int(entry[field])))
                except (TypeError, ValueError, OverflowError):
                    pass
        if item:
            cleaned[slot] = item
    return cleaned


def new_effect_bar(kind=""):
    return {**DEFAULT_SETTINGS["buffs"], "kind": kind, "enabled": bool(kind),
            "show_unconfigured": False, "positions": {}, "slot_sizes": {}, "bar_widths": {}, "rules": {}}


def available_custom_effect_bar(settings, kind):
    kinds = [settings[group]["kind"] for group in CUSTOM_EFFECT_BARS]
    if kinds.count(kind) < CUSTOM_EFFECT_BARS_PER_KIND and "" in kinds:
        return CUSTOM_EFFECT_BARS[kinds.index("")]
    return None


DEFAULT_SETTINGS.update({group: new_effect_bar() for group in CUSTOM_EFFECT_BARS})


def effect_bars(settings, kind=None, *, include_custom=True):
    for group in EFFECT_GROUPS:
        if kind is None or kind == group:
            yield group, group
    if not include_custom:
        return
    for group in CUSTOM_EFFECT_BARS:
        source = settings.get(group, {}).get("kind")
        if source in EFFECT_GROUPS and (kind is None or source == kind):
            yield group, source


def effect_bar_label(group, kind):
    if group == kind:
        return f"Default {kind}"
    return f"{kind[:-1].title()} bar {CUSTOM_EFFECT_BARS.index(group) + 1}"


def effect_capture_enabled(settings, kind, *, include_custom=True):
    return any(settings[group]["enabled"] for group, _ in effect_bars(settings, kind, include_custom=include_custom))


def buff_weapon_set_holds(settings) -> frozenset:
    """Buffs that stay on the overlay until their own timer ends."""
    pairs = []
    for group, _kind in effect_bars(settings, "buffs"):
        cfg = settings.get(group) or {}
        if not isinstance(cfg, dict):
            continue
        rules = cfg.get("rules") or {}
        if not isinstance(rules, dict):
            continue
        if cfg.get("enabled", True):
            pairs.extend(rules.items())
            continue
        for name, rule in rules.items():
            if isinstance(rule, dict) and rule.get("weapon_set_dependency") is False:
                pairs.append((name, rule))
    return weapon_set_hold_names(pairs)


CD_SWIPE_STEPS = 96     # angular resolution of the cooldown swipe
CD_SWIPE_ALPHA = 175    # darkness of the swipe wedge (0-255)
CD_SCAN_SECTORS = 48
CD_SAMPLE_RADII = (0.63, 0.73, 0.82, 0.90)
CD_BRIGHTNESS_CAP = 185.0
CD_MIN_READY_BRIGHTNESS = 12.0
CD_FALLBACK_THRESHOLD = 0.72
CD_GLOW_SECONDS = 1.4
CD_GLOW_FRAME_SECONDS = 1 / 30
CD_GLOW_FRAMES = math.ceil(CD_GLOW_SECONDS / CD_GLOW_FRAME_SECONDS)


def sustained_ready_frame(now):
    # Reverse before the ready animation fades out.
    span = CD_GLOW_FRAMES * 3 // 5
    phase = int(now / CD_GLOW_FRAME_SECONDS) % (2 * span)
    return 1 + min(phase, 2 * span - phase)


def _resolve_app_dir(module_file: str | None = None) -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    path = os.path.dirname(os.path.abspath(module_file or __file__))
    # When running from a compiled .pyz archive (e.g. ...\app\vaalauras.pyz\va_config.pyc),
    # walk up past the archive file so APP_DIR resolves to the containing app folder.
    while path and not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    if os.path.basename(path) == "va_source" and os.path.isfile(os.path.join(path, "va_bars.py")):
        return os.path.dirname(path)
    return path


APP_DIR = _resolve_app_dir()
SETTINGS_PATH = os.path.join(APP_DIR, "va_settings.json")
DATA_DIR = getattr(sys, "_MEIPASS", APP_DIR)
ABILITIES_PATH = resolve_asset("abilities.txt", APP_DIR, DATA_DIR) or os.path.join(DATA_DIR, "abilities.txt")
_BUNDLED_ICON_FOLDER = "va_assets/va_skill_icons"
BUNDLED_ICON_DIRS = tuple(dict.fromkeys((
    os.path.join(APP_DIR, _BUNDLED_ICON_FOLDER),
    os.path.join(DATA_DIR, _BUNDLED_ICON_FOLDER),
    *((asset_uri(_BUNDLED_ICON_FOLDER),) if list_packed_dir(_BUNDLED_ICON_FOLDER) else ()),
)))
LEGACY_ICON_DIR = os.path.join(APP_DIR, "skill_icons")
BUFF_ROOT = resolve_asset_dir("va_assets/va_player_buffs", APP_DIR, DATA_DIR)
DEBUFF_ICON_DIR = resolve_asset_dir("va_assets/va_player_buffs/va_player_debuff_icons", APP_DIR, DATA_DIR)
DEBUFF_LIST_PATH = (
    resolve_asset("va_assets/va_player_buffs/player_debuffs.txt", APP_DIR, DATA_DIR)
    or asset_join(BUFF_ROOT, "player_debuffs.txt")
)
EFFECT_CATALOGS = {
    "debuffs": (DEBUFF_ICON_DIR, DEBUFF_LIST_PATH),
    "buffs": (asset_join(BUFF_ROOT, "icons"), asset_join(BUFF_ROOT, "all_buffs.txt")),
}


def _read_buff_categories():
    categories = {}
    current = None
    try:
        for line in read_asset_text(asset_join(BUFF_ROOT, "buffs_by_category.txt"), encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith("[") and "]" in line:
                current = line[1:line.index("]")].replace("_", " ")
            elif line and current:
                categories.setdefault(line.replace("_", " "), []).append(current)
    except (OSError, ValueError):
        pass
    return categories
