"""VaalAuras application state, settings persistence, and event loop."""

import copy
from datetime import datetime
import gc
import json
import math
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog
from collections import OrderedDict, deque
from pathlib import Path
from tempfile import NamedTemporaryFile

from va_calibration import CalibrationControls
from va_capture import CaptureWorker
from va_capture_backend import (
    _USER32,
    _open_mss,
    get_foreground_window,
    is_app_or_poe2_in_foreground,
    is_poe2_in_foreground,
    is_poe2_running,
    set_foreground_window,
)
from va_config import (
    APP_DIR,
    APP_VERSION,
    DATA_DIR,
    DEFAULT_POLL_DELAY,
    ABILITIES_PATH,
    APP_THEMES,
    BADGE_OPACITY_RANGE,
    BAR_HEIGHT_RANGE,
    RESOURCE_DISPLAY_MODES,
    RESOURCE_GLOBE_POSITIONS,
    RESOURCE_GLOBE_SIZE_RANGE,
    RESOURCE_GLOBE_TEXTURES,
    SKILL_SLOT_SIZE_RANGE,
    clean_flask_slot_sizes,
    clean_globe_assignments,
    clean_int_map,
    resource_globe_members,
    ui_corners_mode,
    BAR_TEXT_ANCHORS,
    BAR_TEXT_FORMATS,
    BAR_W,
    BAR_WIDTH_RANGE,
    BUNDLED_ICON_DIRS,
    CD_GLOW_FRAME_SECONDS,
    CHARM_LAYOUT_RANGES,
    COUNTER_OFFSET_RANGES,
    COUNTER_POSITIONS,
    DEBUFF_LAYOUT_RANGES,
    DEFAULT_BADGE_OPACITY,
    DEFAULT_COMBAT_FADE,
    DEFAULT_KEY_TEXT,
    DEFAULT_RESOURCE_ANCHORS,
    DEFAULT_SETTINGS,
    DETECTION_SYSTEM_CUDA,
    DETECTION_SYSTEM_DIRECTML,
    DETECTION_SYSTEM_ROCM,
    EFFECT_BAR_WIDTH_RANGE,
    EFFECT_DISPLAY_MODES,
    EFFECT_GROUPS,
    EXERTED_HEIGHT_RANGE,
    EXERTED_SEGMENTS_RANGE,
    EXERTED_WIDTH_RANGE,
    STACK_BAR_HEIGHT_RANGE,
    STACK_BAR_SEGMENTS_RANGE,
    STACK_BAR_WIDTH_RANGE,
    FLASK_LABELS,
    FLASK_LAYOUT_RANGES,
    FLASK_ORIENTATIONS,
    FOREGROUND_POLL_INTERVAL,
    CUSTOM_EFFECT_BARS,
    buff_weapon_set_holds,
    effect_bar_label,
    effect_bars,
    effect_capture_enabled,
    ICON_SLOT_GROUPS,
    ICON_SLOT_KEYS,
    KEY_TEXT_ANCHORS,
    KEY_TEXT_RANGES,
    LAYOUT_CONFIG_MODULES,
    LEGACY_DEFAULT_SEARCH,
    LEGACY_ICON_DIR,
    LEGACY_SKILL_ZONE_SCALE,
    LEGACY_V18_SKILL_REGIONS,
    OVERLAY_ALPHA_MODULES,
    OVERLAY_GRAPHICS,
    SAMPLE_VALUES,
    OVERLAY_THEME_MODULES,
    REFERENCE_SIZE,
    SEARCH,
    SETTINGS_PATH,
    SIDE_ORDER,
    SKILL_REGION_ROWS,
    STAT_NAMES,
    RESOURCE_BORDER_GLOW_KEYS,
    RESOURCE_CONDITIONAL_COLOR_KEYS,
    FUEL_HEIGHT_RANGE,
    FUEL_WIDTH_RANGE,
    TIMER_TEXT_RANGES,
    active_fuel_skills,
    active_stack_bars,
    active_warcry_skills,
    available_detection_systems,
    clean_combat_fade,
    clean_exerted_counters,
    clean_fuel_counters,
    clean_resource_textures,
    exerted_bar_key,
    exerted_counter_config,
    fuel_bar_key,
    fuel_counter_config,
    normalize_detection_system,
    parse_stack_bar_key,
)
from va_boss_tracking import BOSS_ICON_SIZE_RANGE, BossTracker, normalize_boss_tracking
from va_charms import charm_name_from_artwork
from va_controls import SettingsControls
from va_death_recap import DeathRecapStore, normalize_death_recap_settings
from va_death_recap_ui import DeathRecapWindow
from va_debuff_rules import normalize_debuff_rules
from va_debuff_tracking import DebuffTracker
from va_effect_glow import EFFECT_GLOW_FPS, GLOW_STYLES, effect_glow_frame
from va_gc import collect_ui_cycles
from va_gpu_backend import (
    cuda_context_active,
    default_detection_system,
    directml_setup_issue,
    enumerate_gpus,
    format_gpu_labels,
    is_backend_torch_installed,
    rocm_setup_issue,
    select_gpu_adapter,
    system_supports_rocm,
)
from va_hotkeys import activate_main_window, create_global_hotkeys, normalize_hotkeys, windows_hotkey_pressed
from va_hud_layout import (
    _editable_layout, _free_hud_position, _migrate_effect_row_order, _move_center_gap,
    _move_layout_origin, _set_effect_geometry, divinity_wing_layout, migrate_skill_row_anchors,
)
from va_layout_anchors import _group_rect, clean_anchors
from va_layout_editor import LayoutEditor
from va_layout_presets import (
    LAYOUT_SLOTS, apply_layout, clean_layout_name, clean_module_configs, clean_skill_fingerprint, default_layout,
    layout_slot_label, layout_snapshot, match_layout_by_skills, skill_bar_fingerprint,
)
from va_layout_share import (
    BAR_PREFIX, IMPORT_SECTIONS, apply_imported_effect_bar, copy_local_layout_sounds, decode_effect_bar,
    decode_layout, encode_effect_bar, encode_layout, select_layout_settings, summarize_share_code,
)
from va_linux import toplevel_window_id as _linux_toplevel_window_id
from va_overlay import ImageTk, OverlayRenderer, _animate_resource_textures, _create_resource_bar, _draw_divinity_wings, _update_resource_bar
from va_perf_monitor import (
    exception_details,
    PERF_OVERLAY_POSITIONS,
    PERF_SAMPLE_INTERVAL,
    PERF_UNIT_MODES,
    PerfOverlayWindow,
    PerfSessionRecorder,
    monitor_refresh_hz,
    process_ram_mb,
    trim_process_working_set,
)
from va_preview import LayoutPreview
from va_resources import SpatialAnchorMemory, Stat
from va_skills import _SkillCatalog, _skill_name_key
from va_sound_alerts import (
    BOSS_ANY_DEBUFF_TARGET,
    DEFAULT_ALERT_VOLUME,
    SoundAlertState,
    SoundPlayer,
    normalize_sound_alerts,
    sound_presets,
)
from va_onboarding import FirstRunSetupDialog
from va_theme import build_panel_sheen, render_modern_canvas_backdrop
from va_tray import SystemTrayIcon, clear_window_taskbar_identity, tray_supported
from va_ui_kit import Win32SlideStage, release_hires_timer
from va_watchdog import hideout_button_area
from va_updater import (
    UPDATE_CHECK_INTERVAL_SECONDS,
    check_for_update,
)


_RAM_TRIM_MB = 250
_RAM_TRIM_DELAY = 5.0
_RAM_TRIM_COOLDOWN = 120.0


_COALESCABLE_MESSAGE_KINDS = frozenset({
    "diagnostic",
    "skills",
    "skill_exerted",
    "skill_stages",
    "charms",
    "flasks",
    "buffs",
    "debuffs",
    "gray_skill_bar",
    "safe_area",
    "player_dead",
    "boss_frame",
    "gc_collect",
})
_CRITICAL_MESSAGE_KINDS = frozenset({
    "status",
    "auto_calibration",
    "character_relogged",
    "skill_assignments",
    "skill_rescan",
    "skill_keybinds",
    "game_screen",
    "update_check",
    "schedule_save",
    "death_recap_saved",
    "death_recap_enriched",
})
_MAX_QUEUED_EVENTS = 256
_MANUAL_UPDATE_COOLDOWN_SECONDS = 60 * 60


class _CoalescingMessageQueue:
    """Bounded thread-safe worker-to-UI queue that coalesces latest-state snapshots."""

    def __init__(self, max_events: int = _MAX_QUEUED_EVENTS):
        self._lock = threading.Lock()
        self._max_events = max(16, int(max_events))
        self._entries = deque()
        self._coalesced = {}

    def put(self, item):
        kind = item[0] if isinstance(item, tuple) and len(item) >= 2 else None
        with self._lock:
            if kind in _COALESCABLE_MESSAGE_KINDS:
                if kind == "gc_collect" and kind in self._coalesced:
                    prev = self._coalesced[kind][1]
                    curr = item[1]
                    if (isinstance(prev, tuple) and isinstance(curr, tuple)
                            and len(prev) == 2 and len(curr) == 2):
                        item = (kind, (bool(prev[0] or curr[0]), bool(prev[1] or curr[1])))
                slot = self._coalesced.get(kind)
                if slot is not None:
                    slot[1] = item[1]
                    return
                slot = [kind, item[1]]
                self._coalesced[kind] = slot
                self._entries.append(slot)
                return

            if len(self._entries) >= self._max_events:
                for idx, existing in enumerate(self._entries):
                    existing_kind = existing[0] if isinstance(existing, list) else (
                        existing[0] if isinstance(existing, tuple) and existing else None
                    )
                    if (existing_kind not in _CRITICAL_MESSAGE_KINDS
                            and existing_kind not in _COALESCABLE_MESSAGE_KINDS):
                        del self._entries[idx]
                        break
                else:
                    dropped = self._entries.popleft()
                    if isinstance(dropped, list):
                        self._coalesced.pop(dropped[0], None)
            self._entries.append(item)

    def get_nowait(self):
        with self._lock:
            if not self._entries:
                raise queue.Empty
            item = self._entries.popleft()
            if isinstance(item, list):
                kind, value = item[0], item[1]
                if self._coalesced.get(kind) is item:
                    del self._coalesced[kind]
                return (kind, value)
            return item

    def empty(self) -> bool:
        with self._lock:
            return not self._entries

    def qsize(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._coalesced.clear()


class VaalAurasApp(SettingsControls, LayoutPreview, OverlayRenderer, CalibrationControls, CaptureWorker):
    """Coordinate the UI, capture worker, and persisted settings."""

    def __init__(self, root):
        self.root = root
        self.settings = self._load_settings()
        self.skill_catalog = _SkillCatalog(ABILITIES_PATH, BUNDLED_ICON_DIRS, LEGACY_ICON_DIR)
        self.anchor_memory = SpatialAnchorMemory(self.settings.get("remembered_locations", {}))
        self._stats_version = 0
        self._skills_version = 0
        self._skill_switch_prompt = None
        self._skill_switch_signature = frozenset()
        self._dismissed_skill_switches = set()
        self._auto_switched_layout_sig = None
        self._skill_rescan_request = None
        self._layout_version = 0
        self.stats = {name: Stat(on_change=self._bump_stats_version) for name in STAT_NAMES}
        self.status = "stopped"
        self._in_safe_area = None
        self._area_name = None
        self._skill_bar_gray = False
        self._overlay_visibility_override = None
        self._skill_cooldown_modifier_percent = 0.0
        self._skill_cooldown_multiplier = 1.0
        self._game_screen_open = False
        self._player_dead = False
        self._player_dead_at = 0.0
        self._effect_trackers = {group: DebuffTracker() for group in EFFECT_GROUPS}
        self._effect_ui = {}
        self._effect_catalog_icons = {}
        self._effect_sound_names = {}
        self._effect_add_buttons = {}
        self.regions = {}
        self.worker = None
        self.stop_event = None
        self.messages = _CoalescingMessageQueue()
        self._sound_alert_state = SoundAlertState()
        self._sound_player = SoundPlayer()
        self.calibration_requested = threading.Event()
        self._calibration_only = False
        self._calibration_notice_until = 0.0
        self.calibration_photo = None
        self.overlay = None
        self.overlay_canvas = None
        self._overlay_surfaces = []
        self.save_job = None
        self.swatches = {}
        self.monitor_options = []
        self._cached_monitor = None
        self.gpu_options = enumerate_gpus()
        self._ensure_detection_defaults()
        self.last_overlay_raise = 0.0
        self.overlay_test_mode = False
        self.layout_editor = None
        self._unlock_keys_down = False
        self._hotkey_capture = False
        self._layout_controls = {}

        self.scroll_canvas = None
        self.scroll_inner = None
        self.scroll_window_id = None

        self._skill_cooldown_states = {}
        self._skill_counts = {}
        self._skill_glory = {}
        self._skill_exerted = {}
        self._skill_stages = {}
        self._charm_views = ()
        self._flask_views = ()
        self._boss_tracker = BossTracker()
        self._boss_cull_view = None
        self._boss_debuff_views = ()
        self._boss_log_present = False
        self._skill_calibration = (None, {})
        self._skill_slot_rects = {}
        self._drag_source = None
        self._drag_target = None
        self._bar_drag = None
        self._selected_bars = ("life",)
        self._inspected_bar = "life"
        self._selected_skill_elements = ()
        self._selected_effect_slots = ()
        self._preview_transform = (0, 0, 1.0)
        self._preview_fit_key = None
        self._preview_bars = {}
        self._preview_skill_rows = {}
        self._preview_hidden_bars = ()
        self._preview_hidden_skills = ()
        self._preview_effects = {}
        self._effect_slot_rects = {}
        self._icon_cache = OrderedDict()
        self._swipe_cache = OrderedDict()
        self._glow_cache = OrderedDict()
        self._effect_glow_photos = OrderedDict()
        self._sample_glow_start = time.monotonic()
        self._cd_font_cache = OrderedDict()
        self._skill_name_vars = {}
        self._skill_cd_vars = {}
        self._skill_dynamic_cd_vars = {}
        self._skill_key_labels = {}
        self._skill_key_vars = {}
        self._syncing_skill_controls = False
        self._ui_dirty_counter = 0
        self._last_ui_status = None
        self._last_preview_sig = None
        self._last_overlay_ver = None
        self._overlay_cache = {"layout_sig": None, "bars": {}, "skills": {}, "exerted": {}, "fuel": {}, "stack_bars": {}, "effects": {}}
        self.settings["combat_fade"] = clean_combat_fade(self.settings.get("combat_fade"))
        self.settings["boss_tracking"] = normalize_boss_tracking(self.settings.get("boss_tracking"))
        self._last_combat_at = 0.0
        self._overlay_fade_factor = 1.0
        self.perf_monitor = PerfSessionRecorder()
        self.perf_monitor.set_enabled(bool(self.settings.get("perf_monitor", {}).get("enabled", False)))
        self.perf_monitor.record_event("session", "VaalAuras started.")
        self._perf_overlay = None
        dr_cfg = normalize_death_recap_settings(self.settings.get("death_recap"))
        self.settings["death_recap"] = dr_cfg
        self.death_recap_store = DeathRecapStore(max_saved=dr_cfg["max_saved_deaths"])
        self._death_recap_window = None
        self._death_recap_version = 0
        self._last_perf_sample_at = 0.0
        self._ram_high_since = None
        self._ram_trim_after = 0.0
        self._perf_graph_ram_measured = False
        self._deferred_gc = None
        self._last_logged_diag = None
        self._last_logged_overlay = None
        self._last_logged_overlay_layout = None
        self._quit_prompt = None
        self._crash_log_path = None
        self._available_update = None
        self._update_check_job = None
        self._update_countdown_job = None
        self._update_prompt = None
        self._update_check_inflight = False
        self._tray_icon = None
        self._poe2_launch_job = None
        self._manual_stop_while_poe2 = False
        self._onboarding_dialog = None

        self._style()
        self._build_ui()
        self._sync_perf_monitor_ui()
        self._sync_death_recap_ui()
        self._style_windows_title_bar(root)
        self._hotkeys = None
        self._start_hotkeys(self.settings["hotkeys"])
        root.bind("<Destroy>", self._close_hotkeys, add="+")
        root.bind("<Unmap>", self._on_root_unmap, add="+")
        if getattr(self, "_settings_migrated", False):
            self._save_settings()
        self.root.after(50, self._tick)
        self.root.after(40, self._poll_layout_shortcut)
        self.root.after(500, self._refresh_monitors)
        if not any(arg == "--smoke-test" or arg.startswith("--smoke-test=") for arg in sys.argv[1:]):
            self._sync_tray_icon()
            self._poe2_launch_job = self.root.after(2000, self._poll_poe2_launch)
            if self._first_launch:
                root.after_idle(self._choose_resource_layout)
            elif self.settings.get("auto_update_check", True):
                self._update_check_job = self.root.after(3500, lambda: self._check_for_updates_async(manual=False))

    def _live_sound_alerts(self, group):
        return (self._tracks_sound(group) and self.status in ("running", "warning")
                and not self._calibration_only and not self._game_screen_open)

    def _play_sound_alert(self, group, key, *, preview=False):
        sound = self.settings["sound_alerts"].get(group, {}).get(key)
        if not sound:
            return
        if not preview:
            state = getattr(self, "_sound_alert_state", None)
            cooldown = float(sound.get("cooldown", 0.0) or 0.0)
            if state is not None and not state.can_play(group, key, cooldown, time.monotonic()):
                return
        filename = sound.get("file")
        path = Path(filename) if filename else self._sound_presets.get(sound["preset"])
        try:
            if path is None:
                raise RuntimeError(f"Preset {sound['preset']} could not be found.")
            self._sound_player.play(path, volume=sound.get("volume", DEFAULT_ALERT_VOLUME))
        except RuntimeError as error:
            self._sound_alert_notice.set(str(error))
            perf_mon = getattr(self, "perf_monitor", None)
            if perf_mon is not None:
                perf_mon.record_event("error", "Sound alert could not play", group=group, target=key,
                                      exception=type(error).__name__)
        else:
            self._sound_alert_notice.set("")

    def _effect_rules_map(self, kind):
        merged = {}
        for group, _ in effect_bars(self.settings, kind):
            if not self.settings[group].get("enabled", True):
                continue
            for name, rule in self.settings[group].get("rules", {}).items():
                if name not in merged:
                    merged[name] = dict(rule)
                else:
                    for field in ("threshold_op", "threshold_value", "threshold_unit", "expire_seconds",
                                  "show_when_missing", "weapon_set_dependency"):
                        if field not in rule:
                            continue
                        if field == "weapon_set_dependency":
                            if rule.get(field) is True:
                                merged[name][field] = True
                        elif field not in merged[name]:
                            merged[name][field] = rule[field]
        return merged

    def _emit_sound_alerts(self, group, keys):
        if keys and is_poe2_in_foreground():
            for key in keys:
                self._play_sound_alert(group, key)

    def _bump_stats_version(self):
        self._stats_version += 1

    def _reset_resource_readings(self):
        for stat in self.stats.values():
            stat.reset()
        self._bump_stats_version()

    def _load_settings(self):
        missing = False
        try:
            try:
                file = open(SETTINGS_PATH, "r", encoding="utf-8")
            except FileNotFoundError:
                legacy_path = Path(SETTINGS_PATH).with_name("poe_bars_settings.json")
                file = legacy_path.open("r", encoding="utf-8")
            with file:
                loaded = json.load(file)
        except FileNotFoundError:
            loaded = {}
            missing = True
        except (OSError, ValueError):
            loaded = {}
        settings = self._settings_with_presets(loaded)
        self._first_launch = missing
        if self._first_launch:
            apply_layout(settings, default_layout("Bars"))
        return settings

    def _settings_with_presets(self, loaded):
        settings = self._settings_from_data(loaded)
        migrated = self._settings_migrated
        presets = loaded.get("layout_presets") if isinstance(loaded, dict) else None
        if isinstance(presets, dict):
            # Layout presets were introduced in version 16 and share the file's version.
            try:
                preset_version = max(16, int(loaded.get("config_version", 16)))
            except (TypeError, ValueError, OverflowError):
                preset_version = 16
            for slot in LAYOUT_SLOTS:
                preset = presets.get(slot)
                if isinstance(preset, dict):
                    normalized = self._settings_from_data({**preset, "config_version": preset_version})
                    migrated |= self._settings_migrated
                    for group in CUSTOM_EFFECT_BARS:
                        if group not in preset:
                            normalized.pop(group, None)
                    snap = layout_snapshot(normalized, name=preset.get("name", ""))
                    cleaned_mc = clean_module_configs(
                        preset.get("module_configs"), migrate_fill_defaults=preset_version < 21,
                    )
                    if cleaned_mc:
                        snap["module_configs"] = cleaned_mc
                    fp = clean_skill_fingerprint(preset.get("skill_fingerprint"))
                    if not fp and cleaned_mc and isinstance(cleaned_mc.get("skills"), dict):
                        fp = skill_bar_fingerprint(cleaned_mc["skills"].get("slots", ()))
                    if fp:
                        snap["skill_fingerprint"] = fp
                    settings["layout_presets"][slot] = snap
        self._settings_migrated = migrated
        return settings

    def _settings_from_data(self, loaded):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        loaded_version = DEFAULT_SETTINGS["config_version"]
        try:
            if isinstance(loaded, dict) and loaded:
                try:
                    loaded_version = int(loaded.get("config_version", 6))
                except (TypeError, ValueError):
                    loaded_version = 6
                if loaded_version < 19:
                    for key in ("bar_positions", "layout_anchors"):
                        if key not in loaded:
                            settings[key].clear()
                for key, value in loaded.items():
                    if key == "hotkeys":
                        settings[key] = normalize_hotkeys(value, migrate_ctrl_defaults=loaded_version < 20)
                    elif key == "sound_alerts":
                        settings[key] = normalize_sound_alerts(value)
                    elif key == "colors" and isinstance(value, dict):
                        settings["colors"].update({k: v for k, v in value.items()
                                                   if k in settings["colors"] and isinstance(v, str)
                                                   and (not k.endswith("_glow") or re.fullmatch(r"#[0-9a-fA-F]{6}", v))})
                    elif key == "bar_visibility" and isinstance(value, dict):
                        settings[key].update({k: bool(v) for k, v in value.items() if k in STAT_NAMES})
                    elif key == "search_zones" and isinstance(value, dict):
                        for side in ("left", "right"):
                            zone = value.get(side)
                            if isinstance(zone, (list, tuple)) and len(zone) == 4:
                                try: settings[key][side] = [int(v) for v in zone]
                                except (TypeError, ValueError): pass
                    elif key in ("bar_order_left", "bar_order_right") and isinstance(value, list):
                        side = "left" if key.endswith("left") else "right"
                        allowed = SIDE_ORDER[side]
                        cleaned = list(dict.fromkeys(n for n in value if n in allowed))
                        if side == "right" and "darkness" not in cleaned and "rage" in cleaned:
                            if loaded_version < 17 and cleaned == ["rage", "mana", "spirit"]:
                                cleaned = DEFAULT_SETTINGS[key].copy()
                            else:
                                cleaned.insert(cleaned.index("rage") + 1, "darkness")
                        settings[key] = cleaned + [n for n in allowed if n not in cleaned]
                    elif key == "skills" and isinstance(value, dict):
                        if isinstance(value.get("detect_regions"), dict):
                            for k, v in value["detect_regions"].items():
                                if isinstance(v, (list, tuple)) and len(v) == 4:
                                    try: settings["skills"]["detect_regions"][k] = [int(x) for x in v]
                                    except (TypeError, ValueError): pass
                        if isinstance(value.get("slots"), list):
                            new_slots = []
                            for s in value["slots"]:
                                if isinstance(s, dict) and "id" in s:
                                    try: cd_val = float(s.get("cooldown", 0.0))
                                    except (TypeError, ValueError): cd_val = 0.0
                                    try:
                                        row = int(s.get("row", 0))
                                    except (TypeError, ValueError, OverflowError):
                                        continue
                                    name = str(s.get("name", ""))
                                    name_key = _skill_name_key(name)
                                    if name_key == "kelari's judgment":
                                        name = "Kelari's Judgement"
                                    elif name_key == "spirits of ngamahu":
                                        name = "Spirit of Ngamahu"
                                    entry = {
                                        "id": str(s.get("id", "")),
                                        "key": str(s.get("key", "")),
                                        "name": name,
                                        "icon": str(s.get("icon", "")),
                                        "row": row,
                                        "detect_id": str(s.get("detect_id", s.get("key", ""))),
                                        "cooldown": max(0.0, cd_val) if math.isfinite(cd_val) else 0.0,
                                        "dynamic_cd": s.get("dynamic_cd") is True,
                                        "enabled": s["enabled"] if isinstance(s.get("enabled"), bool) else True,
                                        "show_early_glow": s.get("glow_style") in GLOW_STYLES[1:],
                                    }
                                    if s.get("glow_style") in GLOW_STYLES:
                                        entry["glow_style"] = s["glow_style"]
                                    if s.get("key_custom") is True:
                                        entry["key_custom"] = True
                                    if isinstance(s.get("glory"), bool):
                                        entry["glory"] = s["glory"]
                                    if s.get("counter_pos") in COUNTER_POSITIONS:
                                        entry["counter_pos"] = s["counter_pos"]
                                    if isinstance(s.get("stage_cooldowns"), dict):
                                        st_cds = {}
                                        for st_k, st_v in s["stage_cooldowns"].items():
                                            if isinstance(st_k, str) and st_k:
                                                try:
                                                    fv = float(st_v)
                                                    if math.isfinite(fv) and fv >= 0:
                                                        st_cds[st_k] = fv
                                                except (TypeError, ValueError):
                                                    pass
                                        if st_cds:
                                            entry["stage_cooldowns"] = st_cds
                                    new_slots.append(entry)
                            if new_slots:
                                settings["skills"]["slots"] = new_slots
                        for k in ("slot_size", "gap", "show_cd_text",
                                  "auto_identify", "enabled", "separate_slots", "show_key_text",
                                  "cd_text_size", "cd_text_x", "cd_text_y",
                                  "key_text_size", "key_text_x", "key_text_y"):
                            if k in value:
                                settings["skills"][k] = value[k]
                        if value.get("counter_position") in COUNTER_POSITIONS:
                            settings["skills"]["counter_position"] = value["counter_position"]
                        for field, (low, high) in COUNTER_OFFSET_RANGES.items():
                            if field in value:
                                try:
                                    settings["skills"][field] = max(low, min(high, int(value[field])))
                                except (TypeError, ValueError, OverflowError):
                                    pass
                        if "exerted_counters" in value:
                            settings["skills"]["exerted_counters"] = clean_exerted_counters(
                                value.get("exerted_counters")
                            )
                        if "fuel_counters" in value:
                            settings["skills"]["fuel_counters"] = clean_fuel_counters(
                                value.get("fuel_counters")
                            )
                        if "slot_sizes" in value:
                            valid_sids = tuple(s["id"] for s in settings["skills"]["slots"])
                            settings["skills"]["slot_sizes"] = clean_int_map(
                                value.get("slot_sizes"), valid_sids, *SKILL_SLOT_SIZE_RANGE,
                            )
                        if value.get("key_text_anchor") in KEY_TEXT_ANCHORS:
                            settings["skills"]["key_text_anchor"] = value["key_text_anchor"]
                        if isinstance(value.get("cd_whole_seconds"), bool):
                            settings["skills"]["cd_whole_seconds"] = value["cd_whole_seconds"]
                    elif key in ICON_SLOT_KEYS and isinstance(value, dict):
                        if key in CUSTOM_EFFECT_BARS and value.get("kind") in EFFECT_GROUPS:
                            settings[key]["kind"] = value["kind"]
                        if key in (*EFFECT_GROUPS, *CUSTOM_EFFECT_BARS):
                            for field in ("enabled", "show_swipe", "show_unconfigured", "show_cd_text"):
                                if isinstance(value.get(field), bool) and (
                                    field != "show_unconfigured" or key in EFFECT_GROUPS
                                ):
                                    settings[key][field] = value[field]
                            if key in CUSTOM_EFFECT_BARS and value.get("display_mode") in EFFECT_DISPLAY_MODES:
                                settings[key]["display_mode"] = value["display_mode"]
                            bar_color = value.get("bar_color")
                            if isinstance(bar_color, str) and (bar_color == "" or re.fullmatch(r"#[0-9a-fA-F]{6}", bar_color)):
                                settings[key]["bar_color"] = bar_color
                            settings[key]["rules"] = normalize_debuff_rules(value.get("rules"))
                        elif key == "charms":
                            if isinstance(value.get("empty_glow"), bool):
                                settings[key]["empty_glow"] = value["empty_glow"]
                        elif key == "flasks":
                            if value.get("border") in ("Rounded", "Square"):
                                settings[key]["border"] = value["border"]
                            orientation = value.get("orientation", "Vertical")
                            if orientation in FLASK_ORIENTATIONS:
                                settings[key]["orientation"] = orientation
                            if isinstance(value.get("show_text"), bool):
                                settings[key]["show_text"] = value["show_text"]
                            if isinstance(value.get("low_glow"), bool):
                                settings[key]["low_glow"] = value["low_glow"]
                            if "low_threshold" in value:
                                try:
                                    settings[key]["low_threshold"] = max(0.0, min(0.5, float(value["low_threshold"])))
                                except (TypeError, ValueError, OverflowError):
                                    pass
                        ranges = (CHARM_LAYOUT_RANGES if key == "charms"
                                  else FLASK_LAYOUT_RANGES if key == "flasks"
                                  else {**DEBUFF_LAYOUT_RANGES, **TIMER_TEXT_RANGES, "badge_opacity": BADGE_OPACITY_RANGE})
                        for field, (low, high) in ranges.items():
                            try:
                                settings[key][field] = max(low, min(high, int(value[field])))
                            except (KeyError, TypeError, ValueError, OverflowError):
                                pass
                        positions = value.get("positions")
                        if isinstance(positions, dict):
                            for slot in ICON_SLOT_KEYS[key]:
                                try:
                                    position = positions[slot]
                                    settings[key]["positions"][slot] = _free_hud_position(
                                        int(position["x"]), int(position["y"])
                                    )
                                except (KeyError, TypeError, ValueError, OverflowError):
                                    pass
                        if "slot_sizes" in value:
                            if key == "flasks":
                                settings[key]["slot_sizes"] = clean_flask_slot_sizes(value.get("slot_sizes"))
                            else:
                                size_range = (CHARM_LAYOUT_RANGES if key == "charms" else DEBUFF_LAYOUT_RANGES)["slot_size"]
                                settings[key]["slot_sizes"] = clean_int_map(
                                    value.get("slot_sizes"), ICON_SLOT_KEYS[key], *size_range,
                                )
                        if key in (*EFFECT_GROUPS, *CUSTOM_EFFECT_BARS) and "bar_widths" in value:
                            settings[key]["bar_widths"] = clean_int_map(
                                value.get("bar_widths"), ICON_SLOT_KEYS[key], *EFFECT_BAR_WIDTH_RANGE,
                            )
                    elif key == "layout_anchors":
                        settings[key] = clean_anchors(value)
                    elif key == "layout_specific_config" and isinstance(value, dict):
                        for module in LAYOUT_CONFIG_MODULES:
                            if isinstance(value.get(module), bool):
                                settings[key][module] = value[module]
                    elif key == "bar_styles" and isinstance(value, dict):
                        for name, style in value.items():
                            if name not in STAT_NAMES or not isinstance(style, dict):
                                continue
                            settings[key][name].update(clean_resource_textures(
                                style, name, migrate_fill_defaults=loaded_version < 21,
                            ))
                            if style.get("border") in ("Rounded", "Square"):
                                settings[key][name]["border"] = style["border"]
                            if isinstance(style.get("font"), str) and style["font"].strip():
                                settings[key][name]["font"] = style["font"]
                            if style.get("text_format") in BAR_TEXT_FORMATS:
                                settings[key][name]["text_format"] = style["text_format"]
                            if style.get("text_alignment") in tuple(BAR_TEXT_ANCHORS):
                                settings[key][name]["text_alignment"] = style["text_alignment"]
                            for field, (low, high) in (("size", (0, 36)), ("height", BAR_HEIGHT_RANGE),
                                                       ("fixed_width", BAR_WIDTH_RANGE)):
                                try:
                                    settings[key][name][field] = max(low, min(high, int(style[field])))
                                except (KeyError, TypeError, ValueError, OverflowError):
                                    pass
                    elif key == "bar_positions" and isinstance(value, dict):
                        settings[key].clear()
                        for name, position in value.items():
                            if name not in STAT_NAMES or not isinstance(position, dict):
                                continue
                            try:
                                if position.get("edge") in ("above", "below"):
                                    placement = {"edge": position["edge"], "rank": int(position.get("rank", 0))}
                                    if "bar" in position:
                                        target = position["bar"]
                                        if target not in STAT_NAMES or target == name:
                                            continue
                                        placement["bar"] = target
                                    else:
                                        placement["row"] = int(position["row"])
                                    settings[key][name] = placement
                                elif "x" in position and "y" in position:
                                    settings[key][name] = _free_hud_position(
                                        int(position["x"]), int(position["y"]), int(position.get("width", BAR_W))
                                    )
                            except (KeyError, TypeError, ValueError, OverflowError):
                                pass
                    elif key == "remembered_locations" and isinstance(value, dict):
                        settings["remembered_locations"] = value
                    elif key == "ocr_tuning" and isinstance(value, dict):
                        for tk_k, tk_v in value.items():
                            if tk_k in settings["ocr_tuning"]:
                                settings["ocr_tuning"][tk_k] = tk_v
                    elif key == "detection_system":
                        if value == "":
                            settings[key] = ""
                        elif (normalized := normalize_detection_system(value)):
                            settings[key] = normalized
                    elif key == "gpu_device":
                        if isinstance(value, str):
                            settings[key] = value
                    elif key == "app_theme":
                        if value in APP_THEMES:
                            settings[key] = value
                    elif key == "overlay_graphics":
                        if value in OVERLAY_GRAPHICS:
                            settings[key] = value
                    elif key == "resource_display":
                        if value in RESOURCE_DISPLAY_MODES:
                            settings[key] = value
                    elif key == "resource_globe_size":
                        if type(value) is int:
                            low, high = RESOURCE_GLOBE_SIZE_RANGE
                            settings[key] = max(low, min(high, value))
                    elif key == "resource_globe_sizes":
                        settings[key] = clean_int_map(value, RESOURCE_GLOBE_POSITIONS, *RESOURCE_GLOBE_SIZE_RANGE)
                    elif key == "resource_globe_order":
                        if isinstance(value, list) and all(isinstance(name, str) for name in value):
                            names = set(value)
                            if len(names) == len(value) and set(STAT_NAMES) - {"valour", "corrupted blood"} <= names <= set(STAT_NAMES):
                                settings[key] = value + [name for name in STAT_NAMES if name not in names]
                    elif key == "resource_globe_texture":
                        if value in RESOURCE_GLOBE_TEXTURES:
                            settings[key] = value
                    elif key == "resource_globe_single":
                        settings[key] = clean_globe_assignments(value)
                    elif key == "overlay_alpha":
                        if isinstance(value, dict):
                            for module in OVERLAY_ALPHA_MODULES:
                                try:
                                    settings[key][module] = max(0, min(100, int(value[module])))
                                except (KeyError, TypeError, ValueError, OverflowError):
                                    pass
                    elif key == "overlay_themes":
                        if isinstance(value, dict):
                            settings[key] = {module: theme for module, theme in value.items()
                                             if module in OVERLAY_THEME_MODULES and theme in OVERLAY_GRAPHICS}
                    elif key == "perf_monitor" and isinstance(value, dict):
                        if isinstance(value.get("enabled"), bool):
                            settings[key]["enabled"] = value["enabled"]
                        if isinstance(value.get("show_overlay"), bool):
                            settings[key]["show_overlay"] = value["show_overlay"]
                        if value.get("overlay_position") in PERF_OVERLAY_POSITIONS:
                            settings[key]["overlay_position"] = value["overlay_position"]
                        if value.get("unit") in PERF_UNIT_MODES:
                            settings[key]["unit"] = value["unit"]
                    elif key == "death_recap" and isinstance(value, dict):
                        settings[key] = normalize_death_recap_settings(value)
                    elif key == "combat_fade" and isinstance(value, dict):
                        settings[key] = clean_combat_fade(value)
                    elif key == "boss_tracking" and isinstance(value, dict):
                        settings[key] = normalize_boss_tracking(value)
                    elif key in ("show_overlay_in_hideouts", "show_charms", "show_flasks", "show_divinity_wings",
                                 "preview_snap", "show_skill_change_alerts", "auto_switch_layout",
                                 "minimize_to_tray", "auto_save_logs", "auto_start_on_poe2", "auto_update_check"):
                        if isinstance(value, bool):
                            settings[key] = value
                    elif key == "auto_save_log_dir":
                        if isinstance(value, str):
                            settings[key] = value.strip()
                    elif key in (*RESOURCE_CONDITIONAL_COLOR_KEYS, *RESOURCE_BORDER_GLOW_KEYS):
                        if isinstance(value, bool):
                            settings[key] = value
                    elif key in ("low_mana", "low_shield", "low_ward"):
                        try:
                            settings[key] = max(0.05, min(0.95, float(value)))
                        except (TypeError, ValueError, OverflowError):
                            pass
                    elif key in ("gap", "center_x", "frame_y"):
                        try:
                            settings[key] = int(value)
                        except (TypeError, ValueError, OverflowError):
                            pass
                    elif key == "last_manual_update_check":
                        if type(value) in (int, float) and 0 <= value <= time.time():
                            settings[key] = value
                    elif key in settings and key not in (*CUSTOM_EFFECT_BARS, "colors", "bar_visibility", "search_zones", "skills", "debuffs", "buffs", "charms", "flasks", "layout_presets", "layout_specific_config",
                                                         "remembered_locations", "ocr_tuning", "bar_styles", "bar_positions", "resource_globe_sizes", "perf_monitor", "death_recap", "combat_fade", "boss_tracking"):
                        settings[key] = value
        except (OSError, json.JSONDecodeError, TypeError): pass

        settings["resource_globe_top"] = clean_globe_assignments(
            settings["resource_globe_top"], whole=settings["resource_globe_single"],
        )
        self._settings_migrated = loaded_version < DEFAULT_SETTINGS["config_version"]
        if loaded_version < 7:
            # Compact the saved Q/E/R/T/F and LMB/MMB/RMB layouts as a whole.
            # Scaling the complete row (rather than each rectangle independently)
            # tightens both each detection box and the gaps between neighbouring boxes.
            regions = settings.get("skills", {}).get("detect_regions", {})
            for group_keys in (("Q", "E", "R", "T", "F"), ("LMB", "MMB", "RMB")):
                valid = [k for k in group_keys if isinstance(regions.get(k), (list, tuple)) and len(regions[k]) == 4]
                if len(valid) < 2:
                    continue
                try:
                    boxes = {k: [float(v) for v in regions[k]] for k in valid}
                    cx = (min(b[0] for b in boxes.values()) + max(b[2] for b in boxes.values())) * 0.5
                    cy = (min(b[1] for b in boxes.values()) + max(b[3] for b in boxes.values())) * 0.5
                    for k, b in boxes.items():
                        regions[k] = [
                            int(round(cx + (b[0] - cx) * LEGACY_SKILL_ZONE_SCALE)),
                            int(round(cy + (b[1] - cy) * LEGACY_SKILL_ZONE_SCALE)),
                            int(round(cx + (b[2] - cx) * LEGACY_SKILL_ZONE_SCALE)),
                            int(round(cy + (b[3] - cy) * LEGACY_SKILL_ZONE_SCALE)),
                        ]
                except (TypeError, ValueError):
                    pass

        if loaded_version < 8:
            # Replace only untouched factory scan boxes. User-drawn zones remain intact.
            for side in ("left", "right"):
                try:
                    current = tuple(int(v) for v in settings["search_zones"][side])
                except (KeyError, TypeError, ValueError):
                    current = None
                if current == LEGACY_DEFAULT_SEARCH[side]:
                    settings["search_zones"][side] = list(SEARCH[side])

        if tuple(settings["search_zones"]["left"]) == (38, 784, 220, 873):
            settings["search_zones"]["left"] = list(SEARCH["left"])
            self._settings_migrated = True
        if tuple(settings["search_zones"]["right"]) in ((1725, 784, 1885, 873), (1725, 784, 1920, 918)):
            settings["search_zones"]["right"] = list(SEARCH["right"])
            self._settings_migrated = True

        if loaded_version < 15:
            # Keep the saved left-hand slot geometry for buffs and reflect it for debuffs.
            buffs, debuffs = settings["buffs"], settings["debuffs"]
            for field in ("slot_size", "icons_per_row", "column_gap", "row_gap"):
                buffs[field] = debuffs[field]
            positions = debuffs["positions"]
            buffs["positions"] = positions
            debuffs["positions"] = {
                slot: _free_hud_position(-position["x"] - debuffs["slot_size"], position["y"])
                for slot, position in positions.items()
            }

        if loaded_version < 17:
            _migrate_effect_row_order(settings)

        # Auto-calibration could save the upper bevel coordinates instead of artwork bounds.
        regions = settings["skills"]["detect_regions"]
        for row in SKILL_REGION_ROWS:
            if all(all(abs(saved - old) <= 6 for saved, old in zip(regions[key], LEGACY_V18_SKILL_REGIONS[key]))
                   and abs(regions[key][1] - LEGACY_V18_SKILL_REGIONS[key][1]) <= 2
                   and abs(regions[key][3] - LEGACY_V18_SKILL_REGIONS[key][3]) <= 2
                   for key in row):
                for key in row:
                    regions[key] = DEFAULT_SETTINGS["skills"]["detect_regions"][key].copy()
                self._settings_migrated = True

        # Fill missing anchors without overwriting saved placements.
        stored_anchors = settings.get("remembered_locations", {})
        merged_anchors = {name: dict(anchor) for name, anchor in DEFAULT_RESOURCE_ANCHORS.items()}
        if isinstance(stored_anchors, dict):
            for name, anchor in stored_anchors.items():
                if name in STAT_NAMES and isinstance(anchor, dict):
                    merged_anchors[name] = anchor
        if merged_anchors != stored_anchors:
            self._settings_migrated = True
        settings["remembered_locations"] = merged_anchors
        if loaded_version < 22:
            # Upgrade users on the previous 0.02 s factory default to 0.01 s (100 Hz); keep custom intervals.
            try:
                if abs(float(settings.get("poll_delay", DEFAULT_POLL_DELAY)) - 0.02) <= 1e-6:
                    settings["poll_delay"] = DEFAULT_POLL_DELAY
            except (TypeError, ValueError):
                settings["poll_delay"] = DEFAULT_POLL_DELAY
        if loaded_version < 23:
            # Upgrade users on the previous 100% factory default to 0% (transparent); keep custom opacities.
            for group in (*EFFECT_GROUPS, *CUSTOM_EFFECT_BARS):
                raw_group = loaded.get(group) if isinstance(loaded, dict) else None
                if (isinstance(raw_group, dict) and raw_group.get("badge_opacity") == 100
                        and settings[group].get("badge_opacity") == 100):
                    settings[group]["badge_opacity"] = DEFAULT_BADGE_OPACITY
        settings["config_version"] = DEFAULT_SETTINGS["config_version"]
        for key, (low, high) in (*TIMER_TEXT_RANGES.items(), *KEY_TEXT_RANGES.items()):
            try:
                settings["skills"][key] = max(low, min(high, int(settings["skills"][key])))
            except (TypeError, ValueError, OverflowError):
                settings["skills"][key] = 0
        settings["skills"]["separate_slots"] = bool(settings["skills"].get("separate_slots", False))
        settings["skills"]["show_key_text"] = bool(settings["skills"].get("show_key_text", True))
        if settings["skills"].get("key_text_anchor") not in KEY_TEXT_ANCHORS:
            settings["skills"]["key_text_anchor"] = DEFAULT_KEY_TEXT["key_text_anchor"]

        settings["poll_delay"] = max(0.01, min(5.0, float(settings.get("poll_delay", DEFAULT_POLL_DELAY))))
        return settings

    def _save_settings(self):
        try:
            if hasattr(self, "anchor_memory"):
                self.settings["remembered_locations"] = self.anchor_memory.to_dict()
            self._write_settings(self.settings)
        except OSError as error:
            self.messages.put(("log", ("Couldn’t save your settings.", f"Could not save settings: {error}")))

    @staticmethod
    def _write_settings(settings):
        path = Path(SETTINGS_PATH)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
                temporary = Path(file.name)
                json.dump(settings, file, indent=2)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _schedule_save(self):
        if self.save_job:
            try: self.root.after_cancel(self.save_job)
            except tk.TclError: pass
        self.save_job = self.root.after(350, self._save_settings)

    def _get_nested(self, path):
        parts = path.split(".")
        value = self.settings
        for p in parts: value = value[p]
        return value

    def _set_nested(self, path, value):
        parts = path.split(".")
        target = self.settings
        for p in parts[:-1]: target = target[p]
        target[parts[-1]] = value


    def _sync_monitor_controls(self):
        combo = getattr(self, "monitor_combo", None)
        if combo is None or not combo.winfo_exists():
            return
        monitors = self.monitor_options
        labels = [f"Monitor {i + 1}  ·  {m['width']}×{m['height']}" for i, m in enumerate(monitors)]
        self.monitor_combo["values"] = labels
        selected = int(self.settings.get("monitor", 1)) - 1
        selected = max(0, min(selected, len(labels) - 1)) if labels else 0
        if labels:
            self.monitor_combo.current(selected)
            self.settings["monitor"] = selected + 1
            self._cached_monitor = monitors[selected]
            if getattr(self, "perf_monitor", None) is not None:
                self.perf_monitor.set_monitor_refresh_hz(monitor_refresh_hz(self._cached_monitor))
        if hasattr(self, "_sync_hardware_badge"):
            self._sync_hardware_badge()

    def _refresh_monitors(self):
        try:
            with _open_mss() as capture: monitors = capture.monitors[1:]
            self.monitor_options = monitors
            self._sync_monitor_controls()
        except Exception as error:
            self.messages.put(("log", ("Couldn’t find your displays.", f"Monitor detection failed: {error}")))

    def _monitor_changed(self, _event=None):
        index = self.monitor_combo.current()
        if index >= 0:
            was_running = self.stop_event is not None and not self.stop_event.is_set()
            self.settings["monitor"] = index + 1
            if self.monitor_options and index < len(self.monitor_options):
                self._cached_monitor = self.monitor_options[index]
            else:
                self._cached_monitor = None
            if getattr(self, "perf_monitor", None) is not None and self._cached_monitor is not None:
                self.perf_monitor.set_monitor_refresh_hz(monitor_refresh_hz(self._cached_monitor))
            self._settings_changed()
            if was_running:
                self.stop()
                self.root.after(150, self.start)

    def _ensure_detection_defaults(self):
        allowed = available_detection_systems(gpus=self.gpu_options)
        system = normalize_detection_system(self.settings.get("detection_system", ""))
        if system not in allowed:
            system = default_detection_system(self.gpu_options)
        self.settings["detection_system"] = system
        selected = select_gpu_adapter(self.gpu_options, self.settings.get("gpu_device", ""), system)
        if selected is not None and not self.settings.get("gpu_device"):
            self.settings["gpu_device"] = selected.key

    def _sync_gpu_controls(self):
        self._ensure_detection_defaults()
        system = self.settings["detection_system"]
        if hasattr(self, "detection_system_combo"):
            self.detection_system_combo["values"] = available_detection_systems(gpus=self.gpu_options)
            self.detection_system_combo.set(system)
        if hasattr(self, "gpu_combo"):
            labels = format_gpu_labels(self.gpu_options)
            if labels:
                self.gpu_combo["values"] = labels
                selected = select_gpu_adapter(self.gpu_options, self.settings.get("gpu_device", ""), system)
                idx = self.gpu_options.index(selected) if selected in self.gpu_options else 0
                self.gpu_combo.current(idx)
                self.settings["gpu_device"] = self.gpu_options[idx].key
            else:
                self.gpu_combo["values"] = ("Auto (CPU)",)
                self.gpu_combo.current(0)
        hint_lbl = getattr(self, "detection_system_hint", None)
        if hint_lbl is not None and hint_lbl.winfo_exists():
            if system == DETECTION_SYSTEM_DIRECTML:
                msg = directml_setup_issue()
            elif system == DETECTION_SYSTEM_ROCM:
                msg = rocm_setup_issue()
            else:
                msg = ""
            hint_lbl.configure(text=msg)
            if msg:
                if not hint_lbl.winfo_manager():
                    hint_lbl.pack(anchor="w", pady=(0, 4), after=self.gpu_combo.master)
            elif hint_lbl.winfo_manager():
                hint_lbl.pack_forget()
        if hasattr(self, "_sync_hardware_badge"):
            self._sync_hardware_badge()

    def _restart_worker_if_running(self):
        was_running = self.stop_event is not None and not self.stop_event.is_set()
        if was_running:
            self.stop()
            self.root.after(150, self.start)

    def _restart_command(self, extra_args=()):
        passthrough = [
            arg for arg in sys.argv[1:]
            if not arg.startswith(("--install-backend=", "--wait-pid="))
            and arg not in ("--install-backend", "--wait-pid")
        ]
        args = [*passthrough, *extra_args]
        if getattr(sys, "frozen", False):
            return [sys.executable, *args]
        module_dir = Path(__file__).resolve().parent
        app_dir = Path(APP_DIR)
        archive = app_dir / "vaalauras.pyz"
        if module_dir.is_dir():
            candidates = (module_dir / "va_bars.py", archive)
        else:
            candidates = (archive, app_dir / "va_bars.py")
        for entry in candidates:
            if entry.is_file():
                return [sys.executable, str(entry), *args]
        return [sys.executable, "-c", "import va_bars; va_bars.main()", *args]

    def _manual_update_check_remaining(self):
        last_check = self.settings.get("last_manual_update_check", 0.0)
        if not last_check:
            return 0.0
        return max(0.0, min(_MANUAL_UPDATE_COOLDOWN_SECONDS,
                            last_check + _MANUAL_UPDATE_COOLDOWN_SECONDS - time.time()))

    def _sync_update_check_button(self):
        if getattr(self, "_update_countdown_job", None) is not None:
            self.root.after_cancel(self._update_countdown_job)
            self._update_countdown_job = None
        button = getattr(self, "check_updates_btn", None)
        if button is None or not button.winfo_exists():
            return
        remaining = self._manual_update_check_remaining()
        if remaining > 0:
            minutes = math.ceil(remaining / 60)
            button.configure(text=f"Check again in {minutes}m", state="disabled")
            delay = math.ceil((remaining - (minutes - 1) * 60) * 1000)
            self._update_countdown_job = self.root.after(max(1, delay), self._sync_update_check_button)
        else:
            busy = getattr(self, "_update_check_inflight", False)
            button.configure(text="Check for updates", state="disabled" if busy else "normal")

    def _check_for_updates_async(self, *, manual: bool = False):
        if not manual and not self.settings.get("auto_update_check", True):
            return
        if getattr(self, "_update_check_inflight", False):
            if not manual:
                self._update_check_job = self.root.after(1000, self._check_for_updates_async)
            return
        if manual:
            if self._manual_update_check_remaining() > 0:
                self._sync_update_check_button()
                return
            self.settings["last_manual_update_check"] = time.time()
            self._schedule_save()
        self._update_check_inflight = True
        self._sync_update_check_button()
        if manual:
            self._set_update_status("Checking for updates...")

        def _worker():
            try:
                release = check_for_update(APP_VERSION)
            except Exception as error:
                release = error
            self.messages.put(("update_check", (release, manual)))

        threading.Thread(target=_worker, name="VaalAurasUpdateCheck", daemon=True).start()

    def _on_update_check_complete(self, release, *, manual: bool = False):
        self._update_check_inflight = False
        failed = isinstance(release, Exception)
        if failed and manual:
            self.settings["last_manual_update_check"] = 0.0
            self._schedule_save()
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        self._sync_update_check_button()

        if not manual and self.settings.get("auto_update_check", True):
            try:
                self._update_check_job = self.root.after(
                    UPDATE_CHECK_INTERVAL_SECONDS * 1000,
                    lambda: self._check_for_updates_async(manual=False),
                )
            except tk.TclError:
                pass

        if failed or release is None:
            if manual:
                self._set_update_status(
                    "Could not check for updates. Try again." if failed
                    else f"Up to date (v{APP_VERSION})."
                )
            return

        self._available_update = release
        self._set_update_status(f"Update v{release.version} available!", highlight=True)

        skipped = str(self.settings.get("skipped_update_version") or "").strip()
        if manual or (self.settings.get("auto_update_check", True) and skipped != release.version):
            self._prompt_update_available(release)

    def _release_single_instance(self):
        guard = getattr(self, "_instance_guard", None)
        if guard is not None:
            guard.release()

    def _restart_application(self, *, extra_args=()):
        self._save_settings()
        cmd = self._restart_command(extra_args=extra_args)
        # Release the single-instance lock before spawning so the replacement process can acquire it immediately.
        self._release_single_instance()
        try:
            subprocess.Popen(cmd, cwd=APP_DIR)
        except OSError as error:
            guard = getattr(self, "_instance_guard", None)
            if guard is not None and guard.acquire():
                guard.listen(lambda: self.root.after(0, self._restore_from_tray))
            if hasattr(self, "detection_note"):
                self.messages.put(("log", ("Couldn’t restart the app. Close it and open it again.",
                                          f"Could not restart automatically: {error}")))
            return False
        self._close()
        return True

    def _apply_installed_detection_system(self, target_system, *, was_running=False):
        self.settings["detection_system"] = target_system
        if self.gpu_options:
            target = select_gpu_adapter(self.gpu_options, "", target_system)
            if target is not None:
                self.settings["gpu_device"] = target.key
        self._sync_gpu_controls()
        self._settings_changed()
        self._save_settings()
        if was_running:
            self._restart_worker_if_running()

    def _start_pending_backend_install(self, backend_key, wait_pid=0):
        target_system = DETECTION_SYSTEM_CUDA if backend_key == "cuda" else DETECTION_SYSTEM_ROCM
        self._prompt_install_gpu_backend(
            target_system,
            previous_sys=self.settings.get("detection_system", ""),
            auto_start=True,
            wait_pid=wait_pid,
        )

    def _handle_detection_system_transition(self, previous_sys, new_sys):
        was_running = self.stop_event is not None and not self.stop_event.is_set()
        if previous_sys == DETECTION_SYSTEM_CUDA and new_sys != DETECTION_SYSTEM_CUDA:
            root = getattr(self, "root", None)
            if root is not None and hasattr(root, "winfo_exists") and root.winfo_exists():
                self._save_settings()
                self._prompt_restart_after_cuda_switch(
                    new_sys, was_running=was_running, cuda_active=cuda_context_active(),
                )
                return
        self._restart_worker_if_running()

    def _detection_system_changed(self, _event=None):
        previous_sys = self.settings.get("detection_system")
        system = self.detection_system_combo.get()
        allowed = available_detection_systems(gpus=self.gpu_options)
        if system not in allowed:
            return
        root = getattr(self, "root", None)
        has_ui = root is not None and hasattr(root, "winfo_exists") and root.winfo_exists()
        was_running = self.stop_event is not None and not self.stop_event.is_set()

        if has_ui and system == DETECTION_SYSTEM_ROCM and not is_backend_torch_installed(DETECTION_SYSTEM_ROCM):
            supported, reason = system_supports_rocm(self.gpu_options)
            if not supported:
                fallback = DETECTION_SYSTEM_DIRECTML if DETECTION_SYSTEM_DIRECTML in allowed else previous_sys
                self.settings["detection_system"] = fallback
                self._sync_gpu_controls()
                self._settings_changed()
                if previous_sys != fallback:
                    self._handle_detection_system_transition(previous_sys, fallback)
                self._prompt_rocm_unsupported(reason)
                return
            self._sync_gpu_controls()
            self._prompt_install_gpu_backend(
                DETECTION_SYSTEM_ROCM, previous_sys=previous_sys, was_running=was_running,
            )
            return

        if has_ui and system == DETECTION_SYSTEM_CUDA and not is_backend_torch_installed(DETECTION_SYSTEM_CUDA):
            has_nvidia = any(g.vendor == "NVIDIA" or g.supports_cuda for g in self.gpu_options)
            if has_nvidia:
                self._sync_gpu_controls()
                self._prompt_install_gpu_backend(
                    DETECTION_SYSTEM_CUDA, previous_sys=previous_sys, was_running=was_running,
                )
                return

        if system == previous_sys:
            return
        self.settings["detection_system"] = system
        if self.gpu_options:
            current = select_gpu_adapter(self.gpu_options, self.settings.get("gpu_device", ""), system)
            if system == DETECTION_SYSTEM_CUDA and current is not None and not current.supports_cuda:
                target = select_gpu_adapter(self.gpu_options, "", DETECTION_SYSTEM_CUDA)
                if target is not None and (target.supports_cuda or target.vendor == "NVIDIA"):
                    self.settings["gpu_device"] = target.key
            elif system == DETECTION_SYSTEM_ROCM and current is not None and not current.supports_rocm and current.vendor != "AMD":
                target = select_gpu_adapter(self.gpu_options, "", DETECTION_SYSTEM_ROCM)
                if target is not None and (target.supports_rocm or target.vendor == "AMD"):
                    self.settings["gpu_device"] = target.key
            elif system == DETECTION_SYSTEM_DIRECTML and current is not None and not current.supports_directml:
                target = select_gpu_adapter(self.gpu_options, "", DETECTION_SYSTEM_DIRECTML)
                if target is not None and target.supports_directml:
                    self.settings["gpu_device"] = target.key
        self._sync_gpu_controls()
        self._settings_changed()
        self._handle_detection_system_transition(previous_sys, self.settings["detection_system"])

    def _gpu_changed(self, _event=None):
        index = self.gpu_combo.current()
        if not (0 <= index < len(self.gpu_options)):
            return
        gpu = self.gpu_options[index]
        previous_gpu = self.settings.get("gpu_device")
        previous_sys = self.settings.get("detection_system")
        self.settings["gpu_device"] = gpu.key
        current_sys = self.settings.get("detection_system")
        allowed = available_detection_systems(gpus=self.gpu_options)
        rocm_allowed = DETECTION_SYSTEM_ROCM in allowed
        dml_allowed = DETECTION_SYSTEM_DIRECTML in allowed
        nvidia_lazy_ok = (sys.platform == "win32" and gpu.vendor == "NVIDIA" and "torch" not in sys.modules)
        if current_sys == DETECTION_SYSTEM_CUDA and not (gpu.supports_cuda or nvidia_lazy_ok):
            if rocm_allowed and (gpu.supports_rocm or (gpu.vendor == "AMD" and (not dml_allowed or not gpu.supports_directml))):
                self.settings["detection_system"] = DETECTION_SYSTEM_ROCM
            elif dml_allowed and gpu.supports_directml:
                self.settings["detection_system"] = DETECTION_SYSTEM_DIRECTML
        elif current_sys == DETECTION_SYSTEM_ROCM and not gpu.supports_rocm and gpu.vendor != "AMD":
            if gpu.supports_cuda or nvidia_lazy_ok:
                self.settings["detection_system"] = DETECTION_SYSTEM_CUDA
            elif dml_allowed and gpu.supports_directml:
                self.settings["detection_system"] = DETECTION_SYSTEM_DIRECTML
        if self.settings["gpu_device"] == previous_gpu and self.settings["detection_system"] == previous_sys:
            return
        self._sync_gpu_controls()
        self._settings_changed()
        self._handle_detection_system_transition(previous_sys, self.settings["detection_system"])

    def _settings_changed(self):
        self._layout_version += 1
        self._appearance_changed()

    def _appearance_changed(self, *, refit_preview=True):
        if refit_preview:
            self._preview_fit_key = None
        buff_tracker = getattr(self, "_effect_trackers", {}).get("buffs")
        if buff_tracker is not None and hasattr(buff_tracker, "set_duration_holds"):
            buff_tracker.set_duration_holds(buff_weapon_set_holds(self.settings))
        self._ui_dirty_counter += 1
        sync_nav = getattr(self, "_sync_nav_counts", None)
        if callable(sync_nav):
            sync_nav()
        self._apply_overlay_geometry()
        self._schedule_save()

    def _choose_resource_layout(self, *, manual=False):
        existing = getattr(self, "_onboarding_dialog", None)
        if existing is not None:
            try:
                if existing.win.winfo_exists():
                    existing.win.lift()
                    return existing
            except tk.TclError:
                pass
        self._onboarding_dialog = FirstRunSetupDialog(self, manual=manual)
        return self._onboarding_dialog

    def _tray_state(self):
        tracking = bool(self.stop_event is not None and not self.stop_event.is_set() and not self._calibration_only)
        presets = self.settings.get("layout_presets", {})
        layouts = [(slot, layout_slot_label(slot, presets[slot])) for slot in LAYOUT_SLOTS if slot in presets]
        return {"tracking": tracking, "layouts": layouts}

    def _update_tray_tooltip(self):
        tray = getattr(self, "_tray_icon", None)
        if tray is None or not tray.active:
            return
        tracking = bool(self.stop_event is not None and not self.stop_event.is_set() and not self._calibration_only)
        tray.set_tooltip("VaalAuras - Tracking" if tracking else "VaalAuras - Stopped")

    def _sync_tray_icon(self):
        enabled = bool(self.settings.get("minimize_to_tray", False))
        tray = getattr(self, "_tray_icon", None)
        if not enabled or not tray_supported():
            self._stop_tray()
            return
        if tray is None:
            def _dispatch(fn):
                try:
                    self.root.after(0, fn)
                except tk.TclError:
                    pass

            tray = self._tray_icon = SystemTrayIcon(
                on_open=self._restore_from_tray,
                on_toggle_tracking=lambda: self._toggle_overlay(notify=True),
                on_switch_layout=self._tray_switch_layout,
                on_exit=self._request_close,
                get_state=self._tray_state,
                dispatch=_dispatch,
                icon_asset=self._app_theme().logo_file,
            )
        if not tray.active:
            tray.start()
        self._update_tray_tooltip()

    def _stop_tray(self):
        tray = getattr(self, "_tray_icon", None)
        self._tray_icon = None
        if tray is not None:
            tray.stop()

    def _restore_from_tray(self):
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
            activate_main_window(self.root)
        except tk.TclError:
            pass

    def _hide_to_tray_if_iconic(self):
        if not self.settings.get("minimize_to_tray", False):
            return
        tray = getattr(self, "_tray_icon", None)
        if tray is None or not tray.active:
            return
        try:
            if self.root.state() == "iconic":
                self.root.withdraw()
        except tk.TclError:
            pass

    def _on_root_unmap(self, event):
        if event.widget is not self.root or not self.settings.get("minimize_to_tray", False):
            return
        tray = getattr(self, "_tray_icon", None)
        if tray is None or not tray.active:
            return
        try:
            if self.root.state() == "iconic":
                self.root.after(10, self._hide_to_tray_if_iconic)
        except tk.TclError:
            pass

    def _tray_switch_layout(self, slot):
        layout = self.settings.get("layout_presets", {}).get(slot)
        if layout is None:
            return
        self._apply_saved_layout(layout)
        label = layout_slot_label(slot, layout)
        if getattr(self, "detection_note", None) is not None:
            self.detection_note.config(text=f"Switched layout: {label}.")
        self._show_hotkey_notice(f"Layout: {label}")

    def _check_poe2_auto_start(self, *, running=None):
        if not self.settings.get("auto_start_on_poe2", False):
            return False
        poe_running = is_poe2_running() if running is None else bool(running)
        if not poe_running:
            self._manual_stop_while_poe2 = False
            return False
        tracking = bool(self.stop_event is not None and not self.stop_event.is_set())
        if (tracking or self._manual_stop_while_poe2
                or getattr(self, "layout_editor", None) is not None
                or getattr(self, "overlay_test_mode", False)):
            return False
        self.start()
        if getattr(self, "detection_note", None) is not None:
            self.detection_note.config(text="Path of Exile 2 detected - tracking started.")
        return True

    def _poll_poe2_launch(self):
        self._poe2_launch_job = None
        try:
            self._check_poe2_auto_start()
        except Exception:
            pass
        try:
            self._poe2_launch_job = self.root.after(2000, self._poll_poe2_launch)
        except tk.TclError:
            pass

    def _resource_layout_preview(self, canvas, layout, theme):
        settings = copy.deepcopy(self.settings)
        apply_layout(settings, layout)
        if "resource_globe_order" in layout:
            settings["resource_globe_order"] = tuple(layout["resource_globe_order"])
        settings["show_text"] = bool(layout.get("_preview_show_text", False))
        width, height = (int(canvas.cget(option)) for option in ("width", "height"))
        if theme.name == "Modern" and ImageTk is not None:
            canvas.backdrop = ImageTk.PhotoImage(render_modern_canvas_backdrop(theme, width, height), master=canvas)
            canvas.create_image(0, 0, image=canvas.backdrop, anchor="nw")

        bars = _editable_layout(settings)[0]
        clusters = ({}, {})
        for name, rect in bars.items():
            x, _, w, _ = rect
            clusters[int(x + w / 2 >= 0)][name] = rect
        bounds = [_group_rect(group.values()) for group in clusters]
        scale = min((width / 2 - 20) / max(w for _, _, w, _ in bounds),
                    (height - 26) / max(h for _, _, _, h in bounds))
        values = {**SAMPLE_VALUES, "life": (2900, 2450), "mana": (530, 580)}
        views = {}
        _PREVIEW_BAR_SHORT = {
            "life": "Life", "shield": "ES", "ward": "Ward", "mana": "Mana",
            "spirit": "Spirit", "rage": "Rage", "darkness": "Dark", "valour": "Valour",
        }
        show_names = bool(layout.get("_preview_show_text", False)) and settings.get("resource_display") != "Globe"
        for index, (cluster, (left, top, sw, sh)) in enumerate(zip(clusters, bounds)):
            ox = (index + .5) * width / 2 - (left + sw / 2) * scale
            oy = height / 2 - (top + sh / 2) * scale
            for name, (x, y, w, h) in cluster.items():
                rect = round(ox + x * scale), round(oy + y * scale), round(w * scale), round(h * scale)
                views[name] = _create_resource_bar(canvas, name, rect, settings, scale, scale)
                _update_resource_bar(canvas, name, views[name], values, settings)
                if show_names and name in _PREVIEW_BAR_SHORT and rect[3] >= 9:
                    rx, ry, rw, rh = rect
                    lbl = _PREVIEW_BAR_SHORT[name]
                    # Left flank values sit right-aligned -> put name on left; right flank values sit left-aligned -> put name on right.
                    if index == 0:
                        tx, anc = rx + 4, "w"
                    else:
                        tx, anc = rx + rw - 4, "e"
                    ty = ry + rh / 2.0
                    canvas.create_text(tx + 1, ty + 1, text=lbl, fill="#090708", font=("Segoe UI", 6, "bold"), anchor=anc)
                    canvas.create_text(tx, ty, text=lbl, fill="#f5ede4", font=("Segoe UI", 6, "bold"), anchor=anc)
        return views

    def _layout_entries(self, source, load, *, menu=None):
        presets = self.settings["layout_presets"]

        def save(slot, *, name=None):
            if slot in LAYOUT_SLOTS:
                presets[slot] = layout_snapshot(source, previous=presets.get(slot), name=name)
                self._save_settings()

        def rename(slot, name):
            if slot in LAYOUT_SLOTS and slot in presets:
                cleaned = clean_layout_name(name)
                if cleaned:
                    presets[slot]["name"] = cleaned
                else:
                    presets[slot].pop("name", None)
                self._save_settings()

        def delete(slot):
            if presets.pop(slot, None) is not None:
                self._save_settings()

        def load_slot(slot):
            if slot in LAYOUT_SLOTS and slot in presets:
                load(presets[slot])

        load_entries = [
            ("Default globe layout", lambda: load(default_layout("Globe"))),
            ("Default bar layout", lambda: load(default_layout("Bars"))),
        ]
        save_entries = []
        rename_entries = []
        delete_entries = []
        for slot in LAYOUT_SLOTS:
            preset = presets.get(slot)
            label = layout_slot_label(slot, preset)
            save_slot = lambda number=slot: save(number)
            if slot in presets:
                load_entries.append((label, lambda number=slot: load_slot(number)))
                delete_entries.append((label, [
                    ("Cancel", lambda: None),
                    ("Delete saved layout", lambda number=slot: delete(number)),
                ]))
                if menu is not None:
                    current_name = preset.get("name", "") if isinstance(preset, dict) else ""
                    overwrite_rename = lambda number=slot, existing=current_name: menu.edit_text(
                        *menu.location, f"Name Slot {number}", existing,
                        lambda text, s=number: save(s, name=text),
                        hint="Optional layout name (leave blank for default).",
                    )
                    save_entries.append((f"Overwrite {label}?", [
                        ("Cancel", lambda: None),
                        ("Overwrite", save_slot),
                        ("Overwrite & rename…", overwrite_rename),
                    ]))
                    rename_entries.append((label, lambda number=slot, existing=current_name: menu.edit_text(
                        *menu.location, f"Rename Slot {number}", existing,
                        lambda text, s=number: rename(s, text),
                        hint="Enter a name or leave blank to clear.",
                    )))
                else:
                    save_entries.append((f"Overwrite {label}?", [("Cancel", lambda: None), ("Overwrite", save_slot)]))
            else:
                if menu is not None:
                    save_prompt = lambda number=slot: menu.edit_text(
                        *menu.location, f"Save Slot {number}", "",
                        lambda text, s=number: save(s, name=text),
                        hint="Optional layout name (leave blank for default).",
                    )
                    save_entries.append((label, save_prompt))
                else:
                    save_entries.append((label, save_slot))
        entries = [("Load layout", load_entries), ("Save to slot", save_entries)]
        if menu is not None:
            if rename_entries:
                entries.append(("Rename layout", rename_entries))
            if delete_entries:
                entries.append(("Delete layout", delete_entries))
            entries.extend((
                ("Import layout", lambda: self._open_layout_import(menu, source)),
                ("Export layout", lambda: self._open_layout_export(menu, source)),
            ))
        return entries

    def _layout_share_settings(self, source):
        settings = copy.deepcopy(self.settings)
        if source is not None and source is not self.settings:
            apply_layout(settings, layout_snapshot(source))
        settings["remembered_locations"] = self.anchor_memory.to_dict()
        return settings

    def _open_layout_export(self, menu, source):
        try:
            settings = self._layout_share_settings(source)
            for local_key in ("sound_alerts", "detection_system", "gpu_device", "app_theme", "perf_monitor", "death_recap",
                              "combat_fade", "minimize_to_tray", "auto_save_logs", "auto_save_log_dir",
                              "auto_start_on_poe2", "auto_update_check", "hotkeys", "last_manual_update_check"):
                settings.pop(local_key, None)
            copy_local_layout_sounds(settings, {})
            code = encode_layout(settings)
        except (ValueError, OverflowError) as error:
            menu.share_layout(export_error=f"Could not export the layout. {error}")
            return
        menu.share_layout(code=code)

    def _open_layout_import(self, menu, source):
        menu.share_layout(
            import_code=lambda code, sections: self._import_layout(code, sections, source=source),
            preview_code=summarize_share_code,
        )

    def _open_bar_export(self, group):
        menu = getattr(self, "_preview_layout_menu", None)
        if menu is None:
            return
        kind = self.settings[group].get("kind", group) if group in CUSTOM_EFFECT_BARS else group
        label = effect_bar_label(group, kind)
        try:
            code = encode_effect_bar(self.settings, group, name=label)
        except ValueError as error:
            menu.share_layout(
                export_error=f"Could not share {label}. {error}",
                title=f"Share {label}",
                message="Copy this code to share this bar's rules and style.",
            )
            return
        menu.share_layout(
            code=code,
            title=f"Share {label}",
            message="Copy this code to share this bar's rules and style.",
        )

    def _open_bar_import(self, group):
        menu = getattr(self, "_preview_layout_menu", None)
        if menu is None:
            return
        target = group if group in CUSTOM_EFFECT_BARS else None
        if target is not None:
            kind = self.settings[target].get("kind", "")
            msg = (f"Paste a bar share code to import into {effect_bar_label(target, kind)} "
                   "(or a new bar if it is a different type).")
        else:
            msg = "Paste a bar share code to add it as a new custom buff or debuff bar."
        menu.share_layout(
            import_code=lambda code, _sections: self._import_effect_bar(code, target_group=target),
            preview_code=summarize_share_code,
            title="Import effect bar",
            message=msg,
            show_sections=False,
        )

    def _import_effect_bar(self, code, *, target_group=None):
        payload = decode_effect_bar(code)
        dest = apply_imported_effect_bar(self.settings, payload, target_group=target_group)
        kind = payload["kind"]
        self._save_settings()
        selector = getattr(self, "_effect_bar_selectors", {}).get(kind)
        if selector is not None:
            selector(dest)
        self._refresh_configured_effects(kind)
        self._appearance_changed()
        self._refresh_preview()
        label = effect_bar_label(dest, kind)
        rule_count = len(payload["bar"].get("rules", {}))
        self.detection_note.config(text=f"Imported {label} ({rule_count} rule{'s' if rule_count != 1 else ''}).")
        return dest

    def _import_layout(self, code, sections=IMPORT_SECTIONS, *, source=None):
        if "".join(code.split()).startswith(BAR_PREFIX):
            self._import_effect_bar(code)
            return
        loaded = decode_layout(code)
        migrated = self._settings_migrated
        try:
            incoming = self._settings_with_presets(loaded)
        except (ValueError, TypeError, OverflowError) as error:
            raise ValueError("This code contains invalid layout settings. Ask the sender to check the layout and export it again.") from error
        finally:
            self._settings_migrated = migrated
        sections = frozenset(sections)
        settings = select_layout_settings(self._layout_share_settings(source), incoming, sections)
        full_import = sections == frozenset(IMPORT_SECTIONS)
        try:
            for color in settings["colors"].values():
                self.root.winfo_rgb(color)
            _editable_layout(settings)
            anchor_memory = SpatialAnchorMemory(settings["remembered_locations"]) if full_import else self.anchor_memory
        except (ValueError, TypeError, OverflowError, tk.TclError) as error:
            raise ValueError("The selected sections contain invalid layout settings. Try importing fewer sections or ask the sender to export again.") from error
        if self.monitor_options:
            settings["monitor"] = max(1, min(settings["monitor"], len(self.monitor_options)))

        was_running = self.stop_event is not None and not self.stop_event.is_set() and not self._calibration_only
        was_testing = self.overlay_test_mode
        had_worker = self.worker is not None
        if had_worker:
            self.stop()
            if self.worker is not None:
                raise ValueError("The overlay is still stopping. Try importing again in a moment.")
        if not full_import:
            settings["remembered_locations"] = anchor_memory.to_dict()
        try:
            self._write_settings(settings)
        except OSError as error:
            if had_worker and was_running:
                self.start()
            elif had_worker and was_testing:
                self.toggle_test_overlay()
            raise ValueError("Could not save the imported layout. Check that the VaalAuras settings file and folder are writable, then try again.") from error

        if self.save_job:
            self.root.after_cancel(self.save_job)
            self.save_job = None
        if self.layout_editor is not None:
            self.layout_editor.close(False)
        if not had_worker:
            self.stop()
        self.settings = settings
        self.anchor_memory = anchor_memory
        self._cached_monitor = None
        self._reset_resource_readings()
        self._rebuild_layout_controls()
        self._layout_version += 1
        self._ui_dirty_counter += 1
        self._refresh_monitors()
        self.detection_note.config(text="Layout imported.")
        if was_running:
            self.start()
        elif was_testing:
            self.toggle_test_overlay()

    def _rebuild_layout_controls(self):
        tab, mode = self._settings_page, self.preview_mode.get()
        self._preview_layout_menu.dismiss(restore_focus=False)
        theme = self._app_theme()
        for panel in (self._settings_panel, self._preview_panel):
            for child in panel.winfo_children():
                child.destroy()
            build_panel_sheen(panel, theme, height=3).pack(fill="x")
        for controls in (self._layout_controls, self.swatches, self._effect_ui,
                         self._effect_add_buttons, self._skill_name_vars,
                         self._skill_cd_vars, getattr(self, "_skill_dynamic_cd_vars", None),
                         self._skill_key_labels, self._skill_key_vars,
                         getattr(self, "_exerted_counter_widgets", None),
                         getattr(self, "_fuel_counter_widgets", None)):
            if controls is not None:
                controls.clear()
        self._settings_page = None
        self._selected_bars = ("life",)
        self._selected_effect_slots = ()
        self._selected_skill_elements = ()
        self._bar_drag = self._drag_source = self._drag_target = None
        self._preview_fit_key = self._last_preview_sig = None
        self._build_settings_tabs(self._settings_panel)
        self._select_settings_tab(tab)
        self._build_preview(self._preview_panel)
        self.preview_mode.set(mode)
        self._sync_perf_monitor_ui()
        self._sync_death_recap_ui()

    def _apply_saved_layout(self, layout):
        self._clear_skill_switch()
        old_skills = self._skill_assignment_signature()
        old_sounds = self.settings.get("sound_alerts")
        applied_modules = apply_layout(self.settings, layout)
        if "sounds" in applied_modules and self.settings["sound_alerts"] != old_sounds:
            self._sound_alert_state.reset()
        if old_skills != self._skill_assignment_signature():
            self._skill_cooldown_states, self._skill_counts, self._skill_glory, self._skill_exerted, self._skill_stages = {}, {}, {}, {}, {}
            self._skills_version = getattr(self, "_skills_version", 0) + 1
        for kind in EFFECT_GROUPS:
            if kind in applied_modules and not effect_capture_enabled(self.settings, kind):
                self._effect_trackers[kind].clear()
        if applied_modules and getattr(self, "_settings_panel", None) is not None and self._settings_panel.winfo_exists():
            self._rebuild_layout_controls()
            self._settings_changed()
            self._refresh_preview()
            self._run_main_thread_gc(cuda_empty_cache=True, trim=True)
            return
        for key, sync in self._layout_controls.items():
            sync(self._get_nested(key))
        self._prune_effect_selection()
        for group in self._effect_ui:
            self._select_catalog_effect(group)
        self._sync_skill_controls()
        self._sync_bar_editor()
        self._settings_changed()
        self._render_bar_controls()
        self._cancel_preview_drag()
        self._run_main_thread_gc(cuda_empty_cache=True, trim=True)

    def _skill_assignment_signature(self):
        return tuple((slot["id"], slot.get("detect_id") or slot["key"], _skill_name_key(slot["name"]),
                      slot.get("cooldown", 0), slot.get("dynamic_cd", False), slot.get("enabled", True))
                     for slot in self.settings["skills"]["slots"])

    def _dismiss_skill_switch_prompt(self):
        prompt = getattr(self, "_skill_switch_prompt", None)
        self._skill_switch_prompt = None
        if prompt is not None:
            try:
                if prompt.winfo_exists():
                    prompt.destroy()
            except tk.TclError:
                pass

    def _clear_skill_switch(self):
        self._dismiss_skill_switch_prompt()
        cooldown_prompt = getattr(self, "_cd_reset_prompt", None)
        if cooldown_prompt is not None:
            self._cd_reset_prompt = None
            try:
                if cooldown_prompt.winfo_exists():
                    cooldown_prompt.destroy()
            except tk.TclError:
                pass
        self._skill_switch_signature = frozenset()
        self._dismissed_skill_switches = set()
        self._auto_switched_layout_sig = None
        self._skill_rescan_request = None

    def _try_auto_switch_layout(self, matches):
        if not self.settings.get("auto_switch_layout", False) or getattr(self, "_skill_bar_gray", False):
            return False
        presets = self.settings.get("layout_presets")
        if not presets:
            return False
        matched_slot = match_layout_by_skills(
            presets, matches, current_skills=self.settings["skills"]["slots"],
        )
        if matched_slot is None:
            return False
        sig = (matched_slot, tuple(sorted((k, _skill_name_key(v)) for k, v in matches.items() if v)))
        if sig == getattr(self, "_auto_switched_layout_sig", None):
            return False
        layout = presets.get(matched_slot)
        if layout is None:
            return False
        label = layout_slot_label(matched_slot, layout)
        self._apply_saved_layout(layout)
        # If this preset doesn't carry layout-specific skill bindings, sync detected skills to avoid re-triggering.
        if match_layout_by_skills(presets, matches, current_skills=self.settings["skills"]["slots"]) == matched_slot:
            self._apply_detected_skills(matches, clear_empty=True)
        self._auto_switched_layout_sig = sig
        if getattr(self, "detection_note", None) is not None:
            self.detection_note.config(text=f"Auto-switched layout: {label}.")
        if hasattr(self, "_show_hotkey_notice"):
            self._show_hotkey_notice(f"Layout: {label}")
        return True

    def _review_detected_skills(self, stop_event, matches):
        if (not self.settings["skills"]["auto_identify"] or getattr(self, "layout_editor", None) is not None
                or getattr(self, "_skill_rescan_request", None) is not None):
            return
        if (self._apply_detected_skills(matches, only_unassigned=True)
                and getattr(self, "_skill_switch_prompt", None) is not None):
            # The open prompt was tied to the assignments before those slots filled.
            self._dismiss_skill_switch_prompt()
            self._skill_switch_signature = frozenset()
        if self._try_auto_switch_layout(matches):
            return
        if not self.settings["show_skill_change_alerts"]:
            if getattr(self, "_in_safe_area", None) is True or getattr(self, "_skill_bar_gray", False):
                return
            self._apply_detected_skills(matches, clear_empty=True)
            return
        dismissed = getattr(self, "_dismissed_skill_switches", None)
        changed, matching = [], set()
        for slot in self.settings["skills"]["slots"]:
            if not slot.get("enabled", True):
                continue
            key = slot.get("detect_id") or slot["key"]
            assigned = slot["name"].strip()
            if key not in matches or not assigned:
                continue
            detected = matches[key]
            if _skill_name_key(detected) == _skill_name_key(assigned):
                matching.add(slot["id"])
            elif dismissed and (slot["id"], _skill_name_key(assigned), _skill_name_key(detected)) in dismissed:
                continue
            else:
                changed.append((slot["id"], slot["key"] or key, assigned, detected))
        previous = getattr(self, "_skill_switch_signature", frozenset())
        if any(slot in matching and not detected for slot, _, detected in previous):
            if getattr(self, "_skill_switch_prompt", None) is not None:
                self._dismiss_skill_switch_prompt()
                previous = frozenset()
            else:
                previous = frozenset(entry for entry in previous if entry[0] not in matching)
            self._skill_switch_signature = previous
        if not changed:
            if previous and {slot for slot, _, _ in previous} <= matching:
                self._dismiss_skill_switch_prompt()
                self._skill_switch_signature = frozenset()
            return
        if getattr(self, "_in_safe_area", None) is True or getattr(self, "_skill_bar_gray", False):
            return
        try:
            # Never float a topmost skill popup while another dialog holds a modal grab.
            if self.root.grab_current() is not None:
                return
        except tk.TclError:
            pass
        signature = frozenset((slot, _skill_name_key(assigned), _skill_name_key(detected))
                              for slot, _, assigned, detected in changed)
        if signature <= previous:
            return
        self._skill_switch_signature = signature
        self._prompt_skill_switch(stop_event, matches, changed)

    def _prompt_skill_switch(self, stop_event, matches, changes):
        self._dismiss_skill_switch_prompt()
        self._run_main_thread_gc(cuda_empty_cache=True, trim=True)
        assignment = self._skill_assignment_signature()
        game_window = get_foreground_window() if is_poe2_in_foreground() else None
        theme = self._app_theme()
        empty_slots = {slot for slot, _, _, detected in changes if not detected}
        skills_changed = any(detected for _, _, _, detected in changes)
        title = "Different skills detected" if skills_changed else "Empty skill slots detected"
        win = self._skill_switch_prompt = tk.Toplevel(self.root, bg=theme.bg)
        win.withdraw()
        win.title(title)
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        def close_win():
            if getattr(self, "_skill_switch_prompt", None) is win:
                self._skill_switch_prompt = None
            try:
                if win.winfo_exists():
                    if win.grab_current() is win:
                        win.grab_release()
                    win.destroy()
            except tk.TclError:
                pass

        def rescan():
            close_win()
            if (stop_event is not self.stop_event or assignment != self._skill_assignment_signature()
                    or not self.settings["skills"]["auto_identify"]):
                return
            self._skill_switch_signature = frozenset(entry for entry in self._skill_switch_signature if entry[2])
            if stop_event.is_set():
                # A completed manual calibration already captured the current HUD.
                self._apply_detected_skills(matches)
                if empty_slots:
                    self._review_detected_skills(stop_event, matches)
            else:
                self._skill_rescan_request = (stop_event, assignment)
                self.detection_note.config(text="Return to Path of Exile 2 to check your skills again.")
                if game_window:
                    set_foreground_window(game_window)

        def reset_empty():
            close_win()
            if (stop_event is not self.stop_event or assignment != self._skill_assignment_signature()
                    or not self.settings["skills"]["auto_identify"]):
                return
            for idx, slot in enumerate(self.settings["skills"]["slots"]):
                if slot["id"] in empty_slots:
                    var = self._skill_name_vars.get(slot["id"])
                    if var is not None:
                        var.set("")
                    else:
                        self._on_skill_name_changed(idx, "")
            self._reset_skill_cooldowns(empty_slots)
            self._skill_switch_signature = frozenset()

        presets = self.settings["layout_presets"]
        labels = {layout_slot_label(slot, presets[slot]): slot for slot in LAYOUT_SLOTS if slot in presets}
        best_slot = match_layout_by_skills(presets, matches, current_skills=self.settings["skills"]["slots"])
        default_label = (layout_slot_label(best_slot, presets[best_slot])
                         if best_slot and best_slot in presets else next(iter(labels), ""))
        selected = tk.StringVar(master=win, value=default_label)

        def switch_layout():
            slot = labels.get(selected.get())
            layout = self.settings["layout_presets"].get(slot)
            close_win()
            if layout is not None and stop_event is self.stop_event:
                self._apply_saved_layout(layout)
                if game_window:
                    set_foreground_window(game_window)

        def keep_current():
            dismissed = getattr(self, "_dismissed_skill_switches", None)
            if dismissed is None:
                dismissed = self._dismissed_skill_switches = set()
            dismissed.update(
                (slot, _skill_name_key(assigned), _skill_name_key(detected))
                for slot, _, assigned, detected in changes
            )
            close_win()
            if game_window:
                set_foreground_window(game_window)

        win.protocol("WM_DELETE_WINDOW", keep_current)
        win.bind("<Escape>", lambda _: keep_current())
        body = tk.Frame(win, bg=theme.panel, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, title, theme.accent_hi, 11, True).pack(anchor="w")
        detail = ("Reset the saved assignments and cooldowns for the empty slots."
                  if empty_slots else "Rescan abilities or switch to a saved layout for this character.")
        self._label(body, detail,
                    theme.text, 9, wraplength=340, justify="left").pack(anchor="w", pady=(5, 10))
        for _, key, assigned, detected in changes:
            self._label(body, f"{key}  {assigned} → {detected or 'Empty'}", theme.muted, 9,
                        wraplength=340, justify="left").pack(anchor="w")
        if labels:
            self._choice(body, "Saved layout", selected, tuple(labels), lambda: None, width=22)
        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x", pady=(10, 0))
        self._button(actions, "Keep current", keep_current, compact=True).pack(side="left")
        switch = self._button(actions, "Switch layout", switch_layout, compact=True)
        switch.pack(side="right", padx=(6, 0))
        if not labels:
            switch.config(state="disabled")
        if skills_changed:
            self._button(actions, "Rescan abilities", rescan, primary=not empty_slots, compact=True).pack(side="right")
        if empty_slots:
            self._button(actions, "Reset empty slots", reset_empty, primary=True, compact=True).pack(side="right", padx=6)

        win.update_idletasks()
        width, height = win.winfo_reqwidth(), win.winfo_reqheight()
        monitor = self._cached_monitor
        if monitor:
            x = monitor["left"] + max(0, (monitor["width"] - width) // 2)
            y = monitor["top"] + max(0, (monitor["height"] - height) // 2)
        else:
            x = max(0, (win.winfo_screenwidth() - width) // 2)
            y = max(0, (win.winfo_screenheight() - height) // 2)
        win.geometry(f"{width}x{height}{x:+d}{y:+d}")
        self._style_windows_title_bar(win)
        win.deiconify()
        win.lift()

    def _accept_skill_rescan(self, request, matches):
        if request is not self._skill_rescan_request:
            return
        self._skill_rescan_request = None
        stop_event, assignment = request
        if (stop_event is not self.stop_event or stop_event.is_set()
                or assignment != self._skill_assignment_signature() or not self.settings["skills"]["auto_identify"]):
            return
        found = sum(bool(name) for name in matches.values())
        if found:
            self._apply_detected_skills(matches)
            self.detection_note.config(text=f"Found {found} skills.")
        else:
            self.detection_note.config(text="Couldn’t identify any skills.")
        self._run_main_thread_gc(cuda_empty_cache=True, trim=True)
        if found < len(matches):
            self._review_detected_skills(stop_event, matches)

    def _selected_monitor(self, capture):
        index = int(self.settings.get("monitor", 1))
        if index < 1 or index >= len(capture.monitors): index = 1
        return capture.monitors[index]

    def _toggle_layout_editor_shortcut(self):
        editor = self.layout_editor
        if editor is not None:
            if editor.visible:
                editor.close(True)
        elif is_poe2_in_foreground():
            self._open_layout_editor()
            if self.layout_editor is not None:
                self._show_hotkey_notice("Unlocked layout")

    def _automatic_overlay_visibility(self):
        return (self.overlay_test_mode or self.settings["show_overlay_in_hideouts"]
                or not (self._in_safe_area is True or self._skill_bar_gray))

    def _hideout_button_wanted(self, poe_in_fg):
        return (bool(poe_in_fg) and getattr(self, "layout_editor", None) is None
                and not getattr(self, "_game_screen_open", False)
                and not self._death_recap_open()
                and self.status in ("running", "warning")
                and hideout_button_area(getattr(self, "_area_name", None)))

    def _toggle_overlay_visibility(self):
        if self.overlay is None or self.layout_editor is not None:
            return
        automatic = self._automatic_overlay_visibility()
        override = self._overlay_visibility_override
        visible = not (automatic if override is None else override)
        self._overlay_visibility_override = None if visible == automatic else visible
        if not visible:
            self._hide_overlay()
        self._show_hotkey_notice("Overlay shown" if visible else "Overlay hidden")

    def _toggle_cooldown_modifier(self):
        if getattr(self, "_cooldown_modifier_input", None) is not None:
            self._dismiss_cooldown_modifier_input(restore_focus=True)
            return
        if self._skill_cooldown_modifier_percent:
            self._set_skill_cooldown_modifier(0.0, 1.0)
            self._show_hotkey_notice("Skill cooldown modifier off")
        elif (self.overlay is not None and self.overlay.winfo_viewable() and self.layout_editor is None
              and is_poe2_in_foreground()):
            self._show_cooldown_modifier_input(get_foreground_window(), self._apply_cooldown_modifier)

    def _apply_cooldown_modifier(self, value):
        invalid = "Enter a percentage greater than 0 and below 100."
        try:
            percent = float(value.strip().removesuffix("%").replace(",", "."))
        except ValueError:
            return invalid
        if not 0.0 < percent < 100.0:
            return invalid
        multiplier = 100.0 / (100.0 - percent)
        self._set_skill_cooldown_modifier(percent, multiplier)
        return None

    def _set_skill_cooldown_modifier(self, percent, multiplier):
        self._skill_cooldown_modifier_percent = percent
        self._skill_cooldown_multiplier = multiplier
        self._skill_cooldown_states.clear()
        self._layout_version += 1

    def _shortcuts_focused(self):
        if is_app_or_poe2_in_foreground():
            return True
        if sys.platform != "win32":
            root = getattr(self, "root", None)
            if root is not None:
                try:
                    return root.focus_displayof() is not None
                except Exception:
                    pass
        return False

    def _start_hotkeys(self, bindings, *, probe_availability=False):
        self._hotkeys = create_global_hotkeys(
            {"overlay": lambda: self._toggle_overlay(notify=True),
             "activate": lambda: activate_main_window(self.root),
             "calibration": self.request_calibration,
             "death_recap": self._open_death_recap,
             "cooldown_modifier": self._toggle_cooldown_modifier},
            bindings=bindings,
            unlock_action=self._toggle_layout_editor_shortcut if _USER32 is None else None,
            visibility_action=self._toggle_overlay_visibility,
            active=True if probe_availability else self._shortcuts_focused(),
        )
        refresh = getattr(self, "_refresh_hotkey_rows", None)
        if callable(refresh):
            refresh()

    def _stop_hotkeys(self):
        if self._hotkeys is not None:
            self._hotkeys.close()
            self._hotkeys = None

    def _begin_hotkey_capture(self):
        self._hotkey_capture = True
        self._stop_hotkeys()

    def _finish_hotkey_capture(self, action=None, binding=None):
        self._hotkey_capture = False
        current = self.settings["hotkeys"]
        if action is None or binding == current[action]:
            self._start_hotkeys(current)
            return None
        if binding in current.values():
            self._start_hotkeys(current)
            return "That shortcut is already assigned in VaalAuras."
        proposed = {**current, action: binding}
        self._start_hotkeys(proposed, probe_availability=True)
        if self._hotkeys is not None and action in self._hotkeys.unavailable:
            self._stop_hotkeys()
            self._start_hotkeys(current)
            return "That shortcut is unavailable. Try another combination."
        self.settings["hotkeys"] = proposed
        self._schedule_save()
        return None

    def _poll_layout_shortcut(self):
        self.root.after(40, self._poll_layout_shortcut)
        focused = self._shortcuts_focused()
        if self._hotkeys is not None:
            set_active = getattr(self._hotkeys, "set_active", None)
            if callable(set_active):
                set_active(focused)
            if focused:
                self._hotkeys.dispatch()
        if _USER32 is None:
            return
        alt_down = _USER32.GetAsyncKeyState(0x12) & 0x8000
        chord = not self._hotkey_capture and windows_hotkey_pressed(self.settings["hotkeys"]["unlock"])
        pressed = focused and chord and not self._unlock_keys_down
        self._unlock_keys_down = chord
        editor = self.layout_editor
        if editor:
            switching = alt_down and (not editor.visible or _USER32.GetAsyncKeyState(0x09) & 0x8000)
            foreground = _USER32.GetForegroundWindow()
            editor.set_visible(not switching and editor.owns_foreground(foreground))
        if pressed:
            self._toggle_layout_editor_shortcut()

    def _open_layout_editor(self):
        if self.layout_editor:
            self.layout_editor.window.lift()
            return
        monitor = self._current_monitor()
        sx, sy = monitor["width"] / REFERENCE_SIZE[0], monitor["height"] / REFERENCE_SIZE[1]

        draft_settings = copy.deepcopy(self.settings)

        def size_options(name):
            if name in resource_globe_members(draft_settings):
                overrides = draft_settings.setdefault("resource_globe_sizes", {})
                cur = overrides.get(name, draft_settings["resource_globe_size"])

                def set_this_globe(val, n=name):
                    if val == draft_settings["resource_globe_size"]:
                        overrides.pop(n, None)
                    else:
                        overrides[n] = val

                def set_both_globes(val):
                    draft_settings["resource_globe_size"] = val
                    overrides.clear()

                return [
                    ("Globe diameter (this globe)", cur, None, *RESOURCE_GLOBE_SIZE_RANGE, set_this_globe),
                    ("Globe diameter (both)", draft_settings["resource_globe_size"], None, *RESOURCE_GLOBE_SIZE_RANGE, set_both_globes),
                ]
            if name in STAT_NAMES:
                style = draft_settings["bar_styles"][name]
                return [("Bar height", style, "height", *BAR_HEIGHT_RANGE),
                        ("Bar width (0 = automatic)", style, "fixed_width", *BAR_WIDTH_RANGE)]
            if name.startswith("exerted:"):
                skill_key = name[8:]
                counters = draft_settings["skills"].setdefault("exerted_counters", {})
                entry = counters.setdefault(skill_key, exerted_counter_config(draft_settings, skill_key))
                return [("Bar height", entry, "height", *EXERTED_HEIGHT_RANGE),
                        ("Bar width (0 = automatic)", entry, "width", *EXERTED_WIDTH_RANGE),
                        ("Divisions", entry, "segments", *EXERTED_SEGMENTS_RANGE)]
            if name.startswith("fuel:"):
                skill_key = name[5:]
                counters = draft_settings["skills"].setdefault("fuel_counters", {})
                entry = counters.setdefault(skill_key, fuel_counter_config(draft_settings, skill_key))
                return [("Bar height", entry, "height", *FUEL_HEIGHT_RANGE),
                        ("Bar width (0 = automatic)", entry, "width", *FUEL_WIDTH_RANGE)]
            if parse_stack_bar_key(name) is not None:
                for key, _kind, _eff_name, sb in active_stack_bars(draft_settings):
                    if key == name:
                        return [("Bar height", sb, "height", *STACK_BAR_HEIGHT_RANGE),
                                ("Bar width", sb, "width", *STACK_BAR_WIDTH_RANGE),
                                ("Segments", sb, "segments", *STACK_BAR_SEGMENTS_RANGE)]
                return []
            if name == "boss_cull":
                return []
            if name == "boss_debuffs":
                return [("Boss icon size", draft_settings["boss_tracking"], "debuff_icon_size", *BOSS_ICON_SIZE_RANGE)]
            if name.startswith("skill:"):
                sid = name[6:]
                cfg = draft_settings["skills"]
                overrides = cfg.setdefault("slot_sizes", {})
                cur = overrides.get(sid, cfg["slot_size"])

                def set_this_skill(val, s=sid):
                    if val == cfg["slot_size"]:
                        overrides.pop(s, None)
                    else:
                        overrides[s] = val

                def set_all_skills(val):
                    cfg["slot_size"] = val
                    overrides.clear()

                return [
                    ("Icon size (this skill)", cur, None, *SKILL_SLOT_SIZE_RANGE, set_this_skill),
                    ("Icon size (all skills)", cfg["slot_size"], None, *SKILL_SLOT_SIZE_RANGE, set_all_skills),
                ]
            if name.startswith("row:"):
                cfg = draft_settings["skills"]

                def set_all_skills(val):
                    cfg["slot_size"] = val
                    cfg.setdefault("slot_sizes", {}).clear()

                return [("Icon size (all skills)", cfg["slot_size"], None, *SKILL_SLOT_SIZE_RANGE, set_all_skills)]
            group, slot = ICON_SLOT_GROUPS[name]
            cfg = draft_settings[group]
            if group == "charms":
                overrides = cfg.setdefault("slot_sizes", {})
                cur = overrides.get(slot, cfg["slot_size"])

                def set_this_charm(val, s=slot):
                    if val == cfg["slot_size"]:
                        overrides.pop(s, None)
                    else:
                        overrides[s] = val

                def set_all_charms(val):
                    overrides.clear()
                    set_icon_geometry("charms", "slot_size", val, self.layout_editor.anchors)

                return [
                    ("Icon size (this charm)", cur, None, *CHARM_LAYOUT_RANGES["slot_size"], set_this_charm),
                    ("Icon size (all charms)", cfg["slot_size"], None, *CHARM_LAYOUT_RANGES["slot_size"], set_all_charms),
                    ("Charm spacing", cfg, "gap", *CHARM_LAYOUT_RANGES["gap"]),
                ]
            if group == "flasks":
                overrides = cfg.setdefault("slot_sizes", {})
                ov = overrides.get(slot) if isinstance(overrides.get(slot), dict) else {}
                cur_w = ov.get("width", cfg["width"])
                cur_h = ov.get("height", cfg["height"])

                def set_this_flask(field_name, val, s=slot):
                    entry = dict(overrides.get(s) or {})
                    if val == cfg[field_name]:
                        entry.pop(field_name, None)
                    else:
                        entry[field_name] = val
                    if entry:
                        overrides[s] = entry
                    else:
                        overrides.pop(s, None)

                def set_all_flasks(field_name, val):
                    for s in list(overrides):
                        if isinstance(overrides[s], dict):
                            overrides[s].pop(field_name, None)
                            if not overrides[s]:
                                overrides.pop(s, None)
                    set_icon_geometry("flasks", field_name, val, self.layout_editor.anchors)

                return [
                    ("Bar thickness (this flask)", cur_w, None, *FLASK_LAYOUT_RANGES["width"],
                     lambda val: set_this_flask("width", val)),
                    ("Bar length (this flask)", cur_h, None, *FLASK_LAYOUT_RANGES["height"],
                     lambda val: set_this_flask("height", val)),
                    ("Bar thickness (both flasks)", cfg["width"], None, *FLASK_LAYOUT_RANGES["width"],
                     lambda val: set_all_flasks("width", val)),
                    ("Bar length (both flasks)", cfg["height"], None, *FLASK_LAYOUT_RANGES["height"],
                     lambda val: set_all_flasks("height", val)),
                    ("Flask spacing", cfg, "gap", *FLASK_LAYOUT_RANGES["gap"]),
                ]
            slot_sizes = cfg.setdefault("slot_sizes", {})
            bar_widths = cfg.setdefault("bar_widths", {})
            cur_size = slot_sizes.get(slot, cfg["slot_size"])
            label = (effect_bar_label(group, cfg["kind"])
                     if group in CUSTOM_EFFECT_BARS else f"all {group}")

            def set_this_effect_size(val, s=slot):
                if val == cfg["slot_size"]:
                    slot_sizes.pop(s, None)
                else:
                    slot_sizes[s] = val

            def set_all_effect_size(val, g=group):
                slot_sizes.clear()
                set_icon_geometry(g, "slot_size", val, self.layout_editor.anchors)

            opts = [
                ("Icon size (this slot)", cur_size, None, *DEBUFF_LAYOUT_RANGES["slot_size"], set_this_effect_size),
                (f"Icon size ({label})", cfg["slot_size"], None, *DEBUFF_LAYOUT_RANGES["slot_size"], set_all_effect_size),
            ]
            if group in CUSTOM_EFFECT_BARS and cfg.get("display_mode") == "Bars":
                cur_bw = bar_widths.get(slot, cfg["bar_width"])

                def set_this_bar_w(val, s=slot):
                    if val == cfg["bar_width"]:
                        bar_widths.pop(s, None)
                    else:
                        bar_widths[s] = val

                def set_all_bar_w(val, g=group):
                    bar_widths.clear()
                    set_icon_geometry(g, "bar_width", val, self.layout_editor.anchors)

                opts.insert(1, ("Bar width (this slot)", cur_bw, None, *EFFECT_BAR_WIDTH_RANGE, set_this_bar_w))
                opts.append((f"Bar width ({label})", cfg["bar_width"], None, *EFFECT_BAR_WIDTH_RANGE, set_all_bar_w))
            return opts

        slot_glows = {}

        def scene(anchors):
            ox, oy = round(draft_settings["center_x"] * sx), round(draft_settings["frame_y"] * sy)
            bars, rows, slots, icons, parents = _editable_layout(draft_settings, sx, sy, anchors=anchors)
            separate = draft_settings["skills"]["separate_slots"]
            skills = ({f"skill:{sid}": rect for sid, rect in slots.items()} if separate
                      else {f"row:{row}": rect for row, rect in rows.items()})
            rects = {**bars, **skills, **icons}
            slot_glows.clear()
            for slot in draft_settings["skills"]["slots"]:
                sid = slot["id"]
                style = self._skill_glow_style(slot)
                if sid in slots and style != "Off":
                    x, y, w, h = slots[sid]
                    owner = f"skill:{sid}" if separate else f"row:{slot['row']}"
                    slot_glows.setdefault(owner, []).append((x + ox, y + oy, w, h, style))
            return {k: (x + ox, y + oy, w, h) for k, (x, y, w, h) in rects.items()}, parents

        def skill_glows(key):
            color = draft_settings["colors"]["early_glow"]
            for x, y, w, h, style in slot_glows.get(key, ()):
                yield x, y, lambda frame, w=w, h=h, style=style: self._get_hud_glow(w, h, frame, color, style)

        def position_entries():
            editor = self.layout_editor

            def edit(field, title, high):
                def apply(value):
                    if field == "gap":
                        _move_center_gap(draft_settings, value, anchors=editor.anchors)
                    else:
                        _move_layout_origin(draft_settings, field, value, anchors=editor.anchors)
                    editor.draw()

                editor.menu.edit_number(*editor.menu.location, title, draft_settings[field], 0, high, apply)

            choices = (("gap", "Center gap", 600), ("center_x", "Horizontal center", 3840),
                       ("frame_y", "Vertical position", 2160))
            return [(f"{title}: {draft_settings[field]}", lambda f=field, t=title, h=high: edit(f, t, h))
                    for field, title, high in choices]

        def paint_wings(canvas, rects):
            bars = {key: rects[key] for key in STAT_NAMES if key in rects}
            origin = round(draft_settings["center_x"] * sx), round(draft_settings["frame_y"] * sy)
            wings = divinity_wing_layout(draft_settings, bars, sx, sy, origin=origin)
            _draw_divinity_wings(canvas, wings)

        def build_labels():
            result = {key: (FLASK_LABELS[key] if key in FLASK_LABELS else
                            f"{effect_bar_label(group, draft_settings[group]['kind'])} · slot {slot}"
                            if group in CUSTOM_EFFECT_BARS else f"{group[:-1].title()} {slot}")
                      for key, (group, slot) in ICON_SLOT_GROUPS.items() if
                      group not in CUSTOM_EFFECT_BARS or draft_settings[group]["kind"]}
            if draft_settings["resource_display"] == "Globe":
                result.update(life="Left Resource Globe", mana="Right Resource Globe")
            for slot in draft_settings["skills"]["slots"]:
                result[f"row:{slot['row']}"] = f"Skill row {slot['row'] + 1}"
                tag = slot.get("key") or slot.get("name") or slot.get("detect_id") or slot["id"]
                result[f"skill:{slot['id']}"] = f"Skill {tag}"
            for skill_key, display_name in active_warcry_skills(draft_settings):
                result[exerted_bar_key(skill_key)] = f"{display_name} exerted bar"
            for skill_key, display_name in active_fuel_skills(draft_settings):
                result[fuel_bar_key(skill_key)] = f"{display_name} fuel bar"
            for key, _kind, effect_name, _sb in active_stack_bars(draft_settings):
                result[key] = f"{effect_name} stack bar"
            result["boss_cull"] = "Boss Cull alert"
            result["boss_debuffs"] = "Boss debuffs"
            return result

        labels = build_labels()
        previous_state = self.root.state()

        def toggle_separate_skills():
            editor = self.layout_editor
            if editor is None:
                return
            separating = not draft_settings["skills"].get("separate_slots", False)
            if separating:
                migrate_skill_row_anchors(draft_settings, editor.anchors, sx=sx, sy=sy)
            draft_settings["skills"]["separate_slots"] = separating
            editor.group = [k for k in editor.group if not k.startswith(("row:", "skill:"))]
            if editor.selected and editor.selected.startswith(("row:", "skill:")):
                editor.selected = editor.group[-1] if editor.group else None
            editor.draw()

        def hide_skill_box(key):
            editor = self.layout_editor
            if editor is None or not key.startswith("skill:"):
                return
            sid = key[6:]
            for slot in draft_settings["skills"]["slots"]:
                if slot["id"] == sid:
                    slot["enabled"] = False
                    break
            editor._deselect(key)
            editor.hidden.discard(key)
            editor.draw()

        def show_all_skills():
            editor = self.layout_editor
            if editor is None:
                return
            for slot in draft_settings["skills"]["slots"]:
                slot["enabled"] = True
            editor.draw()

        def extra_actions(key):
            if not key:
                return []
            actions = []
            if key in resource_globe_members(draft_settings) and key in draft_settings.get("resource_globe_sizes", {}):
                def reset_globe(k=key):
                    draft_settings["resource_globe_sizes"].pop(k, None)
                    if self.layout_editor is not None:
                        self.layout_editor.draw()
                actions.append(("Reset this globe size", reset_globe))
            if key.startswith("row:"):
                actions.append(("Separate into individual boxes", toggle_separate_skills))
            elif key.startswith("skill:"):
                sid = key[6:]
                if sid in draft_settings["skills"].get("slot_sizes", {}):
                    def reset_skill(s=sid):
                        draft_settings["skills"]["slot_sizes"].pop(s, None)
                        if self.layout_editor is not None:
                            self.layout_editor.draw()
                    actions.append(("Reset this skill size", reset_skill))
                actions.extend([
                    ("Group back into skill rows", toggle_separate_skills),
                    ("Hide skill icon", lambda k=key: hide_skill_box(k)),
                ])
            elif key in ICON_SLOT_GROUPS:
                group, slot = ICON_SLOT_GROUPS[key]
                cfg = draft_settings[group]
                if slot in cfg.get("slot_sizes", {}) or slot in cfg.get("bar_widths", {}):
                    noun = "charm" if group == "charms" else "flask" if group == "flasks" else "slot"

                    def reset_slot(c=cfg, s=slot):
                        c.get("slot_sizes", {}).pop(s, None)
                        c.get("bar_widths", {}).pop(s, None)
                        if self.layout_editor is not None:
                            self.layout_editor.draw()

                    actions.append((f"Reset this {noun} size", reset_slot))
            return actions

        def extra_view_entries():
            separated = bool(draft_settings["skills"].get("separate_slots", False))
            entries = [((("\u2713  " if separated else "") + "Separate skill icons"), toggle_separate_skills)]
            if any(not slot.get("enabled", True) for slot in draft_settings["skills"]["slots"]):
                entries.append(("Show all skill icons", show_all_skills))
            return entries

        def load_draft(layout):
            apply_layout(draft_settings, layout)
            self.layout_editor.labels = build_labels()
            self.layout_editor.replace_anchors(draft_settings["layout_anchors"])

        def layouts(anchors):
            return self._layout_entries({**draft_settings, "layout_anchors": anchors}, load_draft,
                                        menu=self.layout_editor.menu)

        def set_icon_geometry(group, field, value, anchors):
            _set_effect_geometry(draft_settings, group, field, value, anchors=anchors)

        def finish(anchors):
            focus_game = self.layout_editor is None or self.layout_editor.visible
            self.layout_editor = None
            if anchors is not None:
                draft_settings["layout_anchors"] = anchors
                if "exerted_counters" in draft_settings["skills"]:
                    draft_settings["skills"]["exerted_counters"] = clean_exerted_counters(
                        draft_settings["skills"]["exerted_counters"]
                    )
                if "fuel_counters" in draft_settings["skills"]:
                    draft_settings["skills"]["fuel_counters"] = clean_fuel_counters(
                        draft_settings["skills"]["fuel_counters"]
                    )
                # Persist Edit Mode size changes for Boss debuff icon size and Stack Bars
                # even when layout_specific_config[kind] is disabled.
                draft_boss = draft_settings.get("boss_tracking")
                if isinstance(draft_boss, dict) and "debuff_icon_size" in draft_boss:
                    self.settings.setdefault("boss_tracking", {})["debuff_icon_size"] = draft_boss["debuff_icon_size"]
                    sync_boss = self._layout_controls.get("boss_tracking.debuff_icon_size")
                    if callable(sync_boss):
                        sync_boss(draft_boss["debuff_icon_size"])
                for kind in ("buffs", "debuffs"):
                    draft_rules = draft_settings.get(kind, {}).get("rules")
                    live_rules = self.settings.get(kind, {}).get("rules")
                    if isinstance(draft_rules, dict) and isinstance(live_rules, dict):
                        for eff_name, d_rule in draft_rules.items():
                            d_sb = d_rule.get("stack_bar") if isinstance(d_rule, dict) else None
                            l_rule = live_rules.get(eff_name)
                            if isinstance(d_sb, dict) and isinstance(l_rule, dict) and isinstance(l_rule.get("stack_bar"), dict):
                                l_rule["stack_bar"].update({
                                    k: d_sb[k] for k in ("width", "height", "segments") if k in d_sb
                                })
                self._apply_saved_layout(layout_snapshot(draft_settings))
            if game_window:
                if focus_game:
                    set_foreground_window(game_window)
            elif previous_state == "normal":
                self.root.deiconify()
            elif previous_state == "zoomed":
                self.root.deiconify()
                try:
                    self.root.state("zoomed")
                except tk.TclError:
                    try:
                        self.root.attributes("-zoomed", True)
                    except tk.TclError:
                        pass
            elif previous_state == "iconic":
                self.root.iconify()

        foreground = get_foreground_window()
        game_window = foreground if foreground and is_poe2_in_foreground() else None
        # The app window stays on the taskbar during an in-game edit.
        source_window = game_window
        if not game_window:
            if _USER32:
                hwnd = self.root.winfo_id()
                source_window = _USER32.GetAncestor(hwnd, 2) or hwnd
            else:
                source_window = _linux_toplevel_window_id(self.root)
        self._hide_overlay()
        if getattr(self, "_perf_overlay", None) is not None:
            self._perf_overlay.set_visible(False)
        try:
            self.layout_editor = LayoutEditor(self.root, monitor, sx, sy, self.settings["layout_anchors"],
                                              labels, scene, size_options, finish, layouts, set_icon_geometry=set_icon_geometry,
                                              paint_wings=paint_wings,
                                              skill_glows=skill_glows,
                                              source_window=source_window,
                                              logo=self._load_theme_logo(),
                                              wordmark=self._load_theme_wordmark(),
                                              theme=self._app_theme(),
                                              extra_actions=extra_actions,
                                              extra_view_entries=extra_view_entries,
                                              position_entries=position_entries)
            if not game_window:
                self.root.iconify()
        except Exception:
            finish(None)
            raise

    def toggle_test_overlay(self):
        if self.stop_event and not self.stop_event.is_set():
            self.detection_note.config(text="Stop the overlay before starting a test.")
            return
        self._overlay_visibility_override = None
        if self.overlay_test_mode:
            self._destroy_overlay()
            self.overlay_test_mode = False
            self._ui_dirty_counter += 1
            self.detection_note.config(text="Overlay test closed.")
            self.overlay_test_btn.config(text="Test overlay")
            return
        self._create_overlay()
        self.overlay_test_mode = True
        self._sample_glow_start = time.monotonic()
        self._ui_dirty_counter += 1
        self.overlay_test_btn.config(text="Hide test")
        self.detection_note.config(text="Overlay test is showing.")

    def _on_perf_settings_changed(self, *, enable_if_overlay=False):
        perf_cfg = self.settings.setdefault("perf_monitor", dict(DEFAULT_SETTINGS["perf_monitor"]))
        enabled = bool(self._perf_enabled_var.get()) if hasattr(self, "_perf_enabled_var") else bool(perf_cfg.get("enabled"))
        show_overlay = (
            bool(self._perf_overlay_var.get()) if hasattr(self, "_perf_overlay_var") else bool(perf_cfg.get("show_overlay"))
        )
        if enable_if_overlay and show_overlay and not enabled:
            enabled = True
            if hasattr(self, "_perf_enabled_var"):
                self._perf_enabled_var.set(True)
        position = (
            self._perf_pos_var.get() if hasattr(self, "_perf_pos_var") else perf_cfg.get("overlay_position", "Top-Right")
        )
        if position not in PERF_OVERLAY_POSITIONS:
            position = PERF_OVERLAY_POSITIONS[0]
        if hasattr(self, "_perf_pct_var"):
            unit = "pct" if bool(self._perf_pct_var.get()) else "ms"
        else:
            unit = perf_cfg.get("unit", "ms")
        if unit not in PERF_UNIT_MODES:
            unit = "ms"
        perf_cfg["enabled"] = enabled
        perf_cfg["show_overlay"] = show_overlay
        perf_cfg["overlay_position"] = position
        perf_cfg["unit"] = unit
        self._sync_perf_monitor_ui()
        self._schedule_save()

    def _on_death_recap_settings_changed(self):
        raw = dict(self.settings.get("death_recap", DEFAULT_SETTINGS["death_recap"]))
        for attr, key in (
            ("_dr_enabled_var", "enabled"),
            ("_dr_replay_var", "record_replay"),
            ("_dr_near_var", "capture_near_deaths"),
            ("_dr_toast_var", "show_toast"),
            ("_dr_secs_var", "replay_seconds"),
            ("_dr_fps_var", "replay_fps"),
            ("_dr_drop_var", "near_death_drop_pct"),
            ("_dr_max_var", "max_saved_deaths"),
        ):
            var = getattr(self, attr, None)
            if var is not None:
                try:
                    raw[key] = var.get()
                except (tk.TclError, ValueError):
                    pass
        cleaned = normalize_death_recap_settings(raw)
        self.settings["death_recap"] = cleaned
        self._death_recap_version = getattr(self, "_death_recap_version", 0) + 1
        store = getattr(self, "death_recap_store", None)
        if store is not None:
            store.set_max_saved(cleaned["max_saved_deaths"])
        self._sync_death_recap_ui()
        self._schedule_save()

    def _sync_death_recap_ui(self):
        cfg = normalize_death_recap_settings(self.settings.get("death_recap"))
        for attr, key in (
            ("_dr_enabled_var", "enabled"),
            ("_dr_replay_var", "record_replay"),
            ("_dr_near_var", "capture_near_deaths"),
            ("_dr_toast_var", "show_toast"),
            ("_dr_secs_var", "replay_seconds"),
            ("_dr_fps_var", "replay_fps"),
            ("_dr_drop_var", "near_death_drop_pct"),
            ("_dr_max_var", "max_saved_deaths"),
        ):
            var = getattr(self, attr, None)
            if var is not None:
                try:
                    var.set(cfg[key])
                except tk.TclError:
                    pass
        note = getattr(self, "_death_recap_note", None)
        store = getattr(self, "death_recap_store", None)
        if note is not None and note.winfo_exists() and store is not None:
            entries = store.list_entries()
            deaths = sum(1 for e in entries if e.get("kind", "death") == "death")
            nears = sum(1 for e in entries if e.get("kind") == "near_death")
            note.configure(text=f"Saved: {deaths} deaths, {nears} near-deaths")

    def _open_death_recap(self, initial_id=None):
        self._hide_overlay()
        win = getattr(self, "_death_recap_window", None)
        if win is not None and win.exists():
            win.refresh(select_id=initial_id)
            win.lift()
            return
        store = getattr(self, "death_recap_store", None)
        if store is None:
            store = self.death_recap_store = DeathRecapStore()
        self._death_recap_window = DeathRecapWindow(
            self.root,
            store,
            theme=self._app_theme(),
            style_title_bar=self._style_windows_title_bar,
            on_close=lambda: setattr(self, "_death_recap_window", None),
            initial_id=initial_id,
        )
        self._death_recap_window.lift()

    def _sync_perf_monitor_ui(self):
        perf_cfg = self.settings.setdefault("perf_monitor", dict(DEFAULT_SETTINGS["perf_monitor"]))
        enabled = bool(perf_cfg.get("enabled", False))
        show_overlay = bool(perf_cfg.get("show_overlay", False))
        position = perf_cfg.get("overlay_position", PERF_OVERLAY_POSITIONS[0])
        if position not in PERF_OVERLAY_POSITIONS:
            position = PERF_OVERLAY_POSITIONS[0]
        unit = perf_cfg.get("unit", "ms")
        if unit not in PERF_UNIT_MODES:
            unit = "ms"
        if hasattr(self, "_perf_enabled_var"):
            self._perf_enabled_var.set(enabled)
        if hasattr(self, "_perf_overlay_var"):
            self._perf_overlay_var.set(show_overlay)
        if hasattr(self, "_perf_pos_var"):
            self._perf_pos_var.set(position)
        if hasattr(self, "_perf_pct_var"):
            self._perf_pct_var.set(unit == "pct")
        if hasattr(self, "_perf_unit_var") and self._perf_unit_var.get() != unit:
            self._perf_unit_var.set(unit)
        mode_lbl = getattr(self, "_perf_mode_label", None)
        if mode_lbl is not None and mode_lbl.winfo_exists():
            mode_text = "System load (%)" if unit == "pct" else "Frame eq. (ms)"
            if mode_lbl.cget("text") != mode_text:
                mode_lbl.configure(text=mode_text)
        perf_mon = getattr(self, "perf_monitor", None)
        if perf_mon is not None:
            was_enabled = perf_mon.enabled
            perf_mon.set_enabled(enabled)
            if enabled != was_enabled:
                perf_mon.record_event("perf", f"Performance graph {'enabled' if enabled else 'disabled'}.")

        dock = getattr(self, "_perf_dock", None)
        right_col = getattr(self, "_right_col", None)
        preview = getattr(self, "preview", None)
        if dock is not None and dock.winfo_exists():
            packed = bool(dock.winfo_manager())
            if enabled != packed:
                if right_col is not None and dock.master is right_col:
                    pkw = {"side": "bottom", "fill": "x", "pady": (10, 0)}
                elif preview is not None and preview.winfo_exists() and preview.winfo_manager():
                    pkw = {"side": "bottom", "fill": "x", "padx": 14, "pady": (0, 10), "before": preview}
                else:
                    pkw = {"side": "bottom", "fill": "x", "padx": 14, "pady": (0, 10)}
                self._animate_perf_dock(dock, enabled, pkw)

        graph = getattr(self, "_perf_graph", None)
        if graph is not None and graph.winfo_exists():
            graph.set_unit_mode(unit)

        perf_overlay = getattr(self, "_perf_overlay", None)
        if enabled and show_overlay:
            if perf_overlay is None:
                before_mb = process_ram_mb() if perf_mon is not None and not getattr(self, "_perf_graph_ram_measured", False) else 0.0
                self._perf_overlay = PerfOverlayWindow(self.root, unit_mode=unit)
                if perf_mon is not None and not getattr(self, "_perf_graph_ram_measured", False):
                    self._perf_graph_ram_measured = True
                    perf_mon.set_graph_ram_offset(max(0.0, process_ram_mb() - before_mb))
            else:
                perf_overlay.set_unit_mode(unit)
            monitor = self._current_monitor() if hasattr(self, "_current_monitor") else None
            if monitor:
                self._perf_overlay.position_on_monitor(monitor, position)
        elif perf_overlay is not None:
            perf_overlay.destroy()
            self._perf_overlay = None

        if enabled and perf_mon is not None:
            history = perf_mon.snapshot_history()
            if history:
                if graph is not None and graph.winfo_exists():
                    graph.update_samples(history)
                if self._perf_overlay is not None and self._perf_overlay._visible:
                    self._perf_overlay.update_samples(history)
            self._last_perf_sample_at = 0.0
            monitor = self._current_monitor() if hasattr(self, "_current_monitor") else None
            if monitor:
                perf_mon.set_monitor_refresh_hz(monitor_refresh_hz(monitor))

    def _animate_perf_dock(self, dock, show: bool, pack_kwargs: dict):
        """120fps double-buffered Win32 BitBlt vertical slide for the Telemetry Strip dock."""
        from va_ui_kit import (
            Win32SlideStage,
            acquire_hires_timer,
            ease_out_quart,
            freeze_redraw,
            release_hires_timer,
            slide_pack_widget,
        )

        prev_job = getattr(self, "_dock_slide_job", None)
        self._dock_slide_job = None
        if prev_job is not None:
            try:
                self.root.after_cancel(prev_job)
            except tk.TclError:
                pass
            release_hires_timer()
        prev_stage = getattr(self, "_dock_slide_stage", None)
        self._dock_slide_stage = None
        if prev_stage is not None:
            prev_stage.close()

        right_col = getattr(self, "_right_col", None)
        preview_panel = getattr(self, "_preview_panel", None)
        if (
            sys.platform != "win32"
            or right_col is None
            or preview_panel is None
            or dock.master is not right_col
            or not right_col.winfo_exists()
            or not right_col.winfo_viewable()
        ):
            slide_pack_widget(dock, show, pack_kwargs=pack_kwargs, duration_ms=160)
            return

        theme = self._app_theme()
        stage = Win32SlideStage(right_col, theme.bg)
        if not stage.ok:
            slide_pack_widget(dock, show, pack_kwargs=pack_kwargs, duration_ms=160)
            return

        W, H = stage.width, stage.height
        gap = 10
        prev_h0 = preview_panel.winfo_height()
        dock_h = dock.winfo_height() if (not show and dock.winfo_height() > 8) else max(48, dock.winfo_reqheight())
        preview_cv = getattr(self, "_preview_host", None) or getattr(self, "preview", None)
        tb_h = preview_cv.winfo_y() if (preview_cv is not None and preview_cv.winfo_exists()) else 54
        pad_x = preview_cv.winfo_x() if (preview_cv is not None and preview_cv.winfo_exists()) else 14
        pad_b = 14
        pos_bar = getattr(self, "_position_bar", None)
        has_pos = bool(pos_bar is not None and pos_bar.winfo_exists() and pos_bar.winfo_ismapped())
        pos_x = (pad_x + pos_bar.winfo_x()) if has_pos else 26
        pos_y0 = (tb_h + pos_bar.winfo_y()) if has_pos else max(tb_h, prev_h0 - 52)
        pos_w = pos_bar.winfo_width() if has_pos else 0
        pos_h = pos_bar.winfo_height() if has_pos else 0
        pos_from_bot = prev_h0 - pos_y0

        start_dock_h = 0 if show else (dock_h + gap)
        end_dock_h = (dock_h + gap) if show else 0

        dock_key = (theme.name, ui_corners_mode(self.settings), W, dock_h)
        dock_dc = None
        if not show and dock_h > 4 and prev_h0 + gap + dock_h <= H:
            self._free_dock_open_cache()
            snap = stage.snapshot_rect_to_dc(0, prev_h0 + gap, W, dock_h)
            if snap is not None:
                self._dock_open_cache = (dock_key, snap)
                if not getattr(self, "_dock_cache_bound", False):
                    self._dock_cache_bound = True
                    self.root.bind("<Destroy>", lambda e: self._free_dock_open_cache() if e.widget is self.root else None, add="+")
        elif show:
            cached = getattr(self, "_dock_open_cache", None)
            if cached is not None and cached[0] == dock_key:
                dock_dc = cached[1][0]

        self._dock_slide_stage = stage
        self._dock_slide_hires = acquire_hires_timer()
        t0 = time.perf_counter()
        dur = 0.19

        def _release_dock_hires():
            if getattr(self, "_dock_slide_hires", False):
                self._dock_slide_hires = False
                release_hires_timer()

        def _step():
            self._dock_slide_job = None
            if not right_col.winfo_exists() or stage._closed:
                _release_dock_hires()
                if self._dock_slide_stage is stage:
                    self._dock_slide_stage = None
                stage.close()
                return
            try:
                u = min(1.0, (time.perf_counter() - t0) / dur)
                cur_slot = round(start_dock_h + (end_dock_h - start_dock_h) * ease_out_quart(u))
                cur_prev_h = max(tb_h + 40, H - cur_slot)

                stage.fill_rect(0, 0, W, H, theme.bg)
                # Preview panel top + interior + rising/falling bottom frame + bottom-left selection pill.
                keep_h = max(tb_h, cur_prev_h - pad_b)
                stage.blit_src(0, 0, W, min(keep_h, prev_h0 - pad_b), 0, 0)
                if cur_prev_h > prev_h0:
                    extra_y0 = prev_h0 - pad_b - 1
                    extra_y1 = cur_prev_h - pad_b
                    stage.fill_rect(0, extra_y0, W, extra_y1, theme.panel)
                    stage.fill_rect(pad_x, extra_y0, W - pad_x, extra_y1, theme.ink)
                    stage.fill_rect(0, extra_y0, 1, extra_y1, theme.line)
                    stage.fill_rect(W - 1, extra_y0, W, extra_y1, theme.line)
                    stage.fill_rect(pad_x, extra_y0, pad_x + 1, extra_y1, theme.line)
                    stage.fill_rect(W - pad_x - 1, extra_y0, W - pad_x, extra_y1, theme.line)
                if has_pos and pos_w > 0 and pos_h > 0:
                    new_pos_y = cur_prev_h - pos_from_bot
                    if new_pos_y != pos_y0 and pos_y0 < cur_prev_h - pad_b:
                        stage.fill_rect(pos_x, pos_y0, pos_x + pos_w, min(cur_prev_h - pad_b, pos_y0 + pos_h), theme.ink)
                    if new_pos_y >= tb_h + 2:
                        stage.blit_src(pos_x, new_pos_y, pos_w, pos_h, pos_x, pos_y0)
                # Crisp bottom 14px cap (canvas bottom border + rounded BL/BR panel corners).
                stage.blit_src(0, cur_prev_h - pad_b - 1, W, pad_b + 1, 0, prev_h0 - pad_b - 1)

                # Sliding dock strip at bottom of right_col.
                dock_top = cur_prev_h + gap
                vis_h = H - dock_top
                if vis_h > 2:
                    if not show:
                        stage.blit_src(0, dock_top, W, min(vis_h, dock_h), 0, prev_h0 + gap)
                    elif dock_dc is not None:
                        stage.blit_src(0, dock_top, W, min(vis_h, dock_h), 0, 0, src_dc=dock_dc)
                    else:
                        stage.fill_rect(0, dock_top, W, H, theme.panel)
                        stage.fill_rect(0, dock_top, W, dock_top + 1, theme.line)
                        stage.fill_rect(0, dock_top, 1, H, theme.line)
                        stage.fill_rect(W - 1, dock_top, W, H, theme.line)
                        if vis_h >= 6:
                            stage.fill_rect(0, H - 1, W, H, theme.line)

                stage.present()
            except Exception:
                _release_dock_hires()
                if self._dock_slide_stage is stage:
                    self._dock_slide_stage = None
                stage.close()
                return
            if u < 1.0:
                self._dock_slide_job = self.root.after(8, _step)
            else:
                _release_dock_hires()
                self._dock_slide_stage = None
                with freeze_redraw(right_col):
                    if show and not dock.winfo_manager():
                        dock.pack(**pack_kwargs)
                    elif not show and dock.winfo_manager():
                        dock.pack_forget()
                    if hasattr(self, "_refresh_preview"):
                        self._refresh_preview()
                    stage.close()

        _step()

    def _free_dock_open_cache(self):
        cache = getattr(self, "_dock_open_cache", None)
        self._dock_open_cache = None
        if cache is not None:
            Win32SlideStage.free_dc_snapshot(cache[1])

    def _cancel_perf_dock_slide(self):
        job = getattr(self, "_dock_slide_job", None)
        self._dock_slide_job = None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        if getattr(self, "_dock_slide_hires", False):
            self._dock_slide_hires = False
            release_hires_timer()
        stage = getattr(self, "_dock_slide_stage", None)
        self._dock_slide_stage = None
        if stage is not None:
            stage.close()
        self._free_dock_open_cache()

    def _maybe_trim_ram(self, sample):
        if sys.platform != "win32" or self.status not in ("running", "warning"):
            return
        if sample.ram_mb < _RAM_TRIM_MB:
            self._ram_high_since = None
            return
        if self._ram_high_since is None:
            self._ram_high_since = sample.ts
        if sample.ts < self._ram_trim_after or sample.ts - self._ram_high_since < _RAM_TRIM_DELAY:
            return
        # Windows may need to reload active pages after a trim. Wait for a break in gameplay.
        if not (self._in_safe_area or self._skill_bar_gray or self._game_screen_open) and is_poe2_in_foreground():
            return
        self._ram_trim_after = sample.ts + _RAM_TRIM_COOLDOWN
        trim_process_working_set()

    def _update_perf_display(self, *, overlay_visible: bool):
        perf_mon = getattr(self, "perf_monitor", None)
        if perf_mon is None:
            return
        perf_cfg = self.settings.get("perf_monitor", {})
        enabled = bool(perf_cfg.get("enabled", False))
        perf_overlay = getattr(self, "_perf_overlay", None)
        if not enabled:
            if perf_overlay is not None:
                perf_overlay.set_visible(False)
            now = time.monotonic()
            if now - self._last_perf_sample_at >= 2.0:
                self._last_perf_sample_at = now
                self._maybe_trim_ram(perf_mon.sample(status=self.status, diagnostic_only=True))
            return

        t0 = time.perf_counter()
        try:
            show_in_game = (
                bool(perf_cfg.get("show_overlay", False))
                and overlay_visible
                and self.layout_editor is None
            )
            if perf_overlay is not None:
                if show_in_game:
                    monitor = self._current_monitor()
                    if monitor:
                        perf_overlay.position_on_monitor(monitor, perf_cfg.get("overlay_position", "Top-Right"))
                perf_overlay.set_visible(show_in_game)

            now = time.monotonic()
            if (now - self._last_perf_sample_at) >= PERF_SAMPLE_INTERVAL:
                self._last_perf_sample_at = now
                snap = perf_mon.sample(
                    status=self.status,
                    poll_delay=float(self.settings.get("poll_delay", DEFAULT_POLL_DELAY)),
                )
                self._maybe_trim_ram(snap)
                graph = getattr(self, "_perf_graph", None)
                dock = getattr(self, "_perf_dock", None)
                dock_visible = graph is not None and dock is not None and dock.winfo_exists() and dock.winfo_viewable()
                if not dock_visible and not (perf_overlay is not None and show_in_game):
                    return
                history = perf_mon.snapshot_history()
                if dock_visible:
                    graph.update_samples(history)
                    eng_lbl = getattr(self, "_perf_engine_label", None)
                    if eng_lbl is not None and eng_lbl.winfo_exists():
                        text = f"Engine: {snap.engine}"
                        if eng_lbl.cget("text") != text:
                            eng_lbl.configure(text=text)
                if perf_overlay is not None and show_in_game:
                    perf_overlay.update_samples(history)
        except tk.TclError:
            pass
        finally:
            perf_mon.record_self_graph_ms((time.perf_counter() - t0) * 1000.0)

    def _reset_perf_session(self):
        perf_mon = getattr(self, "perf_monitor", None)
        if perf_mon is not None:
            perf_mon.reset_metrics()
            self._last_perf_sample_at = 0.0
        graph = getattr(self, "_perf_graph", None)
        if graph is not None and graph.winfo_exists():
            graph.update_samples([])
        perf_overlay = getattr(self, "_perf_overlay", None)
        if perf_overlay is not None:
            perf_overlay.graph.update_samples([])
        note = getattr(self, "_perf_session_note", None)
        if note is not None and note.winfo_exists():
            note.configure(text="Performance counters reset.")

    @staticmethod
    def _default_log_dir():
        docs = Path.home() / "Documents"
        return (docs if docs.is_dir() else Path.home()) / "VaalAuras Logs"

    def _effective_log_dir(self):
        raw = str(self.settings.get("auto_save_log_dir", "") or "").strip()
        return Path(raw) if raw else self._default_log_dir()

    def save_session_log(self, path=None, *, parent=None, on_error=None):
        perf_mon = getattr(self, "perf_monitor", None)
        if perf_mon is None:
            return None
        if path is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            pref_dir = self._effective_log_dir()
            init_dir = pref_dir if pref_dir.is_dir() else Path.home()
            path = filedialog.asksaveasfilename(
                parent=parent or self.root,
                title="Save VaalAuras session log",
                initialdir=init_dir,
                initialfile=f"vaalauras_session_{stamp}.json",
                defaultextension=".json",
                filetypes=(("VaalAuras session log", "*.json"), ("All files", "*.*")),
            )
            if not path:
                return None
        try:
            now = time.monotonic()
            perf_mon.record_event(
                "export_snapshot", "Last resource readings at export",
                resources={name: {"value": (stat.cur, stat.max),
                                  "display_age_s": round(now - stat.last_good, 2) if stat.last_good else None}
                           for name, stat in getattr(self, "stats", {}).items()},
            )
            crash_log = None
            crash_path = getattr(self, "_crash_log_path", None)
            if crash_path:
                try:
                    with open(crash_path, "r", encoding="utf-8", errors="replace") as handle:
                        crash_log = handle.read(128_000)
                except OSError:
                    pass
            gpus = getattr(self, "gpu_options", ())
            if "torch" in sys.modules and any(
                (g.vendor == "NVIDIA" and g.cuda_index is None)
                or (g.vendor == "AMD" and g.rocm_index is None)
                for g in gpus
            ):
                gpus = enumerate_gpus(probe_torch=True)
                self.gpu_options = gpus
            saved = perf_mon.save_session_log(
                path,
                settings=self.settings,
                gpus=gpus,
                monitors=getattr(self, "monitor_options", ()),
                status=self.status,
                crash_log=crash_log,
            )
        except OSError as error:
            msg = f"Could not save session log: {error}"
            if on_error is not None:
                on_error("Could not save the log. Choose another location or quit without saving.")
            if hasattr(self, "_perf_session_note") and self._perf_session_note.winfo_exists():
                self._perf_session_note.configure(text=msg)
            if hasattr(self, "detection_note"):
                self.detection_note.config(text="Couldn’t save the session report.")
            return None
        summary = f"Saved {saved.name} ({len(perf_mon.session_samples)} samples, {len(perf_mon.events)} events)."
        if hasattr(self, "_perf_session_note") and self._perf_session_note.winfo_exists():
            self._perf_session_note.configure(text=summary)
        if hasattr(self, "detection_note"):
            self.detection_note.config(text=f"Saved session report as {saved.name}.")
        return saved

    def _request_close(self):
        cancel_hk = getattr(self, "_cancel_hotkey_capture", None)
        if callable(cancel_hk):
            cancel_hk()
        auto_save_error = ""
        if self.settings.get("auto_save_logs", False):
            try:
                target_dir = self._effective_log_dir()
                target_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                target_path = target_dir / f"vaalauras_session_{stamp}.json"
                if self.save_session_log(path=target_path) is not None:
                    self._close()
                    return
                auto_save_error = "Auto-save failed. Choose another folder or quit without saving."
            except OSError:
                auto_save_error = "Auto-save folder could not be created. Choose another location or quit without saving."

        existing = getattr(self, "_quit_prompt", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.lift()
                    return
            except tk.TclError:
                pass
            self._quit_prompt = None
        # Dismiss topmost skill popups before opening the modal quit dialog so its
        # grab cannot leave an unresponsive topmost popup floating over the game.
        self._clear_skill_switch()
        try:
            if self.root.state() in ("iconic", "withdrawn"):
                self._restore_from_tray()
        except tk.TclError:
            pass
        theme = self._app_theme()
        win = self._quit_prompt = tk.Toplevel(self.root, bg=theme.panel)
        win.withdraw()
        win.transient(self.root)
        win.title("Exit VaalAuras")
        win.resizable(False, False)

        def cancel():
            self._quit_prompt = None
            win.destroy()

        def quit_app():
            cancel()
            self._close()

        def save_and_quit():
            notice.configure(text="")
            if self.save_session_log(parent=win, on_error=lambda text: notice.configure(text=text)) is not None:
                quit_app()

        win.protocol("WM_DELETE_WINDOW", cancel)
        win.bind("<Escape>", lambda _: cancel())
        body = tk.Frame(win, bg=theme.panel, padx=16, pady=14)
        body.pack(fill="both", expand=True)
        self._label(body, "Do you wish to save the log?", theme.accent_hi, 11, True).pack(anchor="w")
        notice = self._label(body, auto_save_error, theme.red, 9, wraplength=320, justify="left")
        notice.pack(anchor="w")
        actions = tk.Frame(body, bg=theme.panel)
        actions.pack(fill="x", pady=(8, 0))
        for label, command, primary in (
            ("Cancel", cancel, False),
            ("Quit without saving", quit_app, False),
            ("Save log and quit", save_and_quit, True),
        ):
            button = self._button(actions, label, command, primary=primary, compact=True)
            button.configure(takefocus=True)
            button.bind("<Return>", lambda _, target=button: target.invoke())
            button.pack(side="left", padx=(0, 6))
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"{x:+d}{y:+d}")
        self._style_windows_title_bar(win)
        win.deiconify()
        win.grab_set()
        button.focus_set()

    def _toggle_overlay(self, *, notify=False):
        if self.stop_event is not None and not self.stop_event.is_set():
            announce_stop = notify and not self._calibration_only
            self.stop()
            if announce_stop:
                self._show_hotkey_notice("Live tracking disabled")
        else:
            self.start()
            if notify and self.stop_event is not None and not self.stop_event.is_set():
                self._show_hotkey_notice("Live tracking enabled")

    def start(self, *, calibration_only=False):
        if self.stop_event and not self.stop_event.is_set(): return
        if self.worker is not None and self.worker.is_alive():
            self.worker.join(timeout=2.0)
            if self.worker.is_alive():
                self.detection_note.config(text="Waiting for the overlay to stop…")
                return
        self._calibration_only = calibration_only
        self._ram_high_since = None
        self._sound_alert_state.reset()
        self._calibration_notice_until = 0.0
        self._in_safe_area = None
        self._area_name = None
        self._skill_bar_gray = False
        self._player_dead = False
        self._player_dead_at = 0.0
        self._overlay_visibility_override = None
        self._game_screen_open = False
        self.overlay_test_mode = False
        self.overlay_test_btn.config(text="Test overlay")
        self.calibration_requested.clear()
        self._skill_cooldown_states = {}
        self._skill_counts = {}
        self._skill_glory = {}
        self._skill_exerted = {}
        self._skill_stages = {}
        self._charm_views = ()
        self._flask_views = ()
        self._clear_boss_state()
        for tracker in self._effect_trackers.values():
            tracker.clear()
        self._reset_resource_readings()
        self._ui_dirty_counter += 1
        if calibration_only:
            self._destroy_overlay()
        else:
            self._create_overlay()
            self._hide_overlay()
        if getattr(self, "_perf_overlay", None) is not None:
            self._perf_overlay.set_visible(False)
        self._clear_skill_switch()
        self.stop_event = threading.Event()
        self.status = "calibrating"
        self.detection_note.config(text="Starting the overlay…")
        if getattr(self, "perf_monitor", None) is not None:
            self.perf_monitor.record_event(
                "session",
                "Recalibration started." if calibration_only else "Overlay started.",
                detection_system=self.settings.get("detection_system"),
                gpu_device=self.settings.get("gpu_device"),
            )
        self._manual_stop_while_poe2 = False
        self._sync_overlay_button()
        self._update_tray_tooltip()
        self.worker = threading.Thread(target=self._worker_loop, args=(self.stop_event,),
                                       kwargs={"calibration_only": calibration_only}, daemon=True)
        self.worker.start()

    def _drain_messages(self):
        messages = getattr(self, "messages", None)
        if messages is None:
            return
        keep = []
        try:
            while True:
                item = messages.get_nowait()
                if isinstance(item, tuple) and item and item[0] in ("update_check", "schedule_save"):
                    keep.append(item)
        except queue.Empty:
            pass
        for item in keep:
            messages.put(item)

    @staticmethod
    def _run_main_thread_gc(*, cuda_empty_cache: bool = False, trim: bool = True):
        gc.collect()
        if cuda_empty_cache:
            torch_mod = sys.modules.get("torch")
            if torch_mod is not None:
                try:
                    if torch_mod.cuda.is_available():
                        torch_mod.cuda.empty_cache()
                except Exception:
                    pass
        if trim:
            trim_process_working_set()

    def stop(self):
        self._clear_skill_switch()
        if self.stop_event: self.stop_event.set()
        if self.worker is not None and self.worker.is_alive():
            self.worker.join(timeout=2.0)
        if self.worker is not None and not self.worker.is_alive():
            self.worker = None
        self._drain_messages()
        self._calibration_only = False
        self._sound_alert_state.reset()
        self._sound_player.stop()
        self._calibration_notice_until = 0.0
        self.status = "stopped"
        self._area_name = None
        self._game_screen_open = False
        self._player_dead = False
        self._player_dead_at = 0.0
        self._skill_cooldown_states = {}
        self._skill_counts = {}
        self._skill_glory = {}
        self._skill_exerted = {}
        self._skill_stages = {}
        self._charm_views = ()
        self._flask_views = ()
        self._clear_boss_state()
        for tracker in self._effect_trackers.values():
            tracker.clear()
        self.overlay_test_mode = False
        if hasattr(self, "overlay_test_btn"): self.overlay_test_btn.config(text="Test overlay")
        self._destroy_overlay()
        if getattr(self, "_perf_overlay", None) is not None:
            self._perf_overlay.set_visible(False)
        if getattr(self, "perf_monitor", None) is not None:
            self.perf_monitor.record_event("session", "Overlay stopped.")
        if self.settings.get("auto_start_on_poe2", False) and is_poe2_running():
            self._manual_stop_while_poe2 = True
        self._sync_overlay_button()
        self._update_tray_tooltip()
        self.detection_note.config(text="Overlay stopped.")
        self._deferred_gc = None
        self._run_main_thread_gc(cuda_empty_cache=True, trim=True)


    def _play_preset_sound(self, preset_name, *, volume=DEFAULT_ALERT_VOLUME):
        presets = getattr(self, "_sound_presets", None)
        if not presets:
            presets = sound_presets(DATA_DIR, APP_DIR)
        path = presets.get(preset_name)
        if path is None:
            return False
        try:
            self._sound_player.play(path, volume=volume)
            return True
        except RuntimeError:
            return False

    def _clear_boss_state(self):
        tracker = getattr(self, "_boss_tracker", None)
        if tracker is not None:
            tracker.clear()
        self._boss_cull_view = None
        self._boss_debuff_views = ()
        self._boss_log_present = False

    def _handle_boss_frame(self, captured_at, obs):
        cfg = self.settings.get("boss_tracking", {})
        event = self._boss_tracker.update(obs, cfg, captured_at)
        self._boss_cull_view = event.hp_pct if event.in_cull_range else None
        self._boss_debuff_views = event.active_debuffs
        prev_present = bool(getattr(self, "_boss_log_present", False))
        self._boss_log_present = bool(event.boss_present)
        perf_mon = getattr(self, "perf_monitor", None)
        if perf_mon is not None:
            hp_val = round(event.hp_pct, 1) if event.hp_pct is not None else None
            if event.boss_present and not prev_present:
                perf_mon.record_event("boss_tracking", "Boss detected", hp_pct=hp_val)
            elif not event.boss_present and prev_present:
                perf_mon.record_event("boss_tracking", "Boss lost")
            if event.cull_triggered:
                perf_mon.record_event(
                    "boss_tracking", "Boss entered cull range",
                    hp_pct=hp_val, threshold=cfg.get("cull_threshold", 10),
                )
            if event.gained_debuffs or event.dropped_debuffs:
                perf_mon.record_event(
                    "boss_tracking", "Boss debuffs updated",
                    hp_pct=hp_val,
                    gained=list(event.gained_debuffs),
                    dropped=list(event.dropped_debuffs),
                    active=[name for name, _ in event.active_debuffs],
                )
        can_play_sound = (
            self.status in ("running", "warning")
            and not self._calibration_only
            and not self._game_screen_open
            and is_poe2_in_foreground()
        )
        if not can_play_sound:
            return event
        alerts = self.settings.get("sound_alerts", {})
        if event.cull_triggered and cfg.get("cull_sound", True):
            if alerts.get("boss_cull", {}).get("boss_cull"):
                self._play_sound_alert("boss_cull", "boss_cull")
            else:
                self._play_preset_sound(cfg.get("cull_sound_preset", "Alarm.ogg"))
        lost_alerts = alerts.get("boss_debuffs_lost", {})
        for name in event.dropped_debuffs:
            if name in lost_alerts:
                self._play_sound_alert("boss_debuffs_lost", name)
            elif BOSS_ANY_DEBUFF_TARGET in lost_alerts:
                self._play_sound_alert("boss_debuffs_lost", BOSS_ANY_DEBUFF_TARGET)
            elif cfg.get("debuff_drop_sound", True):
                self._play_preset_sound(cfg.get("debuff_drop_preset", "Chime.ogg"))
        gained_alerts = alerts.get("boss_debuffs_gained", {})
        for name in event.gained_debuffs:
            if name in gained_alerts:
                self._play_sound_alert("boss_debuffs_gained", name)
            elif BOSS_ANY_DEBUFF_TARGET in gained_alerts:
                self._play_sound_alert("boss_debuffs_gained", BOSS_ANY_DEBUFF_TARGET)
        return event

    def _death_recap_open(self):
        win = getattr(self, "_death_recap_window", None)
        return win is not None and win.exists()

    def _update_player_dead_state(self, now):
        if self.status not in ("running", "warning") or getattr(self, "_calibration_only", False):
            self._player_dead = False
            return False
        stale_after = max(2.5, float(self.settings.get("poll_delay", DEFAULT_POLL_DELAY)) * 3.5)
        stats = getattr(self, "stats", {}) or {}
        life = stats.get("life")
        life_fresh = (
            life is not None and life.cur is not None and life.max is not None
            and life.max > 0 and life.last_good > 0 and (now - life.last_good) <= stale_after
        )
        dead = bool(getattr(self, "_player_dead", False))
        dead_at = float(getattr(self, "_player_dead_at", 0.0))
        if life_fresh:
            if life.cur <= 0:
                if not dead:
                    self._player_dead = True
                    self._player_dead_at = now
                    dead = True
            elif life.cur > 0 and life.last_good > dead_at:
                self._player_dead = False
                dead = False
        elif dead and not self.settings.get("bar_visibility", {}).get("life", True):
            shield = stats.get("shield")
            if (shield is not None and shield.cur is not None and shield.cur > 0
                    and shield.last_good > dead_at
                    and (now - shield.last_good) <= stale_after):
                self._player_dead = False
                dead = False
        return dead

    _COMBAT_FADE_RAMP_SECONDS = 0.45

    def _is_in_combat(self, now, cd_anim=(), resource_values=None):
        if self.overlay_test_mode or self._calibration_only or self.status not in ("running", "warning"):
            return True
        if any(step > 0 or (text and not text.endswith("%")) for _sid, step, text, _glow in cd_anim):
            return True
        debuff_tracker = self._effect_trackers.get("debuffs")
        if debuff_tracker is not None:
            active_debuffs = debuff_tracker.current(now)
            if any(d.remaining_seconds is not None for d in active_debuffs):
                return True
            static_debuffs = frozenset(
                (d.name, d.magnitude_flat, d.magnitude_percent)
                for d in active_debuffs if d.remaining_seconds is None
            )
            prev_static = getattr(self, "_combat_fade_static_debuffs", frozenset())
            if static_debuffs != prev_static:
                self._combat_fade_static_debuffs = static_debuffs
                if static_debuffs - prev_static:
                    return True
        values = resource_values if resource_values is not None else self._values()
        vis = self.settings.get("bar_visibility", {})
        prev_res = getattr(self, "_combat_fade_prev_resources", None)
        if prev_res is None:
            prev_res = self._combat_fade_prev_resources = {}
        in_combat = False
        for name in ("life", "shield", "ward", "mana"):
            if not vis.get(name, True):
                continue
            cur, mx = values.get(name, (None, None))
            if cur is None or mx is None or mx <= 0:
                continue
            prev = prev_res.get(name)
            if prev != (cur, mx):
                prev_res[name] = (cur, mx)
                if cur < mx or (prev is not None and cur < prev[0]):
                    in_combat = True
            if cur < mx:
                low_thr = float(self.settings.get(f"low_{name}", 0.0) or 0.0)
                if low_thr > 0.0 and cur / mx <= low_thr:
                    in_combat = True
        return in_combat

    def _combat_fade_factor(self, now, cd_anim=(), resource_values=None):
        cfg = self.settings.get("combat_fade")
        if not isinstance(cfg, dict) or not cfg.get("enabled", False):
            return 1.0, False
        if self._is_in_combat(now, cd_anim, resource_values):
            self._last_combat_at = now
            return 1.0, False
        linger = float(cfg.get("linger_seconds", DEFAULT_COMBAT_FADE["linger_seconds"]))
        elapsed_idle = now - float(getattr(self, "_last_combat_at", 0.0))
        if elapsed_idle < linger:
            return 1.0, False
        target = max(0.05, min(1.0, int(cfg.get("idle_alpha", DEFAULT_COMBAT_FADE["idle_alpha"])) / 100.0))
        ramp_t = elapsed_idle - linger
        if ramp_t < self._COMBAT_FADE_RAMP_SECONDS:
            frac = max(0.0, min(1.0, ramp_t / self._COMBAT_FADE_RAMP_SECONDS))
            return 1.0 - (1.0 - target) * frac, True
        return target, False

    def _tick(self):
        tick_t0 = time.perf_counter()
        perf_mon = getattr(self, "perf_monitor", None)
        incidents = getattr(self, "_incident_log", None)
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "status":
                    self.status = value
                    if perf_mon is not None:
                        perf_mon.record_event("status", f"Status -> {value}")
                    if value == "error":
                        if self.stop_event: self.stop_event.set()
                        self._sound_alert_state.reset()
                        self._game_screen_open = False
                        self._charm_views = ()
                        self._flask_views = ()
                        for tracker in self._effect_trackers.values():
                            tracker.clear()
                        self._sync_overlay_button()
                elif kind in ("log", "diagnostic"):
                    text, detail = value if isinstance(value, tuple) else (value, value)
                    if kind == "log" or time.monotonic() >= self._calibration_notice_until:
                        self.detection_note.config(text=text)
                    if perf_mon is not None:
                        if kind == "log":
                            perf_mon.record_event(kind, detail)
                        elif detail != self._last_logged_diag:
                            if "idle (" not in detail and "updated" not in detail:
                                perf_mon.record_event(kind, detail)
                            self._last_logged_diag = detail
                elif kind == "auto_calibration":
                    stop_event, note, calibration_only = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self.detection_note.config(text=note)
                        if perf_mon is not None:
                            perf_mon.record_event("calibration", str(note), calibration_only=bool(calibration_only))
                        self._calibration_notice_until = time.monotonic() + 4
                        if calibration_only:
                            stop_event.set()
                            self._calibration_only = False
                            self._game_screen_open = False
                            self.status = "stopped"
                            self._sync_overlay_button()
                        self.root.bell()
                elif kind == "character_relogged":
                    if value is self.stop_event and not value.is_set():
                        self._player_dead = False
                        for tracker in getattr(self, "_effect_trackers", {}).values():
                            tracker.clear()
                        self._clear_skill_switch()
                        self._deferred_gc = None
                        self._run_main_thread_gc(cuda_empty_cache=True, trim=True)
                elif kind == "skill_assignments":
                    stop_event, matches = value
                    if stop_event is self.stop_event and not stop_event.is_set() and is_poe2_in_foreground():
                        if perf_mon is not None:
                            found = sum(bool(name) for name in matches.values())
                            perf_mon.record_event("skills", f"Detected {found} skills", matches=dict(matches))
                        self._review_detected_skills(stop_event, matches)
                elif kind == "skill_rescan":
                    request, matches = value
                    self._accept_skill_rescan(request, matches)
                elif kind == "skill_keybinds":
                    stop_event, detected_keys = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self._apply_detected_keybinds(detected_keys)
                elif kind == "gray_skill_bar":
                    stop_event, gray = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self._skill_bar_gray = gray
                        if gray:
                            self._clear_boss_state()
                elif kind == "safe_area":
                    if isinstance(value, tuple) and len(value) == 3:
                        stop_event, in_safe_area, area_name = value
                    else:
                        stop_event, in_safe_area = value
                        area_name = getattr(self, "_area_name", None)
                    if stop_event is self.stop_event and not stop_event.is_set():
                        if perf_mon is not None and in_safe_area != self._in_safe_area:
                            note = {True: "Entered a hideout or town", False: "Entered a gameplay area"}
                            perf_mon.record_event("area", note.get(in_safe_area, "Current area unknown"))
                        self._in_safe_area = in_safe_area
                        self._area_name = area_name
                        if in_safe_area is True:
                            self._player_dead = False
                            self._clear_boss_state()
                            self._sound_alert_state.reset("buffs_missing")
                elif kind == "player_dead":
                    stop_event, dead = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        if dead:
                            self._player_dead = True
                            self._player_dead_at = time.monotonic()
                            for tracker in getattr(self, "_effect_trackers", {}).values():
                                tracker.clear()
                            self._clear_boss_state()
                            self._hide_overlay()
                        else:
                            self._player_dead = False
                elif kind == "game_screen":
                    stop_event, screen_open = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        if perf_mon is not None and screen_open != self._game_screen_open:
                            perf_mon.record_event("screen", "Game screen opened" if screen_open else "Gameplay resumed")
                        self._game_screen_open = screen_open
                        if screen_open:
                            self._clear_boss_state()
                            self._sound_alert_state.reset()
                        self.detection_note.config(text="Overlay hidden while gameplay is out of view." if screen_open
                                                   else "Gameplay is back in view. Tracking resumed.")
                elif kind == "sound_skill_ready":
                    stop_event, group, names = value
                    if stop_event is self.stop_event and not stop_event.is_set() and self._live_sound_alerts(group):
                        self._emit_sound_alerts(group, names)
                elif kind == "sound_resource":
                    stop_event, name, reading = value
                    if stop_event is self.stop_event and not stop_event.is_set() and self._live_sound_alerts(name):
                        threshold = self.settings.get(f"low_{name}")
                        if self._sound_alert_state.resource_alert(name, reading, threshold):
                            self._emit_sound_alerts(name, (name,))
                elif kind == "sound_reset":
                    if value is self.stop_event and not value.is_set():
                        self._sound_alert_state.reset()
                elif kind == "skills":
                    self._skill_cooldown_states, self._skill_counts, self._skill_glory = value
                    self._skills_version += 1
                elif kind == "skill_exerted":
                    stop_event, exerted = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self._skill_exerted = exerted
                        self._skills_version += 1
                elif kind == "skill_stages":
                    stop_event, stages = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self._skill_stages = stages
                        self._skills_version += 1
                elif kind == "charms":
                    stop_event, views = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        if self._live_sound_alerts("charms_empty"):
                            self._emit_sound_alerts(
                                "charms_empty",
                                self._sound_alert_state.empty_charms(views, resolve_name=charm_name_from_artwork),
                            )
                        self._charm_views = views
                elif kind == "flasks":
                    stop_event, views = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        if self._live_sound_alerts("flasks"):
                            self._emit_sound_alerts("flasks", self._sound_alert_state.full_flasks(views))
                        if self._live_sound_alerts("flasks_low"):
                            low_thr = float(self.settings["flasks"].get("low_threshold", 0.25))
                            self._emit_sound_alerts("flasks_low", self._sound_alert_state.low_flasks(views, low_thr))
                        if views != self._flask_views:
                            self._flask_views = views
                elif kind == "gc_collect":
                    cuda_empty, trim = value if isinstance(value, tuple) and len(value) == 2 else (False, True)
                    prev_gc = getattr(self, "_deferred_gc", None)
                    if prev_gc is not None:
                        self._deferred_gc = (prev_gc[0] or bool(cuda_empty), prev_gc[1] or bool(trim))
                    else:
                        self._deferred_gc = (bool(cuda_empty), bool(trim))
                elif kind == "update_check":
                    release, manual = value
                    self._on_update_check_complete(release, manual=manual)
                elif kind == "schedule_save":
                    self._schedule_save()
                elif kind == "death_recap_saved":
                    stop_event, recap_id, summary = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self._sync_death_recap_ui()
                        win = getattr(self, "_death_recap_window", None)
                        if win is not None and win.exists():
                            win.refresh(select_id=recap_id)
                        dr_cfg = self.settings.get("death_recap", {})
                        if dr_cfg.get("show_toast", True):
                            is_near = isinstance(summary, dict) and summary.get("kind") == "near_death"
                            chord = self.settings.get("hotkeys", {}).get("death_recap", "Shift+5")
                            label = "Near-Death saved" if is_near else "Death Recap saved"
                            self._show_hotkey_notice(f"{label} ({chord})")
                        if perf_mon is not None:
                            perf_mon.record_event("death_recap", "Saved recap", recap_id=recap_id,
                                                  recap_kind=summary.get("kind") if isinstance(summary, dict) else "death")
                elif kind == "death_recap_enriched":
                    stop_event, recap_id, _poe = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        win = getattr(self, "_death_recap_window", None)
                        if win is not None and win.exists():
                            win.refresh(select_id=recap_id)
                        dr_cfg = self.settings.get("death_recap", {})
                        if dr_cfg.get("show_toast", True):
                            self._show_hotkey_notice("PoE2 Death Summary attached")
                elif kind == "boss_frame":
                    stop_event, captured_at, obs = value
                    if stop_event is self.stop_event and not stop_event.is_set():
                        self._handle_boss_frame(captured_at, obs)
                elif kind in EFFECT_GROUPS:
                    stop_event, captured_at, observations, message, _frame = value
                    if (stop_event is self.stop_event and not stop_event.is_set()
                            and self._tracks_effects(kind)):
                        tracker = self._effect_trackers[kind]
                        if message is None:
                            tracker.clear()
                            self._sound_alert_state.reset(kind)
                        elif observations is not None:
                            if kind == "buffs":
                                tracker.set_duration_holds(buff_weapon_set_holds(self.settings))
                            tracker.update(observations, now=captured_at)
                            current_views = tracker.current(captured_at)
                            rules_map = self._effect_rules_map(kind)
                            if self._live_sound_alerts(kind):
                                gained = self._sound_alert_state.gained_effects(kind, current_views, rules=rules_map)
                                self._emit_sound_alerts(kind, gained)
                            if kind == "buffs":
                                if self._live_sound_alerts("buffs_lost"):
                                    lost = self._sound_alert_state.lost_effects("buffs", current_views)
                                    self._emit_sound_alerts("buffs_lost", lost)
                                if self._live_sound_alerts("buffs_expiring"):
                                    exp_thresholds = {
                                        name: r["expire_seconds"] for name, r in rules_map.items()
                                        if r.get("expire_seconds")
                                    }
                                    expiring = self._sound_alert_state.expiring_effects(
                                        "buffs", current_views, thresholds=exp_thresholds,
                                    )
                                    self._emit_sound_alerts("buffs_expiring", expiring)
                                if self._live_sound_alerts("buffs_missing"):
                                    watched = tuple(self.settings["sound_alerts"].get("buffs_missing", ()))
                                    in_combat = (self._in_safe_area is not True and not self._skill_bar_gray)
                                    missing = self._sound_alert_state.missing_effects(
                                        "buffs", current_views, watched, active_area=in_combat,
                                    )
                                    self._emit_sound_alerts("buffs_missing", missing)
                        if kind == "debuffs":
                            rate = tracker.temporal_chains_rate()
                            for effect_tracker in self._effect_trackers.values():
                                effect_tracker.set_countdown_rate(rate, captured_at)
        except queue.Empty:
            pass
        except Exception as error:
            signature = ("msg", type(error), str(error))
            if signature != getattr(self, "_last_overlay_error", None):
                self._last_overlay_error = signature
                if perf_mon is not None:
                    perf_mon.record_event("error", "Overlay message failed", **exception_details(*sys.exc_info()))
                report_exc = getattr(getattr(self, "root", None), "report_callback_exception", None)
                if callable(report_exc):
                    report_exc(*sys.exc_info())

        tick_ms = 80
        overlay_visible_now = False
        try:
            self._update_status()

            if getattr(self, "_cooldown_modifier_input", None) is not None:
                self.root.after(tick_ms, self._tick)
                return

            cd_anim = self._cd_anim_sig()
            cooldown_active = self.status in ("running", "warning") and bool(cd_anim)
            deferred_gc = getattr(self, "_deferred_gc", None)
            if deferred_gc is not None and not cooldown_active:
                self._deferred_gc = None
                self._run_main_thread_gc(cuda_empty_cache=deferred_gc[0], trim=deferred_gc[1])
            else:
                collect_ui_cycles(young_only=cooldown_active)
            effect_views = self._effect_views()
            poe_in_fg = is_poe2_in_foreground()
            app_focused = False if poe_in_fg else self._shortcuts_focused()
            preview_visible = self.preview.winfo_viewable()
            cfg = self.settings["skills"]
            show_demo = cfg["enabled"] and (
                self.overlay_test_mode or (preview_visible and self.preview_mode.get() == "Sample")
            ) and self._sample_glow_slot() is not None
            glow_tick_ms = round(CD_GLOW_FRAME_SECONDS * 1000)
            effect_glow_tick_ms = round(1000 / EFFECT_GLOW_FPS)
            now_tick = time.monotonic()
            if self._live_sound_alerts("buffs_expiring"):
                buff_rules = self._effect_rules_map("buffs")
                exp_thresholds = {
                    name: r["expire_seconds"] for name, r in buff_rules.items() if r.get("expire_seconds")
                }
                expiring = self._sound_alert_state.expiring_effects(
                    "buffs", self._effect_trackers["buffs"].current(now_tick), thresholds=exp_thresholds,
                )
                self._emit_sound_alerts("buffs_expiring", expiring)
            if self._live_sound_alerts("buffs_missing"):
                watched = tuple(self.settings["sound_alerts"].get("buffs_missing", ()))
                in_combat = (self._in_safe_area is not True and not self._skill_bar_gray)
                missing = self._sound_alert_state.missing_effects(
                    "buffs", self._effect_trackers["buffs"].current(now_tick), watched, active_area=in_combat,
                )
                self._emit_sound_alerts("buffs_missing", missing)
            phase = effect_glow_frame(now_tick)
            if not preview_visible:
                preview_glow = False
            elif poe_in_fg and self.status in ("running", "warning") and not self.overlay_test_mode:
                # Throttle the background/side-monitor settings preview while PoE 2 has focus so 100 Hz ticks stay light.
                if now_tick - getattr(self, "_last_preview_refresh", 0.0) >= 0.25:
                    self._last_preview_refresh = now_tick
                    self._last_preview_glow = bool(self._refresh_preview(effect_views, phase))
                preview_glow = False
            elif not poe_in_fg and not app_focused and not self.overlay_test_mode:
                # Neither PoE 2 nor VaalAuras is focused: keep any visible background preview light at 2 Hz.
                if now_tick - getattr(self, "_last_preview_refresh", 0.0) >= 0.50:
                    self._last_preview_refresh = now_tick
                    self._last_preview_glow = bool(self._refresh_preview(effect_views, phase))
                preview_glow = False
            else:
                self._last_preview_refresh = now_tick
                preview_glow = bool(self._refresh_preview(effect_views, phase))
                self._last_preview_glow = preview_glow
            overlay_glow = False

            overlay_render_pending = False
            last_overlay = getattr(self, "_last_logged_overlay", None)
            if self.overlay is not None or last_overlay is not None or incidents is not None:
                override = self._overlay_visibility_override
                requested = self._automatic_overlay_visibility() if override is None else override
                player_dead = self._update_player_dead_state(now_tick)
                death_recap_open = self._death_recap_open()
                live_gameplay = (
                    poe_in_fg and not self._game_screen_open and not player_dead and not death_recap_open
                    and self.status in ("running", "warning")
                )
                if self.overlay is None:
                    reason = "no_overlay"
                elif self.layout_editor is not None:
                    reason = "layout_editor"
                elif death_recap_open:
                    reason = "death_recap_open"
                elif not requested:
                    reason = "manual_override" if override is False else "hideout_or_gray_skill_bar"
                elif self.overlay_test_mode or live_gameplay:
                    reason = "test_mode" if self.overlay_test_mode else "live_gameplay"
                elif not poe_in_fg:
                    reason = "game_unfocused"
                elif player_dead:
                    reason = "player_dead"
                elif self._game_screen_open:
                    reason = "gameplay_hud_blocked"
                else:
                    reason = "tracking_not_ready"
                overlay_state = (reason, self.status)
                if perf_mon is not None and overlay_state != last_overlay:
                    self._last_logged_overlay = overlay_state
                    perf_mon.record_event("overlay", reason, status=self.status, foreground=poe_in_fg,
                                          safe_area=self._in_safe_area, gray_skill_bar=self._skill_bar_gray,
                                          visibility_override=override)
            self._sync_hideout_button(self._hideout_button_wanted(poe_in_fg))
            if self.overlay is not None and self.layout_editor is None:
                if death_recap_open or not requested or not (self.overlay_test_mode or live_gameplay):
                    self._hide_overlay()
                    if incidents is not None:
                        incidents.observe_overlay(0, ())
                    hidden_delay = 80 if (self._game_screen_open or player_dead or death_recap_open) else 250
                    if not poe_in_fg and self.status in ("running", "warning"):
                        hidden_delay = 80
                    if show_demo and (app_focused or self.overlay_test_mode):
                        hidden_delay = min(hidden_delay, glow_tick_ms)
                    if preview_glow:
                        hidden_delay = min(hidden_delay, effect_glow_tick_ms)
                    if perf_mon is not None and perf_mon.enabled:
                        perf_mon.record_ui_work((time.perf_counter() - tick_t0) * 1000.0)
                    self._update_perf_display(overlay_visible=False)
                    self.root.after(hidden_delay, self._tick)
                    return

                overlay_visible_now = True
                overlay_effects = self._effect_views(sample=True) if self.overlay_test_mode else effect_views
                globe_members = resource_globe_members(self.settings)
                resource_values = self._values() if globe_members and not self.overlay_test_mode else None
                hidden_bars = self._overlay_hidden_bars(resource_values)
                hidden_skills = self._overlay_hidden_skills()
                globe_values = (tuple(resource_values[name] for globe in globe_members.values() for name in globe.values())
                                if resource_values else ())
                stack_counts = (() if self.overlay_test_mode or not active_stack_bars(self.settings)
                                else tuple(sorted(self._live_stack_bar_counts().items())))
                cur_overlay_ver = (
                    self._stats_version, self._skills_version, hidden_bars, hidden_skills, globe_values,
                    self._ui_dirty_counter, self.overlay_test_mode, cd_anim, overlay_effects,
                    stack_counts, self._charm_views, self._flask_views,
                    self._boss_cull_view, self._boss_debuff_views,
                    self._sample_glow_frame(time.monotonic()) if self.overlay_test_mode and show_demo else 0,
                )
                overlay_redrawn = False
                if cur_overlay_ver != self._last_overlay_ver:
                    monitor = self._current_monitor()
                    if monitor:
                        try:
                            self._render_overlay_inplace(monitor, overlay_effects, hidden_bars,
                                                         resource_values=resource_values,
                                                         hidden_skills=hidden_skills)
                        except (tk.TclError, IndexError):
                            self._overlay_cache["ui_key"] = None
                            self._overlay_cache["layout_sig"] = None
                            raise
                        self._last_overlay_ver = cur_overlay_ver
                        overlay_redrawn = True
                        if perf_mon is not None:
                            slots = tuple(self._overlay_cache.get("skills", ()))
                            shown_bars = tuple(self._overlay_cache.get("bars", ()))
                            layout_state = (slots, shown_bars, hidden_bars)
                            if layout_state != getattr(self, "_last_logged_overlay_layout", None):
                                self._last_logged_overlay_layout = layout_state
                                perf_mon.record_event("overlay_layout", "Rendered overlay layout",
                                                      skill_slots=slots, bars=shown_bars, hidden_bars=hidden_bars)
                    else:
                        overlay_render_pending = True
                fade_factor, fade_animating = self._combat_fade_factor(now_tick, cd_anim, resource_values)
                self._apply_overlay_fade(fade_factor)
                self._show_overlay()
                if overlay_redrawn or phase != getattr(self, "_last_overlay_glow_phase", None):
                    self._last_overlay_glow_phase = phase
                    effect_glow = self._render_effect_glows(phase)
                    resource_animated = self._render_resource_bar_effects(phase)
                    self._last_overlay_glow_active = effect_glow or resource_animated
                overlay_glow = bool(getattr(self, "_last_overlay_glow_active", False)) or fade_animating
            if incidents is not None:
                if (live_gameplay and requested and self.layout_editor is None
                        and not self.overlay_test_mode and not self._calibration_only):
                    self._check_overlay_incidents(incidents, cd_anim, overlay_render_pending)
                else:
                    incidents.observe_overlay(0, ())
            if self.status == "running" and poe_in_fg:
                tick_ms = max(10, min(120, int(round(float(self.settings.get("poll_delay", DEFAULT_POLL_DELAY)) * 1000))))
                if cd_anim or any(view.swipe for _, view in effect_views):
                    tick_ms = min(tick_ms, 50)
            if show_demo or any(view[-1] for view in cd_anim):
                tick_ms = min(tick_ms, glow_tick_ms)
            if preview_glow or overlay_glow:
                tick_ms = min(tick_ms, effect_glow_tick_ms)
        except Exception as error:
            if incidents is not None and self.status in ("running", "warning"):
                incidents.record("overlay_ui_failed", exception=type(error).__name__)
            signature = (type(error), str(error))
            if signature != getattr(self, "_last_overlay_error", None):
                self._last_overlay_error = signature
                if perf_mon is not None:
                    perf_mon.record_event("error", "Overlay UI tick failed", **exception_details(*sys.exc_info()))
                if not isinstance(error, (tk.TclError, IndexError)):
                    report_exc = getattr(getattr(self, "root", None), "report_callback_exception", None)
                    if callable(report_exc):
                        report_exc(*sys.exc_info())

        # Record real UI/overlay work BEFORE updating the performance graph so graph cost is excluded.
        if perf_mon is not None and perf_mon.enabled:
            perf_mon.record_ui_work((time.perf_counter() - tick_t0) * 1000.0)
        self._update_perf_display(overlay_visible=overlay_visible_now)
        try:
            self.root.after(tick_ms, self._tick)
        except tk.TclError:
            pass

    def _close_hotkeys(self, event):
        if event.widget is self.root:
            self._stop_hotkeys()

    def _close(self):
        def _safe(fn):
            try:
                fn()
            except Exception:
                pass

        try:
            _safe(self._sound_player.stop)
            _safe(self._stop_hotkeys)
            _safe(self._stop_tray)
            _safe(self._release_single_instance)
            _safe(self._dismiss_hotkey_notice)
            if self.stop_event:
                _safe(self.stop_event.set)
            if self.worker is not None and self.worker.is_alive():
                _safe(lambda: self.worker.join(timeout=4.0))
            self.worker = None
            if self.save_job:
                _safe(lambda: self.root.after_cancel(self.save_job))
            for job_field in ("_update_check_job", "_update_countdown_job", "_poe2_launch_job"):
                if (job := getattr(self, job_field, None)) is not None:
                    _safe(lambda j=job: self.root.after_cancel(j))
                    setattr(self, job_field, None)
            _safe(self._save_settings)
            if getattr(self, "_death_recap_window", None) is not None:
                _safe(self._death_recap_window.close)
                self._death_recap_window = None
            _safe(self._destroy_overlay)
            if getattr(self, "_perf_overlay", None) is not None:
                _safe(self._perf_overlay.destroy)
                self._perf_overlay = None
            if getattr(self, "perf_monitor", None) is not None:
                _safe(self.perf_monitor.close)
            _safe(lambda: clear_window_taskbar_identity(self.root))
        finally:
            self.root.destroy()
