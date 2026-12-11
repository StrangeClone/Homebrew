"""Creatures: the permanent sheet, the runtime state, and the object that combines them.

* :class:`CreatureSheet` changes only through advancement (abilities, skills, techniques, spells, XP).
* :class:`CreatureState` changes every turn (HP, MP, conditions, drain, inventory, coins).
* :class:`Creature` computes everything derived (HP max, MP max, AC) from the ruleset's formulas.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .abilities import AbilityScores
from .conditions import ActiveCondition, tags_match
from .errors import InvalidAction
from .items import Inventory, InventoryEntry
from .magic import slug

if TYPE_CHECKING:  # pragma: no cover
    from .ruleset import Ruleset

_SHEET_FIELDS = ("id", "name", "kind", "template", "species", "abilities", "skills", "techniques", "spells",
                 "items", "languages", "xp", "bio", "incomplete", "notes", "extensions")


# ==============================================================================
# Sheet
# ==============================================================================

@dataclass
class CreatureSheet:
    id: str
    name: str
    kind: str = "npc"
    abilities: dict[str, int] = field(default_factory=dict)
    skills: dict[str, int] = field(default_factory=dict)
    techniques: list[dict] = field(default_factory=list)
    spells: list[str] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    xp: dict[str, int] = field(default_factory=dict)
    species: str | None = None
    template: str | None = None
    languages: list[str] = field(default_factory=list)
    bio: dict = field(default_factory=dict)
    incomplete: list[str] = field(default_factory=list)
    notes: str = ""
    extensions: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "CreatureSheet":
        data = copy.deepcopy(data)
        return cls(
            id=data["id"], name=data["name"], kind=data.get("kind", "npc"),
            abilities=data.get("abilities", {}), skills=data.get("skills", {}),
            techniques=data.get("techniques", []), spells=data.get("spells", []), items=data.get("items", []),
            xp=data.get("xp", {}), species=data.get("species"), template=data.get("template"),
            languages=data.get("languages", []), bio=data.get("bio", {}), incomplete=data.get("incomplete", []),
            notes=data.get("notes", ""), extensions=data.get("extensions", {}),
        )

    def to_dict(self) -> dict:
        data = {"id": self.id, "name": self.name, "kind": self.kind}
        for key in ("template", "species"):
            if getattr(self, key):
                data[key] = getattr(self, key)
        data["abilities"] = dict(self.abilities)
        data["skills"] = dict(self.skills)
        for key in ("techniques", "spells", "items", "languages", "incomplete"):
            if getattr(self, key):
                data[key] = copy.deepcopy(getattr(self, key))
        for key in ("xp", "bio", "extensions"):
            if getattr(self, key):
                data[key] = copy.deepcopy(getattr(self, key))
        if self.notes:
            data["notes"] = self.notes
        return data

    @classmethod
    def from_legacy(cls, npc: dict, ruleset: "Ruleset", sheet_id: str | None = None) -> "CreatureSheet":
        """Converts an NPC in the older spellbook format (``specie``, skill names, free-text items).

        Skill names are matched to skill ids through the data's names and aliases ("Swordsmanship"
        becomes ``melee_fight.swords``); names with no match are kept as a slug and reported in
        ``incomplete``. Free-text techniques and items are kept as text.
        """
        incomplete = []
        skills = {}
        for name, level in (npc.get("skills") or {}).items():
            sk = ruleset.try_skill(name)
            if sk is None:
                incomplete.append(f"skill '{name}' has no match in skills.json")
            skills[sk.id if sk else slug(name)] = level
        techniques, notes = [], []
        for t in npc.get("techniques") or []:
            text = t if isinstance(t, str) else t.get("name", "")
            head = re.split(r"[(:]", text, maxsplit=1)[0].strip()
            try:
                techniques.append({"id": ruleset.technique(head)["id"], "rank": 1})
            except Exception:
                notes.append(f"Technique: {text}")
        items = []
        for it in npc.get("items") or []:
            text = it if isinstance(it, str) else it.get("name", "")
            head = re.split(r"\s+[—-]\s+", text, maxsplit=1)[0].strip()
            entry = {"name": head}
            if head != text:
                entry["note"] = text[len(head):].strip(" —-")
            match = ruleset.try_item(head)
            if match:
                entry["id"] = match.id
            items.append(entry)
        bio = {k: npc[k] for k in ("age", "sex", "description", "background", "appearance", "details")
               if npc.get(k) not in (None, "")}
        species = npc.get("specie") or npc.get("species")
        return cls(
            id=sheet_id or slug(npc["name"]), name=npc["name"], kind="npc",
            abilities={k.lower(): v for k, v in (npc.get("abilities") or {}).items()}, skills=skills,
            techniques=techniques, spells=[slug(s) for s in npc.get("spells") or []], items=items,
            xp={"available": npc["available_xp"]} if "available_xp" in npc else {},
            species=slug(species) if species else None, bio=bio, incomplete=incomplete,
            notes="\n".join(notes + ([npc["notes"]] if npc.get("notes") else [])),
        )


# ==============================================================================
# State
# ==============================================================================

@dataclass
class CreatureState:
    creature: str
    hp: int
    mp: int
    conditions: list[ActiveCondition] = field(default_factory=list)
    ability_drain: dict[str, int] = field(default_factory=dict)
    inventory: list[InventoryEntry] = field(default_factory=list)
    coins: dict[str, int] = field(default_factory=dict)
    resources: dict[str, float] = field(default_factory=dict)
    location: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "CreatureState":
        return cls(
            creature=data["creature"], hp=int(data["hp"]), mp=int(data["mp"]),
            conditions=[ActiveCondition.from_dict(c) for c in data.get("conditions", [])],
            ability_drain=dict(data.get("ability_drain", {})),
            inventory=[InventoryEntry.from_dict(e) for e in data.get("inventory", [])],
            coins=dict(data.get("coins", {})), resources=dict(data.get("resources", {})),
            location=data.get("location", ""),
        )

    def to_dict(self) -> dict:
        data = {"creature": self.creature, "hp": self.hp, "mp": self.mp}
        if self.conditions:
            data["conditions"] = [c.to_dict() for c in self.conditions]
        if self.ability_drain:
            data["ability_drain"] = dict(self.ability_drain)
        if self.inventory:
            data["inventory"] = [e.to_dict() for e in self.inventory]
        for key in ("coins", "resources"):
            if getattr(self, key):
                data[key] = dict(getattr(self, key))
        if self.location:
            data["location"] = self.location
        return data


# ==============================================================================
# Creature
# ==============================================================================

class Creature:
    """A sheet and its state, bound to a ruleset."""

    def __init__(self, sheet: CreatureSheet, state: CreatureState | None, ruleset: "Ruleset"):
        self.ruleset = ruleset
        self.sheet = sheet
        self._normalize_skills()
        self.state = state if state is not None else self._fresh_state()
        self.abilities = AbilityScores(ruleset, sheet.abilities, self.state.ability_drain)
        self.inventory = Inventory(ruleset, self.state.inventory, self.state.coins)

    # ---- identity ----
    @property
    def id(self) -> str:
        return self.sheet.id

    @property
    def name(self) -> str:
        return self.sheet.name

    def __repr__(self) -> str:
        return f"Creature({self.id!r})"

    def _normalize_skills(self) -> None:
        normalized = {}
        for key, level in self.sheet.skills.items():
            sk = self.ruleset.try_skill(key)
            normalized[sk.id if sk else key] = level
        self.sheet.skills = normalized

    def _fresh_state(self) -> CreatureState:
        state = CreatureState(self.sheet.id, 0, 0)
        for it in self.sheet.items:
            known = self.ruleset.try_item(it.get("id"))
            name = it.get("name") or (known.name if known else it.get("id", "item"))
            state.inventory.append(InventoryEntry(name, it.get("id"), int(it.get("qty", 1)),
                                                  bool(it.get("equipped", False)), it.get("note", "")))
        self.state = state
        self.abilities = AbilityScores(self.ruleset, self.sheet.abilities, state.ability_drain)
        self.inventory = Inventory(self.ruleset, state.inventory, state.coins)
        state.hp, state.mp = self.hp_max, self.mp_max
        return state

    # ---- skills and formula inputs ----
    def skill_level(self, skill: str) -> int:
        sk = self.ruleset.try_skill(skill)
        sid = sk.id if sk else skill
        if sid in self.sheet.skills:
            return int(self.sheet.skills[sid])
        return sk.starts_at if sk else 0

    def formula_inputs(self, **extra) -> dict:
        """Effective ability scores and the levels of every top-level skill, by id, plus ``extra``."""
        inputs = self.abilities.effective()
        for sid in self.ruleset.skills:
            if "." not in sid:
                inputs[sid] = self.skill_level(sid)
        inputs.update(extra)
        return inputs

    # ---- derived stats ----
    @property
    def hp_max(self) -> int:
        return int(self.ruleset.evaluate("hp_max", **self.formula_inputs()))

    @property
    def mp_max(self) -> int:
        return int(self.ruleset.evaluate("mp_max", **self.formula_inputs()))

    @property
    def ac(self) -> int:
        return int(self.ruleset.evaluate("armor_class", **self.formula_inputs(armor_bonus=self.inventory.armor_bonus())))

    @property
    def death_threshold(self) -> int:
        return int(self.ruleset.evaluate("death_threshold", **self.formula_inputs()))

    def derived(self) -> dict:
        return {"hp": self.hp_max, "mp": self.mp_max, "ac": self.ac}

    # ---- conditions ----
    def condition_ids(self) -> list[str]:
        return [c.id for c in self.state.conditions]

    def has_condition(self, cid: str) -> bool:
        return cid in self.condition_ids()

    def add_condition(self, cid: str, source: str = "", expires_round: int | None = None) -> bool:
        cond = self.ruleset.condition(cid)
        if self.has_condition(cond.id):
            return False
        self.state.conditions.append(ActiveCondition(cond.id, source, expires_round))
        return True

    def remove_condition(self, cid: str) -> bool:
        before = len(self.state.conditions)
        self.state.conditions = [c for c in self.state.conditions if c.id != cid]
        return len(self.state.conditions) != before

    def end_conditions(self, event: str) -> list[str]:
        """Removes every condition whose ``ends_on`` lists ``event``. Returns their ids."""
        ended = [c.id for c in self.state.conditions
                 if c.id in self.ruleset.conditions and event in self.ruleset.conditions[c.id].ends_on]
        for cid in ended:
            self.remove_condition(cid)
        return ended

    def can_act(self) -> bool:
        return not any(self.ruleset.conditions[c].prevents_actions for c in self.condition_ids()
                       if c in self.ruleset.conditions)

    def check_advantage(self, skill_id: str) -> tuple[bool, bool, list[str]]:
        """Advantage/disadvantage on a check from active conditions (``check.total`` modifiers)."""
        sk = self.ruleset.try_skill(skill_id)
        context = {f"skill:{skill_id}"}
        if sk and sk.family:
            context.add(f"skill:{sk.family}")
        adv = dis = False
        notes = []
        for cid in self.condition_ids():
            cond = self.ruleset.conditions.get(cid)
            if not cond:
                continue
            for m in cond.modifiers:
                if m.get("hook") == "check.total" and tags_match(m.get("when", []), context):
                    if m.get("advantage"):
                        adv = True
                        notes.append(f"advantage from {cid}")
                    if m.get("disadvantage"):
                        dis = True
                        notes.append(f"disadvantage from {cid}")
        return adv, dis, notes

    # ---- HP and MP ----
    @property
    def is_dead(self) -> bool:
        return self.has_condition("dead")

    @property
    def is_dying(self) -> bool:
        return self.has_condition("dying")

    def _update_vitals(self) -> None:
        if self.state.hp <= self.death_threshold:
            self.add_condition("dead", source="hp")
            self.remove_condition("dying")
        elif self.state.hp <= 0:
            self.add_condition("unconscious", source="hp")
            self.add_condition("dying", source="hp")
        else:
            self.end_conditions("healed_above_zero")

    def take_damage(self, amount: int) -> int:
        """Subtracts ``amount`` HP (no lower bound: negative HP tracks how close to death)."""
        if amount < 0:
            raise InvalidAction("damage must be positive; use heal to restore HP")
        self.state.hp -= amount
        self.end_conditions("takes_damage")
        self._update_vitals()
        return amount

    def heal(self, amount: int) -> int:
        """Restores up to ``amount`` HP, never above the maximum. Returns HP actually restored."""
        if amount < 0:
            raise InvalidAction("healing must be positive")
        if self.is_dead:
            raise InvalidAction(f"{self.name} is dead")
        new = min(self.hp_max, self.state.hp + amount)
        healed = max(0, new - self.state.hp)
        self.state.hp = max(self.state.hp, new)
        self._update_vitals()
        return healed

    def change_mp(self, amount: int) -> int:
        new = self.state.mp + amount
        if new < 0:
            raise InvalidAction(f"{self.name} has only {self.state.mp} MP")
        self.state.mp = min(self.mp_max, new)
        return self.state.mp

    # ---- display ----
    def summary(self) -> str:
        parts = [f"{self.name}: HP {self.state.hp}/{self.hp_max}", f"MP {self.state.mp}/{self.mp_max}"]
        try:
            parts.append(f"AC {self.ac}")
        except Exception:  # an armor without bonus in the item list
            parts.append("AC ?")
        drained = {k: v for k, v in self.state.ability_drain.items() if v}
        if drained:
            parts.append("drain " + ", ".join(f"{k} -{v}" for k, v in drained.items()))
        if self.state.conditions:
            parts.append("[" + ", ".join(self.condition_ids()) + "]")
        weapon = self.inventory.equipped_weapon()
        if weapon:
            parts.append(f"wields {weapon.name}")
        return ", ".join(parts)
