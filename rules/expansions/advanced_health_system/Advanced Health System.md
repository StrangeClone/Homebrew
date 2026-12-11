# Advanced Health System

Dependencies: none

*Important note: the content of this file require non-trivial calculations and a wide amount of extra values to track. It should not be played without an app managing all the calculations under the hood, with a clear user interface*

*Important note: the following content is inspired by Rimworld health system*

This is a system that binds abilities scores to the state of body of a creature, rather than making them fixed. The fundamental unit of the system is the body part: it is characterized by the following attributes:
- **name**: unique name (inside a body)
- **parent**: the parent body part of this part (must be null for the root)
- **Quality**: measure of how good a part is (average value is 1.0, min value is 0.0, varies from one individual to another)
- **base HP**: a number used to define the HP of the body part (must be 0 for the root)
- **contributions**: a set of couples (ability, contribution) defining for which abilities the current part is relevant
- **parent coverage**: statistic weight for the chance of being hit when a hit lands on the parent part (see hit assigment)
- **coverage**: statistic weight for the chance of receive damage when a hit lands on this part (see hit assignment)

Each body part may be made of many others, of which it is the parent.

In this system, the global HP system is replaced by a HP count for each body part. The max HP of a part is given by ```base HP * quality * vitality level```. Some body parts should be labeled as "vital", causing death when destroyed (heart, brain, lungs).

Each body part cotributes to an ability in the following way:

```
contribution = quality * (current HP / max HP) * ability contribution
```

If a part is destroyed (current HP put to 0), then all its children are destroyed as well. A destroyed part has parent coverage equal to 0.

The value of an ability is given by the sum of all the contributions (rounded to closest integer).

## Hit assignment

When a creature is hit by an attack, determine which part is hit using the following algorithm:
1. starting with the root as current body part
2. sample a body part using the "parent coverages" of the children as their weights and the "coverage" of the current part as weight. If the sampled part is the current one, assign the damage (point 3), else repeat this point for the sampled body part. Note that if a part has no children, the only weight is the "coverage", i.e. it's hit authomatically.
3. deduct the damage from the current HP of the part. If this destroys it but there is excess damage, come back to point 2 for the parent of the current part and assign the extra damage to another part.

## Quality definition

Usually abilities are determined throwing dices. In this system, the quality of each body part determines the values of the ability scores, hence such quality must be determined throwing dices:
1. throw one set of dices (4d6 keeping the top 3) for each body part. For twin body parts (e.g. the two eyes, the two hands, the two legs ...) it is advisable to throw a single set for both.
2. assign every set of dices to a single body part's quality, or to two twin parts (if for such twin parts a single throw were done), divinding the result by 10 (since the average value for the quality is 1.0, as stated above)
3. determine the total ability scores as stated by the equation above

## Ability improvements

Usually ability are improved by spending XP. In this system, XP are spent to improve quality of the body parts with training. The amount of XP required to improve quality by 0.1 is given by ```20 * new quality value * sum of part contributions```. It is adivisable, but not compulsory, to define a list of "trainings", similar to real life ones, that improve more then one body part at a time.

## Creature templates

For every specie of creatures one should define a set of body parts, so that when all the body parts have quality 1, the creature has the abilties it would have without this system.