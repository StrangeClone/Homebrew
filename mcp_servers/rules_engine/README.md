# rules_engine: the play server

An MCP server that runs a Homebrew RPG session on top of the `homebrew_rules` library (`Homebrew/core`).
The engine rolls every die (seeded and logged), does every calculation and saves every change; the
model picks tools and narrates their `summary`.

```
rules_engine/
  server.py        entry point: arguments, profiles, FastMCP registration
  session.py       the open campaign, folders, and the common result/error format
  play_tools.py    the 12 table tools
  author_tools.py  the 11 setup, downtime and adventure tools (--profile author)
  test_rules_engine.py   tool tests (full fight, errors, rulings, token budget)
  test_mcp_client.py     end-to-end test over stdio
```

## Running it

```
python server.py                       # play profile
python server.py --profile author      # play + setup/downtime tools
python server.py --campaign kasaa_solo # open a campaign at start
```

Options: `--campaigns-dir` (default `Homebrew/campaigns`), `--data-dir` (default `Homebrew/core/data`),
`--settings-dir` (default `Homebrew/settings`). It needs the `mcp` package 1.x (`mcp.server.fastmcp`);
`jsonschema` and `referencing` are optional (used by `validate` and sheet checks).

Example client entry (Claude Desktop style):

```json
"rules_engine": {
  "command": "python",
  "args": ["/path/to/Homebrew/mcp_servers/rules_engine/server.py", "--profile", "author"]
}
```

## Tools

**Play** (`--profile play`, about 1,950 schema tokens):

| Tool | Does |
|---|---|
| `open_campaign(id)` | Opens a campaign and starts a session; returns its description, the starting scenario (until the first session ends) and a `brief` of the story so far; no id lists them |
| `get_state(who)` | HP, MP, AC, conditions, weapon for an id, `party`, `encounter` or `all` |
| `check(who, skill, dc, ...)` | Skill check (-5 untrained); `skill="initiative"`; `secret=True` hides the numbers |
| `attack(attacker, defender, ...)` | Weapon skill vs AC, damage, Sneak Attack; `damage="1d6"` as a GM ruling |
| `cast_spell(caster, spell, targets)` | MP, cast check (refund on failure), saves, damage and conditions |
| `adjust(who, hp, mp, drain, add_condition, ...)` | Narrative damage, healing, drain, conditions (`rounds` in a fight) |
| `encounter(action, combatants)` | `start`, `next`, `add`, `remove`, `end`, `status` |
| `rest(who, hours)` | 8 h or more: long rest (full HP/MP, drain recovery); advances the clock |
| `clock(action, ...)` | `get`, `advance`, `set` the in-game date (setting calendar) |
| `inventory(who, action, item, ...)` | `add`, `remove`, `equip`, `unequip`, `give`, `coins` |
| `lookup(kind, query)` | Short entry for a skill, spell, item, condition, rule, technique, creature or species |
| `story(action, target, text, status, tags, fields)` | Story memory: `note` (log a moment), `mark` (beat or encounter progress), `npc`, `faction`, `thread`, `fact`, `recall` (details or search), `end_session` (recap; `status` says if the adventure is over) |

**Author** (adds): `new_campaign` (with an optional `goal`), `adventure` (`list`, `show`, `create`, `edit`,
`activate`, `close`: plan the campaign's adventures and close one with a chronicle summary and its
consequences), `create_creature` (campaign-only creature from a sheet),
`instantiate_template` (`bandit#1..n`), `party`, `award_xp`, `advance`, `learn_spell`, `undo`,
`validate`, `roll`.

Spells, setting characters and templates are written with the `spellbook` server; `rules_engine`
reads them and keeps only play state.

## Results

Every tool returns one compact JSON object:

- success: `{"ok": true, "summary": "...", "rolls": [...], "changes": {...}, "event": 12}`
- error: `{"ok": false, "error": "unknown spell 'Fireballl', did you mean 'Fireball'?", "did_you_mean": ["Fireball"]}`
- missing rule: `{"ok": false, "needs_ruling": "club.damage", "open_question": "..."}`: decide and repeat the
  call with the ruling.

Actions taken out of turn during an encounter are allowed (reactions, GM decisions) and flagged in `notes`.

## Sessions and adventures

1. **Plan** (author profile, a larger model): `new_campaign`, then `adventure(create)` with the adventure JSON
   (`core/schemas/adventure.schema.json`, the sections of the adventure-creator skill) and `adventure(activate)`.
2. **Play** (play profile): `open_campaign` starts a session and returns the brief (at most about 1,200 tokens).
   During play, `story(mark/npc/faction/thread/fact)` keeps the memory current and `story(recall)` fetches
   details (a location, an encounter, an NPC, an old session).
3. **End the session**: `story(end_session, text=recap)`. With `status="completed"` (or failed, abandoned) the
   adventure is marked as over and waits for the author.
4. **Close the adventure** (author): `adventure(close, summary=..., consequences=...)`. The summary goes to the
   chronicle; facts, threads, NPC and faction changes go to `story.json`; the adventure file stays on disk,
   out of the brief.

## Campaign folder

`Homebrew/campaigns/<id>/` holds `campaign.json` (setting, description, starting scenario, party, seed, clock), `state/` (HP, MP,
conditions, inventory per creature), `creatures/` (campaign-only sheets and changed sheets),
`encounter.json`, `log.jsonl` (every action with its rolls and before/after, used by `undo`), `story.json`
(NPCs, factions, threads, facts, chronicle), `adventures/` and `sessions/` (one recap per session).
Sheets in `core/data/creatures` and `settings/<setting>/data/creatures` are never modified.
A `.lock` file marks a campaign open in a running server; add `campaigns/*/.lock` to `.gitignore`.

## Tests

```
python -m pytest mcp_servers/rules_engine     # the budget test needs mcp 1.x, otherwise it is skipped
python mcp_servers/rules_engine/test_mcp_client.py
```
