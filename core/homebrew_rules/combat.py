"""Initiative, turn order and weapon attacks."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Iterable

from .conditions import tags_match
from .errors import InvalidAction
from .skills import CheckResult, ability_check, skill_check

if TYPE_CHECKING:  # pragma: no cover
    from .creature import Creature
    from .dice import DiceRoller, Roll
    from .items import Item


# ==============================================================================
# Initiative and encounters
# ==============================================================================

@dataclass
class Combatant:
    id: str
    initiative: int
    tiebreak: list[int] = field(default_factory=list)

    def key(self):
        return (self.initiative, *self.tiebreak)

    def to_dict(self) -> dict:
        data = {"id": self.id, "initiative": self.initiative}
        if self.tiebreak:
            data["tiebreak"] = list(self.tiebreak)
        return data


def initiative_ability(ruleset) -> str:
    """The ability rolled for initiative, read from the ``initiative`` mechanic's steps
    (``ability_check(dexterity)`` in the core data)."""
    for step in ruleset.mechanic("initiative").get("steps", []):
        m = re.search(r"ability_check\((\w+)\)", step)
        if m:
            return m.group(1)
    raise InvalidAction("the initiative mechanic does not name the ability to roll")


def roll_initiative(creatures: Iterable["Creature"], roller: "DiceRoller") -> list[Combatant]:
    """Everyone rolls the initiative check; tied creatures reroll among themselves until no ties remain."""
    creatures = list(creatures)
    if not creatures:
        return []
    ruleset = creatures[0].ruleset
    ability = initiative_ability(ruleset)
    by_id = {c.id: c for c in creatures}
    combatants = [Combatant(c.id, ability_check(c, ability, roller, reason=f"{c.name} initiative").total)
                  for c in creatures]
    for _ in range(50):
        groups: dict[tuple, list[Combatant]] = {}
        for cb in combatants:
            groups.setdefault(cb.key(), []).append(cb)
        tied = [g for g in groups.values() if len(g) > 1]
        if not tied:
            break
        for group in tied:
            for cb in group:
                cb.tiebreak.append(ability_check(by_id[cb.id], ability, roller,
                                                 reason=f"{by_id[cb.id].name} initiative tie").total)
    combatants.sort(key=lambda cb: cb.key(), reverse=True)
    return combatants


@dataclass
class Encounter:
    combatants: list[Combatant]
    round: int = 1
    turn: int = 0

    @classmethod
    def from_dict(cls, data: dict) -> "Encounter":
        return cls([Combatant(c["id"], c["initiative"], list(c.get("tiebreak", []))) for c in data["combatants"]],
                   data.get("round", 1), data.get("turn", 0))

    def to_dict(self) -> dict:
        return {"combatants": [c.to_dict() for c in self.combatants], "round": self.round, "turn": self.turn}

    @property
    def current(self) -> str | None:
        return self.combatants[self.turn].id if self.combatants else None

    def order(self) -> list[str]:
        return [c.id for c in self.combatants]

    def next_turn(self, skip: Iterable[str] = ()) -> str | None:
        """Moves to the next combatant not in ``skip`` (e.g. dead ones). Starts a new round after the last."""
        skip = set(skip)
        if not self.combatants or all(c.id in skip for c in self.combatants):
            return None
        while True:
            self.turn += 1
            if self.turn >= len(self.combatants):
                self.turn = 0
                self.round += 1
            if self.combatants[self.turn].id not in skip:
                return self.current

    def add(self, combatant: Combatant) -> None:
        current = self.current
        self.combatants.append(combatant)
        self.combatants.sort(key=lambda cb: cb.key(), reverse=True)
        if current is not None:
            self.turn = self.order().index(current)

    def remove(self, cid: str) -> None:
        ids = self.order()
        if cid not in ids:
            raise InvalidAction(f"{cid} is not in the encounter")
        index = ids.index(cid)
        del self.combatants[index]
        if index < self.turn or self.turn >= len(self.combatants):
            self.turn = max(0, self.turn - 1) if index < self.turn else 0


# ==============================================================================
# Attacks
# ==============================================================================

@dataclass
class AttackResult:
    attacker: str
    defender: str
    weapon: str
    check: CheckResult
    hit: bool
    damage: int = 0
    damage_rolls: list["Roll"] = field(default_factory=list)
    defender_hp: int | None = None
    defender_conditions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        head = f"{self.attacker} {'hits' if self.hit else 'misses'} {self.defender} with {self.weapon} " \
               f"({self.check.total} vs AC {self.check.dc})"
        if not self.hit:
            return head
        text = f"{head}: {self.damage} damage, {self.defender} at {self.defender_hp} HP"
        if self.defender_conditions:
            text += f" [{', '.join(self.defender_conditions)}]"
        return text


def _damage_bonuses(attacker: "Creature", defender: "Creature", weapon: "Item", roller: "DiceRoller",
                    notes: list[str]) -> list["Roll"]:
    """Applies ``attack.damage`` modifiers from the attacker's techniques (e.g. Sneak Attack)."""
    context = {f"target.{c}" for c in defender.condition_ids()} | {f"weapon.tag:{t}" for t in weapon.weapon_tags}
    rolls = []
    for entry in attacker.sheet.techniques:
        tech = attacker.ruleset.techniques.get(entry["id"])
        if not tech:
            continue
        for m in tech.get("modifiers", []):
            if m.get("hook") == "attack.damage" and m.get("add") and tags_match(m.get("when", []), context):
                expr = m["add"].replace("{rank}", str(entry.get("rank", 1)))
                rolls.append(roller.roll(expr, f"{tech['name']}"))
                notes.append(f"{tech['name']} +{rolls[-1].total}")
    return rolls


def attack(attacker: "Creature", defender: "Creature", roller: "DiceRoller", weapon: str | None = None,
           modifier: int = 0, damage: str | None = None, advantage: bool = False,
           disadvantage: bool = False) -> AttackResult:
    """Weapon-skill check against the defender's AC; on a hit, roll the weapon's damage.

    ``weapon`` defaults to the equipped weapon. ``damage`` overrides the weapon's dice (a GM ruling
    for a weapon whose damage is not in the item list yet).
    """
    if not attacker.can_act():
        raise InvalidAction(f"{attacker.name} cannot act ({', '.join(attacker.condition_ids())})")
    if defender.is_dead:
        raise InvalidAction(f"{defender.name} is already dead")
    item = attacker.ruleset.item(weapon) if weapon else attacker.inventory.equipped_weapon()
    if item is None:
        raise InvalidAction(f"{attacker.name} has no weapon equipped; pass a weapon or equip one")
    if not item.is_weapon or not item.skill:
        raise InvalidAction(f"{item.name} is not a weapon")
    dice = damage or item.require_damage()
    check = skill_check(attacker, item.skill, roller, dc=defender.ac, modifier=modifier, advantage=advantage,
                        disadvantage=disadvantage, reason=f"{attacker.name} attacks {defender.name}")
    result = AttackResult(attacker.id, defender.id, item.name, check, bool(check.success))
    if check.success:
        rolls = [roller.roll(dice, f"{item.name} damage")]
        rolls += _damage_bonuses(attacker, defender, item, roller, result.notes)
        result.damage_rolls = rolls
        result.damage = defender.take_damage(max(0, sum(r.total for r in rolls)))
        result.defender_hp = defender.state.hp
    defender.end_conditions("attacked")  # hit or miss: e.g. an unaware target now knows about the attacker
    if check.success:
        result.defender_conditions = defender.condition_ids()
    attacker.end_conditions("attacks")
    return result
