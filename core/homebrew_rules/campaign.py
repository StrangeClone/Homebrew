"""A campaign on disk, and the actions a game master takes during play.

Folder layout::

    <campaign>/
      campaign.json      setting, description, starting scenario, goal, party, seed, roll counter, clock,
                         active adventure and running session
      creatures/         sheets created or changed in this campaign (template instances, advanced PCs)
      state/<id>.json    runtime state of each creature
      encounter.json     only during a fight
      log.jsonl          one line per action: arguments, rolls, and the before/after of every changed file
      story.json         what the campaign remembers: NPCs, factions, threads, facts, chronicle (see story.py)
      adventures/<id>.json  the campaign's adventures
      sessions/<n>.json  one recap per played session

Every action runs inside :meth:`Campaign.action`: the files it changed are written atomically
(temp file + rename) and logged together, and :meth:`Campaign.undo` puts them back. Sheets that
come from the rules data (``core/data/creatures``, ``settings/<setting>/data/creatures``) are never modified: when one
changes, the new version is written to the campaign's ``creatures/`` folder.
"""
from __future__ import annotations

import contextlib
import json
import os
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from . import advancement, combat, magic
from .calendar import Calendar, GameTime
from .creature import Creature, CreatureSheet, CreatureState
from .dice import DiceRoller
from .errors import InvalidAction, NotFound, RulesError
from .magic import slug
from .ruleset import DEFAULT_DATA_DIR, DEFAULT_SETTINGS_DIR, Ruleset, find_setting_dir
from .skills import ability_check, skill_check
from .story import StoryMixin


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_id(creature_id: str) -> str:
    return creature_id.replace("#", "-")


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _diff(before, after) -> dict:
    """Top-level keys that changed, as ``{key: [before, after]}``."""
    before, after = before or {}, after or {}
    return {k: [before.get(k), after.get(k)] for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)}


#: Longest description and starting scenario (characters), as in ``campaign.schema.json``.
STORY_LIMITS = {"description": 600, "scenario": 1000, "goal": 300}
STORY_HELP = {
    "description": "what the campaign is about in a few sentences (premise, tone, the party's goal)",
    "scenario": "where the party starts, what is happening and what draws them in",
}


@dataclass
class Transaction:
    tool: str
    args: dict
    summary: str = ""
    secret: bool = False
    extra: dict = field(default_factory=dict)
    #: file changes made outside the creature cache (``undo`` writes them itself): ``{rel: (before, after)}``
    files: dict = field(default_factory=dict)


class CampaignLocked(RulesError):
    code = "campaign_locked"


class Campaign(StoryMixin):
    """Opens a campaign folder. Use :meth:`create` to start a new one."""

    def __init__(self, folder: str | Path, data_dir: str | Path | None = None,
                 settings_dir: str | Path | None = None, lock: bool = True):
        self.folder = Path(folder)
        self.settings_dir = Path(settings_dir) if settings_dir else DEFAULT_SETTINGS_DIR
        meta = _read_json(self.folder / "campaign.json")
        if meta is None:
            raise NotFound("campaign", str(self.folder))
        self.meta = meta
        self.ruleset = Ruleset(data_dir, setting=meta["setting"], house_rules=meta.get("house_rules"),
                               packages=[p["id"] for p in meta.get("packages", [])], settings_dir=self.settings_dir)
        self.roller = DiceRoller(meta.get("seed", 0), meta.get("roll_counter", 0))
        self._calendar: Calendar | None = None
        self._lock_path = self.folder / ".lock"
        self._locked = False
        if lock:
            self._acquire_lock()
        self._reset_cache()

    # ------------------------------------------------------------------ creation and lock
    @classmethod
    def create(cls, folder: str | Path, campaign_id: str, setting: str, party: Iterable[str] = (),
               seed: int | None = None, clock: dict | None = None, name: str = "",
               house_rules: dict | None = None, data_dir=None, settings_dir=None, lock: bool = True,
               description: str = "", scenario: str = "", goal: str = "") -> "Campaign":
        """``description`` (what the campaign is about) and ``scenario`` (how it starts) are required."""
        folder = Path(folder)
        if (folder / "campaign.json").exists():
            raise InvalidAction(f"a campaign already exists in {folder}")
        description, scenario = (description or "").strip(), (scenario or "").strip()
        for label, text, limit in (("description", description, STORY_LIMITS["description"]),
                                   ("scenario", scenario, STORY_LIMITS["scenario"])):
            if not text:
                raise InvalidAction(f"a new campaign needs a {label}: " + STORY_HELP[label])
            if len(text) > limit:
                raise InvalidAction(f"the {label} is {len(text)} characters; keep it under {limit}")
        settings_root = Path(settings_dir) if settings_dir else DEFAULT_SETTINGS_DIR
        setting_dir = find_setting_dir(settings_root, setting)
        if setting_dir is None:
            available = sorted(p.name for p in settings_root.iterdir() if p.is_dir()) if settings_root.is_dir() else []
            err = NotFound("setting", setting, available)
            if available and not err.details.get("did_you_mean"):
                err.message += f" (available: {', '.join(available)})"
                err.args = (err.message,)
            raise err
        setting = setting_dir.name
        if not clock:
            try:
                calendar = Calendar.load(settings_root, setting)
            except InvalidAction:
                calendar = None  # a setting without a calendar: no clock
            if calendar is not None:
                clock = GameTime.create(calendar, 1, 1, 1, 8, 0).to_dict()
        meta = {"id": campaign_id, "name": name or campaign_id, "setting": setting,
                "description": description, "scenario": scenario, "packages": [],
                "party": list(party), "seed": seed if seed is not None else random.SystemRandom().randrange(2**31),
                "roll_counter": 0, "event_counter": 0}
        if clock:
            meta["clock"] = clock
        if house_rules:
            meta["house_rules"] = house_rules
        goal = (goal or "").strip()
        if len(goal) > STORY_LIMITS["goal"]:
            raise InvalidAction(f"the goal is {len(goal)} characters; keep it under {STORY_LIMITS['goal']}")
        if goal:
            meta["arc"] = {"goal": goal}
        _write_json(folder / "campaign.json", meta)
        (folder / "state").mkdir(exist_ok=True)
        campaign = cls(folder, data_dir, settings_dir, lock)
        with campaign.action("new_campaign", {"id": campaign_id, "party": list(party)}) as tx:
            members, made = [], []
            for cid in party:
                template = campaign._template_id(cid)
                if template:
                    [cid] = campaign._make_instances(template)
                    made.append(cid)
                else:
                    campaign.creature(cid)
                members.append(cid)
            campaign.meta["party"] = members
            tx.summary = f"campaign {campaign_id} created in {setting}" + \
                         (f" ({', '.join(made)} made from template)" if made else "")
        return campaign

    def _acquire_lock(self) -> None:
        try:
            fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                pid = int(self._lock_path.read_text().strip() or 0)
                os.kill(pid, 0)
                alive = True
            except (ValueError, ProcessLookupError, PermissionError, OSError):
                alive = False
            if alive:
                raise CampaignLocked(f"campaign {self.folder} is open in another process (pid {pid})")
            self._lock_path.unlink(missing_ok=True)
            fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        self._locked = True

    def close(self) -> None:
        if self._locked:
            self._lock_path.unlink(missing_ok=True)
            self._locked = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ files and cache
    def _reset_cache(self) -> None:
        self._creatures: dict[str, Creature] = {}
        self._originals: dict[str, object] = {}
        self._sheet_files: dict[str, Path] = {}
        self._encounter: combat.Encounter | None = None
        enc = self._remember("encounter.json")
        if enc:
            self._encounter = combat.Encounter.from_dict(enc)
        self._remember("campaign.json")

    def _remember(self, rel: str):
        """Reads a file and keeps its content as the 'before' of the current action."""
        data = _read_json(self.folder / rel)
        self._originals.setdefault(rel, data)
        return data

    @property
    def setting(self) -> str:
        return self.meta["setting"]

    @property
    def calendar(self) -> Calendar:
        if self._calendar is None:
            self._calendar = Calendar.load(self.settings_dir, self.setting)
        return self._calendar

    @property
    def clock(self) -> GameTime | None:
        return GameTime.from_dict(self.meta["clock"]) if "clock" in self.meta else None

    def clock_text(self) -> str | None:
        t = self.clock
        if t is None:
            return None
        try:
            return t.format(self.calendar)
        except InvalidAction:
            return f"{t.minute // 60:02d}:{t.minute % 60:02d}, day {t.day}, month {t.month}, year {t.year}"

    # ------------------------------------------------------------------ creatures
    def _find_sheet(self, cid: str) -> tuple[CreatureSheet, str]:
        """Returns the sheet and where it came from: ``campaign`` (changed during play) or ``rules``
        (``core/data/creatures`` and ``settings/<setting>/data/creatures``, as loaded by the ruleset)."""
        rel = f"creatures/{_file_id(cid)}.json"
        data = self._remember(rel)
        if data:
            return CreatureSheet.from_dict(data), "campaign"
        if cid in self.ruleset.templates:
            return CreatureSheet.from_dict(self.ruleset.templates[cid]), "rules"
        for sheet in self.ruleset.templates.values():
            if slug(sheet["name"]) == slug(cid):
                return CreatureSheet.from_dict(sheet), "rules"
        known = list(self.ruleset.templates) + [p.stem for p in (self.folder / "creatures").glob("*.json")]
        raise NotFound("creature", cid, known)

    def creature(self, cid: str) -> Creature:
        cid = cid.strip()
        if cid == "":
            raise InvalidAction("a creature id is needed")
        if cid not in self._creatures:
            sheet, origin = self._find_sheet(cid)
            state_data = self._remember(f"state/{_file_id(cid)}.json")
            if origin != "campaign" and sheet.kind == "template" and not state_data:
                raise InvalidAction(f"{cid} is a template, not a creature: use instantiate_template('{sheet.id}') "
                                    f"to make {sheet.id}#1, {sheet.id}#2...")
            if origin != "campaign":
                self._originals.setdefault(f"creatures/{_file_id(cid)}.json", None)
            state = CreatureState.from_dict(state_data) if state_data else None
            creature = Creature(sheet, state, self.ruleset)
            creature._origin = origin
            creature._sheet_at_load = sheet.to_dict()
            creature._rules_sheet = sheet.to_dict() if origin == "rules" else None
            self._creatures[cid] = creature
        return self._creatures[cid]

    def creatures(self, ids: Iterable[str]) -> list[Creature]:
        return [self.creature(i) for i in ids]

    def _template_id(self, cid: str) -> str | None:
        """The template's id if ``cid`` names a rules template (``kind: template``) with no state in this
        campaign, else ``None``."""
        try:
            sheet, origin = self._find_sheet(cid.strip())
        except NotFound:
            return None
        if origin != "rules" or sheet.kind != "template":
            return None
        if (self.folder / "state" / f"{_file_id(cid.strip())}.json").is_file():
            return None  # an old campaign that already uses the template as a creature
        return sheet.id

    def _make_instances(self, template: str, count: int = 1, name: str | None = None) -> list[str]:
        """Creates ``template#n`` creatures (inside an action). Returns their ids."""
        made = []
        existing = {p.stem for p in (self.folder / "creatures").glob(f"{template}-*.json")}
        existing |= {_file_id(cid) for cid in self._creatures}
        n = 1
        for _ in range(count):
            while f"{template}-{n}" in existing:
                n += 1
            existing.add(f"{template}-{n}")
            cid = f"{template}#{n}"
            data = dict(self.ruleset.templates[template], id=cid, kind="npc", template=template)
            data["name"] = f"{name or data['name']}" + (f" {n}" if count > 1 or not name else "")
            creature = Creature(CreatureSheet.from_dict(data), None, self.ruleset)
            creature._origin = "campaign"
            creature._sheet_at_load = {}
            creature._rules_sheet = None
            self._originals.setdefault(f"creatures/{_file_id(cid)}.json", None)
            self._originals.setdefault(f"state/{_file_id(cid)}.json", None)
            self._creatures[cid] = creature
            made.append(cid)
        return made

    def known_creatures(self) -> list[str]:
        ids = {p.stem.replace("-", "#") for p in (self.folder / "state").glob("*.json")}
        return sorted(ids)

    def resolve_group(self, who: str | Iterable[str]) -> list[str]:
        if isinstance(who, str):
            if who == "party":
                return list(self.meta.get("party", []))
            if who == "encounter":
                if not self._encounter:
                    raise InvalidAction("there is no encounter running")
                return self._encounter.order()
            if who == "all":
                return self.known_creatures()
            return [w.strip() for w in who.split(",") if w.strip()]
        return list(who)

    # ------------------------------------------------------------------ actions and log
    @contextlib.contextmanager
    def action(self, tool: str, args: dict | None = None):
        """Runs one GM action. On success its changes are written and logged; on error nothing is."""
        tx = Transaction(tool, dict(args or {}))
        start_counter = self.roller.counter
        self.roller.history.clear()
        try:
            yield tx
        except BaseException:
            self.roller.counter = start_counter
            self.roller.history.clear()
            self.meta = _read_json(self.folder / "campaign.json")
            self._reset_cache()
            raise
        self._commit(tx)

    def _current_files(self) -> dict[str, object]:
        files = {}
        for cid, c in self._creatures.items():
            files[f"state/{_file_id(cid)}.json"] = c.state.to_dict()
            sheet = c.sheet.to_dict()
            if c._origin == "campaign" or sheet != c._sheet_at_load:
                files[f"creatures/{_file_id(cid)}.json"] = sheet
        files["encounter.json"] = self._encounter.to_dict() if self._encounter else None
        return files

    def _commit(self, tx: Transaction) -> None:
        self.meta["roll_counter"] = self.roller.counter
        self.meta["event_counter"] = n = self.meta.get("event_counter", 0) + 1
        files = self._current_files()
        files["campaign.json"] = self.meta
        changed = {}
        for rel, after in files.items():
            before = self._originals.get(rel, _read_json(self.folder / rel))
            if json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True):
                changed[rel] = (before, after)
        for rel, (before, after) in tx.files.items():
            if rel not in changed and json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True):
                changed[rel] = (before, after)
        for rel, (_, after) in changed.items():
            path = self.folder / rel
            if after is None:
                path.unlink(missing_ok=True)
            else:
                _write_json(path, after)
        rolls = [r.to_dict() for r in self.roller.take_history()]
        entry = {"n": n, "t": _now(), "tool": tx.tool, "args": tx.args, "summary": tx.summary, "rolls": rolls,
                 "files": {rel: {"before": b, "after": a} for rel, (b, a) in changed.items()}}
        if self.clock:
            entry["game_time"] = self.clock.to_dict()
        if tx.secret:
            entry["secret"] = True
        with open(self.folder / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        # a rules sheet copied into the campaign for the first time is reported against the rules sheet,
        # so only the fields that changed show (not the whole sheet as new)
        report_before = {f"creatures/{_file_id(cid)}.json": c._rules_sheet for cid, c in self._creatures.items()
                         if getattr(c, "_rules_sheet", None) is not None}
        self.last_event = {
            "event": n, "rolls": [] if tx.secret else rolls,
            "changes": {rel: _diff(report_before.get(rel, b) if b is None else b, a) for rel, (b, a) in changed.items()
                        if rel != "campaign.json" and isinstance(b or a, dict)},
        }
        # the files now on disk are the 'before' of the next action
        self._originals = {rel: json.loads(json.dumps(a)) for rel, a in files.items()}
        for c in self._creatures.values():
            c._sheet_at_load = c.sheet.to_dict()
            if f"creatures/{_file_id(c.id)}.json" in changed:
                c._origin = "campaign"

    def log(self) -> list[dict]:
        path = self.folder / "log.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def undo(self, steps: int = 1) -> dict:
        """Reverts the last ``steps`` actions that changed files (undos themselves are skipped)."""
        entries = self.log()
        undone = {e["args"]["undoes"] for e in entries if e.get("tool") == "undo"}
        targets = [e for e in reversed(entries)
                   if e.get("tool") not in ("undo", "new_campaign", "session_start") and e["n"] not in undone][:steps]
        if not targets:
            raise InvalidAction("nothing to undo")
        counter = self.roller.counter
        for e in targets:
            written = {}
            for rel, change in e["files"].items():
                if rel == "campaign.json":
                    restored = dict(change["before"] or {})
                    after = dict(change.get("after") or {})
                    for key in ("clock", "session", "session_count", "active_adventure"):
                        if restored.get(key) == after.get(key):
                            continue  # only what this action changed (a later session start stays)
                        if key in restored:
                            self.meta[key] = restored[key]
                        else:
                            self.meta.pop(key, None)
                    continue
                path = self.folder / rel
                written[rel] = (_read_json(path), change["before"])
                if change["before"] is None:
                    path.unlink(missing_ok=True)
                else:
                    _write_json(path, change["before"])
            self._reset_cache()
            self.roller.counter = counter
            with self.action("undo", {"undoes": e["n"], "restored": sorted(e["files"])}) as tx:
                tx.summary = f"undid event {e['n']} ({e['tool']}: {e.get('summary', '')})"
                tx.files = written  # logged, so validate sees the restored files as the last change
        self._reset_cache()
        if getattr(self, "last_event", None):
            self.last_event["changes"] = {}
        return self._result(f"undid {len(targets)} action(s): " + "; ".join(e.get("summary") or e["tool"] for e in targets))

    # ------------------------------------------------------------------ results
    def _result(self, summary: str, **extra) -> dict:
        data = {"ok": True, "summary": summary}
        last = getattr(self, "last_event", None)
        if last:
            if last["rolls"]:
                data["rolls"] = last["rolls"]
            changes = {k: v for k, v in last["changes"].items() if v}
            if changes:
                data["changes"] = changes
            data["event"] = last["event"]
        data.update(extra)
        self.last_event = None
        return data

    # ================================================================== GM actions
    def state(self, who: str = "party") -> dict:
        """One line per creature (HP, MP, AC, conditions, weapon); no rolls, nothing written."""
        lines = [self.creature(cid).summary() for cid in self.resolve_group(who)]
        data = {"ok": True, "summary": "\n".join(lines) or "nobody here"}
        if self._encounter and who in ("encounter", "party"):
            data["encounter"] = {"round": self._encounter.round, "turn": self._encounter.current,
                                 "order": self._encounter.order()}
        if self.clock:
            data["time"] = self.clock_text()
        return data

    def check(self, who: str, skill: str, dc: int | None = None, modifier: int = 0, advantage: bool = False,
              disadvantage: bool = False, secret: bool = False) -> dict:
        with self.action("check", {"who": who, "skill": skill, "dc": dc, "modifier": modifier}) as tx:
            c = self.creature(who)
            if skill.strip().lower() == "initiative":
                result = ability_check(c, combat.initiative_ability(self.ruleset), self.roller, dc, modifier,
                                       reason=f"{c.name} initiative")
            else:
                result = skill_check(c, skill, self.roller, dc, modifier, advantage, disadvantage)
            tx.summary = result.summary()
            tx.secret = secret
        if secret:
            return self._result(f"secret {result.skill} check rolled for {c.name} (see log)", secret=True)
        extra = {"margin": result.margin} if dc is not None else {}
        if result.notes:
            extra["notes"] = result.notes
        return self._result(tx.summary, **extra)

    def attack(self, attacker: str, defender: str, weapon: str | None = None, modifier: int = 0,
               damage: str | None = None, advantage: bool = False, disadvantage: bool = False) -> dict:
        with self.action("attack", {"attacker": attacker, "defender": defender, "weapon": weapon,
                                    "modifier": modifier, "damage": damage}) as tx:
            result = combat.attack(self.creature(attacker), self.creature(defender), self.roller, weapon,
                                   modifier, damage, advantage, disadvantage)
            tx.summary = result.summary()
        return self._result(tx.summary, **({"notes": result.notes} if result.notes else {}))

    def cast(self, caster: str, spell: str, targets: Iterable[str] = ()) -> dict:
        targets = self.resolve_group(targets) if isinstance(targets, str) else list(targets)
        with self.action("cast_spell", {"caster": caster, "spell": spell, "targets": targets}) as tx:
            sp = self.ruleset.spell(spell)
            result = magic.cast_spell(self.creature(caster), sp, self.roller, self.creatures(targets))
            tx.summary = result.summary()
        return self._result(tx.summary)

    def adjust(self, who: str, hp: int = 0, mp: int = 0, drain: dict | None = None,
               add_condition: str | None = None, remove_condition: str | None = None,
               expires_round: int | None = None, reason: str = "") -> dict:
        with self.action("adjust", {"who": who, "hp": hp, "mp": mp, "drain": drain, "add_condition": add_condition,
                                    "remove_condition": remove_condition, "reason": reason}) as tx:
            c = self.creature(who)
            bits = []
            if hp < 0:
                c.take_damage(-hp)
                bits.append(f"takes {-hp} damage")
            elif hp > 0:
                bits.append(f"heals {c.heal(hp)}")
            if mp:
                c.change_mp(mp)
                bits.append(f"MP {mp:+d}")
            for ability, points in (drain or {}).items():
                score = c.abilities.apply_drain(ability, points)
                bits.append(f"{ability} {'drained' if points > 0 else 'restored'} to {score}")
            if add_condition:
                c.add_condition(add_condition, source=reason, expires_round=expires_round)
                bits.append(f"is {add_condition}")
            if remove_condition:
                if not c.remove_condition(remove_condition):
                    raise InvalidAction(f"{c.name} is not {remove_condition}")
                bits.append(f"is no longer {remove_condition}")
            if not bits:
                raise InvalidAction("nothing to adjust")
            tx.summary = f"{c.name} " + ", ".join(bits) + (f" ({reason})" if reason else "") + f": {c.summary()}"
        return self._result(tx.summary)

    def rest(self, who: str | Iterable[str] = "party", hours: float = 8) -> dict:
        ids = self.resolve_group(who)
        with self.action("rest", {"who": ids, "hours": hours}) as tx:
            long_rest = hours >= self.ruleset.evaluate("long_rest")
            lines = []
            for c in self.creatures(ids):
                if c.is_dead:
                    lines.append(f"{c.name} is dead")
                    continue
                if long_rest:
                    c.state.hp = max(c.state.hp, c.hp_max)
                    c.state.mp = max(c.state.mp, c.mp_max)
                    c.abilities.recover()
                    c.end_conditions("rest")
                    c.end_conditions("healed_above_zero")
                lines.append(c.summary())
            moved = self._advance_clock(hours=hours)
            tx.summary = ("Long rest: " if long_rest else f"Short rest ({hours} h): ") + "; ".join(lines)
        extra = {"time": self.clock_text()} if moved else {"notes": [self._no_clock_note(hours)]}
        return self._result(tx.summary, **extra)

    def _no_clock_note(self, hours: float) -> str:
        return f"the campaign has no clock, so the {hours:g} h were not tracked (set one with clock action=set)"


    def _advance_clock(self, **delta) -> bool:
        """Moves the clock; ``False`` if the campaign has no clock (nothing moved)."""
        if not self.clock:
            return False
        minutes = int(round(delta.pop("hours", 0) * 60)) + delta.pop("minutes", 0)
        self.meta["clock"] = self.clock.advance(self.calendar, minutes=minutes, **delta).to_dict()
        return True

    def set_clock(self, year: int, month: int | str, day: int, hour: int = 0, minute: int = 0) -> dict:
        with self.action("set_clock", {"year": year, "month": month, "day": day, "hour": hour, "minute": minute}) as tx:
            self.meta["clock"] = GameTime.create(self.calendar, year, month, day, hour, minute).to_dict()
            tx.summary = f"clock set to {self.clock_text()}"
        return self._result(tx.summary)

    def advance_clock(self, minutes: int = 0, hours: int = 0, days: int = 0) -> dict:
        if not self.clock:
            raise InvalidAction("the campaign has no clock yet; use set_clock first")
        with self.action("advance_clock", {"minutes": minutes, "hours": hours, "days": days}) as tx:
            self._advance_clock(minutes=minutes, hours=hours, days=days)
            tx.summary = f"time is now {self.clock_text()}"
        return self._result(tx.summary)

    # ---- encounters ----
    @property
    def encounter(self) -> combat.Encounter | None:
        return self._encounter

    def encounter_start(self, combatants: Iterable[str]) -> dict:
        ids = self.resolve_group(combatants) if isinstance(combatants, str) else list(combatants)
        if self._encounter:
            raise InvalidAction("an encounter is already running; end it first")
        with self.action("encounter_start", {"combatants": ids}) as tx:
            order = combat.roll_initiative(self.creatures(ids), self.roller)
            self._encounter = combat.Encounter(order)
            tx.summary = "Initiative: " + ", ".join(f"{c.id} {c.initiative}" for c in order) + \
                         f". Round 1, {order[0].id} acts first."
        return self._result(tx.summary)

    def encounter_next(self) -> dict:
        if not self._encounter:
            raise InvalidAction("there is no encounter running")
        with self.action("encounter_next", {}) as tx:
            enc = self._encounter
            dead = [cid for cid in enc.order() if self.creature(cid).is_dead or not self.creature(cid).can_act()]
            previous_round = enc.round
            current = enc.next_turn(skip=dead)
            expired = []
            if current is None:
                tx.summary = "no combatant can act"
            else:
                if enc.round != previous_round:
                    for cid in enc.order():
                        c = self.creature(cid)
                        for cond in list(c.state.conditions):
                            if cond.expires_round is not None and cond.expires_round < enc.round:
                                c.remove_condition(cond.id)
                                expired.append(f"{cid} no longer {cond.id}")
                tx.summary = f"Round {enc.round}: {current}'s turn" + (f" ({'; '.join(expired)})" if expired else "")
        return self._result(tx.summary)

    def encounter_add(self, cid: str) -> dict:
        if not self._encounter:
            raise InvalidAction("there is no encounter running")
        with self.action("encounter_add", {"id": cid}) as tx:
            if cid in self._encounter.order():
                raise InvalidAction(f"{cid} is already in the encounter")
            [cb] = combat.roll_initiative([self.creature(cid)], self.roller)
            self._encounter.add(cb)
            tx.summary = f"{cid} joins with initiative {cb.initiative}; order: {', '.join(self._encounter.order())}"
        return self._result(tx.summary)

    def encounter_remove(self, cid: str) -> dict:
        if not self._encounter:
            raise InvalidAction("there is no encounter running")
        with self.action("encounter_remove", {"id": cid}) as tx:
            self._encounter.remove(cid)
            tx.summary = f"{cid} leaves the encounter; order: {', '.join(self._encounter.order())}"
        return self._result(tx.summary)

    def encounter_end(self) -> dict:
        if not self._encounter:
            raise InvalidAction("there is no encounter running")
        with self.action("encounter_end", {}) as tx:
            enc = self._encounter
            ended = []
            for cid in enc.order():
                c = self.creature(cid)
                for cond in list(c.state.conditions):  # round timers mean nothing outside a fight
                    if cond.expires_round is not None:
                        c.remove_condition(cond.id)
                        ended.append(f"{cid} no longer {cond.id}")
                ended += [f"{cid} no longer {x}" for x in c.end_conditions("encounter_end")]
            lines = [self.creature(cid).summary() for cid in enc.order()]
            self._encounter = None
            tx.summary = f"Encounter over after {enc.round} round(s). " + "; ".join(lines) + \
                         (f" ({'; '.join(ended)})" if ended else "")
        return self._result(tx.summary)

    # ---- inventory ----
    def inventory(self, who: str, action: str, item: str = "", qty: int = 1, to: str | None = None,
                  currency: str = "") -> dict:
        with self.action("inventory", {"who": who, "action": action, "item": item, "qty": qty, "to": to,
                                       "currency": currency}) as tx:
            c = self.creature(who)
            inv = c.inventory
            if action == "add":
                e = inv.add(item, qty)
                text = f"{c.name} gains {qty} x {e.name}"
            elif action == "remove":
                e = inv.remove(item, qty)
                text = f"{c.name} loses {qty} x {e.name}"
            elif action in ("equip", "unequip"):
                e = inv.equip(item, action == "equip")
                text = f"{c.name} {action}s {e.name}, AC {c.ac}"
            elif action == "give":
                if not to:
                    raise InvalidAction("give needs a recipient ('to')")
                other = self.creature(to)
                e = inv.require(item)
                inv.remove(item, qty)
                other.inventory.add(e.item or e.name, qty, note=e.note)
                text = f"{c.name} gives {qty} x {e.name} to {other.name}"
            elif action == "coins":
                if not currency:
                    raise InvalidAction("coins needs a currency")
                if to:
                    c.inventory.change_coins(currency, -qty)
                    self.creature(to).inventory.change_coins(currency, qty)
                    text = f"{c.name} pays {qty} {currency} to {to}"
                else:
                    total = c.inventory.change_coins(currency, qty)
                    text = f"{c.name} {'gains' if qty >= 0 else 'spends'} {abs(qty)} {currency} ({total} left)"
            else:
                raise InvalidAction(f"unknown inventory action '{action}' (add, remove, equip, unequip, give, coins)")
            tx.summary = text
        return self._result(tx.summary)

    # ---- downtime ----
    def award_xp(self, who: str | Iterable[str], amount: int, reason: str = "") -> dict:
        ids = self.resolve_group(who)
        with self.action("award_xp", {"who": ids, "amount": amount, "reason": reason}) as tx:
            left = {c.id: advancement.award_xp(c, amount) for c in self.creatures(ids)}
            tx.summary = f"{amount} XP to " + ", ".join(f"{k} ({v} available)" for k, v in left.items())
        return self._result(tx.summary)

    def advance(self, who: str, kind: str, target: str, choice: str | None = None) -> dict:
        with self.action("advance", {"who": who, "kind": kind, "target": target, "choice": choice}) as tx:
            c = self.creature(who)
            if kind == "skill":
                p = advancement.advance_skill(c, target)
            elif kind == "ability":
                p = advancement.advance_ability(c, target)
            elif kind == "technique":
                p = advancement.learn_technique(c, target, choice)
            else:
                raise InvalidAction(f"unknown advancement kind '{kind}' (skill, ability, technique)")
            c.state.hp = min(c.state.hp, c.hp_max)
            tx.summary = p.summary()
        return self._result(tx.summary)

    def learn_spell(self, who: str, spell: str) -> dict:
        with self.action("learn_spell", {"who": who, "spell": spell}) as tx:
            c = self.creature(who)
            check = magic.learn_spell(c, self.ruleset.spell(spell))
            moved = self._advance_clock(hours=check.study_hours)
            tx.summary = f"{c.name} learns {check.spell.name} after {check.study_hours} h of study"
        return self._result(tx.summary, **({} if moved else {"notes": [self._no_clock_note(check.study_hours)]}))

    def instantiate(self, template: str, count: int = 1, name: str | None = None) -> dict:
        if template not in self.ruleset.templates:
            raise NotFound("template", template, self.ruleset.templates)
        if not 1 <= count <= 50:
            raise InvalidAction("count must be between 1 and 50")
        with self.action("instantiate_template", {"template": template, "count": count, "name": name}) as tx:
            made = self._make_instances(template, count, name)
            tx.summary = "Created " + "; ".join(f"{cid} ({self._creatures[cid].summary()})" for cid in made)
        return self._result(tx.summary)

    def add_creature(self, sheet: dict, join_party: bool = False) -> dict:
        """Adds a creature that exists only in this campaign (a full sheet, already validated by the caller).
        Its sheet goes to ``creatures/`` and it starts at full HP and MP with its items."""
        cid = sheet["id"]
        try:
            self._find_sheet(cid)
            raise InvalidAction(f"a creature with id '{cid}' already exists; pick another id")
        except NotFound:
            pass
        with self.action("create_creature", {"id": cid, "join_party": join_party}) as tx:
            creature = Creature(CreatureSheet.from_dict(sheet), None, self.ruleset)
            creature._origin = "campaign"
            creature._sheet_at_load = {}
            self._originals.setdefault(f"creatures/{_file_id(cid)}.json", None)
            self._originals.setdefault(f"state/{_file_id(cid)}.json", None)
            self._creatures[cid] = creature
            if join_party and cid not in self.meta.setdefault("party", []):
                self.meta["party"].append(cid)
            tx.summary = f"Created {cid}: {creature.summary()}" + (" (joins the party)" if join_party else "")
        return self._result(tx.summary)

    def join_party(self, cid: str, leave: bool = False) -> dict:
        with self.action("party", {"id": cid, "leave": leave}) as tx:
            party = self.meta.setdefault("party", [])
            if leave:
                if cid not in party:
                    raise InvalidAction(f"{cid} is not in the party")
                party.remove(cid)
                tx.summary = f"{cid} leaves the party"
            else:
                template = self._template_id(cid)
                if template:
                    [cid] = self._make_instances(template)
                    tx.summary = f"{cid} (made from template {template}) joins the party"
                else:
                    self.creature(cid)
                    if cid in party:
                        raise InvalidAction(f"{cid} is already in the party")
                    tx.summary = f"{cid} joins the party"
                party.append(cid)
        return self._result(tx.summary, party=list(self.meta["party"]))

    def roll(self, dice: str, reason: str = "") -> dict:
        """An ad-hoc logged roll (random tables, GM decisions)."""
        with self.action("roll", {"dice": dice, "reason": reason}) as tx:
            r = self.roller.roll(dice, reason)
            tx.summary = f"{reason + ': ' if reason else ''}{dice} = {r.total}"
        return self._result(tx.summary)

    def validate(self) -> dict:
        """Read-only check of the campaign folder: schemas, cross-references, HP/MP limits and whether
        every file still matches the last change the log recorded for it."""
        from . import schemas  # local import: optional dependency
        problems: list[str] = []

        def check_schema(obj, name, where):
            err = schemas.validate(obj, name)
            if err:
                problems.append(f"{where}: {err}")

        check_schema(self.meta, "campaign", "campaign.json")
        enc = _read_json(self.folder / "encounter.json")
        if enc is not None:
            check_schema(enc, "encounter", "encounter.json")
        for path in sorted((self.folder / "creatures").glob("*.json")):
            check_schema(_read_json(path), "creature", f"creatures/{path.name}")
        story = _read_json(self.folder / "story.json")
        if story is not None:
            check_schema(story, "story", "story.json")
        for path in sorted((self.folder / "adventures").glob("*.json")):
            check_schema(_read_json(path), "adventure", f"adventures/{path.name}")
        for path in sorted((self.folder / "sessions").glob("*.json")):
            check_schema(_read_json(path), "session", f"sessions/{path.name}")
        active = self.meta.get("active_adventure")
        if active and not (self.folder / "adventures" / f"{active}.json").is_file():
            problems.append(f"active adventure {active} has no file in adventures/")
        rs = self.ruleset
        for path in sorted((self.folder / "state").glob("*.json")):
            rel = f"state/{path.name}"
            data = _read_json(path)
            check_schema(data, "creature_state", rel)
            cid = path.stem.replace("-", "#")
            try:
                c = Creature(self._find_sheet(cid)[0], CreatureState.from_dict(data), rs)
            except RulesError as e:
                problems.append(f"{rel}: {e.message}")
                continue
            for sid in c.sheet.skills:
                if rs.try_skill(sid) is None:
                    problems.append(f"{cid}: unknown skill '{sid}'")
            for sid in c.sheet.spells:
                if rs.spells.find(sid)[0] is None:
                    problems.append(f"{cid}: unknown spell '{sid}'")
            for e in c.state.inventory:
                if e.item and rs.try_item(e.item) is None:
                    problems.append(f"{cid}: unknown item '{e.item}'")
            for cond in c.state.conditions:
                if cond.id not in rs.conditions:
                    problems.append(f"{cid}: unknown condition '{cond.id}'")
            if c.state.hp > c.hp_max:
                problems.append(f"{cid}: HP {c.state.hp} above max {c.hp_max}")
            if c.state.mp > c.mp_max:
                problems.append(f"{cid}: MP {c.state.mp} above max {c.mp_max}")
        for cid in self.meta.get("party", []):
            if not (self.folder / "state" / f"{_file_id(cid)}.json").is_file():
                problems.append(f"party member {cid} has no state file")
        last_after: dict[str, object] = {}
        entries = self.log()
        by_n = {e.get("n"): e for e in entries}
        for entry in entries:
            files = entry.get("files", {})
            for rel, change in files.items():
                last_after[rel] = change.get("after")
            if entry.get("tool") == "undo":
                # logs written before undo recorded its files: the undone entry's 'before' is the last change
                undone = by_n.get(entry.get("args", {}).get("undoes"), {})
                for rel, change in undone.get("files", {}).items():
                    if rel not in files:
                        last_after[rel] = change.get("before")
        for rel, after in last_after.items():
            if rel == "campaign.json":
                continue
            current = _read_json(self.folder / rel)
            if json.dumps(current, sort_keys=True) != json.dumps(after, sort_keys=True):
                problems.append(f"{rel}: differs from the last change in log.jsonl (edited by hand?)")
        summary = "campaign is consistent" if not problems else f"{len(problems)} problem(s) found"
        return {"ok": not problems, "summary": summary, **({"problems": problems} if problems else {})}

    def log_event(self, text: str, tags: Iterable[str] = ()) -> dict:
        with self.action("log_event", {"text": text, "tags": list(tags)}) as tx:
            tx.summary = text
        return self._result("logged")
