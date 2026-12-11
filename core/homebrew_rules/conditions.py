"""Conditions (charmed, invisible, dying...) loaded from ``conditions.json``.

A condition's ``modifiers`` use hooks such as ``check.total``; ``when`` tags such as
``skill:stealth`` restrict where they apply.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Condition:
    id: str
    name: str
    summary: str = ""
    modifiers: tuple[dict, ...] = ()
    ends_on: tuple[str, ...] = ()
    status: str = "canonical"
    prevents_actions: bool = False

    @classmethod
    def from_dict(cls, data: dict) -> "Condition":
        return cls(data["id"], data["name"], data.get("summary", ""), tuple(data.get("modifiers", ())),
                   tuple(data.get("ends_on", ())), data.get("status", "canonical"),
                   bool(data.get("prevents_actions", False)))


@dataclass
class ActiveCondition:
    """A condition on a creature, with where it came from and when it ends (round number)."""

    id: str
    source: str = ""
    expires_round: int | None = None
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "ActiveCondition":
        data = dict(data)
        return cls(data.pop("id"), data.pop("source", ""), data.pop("expires_round", None), data)

    def to_dict(self) -> dict:
        data = {"id": self.id, **self.extra}
        if self.source:
            data["source"] = self.source
        if self.expires_round is not None:
            data["expires_round"] = self.expires_round
        return data


def tags_match(when, context: set[str]) -> bool:
    """Every tag in ``when`` must hold. ``weapon.tag:blade|ranged`` holds if any option holds."""
    for tag in when:
        if ":" in tag and "|" in tag:
            prefix, options = tag.split(":", 1)
            if not any(f"{prefix}:{o}" in context for o in options.split("|")):
                return False
        elif tag not in context:
            return False
    return True
