"""Declarative Path of Exile 2 skill behavior profiles for VaalAuras."""

from functools import lru_cache
from typing import NamedTuple


COUNTER_POSITIONS = ("Top-Left", "Center", "Top-Right", "Bottom-Left", "Bottom-Right", "Hidden")
SLOT_COUNTER_POSITIONS = ("Default", *COUNTER_POSITIONS)


@lru_cache(maxsize=512)
def normalize_skill_key(name: str) -> str:
    key = " ".join(str(name or "").replace("_", " ").split()).casefold()
    if key == "spirit of ngamahu":
        return "spirits of ngamahu"
    return "kelari's judgment" if key == "kelari's judgement" else key


class SkillStage(NamedTuple):
    id: str
    label: str
    icon_key: str
    default_cd: float = 0.0
    pauses_prev_cd: bool = False
    resets_prev_cd: bool = False


class SkillProfile(NamedTuple):
    group: str = "no_cd"
    has_native_cd: bool = False
    default_cd: float = 0.0
    dynamic_cd: bool = False
    max_uses: int = 1
    is_ammo: bool = False
    is_glory: bool = False
    is_fuel: bool = False
    is_warcry: bool = False
    cd_bypass: bool = False
    cd_paused_active: bool = False
    cd_reset_skip: bool = False
    stages: tuple[SkillStage, ...] = ()
    mirrors_ammo_icons: bool = False


NO_CD_PROFILE = SkillProfile()


# Built-in requirements from the game's skill descriptions (PoE2DB Glory).
GLORY_SKILLS = frozenset({
    "ancestral cry", "apocalypse", "archon of chayula", "defiance banner",
    "dread banner", "eclipse", "hammer of the gods", "liberator's chariot",
    "nightmare", "rain of steel", "sandblast", "shock and awe", "skyfall",
    "spear of solaris", "starborn onslaught", "walking calamity", "war banner",
})

AMMO_SKILLS = frozenset({
    "armour piercing rounds", "crossbow shot", "explosive shot",
    "fragmentation rounds", "galvanic rounds", "glacial bolt",
    "hailstorm rounds", "high velocity rounds", "ice shards",
    "incendiary shot", "permafrost bolts", "plasma blast",
    "rapid shot", "requiem", "shockburst shards",
    "siege cascade", "stormblast bolts",
})

FUEL_SKILLS = frozenset({
    "incinerate",
})

AMMO_MIRROR_ICONS = tuple(sorted(AMMO_SKILLS))

_WARCRY_BYPASS_SKILLS = frozenset({
    "arctic howl", "ferocious roar", "fortifying cry",
    "infernal cry", "intimidate", "seismic cry",
})

_WARCRY_OTHER_SKILLS = frozenset({
    "ancestral cry", "lunar blessing", "skeletal brute", "whispers of the damned",
})

_DYNAMIC_CD_SKILLS = frozenset({
    "barrage", "mortar cannon", "triskelion cascade", "unleash",
})

_CD_PAUSED_SKILLS = frozenset({
    "contingency plan", "convalescence", "demon form",
    "forge hammer", "mana tempest", "refutation",
})

_CD_RESET_SKILLS = frozenset({
    "bloodstalker", "forge hammer", "shroud", "soaring midnight", "time snap",
})

# Stage-2 / alternate-stage icon keys mapped back to their parent skill key.
STAGE_ICON_TO_PARENT = {
    "forge hammer recall": "forge hammer",
    "embrace the fall": "soaring midnight",
    "plague bearer unleashing": "plague bearer",
}

_MULTI_STAGE_SPECS: dict[str, tuple[SkillStage, ...]] = {
    "forge hammer": (
        SkillStage("throw", "Throw", "forge hammer", default_cd=8.0),
        SkillStage("recall", "Recall", "forge hammer recall", default_cd=0.0,
                   pauses_prev_cd=True, resets_prev_cd=True),
    ),
    "soaring midnight": (
        SkillStage("throw", "Throw", "soaring midnight", default_cd=4.0),
        SkillStage("embrace", "Embrace", "embrace the fall", default_cd=0.0,
                   resets_prev_cd=True),
    ),
    "plague bearer": (
        SkillStage("incubating", "Incubating", "plague bearer", default_cd=0.0),
        SkillStage("unleashing", "Unleashing", "plague bearer unleashing", default_cd=0.0),
    ),
}

# Verified base cooldowns (seconds) from PoE2DB for active castable cooldown skills.
# Level-scaled cooldowns store their gem-level-1/representative value (user can adjust or enable Dynamic CD).
_SINGLE_CD_SKILLS: dict[str, float] = {
    "animus exchange": 4.0,
    "animus splinters": 8.0,
    "arctic howl": 8.0,
    "assassin's mark": 1.0,
    "barrage": 2.0,
    "batwing brume": 4.0,
    "black powder blitz": 4.5,
    "blade conduit": 6.0,
    "blazing glare": 1.0,
    "blazing vortex": 8.0,
    "blessing of lunaris": 20.0,
    "blink": 4.1,
    "blood rage": 9.3,
    "bloodhound's mark": 0.5,
    "bloodstalker": 9.0,
    "cluster grenade": 10.0,
    "cluster trap": 8.0,
    "conduit": 1.0,
    "contingency plan": 50.0,
    "convalescence": 30.0,
    "cross slash": 2.0,
    "dancing mirages": 7.0,
    "demon form": 15.0,
    "disengage": 1.5,
    "dreamer's path": 1.0,
    "echoing strikes": 11.2,
    "elemental storm": 3.0,
    "emergency reload": 45.0,
    "eternal march": 4.0,
    "ferocious roar": 8.0,
    "flame breath": 6.0,
    "flash grenade": 5.0,
    "forge hammer": 8.0,
    "fortifying cry": 8.0,
    "freezing mark": 0.5,
    "frost bomb": 6.0,
    "frost wall": 3.0,
    "grim feast": 1.0,
    "guillotine": 10.0,
    "ice-tipped arrows": 12.0,
    "inevitable agony": 2.0,
    "infernal cry": 8.0,
    "intimidate": 8.0,
    "kelari's judgment": 12.0,
    "lunar blessing": 22.0,
    "mana tempest": 1.0,
    "meditate": 7.0,
    "mist raven": 12.0,
    "molten forge": 6.0,
    "moment of vulnerability": 1.0,
    "mortar cannon": 1.0,
    "navira's fracturing": 5.0,
    "navira's oasis": 8.0,
    "navira's well": 12.0,
    "null trap": 5.0,
    "perfect draw": 8.0,
    "pinnacle of power": 4.0,
    "pounce": 6.0,
    "powered by verisium": 7.0,
    "rain of blades": 10.0,
    "refutation": 11.9,
    "release toxins": 4.0,
    "rending dash": 5.0,
    "righteous descent": 10.0,
    "rite of restoration": 10.0,
    "runic tempering": 5.0,
    "ruzhan's fury": 7.0,
    "ruzhan's gambit": 8.0,
    "ruzhan's reckoning": 12.0,
    "seismic cry": 8.0,
    "shadowstep": 6.0,
    "shroud": 9.0,
    "siege of sands": 5.0,
    "sigil of power": 10.0,
    "skeletal arsonist": 3.0,
    "skeletal brute": 4.0,
    "skeletal frost mage": 8.0,
    "skeletal reaver": 4.0,
    "skeletal sniper": 4.0,
    "skeletal storm mage": 5.0,
    "sniper's mark": 6.0,
    "soaring midnight": 4.0,
    "spiralling conspiracy": 10.0,
    "stormhunt": 8.0,
    "tear through reality": 4.0,
    "temper weapon": 1.0,
    "tempest bell": 0.5,
    "temporal rift": 7.0,
    "time freeze": 65.0,
    "time snap": 40.0,
    "toxic domain": 11.0,
    "triskelion cascade": 1.0,
    "unbound avatar": 12.0,
    "unleash": 1.0,
    "valako's charge": 1.0,
    "voltaic mark": 0.5,
    "whispers of the damned": 6.0,
}

# Active multi-use cooldown skills: key -> (per_charge_cd, default_max_uses).
_MULTI_USE_CD_SKILLS: dict[str, tuple[float, int]] = {
    "bunkerbuster": (4.0, 3),
    "concussive trap": (6.0, 3),
    "electrocution trap": (5.0, 2),
    "explosive grenade": (5.0, 3),
    "fire trap": (6.0, 2),
    "freezing trap": (6.0, 2),
    "gas grenade": (3.0, 3),
    "kelari's deception": (5.0, 3),
    "oil grenade": (4.0, 3),
    "poison trap": (3.0, 3),
    "sand blink": (4.5, 3),
    "shrapnel trap": (3.0, 4),
    "voltaic grenade": (4.0, 3),
}

_DODGE_SKILLS = frozenset({"blink", "black powder blitz", "sand blink", "shadowstep"})

_GAUGE_SKILLS = frozenset({
    "freezing salvo", "incinerate", "mantra of destruction", "tempest bell", "unbound avatar",
})

_INVOCATION_SKILLS = frozenset({
    "barrier invocation", "elemental invocation", "feral invocation",
    "reaper's invocation", "spellslinger",
})

_AUTO_META_SKILLS = frozenset({
    "cast on block", "cast on charm use", "cast on critical", "cast on dodge",
    "cast on elemental ailment", "cast on minion death", "fire spell on hit",
    "thundergod's wrath",
})

_STORED_POOL_SKILLS = frozenset({
    "blood reservoir", "grim feast", "iron ward", "plague bearer",
    "savage fury", "serpent bearer", "stone ward",
})

_MINION_COMMAND_SKILLS = frozenset({
    "azmerian wolf", "beetle swarm", "kelari's deception", "kelari's judgment",
    "kelari's malediction", "kelari, the tainted sands", "mist raven",
    "navira's fracturing", "navira's oasis", "navira's well",
    "navira, the last mirage", "ruzhan's fury", "ruzhan's gambit",
    "ruzhan's reckoning", "ruzhan, the blazing sword", "skeletal arsonist",
    "skeletal brute", "skeletal frost mage", "skeletal reaver",
    "skeletal sniper", "skeletal storm mage", "spiralling conspiracy",
    "summon infernal hound", "supporting fire",
})


def _build_profiles() -> dict[str, SkillProfile]:
    profiles: dict[str, SkillProfile] = {}
    all_keys = (
        GLORY_SKILLS | AMMO_SKILLS | _MULTI_STAGE_SPECS.keys()
        | _SINGLE_CD_SKILLS.keys() | _MULTI_USE_CD_SKILLS.keys()
        | _DODGE_SKILLS | _GAUGE_SKILLS | _INVOCATION_SKILLS
        | _AUTO_META_SKILLS | _STORED_POOL_SKILLS | _MINION_COMMAND_SKILLS
    )
    for key in all_keys:
        is_glory = key in GLORY_SKILLS
        is_ammo = key in AMMO_SKILLS
        stages = _MULTI_STAGE_SPECS.get(key, ())
        is_warcry = key in _WARCRY_BYPASS_SKILLS or key in _WARCRY_OTHER_SKILLS
        cd_bypass = key in _WARCRY_BYPASS_SKILLS
        cd_paused = key in _CD_PAUSED_SKILLS
        cd_reset = key in _CD_RESET_SKILLS
        dyn_cd = key in _DYNAMIC_CD_SKILLS
        max_uses = 1
        default_cd = 0.0
        has_native_cd = False

        if key in _MULTI_USE_CD_SKILLS:
            default_cd, max_uses = _MULTI_USE_CD_SKILLS[key]
            has_native_cd = True
        elif key in _SINGLE_CD_SKILLS:
            default_cd = _SINGLE_CD_SKILLS[key]
            has_native_cd = True

        if is_glory:
            group = "glory"
            has_native_cd = False
            default_cd = 0.0
        elif stages:
            group = "multi_stage"
        elif is_ammo:
            group = "ammo"
        elif key in _DODGE_SKILLS:
            group = "dodge"
        elif key in _MINION_COMMAND_SKILLS:
            group = "minion_command"
        elif key in _GAUGE_SKILLS:
            group = "gauge"
        elif key in _INVOCATION_SKILLS:
            group = "invocation"
        elif key in _AUTO_META_SKILLS:
            group = "meta"
        elif key in _STORED_POOL_SKILLS:
            group = "stored_pool"
        elif max_uses > 1:
            group = "multi_use"
        elif has_native_cd:
            group = "cooldown"
        else:
            group = "no_cd"

        profiles[key] = SkillProfile(
            group=group,
            has_native_cd=has_native_cd,
            default_cd=default_cd,
            dynamic_cd=dyn_cd,
            max_uses=max_uses,
            is_ammo=is_ammo,
            is_glory=is_glory,
            is_fuel=(key in FUEL_SKILLS),
            is_warcry=is_warcry,
            cd_bypass=cd_bypass,
            cd_paused_active=cd_paused,
            cd_reset_skip=cd_reset,
            stages=stages,
            mirrors_ammo_icons=(key == "crossbow shot"),
        )
    return profiles


SKILL_PROFILES: dict[str, SkillProfile] = _build_profiles()


def skill_profile(name: str) -> SkillProfile:
    """Return the behavior profile for a skill name (defaults to spammable no-CD)."""
    if not name:
        return NO_CD_PROFILE
    return SKILL_PROFILES.get(normalize_skill_key(name), NO_CD_PROFILE)


def is_native_glory_skill(name: str) -> bool:
    return normalize_skill_key(name) in GLORY_SKILLS


def is_fuel_skill(name: str) -> bool:
    return normalize_skill_key(name) in FUEL_SKILLS


def slot_tracks_fuel(slot: dict) -> bool:
    """Return whether a skill slot tracks a PoE2 Fuel border/bar gauge."""
    return is_fuel_skill(slot.get("name", "")) and not slot_tracks_glory(slot)


def slot_tracks_glory(slot: dict) -> bool:
    """Return whether a skill slot should use Glory tracking (native or user checkbox)."""
    explicit = slot.get("glory")
    if isinstance(explicit, bool):
        return explicit
    return is_native_glory_skill(slot.get("name", ""))


def slot_stage_cooldowns(slot: dict) -> dict[str, float]:
    """Return resolved {stage_id: cooldown_seconds} for a multi-stage skill slot."""
    profile = skill_profile(slot.get("name", ""))
    if not profile.stages:
        return {}
    saved = slot.get("stage_cooldowns")
    saved = saved if isinstance(saved, dict) else {}
    resolved = {}
    for index, stage in enumerate(profile.stages):
        raw = saved.get(stage.id)
        if raw is None and index == 0 and float(slot.get("cooldown", 0.0) or 0.0) > 0:
            raw = slot["cooldown"]
        if raw is None:
            resolved[stage.id] = stage.default_cd
        else:
            try:
                val = float(raw)
                resolved[stage.id] = max(0.0, val) if val == val else stage.default_cd
            except (TypeError, ValueError):
                resolved[stage.id] = stage.default_cd
    return resolved


def slot_effective_cooldown(slot: dict, stage_id: str | None = None) -> float:
    """Return the cooldown duration for a slot (or a specific active stage)."""
    if stage_id:
        stage_cds = slot_stage_cooldowns(slot)
        if stage_id in stage_cds:
            return stage_cds[stage_id]
    try:
        return max(0.0, float(slot.get("cooldown", 0.0) or 0.0))
    except (TypeError, ValueError):
        return 0.0


def slot_has_any_cooldown(slot: dict) -> bool:
    """Return True if this slot has a configured cooldown, dynamic CD, or stage CD."""
    if slot.get("dynamic_cd", False):
        return True
    if slot_effective_cooldown(slot) > 0:
        return True
    stage_cds = slot.get("stage_cooldowns")
    if isinstance(stage_cds, dict):
        for val in stage_cds.values():
            try:
                if float(val) > 0:
                    return True
            except (TypeError, ValueError):
                pass
    return False


def slot_shows_cd_controls(slot: dict) -> bool:
    """Return True if the slot's CD input box should be visible in the Skills tab."""
    if slot_tracks_glory(slot):
        return False
    profile = skill_profile(slot.get("name", ""))
    if profile.has_native_cd or len(profile.stages) >= 2:
        return True
    return slot_has_any_cooldown(slot)


def slot_counter_position(slot: dict, skills_cfg: dict | None = None) -> str:
    """Resolve counter anchor position ('Top-Left', 'Center', etc.) for a skill slot."""
    override = slot.get("counter_pos")
    if override in COUNTER_POSITIONS:
        return override
    if isinstance(skills_cfg, dict):
        global_pos = skills_cfg.get("counter_position", "Top-Left")
        if global_pos in COUNTER_POSITIONS:
            return global_pos
    return "Top-Left"


def apply_skill_profile_defaults(slot: dict, name: str) -> None:
    """Apply native PoE2 behavior defaults when a skill is assigned to a slot."""
    profile = skill_profile(name)
    # Reset explicit Glory override so native Glory skills auto-enable and others default off.
    slot.pop("glory", None)
    if profile.is_glory:
        slot["cooldown"] = 0.0
        slot["dynamic_cd"] = False
        slot.pop("stage_cooldowns", None)
        return
    if profile.stages:
        slot["stage_cooldowns"] = {stage.id: stage.default_cd for stage in profile.stages}
        slot["cooldown"] = profile.stages[0].default_cd
        slot["dynamic_cd"] = profile.dynamic_cd
        return
    slot.pop("stage_cooldowns", None)
    slot["cooldown"] = profile.default_cd if profile.has_native_cd else 0.0
    slot["dynamic_cd"] = bool(profile.dynamic_cd)
