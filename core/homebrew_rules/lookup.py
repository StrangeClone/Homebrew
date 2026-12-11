"""Short rule lookups for game-master tools: one entry by id or name, as a compact summary.

``lookup(ruleset, kind, query)`` returns ``{"ok": True, "kind", "id", "name", "summary", ...}`` with
only the fields a GM needs at the table; ``detail=True`` adds the full data entry. Unknown names
raise :class:`NotFound` with did-you-mean suggestions.
"""
from __future__ import annotations

from dataclasses import asdict

from .characters import derived_stats
from .errors import InvalidAction, NotFound
from .magic import describe_casting_time, describe_range, normalize_name, slug
from .ruleset import Ruleset

KINDS = ("skill", "spell", "item", "condition", "rule", "technique", "creature", "species")
SUMMARY_CHARS = 300


def _short(text: str, limit: int = SUMMARY_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _by_id_or_name(entries: dict, query: str, kind: str):
    q = normalize_name(query)
    for key, entry in entries.items():
        name = entry.get("name", "") if isinstance(entry, dict) else getattr(entry, "name", "")
        if q in (normalize_name(key), normalize_name(name)) or slug(query) == slug(key):
            return key, entry
    raise NotFound(kind, query, list(entries) + [e.get("name", "") if isinstance(e, dict) else e.name
                                                for e in entries.values()])


def lookup(ruleset: Ruleset, kind: str, query: str, detail: bool = False) -> dict:
    kind = kind.strip().lower()
    if kind not in KINDS:
        raise InvalidAction(f"unknown lookup kind '{kind}' ({', '.join(KINDS)})")
    out: dict = {"ok": True, "kind": kind}

    if kind == "skill":
        sk = ruleset.skill(query)
        ability = ruleset.abilities.get(sk.ability)
        out.update(id=sk.id, name=sk.name, ability=ability.name if ability else sk.ability,
                   untrained=("allowed" if sk.level0_allowed else
                              f"allowed at {int(ruleset.evaluate('untrained_penalty'))}"
                              if "untrained_penalty" in ruleset.mechanics else "not allowed"))
        data = ruleset._skill_data.get(sk.id, {})
        out["summary"] = _short(data.get("summary", ""))
        full = data
    elif kind == "spell":
        sp = ruleset.spell(query)
        out.update(id=sp.id, name=sp.name, school=sp.school, level=sp.level, mp=sp.mp,
                   casting_time=describe_casting_time(sp.casting_time),
                   range=describe_range(sp.range, sp.raw.get("area")),
                   cast_dc=int(ruleset.evaluate("spell_cast_dc", level=sp.level)))
        if sp.save:
            out["save"] = f"{sp.save['skill']}, {sp.save.get('on_success', 'negates')} on success"
        if sp.damage:
            out["damage"] = " ".join(filter(None, (sp.damage["dice"], sp.damage.get("type"))))
        out["summary"] = _short(sp.summary or sp.effect)
        full = sp.raw
    elif kind == "item":
        it = ruleset.item(query)
        out.update(id=it.id, name=it.name, item_kind=it.kind)
        if it.skill:
            out["skill"] = it.skill
        if it.is_weapon:
            out["damage"] = it.damage or "undefined in this setting"
        if it.gives_armor:
            out["armor_bonus"] = it.armor_bonus if it.armor_bonus is not None else "undefined in this setting"
        if it.weapon_tags:
            out["tags"] = list(it.weapon_tags)
        out["summary"] = _short(it.summary)
        full = asdict(it)
    elif kind == "condition":
        c = ruleset.condition(query)
        out.update(id=c.id, name=c.name, summary=_short(c.summary))
        if c.ends_on:
            out["ends_on"] = list(c.ends_on)
        if c.prevents_actions:
            out["prevents_actions"] = True
        full = asdict(c)
    elif kind == "rule":
        key, m = _by_id_or_name(ruleset.mechanics, query, "rule")
        out.update(id=key, name=m.get("name", key), summary=_short(m.get("summary", "")))
        if m.get("formula"):
            out["formula"] = m["formula"]
        if m.get("status") not in (None, "canonical"):
            out["status"] = m["status"]
        full = m
    elif kind == "technique":
        t = ruleset.technique(query)
        out.update(id=t["id"], name=t["name"], cost_xp=t.get("cost_xp"), summary=_short(t.get("summary", "")))
        full = t
    elif kind == "creature":
        key, sheet = _by_id_or_name(ruleset.templates, query, "creature")
        stats = derived_stats(sheet, ruleset)
        out.update(id=key, name=sheet["name"], creature_kind=sheet.get("kind", "npc"), **stats,
                   skills=sheet.get("skills", {}),
                   summary=_short((sheet.get("bio") or {}).get("description", "")))
        full = sheet
    else:  # species
        key, sp = _by_id_or_name(ruleset.species, query, "species")
        out.update(id=key, name=sp["name"], summary=_short(sp.get("summary", "")))
        full = sp

    if not out.get("summary"):
        out.pop("summary", None)
    if detail:
        out["detail"] = {k: v for k, v in dict(full).items() if k not in ("raw",)}
    return out
