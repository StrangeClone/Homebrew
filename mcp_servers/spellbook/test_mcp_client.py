import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    HAS_MCP = True
except ImportError:
    HAS_MCP = False


async def run_mcp_server_test():
    print("=" * 60)
    print("DIRECT MCP SERVER END-TO-END PROTOCOL TEST")
    print("=" * 60)

    repo_root = Path(__file__).resolve().parents[2]
    spellbook_server = repo_root / "mcp_servers" / "spellbook" / "spellbook.py"
    live_rules_dir = repo_root / "rules"

    # 1. Test against Live Catalog (Read-Only)
    print("\n[Phase 1] Testing live catalog via MCP Server process...")
    server_params_live = StdioServerParameters(
        command=sys.executable,
        args=[str(spellbook_server), str(live_rules_dir)],
        env=os.environ.copy()
    )

    async with stdio_client(server_params_live) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("✓ MCP Session initialized with live server")

            # List tools
            tools_response = await session.list_tools()
            tool_names = [t.name for t in tools_response.tools]
            print(f"✓ Available MCP Tools ({len(tool_names)}): {tool_names}")
            assert "get_magic_schools" in tool_names
            assert "get_spell" in tool_names
            assert "get_spell_by" in tool_names
            assert "add_spell" in tool_names
            assert "edit_spell" in tool_names
            assert "get_npc_schema" in tool_names
            assert "create_npc" in tool_names
            assert "edit_npc" in tool_names
            assert "save_npc" in tool_names
            assert "get_npc" in tool_names
            assert "list_npcs" in tool_names
            assert "delete_npc" in tool_names
            assert "get_npc_spells" in tool_names
            assert "export_npc_markdown" in tool_names
            assert "set_setting" in tool_names

            # Test get_magic_schools
            schools_res = await session.call_tool("get_magic_schools", arguments={})
            print(f"✓ get_magic_schools result: {schools_res.content[0].text}")

            # Test get_spell (Fireball)
            fireball_res = await session.call_tool("get_spell", arguments={"name": "Fireball"})
            fireball_data = json.loads(fireball_res.content[0].text)
            print(f"✓ get_spell('Fireball') result:")
            print(f"   Name: {fireball_data['name']}, School: {fireball_data['school']}, Level: {fireball_data['level']}, MP: {fireball_data['mp']}")

            # Test get_spell_by
            evoc_res = await session.call_tool("get_spell_by", arguments={"school": "Evocation", "level": 3})
            print(f"✓ get_spell_by(school='Evocation', level=3): {evoc_res.content[0].text}")

            # Test get_npc_schema
            schema_res = await session.call_tool("get_npc_schema", arguments={})
            schema_data = json.loads(schema_res.content[0].text)
            print(f"✓ get_npc_schema title: {schema_data.get('title')}")
            assert schema_data.get("title") == "Creature sheet"

            # Without a working setting only NPC templates are visible
            templates_res = await session.call_tool("list_npcs", arguments={})
            print(f"✓ list_npcs (no working setting, templates only): {templates_res.content[0].text}")
            bandit_res = await session.call_tool("get_npc", arguments={"name": "Bandit"})
            assert json.loads(bandit_res.content[0].text)["name"] == "Bandit"

            # Select the working setting to make the characters of the setting visible
            set_res = await session.call_tool("set_setting", arguments={"name": "Elerin"})
            print(f"✓ set_setting('Elerin') result: {set_res.content[0].text}")
            assert "Elerin" in set_res.content[0].text

            # Test list_npcs and get_npc (Kasaa)
            npcs_res = await session.call_tool("list_npcs", arguments={})
            print(f"✓ list_npcs result: {npcs_res.content[0].text}")
            kasaa_res = await session.call_tool("get_npc", arguments={"name": "Kasaa"})
            kasaa_data = json.loads(kasaa_res.content[0].text)
            print(f"✓ get_npc('Kasaa') retrieved: {kasaa_data['name']}, Species: {kasaa_data['species']}, HP: {kasaa_data['derived']['hp']}")
            assert kasaa_data["species"] == "kasun" and kasaa_data["source"] == "setting"

    # 2. Test Mutations (Spells and NPCs) in Isolated Environment
    print("\n[Phase 2] Testing mutations (add_spell, edit_spell, create_npc, edit_npc, save_npc) in isolated MCP Server...")
    temp_dir = tempfile.mkdtemp()
    temp_rules_dir = Path(temp_dir)
    # Isolated copy of the core data (abilities, skills, formulas...) with empty spell files, passed to the
    # server explicitly, so the live core spells are never touched
    temp_data_dir = Path(tempfile.mkdtemp()) / "data"
    shutil.copytree(repo_root / "core" / "data", temp_data_dir)
    temp_spells_dir = temp_data_dir / "spells"
    temp_npcs_dir = temp_data_dir / "creatures"
    # Isolated settings directory (passed to the server explicitly, so the live settings are never touched)
    temp_settings_dir = Path(tempfile.mkdtemp())
    (temp_settings_dir / "TestSetting").mkdir()

    schools = ['Abjuration', 'Alteration', 'Divination', 'Evocation', 'Healing', 'Illusion', 'Mind', 'Necromancy']
    for s in schools:
        with open(temp_spells_dir / f"{s.lower()}.json", "w", encoding="utf-8") as f:
            json.dump([], f)

    try:
        server_params_temp = StdioServerParameters(
            command=sys.executable,
            args=[str(spellbook_server), str(temp_rules_dir), str(temp_settings_dir), str(temp_data_dir)],
            env=os.environ.copy()
        )

        async with stdio_client(server_params_temp) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                print("✓ MCP Session initialized with isolated test server")

                # Add a spell
                add_res = await session.call_tool(
                    "add_spell",
                    arguments={
                        "name": "Frost Nova",
                        "school": "Evocation",
                        "level": 2,
                        "mp": 8,
                        "casting_time": "an action",
                        "range": "self (6m radius)",
                        "effect": "Freezing burst deals cold damage."
                    }
                )
                print(f"✓ add_spell result: {add_res.content[0].text}")

                # Retrieve added spell
                get_res = await session.call_tool("get_spell", arguments={"name": "Frost Nova"})
                spell_json = json.loads(get_res.content[0].text)
                print(f"✓ get_spell('Frost Nova') retrieved: {spell_json['name']} (School: {spell_json['school']})")

                # Edit spell to change school to Alteration (cross-school transfer)
                edit_res = await session.call_tool(
                    "edit_spell",
                    arguments={
                        "name": "Frost Nova",
                        "school": "Alteration",
                        "level": 3
                    }
                )
                print(f"✓ edit_spell result (school transfer -> Alteration, level -> 3): {edit_res.content[0].text}")

                # Verify moved in disk JSON files
                with open(temp_spells_dir / "evocation.json") as f:
                    evoc_list = json.load(f)
                with open(temp_spells_dir / "alteration.json") as f:
                    alt_list = json.load(f)

                assert len(evoc_list) == 0, "Frost Nova should have been removed from evocation.json"
                assert len(alt_list) == 1, "Frost Nova should have been added to alteration.json"
                assert alt_list[0]["level"] == 3, "Level should have been updated to 3"
                print("✓ Confirmed disk persistence and cross-school file migration via MCP protocol")

                # Specific characters need a working setting: without it the NPC cannot be saved
                no_setting_res = await session.call_tool("create_npc", arguments={"name": "Nobody"})
                assert no_setting_res.content[0].text.startswith("Error:")
                assert "set_setting" in no_setting_res.content[0].text
                set_temp_res = await session.call_tool("set_setting", arguments={"name": "TestSetting"})
                assert not set_temp_res.content[0].text.startswith("Error:")
                print(f"✓ set_setting('TestSetting') result: {set_temp_res.content[0].text}")

                # Create an NPC referencing the spell
                print("\n[Phase 3] Testing NPC creation, spell integration, editing and markdown export...")
                npc_res = await session.call_tool(
                    "create_npc",
                    arguments={
                        "name": "Archmage Varis",
                        "species": "Human",
                        "age": 60,
                        "sex": "Male",
                        "description": "Court wizard specializing in Alteration.",
                        "abilities": {"strength": 9, "dexterity": 11, "constitution": 12, "intelligence": 17, "wisdom": 15, "charisma": 13},
                        "skills": {"Alteration": 4, "Vitality": 2, "Willpower": 3},
                        "spells": ["Frost Nova"]
                    }
                )
                print(f"✓ create_npc result: {npc_res.content[0].text}")
                assert "created and saved" in npc_res.content[0].text
                assert (temp_settings_dir / "TestSetting" / "data" / "creatures" / "archmage_varis.json").is_file()
                assert not (temp_npcs_dir / "archmage_varis.json").exists()

                # Retrieve NPC
                ret_npc = await session.call_tool("get_npc", arguments={"name": "Archmage Varis"})
                varis_data = json.loads(ret_npc.content[0].text)
                print(f"✓ get_npc retrieved Varis: HP={varis_data['derived']['hp']}, MP={varis_data['derived']['mp']}")
                # HP: CON 12 (+1), Vitality 2 -> (8 + 1) * 2 = 18
                assert varis_data['derived']['hp'] == 18
                # MP: WIS 15 (+2), Willpower 3 -> (10 + 2) * 3 = 36
                assert varis_data['derived']['mp'] == 36

                # Test get_npc_spells integration
                npc_spells_res = await session.call_tool("get_npc_spells", arguments={"name": "Archmage Varis"})
                npc_spells_data = json.loads(npc_spells_res.content[0].text)
                print(f"✓ get_npc_spells integration returned {len(npc_spells_data['spells_catalog_data'])} catalog entries")
                assert npc_spells_data["spells_catalog_data"][0]["name"] == "Frost Nova"
                assert npc_spells_data["casting_evaluations"][0]["can_cast"] is True

                # Test export_npc_markdown
                md_res = await session.call_tool("export_npc_markdown", arguments={"name": "Archmage Varis"})
                print("✓ export_npc_markdown generated:")
                print("   " + md_res.content[0].text.splitlines()[0])
                print("   " + md_res.content[0].text.splitlines()[2])
                assert "# Archmage Varis" in md_res.content[0].text

                # Test edit_npc
                edit_npc_res = await session.call_tool(
                    "edit_npc",
                    arguments={
                        "name": "Archmage Varis",
                        "age": 61,
                        "available_xp": 150
                    }
                )
                print(f"✓ edit_npc result: {edit_npc_res.content[0].text}")
                varis_data = json.loads((await session.call_tool("get_npc", arguments={"name": "Archmage Varis"})).content[0].text)
                assert varis_data["bio"]["age"] == 61 and varis_data["xp"]["available"] == 150

                # Test delete_npc
                del_res = await session.call_tool("delete_npc", arguments={"name": "Archmage Varis"})
                print(f"✓ delete_npc result: {del_res.content[0].text}")
                assert "deleted successfully" in del_res.content[0].text

    finally:
        shutil.rmtree(temp_dir)
        shutil.rmtree(temp_settings_dir)
        shutil.rmtree(temp_data_dir.parent)

    print("\n" + "=" * 60)
    print("ALL DIRECT MCP SERVER PROTOCOL TESTS PASSED SUCCESSFULLY! ✓")
    print("=" * 60)

if __name__ == "__main__":
    if not HAS_MCP:
        print("mcp package is not installed in this python environment. Please run with the machine_learning environment.")
        sys.exit(0)
    asyncio.run(run_mcp_server_test())


