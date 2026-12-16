# Homebrew data editor

A small local app to read, browse, edit and create all the game data without touching the JSON by hand:
the rules (spells, items, creatures and NPCs, species, skills, techniques, conditions, mechanics,
abilities) and the setting lore (the world's nations, regions and places, species groups, pantheons and deities,
historical eras and events, the calendar, and an introduction for each category).
It only needs Python 3.11+, with nothing else to install.

```bash
python Homebrew/tools/data_editor/editor.py
```

The editor opens in its own window when Chrome, Chromium, Brave, Edge or Vivaldi is installed, and in
your normal browser otherwise. **Closing the window (or the tab) stops the editor**, and so does the
**Quit** button. You don't need to go back to the terminal.

To start it like any other application, add it to your applications menu once:

```bash
python Homebrew/tools/data_editor/editor.py --install-launcher
```

Then look for **Homebrew data editor** in the menu. It needs no terminal, and you can pin it to the panel.

Options:

| Option | What it does |
| --- | --- |
| `--browser` | open a normal browser tab instead of an app window |
| `--keep-running` | don't stop when the window closes (stop with Ctrl+C) |
| `--no-browser` | open nothing, just serve (implies `--keep-running`) |
| `--port 9000` | preferred port (a free one is picked if it is taken) |
| `--root /path/to/Homebrew` | data folder (by default, the Homebrew folder that contains the editor) |

Schema checking is optional. With `pip install jsonschema referencing` (the same packages the core tests use), every entry is checked against
`core/schemas` while you type and again when you save.

## What you can do

- **Pick a setting** at the top. *Core only* shows `core/data`. A setting shows core plus
  `settings/<setting>/data`, the same way `Ruleset(setting=...)` loads them. Badges show where each
  entry comes from (`core` or the setting), whether a setting entry **overrides** a core one, and which
  core entries are **hidden** in that setting.
- **Browse and search** each kind on the left. Spells are grouped by school, and items and creatures by kind.
- **Read** an entry formatted like a rulebook page (the default view): a spell shows its school and
  level, then MP, casting time, range, duration and save, then the effect. A creature shows HP/MP/AC
  (computed by `homebrew_rules`), its ability table, skills, techniques and equipment, then its bio.
  Introductions, deities, nations, places, eras, events and the calendar each get a layout of their own. Names of other entries
  (skills, species, pantheons...) are links that open them.
- **Edit with a form** that the JSON Schema builds: drop-downs for fixed choices, checkboxes for tags,
  number fields, add/remove/reorder for lists, and key/value rows for maps such as abilities and skills.
  Fields that refer to other data (skill, school, species, item ids...) suggest the ids that exist.
  The **Form** and **JSON** tabs switch views; **JSON** shows the raw entry if you'd rather type it.
- **Create** a new entry with **+ New**. When a setting is selected, you choose whether it goes in core
  (every setting) or only in that setting. **Duplicate** starts a new entry from a copy of the one you have open.
- **Customize for <setting>** saves a copy of a core entry in the setting, so the setting can change it
  while core stays as it is.
- **Hide in <setting>** adds the entry to the setting's `setting.json` → `remove` list, and **Show again** takes it off that list. This works for the rules kinds, the ones `setting.json` can remove.
- **Delete** removes the entry from its file. A spell whose school you change moves to that school's
  file. A species or creature whose id you change gets its file renamed to match.
- **Check all data** validates every file and loads the whole ruleset with `homebrew_rules`, then
  lists any problems.
- **Long texts** (descriptions, cults, stories...) accept Markdown. Click **Preview** under a text
  box to read it formatted.
- **Ctrl+S** saves. The editor warns you before you leave an entry with unsaved changes.

## The tree

The left panel is a tree of categories:

```
Rules     Abilities, Skills, Techniques, Conditions, Mechanics, Items, Spells, Creatures & NPCs
Lore      World
            Nations & areas
              Regions
                Cities & places
          Species groups
            Species
          Pantheons
            Deities
          History
            Eras
            Events, wars & legends
          Calendar
```

Click ▸ to open a branch. A category lists its entries, grouped by their parent: species by group,
deities by pantheon, regions by nation, places by region, events by era. A category that only holds other
categories, like World or History, lists the entries of every category below it. Links in the Read
view jump to the right place in the tree.

**Introductions.** Every category can have an introduction (📜, always at the top of its list): an
article that presents the category, such as "The nature of the gods" for Pantheons or "The world of
Elerin" for World. Its Read view ends with a table of contents of the category's entries. If a category
has none yet, click **Write an introduction**. Introductions are stored as `<layer>/intros/<category>.json`.

**The globe.** The World introduction's Read view shows the world map on a 3D globe: drag to rotate,
scroll to zoom, double-click to reset. It shows the altitudes of a world saved by the map generator
(`WorldManager.save_manager_state`), taken from `settings/<setting>/world/` if the setting has one, or else
the example world `mcp_servers/fantasy_maps/basic/`. The editor renders the texture once with
`mcp_servers/fantasy_maps/texture.py` and saves it next to the world data as `world/texture.png`; it is
drawn again only when the saved world is newer than the image. This step needs the map generator's packages in the Python that runs the editor
(`pip install numpy scipy networkx`); without them the rest of the editor still works and the globe
says what is missing. The globe is drawn with plain WebGL, so nothing else is downloaded.
The **Regions** button on the globe shows or hides the region borders (provinces, coastlines and seas)
when the world has regions saved in `world/plugins/regions/`. They are drawn as a transparent layer,
`world/regions.png`, rendered the same way the first time and whenever the regions change.

**A nation's territory.** In a nation's Form view, **Map regions** → **Choose on the globe…** opens the
globe in a window: click a land region to add it to the nation, click it again to remove it (seas can't be
chosen). Regions already listed by another nation are tinted blue-grey and marked as shared in the list on
the right; click a region in that list to turn the globe towards it. **Done** writes the region ids to the
nation's `map_regions`, and its Read view then shows the territory on the globe. To find the region under
the mouse, the editor renders once `world/region_ids.png` (the region id of every pixel) and
`world/region_info.json` (kind, area, biome and centre of every region). The ids are those of the saved
regions: if the regions are built again, the nations' `map_regions` must be chosen again.

## Lore schemas

| Category | Schema | Main fields |
| --- | --- | --- |
| Introductions | `intro.schema.json` | id = category key, title, summary, body, sections, see also |
| Nations & areas | `nation.schema.json` | kind (empire, kingdom, tribe, wilderness...), capital, map regions, government, ruler, population, species, religion, languages, founded/fallen, history, culture, economy, military, relations |
| Regions | `region.schema.json` | nation, terrain, climate, notable features, inhabitants, dangers, resources |
| Cities & places | `place.schema.json` | kind (city, village, ruin, dungeon...), region, population, ruler, points of interest, people, rumors |
| Species groups | `species_group.schema.json` | origin, height, build, habitat, description |
| Pantheons | `pantheon.schema.json` | members (deity ids), description |
| Deities | `deity.schema.json` | kind (spirit, ascended mortal, planar being), pantheon, other names, domains, home, manifestation, personality, cult, relationships, gifts, stories |
| Eras | `era.schema.json` | order, start/end (years ago + text), description |
| Events, wars & legends | `event.schema.json` | kind (war, battle, legend, founding, fall...), era, when, participants, places, consequences, stories |
| Calendar | `calendar.schema.json` | months, month lengths, weekdays, moons and their cycles |

Species also have optional lore fields (description, appearance, culture, language notes, named
traits, lifespan text) next to their game fields. Every lore kind has a `gm_notes` field for secrets
the players shouldn't hear, shown in its own box in the Read view.

## Where the files go

| Kind | File |
| --- | --- |
| abilities, skills, techniques, conditions, mechanics, items | `<layer>/<kind>.json` (a list) |
| spells | `<layer>/spells/<school>.json` (a list per school) |
| species, creatures | `<layer>/<kind>/<id>.json` (one entry per file) |
| intros, species_groups, pantheons, deities, eras, events, nations, regions, places | `<layer>/<kind>/<id>.json` (one entry per file) |
| calendar | `settings/<setting>/<setting>.calendar.json` (read by `homebrew_rules.Calendar` and the calendar MCP) |

Here `<layer>` is `core/data` or `settings/<setting>/data`. Files are written with 2-space indents
in UTF-8. Before the editor changes or deletes a file, it saves a copy of the original in
`Homebrew/.editor_backups/<date-time>/`. You can delete that folder whenever you like.

The server only listens on your own computer (127.0.0.1). It can only write `.json` files inside
`core/data` and `settings/*/data`.

## Tests

```bash
python -m pytest Homebrew/tools/data_editor
```
