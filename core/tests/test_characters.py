import json

import pytest

from homebrew_rules import InvalidAction, Ruleset, schemas
from homebrew_rules.characters import (CreatureStore, derived_stats, export_markdown, from_legacy_file, merge_patch,
                                       normalize_sheet, spell_requirements)

from conftest import CORE


def test_old_format_input_is_converted(rules):
    sheet, warnings = normalize_sheet({
        "name": "Old Guard", "specie": "Human", "age": 40, "description": "Grumpy.", "available_xp": 10,
        "abilities": {"Strength": 14, "DEX": 12}, "skills": {"Swordsmanship": 2, "Juggling": 1},
        "techniques": ["Sneak Attack (75 XP): extra damage", "Flying kick"],
        "items": ["Sword — family heirloom", {"name": "Rope", "quantity": 2}], "spells": ["Fireball", "Raise Dead"],
        "incomplete": True}, rules, rules.spells)
    assert sheet["id"] == "old_guard" and sheet["kind"] == "npc" and sheet["species"] == "human"
    assert sheet["abilities"]["strength"] == 14 and sheet["abilities"]["wisdom"] == 10
    assert sheet["skills"] == {"melee_fight.swords": 2, "juggling": 1}
    assert sheet["techniques"] == [{"id": "sneak_attack", "rank": 1}] and "Flying kick" in sheet["notes"]
    assert sheet["items"][0] == {"id": "sword", "name": "Sword", "note": "family heirloom"}
    assert sheet["items"][1]["qty"] == 2
    assert sheet["spells"] == ["fireball", "raise_dead"]
    assert sheet["bio"] == {"age": 40, "description": "Grumpy."} and sheet["xp"] == {"available": 10}
    assert sheet["incomplete"] == ["marked incomplete"]
    assert "derived_stats" not in sheet and schemas.validate(sheet, "creature") is None
    text = " ".join(warnings)
    for word in ("juggling", "Flying kick", "Raise Dead", "wisdom"):
        assert word.lower() in text.lower()


def test_bad_input_is_refused(rules):
    with pytest.raises(InvalidAction, match="name"):
        normalize_sheet({"name": " "}, rules)
    with pytest.raises(InvalidAction, match="Invalid ability"):
        normalize_sheet({"name": "X", "abilities": {"luck": 3}}, rules)
    with pytest.raises(InvalidAction, match="kind"):
        normalize_sheet({"name": "X", "kind": "monster"}, rules)


def test_merge_patch_keeps_identity_and_merges_bio(rules):
    sheet, _ = normalize_sheet({"name": "Mira", "age": 30, "description": "Smith."}, rules)
    merged = merge_patch(sheet, {"name": "Other", "age": 31, "background": "Born in a forge.", "available_xp": 5})
    assert merged["name"] == "Mira" and merged["bio"] == {"age": 31, "description": "Smith.",
                                                          "background": "Born in a forge."}
    assert merged["xp"]["available"] == 5


def test_store_layers(tmp_path):
    core, setting = tmp_path / "core", tmp_path / "setting"
    store = CreatureStore(core, setting)
    rules = Ruleset()
    guard, _ = normalize_sheet({"name": "Guard", "kind": "template"}, rules)
    hero, _ = normalize_sheet({"name": "Hero", "kind": "pc"}, rules)
    assert store.save(guard).parent == core and store.save(hero).parent == setting
    assert store.find("GUARD")[0]["id"] == "guard" and store.origin(store.find("hero")[1]) == "setting"
    tough = dict(guard, abilities=dict(guard["abilities"], strength=16))
    store.save(tough, setting_specific=True)                    # setting override of a core template
    assert store.find("guard")[0]["abilities"]["strength"] == 16 and len(store.all()) == 2
    assert CreatureStore(core, None).find("guard")[0]["abilities"]["strength"] == 10
    assert CreatureStore(core, tmp_path / "x", removed=["Guard"]).find("guard")[0] is None
    with pytest.raises(InvalidAction, match="no working setting"):
        CreatureStore(core, None).save(hero)
    store.delete("hero")
    assert store.find("hero")[0] is None


def test_derived_stats_spells_and_markdown(rules):
    kasaa = rules.templates["kasaa"]
    assert derived_stats(kasaa, rules) == {"hp": 8, "mp": 0, "ac": 12}
    mage, _ = normalize_sheet({"name": "Mage", "abilities": {"intelligence": 14},
                               "skills": {"Evocation": 2}, "spells": ["Fireball", "Cure"]}, rules, rules.spells)
    evals = {e["spell"]: e for e in spell_requirements(mage, rules, rules.spells)}
    assert evals["Fireball"]["can_cast"] and not evals["Cure"]["has_school_skill"]
    md = export_markdown(kasaa, rules, rules.spells)
    assert "| Charisma | 18 | +4 |" in md and "Performance (flute)" in md and "Sneak Attack" in md
    assert "AC: 12" in md and "Small knife, equipped" in md


def test_legacy_kasaa_converts_to_the_stored_sheet(rules):
    legacy = json.loads((CORE / "tests" / "fixtures" / "legacy" / "kasaa.json").read_text())
    sheet, warnings = from_legacy_file(legacy, rules, rules.spells, kind="pc")
    stored = rules.templates["kasaa"]
    assert not warnings
    for key in ("abilities", "skills", "species"):
        assert sheet[key] == stored[key]
    assert sheet["bio"] == stored["bio"]


def test_every_stored_creature_matches_the_schema():
    for path in [*CORE.glob("data/creatures/*.json"), *CORE.parent.glob("settings/*/data/creatures/*.json")]:
        assert schemas.validate(json.loads(path.read_text()), "creature") is None, path
