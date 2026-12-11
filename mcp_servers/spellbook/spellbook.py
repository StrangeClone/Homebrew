"""Spellbook MCP server: spells, NPCs and the working setting.

All rules logic lives in the ``homebrew_rules`` library (``Homebrew/core``). This file only keeps the
server's configuration (folders, working setting) and turns each MCP tool into library calls.
"""
import json
import sys
from pathlib import Path
from sys import argv

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    class FastMCP:
        """Lightweight fallback when mcp package is not installed."""
        def __init__(self, *args, **kwargs):
            pass
        def tool(self):
            def decorator(fn):
                return fn
            return decorator
        def run(self):
            print("FastMCP not installed. Please run: pip install mcp")

HOMEBREW_DIRECTORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HOMEBREW_DIRECTORY / 'core'))

from homebrew_rules import Ruleset, RulesError  # noqa: E402
from homebrew_rules import characters, schemas  # noqa: E402
from homebrew_rules.magic import SpellCatalog, describe_casting_time, describe_range, parse_casting_time, parse_range, slug  # noqa: E402
from homebrew_rules.ruleset import DEFAULT_DATA_DIR  # noqa: E402


# Usage: spellbook.py [rules_directory [settings_directory [data_directory]]]
rules_directory = Path(argv[1]) if len(argv) > 1 else HOMEBREW_DIRECTORY / 'rules'
settings_directory = Path(argv[2]) if len(argv) > 2 else rules_directory.parent / 'settings'
# Main data shared by every setting (abilities, skills, formulas, spells...): Homebrew/core/data.
# Each setting can add, override or remove entries in <settings_directory>/<setting>/data.
data_directory = Path(argv[3]) if len(argv) > 3 else DEFAULT_DATA_DIR
spells_directory = data_directory / 'spells'
SETTING_DATA_SUBDIRECTORY = 'data'
# NPCs are creature sheets (core/schemas/creature.schema.json): generic templates (e.g. Bandit, Guard) in
# <data_directory>/creatures, specific characters in <settings_directory>/<working setting>/data/creatures.
CREATURES_SUBDIRECTORY = 'creatures'

# The "working setting": name of the directory (inside settings_directory) whose data (spells, characters...)
# is used on top of the core data. It is None until set_setting is called.
working_setting: str | None = None

# Formulas, skill names and magic schools come from the core rules data (Homebrew/core/data), plus the
# working setting's own data when one is set (see _rules()).
RULES = Ruleset(data_directory)
schools = [school.capitalize() for school in RULES.schools]

mcp = FastMCP("Spellbook", instructions=
"""
*Note: this server is still under development*
This server purpose is to provide a wide variety of tools to allow a LLM to run RPG games consistently, by allowing storing and retrieval of a wide range 
of data:
- spells (querying, filtering, adding, editing, magic schools)
- NPCs (creating, editing, saving, schema validation, markdown export, and spell integration)
- settings (set_setting selects the working setting)

Spell storage: the core spells (shared by every setting) are in core/data/spells; spells that only exist in
one setting are in settings/<setting>/data/spells and are visible only while that setting is the working
setting. A setting can also hide core spells by listing them under "remove" -> "spells" in
settings/<setting>/data/setting.json. Spells are stored in a structured format (casting_time, range and
duration are objects); add_spell and edit_spell accept plain text such as "an action" or "20 meters".

NPC storage: NPCs are creature sheets (see get_npc_schema). Generic templates (e.g. Bandit, kind "template")
are stored in core/data/creatures (use template=True); specific characters (kind "npc" or "pc") are stored in
settings/<working setting>/data/creatures. Call set_setting before creating or looking for specific
characters: without a working setting only the templates are visible and new characters cannot be saved
(unless an explicit filepath is given to save_npc). Skills, abilities, species, items and spells can be
given by name ("Swordsmanship", "Strength", "Kasun"); they are stored by id. HP, MP and AC are computed
from the rules each time (get_npc returns them under "derived"), never stored.
""")

# ==============================================================================
# Library objects for the current configuration
# (built on each call, so tests and set_setting can change the folders at any time)
# ==============================================================================

def _rules() -> Ruleset:
    """Core data plus the working setting's data (rebuilt on each call, so it always matches the files)."""
    return Ruleset(data_directory, setting=working_setting, settings_dir=settings_directory)

def _schools() -> list[str]:
    return [school.capitalize() for school in _rules().schools]

def _get_npc_templates_directory() -> Path:
    return data_directory / CREATURES_SUBDIRECTORY

def _list_settings() -> list[str]:
    """Names of the available settings (the sub-directories of the settings directory)."""
    if not settings_directory.is_dir():
        return []
    return sorted(p.name for p in settings_directory.iterdir() if p.is_dir() and not p.name.startswith('.'))

def _resolve_setting(name: str) -> str | None:
    """Canonical name of an existing setting (case-insensitive). Only existing directory names are accepted,
    so path separators or '..' can never escape the settings directory."""
    target = name.strip().lower()
    for setting in _list_settings():
        if setting.lower() == target:
            return setting
    return None

def _get_characters_directory() -> Path | None:
    if working_setting is None:
        return None
    return settings_directory / working_setting / SETTING_DATA_SUBDIRECTORY / CREATURES_SUBDIRECTORY

def _catalog() -> SpellCatalog:
    """Core spells (spells_directory) layered under the working setting's spells, minus its removals."""
    rules = _rules()
    setting_spells = rules.setting_data_dir / 'spells' if rules.setting_data_dir else None
    if setting_spells is None and working_setting is not None:
        setting_spells = settings_directory / working_setting / SETTING_DATA_SUBDIRECTORY / 'spells'
    return SpellCatalog(spells_directory, _schools(), setting_directory=setting_spells,
                        removed=rules.removed.get('spells', ()))

def _store() -> characters.CreatureStore:
    """Characters (and setting-only templates) of the working setting first, then the core templates."""
    return characters.CreatureStore(_get_npc_templates_directory(), _get_characters_directory(),
                                    removed=_rules().removed.get('creatures', ()))

def _no_save_folder_error() -> str:
    return ("Error: no working setting is set, so the server doesn't know where to save specific characters. "
            "Call set_setting first, or pass template=True to save a generic NPC template "
            "(or an explicit filepath to save_npc).")

def _normalize(data: dict, kind: str | None = None) -> tuple[dict, list[str]]:
    return characters.normalize_sheet(data, _rules(), _catalog(), kind=kind)

def _warnings_text(warnings: list[str]) -> str:
    if not warnings:
        return ""
    text = " Warning: " + "; ".join(warnings) + "."
    if any(w.startswith("spell ") for w in warnings):
        text += " You can add missing spells with add_spell."
    return text

def _view(sheet: dict, path: Path | None = None) -> dict:
    """The sheet as returned by the tools: stored fields plus the computed HP/MP/AC and where it is stored."""
    view = dict(sheet)
    view['derived'] = characters.derived_stats(sheet, _rules())
    if path is not None:
        view['source'] = _store().origin(path)
    return view

def _parse_json_object(text: str, label: str = "npc_json") -> dict | str:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return f"Error: invalid JSON in {label}: {e}" if label else f"Error: invalid JSON: {e}"
    if not isinstance(data, dict):
        return "Error: npc_json must decode to a JSON object"
    return data

# ==============================================================================
# Spell MCP Tools
# ==============================================================================

def _spell_source(directory) -> str:
    return f"setting {working_setting}" if directory is not None and directory != spells_directory else "core"

def _structured_fields(casting_time: str = '', range: str = '', duration: str = '', damage: str = '',
                       damage_type: str = '', heal: str = '', save_skill: str = '', save_on_success: str = '',
                       targets: str = '', summary: str = '', effect: str = '') -> dict:
    """Turns the tools' plain-text arguments into the structured spell fields (only the ones given)."""
    out: dict = {}
    if casting_time.strip():
        out['casting_time'] = parse_casting_time(casting_time)
    if range.strip():
        out['range'], area = parse_range(range)
        if area:
            out['area'] = area
    if duration.strip():
        out['duration'] = parse_duration(duration)
    if damage.strip():
        out['damage'] = {'dice': damage.strip().replace(' ', '')}
        if damage_type.strip():
            out['damage']['type'] = damage_type.strip().lower()
    if heal.strip():
        out['heal'] = {'dice': heal.strip().replace(' ', '')}
    if save_skill.strip():
        skill = _rules().try_skill(save_skill)
        if skill is None:
            raise RulesError(f"unknown skill '{save_skill}' for the save")
        out['save'] = {'skill': skill.id, 'dc': 'caster_roll'}
        if save_on_success.strip():
            out['save']['on_success'] = save_on_success.strip().lower()
    if targets.strip():
        out['targets'] = targets.strip().lower().replace(' ', '_')
    if summary.strip():
        out['summary'] = summary.strip()
    if effect.strip():
        out['effect'] = effect.strip()
    return out

_DURATION_UNITS = {'round': 'round', 'rounds': 'round', 'minute': 'minute', 'minutes': 'minute',
                   'hour': 'hour', 'hours': 'hour', 'day': 'day', 'days': 'day'}

def parse_duration(text: str) -> dict:
    """"instant", "permanent", "until next turn", "1 hour", "10 minutes (concentration)"."""
    raw = text.strip().lower()
    concentration = 'concentration' in raw
    raw = raw.replace('(concentration)', '').replace('concentration,', '').replace('concentration', '').strip(' ,')
    if raw in ('instant', 'instantaneous'):
        out = {'unit': 'instant'}
    elif raw == 'permanent':
        out = {'unit': 'permanent'}
    elif raw.replace('_', ' ') in ('until next turn', 'until the next turn', "until the caster's next turn"):
        out = {'unit': 'until_next_turn'}
    else:
        parts = raw.replace('an ', '1 ').replace('a ', '1 ').split()
        if len(parts) != 2 or not parts[0].isdigit() or parts[1] not in _DURATION_UNITS:
            raise RulesError(f"duration '{text}' not understood; use e.g. 'instant', '1 hour', '10 minutes', "
                             f"'permanent' or 'until next turn'")
        out = {'value': int(parts[0]), 'unit': _DURATION_UNITS[parts[1]]}
    if concentration:
        out['concentration'] = True
    return out

def _check_spell_schema(spell: dict) -> str | None:
    """Validates a spell against core/schemas/spell.schema.json (skipped if jsonschema is not installed)."""
    return schemas.validate(spell, 'spell')

@mcp.tool()
def get_spell(name: str) -> str:
    """
    Retrieves the data associated to the spell passed as parameter.
    "source" says whether the spell is a core spell or belongs to the working setting.
    """
    spell, _, directory = _catalog().find(name)
    if spell is None:
        return f"Error: could not find spell '{name}'. Please check spelling."
    return json.dumps(dict(spell, source=_spell_source(directory)), indent=2, ensure_ascii=False)

@mcp.tool()
def add_spell(name: str, school: str, level: int, mp: int, casting_time: str, range: str, effect: str,
              summary: str = '', duration: str = 'instant', targets: str = '', damage: str = '',
              damage_type: str = '', heal: str = '', save_skill: str = '', save_on_success: str = '',
              setting_specific: bool = False) -> str:
    """
    Adds a spell. Arguments:
    - name: Spell name
    - school: One of magic schools (use get_magic_schools to list valid schools)
    - level: Non-negative integer (0 = cantrip)
    - mp: Non-negative integer (magic points)
    - casting_time: "an action", "a bonus action", "a reaction (when attacked)", "10 minutes", "1 hour"
    - range: "self", "touch", "unlimited", "20 meters", or with an area: "self (4.5 meter cone)", "30 meters (6 meter radius)"
    - effect: Description of spell effect
    Optional:
    - summary: one short line shown in tool results
    - duration: "instant" (default), "1 hour", "10 minutes (concentration)", "permanent", "until next turn"
    - targets: self, one_creature, one_creature_or_object, creatures_in_area, point, object
    - damage / damage_type: dice such as "2d6" and a type such as "fire"; heal: dice healed
    - save_skill / save_on_success: skill the target rolls against the caster's roll; half, negates, ends or reveals
    - setting_specific: True to store the spell only in the working setting (settings/<setting>/data/spells);
      False (default) adds it to the core spells shared by every setting.
    """
    catalog = _catalog()
    canonical_school = catalog.normalize_school(school)
    if not canonical_school:
        return f'Error: unrecognized school "{school}"; valid schools are: {catalog.schools}'
    if setting_specific and working_setting is None:
        return "Error: no working setting is set; call set_setting first to add a setting-specific spell."
    try:
        spell = {'id': slug(name), 'name': name.strip(), 'school': canonical_school.lower(), 'level': level, 'mp': mp}
        spell.update(_structured_fields(casting_time=casting_time, range=range, duration=duration, damage=damage,
                                        damage_type=damage_type, heal=heal, save_skill=save_skill,
                                        save_on_success=save_on_success, targets=targets, summary=summary,
                                        effect=effect))
        spell.setdefault('effect', effect)
        if level >= 0 and mp >= 0:
            problem = _check_spell_schema(spell)
            if problem:
                return f"Error: invalid spell ({problem})"
        catalog.add(spell, setting_specific=setting_specific)
    except RulesError as e:
        return f"Error: {e.message}"
    where = f" in setting {working_setting}" if setting_specific else ""
    return f'Spell saved correctly{where}'

@mcp.tool()
def get_spell_by(name: str = '', school: str = '', level: int | tuple[int, int] | None = None,
                 mp: int | tuple[int, int] | None = None, casting_time: str = '', range: str = '') -> str:
    """
    Returns a list of spell names matching the passed filters. Note that:
    - name can match partially (case-insensitive)
    - school matches case-insensitively
    - casting_time and range match by meaning ("an action", "a reaction", "10 minutes", "self", "30 meters")
    - level, mp can be specified exactly or as ranges [min, max]
    Core spells and the working setting's spells are searched.
    Returns a JSON array of spell names, or "No matching spells".
    """
    spells = _catalog().filter(name=name, school=school, level=level, mp=mp, casting_time=casting_time, range=range)
    if not spells:
        return 'No matching spells'
    return json.dumps([s['name'] for s in spells], ensure_ascii=False)

_SPELL_CLEARABLE = ('summary', 'duration', 'targets', 'damage', 'damage_type', 'heal', 'save', 'save_skill',
                    'save_on_success', 'area')
_SPELL_REQUIRED_TEXT = ('school', 'casting_time', 'range', 'effect')

@mcp.tool()
def edit_spell(name: str, school: str | None = None, level: int | None = None, mp: int | None = None,
               casting_time: str | None = None, range: str | None = None, effect: str | None = None,
               summary: str | None = None, duration: str | None = None, targets: str | None = None,
               damage: str | None = None, damage_type: str | None = None, heal: str | None = None,
               save_skill: str | None = None, save_on_success: str | None = None, clear: list[str] | None = None,
               setting_specific: bool = False) -> str:
    """
    Edits the spell with the name passed as parameter (same formats as add_spell).
    - A field left out (null) is not changed.
    - An empty string clears an optional field: summary, duration, targets, damage, damage_type, heal,
      save_skill (removes the save), save_on_success. clear=["damage", "area", ...] does the same by name
      ("area" removes the area of effect; a new range without an area also removes it).
    - school, casting_time, range, effect, level and mp can be changed but not cleared.
    If school is changed, the spell is automatically moved to the new school file.
    The spell is changed where it is stored (core or the working setting). With setting_specific=True a core
    spell is not changed: a modified copy is saved in the working setting, and replaces the core spell there.
    """
    catalog = _catalog()
    spell, _, _ = catalog.find(name)
    if spell is None:
        return f"Error: could not find spell '{name}'. Please check spelling."
    texts = {'school': school, 'casting_time': casting_time, 'range': range, 'effect': effect}
    for key in _SPELL_REQUIRED_TEXT:
        if texts[key] is not None and not texts[key].strip():
            return f"Error: {key} cannot be cleared"
    if school and not catalog.normalize_school(school):
        return f'Error: unrecognized school "{school}"; valid schools are: {catalog.schools}'
    if setting_specific and working_setting is None:
        return "Error: no working setting is set; call set_setting first to make a setting-specific version."
    to_clear = set(clear or ())
    unknown = to_clear - set(_SPELL_CLEARABLE)
    if unknown:
        return f"Error: cannot clear {sorted(unknown)}; clearable fields are {list(_SPELL_CLEARABLE)}"
    for key, value in (('summary', summary), ('duration', duration), ('targets', targets), ('damage', damage),
                       ('damage_type', damage_type), ('heal', heal), ('save_skill', save_skill),
                       ('save_on_success', save_on_success)):
        if value is not None and not value.strip():
            to_clear.add(key)
    try:
        changes = _structured_fields(casting_time=casting_time or '', range=range or '',
                                     duration=duration or '', damage=damage or '',
                                     damage_type=(damage_type or '') if damage else '', heal=heal or '',
                                     save_skill=save_skill or '', save_on_success=(save_on_success or '') if save_skill else '',
                                     targets=targets or '', summary=summary or '', effect=effect or '')
        if range and 'area' not in changes:
            to_clear.add('area')
        # sub-fields edited on their own keep the rest of the object
        if damage_type and not damage:
            if 'damage' not in spell:
                return "Error: the spell has no damage; give damage dice too"
            changes['damage'] = dict(spell['damage'], type=damage_type.strip().lower())
        if save_on_success and not save_skill:
            if 'save' not in spell:
                return "Error: the spell has no save; give save_skill too"
            changes['save'] = dict(spell['save'], on_success=save_on_success.strip().lower())
        if 'damage_type' in to_clear and 'damage' not in to_clear:
            base = changes.get('damage', spell.get('damage'))
            if base:
                changes['damage'] = {k: v for k, v in base.items() if k != 'type'}
        if 'save_on_success' in to_clear and not to_clear & {'save', 'save_skill'}:
            base = changes.get('save', spell.get('save'))
            if base:
                changes['save'] = {k: v for k, v in base.items() if k != 'on_success'}
        remove = {'save' if k == 'save_skill' else k for k in to_clear} - {'damage_type', 'save_on_success'}
        for key in remove:
            changes.pop(key, None)
        if level is not None:
            changes['level'] = level
        if mp is not None:
            changes['mp'] = mp
        if 'id' in spell:  # structured format: check the result before writing it
            preview = {k: v for k, v in dict(spell, **changes).items() if k not in remove}
            if school:
                preview['school'] = school.strip().lower()
            problem = _check_spell_schema(preview)
            if problem:
                return f"Error: invalid spell ({problem})"
        catalog.edit(name, changes, school=school or None, school_fields=('school', 'type') if 'type' in spell else ('school',),
                     setting_specific=setting_specific or None, remove=remove)
    except RulesError as e:
        return f"Error: {e.message}"
    return 'Spell edited' + (f" (setting-specific version saved in {working_setting})" if setting_specific else '')

@mcp.tool()
def get_magic_schools() -> str:
    """
    Returns the available magic schools as a JSON array (core schools plus any the working setting adds).
    """
    return json.dumps(_schools())

# ==============================================================================
# Setting MCP Tools
# ==============================================================================

@mcp.tool()
def set_setting(name: str = "") -> str:
    """
    Sets the working setting: the setting (a directory inside the settings directory) where the current
    campaign or adventure takes place. Its own data (settings/<name>/data) is used on top of the core data:
    its spells, and its characters, which are saved in, and searched in, settings/<name>/data/creatures.
    Generic NPC templates (core/data/creatures) are always available.
    The name is matched case-insensitively against the existing settings.
    Call it with an empty name to clear the working setting (e.g. for tests or one-shot adventures not
    tied to any setting): specific characters can then not be saved, unless an explicit filepath is given.
    """
    global working_setting
    if not name or not name.strip():
        working_setting = None
        return ("Working setting cleared. Only NPC templates are available; specific characters cannot be "
                "saved until a setting is set.")
    canonical = _resolve_setting(name)
    if canonical is None:
        available = _list_settings()
        return f"Error: unknown setting '{name}'. Available settings: {available if available else 'none'}"
    working_setting = canonical
    return f"Working setting set to '{canonical}'. Specific characters are saved in {_get_characters_directory()}"

# ==============================================================================
# NPC MCP Tools
# ==============================================================================

@mcp.tool()
def get_npc_schema() -> str:
    """
    Returns the JSON Schema of an NPC (a creature sheet). Tools also accept names instead of ids
    ("Swordsmanship" for melee_fight.swords) and the older NPC fields (specie, age, available_xp...).
    """
    return json.dumps(schemas.bundled('creature'), indent=2)

def _fields_to_npc(name: str, species: str, age, sex: str, description: str, background: str, appearance: str,
                   abilities, skills, techniques, spells, items, languages, details: str, available_xp: int,
                   incomplete, notes: str) -> dict:
    data: dict = {'name': name.strip()}
    for key, value in (('species', species), ('sex', sex), ('description', description),
                       ('background', background), ('appearance', appearance), ('details', details),
                       ('notes', notes)):
        if value and value.strip():
            data[key] = value.strip()
    if age is not None and age >= 0:
        data['age'] = age
    if available_xp is not None and available_xp >= 0:
        data['available_xp'] = available_xp
    for key, value in (('abilities', abilities), ('skills', skills), ('techniques', techniques),
                       ('spells', spells), ('items', items), ('languages', languages)):
        if value is not None:
            data[key] = value
    if incomplete not in (None, False, []):
        data['incomplete'] = incomplete
    return data

@mcp.tool()
def create_npc(
    name: str,
    npc_json: str = "",
    species: str = "Human",
    age: int = -1,
    sex: str = "",
    description: str = "",
    background: str = "",
    appearance: str = "",
    abilities: dict | None = None,
    skills: dict | None = None,
    techniques: list | None = None,
    spells: list | None = None,
    items: list | None = None,
    languages: list | None = None,
    details: str = "",
    available_xp: int = 0,
    incomplete: list | bool | None = None,
    notes: str = "",
    kind: str = "npc",
    template: bool = False,
    setting_specific: bool = False
) -> str:
    """
    Creates a new NPC (a creature sheet) and saves it as a JSON file.
    Can accept either a full JSON payload via npc_json (creature sheet or older NPC format) or individual arguments.
    - abilities: {"strength": 12, ...} (missing abilities default to 10); skills: {"Stealth": 1, "Swordsmanship": 2}
    - techniques: ids or names ("Sneak Attack"); spells: spell names; items: names or {"name", "id", "qty", "equipped", "note"}
    - kind: "npc" or "pc" for specific characters; template=True makes a generic template (kind "template")
    Specific characters are saved in settings/<working setting>/data/creatures (call set_setting first).
    Templates are saved in core/data/creatures, or in the working setting with setting_specific=True.
    """
    if npc_json and npc_json.strip():
        data = _parse_json_object(npc_json)
        if isinstance(data, str):
            return data
        if not data.get('name'):
            data['name'] = name.strip()
    else:
        data = _fields_to_npc(name, species, age, sex, description, background, appearance, abilities,
                              skills if skills is not None else {'Vitality': 1}, techniques, spells, items,
                              languages, details, available_xp, incomplete, notes)
    try:
        sheet, warnings = _normalize(data, kind='template' if template else (data.get('kind') or kind))
    except RulesError as e:
        return f"Error: {e.message}"
    store = _store()
    if store.find(sheet['name'])[0] is not None or store.find(sheet['id'])[0] is not None:
        return f"Error: NPC '{sheet['name']}' already exists. Use edit_npc to modify existing characters."
    try:
        saved_path = store.save(sheet, setting_specific=setting_specific)
    except RulesError:
        return _no_save_folder_error()
    return f"NPC '{sheet['name']}' created and saved to {saved_path}." + _warnings_text(warnings)

_NPC_TEXT_FIELDS = ('species', 'sex', 'description', 'background', 'appearance', 'details', 'notes')
_NPC_CLEARABLE = _NPC_TEXT_FIELDS + ('age', 'available_xp', 'techniques', 'spells', 'items', 'languages',
                                     'incomplete', 'template')

@mcp.tool()
def edit_npc(
    name: str,
    npc_json: str = "",
    species: str | None = None,
    age: int | None = None,
    sex: str | None = None,
    description: str | None = None,
    background: str | None = None,
    appearance: str | None = None,
    abilities: dict | None = None,
    skills: dict | None = None,
    techniques: list | None = None,
    spells: list | None = None,
    items: list | None = None,
    languages: list | None = None,
    details: str | None = None,
    available_xp: int | None = None,
    incomplete: list | bool | None = None,
    notes: str | None = None,
    clear: list[str] | None = None,
    setting_specific: bool = False
) -> str:
    """
    Edits an existing NPC, modifying the specified fields or applying a partial JSON patch (npc_json).
    - A field left out (null) is not changed.
    - abilities and bio fields (age, description...) are merged key by key; skills, techniques, spells,
      items and languages replace the whole list.
    - An empty string clears a text field (species, sex, description, background, appearance, details, notes),
      an empty list clears a list, incomplete=false clears the incomplete marks, and clear=["age", ...] clears
      fields by name. In npc_json, a null value clears the field.
    The NPC is changed where it is stored. With setting_specific=True a core template is not changed:
    a modified copy is saved in the working setting.
    """
    store = _store()
    sheet, filepath = store.find(name)
    if sheet is None:
        return f"Error: could not find NPC '{name}'. Please check spelling."
    if npc_json and npc_json.strip():
        patch = _parse_json_object(npc_json)
        if isinstance(patch, str):
            return patch
    else:
        unknown = set(clear or ()) - set(_NPC_CLEARABLE)
        if unknown:
            return f"Error: cannot clear {sorted(unknown)}; clearable fields are {list(_NPC_CLEARABLE)}"
        patch = {key: None for key in clear or ()}
        texts = {'species': species, 'sex': sex, 'description': description, 'background': background,
                 'appearance': appearance, 'details': details, 'notes': notes}
        for key, value in texts.items():
            if value is not None:
                patch[key] = value.strip() or None
        if age is not None:
            patch['age'] = age
        if available_xp is not None:
            patch['available_xp'] = available_xp
        for key, value in (('skills', skills), ('techniques', techniques), ('spells', spells),
                           ('items', items), ('languages', languages)):
            if value is not None:
                patch[key] = value or None
        if abilities is not None:
            patch['abilities'] = {**sheet.get('abilities', {}), **abilities}
        if incomplete is not None:
            patch['incomplete'] = incomplete or None
    try:
        updated, warnings = _normalize(characters.merge_patch(sheet, patch))
    except RulesError as e:
        return f"Error: {e.message}"
    if setting_specific and store.origin(filepath) == 'core':
        if working_setting is None:
            return _no_save_folder_error()
        target = store.save(updated, setting_specific=True)
        return f"NPC '{updated['name']}' edited; setting-specific copy saved to {target}." + _warnings_text(warnings)
    store.save(updated, filepath)
    return f"NPC '{updated['name']}' edited successfully." + _warnings_text(warnings)

@mcp.tool()
def save_npc(name: str, npc_json: str = "", filepath: str = "", template: bool = False) -> str:
    """
    Saves an NPC to disk.
    - If npc_json is provided: parses, converts to a creature sheet, validates and saves it.
    - If npc_json is omitted: re-saves an already existing NPC (useful to export or relocate).
    - If filepath is provided: writes to that specific path.
    - Otherwise: specific characters are saved in settings/<working setting>/data/creatures (call set_setting
      first), while with template=True a generic NPC template is saved in core/data/creatures.
    """
    target_path = Path(filepath) if filepath and filepath.strip() else None
    store = _store()
    if npc_json and npc_json.strip():
        data = _parse_json_object(npc_json, label="")
        if isinstance(data, str):
            return data
        if not data.get('name'):
            data['name'] = name.strip()
        try:
            sheet, warnings = _normalize(data, kind='template' if template else None)
        except RulesError as e:
            return f"Error: {e.message}"
        try:
            saved = store.save(sheet, target_path)
        except RulesError:
            return _no_save_folder_error()
        return f"NPC '{sheet['name']}' saved to {saved}." + _warnings_text(warnings)
    sheet, current_path = store.find(name)
    if sheet is None:
        return f"Error: could not find NPC '{name}' to save."
    saved = store.save(sheet, target_path or current_path)
    return f"NPC '{sheet.get('name', name)}' saved to {saved}."

@mcp.tool()
def get_npc(name: str) -> str:
    """
    Retrieves the NPC with the given name or id: the stored sheet, plus "derived" (HP, MP and AC computed
    from the rules) and "source" (core or setting).
    """
    sheet, path = _store().find(name)
    if sheet is None:
        return f"Error: could not find NPC '{name}'. Please check spelling."
    return json.dumps(_view(sheet, path), indent=2, ensure_ascii=False)

@mcp.tool()
def list_npcs(species: str = "", has_spell: str = "", has_skill: str = "", kind: str = "") -> str:
    """
    Lists names of stored NPCs (the working setting's characters and the templates), with optional filtering:
    - species: species id or name (case-insensitive, partial)
    - has_spell: NPCs knowing a spell with this name or id (case-insensitive, partial)
    - has_skill: NPCs having this skill, by id or name ("Swordsmanship", "melee_fight")
    - kind: npc, pc or template
    Returns a JSON array of names, or a message when nothing matches.
    """
    npcs = _store().all()
    if not npcs:
        return "No NPCs found in catalog."
    rules = _rules()
    if species and species.strip():
        entry = rules.species_entry(species)
        target = entry['id'] if entry else species.strip().lower()
        npcs = [n for n in npcs if target in (n.get('species') or '').lower()]
    if has_spell and has_spell.strip():
        found = _catalog().find(has_spell)[0]
        target = (found.get('id') or found['name']).lower() if found else has_spell.strip().lower().replace(' ', '_')
        npcs = [n for n in npcs if any(target in s.lower() for s in n.get('spells', []))]
    if has_skill and has_skill.strip():
        skill = rules.try_skill(has_skill)
        target = skill.id if skill else has_skill.strip().lower()
        npcs = [n for n in npcs if any(s == target or s.startswith(target + '.') or (not skill and target in s)
                                       for s in n.get('skills', {}))]
    if kind and kind.strip():
        npcs = [n for n in npcs if n.get('kind', 'npc') == kind.strip().lower()]
    if not npcs:
        return "No matching NPCs"
    return json.dumps([n.get('name', 'Unknown') for n in npcs], ensure_ascii=False)

@mcp.tool()
def delete_npc(name: str) -> str:
    """
    Deletes an NPC from storage.
    """
    try:
        sheet = _store().delete(name)
    except RulesError:
        return f"Error: could not find NPC '{name}'."
    except OSError as e:
        return f"Error deleting NPC: {e}"
    return f"NPC '{sheet.get('name', name)}' deleted successfully."

@mcp.tool()
def get_npc_spells(name: str) -> str:
    """
    Retrieves the full spell details from the spellbook catalog for all spells known by an NPC,
    along with casting prerequisite evaluations (Intelligence score and school skills).
    """
    sheet, _ = _store().find(name)
    if sheet is None:
        return f"Error: could not find NPC '{name}'."
    spells = sheet.get('spells', [])
    if not spells:
        return f"NPC '{sheet.get('name', name)}' does not know any spells."
    catalog = _catalog()
    entries = []
    for spell_id in spells:
        spell, school, _ = catalog.find(spell_id)
        if spell:
            entries.append(dict(spell, registered_school=school))
        else:
            entries.append({'name': spell_id, 'status': 'not_found_in_catalog',
                            'note': 'Spell is not currently registered in any magic school.'})
    return json.dumps({
        'npc': sheet.get('name', name),
        'spells_catalog_data': entries,
        'casting_evaluations': characters.spell_requirements(sheet, _rules(), catalog)
    }, indent=2, ensure_ascii=False)

@mcp.tool()
def export_npc_markdown(name: str) -> str:
    """
    Exports an NPC to a formatted Markdown character sheet following rules/workflows/character_creation.md.
    """
    sheet, _ = _store().find(name)
    if sheet is None:
        return f"Error: could not find NPC '{name}'."
    return characters.export_markdown(sheet, _rules(), _catalog())

# ==============================================================================
# Server Entrypoint
# ==============================================================================

if __name__ == '__main__':
    mcp.run()
