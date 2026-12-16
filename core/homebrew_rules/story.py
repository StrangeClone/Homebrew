"""The campaign's story memory: adventures, sessions, and what the campaign remembers between them.

A campaign is played as a chain of adventures. The model never reads the whole history: at the start of a
session it gets a short **brief** built by code, and everything else stays on disk until it is recalled.

Files in the campaign folder (all written through :meth:`Campaign.action`, so ``undo`` reverts them)::

    story.json             what the campaign remembers: cast (NPCs), factions, threads, facts, chronicle
    adventures/<id>.json   one adventure (the adventure-creator skill's sections as fields)
    sessions/<n>.json      one played session: recap written by the model, stats computed from log.jsonl

Memory layers and what the brief loads:

* campaign card (``campaign.json``): always;
* story state (``story.json``): only what relates to the active adventure, open threads and the last
  chronicle entries;
* active adventure: a short view (next beats, win/lose, names of locations and pending encounters);
  details on demand with ``recall``;
* last session recap; older recaps, closed adventures and everything else on demand with ``recall``;
* ``log.jsonl``: never (undo and audit only).

Life cycle: ``adventure_create`` -> ``adventure_activate`` -> sessions (``start_session`` when the campaign is
opened, ``story_*`` updates during play, ``end_session`` with a recap, optionally signalling that the adventure
is over) -> ``adventure_close`` (by the author: chronicle entry and consequences) -> the next adventure.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable

from .errors import InvalidAction, NotFound, suggest

STORY_FILE = "story.json"

#: Longest texts (characters); the schemas say the same.
LIMITS = {"notes": 200, "fact": 200, "thread": 200, "recap": 600, "chronicle": 600, "beat": 300}

#: Size of the session-start brief: about 1,200 tokens at 3.5 characters per token.
BRIEF_MAX_CHARS = 4200
#: Size of a ``recall`` answer: about 500 tokens.
RECALL_MAX_CHARS = 1700

ADVENTURE_STATUSES = ("planned", "active", "ending", "completed", "failed", "abandoned")
CLOSE_RESULTS = ("completed", "failed", "abandoned")
BEAT_STATUSES = ("pending", "done", "skipped")
ENCOUNTER_STATUSES = ("pending", "success", "failure", "skipped")
THREAD_STATUSES = ("open", "resolved", "dropped")
NPC_FIELDS = ("name", "creature", "role", "attitude", "status", "last_seen", "notes")
FACTION_FIELDS = ("name", "stance", "progress", "of", "notes")

_ID = re.compile(r"^[a-z0-9][a-z0-9_#-]{0,63}$")


def empty_story() -> dict:
    return {"cast": {}, "factions": {}, "threads": [], "facts": [], "chronicle": []}


def key(text: str, what: str = "id") -> str:
    """A story id: lower case, spaces and punctuation as ``-`` (``"Old Mirela"`` -> ``old-mirela``)."""
    k = re.sub(r"[^a-z0-9_#]+", "-", str(text or "").strip().lower()).strip("-")
    if not k or not _ID.match(k):
        raise InvalidAction(f"a {what} is needed (letters, digits, '-' or '_')")
    return k


def _cap(text: str, limit: int, label: str) -> str:
    text = (text or "").strip()
    if len(text) > limit:
        raise InvalidAction(f"the {label} is {len(text)} characters; keep it under {limit}")
    return text


def _parse_json(value, label: str):
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError as err:
        raise InvalidAction(f"{label} is not valid JSON: {err.msg} (line {err.lineno}, column {err.colno})")


def _short(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if len(w) > 2}


class StoryMixin:
    """Story actions of :class:`homebrew_rules.Campaign` (kept here so campaign.py stays about rules)."""

    # ------------------------------------------------------------------ files
    def story(self) -> dict:
        data = self._read(STORY_FILE)
        story = empty_story()
        if isinstance(data, dict):
            story.update(data)
        return story

    def _read(self, rel: str):
        from .campaign import _read_json
        return _read_json(self.folder / rel)

    def _stage(self, tx, rel: str, after) -> None:
        """Queues a file write for the current action (logged, and reverted by undo)."""
        before = tx.files[rel][0] if rel in tx.files else self._read(rel)
        tx.files[rel] = (before, json.loads(json.dumps(after)))

    def adventure_ids(self) -> list[str]:
        return sorted(p.stem for p in (self.folder / "adventures").glob("*.json"))

    def adventure(self, aid: str = "") -> dict:
        """An adventure by id; empty id: the active one."""
        aid = (aid or "").strip() or self.meta.get("active_adventure") or ""
        if not aid:
            raise InvalidAction("no adventure is active (the author profile has adventure(activate))")
        data = self._read(f"adventures/{aid}.json")
        if data is None:
            raise NotFound("adventure", aid, self.adventure_ids())
        return data

    def _check(self, obj, name: str, where: str) -> None:
        from . import schemas
        err = schemas.validate(obj, name)
        if err:
            raise InvalidAction(f"{where} does not match {name}.schema.json: {err}")

    # ------------------------------------------------------------------ sessions
    @property
    def session_number(self) -> int | None:
        s = self.meta.get("session")
        return s["n"] if s else None

    def start_session(self) -> int:
        """Starts a session if none is running (called when the campaign is opened). Returns its number."""
        if self.meta.get("session"):
            return self.meta["session"]["n"]
        n = self.meta.get("session_count", 0) + 1
        with self.action("session_start", {"n": n}) as tx:
            self.meta["session_count"] = n
            self.meta["session"] = {"n": n, "start_event": self.meta.get("event_counter", 0) + 1,
                                    "adventure": self.meta.get("active_adventure")}
            if self.clock:
                self.meta["session"]["start_clock"] = self.clock.to_dict()
            tx.summary = f"session {n} started"
        self.last_event = None
        return n

    def end_session(self, recap: str, adventure_over: str = "") -> dict:
        """Closes the running session: saves the recap with stats computed from the log. ``adventure_over``
        (completed, failed or abandoned) tells the author that the active adventure can be closed."""
        sess = self.meta.get("session")
        if not sess:
            raise InvalidAction("no session is running (opening the campaign starts one)")
        recap = _cap(recap, LIMITS["recap"], "recap")
        if not recap:
            raise InvalidAction("end_session needs a recap: what happened this session, in a few sentences")
        adventure_over = (adventure_over or "").strip().lower()
        if adventure_over and adventure_over not in CLOSE_RESULTS:
            raise InvalidAction(f"adventure_over is one of {', '.join(CLOSE_RESULTS)} (or empty)")
        active = self.meta.get("active_adventure")
        if adventure_over and not active:
            raise InvalidAction("no adventure is active, so none can be marked as over")
        n = sess["n"]
        with self.action("end_session", {"n": n, "adventure_over": adventure_over}) as tx:
            record = {"n": n, "adventure": sess.get("adventure") or active,
                      "events": [sess["start_event"], self.meta.get("event_counter", 0) + 1],
                      "recap": recap, "stats": self._session_stats(sess["start_event"])}
            if sess.get("start_clock"):
                record["from"] = sess["start_clock"]
            if self.clock:
                record["to"] = self.clock.to_dict()
                if sess.get("start_clock"):
                    record["stats"]["time"] = self._span(sess["start_clock"], record["to"])
            record["stats"] = {k: v for k, v in record["stats"].items() if v}
            self._stage(tx, f"sessions/{n}.json", record)
            note = ""
            if adventure_over:
                adv = self.adventure(active)
                adv["status"] = "ending"
                adv["end_signal"] = {"result": adventure_over, "session": n}
                self._stage(tx, f"adventures/{active}.json", adv)
                note = f"; adventure {active} marked as over ({adventure_over}): the author closes it with adventure(close)"
            self.meta.pop("session", None)
            tx.summary = f"session {n} ended" + note
        return self._result(tx.summary, stats=record["stats"])

    def _span(self, start: dict, end: dict) -> str:
        from .calendar import GameTime
        try:
            minutes = GameTime.from_dict(end).absolute_minutes(self.calendar) - \
                GameTime.from_dict(start).absolute_minutes(self.calendar)
        except Exception:  # no calendar: no span
            return ""
        days, rest = divmod(max(minutes, 0), 24 * 60)
        hours, mins = divmod(rest, 60)
        parts = [f"{days} d" if days else "", f"{hours} h" if hours else "", f"{mins} min" if mins else ""]
        return " ".join(p for p in parts if p) or "0 min"

    def _session_stats(self, start_event: int) -> dict:
        """Mechanical facts of a session, read from log.jsonl (undone events left out)."""
        entries = [e for e in self.log() if e.get("n", 0) >= start_event]
        undone = {e["args"].get("undoes") for e in entries if e.get("tool") == "undo"}
        xp: dict[str, int] = {}
        defeated: list[str] = []
        items: list[str] = []
        fights = 0
        marked: list[str] = []
        for e in entries:
            if e.get("tool") in ("undo", "session_start") or e["n"] in undone:
                continue
            tool, args = e.get("tool"), e.get("args", {})
            if tool == "award_xp":
                for who in args.get("who") or []:
                    xp[who] = xp.get(who, 0) + int(args.get("amount") or 0)
            elif tool == "encounter_start":
                fights += 1
            elif tool == "inventory" and args.get("action") in ("add", "remove", "give") and args.get("item"):
                to = f" to {args['to']}" if args.get("to") else ""
                items.append(f"{args.get('who')} {args['action']} {args.get('qty', 1)} {args['item']}{to}")
            elif tool == "story_mark":
                marked.append(f"{args.get('target')}: {args.get('status')}")
            for rel, change in e.get("files", {}).items():
                if not rel.startswith("state/"):
                    continue
                def dead(s):
                    return any((c.get("id") if isinstance(c, dict) else c) == "dead" for c in (s or {}).get("conditions", []))
                if dead(change.get("after")) and not dead(change.get("before")):
                    defeated.append(rel[len("state/"):-len(".json")].replace("-", "#"))
        return {"xp": xp, "defeated": defeated, "items": items[:12], "fights": fights, "progress": marked}

    # ------------------------------------------------------------------ story updates (play)
    def _apply_npc(self, story: dict, nid: str, fields: dict) -> str:
        nid = key(nid, "NPC id")
        unknown = set(fields) - set(NPC_FIELDS)
        if unknown:
            raise InvalidAction(f"NPC fields are {', '.join(NPC_FIELDS)} (not {', '.join(sorted(unknown))})")
        record = dict(story["cast"].get(nid) or {"name": fields.get("name") or nid})
        for k, v in fields.items():
            if v in (None, ""):
                record.pop(k, None) if k != "name" else None
                continue
            record[k] = _cap(str(v), LIMITS["notes"], f"NPC {k}")
        story["cast"][nid] = record
        return nid

    def _apply_faction(self, story: dict, fid: str, fields: dict) -> str:
        fid = key(fid, "faction id")
        unknown = set(fields) - set(FACTION_FIELDS)
        if unknown:
            raise InvalidAction(f"faction fields are {', '.join(FACTION_FIELDS)} (not {', '.join(sorted(unknown))})")
        record = dict(story["factions"].get(fid) or {"name": fields.get("name") or fid})
        for k, v in fields.items():
            if k in ("progress", "of"):
                if v in (None, ""):
                    record.pop(k, None)
                    continue
                if isinstance(v, str) and v.strip()[:1] in "+-" and k == "progress":
                    v = int(record.get("progress", 0)) + int(v)
                record[k] = int(v)
            elif v in (None, ""):
                record.pop(k, None) if k != "name" else None
            else:
                record[k] = _cap(str(v), LIMITS["notes"], f"faction {k}")
        if "progress" in record:
            top = record.get("of")
            record["progress"] = max(0, min(record["progress"], top)) if top else max(0, record["progress"])
        story["factions"][fid] = record
        return fid

    def _apply_thread(self, story: dict, tid: str, text: str, status: str) -> tuple[str, str]:
        status = (status or "open").strip().lower()
        if status not in THREAD_STATUSES:
            raise InvalidAction(f"thread status is one of {', '.join(THREAD_STATUSES)}")
        text = _cap(text, LIMITS["thread"], "thread text")
        tid = key(tid or text[:40], "thread id (or its text)")
        here = self.meta.get("active_adventure")
        for t in story["threads"]:
            if t["id"] == tid:
                if text:
                    t["text"] = text
                if status != t["status"]:
                    t["status"] = status
                    if status != "open":
                        t["resolved_in"] = here
                    else:
                        t.pop("resolved_in", None)
                return tid, status
        if not text:
            ids = [t["id"] for t in story["threads"]]
            raise NotFound("thread", tid, ids)
        thread = {"id": tid, "text": text, "status": status}
        if here:
            thread["opened_in"] = here
        if status != "open":
            thread["resolved_in"] = here
        story["threads"].append(thread)
        return tid, status

    def _apply_fact(self, story: dict, text: str, tags: Iterable[str]) -> None:
        text = _cap(text, LIMITS["fact"], "fact")
        if not text:
            raise InvalidAction("a fact needs its text")
        fact = {"text": text, "tags": sorted({key(t, "tag") for t in tags or []})}
        if self.meta.get("active_adventure"):
            fact["since"] = self.meta["active_adventure"]
        story["facts"] = [f for f in story["facts"] if f["text"] != text] + [fact]

    def story_update(self, action: str, target: str = "", text: str = "", status: str = "",
                     tags: Iterable[str] = (), fields: dict | str | None = None) -> dict:
        """One play-time change to the story: ``note`` (log only), ``mark`` (a beat or encounter of the
        active adventure), ``npc``, ``faction``, ``thread`` or ``fact``."""
        action = (action or "").strip().lower()
        fields = _parse_json(fields, "fields") or {}
        if not isinstance(fields, dict):
            raise InvalidAction("fields is an object, e.g. {\"attitude\": \"hostile\"}")
        if action == "note":
            text = (text or "").strip()
            if not text:
                raise InvalidAction("a note needs its text")
            with self.action("log_event", {"text": text, "tags": list(tags or [])}) as tx:
                tx.summary = text
            return self._result("noted")
        if action == "mark":
            return self._mark(target, status, text)
        story = self.story()
        with self.action(f"story_{action}", {"target": target, "text": text, "status": status,
                                             "tags": list(tags or []), "fields": fields}) as tx:
            if action == "npc":
                if text and "notes" not in fields:
                    fields["notes"] = text
                if status and "status" not in fields:
                    fields["status"] = status
                nid = self._apply_npc(story, target or fields.get("name", ""), fields)
                rec = story["cast"][nid]
                tx.summary = f"{rec.get('name', nid)}: " + ", ".join(f"{k} {v}" for k, v in rec.items() if k != "name")
            elif action == "faction":
                if text and "notes" not in fields:
                    fields["notes"] = text
                fid = self._apply_faction(story, target or fields.get("name", ""), fields)
                rec = story["factions"][fid]
                clock = f" ({rec['progress']}/{rec['of']})" if "progress" in rec and rec.get("of") else ""
                tx.summary = f"faction {rec.get('name', fid)}{clock}" + (f": {rec['stance']}" if rec.get("stance") else "")
            elif action == "thread":
                tid, st = self._apply_thread(story, target, text, status)
                tx.summary = f"thread {tid}: {st}"
            elif action == "fact":
                self._apply_fact(story, text, tags)
                tx.summary = f"fact: {text.strip()}"
            else:
                raise InvalidAction("story actions: note, mark, npc, faction, thread, fact, recall, end_session")
            self._stage(tx, STORY_FILE, story)
        return self._result(tx.summary)

    def _mark(self, target: str, status: str, text: str = "") -> dict:
        adv = self.adventure()
        target = (target or "").strip()
        status = (status or "").strip().lower()
        with self.action("story_mark", {"target": target, "status": status}) as tx:
            for beat in adv.get("beats", []):
                if beat["id"] == target:
                    status = status or "done"
                    if status not in BEAT_STATUSES:
                        raise InvalidAction(f"a beat's status is one of {', '.join(BEAT_STATUSES)}")
                    beat["status"] = status
                    tx.summary = f"beat {target}: {status}"
                    break
            else:
                for enc in adv.get("encounters", []):
                    if enc["id"] == target:
                        status = status or "success"
                        if status not in ENCOUNTER_STATUSES:
                            raise InvalidAction(f"an encounter's status is one of {', '.join(ENCOUNTER_STATUSES)}")
                        enc["status"] = status
                        outcome = enc.get("success") if status == "success" else enc.get("failure") if status == "failure" else ""
                        tx.summary = f"encounter {target}: {status}" + (f" -> {_short(outcome, 200)}" if outcome else "")
                        break
                else:
                    if not text:
                        ids = [b["id"] for b in adv.get("beats", [])] + [e["id"] for e in adv.get("encounters", [])]
                        raise NotFound("beat or encounter", target or "(empty)", ids)
                    bid = key(target or text[:40], "beat id")
                    status = status or "done"
                    if status not in BEAT_STATUSES:
                        raise InvalidAction(f"a beat's status is one of {', '.join(BEAT_STATUSES)}")
                    adv.setdefault("beats", []).append(
                        {"id": bid, "text": _cap(text, LIMITS["beat"], "beat"), "kind": "improvised", "status": status})
                    tx.summary = f"new beat {bid}: {status}"
            self._stage(tx, f"adventures/{adv['id']}.json", adv)
            tx.args["status"] = status
        return self._result(tx.summary, next=self._next_beats(adv, 2))

    # ------------------------------------------------------------------ adventures (author)
    def adventure_create(self, data: dict | str) -> dict:
        adv = _parse_json(data, "adventure")
        if not isinstance(adv, dict):
            raise InvalidAction("an adventure is a JSON object (see core/schemas/adventure.schema.json)")
        adv = dict(adv)
        adv["id"] = key(adv.get("id") or adv.get("title", ""), "adventure id (or title)")
        if adv["id"] in self.adventure_ids():
            raise InvalidAction(f"adventure '{adv['id']}' exists; change it with adventure(edit)")
        adv.setdefault("status", "planned")
        if adv["status"] not in ("planned",):
            raise InvalidAction("a new adventure starts as planned; use adventure(activate) to start it")
        for beat in adv.get("beats", []):
            beat.setdefault("status", "pending")
        for enc in adv.get("encounters", []):
            enc.setdefault("status", "pending")
        self._check(adv, "adventure", "the adventure")
        story = self.story()
        with self.action("adventure_create", {"id": adv["id"]}) as tx:
            added = []
            for c in adv.get("cast", []):
                if c["id"] not in story["cast"]:
                    rec = {k: c[k] for k in ("name", "creature", "role") if c.get(k)}
                    story["cast"][c["id"]] = rec
                    added.append(c["id"])
            for tid in adv.get("threads", []):
                if tid not in {t["id"] for t in story["threads"]}:
                    raise NotFound("thread", tid, [t["id"] for t in story["threads"]])
            self._stage(tx, f"adventures/{adv['id']}.json", adv)
            if added:
                self._stage(tx, STORY_FILE, story)
            tx.summary = f"adventure {adv['id']} created ({len(adv.get('beats', []))} beats, " \
                         f"{len(adv.get('encounters', []))} encounters)" + \
                         (f"; new NPCs in the cast: {', '.join(added)}" if added else "")
        return self._result(tx.summary)

    def adventure_edit(self, aid: str, data: dict | str) -> dict:
        """Replaces top-level fields of an adventure (``{"beats": [...]}`` replaces all beats)."""
        changes = _parse_json(data, "changes")
        if not isinstance(changes, dict) or not changes:
            raise InvalidAction("edit takes a JSON object of the fields to replace")
        if "id" in changes or "status" in changes:
            raise InvalidAction("id and status can't be edited (status changes with activate and close)")
        adv = self.adventure(aid)
        adv.update(changes)
        adv = {k: v for k, v in adv.items() if v is not None}
        self._check(adv, "adventure", "the adventure")
        with self.action("adventure_edit", {"id": adv["id"], "fields": sorted(changes)}) as tx:
            self._stage(tx, f"adventures/{adv['id']}.json", adv)
            tx.summary = f"adventure {adv['id']}: changed {', '.join(sorted(changes))}"
        return self._result(tx.summary)

    def adventure_activate(self, aid: str) -> dict:
        adv = self.adventure(aid)
        if adv["status"] not in ("planned", "active"):
            raise InvalidAction(f"adventure {adv['id']} is {adv['status']}; only a planned one can start")
        with self.action("adventure_activate", {"id": adv["id"]}) as tx:
            old = self.meta.get("active_adventure")
            if old and old != adv["id"]:
                prev = self.adventure(old)
                if prev["status"] == "active":
                    prev["status"] = "planned"  # paused: it can be activated again
                    self._stage(tx, f"adventures/{old}.json", prev)
            adv["status"] = "active"
            if "started" not in adv and self.clock:
                adv["started"] = self.clock.to_dict()
            self._stage(tx, f"adventures/{adv['id']}.json", adv)
            self.meta["active_adventure"] = adv["id"]
            if self.meta.get("session") and not self.meta["session"].get("adventure"):
                self.meta["session"]["adventure"] = adv["id"]
            tx.summary = f"adventure {adv['id']} is active" + (f" ({old} paused)" if old and old != adv["id"] else "")
        return self._result(tx.summary)

    def adventure_close(self, aid: str = "", result: str = "", summary: str = "",
                        consequences: dict | str | None = None) -> dict:
        """Closes an adventure: its summary goes to the chronicle and its consequences into story.json.
        consequences: {"facts": [text or {text, tags}], "threads": [{id, text, status}],
        "npcs": {id: {fields}}, "factions": {id: {fields}}}."""
        adv = self.adventure(aid)
        if adv["status"] in CLOSE_RESULTS:
            raise InvalidAction(f"adventure {adv['id']} is already closed ({adv['status']})")
        result = (result or (adv.get("end_signal") or {}).get("result") or "").strip().lower()
        if result not in CLOSE_RESULTS:
            raise InvalidAction(f"result is one of {', '.join(CLOSE_RESULTS)}")
        summary = _cap(summary, LIMITS["chronicle"], "summary")
        if not summary:
            raise InvalidAction("closing needs a summary for the chronicle: what happened and how it ended")
        cons = _parse_json(consequences, "consequences") or {}
        if not isinstance(cons, dict) or set(cons) - {"facts", "threads", "npcs", "factions"}:
            raise InvalidAction("consequences is an object with facts, threads, npcs and factions")
        story = self.story()
        with self.action("adventure_close", {"id": adv["id"], "result": result}) as tx:
            for f in cons.get("facts", []):
                f = {"text": f} if isinstance(f, str) else f
                self._apply_fact(story, f.get("text", ""), f.get("tags", []))
            for t in cons.get("threads", []):
                self._apply_thread(story, t.get("id", ""), t.get("text", ""), t.get("status", "open"))
            for nid, fields in (cons.get("npcs") or {}).items():
                self._apply_npc(story, nid, fields)
            for fid, fields in (cons.get("factions") or {}).items():
                self._apply_faction(story, fid, fields)
            entry = {"adventure": adv["id"], "title": adv.get("title", adv["id"]), "result": result,
                     "summary": summary}
            if adv.get("started"):
                entry["from"] = adv["started"]
            if self.clock:
                entry["to"] = self.clock.to_dict()
            story["chronicle"] = [c for c in story["chronicle"] if c["adventure"] != adv["id"]] + [entry]
            adv["status"] = result
            adv["outcome"] = {"result": result, "summary": summary}
            if self.clock:
                adv["ended"] = self.clock.to_dict()
            self._stage(tx, f"adventures/{adv['id']}.json", adv)
            self._stage(tx, STORY_FILE, story)
            if self.meta.get("active_adventure") == adv["id"]:
                self.meta["active_adventure"] = None
            tx.summary = f"adventure {adv['id']} closed ({result}); chronicle updated"
        follow = [a for a in self.adventure_ids()
                  if (lambda d: d and d.get("status") == "planned" and adv["id"] in d.get("follows", []))(
                      self._read(f"adventures/{a}.json"))]
        extra = {"next": follow} if follow else {}
        return self._result(tx.summary, **extra)

    def adventure_list(self) -> dict:
        lines = []
        for aid in self.adventure_ids():
            a = self._read(f"adventures/{aid}.json") or {}
            mark = " *" if aid == self.meta.get("active_adventure") else ""
            lines.append(f"{aid}{mark}: {a.get('title', '')} [{a.get('status', '?')}]")
        return {"ok": True, "summary": "\n".join(lines) or "no adventures yet (adventure(create))"}

    # ------------------------------------------------------------------ brief and recall
    def _next_beats(self, adv: dict, n: int) -> list[dict]:
        return [{"id": b["id"], "text": b["text"]} for b in adv.get("beats", []) if b.get("status") == "pending"][:n]

    def brief(self) -> dict:
        """What the model needs at the start of a session, in at most :data:`BRIEF_MAX_CHARS` characters."""
        story = self.story()
        out: dict = {}
        if self.meta.get("session"):
            out["session"] = self.meta["session"]["n"]
        arc = self.meta.get("arc") or {}
        if arc.get("goal"):
            out["goal"] = arc["goal"]
        relevant_cast: list[str] = []
        tags: set[str] = set()
        active = self.meta.get("active_adventure")
        adv = self._read(f"adventures/{active}.json") if active else None
        if adv:
            beats = adv.get("beats", [])
            done = sum(1 for b in beats if b.get("status") != "pending")
            view = {"id": adv["id"], "title": adv.get("title", adv["id"]), "premise": adv.get("premise", "")}
            if adv.get("status") == "ending":
                view["status"] = "ending: waiting for the author to close it"
            if adv.get("tone"):
                view["tone"] = adv["tone"]
            if not done and adv.get("hook"):
                view["hook"] = adv["hook"]
            view["progress"] = f"{done}/{len(beats)} beats"
            view["next"] = self._next_beats(adv, 2)
            win = adv.get("win") or {}
            if win.get("primary"):
                view["win"] = win["primary"]
            if adv.get("lose"):
                view["lose"] = adv["lose"]
            if adv.get("locations"):
                view["locations"] = [f"{l['id']}: {l.get('name', l['id'])}" for l in adv["locations"]]
            pending = [e for e in adv.get("encounters", []) if e.get("status", "pending") == "pending"]
            if pending:
                view["encounters"] = [f"{e['id']}: {e.get('name', e['id'])}" +
                                      (f" (when {_short(e['trigger'], 80)})" if e.get("trigger") else "") for e in pending]
            if adv.get("rules"):
                view["rules"] = adv["rules"]
            out["adventure"] = view
            relevant_cast = [c["id"] for c in adv.get("cast", [])]
            tags = {adv["id"], *relevant_cast, *(l["id"] for l in adv.get("locations", []))}
            overlay = {c["id"]: c for c in adv.get("cast", [])}
        else:
            overlay = {}
            planned = [a for a in self.adventure_ids()
                       if (self._read(f"adventures/{a}.json") or {}).get("status") == "planned"]
            out["adventure"] = "none active (free play)" + (f"; planned: {', '.join(planned)}" if planned else "")
        sessions = sorted((int(p.stem) for p in (self.folder / "sessions").glob("*.json") if p.stem.isdigit()))
        if sessions:
            last = self._read(f"sessions/{sessions[-1]}.json") or {}
            out["last_session"] = f"#{last.get('n')}: {last.get('recap', '')}"
        if story["chronicle"]:
            out["chronicle"] = [f"{c['title']} ({c['result']}): {_short(c['summary'], 300)}"
                                for c in story["chronicle"][-3:]]
        threads = [t for t in story["threads"] if t["status"] == "open"]
        if threads:
            mine = adv.get("threads", []) if adv else []
            threads.sort(key=lambda t: (t["id"] not in mine, ))
            out["threads"] = [f"{t['id']}: {t['text']}" for t in threads[:8]]
        cast = []
        for cid in relevant_cast:
            rec = dict(story["cast"].get(cid) or {})
            for k in ("motivation", "secret"):
                if overlay.get(cid, {}).get(k):
                    rec[k] = overlay[cid][k]
            if rec:
                cast.append({"id": cid, **rec})
        if cast:
            out["cast"] = cast[:8]
        factions = [f"{f.get('name', fid)}" + (f" {f['progress']}/{f['of']}" if "progress" in f and f.get("of") else "")
                    + (f", {f['stance']}" if f.get("stance") else "") for fid, f in story["factions"].items()]
        if factions:
            out["factions"] = factions[:6]
        facts = [f["text"] for f in story["facts"] if tags & set(f.get("tags", [])) or f.get("since") == active]
        if facts:
            out["facts"] = facts[-8:]
        return fit(out, BRIEF_MAX_CHARS, ("facts", "chronicle", "factions", "threads", "cast",
                                          ("adventure", "encounters"), ("adventure", "locations")))

    def recall(self, target: str = "", query: str = "") -> dict:
        """Details on demand: an id (location, encounter, beat, NPC, faction, thread, adventure, ``session 3``)
        or a free-text search over everything the campaign remembers."""
        target = (target or "").strip()
        story = self.story()
        active = self.meta.get("active_adventure")
        adv = self._read(f"adventures/{active}.json") if active else None
        if target:
            m = re.fullmatch(r"(?:session\s*#?|s)(\d+)", target.lower())
            if m:
                rec = self._read(f"sessions/{m.group(1)}.json")
                if rec is None:
                    raise NotFound("session", target, [f"session {p.stem}" for p in (self.folder / "sessions").glob("*.json")])
                return {"ok": True, "summary": rec["recap"], "session": rec["n"], "stats": rec.get("stats", {})}
            if adv:
                for group in ("locations", "encounters", "beats"):
                    for item in adv.get(group, []):
                        if item["id"] == target:
                            return {"ok": True, "summary": f"{group[:-1]} {target}", group[:-1]: item}
            if target in story["cast"] or (adv and target in {c["id"] for c in adv.get("cast", [])}):
                rec = dict(story["cast"].get(target) or {})
                if adv:
                    rec.update({k: v for c in adv.get("cast", []) if c["id"] == target for k, v in c.items() if k != "id"})
                return {"ok": True, "summary": f"NPC {target}", "npc": rec}
            if target in story["factions"]:
                return {"ok": True, "summary": f"faction {target}", "faction": story["factions"][target]}
            for t in story["threads"]:
                if t["id"] == target:
                    return {"ok": True, "summary": f"thread {target}", "thread": t}
            if target in self.adventure_ids():
                a = self._read(f"adventures/{target}.json")
                view = {k: a[k] for k in ("title", "status", "premise", "hook", "outcome") if a.get(k)}
                if a.get("gm_notes"):
                    view["gm_notes"] = _short(a["gm_notes"], 600)
                return {"ok": True, "summary": f"adventure {target}", "adventure": view}
            query = query or target
        if not query.strip():
            raise InvalidAction("recall needs a target id or a query")
        return {"ok": True, **self._search(query, story, adv)}

    def _search(self, query: str, story: dict, adv: dict | None) -> dict:
        words = _words(query)
        docs: list[tuple[str, str]] = []
        for f in story["facts"]:
            docs.append(("fact", f["text"] + " " + " ".join(f.get("tags", []))))
        for t in story["threads"]:
            docs.append((f"thread {t['id']} [{t['status']}]", t["text"]))
        for c in story["chronicle"]:
            docs.append((f"adventure {c['adventure']}", f"{c['title']}: {c['summary']}"))
        for cid, rec in story["cast"].items():
            docs.append((f"npc {cid}", " ".join(str(v) for v in rec.values()) + " " + cid))
        for fid, rec in story["factions"].items():
            docs.append((f"faction {fid}", " ".join(str(v) for v in rec.values()) + " " + fid))
        for p in sorted((self.folder / "sessions").glob("*.json")):
            rec = self._read(f"sessions/{p.name}") or {}
            docs.append((f"session {rec.get('n')}", rec.get("recap", "")))
        if adv:
            for group in ("locations", "encounters"):
                for item in adv.get(group, []):
                    docs.append((f"{group[:-1]} {item['id']}", " ".join(str(v) for v in item.values() if isinstance(v, str))))
        scored = []
        for label, text in docs:
            hits = len(words & _words(text + " " + label))
            if hits:
                scored.append((hits, label, text))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            ids = list(story["cast"]) + [t["id"] for t in story["threads"]] + self.adventure_ids()
            sugg = suggest(query, ids)
            return {"summary": "nothing remembered about that" + (f"; did you mean {', '.join(sugg)}?" if sugg else "")}
        found = [f"{label}: {_short(text, 350)}" for _, label, text in scored[:4]]
        return fit({"summary": f"{len(scored)} match(es)", "found": found}, RECALL_MAX_CHARS, ("found",))


def fit(data: dict, max_chars: int, shrink: tuple) -> dict:
    """Drops list items (last ones first, in the order of ``shrink``) until ``data`` fits in ``max_chars``
    as compact JSON; then shortens the longest strings."""
    def size():
        return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")))

    def get(path):
        node = data
        for part in (path if isinstance(path, tuple) else (path,)):
            node = node.get(part) if isinstance(node, dict) else None
        return node

    for path in shrink:
        while size() > max_chars:
            items = get(path)
            if not isinstance(items, list) or len(items) <= 1:
                break
            items.pop(0 if path in ("chronicle", "facts") else -1)
    while size() > max_chars:
        strings = []

        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if isinstance(v, str):
                        strings.append((len(v), node, k))
                    else:
                        walk(v)
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    if isinstance(v, str):
                        strings.append((len(v), node, i))
                    else:
                        walk(v)
        walk(data)
        if not strings:
            break
        n, node, k = max(strings, key=lambda s: s[0])
        if n <= 40:
            break
        node[k] = _short(node[k], max(40, n - (size() - max_chars) - 1))
    return data
