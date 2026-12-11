"""Loads the rules data into one in-memory object.

Nothing about the game is hard-wired: the list of abilities, the skills and their linked abilities,
the conditions, the formulas and the item list all come from JSON. The code only knows the *ids of
mechanics* (``hp_max``, ``skill_check``...), never ability or skill names.

Data comes in two layers:

* ``core/data``: the main data shared by every setting.
* ``settings/<setting>/data``: what only that setting uses, with the same file layout
  (``skills.json``, ``items.json``, ``spells/<school>.json``, ``species/*.json``, ``creatures/*.json``...).
  An entry with a new id is added; an entry with an id that core already has replaces the fields it
  lists. ``settings/<setting>/data/setting.json`` can remove core entries:
  ``{"remove": {"spells": ["fireball"], "items": ["longbow"], "species": ["human"]}}``.

Optional expansions ("packages") are not applied yet; the loader leaves them out and records a
warning, so a campaign file that lists one still loads.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .abilities import Ability
from .conditions import Condition
from .errors import NeedsRuling, NotFound
from .formulas import Formula
from .items import Item
from .magic import SpellCatalog, Spell, normalize_name, slug
from .skills import Skill

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DEFAULT_SETTINGS_DIR = DEFAULT_DATA_DIR.parents[1] / "settings"
UNRESOLVED = ("conflict", "undefined")
#: Kinds of data a setting can add to, override or remove from: file or folder name in ``data/``.
LIST_FILES = ("abilities", "mechanics", "skills", "conditions", "techniques", "items")
FOLDERS = ("species", "creatures")
REMOVABLE = LIST_FILES + FOLDERS + ("spells",)


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _key(text: str) -> str:
    return normalize_name(text).replace("-", " ")


def find_setting_dir(settings_dir: str | Path, setting: str | None) -> Path | None:
    """``settings/<setting>``, matching the folder name case-insensitively. ``None`` if missing."""
    if not setting:
        return None
    root = Path(settings_dir)
    exact = root / setting
    if exact.is_dir():
        return exact
    if root.is_dir():
        for p in root.iterdir():
            if p.is_dir() and p.name.lower() == setting.lower():
                return p
    return None


class Ruleset:
    """All rules data for one setting (core data plus the setting's own), with lookups by id, name or alias."""

    def __init__(self, data_dir: str | Path | None = None, setting: str | None = None,
                 house_rules: dict | None = None, packages: Iterable[str] = (),
                 settings_dir: str | Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.settings_dir = Path(settings_dir) if settings_dir else DEFAULT_SETTINGS_DIR
        self.setting = setting
        self.warnings: list[str] = []
        setting_root = find_setting_dir(self.settings_dir, setting)
        if setting and setting_root is None:
            self.warnings.append(f"setting folder '{setting}' not found in {self.settings_dir}; using core data only")
        self.setting_data_dir: Path | None = setting_root / "data" if setting_root else None
        if self.setting_data_dir is not None and not self.setting_data_dir.is_dir():
            self.setting_data_dir = None
        self.removed: dict[str, list[str]] = self._read_removals()

        raw = {name: self._load_list(name) for name in LIST_FILES}
        raw.update({name: self._load_folder(name) for name in FOLDERS})
        self.abilities: dict[str, Ability] = {k: Ability.from_dict(a) for k, a in raw["abilities"].items()}
        self._mechanics: dict[str, dict] = raw["mechanics"]
        self._skill_data: dict[str, dict] = raw["skills"]
        self.conditions: dict[str, Condition] = {k: Condition.from_dict(c) for k, c in raw["conditions"].items()}
        self.techniques: dict[str, dict] = raw["techniques"]
        self.species: dict[str, dict] = raw["species"]
        self.templates: dict[str, dict] = raw["creatures"]
        self.items: dict[str, Item] = {k: Item.from_dict(i) for k, i in raw["items"].items()}

        for pid in packages:
            self.warnings.append(f"package '{pid}' is not supported yet and was not applied")
        if house_rules:
            self._apply_house_rules(house_rules)

        self.skills: dict[str, Skill] = {sid: Skill.from_dict(s) for sid, s in self._skill_data.items()}
        self._skill_index: dict[str, str] = {}
        for sk in self.skills.values():
            for name in (sk.id, sk.name, *sk.aliases):
                self._skill_index.setdefault(_key(name), sk.id)
        self.schools: list[str] = [sid.split(".", 1)[1] for sid in self.skills if sid.startswith("magic.")]
        self.spells = SpellCatalog(self.data_dir / "spells", self.schools,
                                   setting_directory=self.setting_data_dir / "spells" if self.setting_data_dir else None,
                                   removed=self.removed.get("spells", ()))
        self._formulas: dict[str, Formula] = {}

    # ------------------------------------------------------------------ layered loading
    def _read_removals(self) -> dict[str, list[str]]:
        if self.setting_data_dir is None:
            return {}
        path = self.setting_data_dir / "setting.json"
        if not path.is_file():
            return {}
        removals = _read(path).get("remove", {})
        for kind in removals:
            if kind not in REMOVABLE:
                self.warnings.append(f"setting.json: cannot remove '{kind}' (known kinds: {', '.join(REMOVABLE)})")
        return {k: list(v) for k, v in removals.items() if k in REMOVABLE}

    def _merge(self, kind: str, core: list[dict], extra: list[dict]) -> dict[str, dict]:
        removed = {slug(r) for r in self.removed.get(kind, ())}
        merged: dict[str, dict] = {}
        for entry in core:
            if slug(entry["id"]) not in removed and slug(entry.get("name", "")) not in removed:
                merged[entry["id"]] = dict(entry)
        for entry in extra:
            merged[entry["id"]] = {**merged.get(entry["id"], {}), **entry}
        return merged

    def _load_list(self, name: str) -> dict[str, dict]:
        core_path = self.data_dir / f"{name}.json"
        core = _read(core_path) if core_path.is_file() else []
        extra: list[dict] = []
        if self.setting_data_dir is not None and (self.setting_data_dir / f"{name}.json").is_file():
            extra = _read(self.setting_data_dir / f"{name}.json")
        return self._merge(name, core, extra)

    def _load_folder(self, name: str) -> dict[str, dict]:
        core = [_read(p) for p in sorted((self.data_dir / name).glob("*.json"))]
        extra = []
        if self.setting_data_dir is not None:
            extra = [_read(p) for p in sorted((self.setting_data_dir / name).glob("*.json"))]
        return self._merge(name, core, extra)

    def origin(self, kind: str, entry_id: str) -> str:
        """``"setting"`` if the setting's data defines (or overrides) the entry, else ``"core"``."""
        if self.setting_data_dir is None:
            return "core"
        if kind == "spells":
            return "setting" if self.spells.is_setting_spell(entry_id) else "core"
        if kind in FOLDERS:
            return "setting" if any(_read(p).get("id") == entry_id
                                    for p in (self.setting_data_dir / kind).glob("*.json")) else "core"
        path = self.setting_data_dir / f"{kind}.json"
        if path.is_file() and any(e.get("id") == entry_id for e in _read(path)):
            return "setting"
        return "core"

    # ------------------------------------------------------------------ house rules
    def _apply_house_rules(self, house_rules: dict) -> None:
        """House rules use the package override shape: ``{"overrides": {"mechanics": [...], "skills": [...]}}``.

        An override with an existing id updates its fields; a new id is added.
        """
        overrides = house_rules.get("overrides", house_rules)
        for m in overrides.get("mechanics", []):
            self._mechanics.setdefault(m["id"], {"status": "canonical"}).update(m)
        for s in overrides.get("skills", []):
            self._skill_data.setdefault(s["id"], {}).update(s)

    # ------------------------------------------------------------------ mechanics
    def mechanic(self, mid: str, required: bool = True) -> dict:
        """The mechanic's data. Raises :class:`NeedsRuling` for ``conflict``/``undefined`` entries."""
        if mid not in self._mechanics:
            raise NotFound("mechanic", mid, self._mechanics)
        m = self._mechanics[mid]
        if required and m.get("status") in UNRESOLVED:
            raise NeedsRuling(mid, m.get("open_question", ""))
        return m

    @property
    def mechanics(self) -> dict[str, dict]:
        return dict(self._mechanics)

    def formula(self, mid: str) -> Formula:
        if mid not in self._formulas:
            m = self.mechanic(mid)
            if "formula" not in m:
                raise NotFound("formula", mid, [k for k, v in self._mechanics.items() if "formula" in v])
            self._formulas[mid] = Formula(m["formula"])
        return self._formulas[mid]

    def modifier(self, score: float) -> int:
        """Ability modifier from ``ability_modifier`` (floor((score - 10) / 2) in the core data)."""
        return self.formula("ability_modifier").evaluate({"value": score})

    def evaluate(self, mid: str, **inputs):
        """Evaluates a formula mechanic. ``mod(x)`` inside formulas uses :meth:`modifier`."""
        f = self.formula(mid)
        return f.evaluate(inputs, {"mod": self.modifier})

    # ------------------------------------------------------------------ lookups
    def ability(self, query: str) -> Ability:
        q = _key(query)
        for a in self.abilities.values():
            if q in (a.id, _key(a.name), a.abbr.lower()):
                return a
        raise NotFound("ability", query, [a.id for a in self.abilities.values()])

    def try_skill(self, query: str) -> Skill | None:
        q = str(query).strip()
        if q in self.skills:
            return self.skills[q]
        sid = self._skill_index.get(_key(q))
        if sid:
            return self.skills[sid]
        # "Performance (lute)" -> performance.lute ; "melee_fight.daggers" -> family melee_fight
        low = q.lower()
        if "(" in low and low.endswith(")"):
            family_name, spec = low[:-1].split("(", 1)
            family = self._skill_index.get(_key(family_name))
            if family:
                low = f"{family}.{spec.strip().replace(' ', '_')}"
        if "." in low:
            family_id = low.split(".", 1)[0]
            family = self.skills.get(family_id) or (self.skills.get(self._skill_index.get(_key(family_id), "")))
            if family:
                return Skill(id=low, name=f"{family.name} ({low.split('.', 1)[1].replace('_', ' ')})",
                             ability=family.ability, level0_allowed=family.level0_allowed,
                             category=family.category, family=family.id)
        return None

    def skill(self, query: str) -> Skill:
        sk = self.try_skill(query)
        if sk is None:
            raise NotFound("skill", query, list(self.skills) + [s.name for s in self.skills.values()])
        return sk

    def try_item(self, query: str | None) -> Item | None:
        if not query:
            return None
        q = str(query).strip().lower()
        if q in self.items:
            return self.items[q]
        for item in self.items.values():
            if _key(item.name) == _key(q) or _key(item.name).split(" / ")[0] == _key(q):
                return item
        return None

    def item(self, query: str) -> Item:
        item = self.try_item(query)
        if item is None:
            raise NotFound("item", query, list(self.items) + [i.name for i in self.items.values()])
        return item

    def condition(self, query: str) -> Condition:
        q = _key(query).replace(" ", "_")
        if q in self.conditions:
            return self.conditions[q]
        for c in self.conditions.values():
            if _key(c.name) == _key(query):
                return c
        raise NotFound("condition", query, list(self.conditions))

    def technique(self, query: str) -> dict:
        q = _key(query).replace(" ", "_")
        if q in self.techniques:
            return self.techniques[q]
        for t in self.techniques.values():
            if _key(t["name"]) == _key(query):
                return t
        raise NotFound("technique", query, list(self.techniques))

    def spell(self, query: str) -> Spell:
        return self.spells.get(query)

    def species_entry(self, query: str | None) -> dict | None:
        if not query:
            return None
        q = _key(query).replace(" ", "_")
        if q in self.species:
            return self.species[q]
        for s in self.species.values():
            if _key(s["name"]) == _key(query):
                return s
        return None

    def open_questions(self) -> list[dict]:
        """Every mechanic that still has an open question (status draft, conflict or undefined)."""
        return [{"id": k, "status": m.get("status"), "open_question": m["open_question"]}
                for k, m in self._mechanics.items() if m.get("open_question")]


