import pytest

from homebrew_rules import DiceExpression, DiceRoller, Formula, FormulaError, ScriptedRoller, resolve_advantage
from homebrew_rules.dice import DiceError


def test_formula_arithmetic_and_functions():
    assert Formula("(8 + mod(constitution)) * vitality").evaluate(
        {"constitution": 15, "vitality": 3}, {"mod": lambda v: (v - 10) // 2}) == 30
    assert Formula("floor((value - 10) / 2)").evaluate({"value": 9}) == -1
    assert Formula("0 - constitution").evaluate({"constitution": 12}) == -12
    assert Formula("-5").evaluate() == -5
    assert isinstance(Formula("10 / 2").evaluate(), int)


@pytest.mark.parametrize("expr", ["__import__('os')", "a.b", "lambda: 1", "[1, 2]", "'text'", "x if y else z",
                                  "f(x=1)", "1 < 2"])
def test_formula_rejects_anything_but_arithmetic(expr):
    with pytest.raises(FormulaError):
        Formula(expr)


def test_formula_missing_input_and_unknown_function():
    with pytest.raises(FormulaError, match="missing input 'vitality'"):
        Formula("vitality * 2").evaluate({})
    with pytest.raises(FormulaError, match="unknown function"):
        Formula("open(1)").evaluate()


@pytest.mark.parametrize("text,count,sides,keep,keep_n,mod", [
    ("1d20", 1, 20, None, None, 0), ("d6", 1, 6, None, None, 0), ("3d6+2", 3, 6, None, None, 2),
    ("4d6kh3", 4, 6, "kh", 3, 0), ("2d20kl1", 2, 20, "kl", 1, 0), ("2d8-1", 2, 8, None, None, -1),
    ("5", 0, 0, None, None, 5)])
def test_dice_parse(text, count, sides, keep, keep_n, mod):
    e = DiceExpression.parse(text)
    assert (e.count, e.sides, e.keep, e.keep_n, e.modifier) == (count, sides, keep, keep_n, mod)


@pytest.mark.parametrize("text", ["", "d", "1d0", "0d6", "3d6kh4", "2x6", "1d20+"])
def test_dice_parse_rejects(text):
    with pytest.raises(DiceError):
        DiceExpression.parse(text)


def test_rolls_are_reproducible_and_in_range():
    a = [DiceRoller(seed=42).roll("3d6").dice for _ in range(1)]
    r1, r2 = DiceRoller(seed=42), DiceRoller(seed=42)
    seq1 = [r1.roll("1d20").total for _ in range(50)]
    seq2 = [r2.roll("1d20").total for _ in range(50)]
    assert seq1 == seq2 and a
    assert all(1 <= v <= 20 for v in seq1)
    resumed = DiceRoller(seed=42, counter=10)
    assert resumed.roll("1d20").total == seq1[10]


def test_keep_highest_and_lowest():
    roll = ScriptedRoller([2, 6, 4, 5]).roll("4d6kh3")
    assert roll.kept == [6, 5, 4] and roll.total == 15
    roll = ScriptedRoller([17, 3]).roll("2d20kl1")
    assert roll.total == 3


def test_advantage_is_classic():
    assert resolve_advantage(True, False) == "advantage"
    assert resolve_advantage(False, True) == "disadvantage"
    assert resolve_advantage(True, True) is None
    assert resolve_advantage(3, 0) == "advantage"  # several sources do not stack
    assert resolve_advantage() is None


def test_scripted_roller_rejects_impossible_faces():
    with pytest.raises(DiceError):
        ScriptedRoller([7]).roll("1d6")
