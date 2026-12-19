# homebrew_rules: the core rules library

The Homebrew RPG core rules as a plain Python library. MCP servers, a character sheet app or a
virtual tabletop can all import it; none of them should re-implement a rule.

```
core/
  homebrew_rules/   the library, one module per part of the game
  data/             the main rules data shared by every setting (abilities, skills, mechanics, conditions,
                    spells, items, species, creature templates...)
  schemas/          JSON Schemas for every data file and for campaign files
  tests/            pytest suite
```

## Data-driven

No ability, skill, condition or item name is written in the code. The six abilities, the skill list
and each skill's linked ability, every formula (HP, MP, AC, XP costs, DCs, the untrained penalty...),
and the weapons and armor come from JSON. Change a number there and every tool follows.
A rule marked `"status": "undefined"` or `"conflict"` is refused with a `NeedsRuling` error instead of
being guessed.

## Core data and setting data

The data comes in two layers:

```
core/data/                       used by every setting
settings/<setting>/data/         only for that setting, same layout as core/data:
  abilities.json  mechanics.json  skills.json  conditions.json  techniques.json  items.json
  spells/<school>.json  species/*.json  creatures/*.json
  setting.json                   core entries to remove in this setting
```

`Ruleset(setting="Elerin")` loads `core/data`, then `settings/Elerin/data` on top of it:

- an entry with a **new id** is added (a setting-only spell, item, creature, species, skill...);
- an entry with an **id core already has** overrides it, replacing the fields it lists;
- `setting.json` **removes** core entries by id or name:

```json
{"remove": {"spells": ["Fireball"], "items": ["crossbow"], "species": ["human"]}}
```

Removable kinds: abilities, mechanics, skills, conditions, techniques, items, species, creatures and
spells. A new magic school is just a new `magic.<school>` skill in the setting's `skills.json` plus its
`spells/<school>.json`. The setting folder name is matched case-insensitively, and a setting without a
`data/` folder simply uses core. `Ruleset.origin(kind, id)` tells whether an entry comes from core or
from the setting. Schema: `schemas/setting_data.schema.json`.

NPCs follow the same layers: templates (`kind: "template"`) in `core/data/creatures`, a setting's own
characters (`npc`/`pc`) and setting-only templates in `settings/<setting>/data/creatures`
(`characters.CreatureStore`). `characters.normalize_sheet` turns loosely written input, or a file in
the older spellbook NPC format, into a valid creature sheet; HP, MP and AC are computed, never stored.

`SpellCatalog` follows the same layers: new spells go to core unless `setting_specific=True`, an edit
is written where the spell lives, and `edit(..., setting_specific=True)` saves a modified copy of a
core spell in the setting (core stays unchanged).

## Modules

| Module | Main classes and functions | Responsible for |
| --- | --- | --- |
| `ruleset.py` | `Ruleset` | Loads core + setting data, lookups by id, name or alias, formula evaluation, house rules |
| `formulas.py` | `Formula` | Safe evaluation of the expressions in `mechanics.json` (no `eval`) |
| `dice.py` | `DiceRoller`, `ScriptedRoller`, `resolve_advantage` | Dice notation, advantage/disadvantage, seeded rolls |
| `abilities.py` | `Ability`, `AbilityScores` | Scores, modifiers, drain (floored at 0) and its recovery |
| `skills.py` | `Skill`, `skill_check`, `ability_check` | Checks, the -5 untrained penalty, condition advantage |
| `conditions.py` | `Condition`, `ActiveCondition` | Conditions, their modifiers and what ends them |
| `items.py` | `Item`, `Inventory` | Items, inventory, equipping, coins |
| `creature.py` | `CreatureSheet`, `CreatureState`, `Creature` | Sheet vs runtime state, HP/MP/AC, dying and death |
| `advancement.py` | `advance_skill`, `advance_ability`, `learn_technique` | XP costs, requirements, spending |
| `combat.py` | `roll_initiative`, `Encounter`, `attack` | Initiative with tie rerolls, turn order, attacks |
| `magic.py` | `SpellCatalog`, `Spell`, `cast_spell`, `learn_spell`, `parse_casting_time`, `parse_range` | Layered spell files, text parsing, learning, casting, saves |
| `calendar.py` | `Calendar`, `GameTime` | Fantasy calendars and in-game time |
| `campaign.py` | `Campaign` | Campaign folder, atomic writes, event log, undo, lock file, GM actions |
| `story.py` | `StoryMixin` (part of `Campaign`) | Adventures, sessions, story memory (NPCs, factions, threads, facts, chronicle), session brief, recall |
| `characters.py` | `CreatureStore`, `normalize_sheet`, `derived_stats`, `export_markdown` | NPC files: storage in core/setting layers, input conversion, Markdown export |
| `lookup.py` | `lookup` | Short GM-facing entries for skills, spells, items, conditions, rules, techniques, creatures, species |
| `names.py` | `NameBook`, `MarkovNameGenerator` | Culture name lists (`data/name_lists`), species naming, Markov name generation (see `tools/name_lists/README.md`) |
| `schemas.py` | `validate`, `bundled` | Validation against `schemas/` (optional `jsonschema`) |

## Quick start

```python
import sys; sys.path.insert(0, "Homebrew/core")   # or: pip install -e Homebrew/core
from homebrew_rules import Campaign

camp = Campaign.create("campaigns/kasaa_solo", "kasaa_solo", "Elerin", party=["kasaa"],
                       clock={"year": 1200, "month": 1, "day": 1, "minute": 480},
                       description="Kasaa, a wandering bard, looks for her lost teacher.",
                       scenario="Kasaa reaches a river ferry at dusk; the ferryman is missing.")
camp.instantiate("bandit", count=2)
print(camp.encounter_start(["kasaa", "bandit#1", "bandit#2"])["summary"])
print(camp.attack("kasaa", "bandit#1")["summary"])
camp.undo()          # puts the files back as they were before the attack
camp.close()
```

Each campaign action returns `{"ok": true, "summary": ..., "rolls": [...], "changes": {...}, "event": n}`
and appends one line to `log.jsonl`. Sheets in `core/data/creatures` and `settings/<setting>/data/creatures` are never edited: a
changed sheet (after advancement) is saved in the campaign's `creatures/` folder.

## Adventures and story memory

A campaign is played as a chain of adventures, and the model never reads the whole history. Opening a
campaign starts a session and `camp.brief()` builds what the model needs (about 1,200 tokens at most): the
campaign goal, the active adventure (next beats, win and lose conditions, names of locations and pending
encounters), the last session's recap, the last chronicle entries, open threads, the adventure's NPCs, faction
clocks and related facts. Everything else stays on disk and `camp.recall(target, query)` fetches it.

```python
camp.adventure_create(adventure_json)          # schemas/adventure.schema.json (the adventure-creator skill's sections)
camp.adventure_activate("sunken-temple")
camp.start_session()                           # done by open_campaign
camp.story_update("mark", "find-boat")         # beat or encounter progress
camp.story_update("npc", "mirela", fields={"attitude": "grateful"})
camp.story_update("thread", "missing-brother", text="Where is Mirela's brother?")
camp.end_session("Kasaa found the boat...", adventure_over="completed")   # sessions/1.json with stats from the log
camp.adventure_close(summary="...", consequences={"facts": [...], "threads": [...], "npcs": {...}, "factions": {...}})
```

Files: `story.json`, `adventures/<id>.json`, `sessions/<n>.json`, each with a schema in `schemas/`. Every change
goes through the event log, so `undo` reverts it; the session start itself is never undone.

## Tests

```
pip install pytest jsonschema referencing
python -m pytest Homebrew/core/tests
```

## Not in this version

- Expansions (horror, advanced health, advanced skills and abilities, continuous world). Their
  package files are in `data/packages/` and the `Ruleset` records a warning when a campaign lists one.

## Settled rulings

- Armor class: `10 + armor_bonus + mod(dexterity)`; the base of 10 is canonical.
- Casting needs the school's magic skill at level 1 or more.
