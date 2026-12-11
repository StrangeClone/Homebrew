"""Skills and skill checks.

The skill list, each skill's linked ability and whether it may be used at level 0 come from
``skills.json``. Specialisations missing from the list (``melee_fight.daggers``) inherit their
family's entry (``melee_fight``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .dice import DiceRoller, Roll, resolve_advantage

if TYPE_CHECKING:  # pragma: no cover
    from .creature import Creature


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    ability: str
    level0_allowed: bool
    category: str = "misc"
    starts_at: int = 0
    family: str | None = None
    aliases: tuple[str, ...] = ()
    uses: tuple[str, ...] = ()
    summary: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Skill":
        return cls(
            id=data["id"], name=data["name"], ability=data["ability"],
            level0_allowed=bool(data.get("level0_allowed", False)), category=data.get("category", "misc"),
            starts_at=int(data.get("starts_at", 0)), family=data.get("family"),
            aliases=tuple(data.get("aliases", ())), uses=tuple(data.get("uses", ())), summary=data.get("summary", ""),
        )


@dataclass
class CheckResult:
    """Outcome of a skill check (or of the plain DEX check used for initiative)."""

    who: str
    skill: str
    level: int
    ability: str
    ability_modifier: int
    modifiers: int
    roll: Roll
    total: int
    dc: int | None
    success: bool | None
    untrained: bool = False
    advantage: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def margin(self) -> int | None:
        return None if self.dc is None else self.total - self.dc

    def summary(self) -> str:
        text = f"{self.who} {self.skill}: {self.total}"
        if self.dc is not None:
            text += f" vs DC {self.dc}, {'success' if self.success else 'failure'}"
        return text

    def to_dict(self) -> dict:
        data = {"who": self.who, "skill": self.skill, "total": self.total, "roll": self.roll.to_dict(),
                "level": self.level, "ability_modifier": self.ability_modifier}
        if self.modifiers:
            data["modifiers"] = self.modifiers
        if self.dc is not None:
            data.update(dc=self.dc, success=self.success, margin=self.margin)
        if self.untrained:
            data["untrained"] = True
        if self.advantage:
            data["advantage"] = self.advantage
        if self.notes:
            data["notes"] = self.notes
        return data


def compare(total: int, dc: int, op: str) -> bool:
    return total > dc if op == ">" else total >= dc


def skill_check(creature: "Creature", skill: str, roller: DiceRoller, dc: int | None = None,
                modifier: int = 0, advantage: bool = False, disadvantage: bool = False,
                reason: str = "") -> CheckResult:
    """d20 + skill level + linked ability modifier (+ untrained penalty), compared with ``dc``.

    Advantage/disadvantage from the creature's conditions are added to the ones passed in; the
    dice for each case come from the ``advantage``/``disadvantage`` mechanics.
    """
    ruleset = creature.ruleset
    sk = ruleset.skill(skill)
    mech = ruleset.mechanic("skill_check")
    level = creature.skill_level(sk.id)
    notes = []
    untrained = level <= 0 and not sk.level0_allowed
    penalty = int(ruleset.evaluate("untrained_penalty")) if untrained else 0
    if untrained:
        notes.append(f"untrained ({penalty:+d})")
    cond_adv, cond_dis, cond_notes = creature.check_advantage(sk.id)
    notes += cond_notes
    mode = resolve_advantage(advantage or cond_adv, disadvantage or cond_dis)
    die = ruleset.mechanic(mode)["roll"] if mode else mech.get("roll", "1d20")
    roll = roller.roll(die, reason or f"{creature.name} {sk.id}" + (f" vs {dc}" if dc is not None else ""))
    ability_mod = creature.abilities.modifier(sk.ability)
    total = roll.total + level + ability_mod + penalty + modifier
    success = None if dc is None else compare(total, dc, mech.get("compare", ">="))
    return CheckResult(creature.id, sk.id, level, sk.ability, ability_mod, modifier + penalty, roll, total, dc,
                       success, untrained, mode, notes)


def ability_check(creature: "Creature", ability: str, roller: DiceRoller, dc: int | None = None,
                  modifier: int = 0, reason: str = "") -> CheckResult:
    """d20 + ability modifier, no skill. The rules use it only for initiative."""
    ruleset = creature.ruleset
    ab = ruleset.ability(ability)
    mech = ruleset.mechanic("ability_check")
    roll = roller.roll(mech.get("roll", "1d20"), reason or f"{creature.name} {ab.id} check")
    mod = creature.abilities.modifier(ab.id)
    total = roll.total + mod + modifier
    success = None if dc is None else compare(total, dc, mech.get("compare", ">="))
    return CheckResult(creature.id, ab.id, 0, ab.id, mod, modifier, roll, total, dc, success)
