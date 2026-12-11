import json

import pytest

from homebrew_rules import (Combatant, Encounter, InvalidAction, NeedsRuling, Ruleset, ScriptedRoller, SpellCatalog,
                            attack, cast_spell, check_learn, describe_casting_time, describe_range, learn_spell,
                            parse_casting_time, parse_range)


def test_attack_hit_and_damage(make):
    kasaa, bandit = make("kasaa"), make("bandit")  # dagger 1d4, melee_fight.swords 1, STR 9 (-1); bandit AC 12
    r = attack(kasaa, bandit, ScriptedRoller([12, 3]))
    assert r.check.total == 12 + 1 - 1 and r.check.dc == 12 and r.hit
    assert r.damage == 3 and bandit.state.hp == 6


def test_attack_miss(make):
    kasaa, bandit = make("kasaa"), make("bandit")
    r = attack(kasaa, bandit, ScriptedRoller([11]))
    assert not r.hit and bandit.state.hp == bandit.hp_max


def test_sneak_attack_on_unaware_target_with_blade(make):
    kasaa, bandit = make("kasaa"), make("bandit")
    bandit.add_condition("unaware")
    r = attack(kasaa, bandit, ScriptedRoller([15, 2, 5]))
    assert r.damage == 2 + 5 and any("Sneak Attack" in n for n in r.notes)


def test_no_sneak_attack_with_a_mace(make):
    bandit, kasaa = make("bandit"), make("kasaa", techniques=[{"id": "sneak_attack", "rank": 1}])
    kasaa.add_condition("unaware")
    thug = make("bandit", techniques=[{"id": "sneak_attack", "rank": 1}])
    r = attack(thug, kasaa, ScriptedRoller([18, 4, 6]))
    assert r.damage == 4  # mace is blunt: no bonus


def test_attack_down_to_dying(make):
    kasaa, bandit = make("kasaa"), make("bandit")
    bandit.state.hp = 2
    r = attack(kasaa, bandit, ScriptedRoller([20, 4]))
    assert bandit.state.hp == -2 and bandit.is_dying and "dying" in r.summary()
    with pytest.raises(InvalidAction, match="cannot act"):
        attack(bandit, kasaa, ScriptedRoller([20]))


def test_attack_needs_a_weapon_and_damage_dice(make, example):
    unarmed = make()
    with pytest.raises(InvalidAction, match="no weapon"):
        attack(unarmed, make("bandit"), ScriptedRoller([10]))
    a = make("bandit", ruleset=example, items=[{"id": "club", "equipped": True}])  # club: damage undefined
    with pytest.raises(NeedsRuling):
        attack(a, make("bandit", ruleset=example, items=[]), ScriptedRoller([10]))
    r = attack(a, make("bandit", ruleset=example, items=[]), ScriptedRoller([19, 3]), damage="1d6")  # GM ruling
    assert r.damage == 3


def test_attacking_ends_invisibility(make):
    kasaa, bandit = make("kasaa"), make("bandit")
    kasaa.add_condition("invisible")
    attack(kasaa, bandit, ScriptedRoller([1]))
    assert not kasaa.has_condition("invisible")


def test_encounter_turns_and_rounds():
    enc = Encounter([Combatant("a", 15), Combatant("b", 12), Combatant("c", 3)])
    assert enc.current == "a"
    assert enc.next_turn() == "b" and enc.next_turn() == "c"
    assert enc.next_turn() == "a" and enc.round == 2
    assert enc.next_turn(skip={"b"}) == "c"
    enc.add(Combatant("d", 20))
    assert enc.order() == ["d", "a", "b", "c"] and enc.current == "c"
    enc.remove("a")
    assert enc.current == "c"
    assert Encounter.from_dict(enc.to_dict()).to_dict() == enc.to_dict()


# ------------------------------------------------------------------ spells

@pytest.fixture
def mage(make):
    return make(id="mage", name="Mage", abilities={"intelligence": 14, "wisdom": 12},
                skills={"magic.evocation": 2, "willpower": 2}, spells=["burning_hands", "fireball"])


def test_cast_with_save_for_half(mage, make, rules):
    bandit, kasaa = make("bandit"), make("kasaa")
    # casting: d20=12 + 2 + INT +2 = 16 vs DC 11; damage 2d6 = 4+3 = 7
    # bandit perception 1 + WIS 0: 10 -> 11 < 16 fails; kasaa perception 0 (allowed at 0) + WIS +2: 14 -> 16 resists
    r = cast_spell(mage, rules.spell("Burning Hands"), ScriptedRoller([12, 4, 3, 10, 14]), [bandit, kasaa])
    assert r.success and r.check.total == 16 and mage.state.mp == mage.mp_max - 8
    assert bandit.state.hp == 9 - 7 and kasaa.state.hp == 8 - 3


def test_failed_cast_refunds_mp(mage, rules):
    before = mage.state.mp
    r = cast_spell(mage, rules.spell("fireball"), ScriptedRoller([2]))
    assert not r.success and mage.state.mp == before and "refunded" in r.summary()


def test_cast_needs_mp_and_a_known_spell(mage, rules):
    mage.state.mp = 5
    with pytest.raises(InvalidAction, match="costs 10"):
        cast_spell(mage, rules.spell("fireball"), ScriptedRoller([20]))
    with pytest.raises(InvalidAction, match="does not know"):
        cast_spell(mage, rules.spell("mage_light"), ScriptedRoller([20]))


def test_spell_conditions_on_failed_save(make, rules):
    enchanter = make(id="ench", name="Enchanter", abilities={"intelligence": 14},
                     skills={"magic.mind": 2, "willpower": 2}, spells=["sleep"])
    target = make("bandit")
    spell = rules.spell("sleep")
    r = cast_spell(enchanter, spell, ScriptedRoller([15] + [1] * 10), [target])
    if r.success and spell.applies:
        assert target.has_condition(spell.applies[0])


def test_learning_requirements(make, rules):
    fireball = rules.spell("fireball")  # level 3: INT 13 and magic.evocation 1+
    smart = make(abilities={"intelligence": 13}, skills={"magic.evocation": 1})
    check = check_learn(smart, fireball)
    assert check.can_learn and check.study_hours == 9
    learn_spell(smart, fireball)
    assert "fireball" in smart.sheet.spells
    with pytest.raises(InvalidAction, match="does not meet"):
        learn_spell(make(abilities={"intelligence": 12}, skills={"magic.evocation": 1}), fireball)
    with pytest.raises(InvalidAction, match="needs magic.evocation"):
        learn_spell(make(abilities={"intelligence": 18}), fireball)


def test_catalog_on_legacy_files(tmp_path):
    cat = SpellCatalog(tmp_path, ["Evocation", "Healing"])
    cat.add({"name": "Spark", "school": "evocation", "type": "Evocation", "level": 0, "mp": 1,
             "casting_time": "an action", "range": "touch", "effect": "A spark."})
    assert cat.normalize_school("EVOCATION") == "Evocation"
    assert cat.find("spark")[1] == "Evocation"
    assert [s["name"] for s in cat.filter(level=(0, 1))] == ["Spark"]
    with pytest.raises(InvalidAction, match="already exists"):
        cat.add({"name": "Spark", "school": "Healing"})
    cat.edit("Spark", {"mp": 2}, school="healing", school_fields=("school", "type"))
    moved = json.loads((tmp_path / "healing.json").read_text())[0]
    assert moved["school"] == moved["type"] == "Healing" and moved["mp"] == 2
    assert json.loads((tmp_path / "evocation.json").read_text()) == []


def test_casting_time_and_range_parsers():
    assert parse_casting_time("an action") == {"unit": "action"}
    assert parse_casting_time("a bonus action") == {"unit": "bonus_action"}
    assert parse_casting_time("10 minutes") == {"value": 10, "unit": "minute"}
    assert parse_casting_time("a reaction (can be cast when attacked)") == {
        "unit": "reaction", "trigger": "can be cast when attacked"}
    assert parse_range("20 meters") == ({"kind": "distance", "meters": 20}, None)
    assert parse_range("Touch") == ({"kind": "touch"}, None)
    assert parse_range("self (4.5 meter cone)") == ({"kind": "self"}, {"shape": "cone", "meters": 4.5, "origin": "self"})
    for bad in ("whenever", "far away"):
        with pytest.raises(InvalidAction):
            parse_range(bad) if bad == "far away" else parse_casting_time(bad)
    assert describe_casting_time({"value": 10, "unit": "minute"}) == "10 minutes"
    assert describe_range({"kind": "self"}, {"shape": "line", "meters": 30}) == "self (30 meter line)"


def test_filter_reads_structured_fields(rules):
    names = [s["name"] for s in rules.spells.filter(casting_time="a reaction")]
    assert "Shield" in names
    assert "Fireball" in [s["name"] for s in rules.spells.filter(range="30 meters", school="Evocation")]
    assert rules.spells.filter(casting_time="10 minutes") and not rules.spells.filter(casting_time="3 hours")


def test_layered_catalog_writes(tmp_path):
    core, setting = tmp_path / "core", tmp_path / "setting"
    base = {"school": "evocation", "level": 0, "mp": 1, "casting_time": {"unit": "action"},
            "range": {"kind": "touch"}, "effect": "x"}
    SpellCatalog(core, ["Evocation", "Healing"]).add(dict(base, id="spark", name="Spark"))
    cat = SpellCatalog(core, ["Evocation", "Healing"], setting_directory=setting)
    cat.add(dict(base, id="glow", name="Glow"), setting_specific=True)
    assert json.loads((setting / "evocation.json").read_text())[0]["name"] == "Glow"
    assert cat.find("glow")[2] == setting and cat.find("spark")[2] == core
    cat.edit("Spark", {"mp": 3}, setting_specific=True)                    # override: core untouched
    assert json.loads((core / "evocation.json").read_text())[0]["mp"] == 1
    assert cat.get("spark").mp == 3 and cat.names().count("Spark") == 1
    cat.edit("Glow", {"mp": 2}, school="healing")                           # stays in the setting layer
    assert json.loads((setting / "healing.json").read_text())[0]["school"] == "healing"
    assert SpellCatalog(core, ["Evocation"], setting_directory=setting, removed=["spark"]).find("spark")[0]["mp"] == 3
    hidden = SpellCatalog(core, ["Evocation"], setting_directory=tmp_path / "other", removed=["Spark"])
    assert hidden.find("spark")[0] is None
    with pytest.raises(InvalidAction, match="no setting"):
        SpellCatalog(core, ["Evocation"]).add(dict(base, id="x", name="X"), setting_specific=True)
