import json
from pathlib import Path

import pytest

from homebrew_rules import NeedsRuling, NotFound, Ruleset
from homebrew_rules.ruleset import DEFAULT_DATA_DIR, DEFAULT_SETTINGS_DIR

from conftest import FIXTURE_SETTINGS


def data_roots():
    """core/data, every settings/<s>/data and the test settings' data folders."""
    return [DEFAULT_DATA_DIR, *sorted(DEFAULT_SETTINGS_DIR.glob("*/data")), *sorted(FIXTURE_SETTINGS.glob("*/data"))]


def test_lists_come_from_data(rules):
    abilities = json.loads((DEFAULT_DATA_DIR / "abilities.json").read_text())
    skills = json.loads((DEFAULT_DATA_DIR / "skills.json").read_text())
    assert list(rules.abilities) == [a["id"] for a in abilities]
    assert set(rules.skills) == {s["id"] for s in skills}
    assert rules.schools == [s["id"].split(".")[1] for s in skills if s["id"].startswith("magic.")]


def test_extra_skill_in_data_needs_no_code(tmp_path, make):
    data = tmp_path / "data"
    import shutil
    shutil.copytree(DEFAULT_DATA_DIR, data)
    skills = json.loads((data / "skills.json").read_text())
    skills.append({"id": "sailing", "name": "Sailing", "category": "misc", "ability": "wisdom", "level0_allowed": True})
    (data / "skills.json").write_text(json.dumps(skills))
    rs = Ruleset(data, setting="Elerin")
    sailor = make(ruleset=rs, skills={"sailing": 2}, abilities={"wisdom": 14})
    assert sailor.skill_level("Sailing") == 2
    assert rs.skill("sailing").ability == "wisdom"


@pytest.mark.parametrize("query,expected", [
    ("stealth", "stealth"), ("Stealth", "stealth"), ("Swordsmanship", "melee_fight.swords"),
    ("Evocation", "magic.evocation"), ("Magic (Evocation)", "magic.evocation"), ("Performance (flute)", "performance.flute"),
    ("WillPower", "willpower"), ("Mace", "melee_fight.maces")])
def test_skill_lookup_by_id_name_or_alias(rules, query, expected):
    assert rules.skill(query).id == expected


def test_unlisted_specialisation_inherits_family(rules):
    sk = rules.skill("melee_fight.daggers")
    assert sk.ability == "strength" and sk.family == "melee_fight" and not sk.level0_allowed
    assert rules.skill("Performance (lute)").id == "performance.lute"


def test_unknown_names_suggest_alternatives(rules):
    with pytest.raises(NotFound) as err:
        rules.skill("Stelth")
    assert "Stealth" in err.value.details["did_you_mean"] or "stealth" in err.value.details["did_you_mean"]
    with pytest.raises(NotFound) as err:
        rules.spell("Fireballl")
    assert "Fireball" in err.value.message


def test_core_formulas(rules):
    assert rules.modifier(15) == 2 and rules.modifier(9) == -1 and rules.modifier(0) == -5
    assert rules.evaluate("ability_xp_cost", new_value=14) == 2800
    assert rules.evaluate("skill_xp_cost", new_level=3) == 300
    assert rules.evaluate("spell_cast_dc", level=3) == 13
    assert rules.evaluate("untrained_penalty") == -5
    assert rules.evaluate("long_rest") == 8


def test_undefined_rules_are_refused(tmp_path):
    rs = Ruleset(setting="Elerin", house_rules={"overrides": {"mechanics": [
        {"id": "hp_max", "status": "undefined", "open_question": "test question"}]}})
    with pytest.raises(NeedsRuling) as err:
        rs.evaluate("hp_max", constitution=10, vitality=1)
    assert err.value.to_dict()["open_question"] == "test question"


def test_house_rules_override_formulas():
    rs = Ruleset(setting="Elerin", house_rules={"overrides": {"mechanics": [
        {"id": "ability_xp_cost", "formula": "300 * new_value"}]}})
    assert rs.evaluate("ability_xp_cost", new_value=10) == 3000


def test_items_come_from_core_plus_setting(rules):
    assert rules.item("dagger").damage == "1d4"
    assert rules.item("Leather armor").armor_bonus == 2
    other = Ruleset(setting="Nowhere")
    assert other.item("dagger") and any("Nowhere" in w for w in other.warnings)


def test_setting_data_adds_overrides_and_removes(example, rules):
    assert example.setting_data_dir.name == "data"
    assert example.item("club").status == "undefined"            # added
    assert example.item("sword").damage == "1d10"                # overridden (core: 1d8)
    assert rules.item("sword").damage != "1d10"
    assert example.try_item("flute") is None and rules.try_item("flute")    # removed
    assert "frogfolk" in example.species and "human" not in example.species
    assert example.origin("items", "sword") == "setting" and example.origin("items", "dagger") == "core"


def test_setting_spells_are_layered(example):
    cat = example.spells
    assert "Frost Spark" in cat.names() and "Fireball" not in cat.names()
    assert "Mage Light" in cat.names()
    assert cat.is_setting_spell("frost spark") and not cat.is_setting_spell("mage light")
    with pytest.raises(NotFound):
        example.spell("fireball")


def test_setting_folder_name_is_case_insensitive():
    assert Ruleset(setting="elerin").setting_data_dir == Ruleset(setting="Elerin").setting_data_dir is not None
    assert "kasun" in Ruleset(setting="elerin").species
    assert "kasun" not in Ruleset().species


def test_unknown_removal_kind_warns(tmp_path):
    (tmp_path / "X" / "data").mkdir(parents=True)
    (tmp_path / "X" / "data" / "setting.json").write_text(json.dumps({"remove": {"dragons": ["a"]}}))
    rs = Ruleset(setting="X", settings_dir=tmp_path)
    assert any("dragons" in w for w in rs.warnings)


def test_packages_are_not_applied_yet():
    rs = Ruleset(setting="Elerin", packages=["horror_system"])
    assert any("horror_system" in w for w in rs.warnings)
    assert rs.skill("willpower").starts_at == 0


def test_all_data_matches_its_schemas():
    jsonschema = pytest.importorskip("jsonschema")
    referencing = pytest.importorskip("referencing")
    schemas_dir = DEFAULT_DATA_DIR.parent / "schemas"
    schemas = {p.name: json.loads(p.read_text()) for p in schemas_dir.glob("*.json")}
    registry = referencing.Registry().with_resources(
        (s["$id"], referencing.Resource.from_contents(s)) for s in schemas.values())

    def check(schema, obj, where):
        errors = list(jsonschema.Draft202012Validator(schemas[schema], registry=registry).iter_errors(obj))
        assert not errors, f"{where}: {errors[0].message}"

    def load(rel):
        return json.loads((DEFAULT_DATA_DIR / rel).read_text())

    for name, schema in [("abilities.json", "ability"), ("mechanics.json", "mechanic"), ("skills.json", "skill"),
                         ("techniques.json", "technique"), ("conditions.json", "condition")]:
        for obj in load(name):
            check(f"{schema}.schema.json", obj, f"{name}:{obj['id']}")
    for obj in load("items.json"):
        check("item.schema.json", obj, f"items.json:{obj['id']}")
    for root in data_roots():
        for name, schema in [("abilities.json", "ability"), ("mechanics.json", "mechanic"), ("skills.json", "skill"),
                             ("techniques.json", "technique"), ("conditions.json", "condition"), ("items.json", "item")]:
            if root != DEFAULT_DATA_DIR and (root / name).is_file():
                for obj in json.loads((root / name).read_text()):
                    check(f"{schema}.schema.json", obj, f"{root}/{name}:{obj['id']}")
        for p in (root / "spells").glob("*.json"):
            for obj in json.loads(p.read_text()):
                check("spell.schema.json", obj, f"{p}:{obj['id']}")
        for folder, schema in [("species", "species"), ("creatures", "creature"), ("packages", "package")]:
            for p in (root / folder).glob("*.json"):
                check(f"{schema}.schema.json", json.loads(p.read_text()), str(p))
        if (root / "setting.json").is_file():
            check("setting_data.schema.json", json.loads((root / "setting.json").read_text()), str(root))


def test_cross_references(rules):
    for sk in rules.skills.values():
        assert sk.ability in rules.abilities, sk.id
    for spell in rules.spells.all():
        assert f"magic.{spell['school']}" in rules.skills
        if "save" in spell:
            assert rules.try_skill(spell["save"]["skill"]) is not None
        for c in spell.get("applies", []):
            assert c in rules.conditions
    for item in rules.items.values():
        if item.skill:
            assert item.skill in rules.skills, item.id
