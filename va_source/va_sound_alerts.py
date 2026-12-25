"""Settings, gameplay transitions, and playback for sound alerts."""

import io
import math
import os
from collections import OrderedDict
from pathlib import Path

from va_assets import asset_uri, is_asset_uri, list_packed_dir, read_asset_bytes
from va_debuff_rules import effect_matches_threshold
from va_skills import _GLORY_SKILLS


SOUND_EVENTS = {
    "Skill cooldown ready": "skills",
    "Full Glory": "glory",
    "Buff gained": "buffs",
    "Buff expiring soon": "buffs_expiring",
    "Buff lost": "buffs_lost",
    "Buff missing": "buffs_missing",
    "Debuff gained": "debuffs",
    "Flask full": "flasks",
    "Flask low / empty": "flasks_low",
    "Charm empty": "charms_empty",
    "Low life": "life",
    "Low mana": "mana",
    "Low Energy Shield": "shield",
    "Low Ward": "ward",
    "Full Rage": "rage",
    "Full Darkness": "darkness",
    "Full Valour": "valour",
    "Boss in Culling Strike range": "boss_cull",
    "Boss debuff dropped": "boss_debuffs_lost",
    "Boss debuff applied": "boss_debuffs_gained",
}
RESOURCE_SOUND_STATS = ("life", "mana", "shield", "ward", "rage", "darkness", "valour")
BUFF_SOUND_GROUPS = ("buffs", "buffs_expiring", "buffs_lost", "buffs_missing")
BOSS_DEBUFF_SOUND_GROUPS = ("boss_debuffs_lost", "boss_debuffs_gained")
BOSS_ANY_DEBUFF_TARGET = "any"
FLASK_TARGETS = {"Life Flask": "life", "Mana Flask": "mana"}
CHARM_ANY_TARGET = "any"
DEFAULT_ALERT_VOLUME = 100
DEFAULT_EXPIRING_ALERT_SECONDS = 3.0
MAX_ALERT_COOLDOWN = 300.0


def cooldown_swipe_finished(watching, slot_id, state, now, *, native_active, dynamic):
    if state is not None and state.swipe_step_at(now):
        if native_active:
            watching.add(slot_id)
    elif slot_id in watching and (not dynamic or not native_active):
        # A dynamic swipe can disappear temporarily while the game is hard to read.
        watching.remove(slot_id)
        return True
    return False


def normalize_sound_alerts(value):
    alerts = {}
    if not isinstance(value, dict):
        return alerts
    for group in SOUND_EVENTS.values():
        targets = value.get(group)
        if not isinstance(targets, dict):
            continue
        for target, sound in targets.items():
            if not isinstance(target, str) or not target or not isinstance(sound, dict):
                continue
            if group in ("flasks", "flasks_low") and target not in FLASK_TARGETS.values():
                continue
            if group in RESOURCE_SOUND_STATS and target != group:
                continue
            if group == "boss_cull" and target != "boss_cull":
                continue
            if group == "glory" and target not in _GLORY_SKILLS:
                continue
            sources = sound.keys() - {"volume", "cooldown"}
            if len(sources) != 1:
                continue
            source, = sources
            name = sound[source]
            if source not in ("preset", "file") or not isinstance(name, str) or "\0" in name:
                continue
            path = Path(name)
            if path.suffix.lower() == ".ogg" and (path.name == name if source == "preset" else path.is_absolute()):
                # Older settings treated Glory readiness as a skill cooldown.
                event = "glory" if group == "skills" and target in _GLORY_SKILLS else group
                reference = {source: name}
                if "volume" in sound:
                    volume = sound["volume"]
                    if type(volume) is int or (type(volume) is float and math.isfinite(volume)):
                        reference["volume"] = round(max(0, min(DEFAULT_ALERT_VOLUME, volume)))
                if "cooldown" in sound:
                    cd = sound["cooldown"]
                    if (type(cd) is int or (type(cd) is float and math.isfinite(cd))) and cd > 0:
                        reference["cooldown"] = round(min(MAX_ALERT_COOLDOWN, float(cd)), 1)
                alerts.setdefault(event, {})[target] = reference
    return alerts


def sound_presets(*asset_dirs):
    presets = {}
    for name in sorted(list_packed_dir("va_assets/va_sounds"), key=str.casefold):
        if name.lower().endswith(".ogg"):
            presets[name] = asset_uri(f"va_assets/va_sounds/{name}")
    for root in dict.fromkeys(asset_dirs):
        directory = Path(root) / "va_assets/va_sounds"
        try:
            for path in sorted(directory.iterdir(), key=lambda file: file.name.casefold()):
                if path.suffix.lower() == ".ogg" and path.is_file():
                    presets[path.name] = path
        except OSError:
            continue
    return presets


class SoundAlertState:
    """Build a silent baseline on the first reading after capture resumes."""

    def __init__(self):
        self._previous = {}
        self._last_played = {}

    def reset(self, group=None):
        if group is None:
            self._previous.clear()
        else:
            self._previous.pop(group, None)
            if group == "buffs":
                for sub in ("buffs_expiring", "buffs_lost", "buffs_missing"):
                    self._previous.pop(sub, None)

    def can_play(self, group, key, cooldown, now) -> bool:
        """Per-alert anti-spam debounce check; records timestamp when allowed."""
        if not cooldown or cooldown <= 0:
            self._last_played[(group, key)] = now
            return True
        prev = self._last_played.get((group, key))
        if prev is not None and (now - prev) < cooldown:
            return False
        self._last_played[(group, key)] = now
        return True

    def gained_effects(self, group, effects, *, rules=None):
        """Return effects newly active (or newly crossing a configured stack/percent threshold)."""
        if rules:
            current = {
                effect.name for effect in effects
                if effect_matches_threshold(effect, rules.get(effect.name))
            }
        else:
            current = {effect.name for effect in effects}
        previous = self._previous.get(group, current)
        self._previous[group] = current
        return sorted(current - previous)

    def lost_effects(self, group, effects):
        """Return effects that were active on the previous read and have now disappeared."""
        key = f"{group}_lost"
        current = {effect.name for effect in effects}
        previous = self._previous.get(key, current)
        self._previous[key] = current
        return sorted(previous - current)

    def expiring_effects(self, group, effects, *, thresholds=None, default_seconds=DEFAULT_EXPIRING_ALERT_SECONDS):
        """Return timed effects that just crossed into <= expire_seconds remaining."""
        key = f"{group}_expiring"
        expiring = set()
        for effect in effects:
            rem = getattr(effect, "remaining_seconds", None)
            if rem is None:
                continue
            limit = (thresholds or {}).get(effect.name, default_seconds)
            if limit and 0 < rem <= limit:
                expiring.add(effect.name)
        previous = self._previous.get(key, expiring)
        self._previous[key] = expiring
        return sorted(expiring - previous)

    def missing_effects(self, group, effects, watched_names, *, active_area=True):
        """Return watched buffs currently absent in a combat area (triggers once per absence)."""
        key = f"{group}_missing"
        if not active_area or not watched_names:
            self._previous.pop(key, None)
            return []
        present = {effect.name for effect in effects}
        missing = {name for name in watched_names if name not in present}
        previous = self._previous.get(key, set())
        self._previous[key] = missing
        return sorted(missing - previous)

    def full_flasks(self, views):
        current = dict(zip(FLASK_TARGETS.values(), views))
        previous = self._previous.get("flasks", {})
        self._previous["flasks"] = current
        return [target for target, view in current.items() if view and view.fill >= 1.0
                and (old := previous.get(target)) and old.name == view.name and old.fill < 1.0]

    def low_flasks(self, views, threshold=0.25):
        current = dict(zip(FLASK_TARGETS.values(), views))
        previous = self._previous.get("flasks_low")
        self._previous["flasks_low"] = (threshold, current)
        if previous is None or previous[0] != threshold:
            return []
        old_views = previous[1]
        return [
            target for target, view in current.items()
            if view and view.fill <= threshold
            and (old := old_views.get(target)) and old.name == view.name and old.fill > threshold
        ]

    def empty_charms(self, views, *, resolve_name=None):
        """Return charm alert targets ('any' + matched name) when charges drop from >0 to 0."""
        current = tuple(
            (view.artwork, view.charges[0]) if (view is not None and view.charges is not None) else None
            for view in (views or ())
        )
        previous = self._previous.get("charms_empty")
        self._previous["charms_empty"] = current
        if previous is None:
            return []
        fired = set()
        for prev_slot, cur_slot in zip(previous, current):
            if prev_slot is None or cur_slot is None:
                continue
            prev_art, prev_ch = prev_slot
            cur_art, cur_ch = cur_slot
            if prev_art == cur_art and prev_ch > 0 and cur_ch == 0:
                fired.add(CHARM_ANY_TARGET)
                if callable(resolve_name):
                    name = resolve_name(cur_art)
                    if name:
                        fired.add(name)
        return sorted(fired)

    def resource_alert(self, name, reading, threshold=None):
        current, maximum = reading
        if current is None or maximum is None or maximum <= 0:
            self.reset(name)
            return False
        active = current >= maximum if threshold is None else current / maximum <= threshold
        previous = self._previous.get(name)
        self._previous[name] = (threshold, active)
        return active and previous == (threshold, False)


class SoundPlayer:
    def __init__(self):
        self._mixer = None
        self._clips = OrderedDict()

    def load(self, path):
        try:
            if self._mixer is None:
                os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
                from pygame import mixer

                mixer.init()
                self._mixer = mixer
        except ImportError as error:
            raise RuntimeError("Install sound playback with python -m pip install pygame.") from error
        except (OSError, RuntimeError) as error:
            raise RuntimeError(f"Could not open the audio device. {error}") from error

        display_name = os.path.basename(str(path))
        try:
            if is_asset_uri(path):
                raw = read_asset_bytes(path)
                key = (path, len(raw))
                clip = self._clips.get(key)
                if clip is None:
                    if raw[:4] != b"OggS":
                        raise ValueError("The file is not Ogg audio.")
                    clip = self._mixer.Sound(file=io.BytesIO(raw))
                    self._clips[key] = clip
                    if len(self._clips) > 32:
                        self._clips.popitem(last=False)
                self._clips.move_to_end(key)
                return clip

            path = Path(path)
            modified = path.stat().st_mtime_ns
            key = (path, modified)
            clip = self._clips.get(key)
            if clip is None:
                with path.open("rb") as file:
                    if file.read(4) != b"OggS":
                        raise ValueError("The file is not Ogg audio.")
                clip = self._mixer.Sound(file=str(path))
                self._clips[key] = clip
                if len(self._clips) > 32:
                    self._clips.popitem(last=False)
            self._clips.move_to_end(key)
            return clip
        except (OSError, RuntimeError, ValueError) as error:
            raise RuntimeError(f"Could not load {display_name}. {error}") from error

    def play(self, path, *, volume=DEFAULT_ALERT_VOLUME):
        if volume == 0:
            return
        clip = self.load(path)
        channel = self._mixer.find_channel(force=True)
        channel.set_volume(volume / DEFAULT_ALERT_VOLUME)
        channel.play(clip)

    def stop(self):
        if self._mixer is not None:
            self._mixer.stop()
