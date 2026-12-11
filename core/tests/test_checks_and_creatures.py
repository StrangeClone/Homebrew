import json

import pytest

from homebrew_rules import (CreatureSheet, Creature, InvalidAction, ScriptedRoller, ability_check, roll_initiative,
                            skill_check, validate_generated_scores)
from conftest import CORE, SETTINGS


def test_skill_check_math(make):
    rogue = make(abilities={"dexterity": 15}, skills={"stealth": 2})
    r = skill_check(rogue, "stealth", ScriptedRoller([10]), dc=14)
    assert r.total == 10 + 2 + 2 and r.success and r.margin == 0  # equal to the DC succeeds


def test_one_below_dc_fails(make):
    r = skill_check(make(skills={"stealth": 1}), "stealth", ScriptedRoller([12]), dc=14)
    assert r.total == 13 and r.success is False


def test_untrained_penalty_only_for_skills_without_level_0(make):
    c = make(abilities={"dexterity": 10})
    acrobatics = skill_check(c, "acrobatics", ScriptedRoller([10]), dc=10)  # level0_allowed: false
    assert acrobatics.untrained and acrobatics.total == 5 and not acrobatics.success
    athletics = skill_check(c, "athletics", ScriptedRoller([10]), dc=10)  # level0_allowed: true
    assert not athletics.untrained and athletics.total == 10


def test_advantage_from_a_condition(make):
    c = make(skills={"stealth": 1})
    c.add_condition("invisible")
    r = skill_check(c, "stealth", ScriptedRoller([4, 15]), dc=10)
    assert r.advantage == "advantage" and r.roll.total == 15
    other = skill_check(c, "perception", ScriptedRoller([4, 15]))  # invisible only helps stealth
    assert other.advantage is None and other.roll.total == 4


def test_advantage_and_disadvantage_cancel(make):
    c = make(skills={"stealth": 1})
    c.add_condition("invisible")
    r = skill_check(c, "stealth", ScriptedRoller([4, 15]), disadvantage=True)
    assert r.advantage is None and r.roll.total == 4


def test_disadvantage_keeps_lower(make):
    r = skill_check(make(), "athletics", ScriptedRoller([18, 6]), disadvantage=True)
    assert r.roll.total == 6


def test_initiative_is_dex_and_ties_reroll_only_tied(make):
    a = make(id="a", name="A", abilities={"dexterity": 14})   # +2
    b = make(id="b", name="B", abilities={"dexterity": 14})   # +2
    c = make(id="c", name="C", abilities={"dexterity": 10})   # +0
    # first round: a 10+2, b 10+2, c 5; tie between a and b: a 3, b 3 (tie again); then a 9, b 4
    order = roll_initiative([a, b, c], ScriptedRoller([10, 10, 5, 3, 3, 9, 4]))
    assert [x.id for x in order] == ["a", "b", "c"]
    assert order[0].tiebreak == [5, 11] and order[2].tiebreak == []


def test_plain_ability_check(make):
    r = ability_check(make(abilities={"dexterity": 8}), "dexterity", ScriptedRoller([10]), dc=9)
    assert r.total == 9 and r.success


def test_derived_stats(make, rules):
    kasaa = make("kasaa")
    assert (kasaa.hp_max, kasaa.mp_max, kasaa.ac) == (8, 0, 12)  # no armor: 10 + DEX +2
    bandit = make("bandit")
    assert bandit.ac == 10 + 2 + 0  # leather +2, DEX 11
    mage = make(abilities={"wisdom": 12, "constitution": 15}, skills={"willpower": 5, "vitality": 3})
    assert (mage.hp_max, mage.mp_max) == (30, 55)  # the examples in basics.md


def test_vitality_starts_at_one(make):
    assert make().skill_level("vitality") == 1 and make().hp_max == 8


def test_drain_floors_at_zero_and_recovers_one_per_rest(make):
    c = make(abilities={"strength": 4})
    assert c.abilities.apply_drain("strength", 10) == 0
    assert c.abilities.modifier("strength") == -5
    assert c.abilities.recover() == {"strength": 1}
    assert c.abilities.score("strength") == 1


def test_dying_and_death(make):
    c = make(abilities={"constitution": 12})  # HP 9, dies at -12
    c.take_damage(9)
    assert c.state.hp == 0 and c.is_dying and c.has_condition("unconscious") and not c.can_act()
    c.take_damage(11)
    assert c.state.hp == -11 and not c.is_dead
    c.take_damage(1)
    assert c.is_dead and not c.is_dying
    with pytest.raises(InvalidAction):
        c.heal(5)


def test_healing_above_zero_ends_dying(make):
    c = make()
    c.take_damage(10)
    assert c.is_dying
    assert c.heal(5) == 5 and c.state.hp == 3
    assert not c.is_dying and c.can_act()
    assert c.heal(100) == 5 and c.state.hp == c.hp_max


def test_damage_wakes_a_sleeping_creature(make):
    c = make()
    c.add_condition("asleep")
    assert not c.can_act()
    c.take_damage(1)
    assert not c.has_condition("asleep")


def test_creation_scores(rules):
    good = {a: 10 for a in rules.abilities}
    validate_generated_scores(rules, good)
    with pytest.raises(InvalidAction):
        validate_generated_scores(rules, {**good, "strength": 2})
    with pytest.raises(InvalidAction):
        validate_generated_scores(rules, {k: v for k, v in good.items() if k != "charisma"})


def test_legacy_npc_conversion(rules):
    legacy = json.loads((CORE / "tests" / "fixtures" / "legacy" / "kasaa.json").read_text())
    sheet = CreatureSheet.from_legacy(legacy, rules)
    assert sheet.id == "kasaa"
    assert sheet.skills["melee_fight.swords"] == 1 and sheet.skills["performance.flute"] == 1
    assert {"id": "sneak_attack", "rank": 1} in sheet.techniques
    assert sheet.xp == {"available": 25} and sheet.species == "kasun"
    kasaa = Creature(sheet, None, rules)
    assert kasaa.hp_max == legacy["derived_stats"]["hp"]


def test_inventory(make):
    c = make()
    c.inventory.add("sword")
    c.inventory.add("Rope", 2)
    c.inventory.add("rope")
    assert c.inventory.find("rope").qty == 3
    c.inventory.equip("sword")
    c.inventory.add("chainmail")
    c.inventory.equip("Chainmail")
    assert c.inventory.equipped_weapon().id == "sword" and c.ac == 14
    c.inventory.remove("rope", 3)
    assert c.inventory.find("rope") is None
    with pytest.raises(InvalidAction):
        c.inventory.remove("torch")
    c.inventory.change_coins("silver", 5)
    with pytest.raises(InvalidAction):
        c.inventory.change_coins("silver", -6)
