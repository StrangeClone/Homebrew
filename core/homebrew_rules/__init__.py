"""homebrew_rules: the Homebrew RPG core rules as a reusable Python library.

One module per part of the game; every rule value comes from the JSON in ``core/data``::

    from homebrew_rules import Ruleset, Creature, CreatureSheet, DiceRoller, skill_check

    rules = Ruleset(setting="Elerin")
    bandit = Creature(CreatureSheet.from_dict(rules.templates["bandit"]), None, rules)
    print(bandit.hp_max, bandit.ac)
    print(skill_check(bandit, "stealth", DiceRoller(seed=1), dc=12).summary())

For play with saved state, open a :class:`Campaign` folder.
"""
from .abilities import Ability, AbilityScores, validate_generated_scores
from .advancement import (advance_ability, advance_skill, award_xp, learn_technique, requirement_failures,
                          xp_spent)
from .calendar import Calendar, GameTime
from .campaign import Campaign, CampaignLocked
from .characters import CreatureStore, derived_stats, normalize_sheet
from .combat import AttackResult, Combatant, Encounter, attack, roll_initiative
from .conditions import ActiveCondition, Condition
from .creature import Creature, CreatureSheet, CreatureState
from .dice import DiceExpression, DiceRoller, Roll, ScriptedRoller, resolve_advantage
from .errors import InvalidAction, NeedsRuling, NotFound, RulesError
from .formulas import Formula, FormulaError
from .items import Inventory, InventoryEntry, Item
from .magic import (CastResult, Spell, SpellCatalog, cast_spell, check_learn, describe_casting_time, describe_range,
                    learn_spell, parse_casting_time, parse_range)
from .ruleset import DEFAULT_DATA_DIR, DEFAULT_SETTINGS_DIR, Ruleset, find_setting_dir
from .skills import CheckResult, Skill, ability_check, skill_check

__version__ = "0.2.0"
