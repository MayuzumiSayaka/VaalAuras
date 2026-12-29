"""Player debuff categories and overlay placement rules."""

import re

from va_effect_glow import GLOW_STYLES, configured_glow_style


DEFAULT_EFFECT_SLOT_COUNT = 8
DEBUFF_SLOTS = tuple(str(number) for number in range(1, 25))
DEFAULT_DEBUFF_GLOW = "#ff674f"
DEFAULT_EXPIRING_GLOW = "#ffbe44"
DEFAULT_MISSING_GLOW = "#ff674f"
DAMAGE_TYPES = ("Physical", "Fire", "Cold", "Lightning", "Chaos")
THRESHOLD_OPS = ("", ">=", "<=", "=")
THRESHOLD_OP_LABELS = {"Off": "", "≥": ">=", "≤": "<=", "=": "="}
THRESHOLD_UNITS = ("auto", "stacks", "percent")
THRESHOLD_UNIT_LABELS = {"Auto": "auto", "Stacks": "stacks", "%": "percent"}
EXPIRE_SECONDS_RANGE = (0.0, 30.0)
# These buffs leave the HUD on a weapon swap while the effect is still running.
WEAPON_SET_DEFAULT_BUFFS = frozenset(("Blood Harvest",))

# Names match the bundled icon catalog. Effects can appear in several filters.
# Sources: https://poe2db.tw/us/Debuffs, https://poe2db.tw/us/Buff and the linked effect definitions.
CATEGORY_NAMES = {
    "Damaging ailments": "Bleeding|Ignited|Poisoned",
    "Non-damaging ailments": "Chilled|Frozen|Shocked",
    "Ailment buildup": "Electrified|Flammability",
    "Curses": "Conductivity|Despair|Elemental Weakness|Enfeeble|Flammability|Hypothermia|Punishment|"
              "Temporal Chains|Vulnerability",
    "Exposure": "Cold Exposure|Elemental Exposure|Fire Exposure|Lightning Exposure",
    "Damage over time": "Ancient Flame|Blackflame|Blackflame Aura|Blackflame Wall|Bleeding|Blood Fever|Blood Ritual|"
                        "Boiling Blood|Branching Affliction|Burning|Burning Arrow|Burning Aura|Burning Bond|Burning Ground|"
                        "Caustic Ground|Chaos Sandstorm|Chaotic Bond|Chilling Vision|Choking Miasma|Cold Beam|"
                        "Corrupted Blood|Corrupting Fulmination|Creeping Frost|Creeping Ice|Darkness|Deathly Chill|"
                        "Decay|Decaying Spores|Degeneration Aura|Desecrated Ground|Devouring Darkness|Divine Flare|"
                        "Doryani's Conflagration|Electrifying Bond|Electrifying Sight|Esh's Storm|Essence Drain|"
                        "Essence of Misery|Exsanguinate|Fearful|Flame Wall|Haemolytic Aura|Heretic's Ire|Holy Fire|"
                        "Ignited|Inner Choking Miasma|Kulemak's Desecration|Lightning Beam|Molten Gold|Mystic Miasma|"
                        "Plague|Poisoned|Purge the Faithful|Putrefaction|Ratnado|Ruinous Burning Bond|Ruinous Chaotic Bond|"
                        "Ruinous Chilling Bond|Ruinous Electrifying Bond|Sandstorm|Searing Heat|Soul Siphoning of Enfeebling|"
                        "Soul Siphoning of Exhaustion|Soulfire|Spore Cloud|Storm Tornado|Toxic Rain Spore Pod|Unrighteous Fire|"
                        "Vaal Soul Core|Vomitous Ooze|Vortex",
    "Slows and disables": "Arctic Vortex|Bear Trap|Binding Chains|Bound|Brutally Pinned|Charged Net|Chilled|Chilled Ground|"
                          "Chilling Aura|Chilling Vision|Cold Beam|Covered in Oil|Dazed|Debilitate|Disorientated|"
                          "Electrifying Gaze|Ensnared|Entangle Vines|Explosive Retch|Frozen|Frozen Ground|Grappled|"
                          "Grasping Chains|Grasping Ornaments|Grasping Pincers|Grasping Tentacles|Grasping Vines|Gravitation|"
                          "Gruelling Madness|Hinder|Impedance|Imprisoned|Jagged Ground|Living Blood|Maimed|Malignant Madness|"
                          "Molten Gold|Net Throw|Oiled Ground|Overencumbered|Pacified|Paralysing Touch|Petrification|Petrified|"
                          "Pinned|Precursor Slow|Quicksand|Silence|Singularity|Slow|Slow Aura|Slowed|Spider's Web|Spore Cloud|"
                          "Tarred Ground|Temporal Bubble|Temporal Chains|Thorned Vines|Toxic Rain Spore Pod|Webbed|Zarokh's Influence",
    "Ground effects": "Boiling Blood|Burning Ground|Caustic Ground|Chilled Ground|Corrupted Ground|Creeping Frost|"
                       "Desecrated Ground|Devouring Darkness|Frozen Ground|Fungal Ground|Ground Spores|Jagged Ground|"
                       "Living Blood|Molten Gold|Mud|Net Throw|Oiled Ground|Poisoned Pool|Profane Flame|Profane Ground|"
                       "Spore Cloud|Sundered Ground|Suppressive Ground|Tarred Ground|Vomitous Ooze",
    "Damage and defence": "Armour Break|Blinded|Caustic Webbing|Cauterised Flesh|Charged Tornado|Covered in Ash|Covered in Frost|"
                          "Critical Weakness|Drenched|Endless Pain|Enfeeble|Escalating Vulnerability|Essence of Anger|"
                          "Essence of Hatred|Essence of Misery|Essence of Wrath|Fully Broken Armour|Impaled|Intimidated|"
                          "Loss of Morale|Malignant Madness|Portent Vapors|Shocked|Shocking Aura|Snowstorm|Spider's Web|"
                          "Trialmaster's Weakness|Unnerve|Void Gaze|Vulnerability|Waking Nightmare|Withered",
    "Resource and recovery": "Desecrated Ground|Diluting Touch|Drought|Executioner's Presence|Flask Drain|Mana Siphoning|"
                             "Soul Drain|Soul Siphoning of Enfeebling|Soul Siphoning of Exhaustion|Tainted Flesh|Tainted Soul|"
                             "Verdant Spores|Wasting Touch",
    "Marks and taunts": "Marked for Consumption|Marked for Death|Prey|Taunted",
    "Auras and bonds": "Blackflame Aura|Burning Aura|Burning Bond|Chaotic Bond|Chilling Aura|Chilling Bond|Degeneration Aura|"
                       "Electrifying Bond|Haemolytic Aura|Ruinous Burning Bond|Ruinous Chaotic Bond|Ruinous Chilling Bond|"
                       "Ruinous Electrifying Bond|Shocking Aura|Slow Aura",
    "Trials": "Burning Bond|Chaotic Bond|Chilling Bond|Choking Miasma|Electrifying Bond|Haemolytic Aura|Heretic's Ire|"
              "Impedance|Inner Choking Miasma|Ruin|Ruinous Burning Bond|Ruinous Chaotic Bond|Ruinous Chilling Bond|"
              "Ruinous Electrifying Bond|Trialmaster's Tether|Trialmaster's Weakness|Vaal Soul Core|Zarokh's Influence",
    "Encounter effects": "A Fragment of Freezing Star|A Fragment of Sun|Amanamu's Void|Aukuna's Hunt|Aukuna's Lasso|"
                          "Branching Affliction|Chilling Vision|Corrupting Fulmination|Deathly Chill|Doryani's Conflagration|"
                          "Electrifying Sight|Esh's Storm|Essence of Anger|Essence of Hatred|Essence of Misery|Essence of Wrath|"
                          "Kulemak's Desecration|Kulemak's Inferno|Mystic Miasma|Portent Vapors|Ratnado|Remnant of Corruption|"
                          "Ritual of Dance|Ritual of Meditation|The Blade's Storm|Ziggurat Sun",
}
CATEGORY_NAMES = {category: frozenset(names.split("|")) for category, names in CATEGORY_NAMES.items()}
DEBUFF_CATEGORIES = (*CATEGORY_NAMES, "Other effects")

DAMAGE_NAMES = {
    "Physical": "Armour Break|Bleeding|Blood Fever|Blood Ritual|Boiling Blood|Branching Affliction|Chaos & Physical Beam|"
                "Chaos & Physical Beam Debuff|Corrupted Blood|Decaying Spores|Desecrated Ground|Devouring Darkness|"
                "Exsanguinate|Fully Broken Armour|Haemolytic Aura|Impaled|Kulemak's Desecration|Putrefaction|Ratnado|Sandstorm|"
                "Soul Siphoning of Enfeebling|Soul Siphoning of Exhaustion|Vaal Soul Core|Vomitous Ooze|Vulnerability",
    "Fire": "A Fragment of Sun|Ancient Flame|Blood Fever|Boiling Blood|Burning|Burning Arrow|Burning Aura|Burning Bond|"
            "Burning Ground|Burning Orb|Cauterised Flesh|Covered in Ash|Divine Flare|Doryani's Conflagration|"
            "Elemental Exposure|Elemental Weakness|Engulfed by Ghostfire|Essence of Anger|Fire Exposure|Fire Tornado|"
            "Flame Thrower|Flame Wall|Flammability|Holy Fire|Ignited|Molten Gold|Purge the Faithful|Ruinous Burning Bond|"
            "Searing Heat|Soulfire|Unrighteous Fire",
    "Cold": "A Fragment of Freezing Star|Arctic Vortex|Chaos & Cold Beam|Chaos & Cold Beam Debuff|Chilled|"
             "Chilled Ground|Chilling Aura|Chilling Bond|Chilling Vision|Cold Beam|Cold Exposure|Covered in Frost|"
             "Creeping Frost|Creeping Ice|Deathly Chill|Elemental Exposure|Elemental Weakness|Essence of Hatred|"
             "Exterminating Cold|Fearful|Frost Tornado|Frozen|Frozen Ground|Hypothermia|Mystic Miasma|Ruinous Chilling Bond|"
             "Soulchill|Vortex",
    "Lightning": "Charged Tornado|Conductivity|Corrupting Fulmination|Drenched|Electrified|Electrified Rune|Electrifying Bond|"
                 "Electrifying Gaze|Electrifying Orb|Electrifying Sight|Elemental Exposure|Elemental Weakness|Esh's Storm|"
                 "Essence of Wrath|Lightning Beam|Lightning Exposure|Ruinous Electrifying Bond|Shocked|Shocking Aura|Storm Tornado",
    "Chaos": "Blackflame|Blackflame Aura|Blackflame Wall|Branching Affliction|Caustic Ground|Caustic Webbing|Chaos & Cold Beam|"
             "Chaos & Cold Beam Debuff|Chaos & Physical Beam|Chaos & Physical Beam Debuff|Chaos Sandstorm|Chaotic Bond|"
             "Choking Miasma|Decay|Despair|Essence Drain|Essence of Misery|Heretic's Ire|Inner Choking Miasma|Mystic Miasma|"
             "Plague|Poisoned|Poisoned Pool|Ruinous Chaotic Bond|Spore Cloud|Toxic Rain Spore Pod|Void Gaze|Withered",
}
DAMAGE_NAMES = {damage: frozenset(names.split("|")) for damage, names in DAMAGE_NAMES.items()}


def debuff_categories(name):
    return tuple(category for category, names in CATEGORY_NAMES.items() if name in names) or ("Other effects",)


def debuff_damage_types(name):
    return tuple(damage for damage in DAMAGE_TYPES if name in DAMAGE_NAMES[damage])


_SHRINE_FALLBACK = frozenset((
    "Acceleration Shrine", "Arakaali Shrine", "Brutal Shrine", "Charged Shrine",
    "Covetous Shrine", "Diamond Shrine", "Divine Shrine", "Echoing Shrine",
    "Enduring Shrine", "Enlightening Shrine", "Freezing Shrine", "Gloom Shrine",
    "Greed Shrine", "Hexing Shrine", "Impenetrable Shrine", "Lunaris Shrine",
    "Meteoric Shrine", "Replenishing Shrine", "Resistance Shrine", "Seeking Shrine",
    "Shrouded Shrine", "Skeletal Shrine", "Solaris Shrine", "Tempest Shrine",
    "Thorned Shrine", "Tsoagoth Shrine",
))

_HERALD_FALLBACK = frozenset((
    "Herald of Ash", "Herald of Blood", "Herald of Chayula",
    "Herald of Ice", "Herald of Plague", "Herald of Thunder",
    "Herald of the Royal Queen",
))

STARTER_RULE_PACKS = {
    "debuffs": (
        (
            "Trial of the Sekhemas / Chaos",
            CATEGORY_NAMES["Trials"],
            {"display": "auto", "glow_enabled": True, "glow": "#ff674f", "glow_style": "Spin"},
        ),
        (
            "Lethal DoTs & Ailments",
            CATEGORY_NAMES["Damaging ailments"] | frozenset(("Corrupted Blood", "Shocked", "Frozen", "Petrified", "Pinned")),
            {"display": "auto", "glow_enabled": True, "glow": "#ff4f4f", "glow_style": "Pulse"},
        ),
        (
            "Curses & Exposure",
            CATEGORY_NAMES["Curses"] | CATEGORY_NAMES["Exposure"],
            {"display": "auto", "glow_enabled": True, "glow": "#c57bff", "glow_style": "Pulse"},
        ),
        (
            "Boss & Encounter Effects",
            CATEGORY_NAMES["Encounter effects"],
            {"display": "auto", "glow_enabled": True, "glow": "#ff9b42", "glow_style": "Spin"},
        ),
        (
            "Slows & Disables",
            frozenset((
                "Chilled", "Frozen", "Pinned", "Brutally Pinned", "Petrified", "Petrification",
                "Hinder", "Maimed", "Temporal Chains", "Grasping Vines", "Binding Chains",
                "Silence", "Dazed", "Bound", "Imprisoned", "Tarred Ground",
            )),
            {"display": "auto", "glow_enabled": True, "glow": "#58b7ff", "glow_style": "Pulse"},
        ),
    ),
    "buffs": (
        (
            "Charges & Infusions",
            frozenset((
                "Endurance Charge", "Frenzy Charge", "Power Charge",
                "Cold Infusion", "Fire Infusion", "Lightning Infusion", "Infusion", "Verisium Infusion",
            )),
            {"display": "auto"},
        ),
        (
            "Combat Uptime (Offerings, Banners, Surge)",
            frozenset((
                "Arcane Surge", "Blood Rage", "Bone Offering", "Pain Offering", "Soul Offering",
                "Defiance Banner", "Dread Banner", "War Banner", "Charged Staff", "Eternal Rage",
            )),
            {"display": "auto", "expire_seconds": 3.0},
        ),
        (
            "Shrines",
            "category:Shrine",
            {"display": "auto", "expire_seconds": 5.0},
        ),
        (
            "Heralds & Auras",
            "category:Herald|Aura",
            {"display": "auto"},
        ),
    ),
}


def starter_rule_pack_names(kind: str) -> tuple[str, ...]:
    return tuple(name for name, _source, _template in STARTER_RULE_PACKS.get(kind, ()))


def build_starter_pack_rules(kind: str, pack_name: str, *, available_names=None, buff_categories=None) -> dict:
    """Build normalized effect rules for a named 1-click starter pack."""
    for name, source, template in STARTER_RULE_PACKS.get(kind, ()):
        if name != pack_name:
            continue
        if isinstance(source, str) and source.startswith("category:"):
            wanted_tags = set(source.split(":", 1)[1].split("|"))
            names = set()
            if isinstance(buff_categories, dict):
                for eff_name, tags in buff_categories.items():
                    if wanted_tags & set(tags):
                        names.add(eff_name)
            if not names:
                if "Shrine" in wanted_tags:
                    names = set(_SHRINE_FALLBACK)
                elif "Herald" in wanted_tags:
                    names = set(_HERALD_FALLBACK)
        else:
            names = set(source)
        if available_names is not None:
            allowed = set(available_names)
            names = {eff for eff in names if eff in allowed}
        raw = {eff: dict(template) for eff in sorted(names, key=str.casefold)}
        return normalize_debuff_rules(raw)
    return {}


def effect_matches_threshold(effect, rule) -> bool:
    """Evaluate a rule's optional stack/percent threshold against a TrackedDebuff/DebuffObservation."""
    if not isinstance(rule, dict):
        return True
    op = rule.get("threshold_op")
    if op not in (">=", "<=", "="):
        return True
    target = rule.get("threshold_value")
    if target is None:
        return True
    unit = rule.get("threshold_unit", "auto")
    flat = getattr(effect, "magnitude_flat", None)
    pct = getattr(effect, "magnitude_percent", None)
    if unit == "stacks":
        value = flat
    elif unit == "percent":
        value = pct
    else:
        value = flat if flat is not None else pct
    if value is None:
        return False
    if op == ">=":
        return value >= target
    if op == "<=":
        return value <= target
    return value == target


def weapon_set_dependency_enabled(name, rule=None) -> bool:
    """True when a vanished buff should keep its remaining duration."""
    if isinstance(rule, dict) and "weapon_set_dependency" in rule:
        return rule.get("weapon_set_dependency") is True
    return name in WEAPON_SET_DEFAULT_BUFFS


def weapon_set_hold_names(rules) -> frozenset:
    """Buff names that stay up until their timer ends after the icon disappears."""
    enabled = set()
    disabled = set()
    for name, rule in rules:
        if not isinstance(name, str) or not name.strip():
            continue
        data = rule if isinstance(rule, dict) else {}
        if "weapon_set_dependency" in data:
            if data.get("weapon_set_dependency") is True:
                enabled.add(name)
            else:
                disabled.add(name)
        elif name in WEAPON_SET_DEFAULT_BUFFS:
            enabled.add(name)
    return frozenset(enabled | (WEAPON_SET_DEFAULT_BUFFS - disabled))


def effect_is_expiring(effect, rule) -> bool:
    """Return True when a timed effect is within its rule's expiring-soon threshold."""
    if not isinstance(rule, dict):
        return False
    limit = rule.get("expire_seconds")
    if not limit or limit <= 0:
        return False
    remaining = getattr(effect, "remaining_seconds", None)
    if remaining is None:
        remaining = getattr(effect, "duration_seconds", None)
    return remaining is not None and 0 < remaining <= limit


def normalize_debuff_rules(value):
    """Validate saved rules and keep each numbered slot exclusive."""
    if not isinstance(value, dict):
        return {}
    rules = {}
    reserved = set()
    for name, data in value.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(data, dict):
            continue
        display = data.get("display")
        rule = {}
        if display in ("hidden", "auto"):
            rule["display"] = display
        elif display in DEBUFF_SLOTS and display not in reserved:
            rule["display"] = display
            reserved.add(display)
        glow = data.get("glow")
        if isinstance(glow, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", glow):
            rule["glow"] = glow.lower()
        style = configured_glow_style(data, data.get("glow_enabled") is True)
        if style != "Off":
            rule["glow_enabled"] = True
            if data.get("glow_style") in GLOW_STYLES:
                rule["glow_style"] = style
        if data.get("show_when_missing") is True:
            rule["show_when_missing"] = True
        dependency = data.get("weapon_set_dependency")
        if dependency is True or (name in WEAPON_SET_DEFAULT_BUFFS and dependency is not False):
            rule["weapon_set_dependency"] = True
        elif name in WEAPON_SET_DEFAULT_BUFFS and dependency is False:
            rule["weapon_set_dependency"] = False
        if "expire_seconds" in data:
            try:
                sec = round(float(data["expire_seconds"]), 1)
                if 0.0 < sec <= EXPIRE_SECONDS_RANGE[1]:
                    rule["expire_seconds"] = sec
            except (TypeError, ValueError, OverflowError):
                pass
        op = data.get("threshold_op")
        if op in (">=", "<=", "="):
            try:
                val = max(0, min(999_999, int(data.get("threshold_value", 0))))
            except (TypeError, ValueError, OverflowError):
                val = 0
            rule["threshold_op"] = op
            rule["threshold_value"] = val
            unit = data.get("threshold_unit", "auto")
            if unit in THRESHOLD_UNITS and unit != "auto":
                rule["threshold_unit"] = unit
        sb = data.get("stack_bar")
        if isinstance(sb, dict):
            bar_cfg = {"segments": 3, "width": 160, "height": 14, "color": "#58c4ff"}
            for field, low, high in (("segments", 1, 30), ("width", 40, 600), ("height", 6, 48)):
                if field in sb:
                    try:
                        bar_cfg[field] = max(low, min(high, int(sb[field])))
                    except (TypeError, ValueError, OverflowError):
                        pass
            sb_color = sb.get("color")
            if isinstance(sb_color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", sb_color):
                bar_cfg["color"] = sb_color.lower()
            rule["stack_bar"] = bar_cfg
        if rule:
            rules[name] = rule
    return rules


def place_debuffs(active, rules, show_unconfigured, slot_count=DEFAULT_EFFECT_SLOT_COUNT, *, include_hidden=False):
    """Reserve fixed positions before placing automatic effects in tracker order."""
    slots = DEBUFF_SLOTS[:slot_count]
    reserved = {rule.get("display") for rule in rules.values()}
    pinned = {}
    automatic = []
    for effect in active:
        rule = rules.get(effect.name, {})
        display = rule.get("display")
        if display == "hidden" and not include_hidden:
            continue
        if display in DEBUFF_SLOTS:
            if display in slots:
                pinned.setdefault(display, effect)
        elif (show_unconfigured or display == "auto" or rule.get("glow_enabled")
              or rule.get("show_when_missing") or rule.get("expire_seconds")
              or rule.get("threshold_op") or rule.get("weapon_set_dependency")):
            automatic.append(effect)
    free = (slot for slot in slots if slot not in reserved)
    pinned.update(zip(free, automatic))
    return tuple((slot, pinned[slot]) for slot in slots if slot in pinned)
