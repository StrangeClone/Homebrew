# Character Creation Workflow

This workflow is to be followed while creating characters (both playing and not playing). All its results must be saved in a .md file with the name of the Character. In case of a playing character, the workflow is to be carried out step by step with the user. In the case of an NPC, the process is to be executed without reflecting every step in the output, especially if there's information about the character that the player should not know for plot needs.

Feel free to create new spells, items and techniques if needed.

Especially for secondary NPCs, it may not be necessary to determine every single detail of a Character. If not all details are needed, this workflow can be carried out only in part, writing a note that marks the result as incomplete and specifying which elements haven't been defined still. The the workflow can be completed in a second moment, but only if needed.

## Step 1 - Define Character Concept

Define the Character concept, including:
- name, sex, age
- specie
- personality, job, ideals, objectives
- background, relationships

According to the background, also define a budget of XP, for example: 500 XP for someone who hasn't a lot of experience (young adults); 1000XP for someone who has experience but isn't an expert yet (e.g. adult in 30s or someone older but not specialized), 5000XP or more for experts and veterans.

## Step 2 - Determine Ability scores, skills and techniques

Determine ability scores in one of the following ways:
- **Elite**: this methodology generates results above average, so it should be used only for playing characters and important NPCs
  - throw 6 series of 4d6kh3
  - according to the concept, give the highest scores to the most important Abilities, and the others to less important ones
- **Standard**: this methodology generates results in average, so it should be used for secondary NPCs
  - throw 6 series of 3d6
  - according to the concept, give the highest scores to the most important Abilities, and the others to less important ones

At this point, add bonuses and characteristics granted by the specie to the Creature's data (modifying Abilities if needed). Refer to the corresponding file.

Considering the concept, determine the skills, deducting the correct amount of XP from the budget after every skill advancements. At this point, techniques can be determined. For every technique requirements must be checked and met, and the XP cost must be deducted from the budget.

The XP budget doesn't have to be spent completely.

## Step 3 - Determine Spells and Items

Considering the concept and the skills, determine which spells the Character can cast (if any), always remembering that a Creature can cast a spell only if they have levels in the corresponding skill and if they have an Intelligence score equal to 10 plus the spell level;

Considering the concept and the skills, determine the money and the items (some of them may be magical if needed) that the Character has (both the ones that is carrying and the ones that has left somewhere).

## Step 4 - Determine details

Determine details that, even if possibly irrelevant for the rules and the plot, are nonetheless intresting. Such details include, but are not limited by:
- personality quirks
- particular words or expressions while speaking
- details in appearence and clothing

## Note about file format

The .md file must contain data in the following format (again, it is allowed to fill only a part of the field presented below if the character has only been partially defined):
- **Name**: (string)
- **Age**: (int) and possibly date of birth if available
- **Sex**: (string)
- **Specie**: (string) specie name
- **Appearance**: (string) how do they look like
- **Description**: (string) a description of the job, the lifestyle, the personality, etc.
- **Background**: (string) the story of the character so far (with dates if possible)
- **Ability scores**: (table) scores and associated bonuses
- **Skills**: (table) skills and associated levels
- **Techniques**: (list) techniques
- **Availabel XP**: (int) the XP the character has
- **Spells**: (list) available spells
- **Items**: (list) character's item
- **Details**: (str) details defined in step 4