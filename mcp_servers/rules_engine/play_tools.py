"""Play tools: what a game master needs at the table. Each tool resolves a whole action.

Every function returns compact JSON text (see :func:`session.respond`). Creature ids are the ids used
in the campaign: ``kasaa``, ``bandit#2``... Groups: ``party``, ``encounter``, ``all``.
"""
from __future__ import annotations

from session import current, id_list, respond

from homebrew_rules import InvalidAction  # noqa: E402
from homebrew_rules.lookup import lookup as rules_lookup  # noqa: E402


def open_campaign(id: str = "") -> str:
    """Opens a campaign by id (empty id: list them) and starts a session. Call this first. The result's
    brief holds what to know: the active adventure, last session, open threads, NPCs."""
    def run():
        s = current()
        if not id.strip():
            return {"ok": True, "campaigns": s.list_campaigns(),
                    "summary": "open one with open_campaign(id)" if s.list_campaigns() else
                    "no campaigns yet (the author profile has new_campaign)"}
        camp = s.open(id)
        camp.start_session()
        state = camp.state("party")
        out = {"ok": True, "campaign": camp.meta["id"], "setting": camp.setting, "party": camp.meta.get("party", []),
               "summary": state["summary"]}
        if camp.meta.get("description"):
            out["description"] = camp.meta["description"]
        if camp.meta.get("scenario") and not any((camp.folder / "sessions").glob("*.json")):
            out["scenario"] = camp.meta["scenario"]  # until the first session is over
        for key in ("time", "encounter"):
            if key in state:
                out[key] = state[key]
        out["brief"] = camp.brief()
        if camp.ruleset.warnings:
            out["warnings"] = camp.ruleset.warnings
        return out
    return respond(run)


def get_state(who: str = "party") -> str:
    """Current HP, MP, AC, conditions and weapon: who = creature id(s), party, encounter or all."""
    return respond(lambda: current().require().state(who))


def check(who: str, skill: str, dc: int | None = None, modifier: int = 0, advantage: bool = False,
          disadvantage: bool = False, secret: bool = False) -> str:
    """Skill check (d20 + level + ability mod; -5 untrained). skill="initiative" rolls initiative.
    secret=True hides the numbers (they go to the log)."""
    return respond(lambda: current().require().check(who, skill, dc, modifier, advantage, disadvantage, secret))


def _turn_note(result: dict, actor: str) -> dict:
    """Out-of-turn actions are allowed (reactions, GM fiat) but flagged."""
    camp = current().campaign
    if result.get("ok") and camp is not None and camp.encounter and camp.encounter.current not in (None, actor):
        result.setdefault("notes", []).append(f"it is {camp.encounter.current}'s turn, not {actor}'s")
    return result


def attack(attacker: str, defender: str, weapon: str = "", modifier: int = 0, advantage: bool = False,
           disadvantage: bool = False, damage: str = "") -> str:
    """Weapon attack vs the defender's AC, damage on a hit (default: equipped weapon).
    damage="1d6" is a GM ruling for weapons without damage dice."""
    return respond(lambda: _turn_note(current().require().attack(attacker, defender, weapon or None, modifier,
                                                                 damage or None, advantage, disadvantage), attacker))


def cast_spell(caster: str, spell: str, targets: list[str] | None = None) -> str:
    """Casts a known spell: spends MP, rolls vs 10 + level (MP back on failure), resolves saves and effects."""
    return respond(lambda: _turn_note(current().require().cast(caster, spell, id_list(targets)), caster))


def adjust(who: str, hp: int = 0, mp: int = 0, drain: dict | None = None, add_condition: str = "",
           remove_condition: str = "", rounds: int | None = None, reason: str = "") -> str:
    """Narrative changes: hp<0 damage, hp>0 healing, mp, ability drain {"strength": 1} (negative restores),
    conditions (rounds = how long, in an encounter)."""
    def run():
        camp = current().require()
        expires = None
        if rounds is not None:
            if not camp.encounter:
                raise InvalidAction("rounds only apply during an encounter")
            expires = camp.encounter.round + rounds
        return camp.adjust(who, hp, mp, drain, add_condition or None, remove_condition or None, expires, reason)
    return respond(run)


def encounter(action: str, combatants: list[str] | None = None) -> str:
    """action: start (combatants), next, add/remove (one id in combatants), end, status."""
    def run():
        camp = current().require()
        act = action.strip().lower()
        ids = id_list(combatants)
        if act == "start":
            if not ids:
                raise InvalidAction("start needs combatants")
            return camp.encounter_start(ids)
        if act == "next":
            return camp.encounter_next()
        if act in ("add", "remove"):
            if isinstance(ids, str) or len(ids) != 1:
                raise InvalidAction(f"{act} needs exactly one creature id in combatants")
            return camp.encounter_add(ids[0]) if act == "add" else camp.encounter_remove(ids[0])
        if act == "end":
            return camp.encounter_end()
        if act == "status":
            return camp.state("encounter")
        raise InvalidAction(f"unknown encounter action '{action}' (start, next, add, remove, end, status)")
    return respond(run)


def rest(who: str = "party", hours: float = 8) -> str:
    """Rest and advance the clock. 8+ hours is a long rest: full HP and MP, 1 drained point back per ability."""
    return respond(lambda: current().require().rest(id_list(who) or "party", hours))


def clock(action: str = "get", minutes: int = 0, hours: int = 0, days: int = 0, year: int | None = None,
          month: int | str | None = None, day: int | None = None, hour: int = 0, minute: int = 0) -> str:
    """In-game time. action: get, advance (minutes/hours/days), set (year, month, day, hour, minute)."""
    def run():
        camp = current().require()
        act = action.strip().lower()
        if act == "get":
            return {"ok": True, "summary": camp.clock_text() or "the campaign has no clock yet (use action=set)"}
        if act == "advance":
            return camp.advance_clock(minutes, hours, days)
        if act == "set":
            if None in (year, month, day):
                raise InvalidAction("set needs year, month and day")
            return camp.set_clock(year, month, day, hour, minute)
        raise InvalidAction(f"unknown clock action '{action}' (get, advance, set)")
    return respond(run)


def inventory(who: str, action: str, item: str = "", qty: int = 1, to: str = "", currency: str = "") -> str:
    """action: add, remove, equip, unequip, give (to), coins (qty +/-, currency; with to = pay someone)."""
    return respond(lambda: current().require().inventory(who, action.strip().lower(), item, qty, to or None, currency))


def lookup(kind: str, query: str, detail: bool = False) -> str:
    """Short rules entry. kind: skill, spell, item, condition, rule, technique, creature, species."""
    return respond(lambda: rules_lookup(current().ruleset(), kind, query, detail))


def story(action: str, target: str = "", text: str = "", status: str = "", tags: list[str] | None = None,
          fields: dict | None = None) -> str:
    """Story memory. action: note (text: log a moment); mark (target = beat or encounter id; status done/skipped,
    or success/failure; unknown target + text adds a beat); npc (target id; fields attitude, status, last_seen,
    notes, name, role); faction (fields stance, progress e.g. "+1", of, notes); thread (target, text, status
    open/resolved/dropped); fact (text, tags); recall (target id, or text to search past sessions and
    adventures); end_session (text = recap <=600 chars; status completed/failed/abandoned if the adventure is
    over)."""
    def run():
        camp = current().require()
        act = action.strip().lower()
        if act == "recall":
            return camp.recall(target, text)
        if act == "end_session":
            return camp.end_session(text, status)
        return camp.story_update(act, target, text, status, tags or [], fields)
    return respond(run)


PLAY_TOOLS = [open_campaign, get_state, check, attack, cast_spell, adjust, encounter, rest, clock, inventory,
              lookup, story]
