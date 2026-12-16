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
