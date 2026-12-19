"""Tests for the data editor's file layer: python -m pytest Homebrew/tools/data_editor"""
import json
import shutil
from pathlib import Path

import pytest

from editor import Store

CORE = Path(__file__).resolve().parents[2] / "core"


@pytest.fixture
def store(tmp_path):
    (tmp_path / "core").mkdir()
    shutil.copytree(CORE / "schemas", tmp_path / "core" / "schemas")
    shutil.copytree(CORE / "homebrew_rules", tmp_path / "core" / "homebrew_rules")
    data = tmp_path / "core" / "data"
    (data / "spells").mkdir(parents=True)
    (data / "species").mkdir()
    (data / "items.json").write_text(json.dumps([
        {"id": "sword", "name": "Sword", "kind": "weapon", "damage": "1d8"},
        {"id": "flute", "name": "Flute", "kind": "tool"}]))
    (data / "species" / "human.json").write_text(json.dumps({"id": "human", "name": "Human"}))
    (tmp_path / "settings" / "Test" / "data").mkdir(parents=True)
    return Store(tmp_path)


def read(store, rel):
    return json.loads((store.root / rel).read_text())


def test_catalog_layers_and_overrides(store):
    store.save("items", {"id": "sword", "name": "Sword", "kind": "weapon", "damage": "1d10"}, "Test")
    rows = {(r["id"], r["layer"]): r for r in store.catalog("Test")["items"]}
    assert rows[("sword", "core")]["overridden"] and rows[("sword", "setting")]["overrides"]
    assert read(store, "core/data/items.json")[0]["damage"] == "1d8"          # core untouched


def test_edit_in_place_and_backup(store):
    store.save("items", {"id": "sword", "name": "Long sword", "kind": "weapon"}, None, "core/data/items.json", 0)
    assert read(store, "core/data/items.json")[0]["name"] == "Long sword"
    backups = list((store.backup_root).rglob("items.json"))
    assert backups and json.loads(backups[0].read_text())[0]["name"] == "Sword"


def test_duplicate_id_refused(store):
    with pytest.raises(ValueError):
        store.save("items", {"id": "flute", "name": "Other", "kind": "tool"}, None)


def test_folder_entry_follows_its_id(store):
    store.save("species", {"id": "people", "name": "People"}, None, "core/data/species/human.json")
    assert (store.data_dir / "species" / "people.json").is_file()
    assert not (store.data_dir / "species" / "human.json").exists()


def test_spell_moves_with_its_school(store):
    spell = {"id": "spark", "name": "Spark", "school": "evocation", "level": 0, "mp": 1,
             "casting_time": {"unit": "action"}, "range": {"kind": "self"}, "effect": "Zap."}
    loc = store.save("spells", spell, "Test")
    assert loc["file"] == "settings/Test/data/spells/evocation.json"
    loc = store.save("spells", {**spell, "school": "illusion"}, "Test", loc["file"], loc["index"])
    assert loc["file"].endswith("illusion.json")
    assert read(store, "settings/Test/data/spells/evocation.json") == []


def test_hide_and_show_in_setting(store):
    store.set_removed("Test", "items", "flute", True)
    assert read(store, "settings/Test/data/setting.json")["remove"] == {"items": ["flute"]}
    assert [r for r in store.catalog("Test")["items"] if r["id"] == "flute"][0]["removed"]
    store.set_removed("Test", "items", "flute", False)
    assert read(store, "settings/Test/data/setting.json")["remove"] == {}


def test_delete_and_path_guard(store):
    store.delete("core/data/items.json", 1)
    assert [i["id"] for i in read(store, "core/data/items.json")] == ["sword"]
    with pytest.raises(PermissionError):
        store.resolve("core/schemas/item.schema.json")
    with pytest.raises(PermissionError):
        store.resolve("../../etc/passwd.json")


def test_lore_kinds_and_calendar(store):
    (store.settings_dir / "Test" / "Test.calendar.json").write_text(json.dumps(
        {"months": ["A"], "month_len": {"A": 30}, "weekdays": ["D1"]}))
    cat = store.catalog("Test")
    assert cat["calendar"][0]["name"] == "Test calendar"
    loc = store.save("calendar", {"months": ["A", "B"], "month_len": {"A": 30, "B": 5}, "weekdays": ["D1"]},
                     "Test", cat["calendar"][0]["file"])
    assert loc["file"] == "settings/Test/Test.calendar.json"
    assert read(store, loc["file"])["month_len"]["B"] == 5
    deity = {"id": "wolf", "name": "The Wolf", "kind": "spirit"}
    assert store.validate("deities", deity) is None
    loc = store.save("deities", deity, "Test")
    assert loc["file"] == "settings/Test/data/deities/wolf.json"
    with pytest.raises(ValueError):          # lore is not removable through setting.json
        store.set_removed("Test", "deities", "wolf", True)
    with pytest.raises(ValueError):          # a calendar needs a setting
        store.save("calendar", {"months": [], "month_len": {}, "weekdays": []}, None)


def test_tree_kinds_have_schemas():
    from editor import KINDS, TREE
    real = Store(Path(__file__).resolve().parents[2])
    def walk(n):
        if n["kind"]:
            assert n["kind"] in KINDS and real.schema(n["kind"]) is not None, n["key"]
        for c in n["children"]:
            walk(c)
    for sec in TREE:
        for n in sec["nodes"]:
            walk(n)
    assert real.schema("intros") is not None


def test_nation_rows_carry_map_regions(store):
    folder = store.root / "settings" / "Test" / "data" / "nations"
    folder.mkdir()
    (folder / "aurelia.json").write_text(json.dumps({"id": "aurelia", "name": "Aurelia", "kind": "kingdom",
                                                     "map_regions": [3, 7]}))
    rows = store.catalog("Test")["nations"]
    assert rows[0]["map_regions"] == [3, 7]
    assert "map_regions" not in store.catalog("Test")["items"][0]


def test_world_files_refuse_paths_as_settings(store):
    for bad in ("../..", "..", "Test/../..", "Missing"):
        with pytest.raises(ValueError):
            store.world.world_dir(bad)


def test_resources_list_and_regions_intro_toc(store):
    from editor import TREE
    iron = {"id": "iron_ore", "name": "Iron ore", "kind": "deposit", "category": "metal",
            "occurrence": {"other_biomes": 1, "terrain": {"hills": 3, "mountains": 3}},
            "frequency": 0.6, "yields": {"iron_ore": 2000}}
    store.save("resources", iron, None)
    assert read(store, "core/data/resources.json")[0]["id"] == "iron_ore"
    rows = store.catalog(None)["resources"]
    assert rows[0]["id"] == "iron_ore" and not rows[0].get("error")
    if store.validation_available():
        assert store.validate("resources", iron) is None
        assert store.validate("resources", {**iron, "occurrence": {"terrain": {"volcano": 2}}}) is not None
    nodes = {}
    def walk(n):
        nodes[n["key"]] = n
        for c in n["children"]:
            walk(c)
    for sec in TREE:
        for n in sec["nodes"]:
            walk(n)
    assert "resources" in [c["key"] for c in nodes["regions"]["children"]]
    assert nodes["regions"]["toc"] == ["resources"]


def test_name_lists_and_generated_names(store):
    from editor import TREE
    towns = ["Ashford", "Ashbury", "Bradford", "Bramley", "Burford", "Cranbury", "Dunford", "Elmbury", "Fairford",
             "Glenbury", "Hartford", "Henley", "Kingsbury", "Milford", "Newbury", "Oakley", "Salford", "Westbury"]
    girls = ["Alice", "Agnes", "Beatrice", "Edith", "Eleanor", "Emma", "Florence", "Grace", "Mabel", "Matilda"]
    store.save("name_lists", {"id": "townish", "name": "Townish", "lists": {"settlement": towns, "female": girls}}, None)
    assert read(store, "core/data/name_lists/townish.json")["lists"]["settlement"][0] == "Ashford"
    store.save("species", {"id": "hob", "name": "Hob", "naming": {"lists": ["townish"]}}, "Test")
    assert store.catalog("Test")["species"][-1]["naming_lists"] == ["townish"]
    if store.validation_available():
        assert store.validate("name_lists", {"id": "townish", "name": "T", "lists": {"river": ["Avon"]}}) is None
        assert store.validate("species", {"id": "hob", "name": "Hob", "naming": {"lists": "townish"}}) is not None

    r = store.generate_names("Test", "settlement", 5, 1, species={"id": "hob"})      # unsaved form: merged with the file
    assert len(r["names"]) == 5 and "person" in r["kinds"] and r["lists"] == ["townish"]
    r = store.generate_names(None, "settlement", 3, 1, name_list={"id": "townish", "lists": {"settlement": towns[:12]}})
    assert len(r["names"]) == 3
    assert "error" in store.generate_names(None, "surname", 3, 1, lists=["townish"])
    assert "name_lists" in [n["key"] for sec in TREE for n in sec["nodes"]]


def test_domain_regions_named_by_main_species(store):
    towns = ["Ashford", "Ashbury", "Bradford", "Bramley", "Burford", "Cranbury", "Dunford", "Elmbury", "Fairford",
             "Glenbury", "Hartford", "Henley", "Kingsbury", "Milford", "Newbury", "Oakley", "Salford", "Westbury"]
    store.save("name_lists", {"id": "townish", "name": "Townish", "lists": {"settlement": towns}}, None)
    store.save("species", {"id": "hob", "name": "Hob", "naming": {"lists": ["townish"]}}, "Test")
    nation = {"id": "hobland", "name": "Hobland", "kind": "domain", "government": "Kingdom",
              "main_species": "hob", "map_regions": [3, 7, 9]}
    store.save("nations", nation, "Test")
    if store.validation_available():
        assert store.validate("nations", {**nation, "kind": "kingdom"}) is not None     # one kind for every state
    store.save("regions", {"id": "old_shire", "name": "Old Shire", "nation": "hobland", "map_regions": [7]}, "Test")
    summary = {"regions": [{"map_region": 3, "terrain": "hills, temperate grassland", "climate": "cool, wet"},
                           {"map_region": 7}, {"map_region": 9}]}
    r = store.name_domain_regions("Test", nation, summary)
    assert [c["map_region"] for c in r["created"]] == [3, 9] and r["kept"] == [{"id": "old_shire", "map_region": 7}]
    made = {c["map_region"]: read(store, f"settings/Test/data/regions/{c['id']}.json") for c in r["created"]}
    assert made[3]["nation"] == "hobland" and made[3]["map_regions"] == [3] and made[3]["terrain"].startswith("hills")
    assert made[3]["name"] != made[9]["name"] and "Old Shire" not in (made[3]["name"], made[9]["name"])
    again = store.name_domain_regions("Test", nation, summary)                      # names are kept on a new run
    assert again["created"] == [] and len(again["kept"]) == 3
    with pytest.raises(FileNotFoundError):
        store.generate_domain("Test", "hobland")        # no saved world in this setting
