# Homebrew RPG Engine: Roadmap

## Goal

An engine that runs the Homebrew RPG end to end, split into:

- **Deterministic code** (MCP tools and a plain Python engine) for arithmetic, validation, dice, and state changes.
- **Retrieval** (RAG, added later) for rules prose and setting lore.
- **A local LLM** (target: a state-of-the-art model that fits in about 10 GB) that chooses tools and narrates.

## Guiding principles

1. **Code does the math.** The model never computes modifiers, HP, MP, DCs, or outcomes. Tools return results.
2. **Small context by default.** Every tool returns the minimum the next step needs. Target: a play-profile session stays under 2k tokens of tool schemas and under 500 tokens per tool result. This applies from Phase 0, even though the target model is not yet available for testing.
3. **Few, coarse tools.** One `cast_spell` beats five lookups plus arithmetic. Small models pick and chain tools poorly, so the engine does the chaining.
4. **Engine separate from transport.** Rules logic lives in a plain Python package (`core/homebrew_rules`). The MCP servers are thin wrappers, so the same engine can be driven by any local-model runtime.
5. **Test before tuning.** Every rule change is backed by a scenario in the eval harness.
6. **Data, not code.** Abilities, skills, formulas, conditions, spells, items, species and creatures are JSON. Shared data lives in `core/data`; each setting adds, overrides or removes entries in `settings/<setting>/data`.

## Hardware constraint

The target model cannot be run yet, so anything that needs it (model benchmarking, tool-call success rates, constrained decoding tests) is **blocked** until hardware is available. Phase 4 is split into:

- **Blocked (hardware):** model selection and benchmarking, success-rate targets, constrained decoding.
- **Not blocked:** actionable error messages, protocol fallback design, and the context-budget checks in Phases 0 to 3, which are measured with a token counter and need no model.

Until a model is available, the eval harness checks **state and numbers**, not model behaviour. Those tests run on any machine.

## Context budget (working assumptions)

These are design targets, not measured values. Revisit them when a model is available.

| Item | Target |
|---|---|
| Play-profile tool schemas | under 2,000 tokens total, about 8 to 10 tools |
| Single tool result | under 500 tokens (state summaries under 500) |
| Session brief (`open_campaign`) | under 1,200 tokens, once per session |
| Rules cheat sheet in system prompt | under 1,500 tokens |
| Retrieved lore per turn | under 600 tokens (top 3 chunks, truncated) |
| Full session context budget | well under 8k, leaving room for history |

Add a test that fails when a tool's schema or typical output exceeds its budget.

---

## Where we are (December 2026)

| Piece | State |
|---|---|
| `core/homebrew_rules` | Library with one module per part of the game: dice (seeded, logged), checks, conditions, creatures (sheet vs state), combat and initiative, magic, advancement, items, calendar, campaign folder with event log and undo. 112 tests. |
| `core/data`, `core/schemas` | All core rules as JSON, with a JSON Schema per file. Setting data layered on top (`settings/<s>/data`, `setting.json` removals). |
| `spellbook` MCP server | Authoring server on top of the library: spells (core + setting, structured format), NPCs as creature sheets (core templates + setting characters), working setting. 15 tools. |
| `rules_engine` MCP server | Play server on top of `Campaign` (design: https://claude.ai/artifact/SKrYkfKDxxTjYBi3zn6U9v): 12 play tools, plus 11 campaign setup, downtime and adventure tools with `--profile author`. Campaigns are played as linked adventures with a story memory and a session brief (design: https://claude.ai/artifact/Q3pehjcRv79gs7j3aBaT3Q). Tested in code and over MCP; not yet tested in a real session with Claude. |
| RAG, model hardening | Not started (RAG not needed yet; hardening blocked on hardware). |

### Decided since the first version of this roadmap

- The engine is `core/homebrew_rules`, a standalone package used by every server, not `mcp_servers/spellbook/engine/`.
- Skills are `core/data/skills.json` (with aliases), not `rules/schemas/skills.json`.
- Abilities start at 3 and can be drained to 0. Ability XP cost is 200 × the new value; skill XP cost is 100 × the new level.
- AC = 10 + armor bonus + DEX mod. Initiative = d20 + DEX, ties reroll among the tied creatures. A roll equal to the DC succeeds.
- Casting: d20 + school skill + ability vs DC 10 + spell level, MP refunded on failure; the school skill (level 1+) is required. Learning needs INT ≥ 10 + spell level. Area saves (e.g. Fireball) roll against the caster's roll.
- Untrained (level 0) skills: -5. Advantage and disadvantage in their classic form (2d20, keep highest/lowest).
- Weapon damage dice and armor bonuses come from the item data (`core/data/items.json`, setting overrides).
- Resolution rolls dice internally with a seeded, logged RNG; the dice-roller extension stays for ad-hoc rolls.
- NPCs use the creature sheet format (`core/schemas/creature.schema.json`); HP, MP and AC are computed, never stored. The old `npc.schema.json` and `rules/npc_templates` are retired.
- Two servers: `spellbook` writes content (spells, templates, setting characters); `rules_engine` runs campaigns, with a `play` profile for the table and an `author` profile that adds campaign setup and downtime.

---

## Phase 0: Foundations (done)

- ✓ Rules reconciled (see the decisions above); `basics.md` sentence fixed.
- ✓ Skills machine-readable (`core/data/skills.json`).
- ✓ Engine package (`core/homebrew_rules`); `spellbook.py` only maps tools to library calls.
- ✓ AC in derived stats; "dice throwing" removed from the server instructions.
- ✓ Seeded tests for every rule (112 in core). They are unit tests, not yet the scenario-style eval harness below.
- ✓ `get_spell_by`, `get_magic_schools` and `list_npcs` return one JSON array.
- ✓ `edit_npc` and `edit_spell` use `None` for "unchanged"; an empty value or `clear=[...]` clears optional fields.
- ✓ Typos in `rules/skills.md` fixed.
- Token budget test: moved to Phase 2, to be written against the `rules_engine` play tools.

## Phase 1: Resolution engine (library done, MCP exposure pending)

- ✓ Static sheet split from runtime state (`CreatureSheet` / `CreatureState`).
- ✓ Library actions: skill and ability checks, attack (weapon skill vs AC, damage, Sneak Attack), cast (MP, check, refund, saves, damage, conditions), damage and healing with dying and death, advancement, rests, encounters with initiative and turn order, inventory, clock, undo.
- ✓ **`rules_engine` MCP server** exposes them as coarse tools over a campaign folder (`mcp_servers/rules_engine`).
- ✓ A full fight (setup to defeat) runs on tool calls alone in the tests, with damage checked against the rolls.
- ○ Eval harness: 20 to 30 scripted scenarios ("Bandit attacks Kasaa", "cast Fireball with 8 MP left") run through the `rules_engine` tools with a seeded RNG, checking state and numbers.

**Done when:** a full fight (setup to defeat) runs on tool calls alone, every number matches a hand calculation, and every tool result stays under its budget.

## Phase 2: Campaign state and play tools

- ✓ Campaign state in the library: a campaign folder per play-through with setting, party, seed, in-game clock (setting calendar), creature states, encounter, and a `log.jsonl` event log with undo.
- ✓ Profiles: `play` (12 tools: open_campaign, get_state, check, attack, cast_spell, adjust, encounter, rest, clock, inventory, lookup, story) and `author` (adds new_campaign, adventure, create_creature, instantiate_template, party, award_xp, advance, learn_spell, undo, validate, roll). `spellbook` keeps content authoring. All of them read the same files through the library.
- ✓ Compact, fixed-shape results (`ok`, `summary`, `rolls`, `changes`, `event`; errors with `did_you_mean` or `needs_ruling`).
- ✓ Token budget test: play schemas about 1,700 tokens (budget 2,000); every tool result in the tests under 500.
- ✓ Adventures and story memory: `adventures/`, `sessions/` and `story.json` in the campaign folder; `open_campaign` starts a session and returns a brief (under 1,200 tokens); `story` (play) records beats, NPCs, factions, threads and facts, recalls details and ends the session with a recap; `adventure` (author) plans, activates and closes adventures into the chronicle.
- ○ First real sessions with Claude as the client: note which tools or results confuse the model and adjust.
- ○ Spellbook gaps for authoring: delete a spell, hide a core spell or template in a setting without editing `setting.json` by hand, look up items, species and techniques.

**Done when:** a play session runs on the `rules_engine` play tools alone, with schema tokens within budget. (12 tools instead of the planned 10: `open_campaign` and `clock` were added; the budget still holds.)

## Phase 3: Knowledge layer / RAG (not started)

Build this when setting prose outgrows what fits in context. Until then, lookups are enough. This phase needs no model to build and can be tested for retrieval quality.

- **Rules.** Generate a compact rules cheat sheet for the system prompt (within budget), plus `lookup_rule(topic)` over headings.
- **Exact lookups first.** `get_entity(name)` for species, gods, places, and NPCs handles most queries without embeddings.
- **Then retrieval.**
  - Chunk markdown by heading, with front matter (type, tags, entities).
  - Hybrid search: keyword plus a small embedding model on CPU, keeping the GPU/RAM budget for the LLM.
  - Store in SQLite (FTS5 plus vector extension) or an equivalent local store.
  - Expose `search_setting(query, k=3)`, with each chunk capped at about 200 tokens.
- **Write setting files for chunking now.** One topic per heading, explicit names, and a front-matter block.

**Done when:** at least 90% of lore questions in the eval set return the right chunk in the top 3, measured without a model.

## Phase 4: Small-model hardening

### Not blocked
- ✓ Actionable errors in the library ("unknown spell 'Fireballl', did you mean 'Fireball'?", `NeedsRuling` for undefined rules). ○ Carry the suggestions through to the spellbook's error messages.
- ✓ Protocol fallback: the engine is plain Python, callable without MCP.
- ○ Context-budget tests (see Phase 2).

### Blocked (needs target hardware)
- **Model selection and benchmarking.** Run the eval harness with the candidate model and measure tool-call success, correct state changes, and tokens used. Choose by these results, not general leaderboards.
- **Success-rate target.** Set once the first model's baseline is known.
- **Constrained decoding** (JSON schema or grammar), if the runtime supports it. Test on the target model only.
- **Thin GM loop.** A few lines of code that inject the state summary and relevant rules each turn and keep a rolling summary of history. It can be written now, but its value is only measured on the target model.

**Done when (after hardware is available):** the target model completes the scenario suite at an agreed success rate.

## Phase 5: Content and expansions (ongoing)

- ✓ Creatures as structured stat blocks (creature sheets, templates, `instantiate`).
- ✓ Techniques with machine-readable effects (`sneak_attack`, `extra_language`).
- ✓ Items and weapons with damage dice (starter list; settings extend it).
- ○ Expansions (horror, advanced health, advanced skills and abilities, continuous world): package files exist in `core/data/packages`, the loader does not apply them yet.
- ○ More spells, creatures and items per setting; random tables; encounter and loot generator.

---

## Suggested order

1. Test sessions with Claude on `rules_engine`; grow the eval harness from what they show.
2. Phase 3 when lore stops fitting in context.
3. Phase 4 "not blocked" items as they come up; "blocked" items when hardware is available.
4. Phase 5 as content needs it, expansions after the play server.

## Open decisions

- Target runtime (affects protocol fallback and constrained decoding): **deferred** until the hardware is available. Until then the MCP servers are tested with Claude as the client, then moved to the local runtime once it is chosen.
- Which expansion to support first.
