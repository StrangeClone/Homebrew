import json
import os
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


rules_directory = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[2] / 'rules'
spells_directory = rules_directory / 'spells'

mcp = FastMCP("Spellbook", instructions=
"""
*Note: this server is still under development*
This server purpose is to provide a wide variety of tools to allow a LLM to run RPG games consistently, by allowing storing and retrieval of a wide range 
of data:
- spells

The server also offers the following services:
- dice throwing
""")

schools = [
    'Abjuration', 'Alteration', 'Divination', 'Evocation', 'Healing', 'Illusion', 'Mind', 'Necromancy'
]

def _normalize_school(school_name: str) -> str | None:
    """Returns canonical capitalized school name if valid, otherwise None."""
    for s in schools:
        if s.lower() == school_name.strip().lower():
            return s
    return None

def _get_school_filepath(school: str) -> Path:
    """Returns path to the school's JSON file."""
    return spells_directory / f"{school.lower()}.json"

def _load_school_spells(school: str) -> list[dict]:
    """Loads spells for a specific school from its JSON file."""
    filepath = _get_school_filepath(school)
    if not filepath.is_file():
        return []
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
            return []
    except (json.JSONDecodeError, OSError):
        return []

def _save_school_spells(school: str, spells: list[dict]) -> None:
    """Saves spells for a specific school to its JSON file."""
    spells_directory.mkdir(parents=True, exist_ok=True)
    filepath = _get_school_filepath(school)
    # Sort spells by level, then by name for clean organization
    spells.sort(key=lambda s: (s.get('level', 0), s.get('name', '').lower()))
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(spells, f, indent=2)

def _load_all_spells() -> list[dict]:
    """Loads and aggregates spells from all school JSON files."""
    all_spells = []
    for school in schools:
        all_spells.extend(_load_school_spells(school))
    return all_spells

def _find_spell(name: str) -> tuple[dict | None, str | None, int | None]:
    """
    Finds a spell across all schools.
    Returns (spell_dict, school_name, index_in_school_list) or (None, None, None).
    """
    target = name.strip().lower().replace('_', ' ')
    for school in schools:
        spells = _load_school_spells(school)
        for idx, spell in enumerate(spells):
            spell_name = spell.get('name', '').strip().lower().replace('_', ' ')
            if spell_name == target:
                return spell, school, idx
    return None, None, None

@mcp.tool()
def get_spell(name: str) -> str:
    """
    Retrieves the data associated to the spell passed as parameter.
    """
    spell, _, _ = _find_spell(name)
    if spell is None:
        return f"Error: could not find spell '{name}'. Please check spelling."
    return json.dumps(spell, indent=2)

@mcp.tool()
def add_spell(name: str, school: str, level: int, mp: int, casting_time: str, range: str, effect: str) -> str:
    """
    Adds a spell, with the following schema:
    - name: Spell name
    - school: One of magic schools (use get_magic_schools to list valid schools)
    - level: Non-negative integer (0 = cantrip)
    - mp: Non-negative integer (magic points)
    - casting_time: An action, a bonus action, a reaction, or various minutes
    - range: Self, touch, distance, or area of effect
    - effect: Description of spell effect
    """
    canonical_school = _normalize_school(school)
    if not canonical_school:
        return f'Error: unrecognized school "{school}"; valid schools are: {schools}'
    if level < 0:
        return 'Error: level must be non-negative'
    if mp < 0:
        return 'Error: magic points of the spell must be non-negative'

    existing_spell, existing_school, _ = _find_spell(name)
    if existing_spell is not None:
        return f"Error: spell '{name}' already exists in school '{existing_school}'"

    new_spell = {
        'name': name.strip(),
        'school': canonical_school,
        'type': canonical_school,
        'level': level,
        'mp': mp,
        'casting_time': casting_time.strip(),
        'range': range.strip(),
        'effect': effect.strip()
    }

    spells = _load_school_spells(canonical_school)
    spells.append(new_spell)
    _save_school_spells(canonical_school, spells)
    return 'Spell saved correctly'

@mcp.tool()
def get_spell_by(name: str = '', school: str = '', level: int | tuple[int, int] = -1, mp: int | tuple[int, int] = -1, casting_time: str = '', range: str = '') -> list[str] | str:
    """
    Returns a list of spell names matching the passed filters. Note that:
    - name can match partially (case-insensitive)
    - school, casting_time, range match case-insensitively
    - level, mp can be specified exactly or as ranges (min, max)
    """
    spells_to_return = _load_all_spells()

    if len(name) > 0:
        target_name = name.strip().lower().replace('_', ' ')
        spells_to_return = [
            s for s in spells_to_return
            if target_name in s.get('name', '').lower().replace('_', ' ')
        ]

    if len(school) > 0:
        canonical_school = _normalize_school(school)
        school_target = canonical_school.lower() if canonical_school else school.strip().lower()
        spells_to_return = [
            s for s in spells_to_return
            if s.get('school', s.get('type', '')).lower() == school_target
        ]

    if level != -1:
        if isinstance(level, int):
            spells_to_return = [s for s in spells_to_return if s.get('level') == level]
        elif isinstance(level, (tuple, list)) and len(level) == 2:
            min_lvl, max_lvl = min(level), max(level)
            spells_to_return = [s for s in spells_to_return if min_lvl <= s.get('level', -1) <= max_lvl]

    if mp != -1:
        if isinstance(mp, int):
            spells_to_return = [s for s in spells_to_return if s.get('mp') == mp]
        elif isinstance(mp, (tuple, list)) and len(mp) == 2:
            min_mp, max_mp = min(mp), max(mp)
            spells_to_return = [s for s in spells_to_return if min_mp <= s.get('mp', -1) <= max_mp]

    if len(casting_time) > 0:
        target_ct = casting_time.strip().lower()
        spells_to_return = [
            s for s in spells_to_return
            if s.get('casting_time', '').strip().lower() == target_ct
        ]

    if len(range) > 0:
        target_range = range.strip().lower()
        spells_to_return = [
            s for s in spells_to_return
            if s.get('range', '').strip().lower() == target_range
        ]

    if not spells_to_return:
        return 'No matching spells'

    return [s['name'] for s in spells_to_return]

@mcp.tool()
def edit_spell(name: str, school: str = '', level: int = -1, mp: int = -1, casting_time: str = '', range: str = '', effect: str = '') -> str:
    """
    Edits the spell with the name passed as parameter, overwriting the specified fields.
    If school is changed, the spell is automatically moved to the new school file.
    """
    spell, current_school, idx = _find_spell(name)
    if spell is None:
        return f"Error: could not find spell '{name}'. Please check spelling."

    # Handle school change if requested
    target_school = current_school
    if len(school) > 0:
        canonical_school = _normalize_school(school)
        if not canonical_school:
            return f'Error: unrecognized school "{school}"; valid schools are: {schools}'
        target_school = canonical_school

    if level >= 0:
        spell['level'] = level
    if mp >= 0:
        spell['mp'] = mp
    if len(casting_time) > 0:
        spell['casting_time'] = casting_time.strip()
    if len(range) > 0:
        spell['range'] = range.strip()
    if len(effect) > 0:
        spell['effect'] = effect.strip()

    if target_school != current_school:
        # Remove from old school
        old_spells = _load_school_spells(current_school)
        old_spells = [s for s in old_spells if s.get('name', '').lower() != spell.get('name', '').lower()]
        _save_school_spells(current_school, old_spells)

        # Update school fields
        spell['school'] = target_school
        spell['type'] = target_school

        # Add to new school
        new_spells = _load_school_spells(target_school)
        new_spells.append(spell)
        _save_school_spells(target_school, new_spells)
    else:
        # Update in-place in current school
        spells = _load_school_spells(current_school)
        spells[idx] = spell
        _save_school_spells(current_school, spells)

    return 'Spell edited'

@mcp.tool()
def get_magic_schools() -> list[str]:
    """
    This command returns a list of the available magic schools.
    """
    return schools

if __name__ == '__main__':
    mcp.run()