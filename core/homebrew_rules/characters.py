"""NPCs and characters stored as creature sheets (``core/schemas/creature.schema.json``).

Where they live follows the same policy as the rest of the data:

* ``core/data/creatures``: generic templates used by every setting (Bandit, Guard...).
* ``settings/<setting>/data/creatures``: the setting's own characters (``kind`` ``npc`` or ``pc``) and
  any template only that setting uses. A setting file with the id of a core template replaces it, and
  ``setting.json`` can hide core templates (``"remove": {"creatures": [...]}``).

This module finds, normalizes, validates, saves and exports them. :func:`normalize_sheet` also accepts
the older spellbook NPC format (``specie``, ``available_xp``, skill names such as "Swordsmanship",
free-text items and techniques), so old files and loosely written input are converted on the way in.
HP, MP and AC are never stored: :func:`derived_stats` computes them from the rules.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Iterable

from . import schemas
from .creature import Creature, CreatureSheet
from .errors import InvalidAction
from .magic import Spell, SpellCatalog, check_learn, normalize_name, slug
from .ruleset import Ruleset

BIO_FIELDS = ("age", "sex", "description", "appearance", "background", "details")
KINDS = ("npc", "pc", "template")


def _norm(text: str) -> str:
    return normalize_name(text).replace("-", " ")


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and "name" in data else None


# ==============================================================================
# Storage
# ==============================================================================

class CreatureStore:
    """Creature sheets in two layers: the setting's folder first, then core templates.

    ``core_dir`` is ``core/data/creatures``; ``setting_dir`` is ``settings/<s>/data/creatures`` (or
    ``None`` with no working setting); ``removed`` lists core ids or names the setting hides.
    """

    def __init__(self, core_dir: str | Path, setting_dir: str | Path | None = None, removed: Iterable[str] = ()):
        self.core_dir = Path(core_dir)
        self.setting_dir = Path(setting_dir) if setting_dir else None
        self.removed = {slug(r) for r in removed}

    def _entries(self) -> list[tuple[dict, Path]]:
        out: list[tuple[dict, Path]] = []
        seen: set[str] = set()
        if self.setting_dir is not None and self.setting_dir.is_dir():
            for path in sorted(self.setting_dir.glob("*.json")):
                data = _read(path)
                if data:
                    out.append((data, path))
                    seen.add(data.get("id") or slug(data["name"]))
        if self.core_dir.is_dir():
            for path in sorted(self.core_dir.glob("*.json")):
                data = _read(path)
                if not data:
                    continue
                cid = data.get("id") or slug(data["name"])
                if cid in seen or cid in self.removed or slug(data["name"]) in self.removed:
                    continue
                out.append((data, path))
        return out

    def find(self, query: str) -> tuple[dict | None, Path | None]:
        """By id, name or file name, case-insensitive. Returns ``(sheet, path)`` or ``(None, None)``."""
        q = _norm(query)
        for data, path in self._entries():
            if q in (_norm(data.get("id", "")), _norm(data["name"]), _norm(path.stem)):
                return data, path
        return None, None

    def all(self) -> list[dict]:
        return [data for data, _ in self._entries()]

    def origin(self, path: Path | None) -> str:
        if path is not None and self.setting_dir is not None and Path(path).parent == self.setting_dir:
            return "setting"
        return "core"

    def folder_for(self, kind: str, setting_specific: bool = False) -> Path:
        """Templates go to core unless ``setting_specific``; characters always go to the setting."""
        if kind == "template" and not setting_specific:
            return self.core_dir
        if self.setting_dir is None:
            raise InvalidAction("no working setting, so there is no folder for setting characters")
        return self.setting_dir

    def save(self, sheet: dict, path: str | Path | None = None, setting_specific: bool = False) -> Path:
        path = Path(path) if path else self.folder_for(sheet.get("kind", "npc"), setting_specific) / f"{sheet['id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sheet, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def delete(self, query: str) -> dict:
        data, path = self.find(query)
        if data is None:
            raise InvalidAction(f"could not find NPC '{query}'")
        path.unlink()
        return data


# ==============================================================================
# Normalizing input
# ==============================================================================

def _split_note(text: str) -> tuple[str, str]:
    head = re.split(r"\s+[—–-]\s+|:\s+", text, maxsplit=1)[0].strip()
    return head, text[len(head):].strip(" —–-:")


def normalize_sheet(data: dict, ruleset: Ruleset, catalog: SpellCatalog | None = None,
                    kind: str | None = None) -> tuple[dict, list[str]]:
    """Turns NPC input (new or old format, ids or display names) into a creature sheet.

    Returns ``(sheet, warnings)``. Unknown skills, spells, species or techniques are kept (skills and
    spells as ids, techniques as notes) and reported in ``warnings``. Raises :class:`InvalidAction` for
    input that can't be read (no name, unknown ability, non-numeric scores).
    """
    if not isinstance(data, dict):
        raise InvalidAction("NPC data must be a JSON object")
    src = copy.deepcopy(data)
    warnings: list[str] = []
    name = str(src.get("name", "")).strip()
    if not name:
        raise InvalidAction("NPC 'name' is required and must be a non-empty string")

    sheet: dict = {"id": src.get("id") or slug(name), "name": name}
    sheet["kind"] = kind or src.get("kind") or "npc"
    if sheet["kind"] not in KINDS:
        raise InvalidAction(f"kind must be one of {', '.join(KINDS)}")
    if src.get("template"):
        sheet["template"] = slug(src["template"])

    species = src.get("species") or src.get("specie")
    if species:
        entry = ruleset.species_entry(species)
        sheet["species"] = entry["id"] if entry else slug(species)
        if not entry:
            warnings.append(f"species '{species}' is not in the species data")

    abilities: dict[str, float] = {}
    for key, value in (src.get("abilities") or {}).items():
        try:
            aid = ruleset.ability(key).id
        except Exception:
            raise InvalidAction(f"Invalid ability name: {key} (known: {', '.join(ruleset.abilities)})") from None
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise InvalidAction(f"Ability score for {key} must be a number >= 0")
        abilities[aid] = value
    missing = [a for a in ruleset.abilities if a not in abilities]
    if missing:
        for aid in missing:
            abilities[aid] = 10
        warnings.append(f"abilities not given, set to 10: {', '.join(missing)}")
    sheet["abilities"] = {aid: abilities[aid] for aid in ruleset.abilities} | {
        k: v for k, v in abilities.items() if k not in ruleset.abilities}

    skills: dict[str, float] = {}
    for key, level in (src.get("skills") or {}).items():
        if not isinstance(level, (int, float)) or isinstance(level, bool) or level < 0:
            raise InvalidAction(f"Skill level for {key} must be a number >= 0")
        sk = ruleset.try_skill(key)
        if sk is None:
            warnings.append(f"skill '{key}' is not in the skills data")
        skills[sk.id if sk else slug(key)] = level
    sheet["skills"] = skills

    techniques, notes = [], []
    for t in src.get("techniques") or []:
        if isinstance(t, dict) and t.get("id") in ruleset.techniques:
            techniques.append({k: v for k, v in t.items() if k in ("id", "rank", "choice")})
            continue
        text = t if isinstance(t, str) else str(t.get("name") or t.get("id") or "")
        head = re.split(r"[(:]", text, maxsplit=1)[0].strip()
        try:
            entry = {"id": ruleset.technique(head)["id"]}
            entry.update({k: v for k, v in (t.items() if isinstance(t, dict) else ()) if k in ("rank", "choice")})
            if ruleset.techniques[entry["id"]].get("repeatable") == "ranked":
                entry.setdefault("rank", 1)
            techniques.append(entry)
        except Exception:
            notes.append(f"Technique: {text}")
            warnings.append(f"technique '{head}' is not in the techniques data (kept in notes)")
    if techniques:
        sheet["techniques"] = techniques

    spells = []
    for s in src.get("spells") or []:
        found = catalog.find(s)[0] if catalog is not None else None
        if found:
            spells.append(found.get("id") or slug(found["name"]))
        else:
            spells.append(slug(s))
            if catalog is not None:
                warnings.append(f"spell '{s}' is not in the spell catalog")
    if spells:
        sheet["spells"] = spells

    items = []
    for it in src.get("items") or []:
        if isinstance(it, dict):
            entry = {k: v for k, v in it.items() if k in ("id", "name", "qty", "equipped", "note")}
            if "quantity" in it and "qty" not in entry:
                entry["qty"] = int(it["quantity"])
            if "name" not in entry:
                known = ruleset.try_item(entry.get("id"))
                entry["name"] = known.name if known else str(entry.get("id", "item"))
        else:
            head, note = _split_note(str(it))
            entry = {"name": head}
            if note:
                entry["note"] = note
        if "id" not in entry:
            match = ruleset.try_item(entry["name"])
            if match:
                entry["id"] = match.id
        items.append(entry)
    if items:
        sheet["items"] = items

    if src.get("languages"):
        sheet["languages"] = list(src["languages"])

    xp = dict(src.get("xp") or {})
    if "available_xp" in src:
        xp["available"] = int(src["available_xp"])
    if xp:
        sheet["xp"] = xp

    bio = dict(src.get("bio") or {})
    for key in BIO_FIELDS:
        if src.get(key) not in (None, ""):
            bio[key] = src[key]
    bio = {k: v for k, v in bio.items() if v not in (None, "")}
    if bio:
        sheet["bio"] = bio

    incomplete = src.get("incomplete")
    if incomplete is True:
        incomplete = ["marked incomplete"]
    elif isinstance(incomplete, str):
        incomplete = [incomplete] if incomplete.strip() else []
    if incomplete:
        sheet["incomplete"] = list(incomplete)

    all_notes = notes + ([src["notes"]] if src.get("notes") else [])
    if all_notes:
        sheet["notes"] = "\n".join(all_notes)
    if src.get("extensions"):
        sheet["extensions"] = src["extensions"]

    sheet = CreatureSheet.from_dict(sheet).to_dict()  # canonical key order
    problem = schemas.validate(sheet, "creature")
    if problem:
        raise InvalidAction(f"Schema validation error: {problem}")
    return sheet, warnings


def merge_patch(sheet: dict, patch: dict) -> dict:
    """Applies a partial update: top-level fields replace, ``bio`` and ``xp`` merge key by key,
    and the old-format keys (``age``, ``description``, ``available_xp``...) land in ``bio``/``xp``.
    A ``None`` value removes the field (also inside ``bio`` and ``xp``). ``id`` and ``name`` never change."""
    merged = copy.deepcopy(sheet)

    def put(container: dict, key: str, value) -> None:
        if value is None:
            container.pop(key, None)
        else:
            container[key] = value

    for key, value in patch.items():
        if key in ("id", "name"):
            continue
        if key in ("bio", "xp") and isinstance(value, dict):
            target = merged.setdefault(key, {})
            for sub, sub_value in value.items():
                put(target, sub, sub_value)
        elif key in BIO_FIELDS:
            put(merged.setdefault("bio", {}), key, value)
        elif key == "available_xp":
            put(merged.setdefault("xp", {}), "available", value)
        elif key == "specie":
            put(merged, "species", value)
        else:
            put(merged, key, value)
    for key in ("bio", "xp"):
        if key in merged and not merged[key]:
            del merged[key]
    return merged


def from_legacy_file(npc: dict, ruleset: Ruleset, catalog: SpellCatalog | None = None,
                     kind: str = "npc") -> tuple[dict, list[str]]:
    """Converts a file in the older spellbook NPC format (drops the stored ``derived_stats``)."""
    data = {k: v for k, v in npc.items() if k != "derived_stats"}
    return normalize_sheet(data, ruleset, catalog, kind=kind)


# ==============================================================================
# Rules on a sheet
# ==============================================================================

def as_creature(sheet: dict, ruleset: Ruleset) -> Creature:
    return Creature(CreatureSheet.from_dict(sheet), None, ruleset)


def derived_stats(sheet: dict, ruleset: Ruleset) -> dict:
    """HP, MP and AC from the ruleset's formulas (AC is ``None`` when an armor has no bonus defined)."""
    creature = as_creature(sheet, ruleset)
    try:
        ac = creature.ac
    except Exception:
        ac = None
    return {"hp": max(1, creature.hp_max), "mp": max(0, creature.mp_max), "ac": ac}


def spell_requirements(sheet: dict, ruleset: Ruleset, catalog: SpellCatalog) -> list[dict]:
    """For each spell on the sheet: does the creature meet the rules to learn and cast it?"""
    creature = as_creature(sheet, ruleset)
    intelligence = creature.formula_inputs().get("intelligence")
    evaluations = []
    for sid in sheet.get("spells", []):
        data, school, _ = catalog.find(sid)
        if data is None:
            evaluations.append({"spell": sid, "status": "unknown_spell",
                                "message": f"Spell '{sid}' is not in the spellbook catalog."})
            continue
        spell = Spell.from_dict(data)
        check = check_learn(creature, spell)
        entry = {"spell": data.get("name", sid), "school": school, "level": spell.level, "mp": spell.mp,
                 "casting_check_dc": int(ruleset.evaluate("spell_cast_dc", level=spell.level)),
                 "meets_intelligence_req": check.meets_requirement, "has_school_skill": check.has_school_skill,
                 "can_cast": check.can_learn}
        if intelligence is not None:
            entry["required_intelligence"] = int(intelligence - check.margin)
            entry["npc_intelligence"] = intelligence
        evaluations.append(entry)
    return evaluations


def export_markdown(sheet: dict, ruleset: Ruleset, catalog: SpellCatalog | None = None) -> str:
    """A Markdown character sheet in the layout of ``rules/workflows/character_creation.md``."""
    bio = sheet.get("bio", {})
    lines = [f"# {sheet.get('name', 'Unnamed Character')}\n", f"- **Name**: {sheet.get('name')}"]
    species = ruleset.species_entry(sheet.get("species")) if sheet.get("species") else None
    for label, value in (("Age", bio.get("age")), ("Sex", bio.get("sex")),
                         ("Species", species["name"] if species else sheet.get("species"))):
        if value not in (None, ""):
            lines.append(f"- **{label}**: {value}")
    for key in ("description", "appearance", "background"):
        if bio.get(key):
            lines.append(f"\n- **{key.capitalize()}**: {bio[key]}")
    abilities = sheet.get("abilities", {})
    if abilities:
        lines += ["\n- **Ability scores**:\n", "| Ability | Score | Modifier |", "| --- | --- | --- |"]
        for aid, ab in ruleset.abilities.items():
            if aid in abilities:
                lines.append(f"| {ab.name} | {abilities[aid]} | {ruleset.modifier(abilities[aid]):+d} |")
    stats = derived_stats(sheet, ruleset)
    lines += [f"\nHP: {stats['hp']}", f"MP: {stats['mp']}", f"AC: {stats['ac'] if stats['ac'] is not None else '?'}"]
    skills = sheet.get("skills", {})
    if skills:
        lines += ["\n- **Skills**:\n", "| Skill | Level |", "| --- | --- |"]
        for sid, level in sorted(skills.items()):
            sk = ruleset.try_skill(sid)
            lines.append(f"| {sk.name if sk else sid} | {level} |")
    if sheet.get("techniques"):
        lines.append("\n- **Techniques**:")
        for t in sheet["techniques"]:
            tech = ruleset.techniques.get(t["id"], {})
            text = tech.get("name", t["id"])
            if t.get("rank", 1) > 1:
                text += f" (rank {t['rank']})"
            if t.get("choice"):
                text += f": {t['choice']}"
            if tech.get("summary"):
                text += f". {tech['summary']}"
            lines.append(f"  - {text}")
    lines.append(f"\n- **Available XP**: {sheet.get('xp', {}).get('available', 0)}")
    names = []
    for sid in sheet.get("spells", []):
        found = catalog.find(sid)[0] if catalog is not None else None
        names.append(found["name"] if found else sid)
    lines.append(f"\n- **Spells**: {', '.join(names) if names else 'None'}")
    if sheet.get("items"):
        lines.append("\n- **Items**:")
        for it in sheet["items"]:
            text = it["name"] + (f" ({it['qty']})" if it.get("qty", 1) != 1 else "")
            if it.get("equipped"):
                text += ", equipped"
            if it.get("note"):
                text += f": {it['note']}"
            lines.append(f"  - {text}")
    if sheet.get("languages"):
        lines.append(f"\n- **Languages**: {', '.join(sheet['languages'])}")
    if bio.get("details"):
        lines.append(f"\n- **Details**: {bio['details']}")
    if sheet.get("incomplete"):
        lines.append(f"\n- **Incomplete**: {'; '.join(sheet['incomplete'])}")
    if sheet.get("notes"):
        lines.append(f"\n- **Notes**: {sheet['notes']}")
    return "\n".join(lines)
