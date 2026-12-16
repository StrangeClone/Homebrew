"""Adventures, sessions and the story memory of a campaign (homebrew_rules/story.py)."""
import json

import pytest

from homebrew_rules import Campaign, InvalidAction, NotFound
from homebrew_rules.story import BRIEF_MAX_CHARS, RECALL_MAX_CHARS

TEMPLE = {
    "id": "sunken-temple",
    "title": "The Sunken Temple",
    "premise": "A drowned temple resurfaces at low tide and a cult wants the idol inside.",
    "tone": "dark, tense",
    "hook": "Mirela, a fisher, begs the party to find her brother, last seen rowing to the temple.",
    "beats": [
        {"id": "find-boat", "text": "Find the brother's boat on the reef", "kind": "rising"},
        {"id": "enter-temple", "text": "Enter the temple before the tide rises", "kind": "rising"},
        {"id": "idol", "text": "Face the cult priest at the idol", "kind": "climax"},
    ],
    "win": {"primary": "Rescue the brother", "secondary": ["Keep the idol from the cult"]},
    "lose": "The tide drowns the temple; the cult gets the idol",
    "cast": [
        {"id": "mirela", "name": "Mirela", "role": "ally", "motivation": "Save her brother",
         "secret": "She owes the cult money"},
        {"id": "priest", "name": "Tide Priest", "role": "antagonist", "faction": "Cult of the Tide",
         "motivation": "Wake the sea god", "secret": "He is the brother", "creature": "bandit"},
    ],
    "locations": [
        {"id": "reef", "name": "The Reef", "description": "Black rocks, gulls, a wrecked boat."},
        {"id": "nave", "name": "Flooded Nave", "description": "Knee-deep water, a statue of a drowned god.",
         "points_of_interest": ["statue", "altar"]},
    ],
    "encounters": [
        {"id": "cultists", "name": "Cultists at the door", "type": "combat", "trigger": "the party reaches the nave",
         "creatures": ["bandit", "bandit"], "success": "The way to the idol is open",
         "failure": "The party is captured and brought to the priest"},
    ],
}


@pytest.fixture
def camp(tmp_path):
    c = Campaign.create(tmp_path / "camp", "test", "Elerin", party=["kasaa"], seed=7,
                        description="Kasaa hunts a sea cult along the coast.",
                        scenario="Kasaa arrives at a fishing village at dusk.", goal="Stop the Cult of the Tide")
    yield c
    c.close()


def started(camp):
    camp.adventure_create(TEMPLE)
    camp.adventure_activate("sunken-temple")
    camp.start_session()
    return camp


def test_create_activate_and_brief(camp):
    r = camp.adventure_create(TEMPLE)
    assert r["ok"] and "mirela" in r["summary"]
    assert camp.story()["cast"]["priest"] == {"name": "Tide Priest", "creature": "bandit", "role": "antagonist"}
    assert "planned" in camp.adventure_list()["summary"]
    camp.adventure_activate("sunken-temple")
    assert camp.meta["active_adventure"] == "sunken-temple"
    assert camp.adventure()["started"] == camp.meta["clock"]
    assert camp.start_session() == 1 and camp.start_session() == 1  # opening twice keeps the session
    b = camp.brief()
    assert b["session"] == 1 and b["goal"] == "Stop the Cult of the Tide"
    adv = b["adventure"]
    assert adv["hook"].startswith("Mirela") and adv["progress"] == "0/3 beats"
    assert [n["id"] for n in adv["next"]] == ["find-boat", "enter-temple"]
    assert adv["encounters"] == ["cultists: Cultists at the door (when the party reaches the nave)"]
    priest = next(c for c in b["cast"] if c["id"] == "priest")
    assert priest["secret"] == "He is the brother"
    assert camp.validate()["ok"], camp.validate()


def test_bad_adventures_are_refused(camp):
    with pytest.raises(InvalidAction, match="adventure.schema"):
        camp.adventure_create({"title": "No beats", "premise": "x", "hook": "y", "win": {"primary": "z"}})
    with pytest.raises(InvalidAction, match="not valid JSON"):
        camp.adventure_create("{oops")
    camp.adventure_create(TEMPLE)
    with pytest.raises(InvalidAction, match="exists"):
        camp.adventure_create(TEMPLE)
    with pytest.raises(NotFound):
        camp.adventure_activate("sunken-tempel")
    with pytest.raises(InvalidAction, match="no adventure is active"):
        camp.story_update("mark", "find-boat")
    assert not (camp.folder / "adventures" / "no-beats.json").exists()


def test_play_updates_the_story(camp):
    started(camp)
    r = camp.story_update("mark", "find-boat")
    assert r["summary"] == "beat find-boat: done" and r["next"][0]["id"] == "enter-temple"
    r = camp.story_update("mark", "cultists", status="failure")
    assert "captured" in r["summary"]
    r = camp.story_update("mark", "bribe-guard", text="Kasaa bribed a cultist to open the side door")
    assert r["summary"] == "new beat bribe-guard: done"
    camp.story_update("npc", "mirela", fields={"attitude": "grateful", "last_seen": "the reef"})
    camp.story_update("npc", "old-hob", fields={"name": "Old Hob", "role": "informant"}, text="sells rumours")
    camp.story_update("faction", "tide-cult", fields={"name": "Cult of the Tide", "progress": 1, "of": 4})
    r = camp.story_update("faction", "tide-cult", fields={"progress": "+2"})
    assert "3/4" in r["summary"]
    camp.story_update("thread", "missing-brother", text="Where is Mirela's brother?")
    camp.story_update("fact", text="The reef boat belonged to the brother", tags=["reef"])
    camp.story_update("note", text="Kasaa swore to return")
    story = camp.story()
    assert story["cast"]["mirela"]["attitude"] == "grateful"
    assert story["cast"]["old-hob"] == {"name": "Old Hob", "role": "informant", "notes": "sells rumours"}
    assert story["threads"][0] == {"id": "missing-brother", "text": "Where is Mirela's brother?", "status": "open",
                                   "opened_in": "sunken-temple"}
    b = camp.brief()
    assert b["adventure"]["progress"] == "2/4 beats" and "hook" not in b["adventure"]
    assert "encounters" not in b["adventure"]
    assert b["facts"] == ["The reef boat belonged to the brother"]
    assert b["factions"] == ["Cult of the Tide 3/4"]
    assert b["threads"] == ["missing-brother: Where is Mirela's brother?"]
    with pytest.raises(InvalidAction, match="NPC fields"):
        camp.story_update("npc", "mirela", fields={"mood": "sad"})
    with pytest.raises(NotFound):
        camp.story_update("mark", "nowhere")
    assert camp.validate()["ok"], camp.validate()


def test_undo_reverts_story_changes(camp):
    started(camp)
    camp.story_update("mark", "find-boat")
    camp.story_update("thread", "missing-brother", text="Where is the brother?")
    camp.undo()
    assert camp.story()["threads"] == []
    camp.undo()
    assert camp.adventure()["beats"][0]["status"] == "pending"
    camp.undo()  # the session start is never undone: this undoes activate
    assert camp.meta.get("active_adventure") is None and camp.meta["session"]["n"] == 1
    assert camp.validate()["ok"], camp.validate()


def test_end_session_stats_and_signal(camp):
    started(camp)
    camp.instantiate("bandit", 1)
    camp.encounter_start(["kasaa", "bandit#1"])
    camp.adjust("bandit#1", hp=-50)
    camp.encounter_end()
    camp.award_xp("kasaa", 100, "cultists")
    camp.inventory("kasaa", "add", "dagger")
    camp.advance_clock(hours=3)
    camp.story_update("mark", "find-boat")
    with pytest.raises(InvalidAction, match="recap"):
        camp.end_session("")
    with pytest.raises(InvalidAction, match="adventure_over"):
        camp.end_session("ok", adventure_over="won")
    r = camp.end_session("Kasaa found the boat and cut down a cultist.", adventure_over="completed")
    assert r["ok"] and "marked as over" in r["summary"]
    rec = json.loads((camp.folder / "sessions" / "1.json").read_text())
    stats = rec["stats"]
    assert stats["xp"] == {"kasaa": 100} and stats["defeated"] == ["bandit#1"] and stats["fights"] == 1
    assert stats["time"] == "3 h" and stats["items"] == ["kasaa add 1 dagger"]
    assert stats["progress"] == ["find-boat: done"]
    assert "session" not in camp.meta and camp.adventure()["status"] == "ending"
    with pytest.raises(InvalidAction, match="no session"):
        camp.end_session("again")
    assert camp.start_session() == 2
    b = camp.brief()
    assert b["last_session"].startswith("#1: Kasaa found the boat")
    assert "waiting for the author" in b["adventure"]["status"]
    assert camp.validate()["ok"], camp.validate()
    camp.undo()  # nothing played in session 2 yet: undoes end_session
    assert camp.meta["session"]["n"] == 1 and not (camp.folder / "sessions" / "1.json").exists()


def test_close_adventure_moves_it_to_the_chronicle(camp):
    started(camp)
    nxt = dict(TEMPLE, id="cult-island", title="The Cult Island", follows=["sunken-temple"], cast=[])
    camp.adventure_create(nxt)
    camp.story_update("thread", "missing-brother", text="Where is the brother?")
    camp.end_session("The priest fled with the idol.", adventure_over="failed")
    with pytest.raises(InvalidAction, match="summary"):
        camp.adventure_close()
    r = camp.adventure_close(summary="Kasaa reached the idol but the priest escaped by boat with it.",
                             consequences={"facts": [{"text": "The cult holds the idol", "tags": ["cult-island"]}],
                                           "threads": [{"id": "missing-brother", "status": "resolved"},
                                                       {"id": "idol-hunt", "text": "Recover the idol"}],
                                           "npcs": {"priest": {"status": "fled", "attitude": "hostile"}},
                                           "factions": {"tide-cult": {"name": "Cult of the Tide", "progress": 2, "of": 4}}})
    assert r["ok"] and r["next"] == ["cult-island"]
    adv = camp.adventure("sunken-temple")
    assert adv["status"] == "failed" and adv["outcome"]["result"] == "failed" and "ended" in adv
    assert camp.meta["active_adventure"] is None
    story = camp.story()
    assert story["chronicle"][0]["result"] == "failed" and story["chronicle"][0]["from"] == adv["started"]
    assert story["threads"][0]["status"] == "resolved" and story["threads"][0]["resolved_in"] == "sunken-temple"
    assert story["cast"]["priest"]["status"] == "fled"
    with pytest.raises(InvalidAction, match="already closed"):
        camp.adventure_close("sunken-temple", "completed", "again")
    b = camp.brief()
    assert b["adventure"] == "none active (free play); planned: cult-island"
    assert b["chronicle"][0].startswith("The Sunken Temple (failed)")
    camp.adventure_activate("cult-island")
    b = camp.brief()
    assert b["facts"] == ["The cult holds the idol"]  # tagged with the new adventure
    assert camp.validate()["ok"], camp.validate()


def test_recall(camp):
    started(camp)
    assert camp.recall("nave")["location"]["points_of_interest"] == ["statue", "altar"]
    assert camp.recall("cultists")["encounter"]["failure"].startswith("The party is captured")
    assert camp.recall("priest")["npc"]["secret"] == "He is the brother"
    assert camp.recall("sunken-temple")["adventure"]["status"] == "active"
    camp.end_session("Kasaa met Mirela on the docks.")
    assert camp.recall("session 1")["summary"] == "Kasaa met Mirela on the docks."
    r = camp.recall(query="where is the drowned statue?")
    assert r["found"][0].startswith("location nave")
    assert "nothing remembered" in camp.recall(query="dragons")["summary"]
    with pytest.raises(NotFound):
        camp.recall("session 9")


def test_brief_and_recall_fit_their_budget(camp):
    big = dict(TEMPLE, hook="h" * 600, premise="p" * 300,
               locations=[{"id": f"loc{i}", "name": "N" * 80, "description": "d" * 600} for i in range(30)],
               encounters=[{"id": f"enc{i}", "name": "E" * 80, "trigger": "t" * 200} for i in range(30)])
    camp.adventure_create(big)
    camp.adventure_activate("sunken-temple")
    camp.start_session()
    for i in range(20):
        camp.story_update("fact", text=f"fact {i} " + "f" * 180, tags=["reef"])
        camp.story_update("thread", f"t{i}", text="x" * 200)
        camp.story_update("faction", f"f{i}", fields={"name": "F" * 150, "stance": "s" * 200})
    b = camp.brief()
    assert len(json.dumps(b, ensure_ascii=False, separators=(",", ":"))) <= BRIEF_MAX_CHARS
    assert b["adventure"]["next"]  # the beats survive the trimming
    r = camp.recall(query="fact reef " + "f" * 180)
    assert len(json.dumps(r, ensure_ascii=False, separators=(",", ":"))) <= RECALL_MAX_CHARS + 50


def test_campaign_goal_is_optional_and_capped(tmp_path):
    with pytest.raises(InvalidAction, match="goal"):
        Campaign.create(tmp_path / "c", "c", "Elerin", party=["kasaa"], description="d", scenario="s", goal="g" * 301)
    c = Campaign.create(tmp_path / "d", "d", "Elerin", party=["kasaa"], description="d", scenario="s")
    assert "arc" not in c.meta and c.brief().get("goal") is None
    c.close()
