import unittest
import json
import os
import shutil
import tempfile
from pathlib import Path

import spellbook as sb


def _list(result):
    """List tools return a JSON array, or a plain message when nothing matches."""
    return json.loads(result) if result.startswith('[') else result

class CatalogSanityTests(unittest.TestCase):
    """
    Generic sanity tests for the spell catalog: the core spells (core/data/spells) and every setting's own
    spells (settings/<setting>/data/spells).
    These tests validate schema invariants and integrity regardless of how many spells are added or modified.
    """

    @classmethod
    def setUpClass(cls):
        cls.repo_root = Path(__file__).resolve().parents[2]
        cls.spells_dir = cls.repo_root / 'core' / 'data' / 'spells'
        cls.setting_spell_dirs = sorted(cls.repo_root.glob('settings/*/data/spells'))

    def test_schools_files_exist_and_are_valid_json(self):
        """All 8 canonical school files must exist in core and contain a valid JSON list."""
        for school in sb.schools:
            school_file = self.spells_dir / f"{school.lower()}.json"
            self.assertTrue(school_file.is_file(), f"Missing school file: {school_file}")
            with open(school_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self.assertIsInstance(data, list, f"{school_file.name} does not contain a JSON list")

    def test_no_redundant_or_deprecated_files_remain(self):
        """Ensure no legacy .md files or _spells.json exist in the spell folders."""
        for folder in [self.spells_dir, *self.setting_spell_dirs]:
            self.assertFalse((folder / '_spells.json').exists(), "_spells.json should be removed")
            md_files = list(folder.glob('*.md'))
            self.assertEqual(len(md_files), 0, f"Found deprecated .md files in spells dir: {md_files}")

    def test_spells_schema_and_invariants(self):
        """Every spell across all school files must conform to the spell schema and invariants."""
        total_spells = 0
        for folder in [self.spells_dir, *self.setting_spell_dirs]:
            seen_names = set()
            for school_file in sorted(folder.glob('*.json')):
                with open(school_file, 'r', encoding='utf-8') as f:
                    spells = json.load(f)
                for spell in spells:
                    total_spells += 1
                    name = spell.get('name')
                    self.assertIsInstance(name, str, f"Spell name must be a string: {spell}")
                    self.assertTrue(len(name.strip()) > 0, "Spell name cannot be empty")

                    # Name uniqueness invariant (inside one layer; a setting may override a core spell)
                    normalized_name = name.strip().lower().replace('_', ' ')
                    self.assertNotIn(normalized_name, seen_names, f"Duplicate spell name detected: '{name}'")
                    seen_names.add(normalized_name)

                    # School invariant: the file name is the school id
                    self.assertEqual(spell.get('school'), school_file.stem,
                                     f"Spell '{name}' in {school_file} has inconsistent school")

                    # Full structure (levels, MP, casting time, range...) from core/schemas/spell.schema.json
                    self.assertIsNone(sb._check_spell_schema(spell), f"Spell '{name}' in {school_file}")
        self.assertGreater(total_spells, 0, "Catalog should contain at least one spell")


class SpellbookFunctionalTests(unittest.TestCase):
    """
    Isolated functional tests for Spellbook MCP tools.
    Runs against a temporary spells directory to test server behaviors deterministically.
    """

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.temp_spells_dir = Path(self.temp_dir) / 'spells'
        self.temp_spells_dir.mkdir(parents=True, exist_ok=True)

        # Initialize all 8 school files as empty lists
        for school in sb.schools:
            with open(self.temp_spells_dir / f"{school.lower()}.json", 'w', encoding='utf-8') as f:
                json.dump([], f)

        # Redirect spellbook paths to temporary directory
        self.orig_rules_dir = sb.rules_directory
        self.orig_spells_dir = sb.spells_directory
        sb.rules_directory = Path(self.temp_dir)
        sb.spells_directory = self.temp_spells_dir

    def tearDown(self):
        sb.rules_directory = self.orig_rules_dir
        sb.spells_directory = self.orig_spells_dir
        shutil.rmtree(self.temp_dir)

    def test_get_magic_schools(self):
        """get_magic_schools must return the 8 canonical schools."""
        schools = _list(sb.get_magic_schools())
        self.assertEqual(len(schools), 8)
        self.assertIn('Evocation', schools)
        self.assertIn('Necromancy', schools)

    def test_add_spell_and_get_spell(self):
        """add_spell adds a valid spell to disk and get_spell retrieves it."""
        res = sb.add_spell(
            name="Arcane Flare",
            school="Evocation",
            level=1,
            mp=4,
            casting_time="an action",
            range="15 meters",
            effect="Fires a bright flare that dazzles targets."
        )
        self.assertEqual(res, "Spell saved correctly")

        # Verify disk persistence in evocation.json
        evoc_file = self.temp_spells_dir / "evocation.json"
        with open(evoc_file, 'r', encoding='utf-8') as f:
            spells = json.load(f)
        self.assertEqual(len(spells), 1)
        self.assertEqual(spells[0]['name'], "Arcane Flare")
        self.assertEqual(spells[0]['school'], "evocation")
        self.assertEqual(spells[0]['casting_time'], {"unit": "action"})
        self.assertEqual(spells[0]['range'], {"kind": "distance", "meters": 15})
        self.assertEqual(spells[0]['duration'], {"unit": "instant"})

        # Test get_spell exact name
        retrieved_raw = sb.get_spell("Arcane Flare")
        retrieved = json.loads(retrieved_raw)
        self.assertEqual(retrieved['name'], "Arcane Flare")
        self.assertEqual(retrieved['level'], 1)
        self.assertEqual(retrieved['source'], "core")

        # Test get_spell case-insensitive and snake_case lookup
        retrieved_snake = json.loads(sb.get_spell("arcane_flare"))
        self.assertEqual(retrieved_snake['name'], "Arcane Flare")

        # Test non-existent spell
        missing = sb.get_spell("Non Existent Spell")
        self.assertIn("could not find spell", missing)

    def test_add_spell_validation(self):
        """add_spell rejects invalid inputs and duplicate names."""
        # Invalid school
        self.assertIn("unrecognized school", sb.add_spell("Foo", "InvalidSchool", 1, 5, "action", "touch", "effect"))

        # Negative level
        self.assertIn("level must be non-negative", sb.add_spell("Foo", "Evocation", -1, 5, "action", "touch", "effect"))

        # Negative MP
        self.assertIn("magic points of the spell must be non-negative", sb.add_spell("Foo", "Evocation", 1, -5, "action", "touch", "effect"))

        # Add valid spell
        sb.add_spell("Unique Spell", "Abjuration", 1, 5, "action", "self", "Shields caster")

        # Duplicate spell
        self.assertIn("already exists", sb.add_spell("Unique Spell", "Abjuration", 2, 8, "action", "self", "duplicate"))

    def test_get_spell_by_filtering(self):
        """get_spell_by correctly filters by name, school, level, mp, casting_time, and range."""
        sb.add_spell("Fire Dart", "Evocation", 0, 1, "an action", "15 meters", "Small fire bolt")
        sb.add_spell("Firestorm", "Evocation", 5, 25, "an action", "60 meters", "Raining fire")
        sb.add_spell("Mind Spike", "Mind", 2, 8, "a bonus action", "15 meters", "Spikes thoughts")
        sb.add_spell("Lesser Heal", "Healing", 1, 4, "an action", "touch", "Restores 5 HP")

        # Filter by name substring
        self.assertEqual(sorted(_list(sb.get_spell_by(name="fire"))), ["Fire Dart", "Firestorm"])

        # Filter by school
        self.assertEqual(_list(sb.get_spell_by(school="Mind")), ["Mind Spike"])
        self.assertEqual(_list(sb.get_spell_by(school="mind")), ["Mind Spike"])

        # Filter by level exact and range
        self.assertEqual(_list(sb.get_spell_by(level=0)), ["Fire Dart"])
        self.assertEqual(sorted(_list(sb.get_spell_by(level=(1, 3)))), ["Lesser Heal", "Mind Spike"])

        # Filter by mp exact and range
        self.assertEqual(_list(sb.get_spell_by(mp=25)), ["Firestorm"])
        self.assertEqual(sorted(_list(sb.get_spell_by(mp=(1, 5)))), ["Fire Dart", "Lesser Heal"])

        # Filter by casting time
        self.assertEqual(_list(sb.get_spell_by(casting_time="a bonus action")), ["Mind Spike"])

        # Filter by range
        self.assertEqual(_list(sb.get_spell_by(range="touch")), ["Lesser Heal"])

        # No matches
        self.assertEqual(_list(sb.get_spell_by(name="nonexistent")), "No matching spells")

    def test_edit_spell_inplace_and_cross_school(self):
        """edit_spell updates fields and moves spell between school JSON files when school changes."""
        sb.add_spell("Shadow Step", "Illusion", 2, 10, "a bonus action", "self", "Teleport in shadow")

        # Edit fields within same school
        sb.edit_spell("Shadow Step", level=3, mp=12, effect="Teleport up to 15 meters in shadow")
        updated = json.loads(sb.get_spell("Shadow Step"))
        self.assertEqual(updated['level'], 3)
        self.assertEqual(updated['mp'], 12)
        self.assertEqual(updated['effect'], "Teleport up to 15 meters in shadow")
        self.assertEqual(updated['school'], "illusion")

        # Edit school to Alteration (cross-school transfer)
        sb.edit_spell("Shadow Step", school="Alteration")

        # Verify old school no longer has it
        with open(self.temp_spells_dir / "illusion.json", 'r', encoding='utf-8') as f:
            illusion_spells = json.load(f)
        self.assertEqual(len(illusion_spells), 0)

        # Verify new school has it
        with open(self.temp_spells_dir / "alteration.json", 'r', encoding='utf-8') as f:
            alteration_spells = json.load(f)
        self.assertEqual(len(alteration_spells), 1)
        self.assertEqual(alteration_spells[0]['name'], "Shadow Step")
        self.assertEqual(alteration_spells[0]['school'], "alteration")

    def test_add_spell_structured_options_and_text_errors(self):
        """Optional fields become structured data; text that can't be read is refused before writing."""
        res = sb.add_spell("Frost Cone", "Evocation", 2, 9, "an action", "self (6 meter cone)", "Cold blast",
                           summary="6 m cone, 3d6 cold, Perception for half.", damage="3d6", damage_type="cold",
                           save_skill="Perception", save_on_success="half", targets="creatures in area")
        self.assertEqual(res, "Spell saved correctly")
        spell = json.loads(sb.get_spell("frost cone"))
        self.assertEqual(spell['area'], {"shape": "cone", "meters": 6, "origin": "self"})
        self.assertEqual(spell['save'], {"skill": "perception", "dc": "caster_roll", "on_success": "half"})
        self.assertEqual(spell['damage'], {"dice": "3d6", "type": "cold"})
        self.assertIn("not understood", sb.add_spell("Bad", "Evocation", 1, 1, "whenever", "self", "x"))
        self.assertIn("not understood", sb.add_spell("Bad", "Evocation", 1, 1, "an action", "far", "x"))
        self.assertIn("invalid spell", sb.add_spell("Bad", "Evocation", 1, 1, "an action", "self", "x",
                                                    save_skill="perception", save_on_success="sometimes"))
        self.assertEqual(_list(sb.get_spell_by(name="bad")), "No matching spells")
        sb.edit_spell("Frost Cone", duration="1 minute (concentration)", range="10 meters")
        spell = json.loads(sb.get_spell("frost cone"))
        self.assertEqual(spell['duration'], {"value": 1, "unit": "minute", "concentration": True})
        self.assertEqual(spell['range'], {"kind": "distance", "meters": 10})


    def test_list_tools_return_one_json_array(self):
        sb.add_spell("Spark", "Evocation", 0, 1, "an action", "touch", "A spark")
        self.assertEqual(json.loads(sb.get_spell_by(name="spark")), ["Spark"])
        self.assertIn("Evocation", json.loads(sb.get_magic_schools()))
        self.assertEqual(sb.get_spell_by(name="nothing"), "No matching spells")

    def test_edit_spell_clears_optional_fields(self):
        sb.add_spell("Frost Cone", "Evocation", 2, 9, "an action", "self (6 meter cone)", "Cold blast",
                     summary="Cone of cold.", damage="3d6", damage_type="cold", save_skill="Perception",
                     save_on_success="half")
        sb.edit_spell("Frost Cone", damage_type="")
        self.assertEqual(json.loads(sb.get_spell("frost cone"))['damage'], {"dice": "3d6"})
        sb.edit_spell("Frost Cone", save_on_success="negates")
        self.assertEqual(json.loads(sb.get_spell("frost cone"))['save']['on_success'], "negates")
        self.assertEqual(sb.edit_spell("Frost Cone", summary="", clear=["save"]), "Spell edited")
        spell = json.loads(sb.get_spell("frost cone"))
        self.assertNotIn('summary', spell)
        self.assertNotIn('save', spell)
        self.assertEqual(spell['level'], 2)                                  # untouched
        sb.edit_spell("Frost Cone", range="20 meters")                       # no area in the new range
        self.assertNotIn('area', json.loads(sb.get_spell("frost cone")))
        self.assertIn("cannot be cleared", sb.edit_spell("Frost Cone", effect=""))
        self.assertIn("cannot clear", sb.edit_spell("Frost Cone", clear=["level"]))


class SettingSpellTests(unittest.TestCase):
    """Core spells are shared; a setting adds its own, overrides core spells and can hide them."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.core_spells = self.temp_dir / 'core_spells'
        self.core_spells.mkdir()
        self.settings = self.temp_dir / 'settings'
        self.setting_data = self.settings / 'Elerin' / 'data'
        (self.settings / 'Other').mkdir(parents=True)
        self.setting_data.mkdir(parents=True)
        self.orig = (sb.spells_directory, sb.settings_directory, sb.working_setting)
        sb.spells_directory, sb.settings_directory, sb.working_setting = self.core_spells, self.settings, None
        sb.add_spell("Spark", "Evocation", 0, 1, "an action", "touch", "A spark")
        sb.add_spell("Old Ward", "Abjuration", 1, 3, "a reaction (when attacked)", "self", "A ward")

    def tearDown(self):
        sb.spells_directory, sb.settings_directory, sb.working_setting = self.orig
        shutil.rmtree(self.temp_dir)

    def test_setting_specific_spells_are_only_visible_in_their_setting(self):
        self.assertIn("call set_setting", sb.add_spell("Glow", "Evocation", 0, 1, "an action", "self", "x",
                                                       setting_specific=True))
        sb.set_setting("elerin")
        self.assertIn("in setting Elerin", sb.add_spell("Glow", "Evocation", 0, 1, "an action", "self", "x",
                                                        setting_specific=True))
        self.assertTrue((self.setting_data / 'spells' / 'evocation.json').is_file())
        self.assertEqual(json.loads(sb.get_spell("glow"))['source'], "setting Elerin")
        self.assertEqual(sorted(_list(sb.get_spell_by(school="evocation"))), ["Glow", "Spark"])
        sb.set_setting("Other")
        self.assertIn("could not find", sb.get_spell("glow"))
        self.assertEqual(_list(sb.get_spell_by(casting_time="a reaction")), ["Old Ward"])

    def test_setting_override_leaves_core_unchanged(self):
        sb.set_setting("Elerin")
        self.assertIn("setting-specific", sb.edit_spell("Spark", mp=2, setting_specific=True))
        self.assertEqual(json.loads(sb.get_spell("spark"))['mp'], 2)
        core = json.loads((self.core_spells / 'evocation.json').read_text())
        self.assertEqual(core[0]['mp'], 1)
        sb.set_setting("Other")
        self.assertEqual(json.loads(sb.get_spell("spark"))['mp'], 1)

    def test_setting_can_remove_core_spells(self):
        (self.setting_data / 'setting.json').write_text(json.dumps({"remove": {"spells": ["Old Ward"]}}))
        sb.set_setting("Elerin")
        self.assertIn("could not find", sb.get_spell("old ward"))
        self.assertEqual(_list(sb.get_spell_by(name="ward")), "No matching spells")


class NPCSchemaSanityTests(unittest.TestCase):
    """
    Sanity tests for the NPC (creature sheet) schema and the stored NPC files.
    """

    @classmethod
    def setUpClass(cls):
        cls.repo_root = Path(__file__).resolve().parents[2]

    def test_schema_is_a_standalone_json_schema(self):
        """get_npc_schema returns the creature schema with its shared definitions inlined."""
        schema = json.loads(sb.get_npc_schema())
        self.assertEqual(schema.get('title'), 'Creature sheet')
        self.assertIn('name', schema.get('required', []))
        self.assertNotIn('common.schema.json', json.dumps(schema))
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        jsonschema.Draft202012Validator.check_schema(schema)

    def test_stored_npcs_conform_to_schema(self):
        """Core templates and every setting's characters must be valid creature sheets."""
        files = list((self.repo_root / 'core' / 'data' / 'creatures').glob('*.json'))
        files += list(self.repo_root.glob('settings/*/data/creatures/*.json'))
        self.assertGreater(len(files), 0)
        for path in files:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self.assertIsNone(sb.schemas.validate(data, 'creature'), f"{path} failed schema validation")

    def test_no_old_format_npc_folders_remain(self):
        self.assertFalse((self.repo_root / 'rules' / 'npc_templates').exists(),
                         "rules/npc_templates was replaced by core/data/creatures")
        self.assertEqual(list(self.repo_root.glob('settings/*/characters/*.json')), [],
                         "setting characters now live in settings/<setting>/data/creatures")


class _IsolatedServer(unittest.TestCase):
    """Runs the tools against a temporary copy of the core data (no spells, no creatures) and temporary settings."""

    working_setting = 'TestSetting'

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.temp_data_dir = self.temp_dir / 'data'
        shutil.copytree(Path(sb.DEFAULT_DATA_DIR), self.temp_data_dir)
        for folder in ('spells', 'creatures'):
            shutil.rmtree(self.temp_data_dir / folder)
            (self.temp_data_dir / folder).mkdir()
        self.temp_templates_dir = self.temp_data_dir / 'creatures'
        self.temp_settings_dir = self.temp_dir / 'settings'
        for name in ('TestSetting', 'OtherSetting', 'Elerin', 'Other'):
            (self.temp_settings_dir / name).mkdir(parents=True)
        self.orig = (sb.data_directory, sb.spells_directory, sb.settings_directory, sb.working_setting)
        sb.data_directory = self.temp_data_dir
        sb.spells_directory = self.temp_data_dir / 'spells'
        sb.settings_directory = self.temp_settings_dir
        sb.working_setting = self.working_setting

    def tearDown(self):
        sb.data_directory, sb.spells_directory, sb.settings_directory, sb.working_setting = self.orig
        shutil.rmtree(self.temp_dir)

    def characters_dir(self, setting='TestSetting'):
        return self.temp_settings_dir / setting / 'data' / 'creatures'


class NPCFunctionalTests(_IsolatedServer):
    """
    Isolated functional tests for NPC MCP tools.
    """

    def test_create_npc_and_get_npc(self):
        """create_npc stores a creature sheet; get_npc adds the computed HP, MP and AC."""
        res = sb.create_npc(
            name="Theron",
            species="Human",
            age=32,
            sex="Male",
            description="Veteran city watch sergeant.",
            abilities={"strength": 14, "dexterity": 12, "constitution": 14, "intelligence": 11, "wisdom": 13, "charisma": 10},
            skills={"Swordsmanship": 2, "Perception": 2, "Vitality": 2, "Willpower": 1},
            items=["Sword", "Chainmail", "Horn"]
        )
        self.assertIn("created and saved", res)
        with open(self.characters_dir() / 'theron.json', 'r', encoding='utf-8') as f:
            stored = json.load(f)
        self.assertNotIn('derived', stored)
        self.assertEqual(stored['kind'], 'npc')
        self.assertEqual(stored['skills']['melee_fight.swords'], 2)
        self.assertEqual(stored['bio'], {"age": 32, "sex": "Male", "description": "Veteran city watch sergeant."})
        self.assertEqual([i.get('id') for i in stored['items']], ['sword', 'chainmail', None])

        npc = json.loads(sb.get_npc("Theron"))
        self.assertEqual(npc['name'], "Theron")
        self.assertEqual(npc['species'], "human")
        self.assertEqual(npc['source'], "setting")
        # HP: CON 14 (+2), Vitality 2 -> (8 + 2) * 2 = 20
        self.assertEqual(npc['derived']['hp'], 20)
        # MP: WIS 13 (+1), Willpower 1 -> (10 + 1) * 1 = 11
        self.assertEqual(npc['derived']['mp'], 11)
        # AC: DEX 12 (+1), chainmail not equipped -> 10 + 1 = 11
        self.assertEqual(npc['derived']['ac'], 11)

    def test_create_npc_rejects_duplicate_and_bad_input(self):
        sb.create_npc(name="Guard")
        res = sb.create_npc(name="Guard")
        self.assertTrue(res.startswith("Error:"))
        self.assertIn("already exists", res)
        self.assertIn("Invalid ability", sb.create_npc(name="Lucky", abilities={"luck": 18}))
        self.assertIn("Warning:", sb.create_npc(name="Juggler", skills={"Juggling": 2}))

    def test_edit_npc(self):
        """edit_npc merges abilities and bio, replaces skills, and HP follows."""
        sb.create_npc(name="Scout", species="Human", abilities={"constitution": 10, "wisdom": 10},
                      skills={"Vitality": 1})
        self.assertEqual(json.loads(sb.get_npc("Scout"))['derived']['hp'], 8)
        edit_res = sb.edit_npc(name="Scout", abilities={"constitution": 16},
                               skills={"Vitality": 3, "Stealth": 2}, background="Grew up in the woods.")
        self.assertIn("edited successfully", edit_res)
        updated = json.loads(sb.get_npc("Scout"))
        # HP: (8 + 3) * 3 = 33
        self.assertEqual(updated['derived']['hp'], 33)
        self.assertEqual(updated['abilities']['wisdom'], 10)
        self.assertEqual(updated['skills'], {"vitality": 3, "stealth": 2})
        self.assertEqual(updated['bio']['background'], "Grew up in the woods.")
        sb.edit_npc(name="Scout", npc_json=json.dumps({"age": 25, "name": "Renamed"}))
        updated = json.loads(sb.get_npc("Scout"))
        self.assertEqual((updated['name'], updated['bio']['age']), ("Scout", 25))

    def test_edit_npc_clears_fields(self):
        sb.create_npc(name="Mira", age=30, sex="Female", description="Smith.", notes="Owes money.",
                      items=["Hammer"], available_xp=40, incomplete=["no background"])
        self.assertIn("edited successfully", sb.edit_npc(name="Mira", notes="", items=[], clear=["age"],
                                                         incomplete=False))
        npc = json.loads(sb.get_npc("Mira"))
        self.assertEqual(npc['bio'], {"sex": "Female", "description": "Smith."})
        for key in ('notes', 'items', 'incomplete'):
            self.assertNotIn(key, npc)
        self.assertEqual(npc['xp'], {"available": 40})
        sb.edit_npc(name="Mira", npc_json=json.dumps({"available_xp": None, "description": None}))
        npc = json.loads(sb.get_npc("Mira"))
        self.assertNotIn('xp', npc)
        self.assertEqual(npc['bio'], {"sex": "Female"})
        self.assertIn("cannot clear", sb.edit_npc(name="Mira", clear=["abilities"]))

    def test_save_npc_with_json_and_custom_path(self):
        """save_npc converts an old-format payload and supports a custom target filepath."""
        payload = json.dumps({
            "name": "Elandra",
            "specie": "Human",
            "abilities": {"intelligence": 16, "wisdom": 14},
            "skills": {"Vitality": 1, "Willpower": 2},
            "derived_stats": {"hp": 99},
            "spells": []
        })
        custom_path = self.temp_dir / "campaign" / "elandra.json"
        res = sb.save_npc(name="Elandra", npc_json=payload, filepath=str(custom_path))
        self.assertIn("saved to", res)
        with open(custom_path, 'r', encoding='utf-8') as f:
            saved_data = json.load(f)
        self.assertEqual(saved_data['name'], "Elandra")
        self.assertEqual(saved_data['species'], "human")
        self.assertNotIn('derived_stats', saved_data)

    def test_list_npcs_and_delete_npc(self):
        """list_npcs filters correctly and delete_npc removes from disk."""
        sb.create_npc(name="Alice", species="Human", skills={"Vitality": 1, "Stealth": 2})
        sb.create_npc(name="Bob", species="Human", skills={"Vitality": 1, "Swordsmanship": 3}, kind="pc")
        sb.create_npc(name="Guard", species="", template=True)
        self.assertEqual(sorted(_list(sb.list_npcs())), ["Alice", "Bob", "Guard"])
        self.assertEqual(_list(sb.list_npcs(kind="pc")), ["Bob"])
        self.assertEqual(_list(sb.list_npcs(kind="template")), ["Guard"])
        self.assertEqual(_list(sb.list_npcs(has_skill="stealth")), ["Alice"])
        self.assertEqual(_list(sb.list_npcs(has_skill="Swordsmanship")), ["Bob"])
        self.assertEqual(_list(sb.list_npcs(has_skill="melee_fight")), ["Bob"])
        self.assertEqual(sorted(_list(sb.list_npcs(species="human"))), ["Alice", "Bob"])
        self.assertIn("deleted successfully", sb.delete_npc("Alice"))
        self.assertEqual(sorted(_list(sb.list_npcs())), ["Bob", "Guard"])

    def test_export_npc_markdown(self):
        """export_npc_markdown generates a formatted character sheet with display names."""
        sb.create_npc(
            name="Gareth",
            species="Human",
            age=28,
            sex="Male",
            description="A mercenary searching for contract work.",
            abilities={"strength": 16, "dexterity": 12, "constitution": 14, "intelligence": 10, "wisdom": 10, "charisma": 9},
            skills={"Vitality": 2, "Swordsmanship": 2}
        )
        md = sb.export_npc_markdown("Gareth")
        self.assertIn("# Gareth", md)
        self.assertIn("- **Species**: Human", md)
        self.assertIn("| Strength | 16 | +3 |", md)
        self.assertIn("HP: 20", md)
        self.assertIn("| Melee fight (swords) | 2 |", md)


class NPCSpellIntegrationTests(_IsolatedServer):
    """
    Tests integrating NPC spell lists with the Spellbook catalog.
    """

    def setUp(self):
        super().setUp()
        sb.add_spell(name="Fireball", school="Evocation", level=3, mp=10, casting_time="an action",
                     range="45 meters", effect="Fiery blast deals 6d6 damage.")
        sb.add_spell(name="Lesser Heal", school="Healing", level=1, mp=4, casting_time="an action",
                     range="touch", effect="Restores 2d6 HP.")

    def test_npc_referencing_known_and_unknown_spells(self):
        """create_npc warns about unknown spells, succeeds cleanly with known spells."""
        res_clean = sb.create_npc(name="Pyromancer", species="Human", spells=["Fireball"])
        self.assertIn("created and saved", res_clean)
        self.assertNotIn("spell catalog", res_clean)
        self.assertEqual(json.loads(sb.get_npc("Pyromancer"))['spells'], ["fireball"])

        res_warn = sb.create_npc(name="Necromancer", species="Human", spells=["Fireball", "Raise Dead"])
        self.assertIn("created and saved", res_warn)
        self.assertIn("Warning:", res_warn)
        self.assertIn("Raise Dead", res_warn)
        self.assertEqual(_list(sb.list_npcs(has_spell="fireball")), ["Necromancer", "Pyromancer"])

    def test_get_npc_spells_dereferences_catalog_and_evaluates_requirements(self):
        """get_npc_spells resolves full spell details and evaluates INT + school skill requirements."""
        # INT 14, Evocation 2 -> Fireball requires INT 13 (10 + 3), so meets requirements
        sb.create_npc(
            name="Warmage",
            species="Human",
            abilities={"intelligence": 14, "wisdom": 12, "constitution": 10},
            skills={"Evocation": 2, "Vitality": 1, "Willpower": 1},
            spells=["Fireball", "Lesser Heal"]
        )
        data = json.loads(sb.get_npc_spells("Warmage"))
        self.assertEqual(data['npc'], "Warmage")
        catalog_spells = {s['name']: s for s in data['spells_catalog_data']}
        self.assertEqual(catalog_spells["Fireball"]["mp"], 10)
        self.assertEqual(catalog_spells["Fireball"]["school"], "evocation")

        evals = {e['spell']: e for e in data['casting_evaluations']}
        self.assertTrue(evals['Fireball']['meets_intelligence_req'])
        self.assertTrue(evals['Fireball']['has_school_skill'])
        self.assertTrue(evals['Fireball']['can_cast'])
        # Lesser Heal: INT 14 >= 11, but no Healing skill
        self.assertTrue(evals['Lesser Heal']['meets_intelligence_req'])
        self.assertFalse(evals['Lesser Heal']['has_school_skill'])
        self.assertFalse(evals['Lesser Heal']['can_cast'])


class SettingAndNPCStorageTests(_IsolatedServer):
    """
    Tests for the working setting and for where NPCs are stored:
    templates in core/data/creatures, specific characters in settings/<setting>/data/creatures.
    """

    working_setting = None

    def test_set_setting_valid_and_case_insensitive(self):
        res = sb.set_setting("elerin")
        self.assertEqual(sb.working_setting, "Elerin")
        self.assertIn("Elerin", res)
        self.assertFalse(res.startswith("Error:"))

    def test_set_setting_unknown(self):
        res = sb.set_setting("Nowhere")
        self.assertTrue(res.startswith("Error:"))
        self.assertIn("Elerin", res)  # lists the available settings
        self.assertIsNone(sb.working_setting)

    def test_set_setting_rejects_path_traversal(self):
        for bad in ("..", "../rules", "Elerin/data", "/", "."):
            self.assertTrue(sb.set_setting(bad).startswith("Error:"), bad)
            self.assertIsNone(sb.working_setting, bad)

    def test_set_setting_empty_clears(self):
        sb.set_setting("Elerin")
        sb.set_setting("")
        self.assertIsNone(sb.working_setting)

    def test_create_npc_without_setting_fails(self):
        res = sb.create_npc(name="Mira")
        self.assertTrue(res.startswith("Error:"))
        self.assertIn("set_setting", res)
        self.assertEqual(self.npc_files(), [])

    def test_create_npc_saved_in_working_setting_data(self):
        sb.set_setting("Elerin")
        res = sb.create_npc(name="Mira")
        self.assertIn("created and saved", res)
        self.assertTrue((self.characters_dir('Elerin') / 'mira.json').is_file())
        self.assertFalse((self.temp_templates_dir / 'mira.json').exists())

    def test_create_npc_template_saved_in_core(self):
        # Templates do not need a working setting
        res = sb.create_npc(name="Guard", template=True)
        self.assertIn("created and saved", res)
        with open(self.temp_templates_dir / 'guard.json', 'r', encoding='utf-8') as f:
            self.assertEqual(json.load(f)['kind'], 'template')
        self.assertEqual(list(self.temp_settings_dir.rglob("*.json")), [])
        # ...or in the working setting when only that setting uses them
        sb.set_setting("Elerin")
        sb.create_npc(name="Elerin Watchman", template=True, setting_specific=True)
        self.assertTrue((self.characters_dir('Elerin') / 'elerin_watchman.json').is_file())

    def test_visibility_depends_on_working_setting(self):
        sb.set_setting("Elerin")
        sb.create_npc(name="Mira")
        sb.create_npc(name="Guard", template=True)
        self.assertEqual(json.loads(sb.get_npc("Mira"))['name'], "Mira")
        self.assertEqual(json.loads(sb.get_npc("guard"))['source'], "core")
        self.assertEqual(sorted(_list(sb.list_npcs())), ["Guard", "Mira"])

        # In another setting the character is not visible, the template still is
        sb.set_setting("Other")
        self.assertIn("could not find", sb.get_npc("Mira"))
        self.assertEqual(json.loads(sb.get_npc("Guard"))['name'], "Guard")
        self.assertEqual(_list(sb.list_npcs()), ["Guard"])

    def test_setting_can_override_and_remove_core_templates(self):
        sb.create_npc(name="Guard", template=True, abilities={"strength": 12})
        sb.create_npc(name="Thug", template=True)
        sb.set_setting("Elerin")
        res = sb.edit_npc(name="Guard", abilities={"strength": 16}, setting_specific=True)
        self.assertIn("setting-specific copy", res)
        self.assertEqual(json.loads(sb.get_npc("Guard"))['abilities']['strength'], 16)
        with open(self.temp_templates_dir / 'guard.json', 'r', encoding='utf-8') as f:
            self.assertEqual(json.load(f)['abilities']['strength'], 12)
        (self.temp_settings_dir / 'Elerin' / 'data' / 'setting.json').write_text(
            json.dumps({"remove": {"creatures": ["thug"]}}))
        self.assertIn("could not find", sb.get_npc("Thug"))
        sb.set_setting("Other")
        self.assertEqual(json.loads(sb.get_npc("Guard"))['abilities']['strength'], 12)
        self.assertEqual(json.loads(sb.get_npc("Thug"))['name'], "Thug")

    def test_save_npc_template_and_explicit_filepath(self):
        payload = json.dumps({"name": "Thief", "skills": {"Vitality": 1}})

        # Specific character without a setting: error, nothing written
        self.assertTrue(sb.save_npc(name="Thief", npc_json=payload).startswith("Error:"))
        self.assertEqual(self.npc_files(), [])

        # Explicit filepath works without a setting
        custom = self.temp_dir / 'adventure' / 'thief.json'
        self.assertIn("saved to", sb.save_npc(name="Thief", npc_json=payload, filepath=str(custom)))
        self.assertTrue(custom.is_file())

        # Template flag saves in core/data/creatures
        self.assertIn("saved to", sb.save_npc(name="Thief", npc_json=payload, template=True))
        self.assertTrue((self.temp_templates_dir / 'thief.json').is_file())

    def test_edit_npc_edits_file_in_place(self):
        sb.set_setting("Elerin")
        sb.create_npc(name="Mira", age=20)
        self.assertIn("edited successfully", sb.edit_npc(name="Mira", age=30))
        with open(self.characters_dir('Elerin') / 'mira.json', 'r', encoding='utf-8') as f:
            self.assertEqual(json.load(f)['bio']['age'], 30)
        self.assertEqual(list(self.temp_templates_dir.glob("*.json")), [])

    def npc_files(self):
        return list(self.temp_templates_dir.glob("*.json")) + list(self.temp_settings_dir.rglob("*.json"))


if __name__ == '__main__':
    unittest.main()
