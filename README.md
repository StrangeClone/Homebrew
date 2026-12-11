# AI Game Master RPG Framework (Homebrew)

An extensible, modular framework designed to empower an Artificial Intelligence (LLM) to act as a consistent, immersive **Game Master (GM)** for tabletop roleplaying campaigns. 

By combining structured markdown rules and lore with custom **Model Context Protocol (MCP)** servers, the framework gives the AI memory, procedural world generation, non-linear fantasy time tracking, and rules-as-written validation.

---

## 🧭 System Architecture

The project is structured into three primary layers:

```
.
├── rules/            # Core system rules, mechanics, spellbook, and workflows
├── settings/         # Campaign worlds: lore, species, characters and calendars as JSON
├── core/             # homebrew_rules library, shared rules data and JSON Schemas
├── tools/            # Data editor (browse and edit all the JSON)
└── mcp_servers/      # MCP tools enabling the AI to query and mutate game state
```

---

## 📜 1. Rules Engine (`rules/`)

The framework implements a classless, skill-driven, XP point-buy homebrew roleplaying system (inspired by D&D and classic tabletop RPGs):

- **Core Mechanics ([`rules/basics.md`](rules/basics.md))**:
  - **Abilities**: Strength, Dexterity, Constitution, Intelligence, Wisdom, Charisma. Ability score progression costs $20 \times \text{new value}$ XP.
  - **Skills**: Modular skill list with level starting at 0. Advancing costs $100 \times \text{new level}$ XP. Skill checks follow $d20 + \text{skill level} + \text{ability modifier} \ge \text{DC}$.
  - **Derived Stats**: Special skills determine survivability—*Vitality* governs HP ($(8 + \text{CON mod}) \times \text{level}$), while *Willpower* governs MP ($(10 + \text{WIS mod}) \times \text{level}$).
  - **Combat & Magic**: AC-based attack checks; spellcasting requiring MP, casting time, and skill checks ($DC = 10 + \text{spell level}$).
- **Skill Taxonomy ([`rules/skills.md`](rules/skills.md))**: Catalog of physical, social, knowledge, crafting, and magic skills, specifying which can be used untrained (0 Lv).
- **Techniques ([`rules/techniques.md`](rules/techniques.md), [`rules/techniques/`](rules/techniques/))**: Optional specialized feats purchased with XP (e.g., *Sneak Attack*, *Extra Language*).
- **Creatures & NPCs ([`rules/creatures.md`](rules/creatures.md))**: Definitions of sapient beings, species templates, and standard NPC stat templates (Artisan, Bandit, Guard, Thief, Wizard).
- **Magic Schools & Spells ([`rules/spells.md`](rules/spells.md), [`core/data/spells/`](core/data/spells/))**:
  - Eight schools of magic: *Abjuration, Alteration, Divination, Evocation, Healing, Illusion, Mind, Necromancy*.
  - Spells organized and stored in per-school JSON files (e.g., `evocation.json`, `healing.json`, `illusion.json`).
- **Workflows ([`rules/workflows/character_creation.md`](rules/workflows/character_creation.md))**: Structured 4-step process for interactive player and NPC generation (concept, stats/skills/techniques, spells/gear, personality quirks).

---

## 🌍 2. Campaign Settings (`settings/`)

Each subdirectory in `settings/` encapsulates a distinct, self-contained campaign world. Its content lives as JSON in `settings/<setting>/data/` (one folder per kind, validated by `core/schemas`) and is meant to be edited with the [data editor](tools/data_editor).

### Featured Setting: **Elerin** (`settings/Elerin/`)
*Inspired by Steven Erikson's "Malazan Book of the Fallen" and Eberron.*

- **World Lore ([`data/articles/`](settings/Elerin/data/articles/), e.g. [`elerin_world.json`](settings/Elerin/data/articles/elerin_world.json))**: A high-magic planet where civilizations rise and collapse in regular decadal cycles due to magical cataclysms. The world is filled with magical weather, beasts, other planes, and ruins of the fallen **Nakar Empire**.
- **The Errants & Gods ([`data/deities/`](settings/Elerin/data/deities/), [`data/pantheons/`](settings/Elerin/data/pantheons/), [`nature_of_the_gods.json`](settings/Elerin/data/articles/nature_of_the_gods.json))**: Immortal former mortals invested with divine power during the ancient War in Heaven, now roaming the world as deities, scholars, or wanderers.
- **Species Groups ([`data/species_groups/`](settings/Elerin/data/species_groups/), species in [`data/species/`](settings/Elerin/data/species/))**:
  - *Maikan*: Plains/coastal humanoids (e.g., the Kasun).
  - *Taaz*: Robust mountain-dwellers adapted to subterranean cold.
  - *Reptilian*: Scaled jungle dwellers of Shyash.
  - *Nakan*: The ancient precursor race (Nak) and bio-engineered lineages.
- **History ([`data/eras/`](settings/Elerin/data/eras/))**: Five eras, from the Ancient Era to the present Fourth Era, with the legend behind the calendar in [`calendar_of_elerin.json`](settings/Elerin/data/articles/calendar_of_elerin.json).
- **Characters ([`data/creatures/`](settings/Elerin/data/creatures/))**: Includes complete character sheets such as **Kasaa** (young Kasun wanderer and rogue).
- **Custom Celestial Calendar ([`settings/Elerin/Elerin.calendar.json`](settings/Elerin/Elerin.calendar.json))**:
  - 359-day solar year divided into 12 months (each 30 days except *Frozen Sigil* with 29).
  - 6-day week (*Day of Void, Wolf, Hawk, Snake, Bull, Sun*).
  - 4 distinct moons (*Wolf, Hawk, Snake, Bull*) with independent orbital cycles and phase shifts.

---

## 🤖 3. MCP Servers (`mcp_servers/`)

Custom [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) servers allow the AI GM to maintain dynamic campaign states and execute simulation algorithms.

### 1. Fantasy Calendar (`mcp_servers/fantasy_calendar/fantasy_time_tracker.py`)
- **Purpose**: Provides time-tracking tools tailored to fantasy calendars.
- **Features**:
  - Dynamically parses any `<setting>.calendar.json`.
  - Calculates day-of-the-week via epoch offset and modular arithmetic.
  - Validates month lengths, leap days, and advances time by minutes, hours, days, months, or years.
  - Exposes FastMCP tools: `init_calendar`, `init_time`, `increase_time`, and `about`.

### 2. Spellbook (`mcp_servers/spellbook/spellbook.py`)
- **Purpose**: Allows the AI to query, filter, learn, and register spells on the fly.
- **Features**:
  - Multi-parameter filtering via `get_spell_by` (school, level range, MP cost, range, casting time).
  - Spell inspection via `get_spell`.
  - Programmatic creation and modification of spell files (`add_spell`, `edit_spell`).
  - School catalog retrieval (`get_magic_schools`).

### 3. Fantasy Maps (`mcp_servers/fantasy_maps/`)
A procedural planetary simulation engine that models geography, climates, and borders on a 3D sphere:
- **`map_generator.py` (`WorldManager`)**:
  - Spherical Voronoi tessellation (`scipy.spatial.SphericalVoronoi`) for plate tectonics.
  - Multi-octave Perlin noise with altitude normalization and sea-level calibration.
  - Coordinate transformations between spherical latitude/longitude and 3D unit vectors.
- **`geological_features.py`**: Simulates tectonic boundaries, mountain ranges, and subduction faults.
- **`hydrography.py` (`HydrographyManager`)**: Builds river networks and lake basins across a 40,000-node Fibonacci sphere using `networkx` directed graphs and `scipy.spatial.KDTree`.
- **`biome_plugin.py` (`BiomePlugin`)**: Whittaker-style climate classification into 14 terrestrial biomes and 2 ocean depths using latitude temperature models and elevation lapse rates.
- **`region_manager.py` (`RegionManager`)**: Partitions political/cultural territories using Voronoi cells, drawing natural borders via a terrain-aware Dijkstra pathfinder that hugs mountain ridges.
- **State Persistence & Testing**: Saves complete planetary states to disk (`basic/` directory containing `.npz` arrays and metadata) and renders map projections via `map_test.py`.

---

## 📊 Current State of Development

| Component | Status | Details |
|-----------|--------|---------|
| **Core Rules** | 🟢 Complete | Functional mechanics for abilities, skills, combat, magic, and character creation. |
| **Spell Catalog** | 🟢 Complete | Spells cataloged in per-school JSON files in `core/data/spells/` (shared) and `settings/<setting>/data/spells/` (setting-only). |
| **Calendar MCP** | 🟢 Functional | FastMCP server running; tested with Elerin calendar data. |
| **Spellbook MCP** | 🟢 Functional | FastMCP server querying, adding, and modifying spells with per-school JSON persistence. |
| **Rules Engine MCP** | 🟡 Functional, untested in play | Play server over the `homebrew_rules` library: checks, attacks, spells, encounters, rests, inventory, campaign log with undo ([`mcp_servers/rules_engine`](mcp_servers/rules_engine)). |
| **Fantasy Maps Engine** | 🟢 High Maturity | Full simulation pipeline working (plates, hydrography, biomes, regions, serialization). |
| **Fantasy Maps MCP Wrapper** | 🔴 Pending | Map generation currently runs as a standalone Python library (`map_test.py`); MCP tool endpoints not yet exposed. |
| **World Settings** | 🟡 In Progress | `Elerin` setting has deep lore, species, calendar, and sample character; geographic maps and regional settlement registries are underway. |
| **Data Editor** | 🟢 Functional | Local browser app to browse, edit and create the JSON data in core and settings, with schema validation ([`tools/data_editor`](tools/data_editor)). |
| **NPC & Campaign Memory MCP** | ⚪ Planned | Dedicated MCP servers for storing and recalling NPCs, locations, adventure logs, and faction relations. |

---

## 🚀 Getting Started

### Prerequisites
- Python 3.11+ (Python 3.13 recommended)
- Dependencies:
  ```bash
  pip install mcp numpy scipy networkx matplotlib
  ```

### Running the MCP Servers

1. **Fantasy Calendar Tracker**:
   ```bash
   python mcp_servers/fantasy_calendar/fantasy_time_tracker.py "/absolute/path/to/Homebrew/settings"
   ```

2. **Spellbook Server**:
   ```bash
   python mcp_servers/spellbook/spellbook.py "/absolute/path/to/Homebrew/rules"
   ```

### Testing the World Map Generator
To load precomputed planet data and render a regional heightmap and hydrography preview:
```bash
python mcp_servers/fantasy_maps/map_test.py
```

---

## 🗺️ Roadmap

1. **MCP Server Integration for Maps**: Wrap `WorldManager` and `RegionManager` into a FastMCP service allowing the GM to query: *"What biome is located at coordinates $(X, Y)$?"*, *"Which river basin flows through this region?"*, and *"Retrieve neighboring cultural borders."*
2. **NPC & Adventure Memory Server**: Implement SQLite / vector-backed MCP tools to record NPC dialogue, attitudes, quests, and campaign events.
3. **Inventory & Economy Server**: Track player and store inventories, currency conversions, and magical item crafting.
4. **Additional Settings**: Add support for sci-fi, low-fantasy, or planar campaign settings alongside Elerin.
