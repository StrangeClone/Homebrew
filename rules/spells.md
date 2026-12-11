# Spells

This is a list of examples of spells. First, a list of magic skills:
- **Abjuration**: Protecting creatures and objects, warding off hostile effects
- **Alteration**: changing the nature of objects and creatures
- **Divination**: seeing things in the past, present and future
- **Evocation**: creating energy and objects from nothing
- **Healing**: the misterious knowledge of the celestial planes, healing souls and bodies
- **Illusion**: creating false sounds, images and perceptions or hiding things from sight
- **Mind**: manipulating emotions, memories and behaviour
- **Necromancy**: also called dark magic, manipulates souls and bodies

To learn a spell, a Creature must have a skill to cast spells of spell's type, an Intelligence score equal to 10 plus the spell level and spend an amount of hours studying the spell equal to the level multiplied by 3.

**IMPORTANT**: In the spell list, anytime the text requires a skill check to avoid negative results from spells, the DC is implicitly the result of the spellcaster skill check to cast the spell.

---

## Spell Schema

Each magic school has a corresponding `.json` file in the `spells/` directory (e.g., `evocation.json`, `healing.json`). Each file contains an array of spell objects following this JSON schema:

```json
{
  "name": "<Spell Name>",
  "school": "<Abjuration | Alteration | Divination | Evocation | Healing | Illusion | Mind | Necromancy>",
  "type": "<same as school>",
  "level": <number>,
  "mp": <number>,
  "casting_time": "<an action | a bonus action | a reaction (description) | X minutes>",
  "range": "<self | self (Xm cone/line/radius) | touch | X meters | unlimited>",
  "effect": "<free text>"
}
```

### Field Rules

| Field | Required | Notes |
|-------|----------|-------|
| `name` | Yes | Spell display name (e.g. "Fireball") |
| `school` / `type` | Yes | Must be one of the 8 schools listed above |
| `level` | Yes | 0 = cantrip; higher level = harder to learn and more powerful |
| `mp` | Yes | Mana cost to cast the spell |
| `casting_time` | Yes | Most spells cost an action; reactions should note their trigger |
| `range` | Yes | Use `self` for spells affecting only the caster; `self (Xm cone/line)` for area spells originating from the caster; `touch` for contact spells; a distance for targeted spells; `unlimited` for spells with no distance constraint |
| `effect` | Yes | Full description of what the spell does. Any skill check DC is implicitly the caster's skill roll result unless stated otherwise |

---

Refer to the `spells/` directory for all spells in the game.
