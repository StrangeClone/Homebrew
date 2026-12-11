"""Experience points: costs, requirements, and spending them on a sheet.

Costs come from ``mechanics.json`` (``skill_xp_cost``, ``ability_xp_cost``) and from each
technique's ``cost_xp`` expression, so balancing changes are data edits.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .errors import InvalidAction
from .formulas import Formula

if TYPE_CHECKING:  # pragma: no cover
    from .creature import Creature, CreatureSheet
    from .ruleset import Ruleset


@dataclass
class Purchase:
    who: str
    kind: str
    target: str
    new_value: int
    cost: int
    xp_left: int

    def summary(self) -> str:
        return f"{self.who} raises {self.target} to {self.new_value} for {self.cost} XP ({self.xp_left} XP left)"


def skill_cost(ruleset: "Ruleset", new_level: int) -> int:
    return int(ruleset.evaluate("skill_xp_cost", new_level=new_level))


def ability_cost(ruleset: "Ruleset", new_value: int) -> int:
    return int(ruleset.evaluate("ability_xp_cost", new_value=new_value))


def technique_cost(technique: dict, rank: int = 1) -> int:
    return int(Formula(technique["cost_xp"]).evaluate({"rank": rank}))


def technique_rank(sheet: "CreatureSheet", technique_id: str) -> int:
    ranks = [t.get("rank", 1) for t in sheet.techniques if t["id"] == technique_id]
    return max(ranks) if ranks else 0


def requirement_failures(creature: "Creature", requirement: dict | None, rank: int = 1) -> list[str]:
    """Checks a requirement predicate (``ability``/``skill``/``technique``/``all``/``any``).

    Returns the unmet parts in words; an empty list means it is met.
    """
    if not requirement:
        return []

    def value(v):
        return int(Formula(v).evaluate({"rank": rank})) if isinstance(v, str) else int(v)

    if "all" in requirement:
        return [f for r in requirement["all"] for f in requirement_failures(creature, r, rank)]
    if "any" in requirement:
        parts = [requirement_failures(creature, r, rank) for r in requirement["any"]]
        return [] if any(not p for p in parts) else ["one of: " + "; ".join(f for p in parts for f in p)]
    if "ability" in requirement:
        r = requirement["ability"]
        need = value(r["min"])
        have = creature.abilities.score(r["id"])
        return [] if have >= need else [f"{r['id']} {need} (has {have})"]
    if "skill" in requirement:
        r = requirement["skill"]
        need = value(r["min"])
        have = creature.skill_level(r["id"])
        return [] if have >= need else [f"{r['id']} level {need} (has {have})"]
    if "technique" in requirement:
        r = requirement["technique"]
        need = value(r.get("rank", 1))
        have = technique_rank(creature.sheet, r["id"])
        return [] if need <= 0 or have >= need else [f"technique {r['id']} rank {need} (has {have})"]
    raise InvalidAction(f"unknown requirement {requirement}")


def _spend(creature: "Creature", cost: int) -> int:
    available = int(creature.sheet.xp.get("available", 0))
    if cost > available:
        raise InvalidAction(f"{creature.name} has {available} XP, needs {cost}")
    creature.sheet.xp["available"] = available - cost
    return available - cost


def award_xp(creature: "Creature", amount: int) -> int:
    if amount < 0:
        raise InvalidAction("XP awards must be positive")
    creature.sheet.xp["available"] = int(creature.sheet.xp.get("available", 0)) + amount
    if "budget" in creature.sheet.xp:
        creature.sheet.xp["budget"] += amount
    return creature.sheet.xp["available"]


def advance_skill(creature: "Creature", skill: str) -> Purchase:
    rs = creature.ruleset
    sk = rs.skill(skill)
    new = creature.skill_level(sk.id) + 1
    cost = skill_cost(rs, new)
    left = _spend(creature, cost)
    creature.sheet.skills[sk.id] = new
    return Purchase(creature.id, "skill", sk.id, new, cost, left)


def advance_ability(creature: "Creature", ability: str) -> Purchase:
    rs = creature.ruleset
    ab = rs.ability(ability)
    new = int(creature.sheet.abilities.get(ab.id, 10)) + 1
    cost = ability_cost(rs, new)
    left = _spend(creature, cost)
    creature.sheet.abilities[ab.id] = new
    return Purchase(creature.id, "ability", ab.id, new, cost, left)


def learn_technique(creature: "Creature", technique: str, choice: str | None = None) -> Purchase:
    rs = creature.ruleset
    tech = rs.technique(technique)
    current = technique_rank(creature.sheet, tech["id"])
    repeatable = tech.get("repeatable", "no")
    if repeatable == "ranked":
        rank = current + 1
    elif repeatable == "distinct":
        if choice is None:
            raise InvalidAction(f"{tech['name']} needs a choice ({tech.get('choice', 'option')})")
        if any(t["id"] == tech["id"] and t.get("choice") == choice for t in creature.sheet.techniques):
            raise InvalidAction(f"{creature.name} already has {tech['name']} ({choice})")
        rank = 1
    else:
        if current:
            raise InvalidAction(f"{creature.name} already has {tech['name']}")
        rank = 1
    failures = requirement_failures(creature, tech.get("requires"), rank)
    if failures:
        raise InvalidAction(f"{tech['name']} rank {rank} needs " + ", ".join(failures))
    cost = technique_cost(tech, rank)
    left = _spend(creature, cost)
    if repeatable == "ranked" and current:
        for t in creature.sheet.techniques:
            if t["id"] == tech["id"]:
                t["rank"] = rank
    else:
        entry = {"id": tech["id"]}
        if repeatable == "ranked":
            entry["rank"] = rank
        if choice is not None:
            entry["choice"] = choice
        creature.sheet.techniques.append(entry)
    return Purchase(creature.id, "technique", tech["id"], rank, cost, left)


def xp_spent(sheet: "CreatureSheet", ruleset: "Ruleset") -> int:
    """XP a sheet has spent on skills and techniques beyond its species' free ones.

    Ability scores are rolled at creation, so they are not counted.
    """
    species = ruleset.species_entry(sheet.species) or {}
    free_skills = species.get("free_skills", {})
    free_techniques = [t["id"] for t in species.get("free_techniques", [])]
    spent = 0
    for sid, level in sheet.skills.items():
        sk = ruleset.try_skill(sid)
        start = (sk.starts_at if sk else 0) + free_skills.get(sid, 0)
        spent += sum(skill_cost(ruleset, lv) for lv in range(start + 1, int(level) + 1))
    for t in sheet.techniques:
        if t["id"] in free_techniques:
            free_techniques.remove(t["id"])
            continue
        tech = ruleset.techniques.get(t["id"])
        if tech:
            spent += sum(technique_cost(tech, r) for r in range(1, t.get("rank", 1) + 1))
    return spent
