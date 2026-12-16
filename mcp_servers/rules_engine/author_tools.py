"""Author tools: campaign setup and downtime (added with ``--profile author``)."""
from __future__ import annotations

import json

from session import current, id_list, respond

from homebrew_rules import InvalidAction  # noqa: E402
from homebrew_rules.characters import normalize_sheet  # noqa: E402


def new_campaign(id: str, setting: str, party: list[str], description: str, scenario: str,
                 seed: int | None = None, name: str = "",
                 year: int | None = None, month: int | str | None = None, day: int | None = None,
                 hour: int = 8, minute: int = 0, goal: str = "") -> str:
    """Creates and opens a campaign: id (e.g. kasaa_solo), setting, party (creature ids; a template such as
    bandit joins as bandit#1), description (premise, tone, goal; <=600 chars), scenario (where and how the
    party starts; <=1000 chars), optional RNG seed, start date (year, month, day, hour, minute; default:
    day 1 of the first month of year 1, 08:00) and goal (the campaign's overall aim, <=300 chars).
    Then plan the first adventure with adventure(create)."""
    def run():
        ids = id_list(party)
        if isinstance(ids, str) or not ids:
            raise InvalidAction("party needs one or more creature ids")
        date = (year, month, day)
        if any(v is not None for v in date) and None in date:
            raise InvalidAction("a start date needs year, month and day (or none of them for the default)")
        camp = current().create(id, setting, ids, seed, name, description, scenario, goal)
        if year is not None:
            camp.set_clock(year, month, day, hour, minute)
        state = camp.state("party")
        out = {"ok": True, "campaign": camp.meta["id"], "setting": camp.setting, "party": camp.meta["party"],
               "folder": str(camp.folder), "summary": state["summary"]}
        if "time" in state:
            out["time"] = state["time"]
        return out
    return respond(run)


def create_creature(sheet_json: str, join_party: bool = False) -> str:
    """Adds a creature that exists only in this campaign from a sheet (get_npc_schema in the spellbook;
    names such as "Swordsmanship" are accepted). join_party=True adds it to the party."""
    def run():
        camp = current().require()
        try:
            data = json.loads(sheet_json)
        except json.JSONDecodeError as e:
            raise InvalidAction(f"invalid JSON in sheet_json: {e}") from None
        sheet, warnings = normalize_sheet(data, camp.ruleset, camp.ruleset.spells)
        if sheet["kind"] == "template":
            sheet["kind"] = "npc"
        result = camp.add_creature(sheet, join_party)
        if warnings:
            result["warnings"] = warnings
        return result
    return respond(run)


def instantiate_template(template: str, count: int = 1, name: str = "") -> str:
    """Makes campaign NPCs from a template: bandit -> bandit#1..n, each at full HP with its own sheet."""
    return respond(lambda: current().require().instantiate(template, count, name or None))


def party(who: str, leave: bool = False) -> str:
    """Adds a creature to the party, or removes it with leave=True."""
    return respond(lambda: current().require().join_party(who, leave))


def award_xp(who: str, amount: int, reason: str = "") -> str:
    """Gives available XP to creature(s) or the party."""
    return respond(lambda: current().require().award_xp(id_list(who) or "party", amount, reason))


def advance(who: str, kind: str, target: str, choice: str = "") -> str:
    """Spends XP: kind skill (100 x new level), ability (200 x new score) or technique (choice if it asks one)."""
    return respond(lambda: current().require().advance(who, kind.strip().lower(), target, choice or None))


def learn_spell(who: str, spell: str) -> str:
    """Learns a spell (school skill 1+, INT >= 10 + level) and advances the clock by the study time."""
    return respond(lambda: current().require().learn_spell(who, spell))


def undo(steps: int = 1) -> str:
    """Reverts the last action(s) from the log."""
    return respond(lambda: current().require().undo(steps))


def validate() -> str:
    """Checks the open campaign: schemas, references, HP/MP limits, files vs log."""
    return respond(lambda: current().require().validate())


def roll(dice: str, reason: str = "") -> str:
    """Logged ad-hoc roll for GM tables, e.g. "1d20", "2d6+1", "4d6kh3"."""
    return respond(lambda: current().require().roll(dice, reason))


def adventure(action: str, id: str = "", data: str = "", result: str = "", summary: str = "",
              consequences: str = "") -> str:
    """Plans and closes the campaign's adventures.
    action: list; show (id); create (data = adventure JSON, see core/schemas/adventure.schema.json: id, title,
    premise, hook, beats [{id, text, kind}], win {primary, secondary}, lose, cast [{id, name, role, motivation,
    secret, creature}], locations, encounters, rules, gm_notes, threads, follows); edit (id, data = JSON of the
    fields to replace); activate (id: the adventure the next sessions play); close (id, default the active one;
    result completed/failed/abandoned, default what the play session signalled; summary for the chronicle,
    <=600 chars; consequences = JSON {"facts": [text or {text, tags}], "threads": [{id, text, status}],
    "npcs": {id: {attitude, status, last_seen, notes...}}, "factions": {id: {stance, progress, of, notes}}})."""
    def run():
        camp = current().require()
        act = action.strip().lower()
        if act == "list":
            return camp.adventure_list()
        if act == "show":
            adv = camp.adventure(id)
            return {"ok": True, "summary": f"adventure {adv['id']} ({adv.get('status')})", "adventure": adv}
        if act == "create":
            return camp.adventure_create(data)
        if act == "edit":
            return camp.adventure_edit(id, data)
        if act == "activate":
            return camp.adventure_activate(id)
        if act == "close":
            return camp.adventure_close(id, result, summary, consequences or None)
        raise InvalidAction("adventure actions: list, show, create, edit, activate, close")
    return respond(run)


AUTHOR_TOOLS = [new_campaign, create_creature, instantiate_template, party, award_xp, advance, learn_spell,
                undo, validate, roll, adventure]
