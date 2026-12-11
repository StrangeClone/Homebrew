import pytest

from homebrew_rules import (InvalidAction, advance_ability, advance_skill, award_xp, learn_technique,
                            requirement_failures, xp_spent)


def test_skill_costs_100_times_new_level(make):
    c = make(skills={"stealth": 1}, xp={"available": 550})
    p = advance_skill(c, "stealth")
    assert (p.new_value, p.cost, p.xp_left) == (2, 200, 350)
    p = advance_skill(c, "Stealth")
    assert (p.new_value, p.cost, p.xp_left) == (3, 300, 50)
    assert c.sheet.skills["stealth"] == 3


def test_cannot_overspend(make):
    c = make(skills={"stealth": 1}, xp={"available": 150})
    with pytest.raises(InvalidAction, match="needs 200"):
        advance_skill(c, "stealth")
    assert c.sheet.skills["stealth"] == 1 and c.sheet.xp["available"] == 150


def test_ability_costs_200_times_new_score(make):
    c = make(abilities={"strength": 13}, xp={"available": 3000})
    p = advance_ability(c, "STR")
    assert (p.new_value, p.cost, p.xp_left) == (14, 2800, 200)


def test_vitality_raise_grows_hp(make):
    c = make(abilities={"constitution": 14}, xp={"available": 200})
    assert c.hp_max == 10
    advance_skill(c, "vitality")
    assert c.hp_max == 20


def test_ranked_technique_requirements_and_cost(make):
    c = make(skills={"stealth": 1}, xp={"available": 1000})
    p = learn_technique(c, "sneak_attack")
    assert (p.new_value, p.cost) == (1, 75)
    with pytest.raises(InvalidAction, match="stealth level 2"):
        learn_technique(c, "sneak_attack")
    advance_skill(c, "stealth")
    p = learn_technique(c, "Sneak Attack")
    assert (p.new_value, p.cost) == (2, 150)
    assert c.sheet.techniques == [{"id": "sneak_attack", "rank": 2}]


def test_distinct_technique_needs_a_choice(make):
    c = make(abilities={"intelligence": 13}, xp={"available": 500})
    with pytest.raises(InvalidAction, match="needs a choice"):
        learn_technique(c, "extra_language")
    learn_technique(c, "extra_language", "Taaz")
    with pytest.raises(InvalidAction, match="already"):
        learn_technique(c, "extra_language", "Taaz")
    dull = make(abilities={"intelligence": 12}, xp={"available": 500})
    assert requirement_failures(dull, {"ability": {"id": "intelligence", "min": 13}}) == ["intelligence 13 (has 12)"]


def test_award_and_xp_spent(make, rules):
    kasaa = make("kasaa")
    assert xp_spent(kasaa.sheet, rules) == 475  # matches 500 budget - 25 available on the sheet
    assert award_xp(kasaa, 100) == 125 and kasaa.sheet.xp["budget"] == 600
