# Rules

This document contains the basic rules of this homebrew version of Dungeons and Dragons.

## Section 1 - Abilities

Each Creature in the game has six abilities defining basic characteristics:
- **Strength**: physical strength
- **Dexerity**: speed, agility, reflexes
- **Constitution**: endurance, resistance
- **Intelligence**: knowledge, logic, memory
- **Wisdom**: intuition, perception
- **Charisma**: social skills, personality

Each one is associated to a value going up from 3 and to a modifier equal to the previous value minus 10 halved (floored). In order to increase an Ability, a Creature must spend 200 experience points (XP) multiplied by the new value. So for example a Creature that wants to bring and Ability to level 14, must spend 2800 XP.

## Section 2 - Skills

A skill represent something that a Creature is able to do. A single skill is supposed to be something quite (yet not overly) specific, so here's a list of classes of skills with examples:
- **Military skills**: each one of these skills allows a Creature to use a kind of weapon (e.g. *archery*, *swordmanship*, ...)
- **Knowledge skills**: each one of these skills represents the knowledge of a Creature in a particular field (*history*, *nature*, *geography* ...)
- **Crafting skills**: each one of these skills represents the ability to create objects of a particular kind (*weapons*, *armors*, *furniture*, *potions*, ...)
- **Magic skills**: each one of these skills represents the ability to cast spells of a particular kind (*illusion*, *mind spells*, *evocations* ...)
- and other miscellanous skills like:
  - *Stealth*: moving silently and hiding
  - *Perception*: looking and listening
  - *Bluff*: lies, deception
  - *Insight*: recognize lies, 
  - etc...

Every skill has a level (starts at 0). In order to progress in a skill, a Creature must spend 100 XP multiplied by the new level. Each skill is also associated to an Ability.

Anytime a Creature uses a skill, it throws a d20 and adds the level and the bonus of the associated ability. The skill check succeeds if the total is greater than a Difficulty Class (DC).  

### Special skills:

**Vitality**: only skill that starts at level 1, a Creature has a number of health points (HP) equal to 8 plus the constitution bonus multiplied by the level in this skill. So for example if a Creature has consitution equal to 15 (bonus +2), and level 3 vitality, it has (8 + 2) * 3 = 10 * 3 = 30 HP. This skill is also used to resist sickness and poisons.

**WillPower**: a Creature has a number of magic points (MP) equal to 10 plus the wisdom bonus multiplied by the level in this skill. So for example if a Creature has wisdom equal to 12 (bonus +1), and level 5 willpower, it has (10 + 1) * 5 = 11 * 5 = 55 MP.

**Perception**: skill that represents the senses of a Creature. Used to avoid dangerous effects like area effects.

Natural weapons skills: any Creature that has any kind of natural weapons (fists, fangs, claws, ...) can gain levels in the skill corresponding to such weapon.

## Section 3 - Combat

An attack requires a Creature to hold a weapon: the attacker makes an skill check with the skill corresponding to the weapon. The DC is the Armor class of the defender, which is calculated as the bonus provided by the armor worn by the creature pluse the Dexerity bonus.

If the attack succeeds, a number of HP equal to the result of the weapon's damage dice is deducted from the defender.

## Section 4 - Magic

Each Creature that has skills that allow to use magic can learn spells that are associated to such skill. Each spell is defined by the following attributes:
- *Name*: used to identify the spell
- *Type*: the type of the spell, associated to a skill
- *Level*: the level of the spell
- *MP*: the amount of Magic Points the spell costs
- *Casting time*: amount of rounds/actions needed to cast the spell
- *Effect*: effect of the spell

In order to cast the spell, after spending the casting time and the MP, the caster needs to pass a check on the skill to cast the spell, with DC equal to 10 plus the spell's level. If the check succeeds, the spell is casted, if it fails, the MP are refunded.