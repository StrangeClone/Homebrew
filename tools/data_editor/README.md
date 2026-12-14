# Homebrew data editor

A small local app to read, browse, edit and create all the game data without touching the JSON by hand:
the rules (spells, items, creatures and NPCs, species, skills, techniques, conditions, mechanics,
abilities) and the setting lore (articles, species groups, deities, pantheons, historical eras, calendar).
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
  Deities, eras, articles and the calendar each get a layout of their own. Names of other entries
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

## Lore

The lore kinds have their own schemas in `core/schemas`:

| Kind | Schema | Main fields |
| --- | --- | --- |
| Lore articles | `article.schema.json` | category, summary, body, sections (heading + text), related ids |
| Species groups | `species_group.schema.json` | origin, height, build, habitat, description |
| Deities | `deity.schema.json` | kind (spirit, ascended mortal, planar being), pantheon, other names, domains, home, manifestation, personality, cult, relationships, gifts, stories |
| Pantheons | `pantheon.schema.json` | members (deity ids), description |
| History: eras | `era.schema.json` | order, start/end (years ago + text), description, events |
| Calendar | `calendar.schema.json` | months, month lengths, weekdays, moons and their cycles |

Species also have optional lore fields (description, appearance, culture, language notes, named
traits, lifespan text) next to their game fields. Every lore kind has a `gm_notes` field for secrets
the players shouldn't hear.

## Where the files go

| Kind | File |
| --- | --- |
| abilities, skills, techniques, conditions, mechanics, items | `<layer>/<kind>.json` (a list) |
| spells | `<layer>/spells/<school>.json` (a list per school) |
| species, creatures | `<layer>/<kind>/<id>.json` (one entry per file) |
| articles, species_groups, deities, pantheons, eras | `<layer>/<kind>/<id>.json` (one entry per file) |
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
