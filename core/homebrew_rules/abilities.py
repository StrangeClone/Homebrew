"""Abilities: the list comes from ``abilities.json``; scores, modifiers and drain live here."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .errors import InvalidAction

if TYPE_CHECKING:  # pragma: no cover
    from .ruleset import Ruleset


@dataclass(frozen=True)
class Ability:
    id: str
    name: str
    abbr: str = ""
    summary: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Ability":
        return cls(data["id"], data["name"], data.get("abbr", ""), data.get("summary", ""))


@dataclass
class AbilityScores:
    """Sheet scores plus runtime drain. The effective score is ``base - drain``, floored at 0."""

    ruleset: "Ruleset"
    base: dict[str, int]
    drain: dict[str, int] = field(default_factory=dict)

    def score(self, ability: str) -> int:
        aid = self.ruleset.ability(ability).id
        return max(0, self.base.get(aid, 10) - self.drain.get(aid, 0))

    def modifier(self, ability: str) -> int:
        return self.ruleset.modifier(self.score(ability))

    def effective(self) -> dict[str, int]:
        return {aid: self.score(aid) for aid in self.ruleset.abilities}

    def apply_drain(self, ability: str, points: int) -> int:
        """Drains ``points`` (negative values restore). Returns the new effective score."""
        aid = self.ruleset.ability(ability).id
        current = self.drain.get(aid, 0)
        new = max(0, min(self.base.get(aid, 10), current + points))
        if new:
            self.drain[aid] = new
        else:
            self.drain.pop(aid, None)
        return self.score(aid)

    def recover(self) -> dict[str, int]:
        """Long-rest recovery: ``drain_recovery`` points per drained ability. Returns what was recovered."""
        amount = int(self.ruleset.evaluate("drain_recovery"))
        recovered = {}
        for aid in list(self.drain):
            before = self.drain[aid]
            self.apply_drain(aid, -amount)
            recovered[aid] = before - self.drain.get(aid, 0)
        return recovered


def validate_generated_scores(ruleset: "Ruleset", scores: dict[str, int]) -> None:
    """Checks a new sheet: every ability present, integer, and at least ``ability_score_min``."""
    minimum = int(ruleset.evaluate("ability_score_min"))
    unknown = set(scores) - set(ruleset.abilities)
    if unknown:
        raise InvalidAction(f"unknown abilities {sorted(unknown)}")
    for aid in ruleset.abilities:
        if aid not in scores:
            raise InvalidAction(f"missing ability score '{aid}'")
        value = scores[aid]
        if value != int(value) or value < minimum:
            raise InvalidAction(f"ability '{aid}' must be an integer of at least {minimum} at creation (got {value})")
