import json

import pytest

from homebrew_rules import Campaign, InvalidAction, NotFound
from homebrew_rules.characters import normalize_sheet
from homebrew_rules.lookup import lookup


@pytest.fixture
def camp(tmp_path):
    c = Campaign.create(tmp_path / "camp", "test", "Elerin", party=["kasaa"], seed=7, description="A test campaign.", scenario="The party wakes up at a crossroads.",
                        clock={"year": 1200, "month": 1, "day": 1, "minute": 8 * 60})
    yield c
    c.close()


@pytest.mark.parametrize("kind,query,field,value", [
    ("skill", "Swordsmanship", "id", "melee_fight.swords"),
    ("skill", "acrobatics", "untrained", "allowed at -5"),
    ("spell", "fireball", "cast_dc", 13),
    ("spell", "Burning Hands", "range", "self (4.5 meter cone)"),
    ("item", "dagger", "damage", "1d4"),
    ("item", "Leather armor", "armor_bonus", 2),
    ("condition", "unconscious", "prevents_actions", True),
    ("rule", "Armor class", "formula", "10 + armor_bonus + mod(dexterity)"),
    ("technique", "sneak attack", "id", "sneak_attack"),
    ("creature", "bandit", "ac", 12),
    ("species", "Kasun", "id", "kasun"),
])
def test_lookup_kinds(rules, kind, query, field, value):
    out = lookup(rules, kind, query)
    assert out["ok"] and out[field] == value
    assert len(json.dumps(out)) < 2000


def test_lookup_errors_and_detail(rules):
    with pytest.raises(NotFound) as err:
        lookup(rules, "spell", "Fireballl")
    assert "Fireball" in err.value.details["did_you_mean"]
    with pytest.raises(InvalidAction):
        lookup(rules, "monster", "x")
    assert "effect" in lookup(rules, "spell", "fireball", detail=True)["detail"]


def test_add_creature_party_roll_and_validate(camp):
    sheet, _ = normalize_sheet({"name": "Tavi", "kind": "pc", "skills": {"Vitality": 1}}, camp.ruleset)
    r = camp.add_creature(sheet, join_party=True)
    assert r["ok"] and "tavi" in camp.meta["party"] and (camp.folder / "state" / "tavi.json").is_file()
    with pytest.raises(InvalidAction, match="already exists"):
        camp.add_creature(sheet)
    assert camp.join_party("tavi", leave=True)["party"] == ["kasaa"]
    r = camp.roll("1d6", "weather")
    assert r["rolls"][0]["dice"] == "1d6" and "weather" in r["summary"]
    assert camp.validate() == {"ok": True, "summary": "campaign is consistent"}
    state = camp.folder / "state" / "kasaa.json"
    data = json.loads(state.read_text())
    data["hp"] = 99
    state.write_text(json.dumps(data))
    problems = camp.validate()["problems"]
    assert any("above max" in p for p in problems) and any("log.jsonl" in p for p in problems)
    camp.undo()  # undo still works after validation
