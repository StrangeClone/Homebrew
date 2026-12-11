"""Spells: the catalog on disk, learning, and casting.

``SpellCatalog`` reads and writes one JSON list per school (``<school>.json``), in two layers: the core
spells shared by every setting and the setting's own spells. It still reads the older free-text format
of ``rules/spells``, so old files keep working.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from .errors import InvalidAction, NotFound
from .skills import CheckResult, skill_check

if TYPE_CHECKING:  # pragma: no cover
    from .creature import Creature
    from .dice import DiceRoller, Roll


def normalize_name(name: str) -> str:
    return str(name).strip().lower().replace("_", " ")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


# ==============================================================================
# Spell
# ==============================================================================

@dataclass(frozen=True)
class Spell:
    id: str
    name: str
    school: str  # lower-case school id, e.g. "evocation"
    level: int
    mp: int
    casting_time: object = None
    range: object = None
    targets: str | None = None
    duration: dict | None = None
    save: dict | None = None
    damage: dict | None = None
    heal: dict | None = None
    applies: tuple[str, ...] = ()
    summary: str = ""
    effect: str = ""
    raw: dict = field(default_factory=dict, compare=False, hash=False)

    @classmethod
    def from_dict(cls, data: dict) -> "Spell":
        school = str(data.get("school") or data.get("type") or "").lower()
        return cls(
            id=data.get("id") or slug(data["name"]), name=data["name"], school=school,
            level=int(data.get("level", 0)), mp=int(data.get("mp", 0)),
            casting_time=data.get("casting_time"), range=data.get("range"), targets=data.get("targets"),
            duration=data.get("duration"), save=data.get("save"), damage=data.get("damage"), heal=data.get("heal"),
            applies=tuple(data.get("applies", ())), summary=data.get("summary", ""), effect=data.get("effect", ""),
            raw=dict(data),
        )

    @property
    def skill(self) -> str:
        """The magic skill used to cast it (``magic.<school>``)."""
        return f"magic.{self.school}"


# ==============================================================================
# Free-text parsing (for tools that take "an action" / "20 meters")
# ==============================================================================

_UNIT_WORDS = {
    "action": "action", "actions": "action", "bonus action": "bonus_action", "bonus actions": "bonus_action",
    "reaction": "reaction", "reactions": "reaction", "minute": "minute", "minutes": "minute", "min": "minute",
    "hour": "hour", "hours": "hour", "h": "hour",
}
_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}


def parse_casting_time(text) -> dict:
    """``"an action"`` -> ``{"unit": "action"}``; ``"10 minutes"`` -> ``{"value": 10, "unit": "minute"}``;
    ``"a reaction (can be cast when attacked)"`` -> ``{"unit": "reaction", "trigger": "can be cast when attacked"}``.
    A dict is returned unchanged. Raises :class:`InvalidAction` for text it cannot read."""
    if isinstance(text, dict):
        return dict(text)
    raw = str(text).strip()
    m = re.fullmatch(r"(?i)\s*(?:(\d+|an?|one|two|three|four|five|six|ten)\s+)?"
                     r"(bonus actions?|actions?|reactions?|minutes?|min|hours?|h)\b\s*(?:\((.*)\))?\s*", raw)
    if not m:
        raise InvalidAction(f"casting time '{raw}' not understood; use e.g. 'an action', 'a bonus action', "
                            f"'a reaction (when attacked)', '10 minutes' or '1 hour'")
    count, unit, trigger = m.groups()
    out: dict = {}
    value = 1
    if count:
        value = int(count) if count.isdigit() else _NUMBER_WORDS[count.lower()]
    if value != 1:
        out["value"] = value
    out["unit"] = _UNIT_WORDS[unit.lower()]
    if trigger:
        out["trigger"] = trigger.strip()
    return out


def parse_range(text) -> tuple[dict, dict | None]:
    """``"20 meters"`` -> ``({"kind": "distance", "meters": 20}, None)``;
    ``"self (4.5 meter cone)"`` -> ``({"kind": "self"}, {"shape": "cone", "meters": 4.5, "origin": "self"})``.
    A dict is returned as ``(dict, None)``. Raises :class:`InvalidAction` for text it cannot read."""
    if isinstance(text, dict):
        return dict(text), None
    raw = str(text).strip()
    low = raw.lower()
    num = r"(\d+(?:\.\d+)?)\s*(?:m|meters?|metres?)"
    area = None
    m = re.fullmatch(r"(self|touch|" + num + r")\s*\(\s*" + num + r"\s*(radius|cone|line)\s*\)", low)
    if m:
        head = m.group(1)
        meters = float(m.group(3))
        area = {"shape": m.group(4), "meters": int(meters) if meters.is_integer() else meters,
                "origin": "self" if head == "self" else "point"}
        low = head
    if low in ("self", "touch", "unlimited"):
        return {"kind": low}, area
    m = re.fullmatch(num, low)
    if m:
        meters = float(m.group(1))
        return {"kind": "distance", "meters": int(meters) if meters.is_integer() else meters}, area
    raise InvalidAction(f"range '{raw}' not understood; use 'self', 'touch', 'unlimited', '20 meters' "
                        f"or 'self (4.5 meter cone)'")


def describe_casting_time(ct) -> str:
    if not isinstance(ct, dict):
        return str(ct or "")
    unit, value = ct.get("unit", ""), ct.get("value", 1)
    word = unit.replace("_", " ")
    text = (("an " if word[0] in "aeiou" else "a ") + word) if value == 1 else f"{value} {word}s"
    return text + (f" ({ct['trigger']})" if ct.get("trigger") else "")


def describe_range(rng, area: dict | None = None) -> str:
    if not isinstance(rng, dict):
        return str(rng or "")
    text = f"{rng['meters']} meters" if rng.get("kind") == "distance" else rng.get("kind", "")
    if area:
        text += f" ({area['meters']} meter {area['shape']})"
    return text


# ==============================================================================
# Catalog
# ==============================================================================

def _spell_key(spell: dict) -> str:
    return slug(spell.get("id") or spell.get("name", ""))


class SpellCatalog:
    """Spells stored as one JSON list per school.

    Two layers: ``directory`` holds the core spells used by every setting (``core/data/spells``) and the
    optional ``setting_directory`` holds the setting's own spells (``settings/<s>/data/spells``). A
    setting spell with the same id as a core spell replaces it; ``removed`` lists core spell ids or
    names the setting hides. ``schools`` are display names (``"Evocation"``); file names are their
    lower-case form.
    """

    def __init__(self, directory: str | Path, schools: Iterable[str], setting_directory: str | Path | None = None,
                 removed: Iterable[str] = ()):
        self.directory = Path(directory)
        self.setting_directory = Path(setting_directory) if setting_directory else None
        self.schools = list(schools)
        self.removed = {slug(r) for r in removed}

    # ---- schools ----
    def normalize_school(self, name: str) -> str | None:
        for s in self.schools:
            if s.lower() == str(name).strip().lower():
                return s
        return None

    def require_school(self, name: str) -> str:
        school = self.normalize_school(name)
        if school is None:
            raise NotFound("school", name, self.schools)
        return school

    def path(self, school: str, directory: Path | None = None) -> Path:
        return (directory or self.directory) / f"{school.lower()}.json"

    @property
    def layers(self) -> list[Path]:
        """Directories in lookup order: the setting's first, then core."""
        return ([self.setting_directory] if self.setting_directory else []) + [self.directory]

    # ---- raw storage ----
    def _read(self, school: str, directory: Path) -> list[dict]:
        path = self.path(school, directory)
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        return data if isinstance(data, list) else []

    def _write(self, school: str, spells: list[dict], directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        spells.sort(key=lambda s: (s.get("level", 0), s.get("name", "").lower()))
        self.path(school, directory).write_text(json.dumps(spells, indent=2, ensure_ascii=False) + "\n",
                                                encoding="utf-8")

    def _entries(self) -> list[tuple[dict, str, Path]]:
        """Every visible spell as ``(spell, school, directory)``."""
        out: list[tuple[dict, str, Path]] = []
        seen: set[str] = set()
        if self.setting_directory:
            for school in self.schools:
                for spell in self._read(school, self.setting_directory):
                    out.append((spell, school, self.setting_directory))
                    seen.add(_spell_key(spell))
        for school in self.schools:
            for spell in self._read(school, self.directory):
                key = _spell_key(spell)
                if key in seen or key in self.removed or slug(spell.get("name", "")) in self.removed:
                    continue
                out.append((spell, school, self.directory))
        return out

    def load_school(self, school: str) -> list[dict]:
        """The visible spells of one school (both layers merged)."""
        school = self.require_school(school)
        spells = [s for s, sch, _ in self._entries() if sch == school]
        return sorted(spells, key=lambda s: (s.get("level", 0), s.get("name", "").lower()))

    def save_school(self, school: str, spells: list[dict], directory: str | Path | None = None) -> None:
        """Overwrites one school file of one layer (core unless ``directory`` is given)."""
        self._write(school, spells, Path(directory) if directory else self.directory)

    def all(self) -> list[dict]:
        return [s for s, _, _ in self._entries()]

    def names(self) -> list[str]:
        return [s.get("name", "") for s in self.all()]

    # ---- lookup ----
    def find(self, query: str) -> tuple[dict | None, str | None, Path | None]:
        """Returns ``(spell_dict, school, directory_it_lives_in)`` or ``(None, None, None)``."""
        q = normalize_name(query)
        for spell, school, directory in self._entries():
            if q in (normalize_name(spell.get("name", "")), normalize_name(spell.get("id", "") or "")):
                return spell, school, directory
        return None, None, None

    def is_setting_spell(self, query: str) -> bool:
        directory = self.find(query)[2]
        return self.setting_directory is not None and directory == self.setting_directory

    def get(self, query: str) -> Spell:
        data, _, _ = self.find(query)
        if data is None:
            raise NotFound("spell", query, self.names())
        return Spell.from_dict(data)

    def filter(self, name: str = "", school: str = "", level=None, mp=None, casting_time: str = "",
               range: str = "") -> list[dict]:
        """Name matches partially; school case-insensitively; casting time and range by meaning
        (``"an action"`` matches ``{"unit": "action"}``), or as text when the query can't be parsed;
        level and mp exactly or as a ``(min, max)`` pair."""
        spells = self.all()
        if name:
            target = normalize_name(name)
            spells = [s for s in spells if target in normalize_name(s.get("name", ""))]
        if school:
            canonical = self.normalize_school(school)
            target = (canonical or school).strip().lower()
            spells = [s for s in spells if str(s.get("school", s.get("type", ""))).lower() == target]
        for key, value in (("level", level), ("mp", mp)):
            if value is None:
                continue
            if isinstance(value, (tuple, list)) and len(value) == 2:
                lo, hi = min(value), max(value)
                spells = [s for s in spells if lo <= s.get(key, -1) <= hi]
            else:
                spells = [s for s in spells if s.get(key) == value]
        if casting_time:
            spells = [s for s in spells if _matches(s.get("casting_time"), casting_time, parse_casting_time,
                                                    ("value", "unit"), describe_casting_time)]
        if range:
            spells = [s for s in spells if _matches(s.get("range"), range, lambda t: parse_range(t)[0],
                                                    ("kind", "meters"), describe_range)]
        return spells

    # ---- changes ----
    def _target_dir(self, setting_specific: bool) -> Path:
        if not setting_specific:
            return self.directory
        if self.setting_directory is None:
            raise InvalidAction("no setting is selected, so a setting-specific spell has nowhere to go")
        return self.setting_directory

    def add(self, spell: dict, setting_specific: bool = False) -> str:
        """Adds a spell to its school's file, in core or (``setting_specific``) in the setting's folder.
        Returns the canonical school."""
        name = str(spell.get("name", "")).strip()
        if not name:
            raise InvalidAction("a spell needs a name")
        school = self.require_school(spell.get("school", ""))
        if spell.get("level", 0) < 0:
            raise InvalidAction("level must be non-negative")
        if spell.get("mp", 0) < 0:
            raise InvalidAction("magic points of the spell must be non-negative")
        _, existing_school, _ = self.find(name)
        if existing_school is not None:
            raise InvalidAction(f"spell '{name}' already exists in school '{existing_school}'")
        directory = self._target_dir(setting_specific)
        spells = self._read(school, directory)
        spells.append(dict(spell, name=name))
        self._write(school, spells, directory)
        return school

    def edit(self, query: str, changes: dict, school: str | None = None, school_fields=("school",),
             setting_specific: bool | None = None, remove: Iterable[str] = ()) -> dict:
        """Overwrites ``changes`` on the spell; with ``school`` moves it to that school's file.

        The spell is rewritten in the layer it lives in. With ``setting_specific=True`` a core spell is
        copied into the setting's folder with the changes (an override; core stays unchanged).
        ``school_fields`` are the keys that hold the school name in this catalog's format; ``remove`` lists
        top-level keys to delete (optional fields being cleared).
        """
        spell, current, directory = self.find(query)
        if spell is None:
            raise NotFound("spell", query, self.names())
        target_school = self.require_school(school) if school else current
        target_dir = self._target_dir(True) if setting_specific else directory
        original_name = normalize_name(spell.get("name", ""))
        spell = dict(spell, **changes)
        for key in remove:
            spell.pop(key, None)
        if target_school != current:
            for key in school_fields:
                spell[key] = target_school.lower() if key == "school" and spell.get("id") else target_school
        if target_dir == directory:
            old = [s for s in self._read(current, directory) if normalize_name(s.get("name", "")) != original_name]
            if target_school == current:
                old.append(spell)
                self._write(current, old, directory)
                return spell
            self._write(current, old, directory)
        if target_dir == self.setting_directory and "id" not in spell and directory != target_dir:
            spell["id"] = slug(spell["name"])
        new = [s for s in self._read(target_school, target_dir) if _spell_key(s) != _spell_key(spell)]
        new.append(spell)
        self._write(target_school, new, target_dir)
        return spell


def _matches(stored, query: str, parse, keys: tuple[str, ...], describe) -> bool:
    if isinstance(stored, str):
        if stored.strip().lower() == query.strip().lower():
            return True
        try:
            stored = parse(stored)
        except InvalidAction:
            return False
    if not isinstance(stored, dict):
        return False
    try:
        wanted = parse(query)
    except InvalidAction:
        return describe(stored).lower() == query.strip().lower()
    defaults = {"value": 1}
    return all(stored.get(k, defaults.get(k)) == wanted.get(k, defaults.get(k)) for k in keys)


# ==============================================================================
# Learning and casting
# ==============================================================================

@dataclass
class LearnCheck:
    spell: Spell
    has_school_skill: bool
    meets_requirement: bool
    requirement: str
    margin: float
    study_hours: int

    @property
    def can_learn(self) -> bool:
        return self.has_school_skill and self.meets_requirement


def check_learn(creature: "Creature", spell: Spell) -> LearnCheck:
    """Learning needs the school's magic skill at level 1+ and ``spell_learn_margin >= 0``
    (INT >= 10 + spell level in the core data)."""
    rs = creature.ruleset
    has_skill = creature.skill_level(spell.skill) >= 1
    margin = rs.evaluate("spell_learn_margin", **creature.formula_inputs(level=spell.level))
    hours = int(rs.evaluate("spell_study_hours", level=spell.level))
    return LearnCheck(spell, has_skill, margin >= 0, rs.mechanic("spell_learn_margin")["formula"], margin, hours)


def learn_spell(creature: "Creature", spell: Spell) -> LearnCheck:
    """Adds the spell to the sheet if the creature can learn it. Returns the check (with study hours)."""
    if spell.id in creature.sheet.spells:
        raise InvalidAction(f"{creature.name} already knows {spell.name}")
    check = check_learn(creature, spell)
    if not check.has_school_skill:
        raise InvalidAction(f"{creature.name} needs {spell.skill} at level 1 or more to learn {spell.name}")
    if not check.meets_requirement:
        raise InvalidAction(f"{creature.name} does not meet '{check.requirement} >= 0' for {spell.name}")
    creature.sheet.spells.append(spell.id)
    return check


@dataclass
class TargetOutcome:
    target: str
    save: CheckResult | None = None
    damage: int = 0
    healed: int = 0
    conditions: list[str] = field(default_factory=list)
    hp_after: int | None = None

    def to_dict(self) -> dict:
        data = {"target": self.target}
        if self.save:
            data["save"] = {"total": self.save.total, "success": self.save.success}
        for key in ("damage", "healed"):
            if getattr(self, key):
                data[key] = getattr(self, key)
        if self.conditions:
            data["conditions"] = self.conditions
        if self.hp_after is not None:
            data["hp_after"] = self.hp_after
        return data


@dataclass
class CastResult:
    caster: str
    spell: Spell
    check: CheckResult
    success: bool
    mp_spent: int
    mp_after: int
    targets: list[TargetOutcome] = field(default_factory=list)
    effect_roll: "Roll | None" = None

    def summary(self) -> str:
        if not self.success:
            return (f"{self.caster} fails to cast {self.spell.name} ({self.check.total} vs DC {self.check.dc}); "
                    f"MP refunded, {self.mp_after} MP left")
        text = f"{self.caster} casts {self.spell.name} ({self.check.total} vs DC {self.check.dc}), {self.mp_after} MP left"
        for t in self.targets:
            bits = []
            if t.save:
                bits.append("resists" if t.save.success else "fails to resist")
            if t.damage:
                bits.append(f"takes {t.damage} damage")
            if t.healed:
                bits.append(f"heals {t.healed}")
            if t.conditions:
                bits.append("is " + ", ".join(t.conditions))
            if t.hp_after is not None:
                bits.append(f"HP {t.hp_after}")
            if bits:
                text += f"; {t.target} " + ", ".join(bits)
        return text


def cast_spell(caster: "Creature", spell: Spell, roller: "DiceRoller", targets: Iterable["Creature"] = (),
               require_known: bool = True) -> CastResult:
    """Spend MP, roll the school's magic skill vs ``spell_cast_dc``; on failure refund the MP.

    On success each target with a save rolls it against the caster's total (``spell_save_dc``);
    damage or healing is rolled once and applied; conditions in ``applies`` land on failed saves.
    """
    rs = caster.ruleset
    targets = list(targets)
    if require_known and spell.id not in caster.sheet.spells:
        raise InvalidAction(f"{caster.name} does not know {spell.name}")
    if not caster.can_act():
        raise InvalidAction(f"{caster.name} cannot act ({', '.join(caster.condition_ids())})")
    if caster.state.mp < spell.mp:
        raise InvalidAction(f"{caster.name} has {caster.state.mp} MP, {spell.name} costs {spell.mp}")
    caster.state.mp -= spell.mp
    dc = int(rs.evaluate("spell_cast_dc", level=spell.level))
    check = skill_check(caster, spell.skill, roller, dc=dc, reason=f"{caster.name} casts {spell.name}")
    caster.end_conditions("casts_spell")
    if not check.success:
        caster.state.mp += spell.mp
        return CastResult(caster.id, spell, check, False, 0, caster.state.mp)

    result = CastResult(caster.id, spell, check, True, spell.mp, caster.state.mp)
    amount_roll = None
    if spell.damage:
        amount_roll = roller.roll(spell.damage["dice"], f"{spell.name} damage")
    elif spell.heal:
        amount_roll = roller.roll(spell.heal["dice"], f"{spell.name} healing")
    result.effect_roll = amount_roll
    save_dc = int(rs.evaluate("spell_save_dc", caster_roll=check.total))
    for target in targets:
        outcome = TargetOutcome(target.id)
        resisted = False
        on_success = None
        if spell.save:
            outcome.save = skill_check(target, spell.save["skill"], roller, dc=save_dc,
                                       reason=f"{target.name} resists {spell.name}")
            resisted = bool(outcome.save.success)
            on_success = spell.save.get("on_success", "negates")
        if spell.damage and amount_roll is not None:
            amount = amount_roll.total
            if resisted:
                amount = math.floor(amount / 2) if on_success == "half" else 0
            if amount:
                outcome.damage = target.take_damage(amount)
        if spell.heal and amount_roll is not None and not resisted:
            outcome.healed = target.heal(amount_roll.total)
        if not resisted:
            for cid in spell.applies:
                target.add_condition(cid, source=f"{caster.id}:{spell.id}")
                outcome.conditions.append(cid)
        if outcome.damage or outcome.healed:
            outcome.hp_after = target.state.hp
        result.targets.append(outcome)
    return result
