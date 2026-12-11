"""Dice notation, advantage and disadvantage, and a reproducible roller.

Notation: ``NdM`` with optional ``khK``/``klK`` (keep highest/lowest K) and ``+X``/``-X``,
for example ``1d20``, ``3d6+2``, ``4d6kh3``, ``2d20kl1``. ``{rank}`` placeholders are filled by the
caller before parsing (techniques use ``{rank}d6``).

Every roll is made with ``random.Random(f"{seed}:{counter}")``: the same seed and counter always
give the same dice, so a campaign can be replayed and tests are deterministic.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

_DICE = re.compile(r"^\s*(\d*)d(\d+)(?:(kh|kl)(\d+))?\s*(?:([+-])\s*(\d+))?\s*$")
_FLAT = re.compile(r"^\s*([+-]?\d+)\s*$")


class DiceError(ValueError):
    """Malformed dice notation."""


@dataclass(frozen=True)
class DiceExpression:
    count: int
    sides: int
    keep: str | None = None  # "kh" or "kl"
    keep_n: int | None = None
    modifier: int = 0

    @classmethod
    def parse(cls, text: str) -> "DiceExpression":
        text = str(text)
        flat = _FLAT.match(text)
        if flat:
            return cls(0, 0, modifier=int(flat.group(1)))
        m = _DICE.match(text)
        if not m:
            raise DiceError(f"invalid dice notation '{text}' (expected e.g. 1d20, 3d6+2, 4d6kh3)")
        count = int(m.group(1) or 1)
        sides = int(m.group(2))
        if count < 1 or sides < 1:
            raise DiceError(f"invalid dice notation '{text}': need at least one die with one side")
        keep_n = int(m.group(4)) if m.group(3) else None
        if keep_n is not None and not 1 <= keep_n <= count:
            raise DiceError(f"invalid dice notation '{text}': cannot keep {keep_n} of {count} dice")
        modifier = int(m.group(6) or 0) * (-1 if m.group(5) == "-" else 1)
        return cls(count, sides, m.group(3), keep_n, modifier)

    def __str__(self) -> str:
        if self.count == 0:
            return str(self.modifier)
        text = f"{self.count}d{self.sides}"
        if self.keep:
            text += f"{self.keep}{self.keep_n}"
        if self.modifier:
            text += f"{self.modifier:+d}"
        return text

    @property
    def maximum(self) -> int:
        kept = self.keep_n if self.keep else self.count
        return kept * self.sides + self.modifier


@dataclass
class Roll:
    """The record of one roll: what was rolled, every die, which were kept, and the total."""

    expression: str
    dice: list[int]
    kept: list[int]
    modifier: int
    total: int
    reason: str = ""
    index: int = 0

    def to_dict(self) -> dict:
        data = {"dice": self.expression, "result": self.dice, "total": self.total}
        if sorted(self.kept) != sorted(self.dice):
            data["kept"] = self.kept
        if self.reason:
            data["reason"] = self.reason
        return data


def resolve_advantage(advantage: int | bool = 0, disadvantage: int | bool = 0) -> str | None:
    """Classic rule: sources don't stack, and advantage plus disadvantage cancel out.

    Returns ``"advantage"``, ``"disadvantage"`` or ``None``.
    """
    adv, dis = bool(advantage), bool(disadvantage)
    if adv and not dis:
        return "advantage"
    if dis and not adv:
        return "disadvantage"
    return None


@dataclass
class DiceRoller:
    """Seeded roller. ``counter`` advances by one per roll; persist it to resume a campaign."""

    seed: int = 0
    counter: int = 0
    history: list[Roll] = field(default_factory=list)

    def _rng(self) -> random.Random:
        rng = random.Random(f"{self.seed}:{self.counter}")
        self.counter += 1
        return rng

    def roll(self, expression: "str | DiceExpression", reason: str = "") -> Roll:
        expr = expression if isinstance(expression, DiceExpression) else DiceExpression.parse(expression)
        index = self.counter
        rng = self._rng()
        dice = [rng.randint(1, expr.sides) for _ in range(expr.count)]
        if expr.keep == "kh":
            kept = sorted(dice, reverse=True)[: expr.keep_n]
        elif expr.keep == "kl":
            kept = sorted(dice)[: expr.keep_n]
        else:
            kept = list(dice)
        roll = Roll(str(expr), dice, kept, expr.modifier, sum(kept) + expr.modifier, reason, index)
        self.history.append(roll)
        return roll

    def take_history(self) -> list[Roll]:
        """Returns and clears the rolls made since the last call (used to log one action)."""
        rolls, self.history = self.history, []
        return rolls


class ScriptedRoller(DiceRoller):
    """A roller that returns fixed die faces, for tests and for replaying physical dice.

    ``faces`` is consumed one die at a time; once empty it falls back to the seeded RNG.
    """

    def __init__(self, faces=(), seed: int = 0):
        super().__init__(seed=seed)
        self.faces = list(faces)

    def roll(self, expression: "str | DiceExpression", reason: str = "") -> Roll:
        expr = expression if isinstance(expression, DiceExpression) else DiceExpression.parse(expression)
        if not self.faces or expr.count == 0:
            return super().roll(expr, reason)
        index = self.counter
        self.counter += 1
        dice = []
        for _ in range(expr.count):
            if self.faces:
                face = self.faces.pop(0)
                if not 1 <= face <= expr.sides:
                    raise DiceError(f"scripted face {face} is not on a d{expr.sides}")
                dice.append(face)
            else:
                dice.append(random.Random(f"{self.seed}:{index}:{len(dice)}").randint(1, expr.sides))
        if expr.keep == "kh":
            kept = sorted(dice, reverse=True)[: expr.keep_n]
        elif expr.keep == "kl":
            kept = sorted(dice)[: expr.keep_n]
        else:
            kept = list(dice)
        roll = Roll(str(expr), dice, kept, expr.modifier, sum(kept) + expr.modifier, reason, index)
        self.history.append(roll)
        return roll
